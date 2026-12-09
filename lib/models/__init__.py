from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from lib.models.base import Base, PatchModel
from lib.models.chat_message import (
    ChatMessageCreateRequest,
    ChatMessageDB,
    ChatMessageResp,
    ChatRole,
)
from lib.models.deletion_log import DeletionLogDB, DeletionLogResp, record_deletion
from lib.models.edit import EditDB
from lib.models.evidence_block import Citation, EvidenceBlock, HumanEvidenceBlock
from lib.models.family import (
    Family,
    FamilyCreateRequest,
    FamilyDB,
    FamilyResp,
    FamilyUpdateRequest,
)
from lib.models.figure import FigureDescriptionDB, FigureDescriptionResp, FigureKind
from lib.models.flag import (
    ExtractionFlag,
    FlagBulkResolveRequest,
    FlagDB,
    FlaggedReasoningBlock,
    FlagKind,
    FlagRerunRequest,
    FlagResolveRequest,
    FlagResp,
    ReasoningFlag,
)
from lib.models.mondo import (
    MondoAgentDecision,
    MondoCandidate,
    MondoComponentMapping,
    MondoDiseaseScope,
    MondoLinkingTarget,
    MondoMatchEvidence,
    MondoSynonym,
    MondoSynonymScope,
    MondoTerm,
    MondoTermDetail,
)
from lib.models.paper import (
    ActivePaperResp,
    CitationHighlightRequest,
    DocumentResp,
    FileFormat,
    GeneDB,
    GeneResp,
    PaperDB,
    PaperExtractionOutput,
    PaperResp,
    PaperReviewUpdateRequest,
    PaperSummaryResp,
    PaperTag,
    PaperType,
    PaperUpdateRequest,
    ReviewStatus,
    TaskTypeCounts,
)
from lib.models.patient import (
    PatientCreateRequest,
    PatientDB,
    PatientResp,
    PatientUpdateRequest,
)
from lib.models.patient_variant_occurrences import (
    IndividualVariantOccurrenceOutput,
    Inheritance,
    OccurrencePairRequest,
    PatientVariantOccurrence,
    PatientVariantOccurrenceCreateRequest,
    PatientVariantOccurrenceDB,
    PatientVariantOccurrenceResp,
    PatientVariantOccurrenceUpdateRequest,
    TestingMethod,
    VariantInheritance,
    Zygosity,
)
from lib.models.phenotype import (
    ExtractedPhenotype,
    HpoCandidate,
    HpoDB,
    HpoRelinkRequest,
    HPOTerm,
    PhenotypeCreateRequest,
    PhenotypeDB,
    PhenotypeExtractionOutput,
    PhenotypeResp,
    PhenotypeSignoffRequest,
)
from lib.models.segregation_analysis import (
    SegregationAnalysisComputedDB,
    SegregationAnalysisResp,
    SegregationEvidence,
    SegregationEvidenceDB,
    SegregationEvidenceResp,
    SegregationEvidenceUpdateRequest,
    SequencingMethodology,
)
from lib.models.snapshot import (
    PaperResetRequest,
    PaperResetResp,
    SnapshotDB,
    SnapshotMeta,
)
from lib.models.user import (
    ChangePasswordRequest,
    LoginRequest,
    PaperGrantRequest,
    TokenResp,
    UserAdminResp,
    UserCreateRequest,
    UserDB,
    UserResp,
    UserSettingsUpdateRequest,
    UserSummaryResp,
)
from lib.models.variant import (
    AnnotatedVariant,
    AnnotatedVariantDB,
    AnnotatedVariantResp,
    FieldEditResp,
    HarmonizedVariant,
    HarmonizedVariantDB,
    HarmonizedVariantResp,
    HarmonizedVariantUpdate,
    SpliceAI,
    Variant,
    VariantAnnotationOutput,
    VariantCreateRequest,
    VariantDB,
    VariantResp,
    VariantUpdateRequest,
)
from lib.tasks.models import TaskDB, TaskResp
