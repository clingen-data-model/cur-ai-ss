"""Annotated variants keep VEP's intron number

`annotated_variants.intron` is the intron (N/total) VEP places the variant in
on the transcript the other annotations come from. Until now only the exon was
kept, so a splice-site or intronic variant showed no position at all. Rows
annotated before this have NULL until Variant Annotation re-runs or
`lib.bin.backfill_intron_numbers` fills them.

A nullable column added with plain ADD COLUMN, so no table is rebuilt and the
batch-operation foreign-key pragma dance does not apply.

Revision ID: c7d3f1a9e5b2
Revises: b8e4d2f6a1c3
Create Date: 2026-12-07 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'c7d3f1a9e5b2'
down_revision: Union[str, None] = 'b8e4d2f6a1c3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    op.add_column(
        'annotated_variants',
        sa.Column('intron', sa.String(), nullable=True),
    )


def downgrade() -> None:
    # SQLite 3.35+ drops a column in place, without a rebuild.
    op.drop_column('annotated_variants', 'intron')
