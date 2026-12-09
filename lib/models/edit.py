import json
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    select,
)
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from lib.models.base import Base

if TYPE_CHECKING:
    from lib.models.user import UserDB

# One nullable FK column per trackable entity type ("exclusive arc"), rather
# than a generic entity_type/entity_id pair. A generic pair can never be a
# real FK -- entity_id points at a different table depending on entity_type --
# so deleting a patient/variant/etc. would leave orphaned edit rows unless
# every delete endpoint remembered to clean them up by hand. Each column here
# is a real FK with ON DELETE CASCADE, so history is cleaned up for free by
# the same mechanism every other cascade in this app already relies on.
_ENTITY_FK_COLUMNS: dict[str, str] = {
    'patients': 'patient_id',
    'variants': 'variant_id',
    'patient_variant_occurrences': 'occurrence_id',
    'families': 'family_id',
    'papers': 'paper_id',
    'segregation_evidence': 'segregation_evidence_id',
    'phenotypes': 'phenotype_id',
    'hpos': 'hpo_link_id',
    'harmonized_variants': 'harmonized_variant_id',
}


class EditDB(Base):
    """Append-only per-field edit history, replacing the edited_by_user_id/
    edited_by_name/edited_at that used to be duplicated inside every
    HumanEvidenceBlock's own evidence JSON. One row per edit (not per field),
    so the full history survives, not just the most recent edit."""

    __tablename__ = 'edits'

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    patient_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey('patients.id', ondelete='CASCADE'), nullable=True
    )
    variant_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey('variants.id', ondelete='CASCADE'), nullable=True
    )
    occurrence_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey('patient_variant_occurrences.id', ondelete='CASCADE'),
        nullable=True,
    )
    family_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey('families.id', ondelete='CASCADE'), nullable=True
    )
    paper_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey('papers.id', ondelete='CASCADE'), nullable=True
    )
    segregation_evidence_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey('segregation_evidence.id', ondelete='CASCADE'),
        nullable=True,
    )
    # Covers the phenotype's own concept field ('concept'). The HPO link gets
    # its own FK column below rather than sharing this one: HpoDB rows are
    # deleted-and-recreated whenever HPO linking (re-)runs (see
    # handle_hpo_linking), so pointing hpo edit rows at hpos.id lets ON DELETE
    # CASCADE retire stale "manually linked" history for free the same moment
    # the link it describes stops existing -- sharing phenotype_id would have
    # left that history dangling, since the phenotype itself isn't deleted.
    phenotype_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey('phenotypes.id', ondelete='CASCADE'), nullable=True
    )
    hpo_link_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey('hpos.id', ondelete='CASCADE'), nullable=True
    )
    # One column per harmonized field (gnomad_style_coordinates, rsid, caid,
    # hgvs_c/p/g) rather than sharing variant_id: harmonization can run again
    # and overwrite these fields wholesale, and pointing at harmonized_variants.id
    # (not variants.id) means that overwrite's own row lifecycle -- it's
    # replaced in place, not deleted/recreated, so history simply keeps
    # accumulating against the same id -- matches how the other FK columns
    # here track the entity whose fields are actually being edited.
    harmonized_variant_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey('harmonized_variants.id', ondelete='CASCADE'), nullable=True
    )

    field_name: Mapped[str] = mapped_column(String, nullable=False)

    # JSON-encoded, since a field's Python type varies by field_name --
    # str/int/bool/a str Enum member/a list of any of those. NULL means "no
    # value" (either the field was empty, or the field didn't exist before
    # this row, e.g. a creation-time entry).
    #
    # There is no new_value column: it would always equal either the live
    # entity's current column value (for the most recent edit on a field) or
    # the next edit's old_value (for any earlier one), so it's redundant with
    # data already on hand wherever an edit row is read -- see
    # _attach_edit_history in app.py, which reads the response's own field
    # instead of storing/decoding a duplicate.
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)

    # The curator's note for this edit, for a field with no evidence column of
    # its own to hold one (the harmonized-variant fields). NULL elsewhere:
    # every other field keeps its note in its evidence JSON.
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    # user_id is the source of truth for who made the edit, resolved live via
    # the relationship below rather than a frozen name snapshot -- this app
    # never hard-deletes a user row (accounts are deactivated via
    # UserDB.is_active instead), so user_id is expected to always resolve.
    # ON DELETE SET NULL remains as a defensive fallback for that not holding.
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True
    )
    edited_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped['UserDB | None'] = relationship('UserDB')

    __table_args__ = (
        CheckConstraint(
            '(patient_id IS NOT NULL) + (variant_id IS NOT NULL) + '
            '(occurrence_id IS NOT NULL) + (family_id IS NOT NULL) + '
            '(paper_id IS NOT NULL) + (segregation_evidence_id IS NOT NULL) + '
            '(phenotype_id IS NOT NULL) + (hpo_link_id IS NOT NULL) + '
            '(harmonized_variant_id IS NOT NULL) = 1',
            name='ck_edits_exactly_one_entity',
        ),
        Index('ix_edits_patient_id_field_name', 'patient_id', 'field_name'),
        Index('ix_edits_variant_id_field_name', 'variant_id', 'field_name'),
        Index('ix_edits_occurrence_id_field_name', 'occurrence_id', 'field_name'),
        Index('ix_edits_family_id_field_name', 'family_id', 'field_name'),
        Index('ix_edits_paper_id_field_name', 'paper_id', 'field_name'),
        Index(
            'ix_edits_segregation_evidence_id_field_name',
            'segregation_evidence_id',
            'field_name',
        ),
        Index('ix_edits_phenotype_id_field_name', 'phenotype_id', 'field_name'),
        Index('ix_edits_hpo_link_id_field_name', 'hpo_link_id', 'field_name'),
        Index(
            'ix_edits_harmonized_variant_id_field_name',
            'harmonized_variant_id',
            'field_name',
        ),
    )


