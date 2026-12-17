import asyncio
import json
import logging
import os
import secrets
import shutil
import smtplib
import time
import traceback
from collections import defaultdict
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncGenerator, Iterable, Iterator, Optional, TypeVar

from fastapi import (
    Body,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import delete, func, select, union, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload
from sqlalchemy.orm.attributes import flag_modified
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from lib.api.auth import (
    clear_auth_cookie,
    get_current_admin,
    get_current_user,
    get_current_user_optional,
    require_requested_with,
    set_auth_cookie,
)
from lib.api.db import get_session, session_scope
from lib.api.direct_edits import CuratorWords, apply_edits, curator_note, propose
from lib.api.entity_edits import (
    EditError,
    add_family,
    add_individual,
    add_occurrence,
    add_variant,
    remove_family,
    remove_individual,
    remove_occurrence,
    remove_variant,
)
from lib.api.entity_edits import (
    update_variant as update_variant_row,
)
from lib.api.middleware import make_log_request_middleware
from lib.api.phenotype_edits import (
    add_phenotype,
    relink_phenotype,
    remove_phenotype,
)
from lib.core.accounts import ActivationError, activate_account
from lib.core.agents_init import init_agents_sdk
from lib.core.environment import env
from lib.core.logging import setup_logging
from lib.core.security import (
    create_access_token,
    hash_password,
    verify_password,
)
from lib.misc.avatars import (
    InvalidAvatarError,
    avatar_path,
    avatars_dir,
    delete_avatar,
    store_avatar,
)
from lib.misc.curation.models import CurationSummaryRow
from lib.misc.curation.pptx import build_curation_pptx
from lib.misc.curation.summary import build_curation_row
from lib.misc.pdf.anchors import (
    AnchorKind,
    anchor_pages,
    load_anchors,
    make_anchor_id,
)
from lib.misc.pdf.figure_text import splice_figure_descriptions
from lib.misc.pdf.highlight import (
    GrobidAnnotation,
    citations_to_grobid_annotations,
    parse_hex_color,
)
from lib.misc.pdf.misc import (
    pdf_first_page_to_thumbnail_pymupdf_bytes,
)
from lib.misc.pdf.paths import (
    document_anchored_md_path,
    document_anchors_path,
    document_image_path,
    document_paper_dir,
    document_raw_path,
    document_thumbnail_path,
)
from lib.misc.snapshots import (
    InvalidSnapshotNameError,
    SnapshotIncompatibleError,
    SnapshotNotFoundError,
    current_state_hash,
    list_snapshots,
    restore_snapshot,
    write_snapshot_safe,
)
from lib.models import (
    ActivePaperResp,
    AnnotatedVariantDB,
    AnnotatedVariantResp,
    ChangePasswordRequest,
    ChatMessageCreateRequest,
    ChatMessageDB,
    ChatMessageResp,
    ChatRole,
    CitationHighlightRequest,
    DocumentResp,
    FamilyCreateRequest,
    FamilyDB,
    FamilyResp,
    FamilyUpdateRequest,
    FieldEditResp,
    FileFormat,
    GeneDB,
    GeneResp,
    HarmonizedVariantDB,
    HarmonizedVariantResp,
    HpoCandidate,
    HpoDB,
    HpoRelinkRequest,
    HPOTerm,
    HumanEvidenceBlock,
    LoginRequest,
    OccurrencePairRequest,
    PaperDB,
    PaperGrantRequest,
    PaperResetRequest,
    PaperResetResp,
    PaperResp,
    PaperReviewUpdateRequest,
    PaperSummaryResp,
    PaperTag,
    PaperUpdateRequest,
    PatientCreateRequest,
    PatientDB,
    PatientResp,
    PatientUpdateRequest,
    PatientVariantOccurrenceCreateRequest,
    PatientVariantOccurrenceDB,
    PatientVariantOccurrenceResp,
    PatientVariantOccurrenceUpdateRequest,
    PhenotypeCreateRequest,
    PhenotypeDB,
    PhenotypeResp,
    PhenotypeSignoffRequest,
    SegregationAnalysisComputedDB,
    SegregationAnalysisResp,
    SegregationEvidenceDB,
    SegregationEvidenceUpdateRequest,
    SnapshotMeta,
    SpliceAI,
    TaskDB,
    TaskTypeCounts,
    UserAdminResp,
    UserCreateRequest,
    UserDB,
    UserResp,
    UserSettingsUpdateRequest,
    UserSummaryResp,
    VariantCreateRequest,
    VariantDB,
    VariantResp,
    VariantUpdateRequest,
)
from lib.models.base import (
    Base,
    PatchModel,
    _editor_display_name,
    manual_evidence_block,
)
from lib.models.chat_message import ChatProposal, ProposalStatus
from lib.models.deletion_log import DeletionLogDB, DeletionLogResp, record_deletion
from lib.models.edit import EditDB, latest_edits_for, record_edit, record_edits
from lib.models.evidence_block import (
    ATTRIBUTION_FIELDS,
    AttributedEvidenceBlock,
    AttributedReasoningBlock,
    EvidenceBlock,
    ReasoningBlock,
)
from lib.models.figure import FigureDescriptionResp, FigureKind, described_figures
from lib.models.flag import (
    FlagBulkResolveRequest,
    FlagDB,
    FlagKind,
    FlagRerunRequest,
    FlagResolveRequest,
    FlagResp,
)
from lib.models.mondo import MondoComponentMapping, MondoTerm
from lib.models.paper import paper_review_assignees
from lib.models.patient import (
    AffectedStatus,
    CountryCode,
    Ethnicity,
    OnsetCategory,
    ProbandStatus,
    Race,
    RelationshipToProband,
    SexAtBirth,
    TwinType,
)
from lib.models.segregation_analysis import SegregationAnalysisComputedNestedResp
from lib.models.signoff import (
    SignoffProgress,
    SignoffRequest,
    signoff_fields,
    signoff_progress,
    signoff_progress_by_paper,
    stamp,
    sync_review_status,
    unstamp,
)
from lib.models.stats import (
    TaskStatsResp,
    TrackDurationStat,
)
from lib.reference_data.hpo import (
    find_matching_hpo_terms,
    get_ontology,
    warm_term_lookup_if_cached,
)
from lib.tasks import (
    TaskCreateRequest,
    TaskResp,
    enqueue_all_instances,
    enqueue_task,
    invalidate_descendants,
)
from lib.tasks.misc import (
    TaskScopeError,
    check_task_scope,
    notify_on_next_completion,
    paper_busy_message,
    summarize_paper_task_status,
)
from lib.tasks.models import (
    ACTIVE_STATUSES,
    TASK_SUCCESSORS,
    TaskStatus,
    TaskType,
    TaskTypeResp,
)
from lib.tasks.tracks import PIPELINE_TRACKS

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    from alembic import command
    from alembic.config import Config

    from lib.bin.migrate import current_revision, database_path, head_revision

    alembic_cfg = Config('alembic.ini')
    if env.MIGRATE_ON_STARTUP:
        await asyncio.to_thread(command.upgrade, alembic_cfg, 'head')
    else:
        current = current_revision(database_path())
        head = head_revision(alembic_cfg)
        if current != head:
            raise RuntimeError(
                f'The database is at {current}, not head ({head}), and '
                'MIGRATE_ON_STARTUP is off; run bin/migrate first'
            )

    setup_logging()  # NB: run setup logging after the alembic setup to prevent it from overriding.
    # Not awaited: the API answers while this runs. On a deploy the site is down
    # until the API answers, and the warm-up took longer than the rest of
    # startup put together.
    warm_up = asyncio.create_task(asyncio.to_thread(warm_in_background))
    yield
    warm_up.cancel()


def warm_in_background() -> None:
    """Load what the first requests would otherwise wait for: the HPO term
    lookup (/hpo/search) and the agent stack (chat), which the API's own
    imports leave out (test_api_starts_without_the_agent_stack). Runs in a
    thread once the API is answering; a request that needs either before it
    is done waits for it, as it would have without the warm-up."""
    started = time.monotonic()
    try:
        warm_term_lookup_if_cached()
    except Exception:
        logger.warning('Failed to warm the HPO term lookup at startup', exc_info=True)
    try:
        init_agents_sdk()
        import lib.agents.chat_agent  # noqa: F401
        import lib.tasks.handlers  # noqa: F401
    except Exception:
        logger.warning('Failed to load the agent stack at startup', exc_info=True)
    logger.info('Warmed up in %.1fs', time.monotonic() - started)


app = FastAPI(title='PDF Extracting Jobs API', lifespan=lifespan)

# Paper files and avatars are served by the routes under "Files" below, which
# require a signed-in user. Nothing under CAA_ROOT is mounted: it also holds
# the SQLite database, its backups and the logs, which a mount of the whole
# root served to anyone until 2026-12-10.
# Parse CORS origins from env (comma-separated)
_cors_origins = [
    origin.strip() for origin in env.CORS_ALLOWED_ORIGINS.split(',') if origin.strip()
]

# Before CORS, so CORS wraps it and a refusal still carries CORS headers.
app.add_middleware(BaseHTTPMiddleware, dispatch=require_requested_with)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,  # Allows cookies to be sent cross-origin
    allow_methods=['*'],  # Allows all HTTP methods (GET, POST, PUT, etc.)
    allow_headers=['*'],  # Allows all headers
)
app.add_middleware(GZipMiddleware, minimum_size=1000)  # Compress responses > 1KB
app.middleware('http')(make_log_request_middleware(logger))  # Logging middleware


@app.get('/status', tags=['health'])
def get_status() -> dict[str, str]:
    return {'status': 'ok'}


@app.post(
    '/auth/register',
    response_model=UserResp,
    status_code=status.HTTP_201_CREATED,
    tags=['auth'],
)
def register_user(
    request: UserCreateRequest, session: Session = Depends(get_session)
) -> Any:
    user = UserDB(
        email=request.email,
        hashed_password=hash_password(secrets.token_urlsafe(16)),
        first_name=request.first_name,
        last_name=request.last_name,
        description_of_use_case=request.description_of_use_case,
        is_active=False,
    )
    session.add(user)
    try:
        session.flush()
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail='A user with this email already exists',
        )
    return user