def _entity_fk(obj: Base) -> tuple[str, int]:
    table_name = obj.__tablename__  # type: ignore[attr-defined]
    if table_name not in _ENTITY_FK_COLUMNS:
        raise ValueError(f'{table_name!r} rows do not carry field-edit history')
    entity_id = obj.id  # type: ignore[attr-defined]
    return _ENTITY_FK_COLUMNS[table_name], entity_id


def _serialize_edit_value(value: Any) -> str | None:
    """JSON-encode a field value for storage in old_value. Every patchable
    field is str/int/float/bool/None, a str Enum member (e.g. Zygosity), or a
    list of those -- json.dumps handles all of them natively, since a str Enum
    member *is* a str instance as far as the encoder cares."""
    return None if value is None else json.dumps(value)


def record_edit(
    session: Session,
    obj: Base,
    field_name: str,
    editor: 'UserDB',
    *,
    old_value: Any = None,
    note: str | None = None,
) -> None:
    """Append one edit-history row for a single field on ``obj``, recording the
    value it changed from (the value it changed to is always the entity's own
    current column, so callers reading this history read that directly rather
    than a duplicate stored here -- see _attach_edit_history in app.py).

    Flushes immediately: the app's sessionmaker runs with autoflush=False, and
    a response built later in the same request (via latest_edits_for) must see
    this row, not just whatever gets flushed on the next unrelated query."""
    fk_column, entity_id = _entity_fk(obj)
    session.add(
        EditDB(
            field_name=field_name,
            user_id=editor.id,
            edited_at=datetime.now(timezone.utc),
            old_value=_serialize_edit_value(old_value),
            note=note,
            **{fk_column: entity_id},
        )
    )
    session.flush()


def record_edits(
    session: Session, obj: Base, field_names: list[str], editor: 'UserDB'
) -> None:
    """Append one edit-history row per field in ``field_names`` on ``obj``, in a
    single flush -- e.g. every manually-entered field at creation time, once
    the row has been flushed and has a real id for the FK to point at. There is
    no old_value, since the entity (and so the field) didn't exist before."""
    fk_column, entity_id = _entity_fk(obj)
    now = datetime.now(timezone.utc)
    for field_name in field_names:
        session.add(
            EditDB(
                field_name=field_name,
                user_id=editor.id,
                edited_at=now,
                **{fk_column: entity_id},
            )
        )
    session.flush()


def latest_edits_for(session: Session, obj: Base) -> dict[str, EditDB]:
    """The most recent edit row per field_name for ``obj``, keyed by field_name."""
    fk_column, entity_id = _entity_fk(obj)
    rows = (
        session.execute(
            select(EditDB)
            .where(getattr(EditDB, fk_column) == entity_id)
            .order_by(EditDB.edited_at.desc())
        )
        .scalars()
        .all()
    )
    latest: dict[str, EditDB] = {}
    for row in rows:
        latest.setdefault(row.field_name, row)
    return latest