@app.post('/auth/login', response_model=UserResp, tags=['auth'])
def login(
    request: LoginRequest,
    http_request: Request,
    response: Response,
    session: Session = Depends(get_session),
) -> Any:
    user = session.query(UserDB).filter(UserDB.email == request.email).one_or_none()
    if (
        user is None
        or not user.is_active
        or not verify_password(
            request.password.get_secret_value(), user.hashed_password
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='Incorrect email or password',
        )
    # The session lives only in the HttpOnly cookie; the body is the user, so
    # no script on the page ever holds the token.
    set_auth_cookie(response, http_request, create_access_token(user.id))
    return user


@app.get('/auth/me', response_model=UserResp, tags=['auth'])
def get_me(current_user: UserDB = Depends(get_current_user)) -> Any:
    return current_user


@app.post('/auth/logout', status_code=status.HTTP_204_NO_CONTENT, tags=['auth'])
def logout(response: Response) -> None:
    """Clear the session cookie. Public: signing out after a 401 has no valid
    session to show, and clearing a cookie gives nothing away."""
    clear_auth_cookie(response)


# --- Files ------------------------------------------------------------------
#
# Paper files (PDFs, thumbnails, figure and table images) and avatars, at the
# paths pdf_url, thumbnail_url, the figure image URLs and avatar_url hand out:
# {CAA_ROOT}/documents/... and {CAA_ROOT}/avatars/.... A browser loads them as
# an <img src> or through the PDF viewer, which send the session cookie like
# every other request. StaticFiles still does the serving: byte ranges
# (the PDF viewer reads in pieces), ETags, and refusing paths that leave the
# folder. check_dir=False: a fresh install has neither folder until an upload.
_document_files = StaticFiles(
    directory=Path(env.CAA_ROOT) / 'documents', check_dir=False
)
_avatar_files = StaticFiles(directory=avatars_dir(), check_dir=False)


async def _serve_file(files: StaticFiles, path: str, request: Request) -> Response:
    relative = os.path.normpath(os.path.join(*path.split('/')))
    response = await files.get_response(relative, request.scope)
    if response.status_code in (200, 206):
        # 24 hours; private, since a shared cache must not keep a file that
        # needs a signed-in user. Avatar URLs carry a ?v= cache-buster.
        response.headers['Cache-Control'] = 'private, max-age=86400'
    return response


@app.api_route(
    f'{env.CAA_ROOT}/documents/{{path:path}}',
    methods=['GET', 'HEAD'],
    include_in_schema=False,
)
async def get_document_file(
    path: str, request: Request, _: UserDB = Depends(get_current_user)
) -> Response:
    return await _serve_file(_document_files, path, request)


@app.api_route(
    f'{env.CAA_ROOT}/avatars/{{path:path}}',
    methods=['GET', 'HEAD'],
    include_in_schema=False,
)
async def get_avatar_file(
    path: str, request: Request, _: UserDB = Depends(get_current_user)
) -> Response:
    return await _serve_file(_avatar_files, path, request)


@app.patch('/auth/me', response_model=UserResp, tags=['auth'])
def update_me(
    request: UserSettingsUpdateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Update the signed-in user's own settings.

    Scoped to current_user rather than taking an id: this is self-service, and
    the request model carries only fields a user may change about themselves --
    is_admin, is_active and max_papers are administrative and deliberately
    absent from it.
    """
    if request.notify_on_paper_complete is not None:
        current_user.notify_on_paper_complete = request.notify_on_paper_complete
    session.flush()
    return current_user


@app.put('/auth/me/avatar', response_model=UserResp, tags=['auth'])
async def upload_my_avatar(
    image: UploadFile = File(...),
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Replace the signed-in user's avatar.

    Scoped to current_user like the rest of /auth/me -- there is no id to
    tamper with, so one user cannot overwrite another's image.

    The uploaded content type is not consulted. store_avatar decides validity by
    decoding the bytes with Pillow and re-encoding them as PNG, so a file that
    merely claims to be an image cannot reach disk. That is a stronger check
    than the content_type comparison the paper upload does, and deliberately so:
    this one accepts input that is rendered straight back to other users.
    """
    try:
        store_avatar(current_user.id, await image.read())
    except InvalidAvatarError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    # Written after the file lands, so the column never advertises an avatar
    # that is not on disk. Also cache-busts the URL, whose path never changes.
    current_user.avatar_updated_at = datetime.now(timezone.utc)
    session.flush()
    return current_user


@app.delete('/auth/me/avatar', response_model=UserResp, tags=['auth'])
def delete_my_avatar(
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Drop the signed-in user's avatar, falling back to initials.

    Clearing the column is what makes the avatar disappear, so it happens even
    if no file was found -- that combination means the two had drifted, and the
    column is the one the UI reads.
    """
    delete_avatar(current_user.id)
    current_user.avatar_updated_at = None
    session.flush()
    return current_user


@app.post('/auth/change-password', response_model=UserResp, tags=['auth'])
def change_password(
    request: ChangePasswordRequest,
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    if not verify_password(
        request.current_password.get_secret_value(), current_user.hashed_password
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='Current password is incorrect',
        )
    current_user.hashed_password = hash_password(
        request.new_password.get_secret_value()
    )
    return current_user


@app.put('/papers', response_model=PaperResp, status_code=status.HTTP_201_CREATED)
def put_paper(
    gene_symbol: str = Form(...),
    uploaded_file: UploadFile = File(...),
    supplement_file: UploadFile | None = File(None),
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    if uploaded_file.content_type != 'application/pdf':
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='Only PDF files are allowed'
        )
    valid_supplement_types = {
        'application/pdf',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    }
    if supplement_file and supplement_file.content_type not in valid_supplement_types:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='Only PDF, DOCX, or XLSX files are allowed for supplements',
        )
    gene = session.execute(
        select(GeneDB).where(GeneDB.symbol == gene_symbol)
    ).scalar_one_or_none()
    if not gene:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f'Gene {gene_symbol} not found',
        )
    main_content = uploaded_file.file.read()

    if current_user.max_papers <= 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='Paper upload limit reached',
        )

    paper_db = PaperDB.from_content(main_content)
    paper_db.gene_id = gene.id
    paper_db.filename = uploaded_file.filename or ''
    paper_db.updated_by_user_id = current_user.id
    # In SQL, not current_user.max_papers - 1: an admin's grant committed
    # while this upload ran would otherwise be overwritten by the value this
    # request read before it.
    current_user.max_papers = UserDB.max_papers - 1  # type: ignore[assignment]
    session.add(paper_db)
    try:
        # Create initial PDF_PARSING task
        task = TaskDB(
            paper_id=paper_db.id,
            type=TaskType.PDF_PARSING,
            status=TaskStatus.PENDING,
            updated_by_user_id=current_user.id,
        )
        paper_db.tasks.append(task)
        session.flush()

        document_raw_path(paper_db.id).parent.mkdir(parents=True, exist_ok=True)
        with open(document_raw_path(paper_db.id), 'wb') as f:
            f.write(main_content)
        with open(document_thumbnail_path(paper_db.id), 'wb') as fp:
            fp.write(pdf_first_page_to_thumbnail_pymupdf_bytes(main_content))

        if supplement_file:
            document_raw_path(paper_db.id, supplement=True).parent.mkdir(
                parents=True, exist_ok=True
            )
            supplement_content = supplement_file.file.read()
            if (
                supplement_file.content_type
                == 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
            ):
                paper_db.supplement_format = FileFormat.DOCX
            elif (
                supplement_file.content_type
                == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            ):
                paper_db.supplement_format = FileFormat.XLSX
            else:
                paper_db.supplement_format = FileFormat.PDF
            with open(
                document_raw_path(
                    paper_db.id,
                    supplement=True,
                    file_format=paper_db.supplement_format.value,
                ),
                'wb',
            ) as f:
                f.write(supplement_content)
        # We fill in these counts for the response, they are not persisted to DB.
        paper_db.patient_count = len(paper_db.patients)
        paper_db.proband_count = len(
            [
                p
                for p in paper_db.patients
                if p.proband_status == ProbandStatus.Proband.value
            ]
        )
        paper_db.variant_count = len(paper_db.variants)
        paper_db.patient_variant_occurrences_count = len(
            paper_db.patient_variant_occurrences
        )
        return _paper_to_resp(paper_db, session)
    except IntegrityError:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail='Paper with this content already exists',
        )


def _track_stats() -> list[TrackDurationStat]:
    """The pipeline's tracks, structurally -- which task types belong to which,
    and where each sits in the pipeline's ordering. No historical timing data:
    a track's typical wall-clock duration can't be measured reliably once a
    single task within it can be re-run on its own (see the "Where we are"
    note on this), so nothing here tries to estimate one anymore.
    """
    return [
        TrackDurationStat(
            id=track.id,
            label=track.label,
            task_types=list(track.task_types),
            stage=track.stage,
        )
        for track in PIPELINE_TRACKS
    ]


@app.get('/papers/active', response_model=list[ActivePaperResp], tags=['papers'])
def list_active_papers(
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Papers with pipeline work in flight, for the header's activity indicator.

    Separate from GET /papers with a filter because that one computes a status
    for every paper before anything could be filtered on it -- the same cost as
    returning all of them. This starts from tasks instead, where status is
    indexed, so it reads a handful of rows rather than 94 papers. That
    matters: this is the one endpoint the UI polls.

    Both non-terminal states count, which is the whole of the task lifecycle
    before a handler finishes:

      PENDING  enqueued, not yet claimed. The scheduler polls every 5s, and
               with PDF parsing limited to one at a time a second paper waits
               here for the length of the first paper's parse.
      RUNNING  a handler is executing it.

    Matching only RUNNING -- which this did at first -- left a paper the user
    had just queued reading as idle, because PENDING is where it spends the
    wait.
    """
    active_paper_ids = [
        row[0]
        for row in session.query(TaskDB.paper_id)
        .filter(TaskDB.status.in_(ACTIVE_STATUSES))
        .distinct()
    ]
    if not active_paper_ids:
        return []
    # Per task type, for the popover's collapsed rows (see ActivePaperResp).
    # Grouped in SQL and only over the papers in flight, so the polled route
    # still reads a few rows per paper rather than every task.
    counts: dict[int, dict[TaskType, TaskTypeCounts]] = defaultdict(dict)
    for paper_id, task_type, task_status, n in (
        session.query(TaskDB.paper_id, TaskDB.type, TaskDB.status, func.count())
        .filter(TaskDB.paper_id.in_(active_paper_ids))
        .group_by(TaskDB.paper_id, TaskDB.type, TaskDB.status)
    ):
        entry = counts[paper_id].setdefault(
            task_type, TaskTypeCounts(type=task_type, total=0)
        )
        entry.total += n
        if task_status == TaskStatus.RUNNING:
            entry.running += n
        elif task_status == TaskStatus.COMPLETED:
            entry.completed += n
        elif task_status == TaskStatus.FAILED:
            entry.failed += n
    return [
        ActivePaperResp(**dict(summary), task_counts=list(counts[summary.id].values()))
        for summary in _paper_summaries(session, active_paper_ids)
    ]


@app.get('/stats', response_model=TaskStatsResp, tags=['stats'])
def get_task_stats(
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """The pipeline's structure: which task types group into which track.

    A caller uses this alongside a paper's own task list to work out progress
    live from real task status -- not from a historical time estimate, which
    can't be measured reliably once a single task can be re-run on its own
    without disturbing the rest of the pipeline.
    """
    return TaskStatsResp(tracks=_track_stats())


@app.get('/users', response_model=list[UserSummaryResp], tags=['users'])
def list_users(
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Every active account, for pickers that must offer someone who hasn't
    touched a paper yet -- unlike GET /papers/collaborators, which is scoped to
    people who have."""
    users = session.query(UserDB).filter(UserDB.is_active.is_(True)).all()
    return sorted(
        (UserSummaryResp.model_validate(user) for user in users),
        key=lambda u: u.name.lower(),
    )


def _user_for_admin(session: Session, user_id: int) -> UserDB:
    user = session.get(UserDB, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='User not found'
        )
    return user


@app.get('/admin/users', response_model=list[UserAdminResp], tags=['admin'])
def list_users_for_admin(
    session: Session = Depends(get_session),
    _admin: UserDB = Depends(get_current_admin),
) -> Any:
    """Every account, active or not, with its upload allowance."""
    users = session.query(UserDB).all()
    return sorted(
        users,
        key=lambda u: (f'{u.first_name} {u.last_name}'.strip() or u.email).lower(),
    )


@app.post(
    '/admin/users/{user_id}/paper-grant', response_model=UserAdminResp, tags=['admin']
)
def grant_papers(
    user_id: int,
    request: PaperGrantRequest,
    session: Session = Depends(get_session),
    admin: UserDB = Depends(get_current_admin),
) -> Any:
    """Add uploads to what a user has left. A grant adds rather than sets, so
    it never takes away uploads the user had, and it is applied in SQL so an
    upload finishing at the same moment is not lost either way."""
    user = _user_for_admin(session, user_id)
    session.execute(
        update(UserDB)
        .where(UserDB.id == user_id)
        .values(max_papers=UserDB.max_papers + request.papers)
    )
    session.refresh(user)
    logger.info(
        'Admin %s granted %s paper uploads to user %s (now %s remaining)',
        admin.id,
        request.papers,
        user_id,
        user.max_papers,
    )
    return user


@app.post(
    '/admin/users/{user_id}/activate', response_model=UserAdminResp, tags=['admin']
)
def activate_user_account(
    user_id: int,
    session: Session = Depends(get_session),
    admin: UserDB = Depends(get_current_admin),
) -> Any:
    """Activate a pending account and email its owner a temporary password.

    The password goes only into the email; the response is the account row,
    so the admin never sees it. The email is sent before the row changes, so
    a failed send leaves the account pending, to be activated again.
    """
    user = _user_for_admin(session, user_id)
    try:
        activate_account(user)
    except ActivationError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except (smtplib.SMTPException, OSError) as exc:
        logger.exception('Activation email to user %s failed', user_id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail='The activation email could not be sent; the account is '
            'still pending',
        ) from exc
    session.flush()
    logger.info('Admin %s activated user %s', admin.id, user_id)
    return user


@app.get('/users/{user_id}/avatar')
def get_user_avatar(
    user_id: int, _: UserDB = Depends(get_current_user)
) -> FileResponse:
    """Serve any user's avatar image to a signed-in user.

    Backs UserSummaryResp.avatar_url, which every avatar rendered for someone
    other than the signed-in user resolves through (collaborators, the
    worked-on-by filter, the review-assignee picker) -- unlike UserResp's,
    which points at the avatar file route.

    Cached privately for 24 hours like the other files: the URL carries
    avatar_updated_at as a cache-busting query parameter, so a fresh upload
    is a new URL rather than stale content served from cache.
    """
    path = avatar_path(user_id)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='No avatar')
    return FileResponse(
        path,
        media_type='image/png',
        headers={'Cache-Control': 'private, max-age=86400'},
    )


@app.get('/papers/collaborators', response_model=list[UserSummaryResp])
def list_paper_collaborators(
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Everyone who has touched at least one paper.

    Backs the "worked on by" filter, whose options must be the full set of
    people regardless of which papers are currently listed -- deriving them from
    a filtered response would shrink the options to whoever is already visible.

    Not GET /users: this is the set that can usefully filter something, which is
    5 of 9 accounts on dev, and it exposes only UserSummaryResp rather than
    account fields.

    **Must stay above /papers/{paper_id}.** FastAPI matches in declaration
    order, so the parameterised route would otherwise take 'collaborators' as a
    paper_id and 422 trying to parse it as an int -- an int annotation narrows
    validation, not matching. A test covers this.
    """
    touchers = _paper_touchers(session)
    user_ids = {uid for uids in touchers.values() for uid in uids}
    if not user_ids:
        return []
    users = session.query(UserDB).filter(UserDB.id.in_(user_ids)).all()
    return sorted(
        (UserSummaryResp.model_validate(user) for user in users),
        key=lambda u: u.name.lower(),
    )


@app.get('/papers/{paper_id}', response_model=PaperResp)
def get_paper(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    paper_db = (
        session.query(PaperDB)
        .options(
            selectinload(PaperDB.gene),
            selectinload(PaperDB.tasks),
            selectinload(PaperDB.patients),
            selectinload(PaperDB.variants),
            selectinload(PaperDB.patient_variant_occurrences),
        )
        .filter(PaperDB.id == paper_id)
        .one_or_none()
    )
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    paper_db.patient_count = len(paper_db.patients)
    paper_db.proband_count = len(
        [
            p
            for p in paper_db.patients
            if p.proband_status == ProbandStatus.Proband.value
        ]
    )
    paper_db.variant_count = len(paper_db.variants)
    paper_db.patient_variant_occurrences_count = len(
        paper_db.patient_variant_occurrences
    )
    return _paper_to_resp(paper_db, session)


@app.delete('/papers/{paper_id}', status_code=status.HTTP_204_NO_CONTENT)
def delete_paper(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> None:
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        return

    # Everything on disk for the paper: uploads, parse, thumbnail, snapshots.
    paper_directory = document_paper_dir(paper_id)
    if paper_directory.exists():
        shutil.rmtree(paper_directory)

    record_deletion(
        session,
        paper_id=paper_db.id,
        entity_type='paper',
        entity_id=paper_db.id,
        identifier_snapshot=paper_db.title or paper_db.doi or f'paper {paper_db.id}',
        editor=current_user,
    )
    session.delete(paper_db)
    session.flush()


@app.get('/papers/{paper_id}/snapshots', response_model=list[SnapshotMeta])
def get_paper_snapshots(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    paper_db = session.get(PaperDB, paper_id)
    if paper_db is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    snapshots = list_snapshots(paper_id, session)
    if snapshots:
        state_hash = current_state_hash(paper_id, paper_db, session)
        for snapshot in snapshots:
            snapshot.matches_current = snapshot.state_hash == state_hash
    return snapshots


@app.post('/papers/{paper_id}/reset', response_model=PaperResetResp)
def reset_paper(
    paper_id: int,
    request: PaperResetRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    paper_db = session.get(PaperDB, paper_id)
    if paper_db is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    busy = paper_busy_message(session, paper_id, 'restoring a snapshot')
    if busy:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=busy)
    try:
        applied = restore_snapshot(
            paper_id, request.snapshot_name, session, current_user
        )
    except InvalidSnapshotNameError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except SnapshotNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except SnapshotIncompatibleError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    if applied:
        # Bulk deletes/inserts bypass the identity map; expire so the response
        # below reads the restored rows, not stale in-session objects.
        session.expire_all()
    return {'changed': applied, 'paper': get_paper(paper_id, session)}


@app.patch('/papers/{paper_id}', response_model=PaperResp)
def update_paper(
    paper_id: int,
    patch_request: PaperUpdateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    paper_db = (
        session.query(PaperDB)
        .options(
            selectinload(PaperDB.gene),
            selectinload(PaperDB.tasks),
            selectinload(PaperDB.patients),
            selectinload(PaperDB.variants),
            selectinload(PaperDB.patient_variant_occurrences),
        )
        .filter(PaperDB.id == paper_id)
        .one_or_none()
    )

    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    previous_disease_name = paper_db.disease_name
    patch_request.apply_to(paper_db, current_user, session)
    # Disease MONDO fields are computed from the free-text disease name. Clear
    # them on manual text edits so clients never see a match for stale text.
    if (
        'disease_name' in patch_request.model_fields_set
        and paper_db.disease_name != previous_disease_name
    ):
        paper_db.mondo_id = None
        paper_db.mondo_term = None
        paper_db.mondo_match_context = None
    paper_db.patient_count = len(paper_db.patients)
    paper_db.proband_count = len(
        [
            p
            for p in paper_db.patients
            if p.proband_status == ProbandStatus.Proband.value
        ]
    )
    paper_db.variant_count = len(paper_db.variants)
    paper_db.patient_variant_occurrences_count = len(
        paper_db.patient_variant_occurrences
    )
    return _paper_to_resp(paper_db, session)


@app.patch('/papers/{paper_id}/review', response_model=PaperResp)
def update_paper_review(
    paper_id: int,
    request: PaperReviewUpdateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Assign, start, complete or unassign a paper's curation review.

    Separate from PATCH /papers/{paper_id}: review status is a workflow the
    team manages, not paper metadata a curator edits, and it does not touch
    updated_by_user_id -- assigning a paper to someone else should not read as
    "last edited by" whoever made the assignment.
    """
    paper_db = (
        session.query(PaperDB)
        .options(
            selectinload(PaperDB.gene),
            selectinload(PaperDB.tasks),
            selectinload(PaperDB.patients),
            selectinload(PaperDB.variants),
            selectinload(PaperDB.patient_variant_occurrences),
        )
        .filter(PaperDB.id == paper_id)
        .one_or_none()
    )
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    assignee_ids = set(request.assignee_user_ids)
    assignees = (
        session.query(UserDB).filter(UserDB.id.in_(assignee_ids)).all()
        if assignee_ids
        else []
    )
    if len(assignees) != len(assignee_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Assignee not found'
        )
    paper_db.review_status = request.review_status
    paper_db.review_assignees = assignees
    # Sessions do not autoflush, and the list endpoint reads the association
    # table directly rather than through this relationship.
    session.flush()
    paper_db.patient_count = len(paper_db.patients)
    paper_db.proband_count = len(
        [
            p
            for p in paper_db.patients
            if p.proband_status == ProbandStatus.Proband.value
        ]
    )
    paper_db.variant_count = len(paper_db.variants)
    paper_db.patient_variant_occurrences_count = len(
        paper_db.patient_variant_occurrences
    )
    return _paper_to_resp(paper_db, session)


@contextmanager
def edit_errors() -> Iterator[None]:
    """Answer an EditError with its HTTP status."""
    try:
        yield
    except EditError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def _touch_paper(session: Session, paper_id: int, editor: UserDB | None) -> None:
    """Propagate a child-entity edit up to the parent paper's modification
    attribution. Editing a nested entity (variant, patient, family, ...) does not
    otherwise touch the paper row, so the dashboard's "last modified by" reflects
    whoever last edited anything belonging to the paper. No-op for machine writes
    (``editor is None``). ``updated_at`` is set explicitly so it bumps even when the
    same user edits twice (``onupdate`` would not fire on an unchanged FK value)."""
    if editor is None:
        return
    paper_db = session.get(PaperDB, paper_id)
    if paper_db is None:
        return
    paper_db.updated_by_user_id = editor.id
    paper_db.updated_at = func.now()


def _count_by_paper(
    session: Session, paper_id: Any, row_id: Any, where: Any = None
) -> dict[int, int]:
    """{paper_id: row count} from one grouped COUNT.

    Used instead of loading the rows and calling len() on them: the previous
    version selectinload'ed patients, variants and occurrences purely to measure
    their length, and none of those objects were ever serialised -- the response
    carries only the counts.

    `where` narrows what is counted, for a subset like probands among patients.
    """
    query = session.query(paper_id, func.count(row_id))
    if where is not None:
        query = query.filter(where)
    rows = query.group_by(paper_id).all()
    return {pid: n for pid, n in rows}


# Every table that records which user last touched a row *and* links straight to
# a paper. segregation_analysis_computed is deliberately absent: it reaches a
# paper only through a family, and it carries no human edits today.
#
# Measured on dev, the distinct (paper, user) pairs come almost entirely from
# two of these -- tasks 35, papers 27 -- against patients 3, families 2, and
# zero from variants or phenotypes. The latter are included anyway because they
# are where curation edits will land as the UI grows, not because they carry
# weight now.
_TOUCH_SOURCES: list[tuple[Any, Any]] = [
    (PaperDB.id, PaperDB.updated_by_user_id),
    (TaskDB.paper_id, TaskDB.updated_by_user_id),
    (PatientDB.paper_id, PatientDB.updated_by_user_id),
    (VariantDB.paper_id, VariantDB.updated_by_user_id),
    (PhenotypeDB.paper_id, PhenotypeDB.updated_by_user_id),
    (FamilyDB.paper_id, FamilyDB.updated_by_user_id),
]


def _paper_touchers(session: Session) -> dict[int, list[int]]:
    """{paper_id: [user_id, ...]} for every user who has touched each paper.

    One UNION rather than six queries, and DISTINCT in the database rather than
    deduping in Python -- tasks alone holds ~5k attributed rows on dev but only
    ~35 distinct (paper, user) pairs, so nearly all of that collapses before it
    crosses the wire.

    "Touched" is deliberately broader than papers.updated_by_user_id, which
    PATCH overwrites and so means last editor rather than everyone involved.
    """
    selects = [
        select(paper_col.label('paper_id'), user_col.label('user_id')).where(
            user_col.is_not(None)
        )
        for paper_col, user_col in _TOUCH_SOURCES
    ]
    rows = session.execute(union(*selects)).all()

    touchers: dict[int, list[int]] = defaultdict(list)
    for paper_id, user_id in rows:
        touchers[paper_id].append(user_id)
    return touchers


def _paper_summaries(
    session: Session, paper_ids: list[int] | None = None
) -> list[PaperSummaryResp]:
    """Build PaperSummaryResp for every paper, or just the ones named.

    Shared by the list endpoint and the activity indicator so the two cannot
    disagree about what a paper summary contains -- they render the same card.
    """
    patient_counts = _count_by_paper(session, PatientDB.paper_id, PatientDB.id)
    proband_counts = _count_by_paper(
        session,
        PatientDB.paper_id,
        PatientDB.id,
        where=PatientDB.proband_status == ProbandStatus.Proband.value,
    )
    variant_counts = _count_by_paper(session, VariantDB.paper_id, VariantDB.id)
    occurrence_counts = _count_by_paper(
        session,
        PatientVariantOccurrenceDB.paper_id,
        PatientVariantOccurrenceDB.id,
    )
    open_flag_counts = _count_by_paper(
        session, FlagDB.paper_id, FlagDB.id, where=FlagDB.resolved_at.is_(None)
    )
    signoff_by_paper = signoff_progress_by_paper(session)

    # The badge only asks which statuses a paper has, so DISTINCT lets SQLite
    # answer from the (paper_id, status) index with a few rows per paper
    # instead of every task row: 11k rows on dev, and walking them was over
    # half of this route's time on an e2-medium.
    task_statuses: dict[int, list[TaskStatus]] = defaultdict(list)
    for paper_id, task_status in session.query(
        TaskDB.paper_id, TaskDB.status
    ).distinct():
        task_statuses[paper_id].append(task_status)
    tasks_changed_at: dict[int, datetime] = {
        paper_id: changed
        for paper_id, changed in session.query(
            TaskDB.paper_id, func.max(TaskDB.updated_at)
        )
        .group_by(TaskDB.paper_id)
        .all()
    }

    touchers = _paper_touchers(session)
    # Resolved in one pass: there are a handful of users and each appears on
    # many papers, so a lookup beats a per-paper join.
    users = {
        user.id: UserSummaryResp.model_validate(user)
        for user in session.query(UserDB).all()
    }

    assignee_ids: dict[int, list[int]] = defaultdict(list)
    for paper_id, user_id in session.query(
        paper_review_assignees.c.paper_id, paper_review_assignees.c.user_id
    ):
        assignee_ids[paper_id].append(user_id)

    query = session.query(PaperDB).options(selectinload(PaperDB.gene))
    if paper_ids is not None:
        if not paper_ids:
            return []
        query = query.filter(PaperDB.id.in_(paper_ids))

    return [
        PaperSummaryResp(
            id=paper.id,
            gene_symbol=paper.gene.symbol,
            collaborators=[
                users[uid] for uid in touchers.get(paper.id, []) if uid in users
            ],
            filename=paper.filename,
            title=paper.title,
            first_author=paper.first_author,
            journal_name=paper.journal_name,
            tags=[PaperTag(tag) for tag in paper.tags],
            updated_at=paper.updated_at,
            status=summarize_paper_task_status(task_statuses.get(paper.id, [])),
            disease_name=paper.disease_name,
            pmid=paper.pmid,
            updated_by=(
                users.get(paper.updated_by_user_id)
                if paper.updated_by_user_id is not None
                else None
            ),
            review_status=paper.review_status,
            review_assignees=_by_name(
                users[uid] for uid in assignee_ids.get(paper.id, []) if uid in users
            ),
            patient_count=patient_counts.get(paper.id, 0),
            proband_count=proband_counts.get(paper.id, 0),
            variant_count=variant_counts.get(paper.id, 0),
            patient_variant_occurrences_count=occurrence_counts.get(paper.id, 0),
            open_flag_count=open_flag_counts.get(paper.id, 0),
            signoff=signoff_by_paper.get(paper.id, SignoffProgress()),
            tasks_changed_at=tasks_changed_at.get(paper.id),
        )
        for paper in query.all()
    ]


@app.get('/papers', response_model=list[PaperSummaryResp])
def list_papers(
    touched_by: int | None = None,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Summaries for the gene table -- deliberately not the full PaperResp.

    Two things keep this cheap, and both were measured against production (95
    papers, a 4.97 MB response, 0.88s to first byte):

    Tasks are not embedded. They were 90.5% of that payload -- 9,092 objects --
    and the list view reduces them to a single badge per paper. Only the status
    column is read here, so only that column is selected; the full task list is
    fetched per paper from GET /papers/{paper_id}/tasks when its progress popover opens.

    Counts come from grouped COUNTs rather than from len() over eager-loaded
    relationships.

    `touched_by` narrows the list to papers that user has worked on, which backs
    the "My papers" view. It filters rather than paginating, so a user with no
    history gets an empty list -- on dev that is 65 of 95 papers with no human
    toucher at all.
    """
    if touched_by is None:
        return _paper_summaries(session)

    touchers = _paper_touchers(session)
    return _paper_summaries(
        session,
        [pid for pid, user_ids in touchers.items() if touched_by in user_ids],
    )


def _mondo_reasoning_block(
    mondo_id: str | None,
    mondo_term: str | None,
    mondo_match_context: dict | None,
) -> ReasoningBlock[MondoTerm | None]:
    """Reconstruct MONDO response reasoning from flattened DB columns."""
    context = mondo_match_context or {}
    reasoning = context.get('agent_reasoning')
    if not isinstance(reasoning, str) or not reasoning.strip():
        reasoning = 'MONDO linking not yet performed'

    value = (
        MondoTerm(mondo_id=mondo_id, label=mondo_term)
        if mondo_id and mondo_term
        else None
    )
    return ReasoningBlock[MondoTerm | None](
        value=value,
        reasoning=reasoning,
    )


def _mondo_components(
    mondo_match_context: dict | None,
) -> list[MondoComponentMapping]:
    """Extract decomposed disease-text component mappings from stored context.

    The MONDO linker decomposes a disease string into components (e.g. a primary
    disease mapped to MONDO plus a secondary phenotype mapped to HPO) when no
    single MONDO term captures the full text. The flattened ``mondo_id`` /
    ``mondo_term`` columns only carry the primary selection, so the per-component
    mappings are reconstructed here from ``mondo_match_context``.
    """
    context = mondo_match_context or {}
    raw_components = context.get('components') or []
    return [
        MondoComponentMapping.model_validate(component) for component in raw_components
    ]


def _paper_to_resp(row: PaperDB, session: Session) -> PaperResp:
    """Convert PaperDB to PaperResp, including reconstructed MONDO reasoning."""
    from lib.models.paper import PaperType
    from lib.models.patient_variant_occurrences import Inheritance

    resp = PaperResp(
        id=row.id,
        content_hash=row.content_hash,
        gene_symbol=row.gene.symbol,
        filename=row.filename,
        tags=[PaperTag(tag) for tag in row.tags],
        is_paper_relevant=row.is_paper_relevant,
        is_paper_relevant_evidence=_from_storage(
            ReasoningBlock[bool], row.is_paper_relevant_evidence
        )
        if row.is_paper_relevant_evidence
        else None,
        disease_name=row.disease_name,
        disease_name_evidence=_from_storage(
            HumanEvidenceBlock, row.disease_name_evidence
        )
        if row.disease_name_evidence
        else None,
        disease_inheritance_mode=Inheritance(row.disease_inheritance_mode)
        if row.disease_inheritance_mode
        else None,
        disease_inheritance_mode_evidence=_from_storage(
            HumanEvidenceBlock, row.disease_inheritance_mode_evidence
        )
        if row.disease_inheritance_mode_evidence
        else None,
        mondo=_mondo_reasoning_block(
            row.mondo_id,
            row.mondo_term,
            row.mondo_match_context,
        ),
        mondo_components=_mondo_components(row.mondo_match_context),
        updated_at=row.updated_at,
        updated_by_user_id=row.updated_by_user_id,
        updated_by=_user_summary(row.updated_by),
        review_status=row.review_status,
        review_assignees=_by_name(
            UserSummaryResp.model_validate(user) for user in row.review_assignees
        ),
        tasks=[
            TaskResp.model_validate(task, from_attributes=True) for task in row.tasks
        ],
        patient_count=row.patient_count,
        proband_count=row.proband_count,
        variant_count=row.variant_count,
        patient_variant_occurrences_count=row.patient_variant_occurrences_count,
        signoff=signoff_progress(session, row.id),
        title=row.title,
        first_author=row.first_author,
        journal_name=row.journal_name,
        abstract=row.abstract,
        publication_year=row.publication_year,
        doi=row.doi,
        pmid=row.pmid,
        pmcid=row.pmcid,
        paper_types=[PaperType(paper_type) for paper_type in row.paper_types],
    )
    _attach_edit_history(resp, latest_edits_for(session, row), row)
    return resp


@app.get('/papers/{paper_id}/tasks', response_model=list[TaskResp])
def list_tasks(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    tasks = (
        session.query(TaskDB)
        .options(selectinload(TaskDB.updated_by))
        .filter(TaskDB.paper_id == paper_id)
        .order_by(TaskDB.id)
        .all()
    )
    return tasks


def _prepare_rerun(
    session: Session,
    paper_id: int,
    task_type: TaskType,
    skip_successors: bool,
    user_id: int,
) -> None:
    """Everything that must happen before a user-triggered re-run of
    ``task_type`` is queued, shared by the task and flag endpoints."""
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )

    # See paper_busy_message: re-running mid-pipeline snapshots a state that
    # can't be cleanly restored and races the run still in flight.
    busy = paper_busy_message(session, paper_id, 're-running')
    if busy:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=busy)

    # A rerun's handlers delete-and-recreate rows from scratch, which would
    # otherwise silently discard any manual edit made since the last snapshot
    # (pipeline-completion snapshots don't capture edits made afterward).
    # Fires regardless of skip_successors -- even a single scoped rerun
    # deletes and recreates rows for that scope.
    write_snapshot_safe(
        session, paper_id, description=f'Before re-run: {task_type.label}'
    )
    # The person who asked for this run is the one to email when it finishes.
    notify_on_next_completion(session, paper_id, user_id)

    # Clear the previous run's downstream rows first. Their COMPLETED status is
    # what the fan-in readiness gates read, and left in place it lets a successor
    # start against state this re-run is about to replace -- see
    # invalidate_descendants. Skipped when the caller asked for this task alone,
    # since nothing downstream will run.
    if not skip_successors:
        invalidate_descendants(session, paper_id, task_type)


@app.post('/papers/{paper_id}/tasks', response_model=list[TaskResp])
def create_task(
    paper_id: int,
    request: TaskCreateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    # Before the re-run's snapshot and clean-up: a scope the step cannot run
    # over, or a row of another paper, is refused with nothing changed.
    try:
        check_task_scope(
            session,
            paper_id,
            request.type,
            family_id=request.family_id,
            patient_id=request.patient_id,
            variant_id=request.variant_id,
            phenotype_id=request.phenotype_id,
            patient_variant_occurrence_id=request.patient_variant_occurrence_id,
        )
    except TaskScopeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    _prepare_rerun(
        session, paper_id, request.type, request.skip_successors, current_user.id
    )

    if (
        request.family_id is None
        and request.patient_id is None
        and request.variant_id is None
        and request.phenotype_id is None
        and request.patient_variant_occurrence_id is None
    ):
        tasks = enqueue_all_instances(
            session,
            paper_id=paper_id,
            task_type=request.type,
            skip_successors=request.skip_successors,
            additional_context=request.additional_context,
            updated_by_user_id=current_user.id,
            budget_model=request.budget_model,
        )
    else:
        task = enqueue_task(
            session,
            paper_id=paper_id,
            task_type=request.type,
            family_id=request.family_id,
            patient_id=request.patient_id,
            variant_id=request.variant_id,
            phenotype_id=request.phenotype_id,
            patient_variant_occurrence_id=request.patient_variant_occurrence_id,
            skip_successors=request.skip_successors,
            additional_context=request.additional_context,
            updated_by_user_id=current_user.id,
            budget_model=request.budget_model,
        )
        tasks = [task]
    return tasks


@app.get('/papers/{paper_id}/chat/messages', response_model=list[ChatMessageResp])
def list_chat_messages(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    return (
        session.query(ChatMessageDB)
        .options(selectinload(ChatMessageDB.created_by))
        .filter(ChatMessageDB.paper_id == paper_id)
        .order_by(ChatMessageDB.id)
        .all()
    )


@app.post('/papers/{paper_id}/chat/messages', response_model=ChatMessageResp)
async def send_chat_message(
    paper_id: int,
    request: ChatMessageCreateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Post a chat message and get the assistant's reply.

    One Runner.run() call per message, on the paper's own SQLiteSession
    (chat_session) -- the model itself decides whether to answer in prose or
    call queue_task, exactly as the deleted chat_routing_agent did. A queued
    task's confirmation is stored verbatim as the assistant's reply rather
    than whatever the model additionally says, so the visible message always
    matches what actually happened.
    """
    # Imported here, not at the top: the agent stack (litellm, the agents SDK,
    # every task handler) is most of the API's import time, and the API is
    # down for as long as it takes to start on a deploy. lifespan() loads it
    # in the background once the API is answering (warm_in_background).
    from agents import Runner

    from lib.agents.chat_agent import (
        ChatReply,
        ChatRunContext,
        build_paper_chat_context,
        make_chat_agent,
    )
    from lib.tasks.agent_session import chat_session, closing_sessions
    from lib.tasks.handlers import log_run_metrics, paper_citation_texts

    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )

    user_message = ChatMessageDB(
        paper_id=paper_id,
        role=ChatRole.USER,
        content=request.message,
        created_by_user_id=current_user.id,
    )
    session.add(user_message)
    # Committed before the agent runs, not flushed: a flushed insert holds
    # SQLite's one write lock on this connection for the whole run, and the
    # queue_task tool writes through a connection of its own, so every queue
    # from chat failed with "database is locked" (paper 127, 2026-11-06). The
    # commit also keeps the user's message when the model call fails.
    session.commit()

    init_agents_sdk()  # before any Runner.run; the warm-up may not have run yet
    context = build_paper_chat_context(paper_id)
    run_context = ChatRunContext()
    with closing_sessions():
        result = await Runner.run(
            make_chat_agent(paper_id, current_user.id),
            f'PAPER CONTEXT:\n{context}\n\nUser: {request.message}',
            session=chat_session(paper_id),
            context=run_context,
        )
    log_run_metrics('CHAT', result, paper_id=paper_id)
    output = result.final_output
    proposal: ChatProposal | None = None
    if run_context.confirmation:
        reply = run_context.confirmation
    elif isinstance(output, ChatReply) and output.edits:
        said = _exchange_messages(
            session, paper_id, user_message.id, output.request_messages
        )
        # The paper's text is read only to place a curator's quote.
        quoted = any(edit.quote for edit in output.edits)
        reply, proposal = propose(
            session,
            paper_id,
            output.edits,
            paper_citation_texts(paper_id) if quoted else {},
            CuratorWords(said='\n'.join(said), note=curator_note(output.note, said)),
        )
    elif isinstance(output, ChatReply):
        reply = output.message
    else:
        reply = str(output)

    assistant_message = ChatMessageDB(
        paper_id=paper_id,
        role=ChatRole.ASSISTANT,
        content=reply,
    )
    if proposal is not None:
        # The curator's own words are the note on every edit it applies.
        assistant_message.proposal = proposal.model_dump(mode='json')
        assistant_message.proposal_status = ProposalStatus.PENDING.value
    session.add(assistant_message)
    session.flush()
    return assistant_message


EXCHANGE_MESSAGES = 5


def _exchange_messages(
    session: Session, paper_id: int, up_to_id: int, count: int
) -> list[str]:
    """The curator's messages that led to this reply's edits, oldest first:
    the last ``count`` of them, as the model judged the request to span (a
    cancelled proposal, then "try again", is still the same request; an
    earlier unrelated question is not), never past the chat's last applied
    proposal and at most the last few. They are the edits' history and where
    a quote may come from."""
    last_applied = (
        session.query(func.max(ChatMessageDB.id))
        .filter(
            ChatMessageDB.paper_id == paper_id,
            ChatMessageDB.proposal_status == ProposalStatus.APPLIED.value,
        )
        .scalar()
    )
    rows = (
        session.query(ChatMessageDB.content)
        .filter(
            ChatMessageDB.paper_id == paper_id,
            ChatMessageDB.role == ChatRole.USER,
            ChatMessageDB.id <= up_to_id,
            ChatMessageDB.id > (last_applied or 0),
        )
        .order_by(ChatMessageDB.id.desc())
        .limit(min(count, EXCHANGE_MESSAGES))
        .all()
    )
    return [content for (content,) in reversed(rows)]


def _pending_proposal(
    session: Session, paper_id: int, message_id: int
) -> tuple[ChatMessageDB, ChatProposal]:
    message = (
        session.query(ChatMessageDB)
        .filter(ChatMessageDB.id == message_id, ChatMessageDB.paper_id == paper_id)
        .one_or_none()
    )
    if message is None or message.proposal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Proposal not found'
        )
    if message.proposal_status != ProposalStatus.PENDING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'These changes were already {message.proposal_status}.',
        )
    return message, ChatProposal.model_validate(message.proposal)


def _resolve_proposal(
    message: ChatMessageDB,
    proposal: ChatProposal,
    outcome: ProposalStatus,
    user: UserDB,
) -> None:
    proposal.resolved_by_user_id = user.id
    proposal.resolved_by_name = f'{user.first_name} {user.last_name}'.strip()
    message.proposal = proposal.model_dump(mode='json')
    message.proposal_status = outcome.value
    message.proposal_resolved_at = datetime.now(timezone.utc)


@app.post(
    '/papers/{paper_id}/chat/messages/{message_id}/apply',
    response_model=ChatMessageResp,
)
def apply_chat_proposal(
    paper_id: int,
    message_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Make the direct edits a chat reply proposed, as the curator who pressed
    Apply: all of them, through the same functions as the paper page's forms
    (lib.api.direct_edits), or none if one no longer applies. Refused while a
    task is running on the paper, since a running extraction could write over
    the edits as it finishes."""
    message, proposal = _pending_proposal(session, paper_id, message_id)
    busy = paper_busy_message(session, paper_id, 'applying changes')
    if busy:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=busy)
    try:
        apply_edits(session, paper_id, proposal, current_user)
    except EditError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'Nothing was changed: {exc.detail}. The paper may have '
            'changed since these edits were proposed; ask again in the chat.',
        ) from exc
    _resolve_proposal(message, proposal, ProposalStatus.APPLIED, current_user)
    _touch_paper(session, paper_id, current_user)
    session.commit()
    session.refresh(message)
    return message


@app.post(
    '/papers/{paper_id}/chat/messages/{message_id}/cancel',
    response_model=ChatMessageResp,
)
def cancel_chat_proposal(
    paper_id: int,
    message_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Turn down the direct edits a chat reply proposed; nothing is changed."""
    message, proposal = _pending_proposal(session, paper_id, message_id)
    _resolve_proposal(message, proposal, ProposalStatus.CANCELLED, current_user)
    session.commit()
    session.refresh(message)
    return message


@app.delete('/papers/{paper_id}/chat/messages', status_code=status.HTTP_204_NO_CONTENT)
async def clear_chat_messages(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> None:
    """Reset a paper's chat to a blank slate: no stored messages, no residual
    agent turn history -- the next message starts from just the paper's
    current DB state, same as the old Streamlit 'Clear Chat' button.

    Two operations because this schema splits what the old ConversationDB row
    held in one place: the stored transcript (ChatMessageDB rows) and the
    agent's own turn history (chat_session's SQLiteSession) are cleared
    separately.
    """
    # Imported here, not at the top: see send_chat_message.
    from lib.tasks.agent_session import chat_session, closing_sessions

    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        return

    session.query(ChatMessageDB).filter(ChatMessageDB.paper_id == paper_id).delete()
    session.flush()
    with closing_sessions():
        await chat_session(paper_id).clear_session()


def _user_summary(user: UserDB | None) -> UserSummaryResp | None:
    return UserSummaryResp.model_validate(user) if user else None


def _by_name(users: Iterable[UserSummaryResp]) -> list[UserSummaryResp]:
    """A paper's assignees in one order wherever they are listed."""
    return sorted(users, key=lambda user: (user.name.lower(), user.id))


def _decode_edit_value(raw: str | None, current_value: Any) -> Any:
    """Decode a JSON-encoded old_value from the edits table, coerced to match
    ``current_value``'s type (e.g. str -> Zygosity) rather than left as the
    plain str/int/bool/list json.loads produces -- HumanEvidenceBlock's
    ``previous_value`` is typed as the field's real type (often a str Enum),
    and a serializer given a raw str where it expects an enum member emits a
    PydanticSerializationUnexpectedValue warning. Falls back to the
    undecorated json.loads result for a type json.loads already produces
    correctly (plain str/int/bool) or that isn't worth coercing (a list)."""
    if raw is None:
        return None
    decoded = json.loads(raw)
    if decoded is not None and current_value is not None:
        try:
            return type(current_value)(decoded)
        except (TypeError, ValueError):
            pass
    return decoded


_Block = TypeVar('_Block', bound=BaseModel)

# Keys a stored evidence/reasoning blob may still carry from before the edits
# table existed (attribution used to be embedded in the JSON). Attribution is
# derived from the edits table at response time only, so these are dropped
# on read rather than trusted.
_DERIVED_BLOCK_KEYS = ATTRIBUTION_FIELDS | {'previous_value', 'manually_entered'}


def _from_storage(block_type: type[_Block], data: dict) -> _Block:
    """Parse a stored evidence/reasoning blob into its response block type."""
    return block_type.model_validate(
        {k: v for k, v in data.items() if k not in _DERIVED_BLOCK_KEYS}
    )


def _set_attribution(
    block: AttributedReasoningBlock[Any] | AttributedEvidenceBlock[Any], edit: EditDB
) -> None:
    block.edited_by_user_id = edit.user_id
    block.edited_by_name = _editor_display_name(edit.user) if edit.user else None
    block.edited_by_is_active = edit.user.is_active if edit.user else None
    block.edited_at = edit.edited_at


def _attach_edit_history(resp: BaseModel, edits: dict[str, EditDB], row: Base) -> None:
    """Fill in edit attribution from the edits table on every attributed block
    of an already-built response. A block is matched to its field's history by
    the response field name with any ``_evidence``/``_reasoning`` suffix
    stripped (e.g. ``identifier_evidence`` -> ``identifier``,
    ``paired_variant_reasoning`` -> ``paired_variant``;
    segregation's fields carry no suffix and match as-is). A list of blocks
    (``testing_methods_evidence``) shares its one field's history. A field
    with no edits row keeps no attribution -- nothing stored is trusted for it.

    For a HumanEvidenceBlock this also fills ``previous_value`` and corrects
    ``value`` itself: the evidence JSON's embedded value is a snapshot from
    extraction/creation time that apply_to's raw-field branch
    (``setattr(obj, field, value)``) never touches, so without this it would
    keep showing the pre-edit value forever. The corrected value is read
    straight off ``row`` -- the ORM object, which always carries the real,
    current column (e.g. ``row.zygosity`` alongside ``row.zygosity_evidence``)
    -- rather than ``resp``, since for segregation analysis the response's
    field *is* the HumanEvidenceBlock itself with no separate sibling scalar."""
    for name, value in resp.__dict__.items():
        candidates = value if isinstance(value, list) else [value]
        blocks = [
            b
            for b in candidates
            if isinstance(b, (AttributedReasoningBlock, AttributedEvidenceBlock))
        ]
        if not blocks:
            continue
        field_name = name.removesuffix('_evidence').removesuffix('_reasoning')
        edit = edits.get(field_name)
        if edit is None:
            continue
        for block in blocks:
            _set_attribution(block, edit)
            if isinstance(block, HumanEvidenceBlock):
                block.previous_value = _decode_edit_value(edit.old_value, block.value)
                block.value = getattr(row, field_name, block.value)


def _family_to_resp(row: FamilyDB, session: Session) -> FamilyResp:
    resp = FamilyResp(
        id=row.id,
        paper_id=row.paper_id,
        identifier=row.identifier,
        identifier_evidence=_from_storage(HumanEvidenceBlock, row.identifier_evidence),
        consanguinity=row.consanguinity,
        consanguinity_evidence=_from_storage(
            HumanEvidenceBlock, row.consanguinity_evidence
        ),
        updated_at=row.updated_at,
        updated_by_user_id=row.updated_by_user_id,
        updated_by=_user_summary(row.updated_by),
    )
    _attach_edit_history(resp, latest_edits_for(session, row), row)
    return resp


def _individual_to_resp(row: PatientDB, session: Session) -> PatientResp:
    resp = PatientResp(
        id=row.id,
        paper_id=row.paper_id,
        identifier=row.identifier,
        identifier_evidence=_from_storage(HumanEvidenceBlock, row.identifier_evidence),
        proband_status=ProbandStatus(row.proband_status),
        proband_status_evidence=_from_storage(
            HumanEvidenceBlock, row.proband_status_evidence
        ),
        sex=SexAtBirth(row.sex),
        sex_evidence=_from_storage(HumanEvidenceBlock, row.sex_evidence),
        age_diagnosis=row.age_diagnosis,
        age_diagnosis_unit=row.age_diagnosis_unit,
        age_diagnosis_evidence=_from_storage(
            HumanEvidenceBlock, row.age_diagnosis_evidence
        ),
        age_report=row.age_report,
        age_report_unit=row.age_report_unit,
        age_report_evidence=_from_storage(HumanEvidenceBlock, row.age_report_evidence),
        age_death=row.age_death,
        age_death_unit=row.age_death_unit,
        age_death_evidence=_from_storage(HumanEvidenceBlock, row.age_death_evidence),
        age_onset=row.age_onset,
        age_onset_unit=row.age_onset_unit,
        age_onset_evidence=_from_storage(HumanEvidenceBlock, row.age_onset_evidence)
        if row.age_onset_evidence
        else None,
        onset_category=OnsetCategory(row.onset_category)
        if row.onset_category
        else None,
        onset_category_evidence=_from_storage(
            HumanEvidenceBlock, row.onset_category_evidence
        )
        if row.onset_category_evidence
        else None,
        country_of_origin=CountryCode(row.country_of_origin),
        country_of_origin_evidence=_from_storage(
            HumanEvidenceBlock, row.country_of_origin_evidence
        ),
        race=Race(row.race),
        race_evidence=_from_storage(HumanEvidenceBlock, row.race_evidence),
        ethnicity=Ethnicity(row.ethnicity),
        ethnicity_evidence=_from_storage(HumanEvidenceBlock, row.ethnicity_evidence),
        ancestry=row.ancestry,
        ancestry_evidence=_from_storage(HumanEvidenceBlock, row.ancestry_evidence)
        if row.ancestry_evidence
        else None,
        affected_status=AffectedStatus(row.affected_status),
        affected_status_evidence=_from_storage(
            HumanEvidenceBlock, row.affected_status_evidence
        ),
        is_obligate_carrier=row.is_obligate_carrier,
        relationship_to_proband=RelationshipToProband(row.relationship_to_proband)
        if row.relationship_to_proband
        else None,
        twin_type=TwinType(row.twin_type) if row.twin_type else None,
        is_obligate_carrier_evidence=_from_storage(
            HumanEvidenceBlock, row.is_obligate_carrier_evidence
        )
        if row.is_obligate_carrier_evidence
        else None,
        relationship_to_proband_evidence=_from_storage(
            HumanEvidenceBlock, row.relationship_to_proband_evidence
        )
        if row.relationship_to_proband_evidence
        else None,
        twin_type_evidence=_from_storage(HumanEvidenceBlock, row.twin_type_evidence)
        if row.twin_type_evidence
        else None,
        updated_at=row.updated_at,
        updated_by_user_id=row.updated_by_user_id,
        updated_by=_user_summary(row.updated_by),
        created_at=row.created_at,
        created_by_user_id=row.created_by_user_id,
        created_by=_user_summary(row.created_by),
        family_id=row.family.id,
        family_identifier=row.family.identifier,
        family_assignment_evidence=_from_storage(
            HumanEvidenceBlock, row.family_assignment_evidence
        ),
    )
    _attach_edit_history(resp, latest_edits_for(session, row), row)
    return resp


@app.get('/papers/{paper_id}/individuals', response_model=list[PatientResp])
def get_individuals(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    patients = (
        session.query(PatientDB)
        .options(
            selectinload(PatientDB.family),
            selectinload(PatientDB.updated_by),
            selectinload(PatientDB.created_by),
        )
        .filter(PatientDB.paper_id == paper_id)
        .order_by(PatientDB.id)
        .all()
    )
    return [_individual_to_resp(p, session) for p in patients]


@app.get('/papers/{paper_id}/families', response_model=list[FamilyResp])
def get_families(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    families = (
        session.query(FamilyDB)
        .options(selectinload(FamilyDB.updated_by))
        .filter(FamilyDB.paper_id == paper_id)
        .order_by(FamilyDB.id)
        .all()
    )
    return [_family_to_resp(f, session) for f in families]


@app.post('/papers/{paper_id}/families', response_model=FamilyResp)
def create_family(
    paper_id: int,
    create_request: FamilyCreateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Create a new family (e.g. to attach a manually added, unassociated patient to)."""
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    family_db = add_family(
        session, paper_id=paper_id, request=create_request, editor=current_user
    )
    _touch_paper(session, paper_id, current_user)
    session.commit()
    session.refresh(family_db)
    return _family_to_resp(family_db, session)


@app.patch('/papers/{paper_id}/families/{family_id}', response_model=FamilyResp)
def update_family(
    paper_id: int,
    family_id: int,
    patch_request: FamilyUpdateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    family_db = (
        session.query(FamilyDB)
        .filter(FamilyDB.id == family_id, FamilyDB.paper_id == paper_id)
        .one_or_none()
    )
    if not family_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Family not found'
        )
    patch_request.apply_to(family_db, current_user, session)
    _touch_paper(session, paper_id, current_user)
    return _family_to_resp(family_db, session)


@app.delete(
    '/papers/{paper_id}/families/{family_id}', status_code=status.HTTP_204_NO_CONTENT
)
def delete_family(
    paper_id: int,
    family_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> None:
    """Delete an empty family. One that still has individuals is refused
    (409): they are deleted first, each as its own edit."""
    with edit_errors():
        remove_family(
            session, paper_id=paper_id, family_id=family_id, editor=current_user
        )
    _touch_paper(session, paper_id, current_user)
    session.commit()


@app.get('/papers/{paper_id}/figures', response_model=list[FigureDescriptionResp])
def get_figures(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """The figures the Figure Description step described, main text first."""
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    return [
        FigureDescriptionResp(
            image_id=figure.image_id,
            is_supplement=figure.is_supplement,
            anchor=make_anchor_id(
                AnchorKind.FIGURE, figure.image_id, figure.is_supplement
            ),
            kinds=[FigureKind(k) for k in figure.kinds],
            caption=figure.caption,
            caption_source=figure.caption_source,
            description=figure.description,
            # image_id is the Docling picture index (the N of figure-N).
            image_url=str(
                document_image_path(
                    paper_id, figure.image_id, supplement=figure.is_supplement
                )
            ),
        )
        for figure in described_figures(session, paper_id)
    ]


def _seg_evidence_block(value: Any, evidence_dict: dict | None) -> HumanEvidenceBlock:
    """Build a segregation evidence block, taking ``value`` from the scalar column
    (the source of truth for edits) and reasoning/citations/note from the JSON block."""
    data = dict(evidence_dict or {})
    data['value'] = value
    return _from_storage(HumanEvidenceBlock, data)


def _segregation_analysis_to_resp(
    family: FamilyDB,
    evidence: SegregationEvidenceDB,
    computed: SegregationAnalysisComputedDB | None,
    session: Session,
) -> SegregationAnalysisResp:
    computed_nested = None
    if computed:
        computed_nested = SegregationAnalysisComputedNestedResp(
            segregation_count=ReasoningBlock.model_validate(
                computed.segregation_count_reasoning
            ),
            affected_count=ReasoningBlock.model_validate(
                computed.affected_count_reasoning
            ),
            unaffected_count=ReasoningBlock.model_validate(
                computed.unaffected_count_reasoning
            ),
            computed_lod_score=ReasoningBlock.model_validate(
                computed.computed_lod_score_reasoning
            ),
            points_assigned=ReasoningBlock.model_validate(
                computed.points_assigned_reasoning
            ),
            meets_minimum_criteria=ReasoningBlock.model_validate(
                computed.meets_minimum_criteria_reasoning
            ),
        )

    resp = SegregationAnalysisResp(
        id=computed.id if computed else evidence.id,
        family_id=family.id,
        extracted_lod_score=_seg_evidence_block(
            evidence.extracted_lod_score, evidence.extracted_lod_score_evidence
        ),
        has_unexplainable_non_segregations=_seg_evidence_block(
            evidence.has_unexplainable_non_segregations,
            evidence.has_unexplainable_non_segregations_evidence,
        ),
        computed=computed_nested,
        updated_at=computed.updated_at if computed else evidence.updated_at,
        updated_by_user_id=evidence.updated_by_user_id,
        updated_by=_user_summary(evidence.updated_by),
    )
    _attach_edit_history(resp, latest_edits_for(session, evidence), evidence)
    return resp


@app.get(
    '/papers/{paper_id}/segregation-analysis',
    response_model=list[SegregationAnalysisResp],
)
def get_segregation_analysis(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    # Get all families with their evidence and computed analysis using join
    rows = (
        session.query(FamilyDB, SegregationEvidenceDB, SegregationAnalysisComputedDB)
        .filter(FamilyDB.paper_id == paper_id)
        .join(SegregationEvidenceDB, FamilyDB.id == SegregationEvidenceDB.family_id)
        .outerjoin(
            SegregationAnalysisComputedDB,
            FamilyDB.id == SegregationAnalysisComputedDB.family_id,
        )
        .all()
    )
    result = [
        _segregation_analysis_to_resp(family, evidence, computed, session)
        for family, evidence, computed in rows
    ]
    return result


@app.patch(
    '/papers/{paper_id}/segregation-analysis/{family_id}',
    response_model=SegregationAnalysisResp,
)
def update_segregation_evidence(
    paper_id: int,
    family_id: int,
    patch_request: SegregationEvidenceUpdateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    row = (
        session.query(FamilyDB, SegregationEvidenceDB)
        .join(SegregationEvidenceDB, FamilyDB.id == SegregationEvidenceDB.family_id)
        .filter(FamilyDB.paper_id == paper_id, FamilyDB.id == family_id)
        .one_or_none()
    )
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail='Segregation evidence not found',
        )
    family, evidence = row
    patch_request.apply_to(evidence, current_user, session)
    _touch_paper(session, paper_id, current_user)
    computed = (
        session.query(SegregationAnalysisComputedDB)
        .filter(SegregationAnalysisComputedDB.family_id == family_id)
        .one_or_none()
    )
    return _segregation_analysis_to_resp(family, evidence, computed, session)


@app.get('/papers/{paper_id}/variants', response_model=list[VariantResp])
def get_variants(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    variants = (
        session.query(VariantDB)
        .options(
            joinedload(VariantDB.harmonized_variant).joinedload(
                HarmonizedVariantDB.updated_by
            ),
            joinedload(VariantDB.annotated_variant),
            selectinload(VariantDB.updated_by),
            selectinload(VariantDB.created_by),
        )
        .filter(VariantDB.paper_id == paper_id)
        .order_by(VariantDB.id)
        .all()
    )
    return [_variant_to_resp(v, session) for v in variants]


def _variant_to_resp(row: VariantDB, session: Session) -> VariantResp:
    """Convert VariantDB to VariantResp, including harmonized and enriched data."""
    hv = row.harmonized_variant
    if hv:
        harmonized = AttributedReasoningBlock[HarmonizedVariantResp | None](
            value=HarmonizedVariantResp(
                gnomad_style_coordinates=hv.gnomad_style_coordinates,
                rsid=hv.rsid,
                caid=hv.caid,
                hgvs_c=hv.hgvs_c,
                hgvs_p=hv.hgvs_p,
                hgvs_g=hv.hgvs_g,
                updated_by_user_id=hv.updated_by_user_id,
                updated_by=_user_summary(hv.updated_by),
            ),
            reasoning=hv.reasoning,
        )
        # All six harmonized fields share this one block (see
        # VariantDetailPanel.tsx's comment on why -- no per-field evidence),
        # so "edited" here means any of them has an edits-table row, and the
        # attribution shown is whichever of those rows is most recent.
        harmonized_edits = latest_edits_for(session, hv)
        if harmonized_edits:
            _set_attribution(
                harmonized, max(harmonized_edits.values(), key=lambda e: e.edited_at)
            )
            assert harmonized.value is not None
            harmonized.value.field_edits = {
                field_name: FieldEditResp(
                    edited_by_user_id=edit.user_id,
                    edited_by_name=_editor_display_name(edit.user)
                    if edit.user
                    else None,
                    edited_by_is_active=edit.user.is_active if edit.user else None,
                    edited_at=edit.edited_at,
                    human_edit_note=edit.note,
                )
                for field_name, edit in harmonized_edits.items()
            }
    else:
        harmonized = AttributedReasoningBlock[HarmonizedVariantResp | None](
            value=None,
            reasoning='Harmonization not yet performed',
        )
    enriched = (
        AnnotatedVariantResp(
            gnomad_style_coordinates=row.annotated_variant.gnomad_style_coordinates,
            rsid=row.annotated_variant.rsid,
            caid=row.annotated_variant.caid,
            clinvar_variation_id=row.annotated_variant.clinvar_variation_id,
            pathogenicity=row.annotated_variant.pathogenicity,
            submissions=row.annotated_variant.submissions,
            stars=row.annotated_variant.stars,
            exon=row.annotated_variant.exon,
            intron=row.annotated_variant.intron,
            vep_consequence=row.annotated_variant.vep_consequence,
            revel=row.annotated_variant.revel,
            alphamissense_class=row.annotated_variant.alphamissense_class,
            alphamissense_score=row.annotated_variant.alphamissense_score,
            spliceai=(
                SpliceAI.model_validate(row.annotated_variant.spliceai)
                if row.annotated_variant.spliceai
                else None
            ),
            gnomad_top_level_af=row.annotated_variant.gnomad_top_level_af,
            gnomad_ac=row.annotated_variant.gnomad_ac,
            gnomad_an=row.annotated_variant.gnomad_an,
            gnomad_popmax_af=row.annotated_variant.gnomad_popmax_af,
            gnomad_popmax_population=row.annotated_variant.gnomad_popmax_population,
            gnomad_popmax_ac=row.annotated_variant.gnomad_popmax_ac,
            gnomad_popmax_an=row.annotated_variant.gnomad_popmax_an,
        )
        if row.annotated_variant
        else None
    )
    resp = VariantResp(
        id=row.id,
        paper_id=row.paper_id,
        variant=row.variant,
        transcript=row.transcript,
        protein_accession=row.protein_accession,
        genomic_accession=row.genomic_accession,
        lrg_accession=row.lrg_accession,
        gene_accession=row.gene_accession,
        genomic_coordinates=row.genomic_coordinates,
        genome_build=row.genome_build,
        rsid=row.rsid,
        caid=row.caid,
        hgvs_c=row.hgvs_c,
        hgvs_p=row.hgvs_p,
        hgvs_g=row.hgvs_g,
        variant_type=row.variant_type,
        functional_evidence=row.functional_evidence,
        updated_at=row.updated_at,
        updated_by_user_id=row.updated_by_user_id,
        updated_by=_user_summary(row.updated_by),
        created_at=row.created_at,
        created_by_user_id=row.created_by_user_id,
        created_by=_user_summary(row.created_by),
        transcript_evidence=_from_storage(
            AttributedEvidenceBlock, row.transcript_evidence
        ),
        protein_accession_evidence=_from_storage(
            AttributedEvidenceBlock, row.protein_accession_evidence
        ),
        genomic_accession_evidence=_from_storage(
            AttributedEvidenceBlock, row.genomic_accession_evidence
        ),
        lrg_accession_evidence=_from_storage(
            AttributedEvidenceBlock, row.lrg_accession_evidence
        ),
        gene_accession_evidence=_from_storage(
            AttributedEvidenceBlock, row.gene_accession_evidence
        ),
        genomic_coordinates_evidence=_from_storage(
            AttributedEvidenceBlock, row.genomic_coordinates_evidence
        ),
        genome_build_evidence=_from_storage(
            AttributedEvidenceBlock, row.genome_build_evidence
        ),
        rsid_evidence=_from_storage(AttributedEvidenceBlock, row.rsid_evidence),
        caid_evidence=_from_storage(AttributedEvidenceBlock, row.caid_evidence),
        variant_evidence=_from_storage(AttributedEvidenceBlock, row.variant_evidence),
        hgvs_c_evidence=_from_storage(AttributedEvidenceBlock, row.hgvs_c_evidence),
        hgvs_p_evidence=_from_storage(AttributedEvidenceBlock, row.hgvs_p_evidence),
        hgvs_g_evidence=_from_storage(AttributedEvidenceBlock, row.hgvs_g_evidence),
        other_names=list(row.other_names or []),
        other_names_evidence=[
            _from_storage(AttributedEvidenceBlock, block)
            for block in row.other_names_evidence or []
        ],
        variant_type_evidence=_from_storage(
            HumanEvidenceBlock, row.variant_type_evidence
        ),
        functional_evidence_evidence=_from_storage(
            HumanEvidenceBlock, row.functional_evidence_evidence
        ),
        main_focus=row.main_focus,
        main_focus_evidence=_from_storage(HumanEvidenceBlock, row.main_focus_evidence),
        harmonized_variant=harmonized,
        annotated_variant=enriched,
    )
    _attach_edit_history(resp, latest_edits_for(session, row), row)
    return resp


@app.patch('/papers/{paper_id}/variants/{variant_id}', response_model=VariantResp)
def update_variant(
    paper_id: int,
    variant_id: int,
    patch_request: VariantUpdateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    with edit_errors():
        variant_db = update_variant_row(
            session,
            paper_id=paper_id,
            variant_id=variant_id,
            request=patch_request,
            editor=current_user,
        )
    _touch_paper(session, paper_id, current_user)
    session.flush()
    return _variant_to_resp(variant_db, session)


def _phenotype_to_resp(session: Session, row: PhenotypeDB) -> PhenotypeResp:
    edits = latest_edits_for(session, row)
    if row.hpo:
        hpo_value = (
            HPOTerm(id=row.hpo.hpo_id, name=row.hpo.hpo_name)
            if row.hpo.hpo_id and row.hpo.hpo_name
            else None
        )
        hpo = AttributedReasoningBlock[HPOTerm | None](
            value=hpo_value,
            reasoning=row.hpo.reasoning,
        )
        hpo_edit = latest_edits_for(session, row.hpo).get('hpo')
        if hpo_edit is not None:
            _set_attribution(hpo, hpo_edit)
    else:
        hpo = AttributedReasoningBlock[HPOTerm | None](
            value=None,
            reasoning='HPO linking not yet performed',
        )
    resp = PhenotypeResp(
        id=row.id,
        paper_id=row.paper_id,
        patient_id=row.patient_id,
        concept=row.concept,
        concept_evidence=_from_storage(AttributedEvidenceBlock, row.concept_evidence),
        negated=row.negated,
        uncertain=row.uncertain,
        family_history=row.family_history,
        onset=row.onset,
        location=row.location,
        severity=row.severity,
        modifier=row.modifier,
        updated_at=row.updated_at,
        updated_by_user_id=row.updated_by_user_id,
        hpo=hpo,
        **signoff_fields(row),
    )
    _attach_edit_history(resp, edits, row)
    return resp


@app.get(
    '/papers/{paper_id}/occurrences',
    response_model=list[PatientVariantOccurrenceResp],
)
def get_occurrences(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Get all patient-variant occurrences for a paper."""
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    from lib.models.patient import PatientDB

    links = (
        session.query(PatientVariantOccurrenceDB, PatientDB.identifier)
        .join(PatientDB, PatientVariantOccurrenceDB.patient_id == PatientDB.id)
        .filter(PatientVariantOccurrenceDB.paper_id == paper_id)
        .order_by(
            PatientVariantOccurrenceDB.patient_id, PatientVariantOccurrenceDB.variant_id
        )
        .all()
    )
    return [
        _patient_variant_occurrence_to_resp(
            link[0], patient_identifier=link[1], session=session
        )
        for link in links
    ]


@app.get(
    '/papers/{paper_id}/variants/{variant_id}/occurrences',
    response_model=list[PatientVariantOccurrenceResp],
)
def get_variant_occurrences(
    paper_id: int,
    variant_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Get all patient occurrences of a specific variant."""
    variant_db = session.get(VariantDB, variant_id)
    if not variant_db or variant_db.paper_id != paper_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Variant not found'
        )
    from lib.models.patient import PatientDB

    links = (
        session.query(PatientVariantOccurrenceDB, PatientDB.identifier)
        .join(PatientDB, PatientVariantOccurrenceDB.patient_id == PatientDB.id)
        .filter(
            PatientVariantOccurrenceDB.variant_id == variant_id,
            PatientVariantOccurrenceDB.paper_id == paper_id,
        )
        .order_by(PatientVariantOccurrenceDB.patient_id)
        .all()
    )
    return [
        _patient_variant_occurrence_to_resp(
            link[0], patient_identifier=link[1], session=session
        )
        for link in links
    ]


@app.get(
    '/papers/{paper_id}/individuals/{patient_id}/occurrences',
    response_model=list[PatientVariantOccurrenceResp],
)
def get_individual_occurrences(
    paper_id: int,
    patient_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Get all variant occurrences for a specific patient."""
    patient_db = session.get(PatientDB, patient_id)
    if not patient_db or patient_db.paper_id != paper_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Individual not found'
        )
    from lib.models.patient import PatientDB

    links = (
        session.query(PatientVariantOccurrenceDB, PatientDB.identifier)
        .join(PatientDB, PatientVariantOccurrenceDB.patient_id == PatientDB.id)
        .filter(
            PatientVariantOccurrenceDB.patient_id == patient_id,
            PatientVariantOccurrenceDB.paper_id == paper_id,
        )
        .order_by(PatientVariantOccurrenceDB.variant_id)
        .all()
    )
    return [
        _patient_variant_occurrence_to_resp(
            link[0], patient_identifier=link[1], session=session
        )
        for link in links
    ]


@app.patch(
    '/papers/{paper_id}/occurrences/{occurrence_id}',
    response_model=PatientVariantOccurrenceResp,
)
def update_occurrence(
    paper_id: int,
    occurrence_id: int,
    patch_request: PatientVariantOccurrenceUpdateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    occurrence_db = (
        session.query(PatientVariantOccurrenceDB)
        .filter(
            PatientVariantOccurrenceDB.id == occurrence_id,
            PatientVariantOccurrenceDB.paper_id == paper_id,
        )
        .one_or_none()
    )
    if not occurrence_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Occurrence not found'
        )
    patch_request.apply_to(occurrence_db, current_user, session)
    _touch_paper(session, paper_id, current_user)
    patient = session.get(PatientDB, occurrence_db.patient_id)
    return _patient_variant_occurrence_to_resp(
        occurrence_db,
        patient_identifier=patient.identifier if patient else '',
        session=session,
    )


def _clear_pairing(row: PatientVariantOccurrenceDB) -> None:
    row.paired_variant_link_id = None
    row.paired_variant_reasoning = None
    flag_modified(row, 'paired_variant_reasoning')


@app.patch(
    '/papers/{paper_id}/occurrences/{occurrence_id}/pair',
    response_model=list[PatientVariantOccurrenceResp],
)
def pair_occurrence(
    paper_id: int,
    occurrence_id: int,
    pair_request: OccurrencePairRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Manually pair (or, with paired_occurrence_id=None, unpair) this
    occurrence with another occurrence of the same patient, as a
    curator-confirmed compound-het pair. Unlike update_occurrence, this
    mutates up to two rows symmetrically (the pairing FK points both ways),
    plus a stale partner on either side when re-pairing, so it can't go
    through PatchModel.apply_to's single-row mechanism -- mirrors
    relink_phenotype_hpo in shape (a dedicated PATCH for a relationship the
    generic patch endpoint can't express) but returns every row it touched
    rather than just the primary one, since the client needs to see a former
    partner come back unpaired too."""
    occurrence_a = (
        session.query(PatientVariantOccurrenceDB)
        .filter(
            PatientVariantOccurrenceDB.id == occurrence_id,
            PatientVariantOccurrenceDB.paper_id == paper_id,
        )
        .one_or_none()
    )
    if not occurrence_a:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Occurrence not found'
        )

    affected: list[PatientVariantOccurrenceDB] = [occurrence_a]

    if pair_request.paired_occurrence_id is None:
        if occurrence_a.paired_variant_link_id is not None:
            old_partner = session.get(
                PatientVariantOccurrenceDB, occurrence_a.paired_variant_link_id
            )
            _clear_pairing(occurrence_a)
            if old_partner:
                _clear_pairing(old_partner)
                affected.append(old_partner)
    else:
        if pair_request.paired_occurrence_id == occurrence_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail='Cannot pair an occurrence with itself',
            )
        occurrence_b = (
            session.query(PatientVariantOccurrenceDB)
            .filter(
                PatientVariantOccurrenceDB.id == pair_request.paired_occurrence_id,
                PatientVariantOccurrenceDB.paper_id == paper_id,
            )
            .one_or_none()
        )
        if not occurrence_b:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail='Partner occurrence not found',
            )
        if occurrence_b.patient_id != occurrence_a.patient_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail='Paired occurrences must belong to the same individual',
            )

        if occurrence_a.paired_variant_link_id not in (None, occurrence_b.id):
            old_a_partner = session.get(
                PatientVariantOccurrenceDB, occurrence_a.paired_variant_link_id
            )
            if old_a_partner:
                _clear_pairing(old_a_partner)
                affected.append(old_a_partner)
        if occurrence_b.paired_variant_link_id not in (None, occurrence_a.id):
            old_b_partner = session.get(
                PatientVariantOccurrenceDB, occurrence_b.paired_variant_link_id
            )
            if old_b_partner:
                _clear_pairing(old_b_partner)
                affected.append(old_b_partner)

        reasoning_block = ReasoningBlock[bool](
            value=True,
            reasoning='Manually paired by curator.',
        ).model_dump(mode='json')

        for occurrence in (occurrence_a, occurrence_b):
            record_edit(session, occurrence, 'paired_variant', current_user)
        occurrence_a.paired_variant_link_id = occurrence_b.id
        occurrence_b.paired_variant_link_id = occurrence_a.id
        occurrence_a.paired_variant_reasoning = reasoning_block
        occurrence_b.paired_variant_reasoning = reasoning_block
        flag_modified(occurrence_a, 'paired_variant_reasoning')
        flag_modified(occurrence_b, 'paired_variant_reasoning')
        affected.append(occurrence_b)

    for row in affected:
        PatchModel.stamp_updated_by(row, current_user)
        row.updated_at = func.now()

    _touch_paper(session, paper_id, current_user)
    session.commit()
    for row in affected:
        session.refresh(row)

    patients_by_id = {
        row.patient_id: session.get(PatientDB, row.patient_id) for row in affected
    }
    resps = []
    for row in affected:
        patient = patients_by_id[row.patient_id]
        resps.append(
            _patient_variant_occurrence_to_resp(
                row,
                patient_identifier=patient.identifier if patient else '',
                session=session,
            )
        )
    return resps


def _patient_variant_occurrence_to_resp(
    row: PatientVariantOccurrenceDB,
    patient_identifier: str,
    session: Session,
) -> PatientVariantOccurrenceResp:
    """Convert PatientVariantOccurrenceDB to PatientVariantOccurrenceResp."""
    from lib.models import Inheritance, TestingMethod, VariantInheritance, Zygosity
    from lib.models.evidence_block import ReasoningBlock

    resp = PatientVariantOccurrenceResp(
        **signoff_fields(row),
        id=row.id,
        paper_id=row.paper_id,
        patient_id=row.patient_id,
        patient_identifier=patient_identifier,
        variant_id=row.variant_id,
        zygosity=Zygosity(row.zygosity),
        zygosity_evidence=_from_storage(HumanEvidenceBlock, row.zygosity_evidence),
        inheritance=Inheritance(row.inheritance),
        inheritance_evidence=_from_storage(
            HumanEvidenceBlock, row.inheritance_evidence
        ),
        variant_inheritance=VariantInheritance(row.variant_inheritance),
        variant_inheritance_evidence=_from_storage(
            HumanEvidenceBlock, row.variant_inheritance_evidence
        ),
        testing_methods=[TestingMethod(m) for m in row.testing_methods],
        testing_methods_evidence=[
            _from_storage(AttributedEvidenceBlock, m)
            for m in row.testing_methods_evidence
        ],
        testing_methods_note=row.testing_methods_note,
        disease_name=row.disease_name,
        disease_name_evidence=_from_storage(
            HumanEvidenceBlock, row.disease_name_evidence
        )
        if row.disease_name_evidence
        else None,
        mondo=_mondo_reasoning_block(
            row.mondo_id,
            row.mondo_term,
            row.mondo_match_context,
        ),
        mondo_components=_mondo_components(row.mondo_match_context),
        paired_variant_link_id=row.paired_variant_link_id,
        paired_variant_reasoning=_from_storage(
            AttributedReasoningBlock[bool], row.paired_variant_reasoning
        )
        if row.paired_variant_reasoning
        else None,
        updated_at=row.updated_at,
        updated_by_user_id=row.updated_by_user_id,
        updated_by=_user_summary(row.updated_by),
        created_at=row.created_at,
        created_by_user_id=row.created_by_user_id,
        created_by=_user_summary(row.created_by),
    )
    _attach_edit_history(resp, latest_edits_for(session, row), row)
    return resp


# ==============================
# Patient CRUD
# ==============================


@app.post('/papers/{paper_id}/individuals', response_model=PatientResp)
def create_individual(
    paper_id: int,
    create_request: PatientCreateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Create a new patient."""
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    with edit_errors():
        patient_db = add_individual(
            session, paper_id=paper_id, request=create_request, editor=current_user
        )
    _touch_paper(session, paper_id, current_user)
    session.commit()
    session.refresh(patient_db)
    return _individual_to_resp(patient_db, session)


@app.delete(
    '/papers/{paper_id}/individuals/{patient_id}',
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_individual(
    paper_id: int,
    patient_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> None:
    """Delete a patient (cascades to occurrences)."""
    with edit_errors():
        remove_individual(
            session, paper_id=paper_id, patient_id=patient_id, editor=current_user
        )
    _touch_paper(session, paper_id, current_user)
    session.commit()


# ==============================
# Variant CRUD
# ==============================


@app.post('/papers/{paper_id}/variants', response_model=VariantResp)
def create_variant(
    paper_id: int,
    create_request: VariantCreateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Create a new raw (unharmonized) variant."""
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    variant_db = add_variant(
        session, paper_id=paper_id, request=create_request, editor=current_user
    )
    _touch_paper(session, paper_id, current_user)
    session.commit()
    session.refresh(variant_db)
    return _variant_to_resp(variant_db, session)


@app.delete(
    '/papers/{paper_id}/variants/{variant_id}', status_code=status.HTTP_204_NO_CONTENT
)
def delete_variant(
    paper_id: int,
    variant_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> None:
    """Delete a variant (cascades to occurrences)."""
    with edit_errors():
        remove_variant(
            session, paper_id=paper_id, variant_id=variant_id, editor=current_user
        )
    _touch_paper(session, paper_id, current_user)
    session.commit()


# ==============================
# Occurrence CRUD
# ==============================


@app.post('/papers/{paper_id}/occurrences', response_model=PatientVariantOccurrenceResp)
def create_occurrence(
    paper_id: int,
    create_request: PatientVariantOccurrenceCreateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Create a new patient-variant occurrence."""
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    with edit_errors():
        occurrence_db = add_occurrence(
            session, paper_id=paper_id, request=create_request, editor=current_user
        )
    _touch_paper(session, paper_id, current_user)
    session.commit()
    session.refresh(occurrence_db)
    return _patient_variant_occurrence_to_resp(
        occurrence_db,
        patient_identifier=occurrence_db.patient.identifier,
        session=session,
    )


@app.delete(
    '/papers/{paper_id}/occurrences/{occurrence_id}',
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_occurrence(
    paper_id: int,
    occurrence_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> None:
    """Delete a patient-variant occurrence."""
    with edit_errors():
        remove_occurrence(
            session,
            paper_id=paper_id,
            occurrence_id=occurrence_id,
            editor=current_user,
        )
    _touch_paper(session, paper_id, current_user)
    session.commit()


@app.get('/papers/{paper_id}/deletion-log', response_model=list[DeletionLogResp])
def list_deletion_log(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Every patient/variant/occurrence/phenotype/paper deletion recorded for
    this paper.

    Deliberately does not 404 when the paper itself no longer exists -- a
    paper's own deletion entry (entity_type='paper') must stay visible after
    the paper is gone, since paper_id here is a snapshot, not a live FK."""
    return (
        session.query(DeletionLogDB)
        .options(selectinload(DeletionLogDB.deleted_by))
        .filter(DeletionLogDB.paper_id == paper_id)
        .order_by(DeletionLogDB.id)
        .all()
    )


def _flag_resp(flag: FlagDB) -> FlagResp:
    return FlagResp(
        id=flag.id,
        paper_id=flag.paper_id,
        source=flag.source,
        kind=FlagKind(flag.kind),
        subject=flag.subject,
        evidence=HumanEvidenceBlock[str].model_validate(flag.evidence),
        family_id=flag.family_id,
        patient_id=flag.patient_id,
        variant_id=flag.variant_id,
        phenotype_id=flag.phenotype_id,
        occurrence_id=flag.occurrence_id,
        paired_occurrence_id=flag.paired_occurrence_id,
        resolved_by_user_id=flag.resolved_by_user_id,
        resolved_by=_user_summary(flag.resolved_by),
        resolved_at=flag.resolved_at,
        resolution_note=flag.resolution_note,
        created_at=flag.created_at,
    )


@app.get('/papers/{paper_id}/flags', response_model=list[FlagResp])
def list_flags(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Every curator flag an agent raised for this paper, open ones first."""
    if session.get(PaperDB, paper_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    flags = (
        session.query(FlagDB)
        .options(selectinload(FlagDB.resolved_by))
        .filter(FlagDB.paper_id == paper_id)
        .order_by(FlagDB.resolved_at.is_not(None), FlagDB.id)
        .all()
    )
    return [_flag_resp(flag) for flag in flags]


@app.post('/papers/{paper_id}/flags/{flag_id}/resolve', response_model=FlagResp)
def resolve_flag(
    paper_id: int,
    flag_id: int,
    request: FlagResolveRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Mark a flag resolved by the current user, with an optional note.
    One-way: a flag already resolved is refused with 409, and there is no
    reopen (see FlagResolveRequest)."""
    flag = (
        session.query(FlagDB)
        .filter(FlagDB.id == flag_id, FlagDB.paper_id == paper_id)
        .one_or_none()
    )
    if flag is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Flag not found'
        )
    if flag.resolved_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail='Flag already resolved'
        )
    flag.resolved_by_user_id = current_user.id
    flag.resolved_by = current_user
    flag.resolved_at = datetime.now(timezone.utc)
    flag.resolution_note = request.note
    session.flush()
    return _flag_resp(flag)


@app.post('/papers/{paper_id}/flags/resolve', response_model=list[FlagResp])
def resolve_flags(
    paper_id: int,
    request: FlagBulkResolveRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Resolve the listed flags with one note (see FlagBulkResolveRequest).
    Returns every listed flag, including those that were already resolved
    and so were left alone. An id that is not a flag on this paper is a
    404 for the whole request: nothing is resolved."""
    if session.get(PaperDB, paper_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    wanted = set(request.flag_ids)
    flags = (
        session.query(FlagDB)
        .filter(FlagDB.paper_id == paper_id, FlagDB.id.in_(wanted))
        .all()
    )
    missing = wanted - {flag.id for flag in flags}
    if missing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f'Flags not found on this paper: {sorted(missing)}',
        )
    now = datetime.now(timezone.utc)
    for flag in flags:
        if flag.resolved_at is not None:
            continue
        flag.resolved_by_user_id = current_user.id
        flag.resolved_by = current_user
        flag.resolved_at = now
        flag.resolution_note = request.note
    session.flush()
    return [_flag_resp(flag) for flag in flags]


# ==============================
# Curator sign-off
# ==============================


@app.post(
    '/papers/{paper_id}/occurrences/review',
    status_code=status.HTTP_204_NO_CONTENT,
)
def start_occurrence_review(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> None:
    """Snapshot the paper as the occurrence review opens. A rejection in the
    review deletes the occurrence, and this snapshot is how it is undone.
    Snapshots dedupe on the paper's state, so reopening the review on an
    unchanged paper writes nothing new."""
    if session.get(PaperDB, paper_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    write_snapshot_safe(session, paper_id, description='Before occurrence review')


@app.post('/papers/{paper_id}/signoff', response_model=SignoffProgress)
def signoff_rows(
    paper_id: int,
    request: SignoffRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Stamp (or, with ``confirmed`` false, unstamp) the listed occurrences
    as checked by the current user (lib/models/signoff.py), then move the
    paper's review status to match (in progress on the first stamp, completed
    on the last, back in progress on a take-back). An id that is not an
    occurrence of this paper is a 404 for the whole request: nothing is
    stamped."""
    paper_db = session.get(PaperDB, paper_id)
    if paper_db is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    ids = set(request.occurrence_ids)
    rows = (
        session.query(PatientVariantOccurrenceDB)
        .filter(
            PatientVariantOccurrenceDB.paper_id == paper_id,
            PatientVariantOccurrenceDB.id.in_(ids),
        )
        .all()
        if ids
        else []
    )
    missing = ids - {row.id for row in rows}
    if missing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f'Occurrences not found on this paper: {sorted(missing)}',
        )
    for row in rows:
        if request.confirmed:
            stamp(row, current_user)
        else:
            unstamp(row)
    _touch_paper(session, paper_id, current_user)
    # The sessionmaker runs with autoflush off: the stamps have to reach the
    # table before the status check counts them, and _touch_paper leaves a
    # SQL expression in updated_at until the next flush.
    session.flush()
    sync_review_status(session, paper_db, current_user)
    session.flush()
    return signoff_progress(session, paper_id)


# A task's scope column -> the flag column that holds the same id.
_FLAG_COLUMN_FOR_SCOPE = {'patient_variant_occurrence_id': 'occurrence_id'}


@app.post('/papers/{paper_id}/flags/{flag_id}/rerun', response_model=TaskResp)
def rerun_flag(
    paper_id: int,
    flag_id: int,
    request: FlagRerunRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Queue the agent that raised the flag again, for the row it ran on,
    with the curator's note as its follow-up context (see FlagRerunRequest).
    The scope comes from the task type, not from every row the flag links:
    a patient-extraction flag about one patient still re-runs the whole
    paper, since that is the only way that agent runs."""
    flag = (
        session.query(FlagDB)
        .filter(FlagDB.id == flag_id, FlagDB.paper_id == paper_id)
        .one_or_none()
    )
    if flag is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Flag not found'
        )
    try:
        task_type = TaskType[flag.source]
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'Flag was raised by an unknown agent ({flag.source})',
        )

    scope: dict[str, int] = {}
    scope_column = task_type.scope_column
    if scope_column is not None:
        flag_column = _FLAG_COLUMN_FOR_SCOPE.get(scope_column, scope_column)
        scope_id = getattr(flag, flag_column)
        if scope_id is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f'{task_type.value} runs per {flag_column.removesuffix("_id")}, '
                    'and this flag is not linked to one'
                ),
            )
        scope[scope_column] = scope_id

    context = f'A curator reviewed your flag "{flag.subject}".'
    if request.note:
        context += f' Their note: {request.note.strip()}'

    _prepare_rerun(
        session, paper_id, task_type, request.skip_successors, current_user.id
    )
    return enqueue_task(
        session,
        paper_id=paper_id,
        task_type=task_type,
        skip_successors=request.skip_successors,
        additional_context=context,
        updated_by_user_id=current_user.id,
        context_origin=None,
        budget_model=request.budget_model,
        **scope,
    )


@app.get(
    '/papers/{paper_id}/curation-row',
    response_model=list[CurationSummaryRow],
)
def get_curation_row(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Get a curation summary row for a single paper."""
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    try:
        return build_curation_row(paper_id, session)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@app.get(
    '/papers/{paper_id}/curation-export',
)
def get_curation_export(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Response:
    """Export a curation summary as a PPTX file."""
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    try:
        rows = build_curation_row(paper_id, session)
        pptx_bytes = build_curation_pptx(rows)
        return Response(
            content=pptx_bytes,
            media_type='application/vnd.openxmlformats-officedocument.presentationml.presentation',
            headers={
                'Content-Disposition': f'attachment; filename="curation_{paper_id}.pptx"'
            },
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@app.get(
    '/papers/{paper_id}/individuals/{patient_id}/phenotypes',
    response_model=list[PhenotypeResp],
)
def get_phenotypes(
    paper_id: int,
    patient_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    paper_db = session.get(PaperDB, paper_id)
    if not paper_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    patient_db = (
        session.query(PatientDB).filter(PatientDB.id == patient_id).one_or_none()
    )
    if not patient_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Individual not found'
        )
    phenotypes = (
        session.query(PhenotypeDB)
        .options(joinedload(PhenotypeDB.hpo))
        .filter(
            PhenotypeDB.patient_id == patient_id,
        )
        # Alphabetical, so a long list reads like an index; id breaks ties.
        .order_by(func.lower(PhenotypeDB.concept), PhenotypeDB.id)
        .all()
    )
    return [_phenotype_to_resp(session, p) for p in phenotypes]


@app.post(
    '/papers/{paper_id}/individuals/{patient_id}/phenotypes',
    response_model=PhenotypeResp,
)
def create_phenotype(
    paper_id: int,
    patient_id: int,
    create_request: PhenotypeCreateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Manually add a phenotype row. HPO id is optional; when given, it must
    resolve to a real term in the ontology."""
    if not session.get(PaperDB, paper_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    with edit_errors():
        phenotype_db = add_phenotype(
            session,
            paper_id=paper_id,
            patient_id=patient_id,
            concept=create_request.concept,
            hpo_id=create_request.hpo_id,
            editor=current_user,
        )
    _touch_paper(session, paper_id, current_user)
    session.commit()
    session.refresh(phenotype_db)
    return _phenotype_to_resp(session, phenotype_db)


@app.delete(
    '/papers/{paper_id}/phenotypes/{phenotype_id}',
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_phenotype(
    paper_id: int,
    phenotype_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> None:
    """Delete a phenotype (cascades to its HPO link, if any)."""
    with edit_errors():
        remove_phenotype(
            session, paper_id=paper_id, phenotype_id=phenotype_id, editor=current_user
        )
    _touch_paper(session, paper_id, current_user)
    session.commit()


@app.post('/papers/{paper_id}/phenotypes/signoff', response_model=list[PhenotypeResp])
def signoff_phenotypes(
    paper_id: int,
    request: PhenotypeSignoffRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Stamp (or, with ``reviewed`` false, unstamp) the listed phenotypes as
    reviewed by the current user: the HPO review's accept. Unlike the
    occurrence sign-off it leaves the paper's review status alone. An id that
    is not a phenotype of this paper is a 404 for the whole request: nothing
    is stamped. Returns the phenotypes as they now are."""
    if session.get(PaperDB, paper_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    ids = set(request.phenotype_ids)
    rows = (
        session.query(PhenotypeDB)
        .filter(PhenotypeDB.paper_id == paper_id, PhenotypeDB.id.in_(ids))
        .all()
        if ids
        else []
    )
    missing = ids - {row.id for row in rows}
    if missing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f'Phenotypes not found on this paper: {sorted(missing)}',
        )
    for row in rows:
        if request.reviewed:
            stamp(row, current_user)
        else:
            unstamp(row)
    _touch_paper(session, paper_id, current_user)
    session.flush()
    return [_phenotype_to_resp(session, row) for row in rows]


@app.post(
    '/papers/{paper_id}/individuals/{patient_id}/phenotypes/review',
    status_code=status.HTTP_204_NO_CONTENT,
)
def start_hpo_review(
    paper_id: int,
    patient_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> None:
    """Snapshot the paper as the HPO review of one individual opens. A
    rejection in the review deletes the phenotype, and this snapshot is how
    it is undone (restoring it puts the individual's phenotypes back as they
    were). Snapshots dedupe on the paper's state, so reopening the review on
    an unchanged paper writes nothing new."""
    patient = (
        session.query(PatientDB)
        .options(selectinload(PatientDB.family))
        .filter(PatientDB.id == patient_id, PatientDB.paper_id == paper_id)
        .one_or_none()
    )
    if patient is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Individual not found'
        )
    label = patient.identifier
    if patient.family is not None:
        label = f'{patient.family.identifier} {label}'
    write_snapshot_safe(session, paper_id, description=f'Before HPO review: {label}')


@app.patch(
    '/papers/{paper_id}/phenotypes/{phenotype_id}/hpo',
    response_model=PhenotypeResp,
)
def relink_phenotype_hpo(
    paper_id: int,
    phenotype_id: int,
    relink_request: HpoRelinkRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Change (or, with hpo_id=None, clear) which HPO term a phenotype is
    linked to."""
    with edit_errors():
        phenotype_db = relink_phenotype(
            session,
            paper_id=paper_id,
            phenotype_id=phenotype_id,
            hpo_id=relink_request.hpo_id,
            editor=current_user,
        )
    _touch_paper(session, paper_id, current_user)
    session.commit()
    session.refresh(phenotype_db)
    return _phenotype_to_resp(session, phenotype_db)


@app.get('/hpo/search', response_model=list[HpoCandidate])
def search_hpo_terms(
    text: str = Query(..., min_length=2),
    limit: int = Query(10, le=25),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    """Fuzzy-match free text against HPO term names/synonyms, for a curator
    picking a term to (re-)link -- the same matching function the extraction
    pipeline uses to propose candidates. Note: when nothing clears the
    similarity cutoff, this falls back to the ontology root term rather than
    an empty list (see find_matching_hpo_terms), so a very short or unrelated
    query can still show one low-relevance result."""
    return find_matching_hpo_terms(text, limit=limit)


@app.patch('/papers/{paper_id}/individuals/{patient_id}', response_model=PatientResp)
def update_individual(
    paper_id: int,
    patient_id: int,
    patch_request: PatientUpdateRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    patient_db = (
        session.query(PatientDB)
        .options(selectinload(PatientDB.family))
        .filter(PatientDB.id == patient_id, PatientDB.paper_id == paper_id)
        .one_or_none()
    )
    if not patient_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Individual not found'
        )
    patch_request.apply_to(patient_db, current_user, session)
    _touch_paper(session, paper_id, current_user)
    return _individual_to_resp(patient_db, session)


@app.get('/genes/search', response_model=list[GeneResp])
def search_genes(
    prefix: str = Query(...),
    limit: int = Query(10),
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    query = (
        session.query(GeneDB)
        .filter(GeneDB.symbol.startswith(prefix))
        .order_by(GeneDB.symbol)
        .limit(limit)
    )
    return query.all()


@app.get('/genes', response_model=list[GeneResp])
def list_genes(
    limit: int | None = Query(None),
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> Any:
    query = session.query(GeneDB).order_by(GeneDB.symbol)
    if limit is not None:
        query = query.limit(limit)
    return query.all()


@app.get('/task-types', response_model=list[TaskTypeResp])
def list_task_types(
    current_user: UserDB = Depends(get_current_user),
) -> list[TaskTypeResp]:
    """Every pipeline step with a one-sentence description of its purpose and
    its direct successors, in pipeline order, for the Rerun Agent dialog's
    help text and its "will also run" tree."""
    return [
        TaskTypeResp(
            type=t,
            label=t.label,
            description=t.description,
            successors=TASK_SUCCESSORS.get(t, []),
        )
        for t in TaskType
    ]


@app.post('/papers/{paper_id}/highlight', response_model=list[GrobidAnnotation])
def highlight_citations(
    paper_id: int,
    request: CitationHighlightRequest,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> list[GrobidAnnotation]:
    """Boxes on the paper's PDF for an evidence block's citations.

    The SPA's evidence sheet posts a block's ``citations`` as stored and draws
    the result on its PDF tab. Each anchor resolves to the boxes precomputed in
    anchors.json (``lib/misc/pdf/anchors.py``); a paragraph or table-row
    citation with a quote is narrowed to the quote's words inside that block
    (a Docling grid row can be most of a page, so the row alone is too much
    when the quote names one cell). Supplement
    anchors (``supp-``) have no PDF and contribute nothing, as does an anchor
    the document does not have, so an empty list is a valid answer, not a 404.
    """
    if not session.get(PaperDB, paper_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    try:
        rgb_color = parse_hex_color(request.color)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    if not request.citations:
        return []
    if not document_anchors_path(paper_id).exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail='Document not yet available for this paper',
        )
    return citations_to_grobid_annotations(paper_id, request.citations, rgb_color)


@app.get('/papers/{paper_id}/anchor-pages', response_model=dict[str, int])
def paper_anchor_pages(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> dict[str, int]:
    """Main-document anchor id -> the first PDF page it is on (1-based).

    The SPA's evidence chips label a citation by its anchor, whose number is a
    Docling index rather than the paper's own ("Table 7" for the paper's
    Table 2, continued), so the chip adds the page. Rows share their table's
    entry; supplement anchors have no PDF and are not listed. Empty, not a
    404, before the paper has been parsed.
    """
    if not session.get(PaperDB, paper_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    if not document_anchors_path(paper_id).exists():
        return {}
    return anchor_pages(load_anchors(paper_id))


@app.get('/papers/{paper_id}/document', response_model=DocumentResp)
def paper_document(
    paper_id: int,
    session: Session = Depends(get_session),
    current_user: UserDB = Depends(get_current_user),
) -> DocumentResp:
    """The anchored markdown of the paper and, if it has one, its supplement.

    This is the text the agents read and cite (``paper_text`` in
    lib/tasks/handlers.py is built the same way), with every block's id
    printed in and each described figure's description quoted under its id,
    so the SPA's Markdown tab can find a cited block by id instead of
    re-matching a quote. It changes when PDF parsing or Figure Description
    re-runs.
    """
    if not session.get(PaperDB, paper_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail='Paper not found'
        )
    main = document_anchored_md_path(paper_id)
    if not main.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail='Document not yet available for this paper',
        )
    figures = described_figures(session, paper_id)
    supplement = document_anchored_md_path(paper_id, supplement=True)
    return DocumentResp(
        main=splice_figure_descriptions(main.read_text(), figures),
        supplement=splice_figure_descriptions(supplement.read_text(), figures)
        if supplement.exists()
        else None,
    )
