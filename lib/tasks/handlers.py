import asyncio
import json
import logging
from typing import Any, Awaitable, Callable, NamedTuple, cast

from agents import Agent, Runner, ToolCallItem, TResponseInputItem
from agents.exceptions import MaxTurnsExceeded
from agents.memory import SQLiteSession
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from lib.agents.compound_het_agent import (
    COMPOUND_HET_AGENT_INSTRUCTIONS,
)
from lib.agents.compound_het_agent import (
    agent as compound_het_agent,
)
from lib.agents.extraction_verification_agent import (
    EXTRACTION_VERIFICATION_AGENT_INSTRUCTIONS,
)
from lib.agents.extraction_verification_agent import (
    agent as extraction_verification_agent,
)
from lib.agents.figure_describer import FigureRef, describe_figures
from lib.agents.hpo_linking_agent import (
    HPO_LINKING_AGENT_INSTRUCTIONS,
    candidate_terms,
)
from lib.agents.hpo_linking_agent import (
    agent as hpo_linking_agent,
)
from lib.agents.individual_demographics_agent import (
    INDIVIDUAL_DEMOGRAPHICS_AGENT_INSTRUCTIONS,
)
from lib.agents.individual_demographics_agent import (
    agent as individual_demographics_agent,
)
from lib.agents.individual_extraction_agent import (
    INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS,
)
from lib.agents.individual_extraction_agent import (
    agent as individual_extraction_agent,
)
from lib.agents.individual_variant_occurrence_agent import (
    INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS,
)
from lib.agents.individual_variant_occurrence_agent import (
    agent as individual_variant_occurrence_agent,
)
from lib.agents.manual_output import (
    AgentInput,
    Check,
    run_with_checked_output,
    run_with_manual_output,
)
from lib.agents.model_factory import agent_on_tier
from lib.agents.mondo_linking_agent import (
    MONDO_LINKING_AGENT_INSTRUCTIONS,
)
from lib.agents.mondo_linking_agent import (
    agent as mondo_linking_agent,
)
from lib.agents.paper_classifier_agent import (
    PAPER_CLASSIFIER_AGENT_INSTRUCTIONS,
)
from lib.agents.paper_classifier_agent import (
    agent as paper_classifier_agent,
)
from lib.agents.paper_extraction_agent import (
    PAPER_EXTRACTION_AGENT_INSTRUCTIONS,
)
from lib.agents.paper_extraction_agent import (
    agent as paper_extraction_agent,
)
from lib.agents.patient_phenotype_linking_agent import (
    PATIENT_PHENOTYPE_LINKING_AGENT_INSTRUCTIONS,
)
from lib.agents.patient_phenotype_linking_agent import (
    agent as patient_phenotype_linking_agent,
)
from lib.agents.segregation_analysis_computed_agent import (
    SEGREGATION_ANALYSIS_COMPUTED_AGENT_INSTRUCTIONS,
)
from lib.agents.segregation_analysis_computed_agent import (
    agent as segregation_analysis_computed_agent,
)
from lib.agents.segregation_evidence_extractor import (
    SEGREGATION_EVIDENCE_AGENT_INSTRUCTIONS,
)
from lib.agents.segregation_evidence_extractor import (
    agent as segregation_evidence_extractor,
)
from lib.agents.variant_annotation_agent import enrich_variants_batch
from lib.agents.variant_extraction_agent import (
    VARIANT_EXTRACTION_AGENT_INSTRUCTIONS,
)
from lib.agents.variant_extraction_agent import (
    agent as variant_extraction_agent,
)
from lib.agents.variant_harmonization_agent import (
    VARIANT_HARMONIZATION_AGENT_INSTRUCTIONS,
    check_harmonized_variant,
)
from lib.agents.variant_harmonization_agent import (
    agent as variant_harmonization_agent,
)


class RateLimitError(Exception):
    """Raised when external rate limiting prevents task completion."""

    pass


from lib.api.db import session_scope
from lib.core.environment import env
from lib.core.logging import setup_logging
from lib.core.memory import release_freed_memory
from lib.misc.pdf.anchors import (
    AnchorKind,
    block_texts,
    figure_neighbourhoods,
    load_anchors,
    make_anchor_id,
    paper_block_texts,
    parse_anchor,
)
from lib.misc.pdf.figure_text import figure_texts, splice_figure_descriptions
from lib.misc.pdf.parse import parse_content
from lib.misc.pdf.paths import (
    document_anchored_md_path,
    document_image_path,
    fulltext_md,
)
from lib.models import (
    AnnotatedVariantDB,
    FamilyDB,
    HarmonizedVariantDB,
    HpoDB,
    PaperDB,
    PaperTag,
    PatientDB,
    PatientVariantOccurrenceDB,
    PhenotypeDB,
    PhenotypeExtractionOutput,
    SegregationAnalysisComputedDB,
    SegregationEvidenceDB,
    TaskDB,
    VariantDB,
    Zygosity,
)
from lib.models.converters import (
    apply_individual_demographics,
    family_to_db,
    figure_description_to_db,
    harmonized_variant_to_db,
    hpo_to_db,
    patient_identity_to_db,
    patient_variant_occurrence_to_db,
    phenotype_to_db,
    segregation_analysis_computed_to_db,
    segregation_evidence_to_db,
    variant_to_db,
)
from lib.models.evidence_block import ReasoningBlock, verify_citations
from lib.models.figure import (
    CaptionSource,
    FigureDescriptionDB,
    described_figures,
)
from lib.models.flag import (
    AnyFlag,
    ExtractionFlag,
    ExtractionVerificationOutput,
    FlagKind,
    ReasoningFlag,
)
from lib.models.mondo import (
    MondoDiseaseScope,
    MondoLinkingTarget,
)
from lib.models.paper import FileFormat
from lib.models.patient import (
    IndividualDemographics,
    IndividualExtractionOutput,
    ProbandStatus,
)
from lib.models.patient_variant_occurrences import IndividualVariantOccurrenceOutput
from lib.models.phenotype import HPOTerm
from lib.models.signoff import clear_signoff, unstamp
from lib.models.variant import (
    HarmonizedVariant,
    Variant,
    VariantExtractionOutput,
    is_harmonized,
)
from lib.reference_data.mondo import get_mondo_term
from lib.tasks.agent_session import agent_session
from lib.tasks.extraction_verification import (
    apply_merge,
    consistency_input,
    consistency_resolver,
    one_per_row,
    open_flags,
    verification_input,
)
from lib.tasks.flags import (
    flags_of,
    individual_labels,
    match_label,
    replace_flags,
    split_pair,
)
from lib.tasks.hpo_link_cache import (
    CachedHpoLink,
    is_cacheable,
    lookup_hpo_link,
    remember_hpo_link,
)
from lib.tasks.models import TaskType

setup_logging()
logger = logging.getLogger(__name__)


def log_run_metrics(task_type: str, result: Any, **metadata: Any) -> None:
    """Log cache/usage metrics, run-level metadata, and a zero-tool-call
    warning for one agent run. Tracing (and the OpenAI-hosted trace export it
    used to carry ``RunConfig(trace_metadata=...)`` to) is disabled
    process-wide (see lib/core/agents_init.py), so this local, structured log
    line is the only place that context is recorded now."""
    total_input = 0
    total_cache_read = 0
    total_output = 0

    for resp in getattr(result, 'raw_responses', None) or []:
        if not hasattr(resp, 'usage'):
            continue

        # Usage shape differs by provider -- a LiteLLM-routed response may omit
        # the details object entirely. Absent fields mean 0, never an
        # AttributeError: this is logging, and it must not be what fails a run.
        usage = resp.usage
        input_tokens = getattr(usage, 'input_tokens', None) or 0
        details = getattr(usage, 'input_tokens_details', None)
        cache_read = getattr(details, 'cached_tokens', None) or 0
        output_tokens = getattr(usage, 'output_tokens', None) or 0

        total_input += input_tokens
        total_cache_read += cache_read
        total_output += output_tokens

    cache_pct = (total_cache_read / total_input * 100) if total_input > 0 else 0
    meta_str = ''.join(f' {k}={v}' for k, v in metadata.items())
    logger.info(
        f'[RUN] {task_type}: '
        f'input={total_input} cached={total_cache_read} '
        f'({cache_pct:.1f}%) output={total_output}{meta_str}'
    )

    # A tool-using agent that completes without calling any tool is the
    # signature of the forced-tool-choice/structured-output bug recurring
    # after a dependency bump (see docs/anthropic-migration.md, Blocker 1) --
    # surfaced here rather than only discovered by a curator noticing empty
    # results downstream.
    try:
        last_agent = result.last_agent
    except Exception:
        last_agent = None
    if last_agent is not None and getattr(last_agent, 'tools', None):
        made_tool_call = any(
            isinstance(item, ToolCallItem)
            for item in getattr(result, 'new_items', None) or []
        )
        if not made_tool_call:
            logger.warning(
                f'[ZERO_TOOL_CALLS] {task_type}: agent has '
                f'{len(last_agent.tools)} tool(s) available but made none '
                f'this run{meta_str}'
            )


def build_followup_prompt(additional_context: str, task_data: str | None = None) -> str:
    """A follow-up turn in the task's own conversation: the task's data as it
    stands now, then the curator's note.

    The data is restated because the conversation holds the first run's copy
    of it, and the rows it was read from may have been edited since: the
    proband set by hand after extraction found none, a variant's notation
    corrected, a patient's affected status changed. Without the restatement
    the agent reasons from stale inputs and the note has nothing to point at
    ("update the relationships now that there is a proband" told the
    demographics agent nothing about who the proband was). ``task_data`` is
    the same string the handler's first message carries as its data item,
    so the agent sees before and after in one conversation. The paper and
    the instructions are not restated: neither changes between runs of one
    task (a re-parse reaches the task down the successor graph, as a fresh
    run). Handlers whose first message is the paper alone pass nothing.
    """
    review = (
        'Please review your previous analysis in light of the following '
        f'additional context:\n\n{additional_context}'
    )
    if task_data is None:
        return review
    return (
        "This task's data as it stands now. It may have been edited since your "
        'previous run; where it differs from what you were given before, these '
        f'values are the ones that hold:\n\n{task_data}\n\n{review}'
    )


async def continues_conversation(
    agent_sess: SQLiteSession, note: str, origin: TaskType | None
) -> bool:
    """Whether this run is a follow-up turn in the task's own conversation.

    It is when a curator gave the note to this task itself (``origin`` is
    None, see TaskDB.context_origin) and there is a conversation to follow up
    on. Otherwise the run starts fresh and the note, if any, goes into the
    first message (``with_curator_note``): a note inherited from a predecessor
    must not be a follow-up, since the task's inputs changed with that
    predecessor's re-run; and a note to a task whose session a retry cleared
    (lib/bin/worker.py) used to be sent as a bare "review your previous
    analysis" with nothing to review.
    """
    return origin is None and bool(await agent_sess.get_items(limit=1))


def curator_note_section(note: str, origin: TaskType | None) -> str:
    """The curator's note as a prompt section for a fresh run: the task's own
    note, one given for the whole re-run (on PDF Parsing or Paper Classifier),
    or one supplied to the step it came down from."""
    if origin is None:
        lead = 'A human curator re-ran this step with the following note.'
    elif origin in (TaskType.PDF_PARSING, TaskType.PAPER_CLASSIFIER):
        # Everything descends from these two, so a note on either is the
        # curator's note for the whole re-run of the paper.
        lead = (
            'This user-provided context was given for this re-run of the whole '
            'paper and might be relevant here.'
        )
    else:
        lead = (
            f'This user-provided context was supplied to {origin.value}, an '
            'earlier step this run follows from, and might also be relevant here.'
        )
    return f'{lead} Follow it where it bears on your task:\n{note}'


def with_curator_note(
    message: AgentInput, note: str | None, origin: TaskType | None
) -> AgentInput:
    """``message`` with the curator's note after it, as a last input item (or
    a last section of a plain-text message), or unchanged when there is none.
    Last so the paper block, instructions and data keep their prompt-cache
    breakpoints (``paper_input``)."""
    if note is None:
        return message
    section = curator_note_section(note, origin)
    if isinstance(message, str):
        return f'{message}\n\n{section}'
    items: list[TResponseInputItem] = [*message, {'role': 'user', 'content': section}]
    return items


# Tasks with no agent conversation to consult: PDF_PARSING and VARIANT_ANNOTATION
# are mechanical (no LLM call at all), COMPOUND_HET_EVALUATION runs without a
# session (see handle_compound_het_evaluation) so it has no persisted history,
# and FIGURE_DESCRIPTION is one vision call per figure, no agent
# (lib/agents/figure_describer.py); what it found is on the figures tab.
QA_UNSUPPORTED_TASK_TYPES = {
    TaskType.PDF_PARSING,
    TaskType.VARIANT_ANNOTATION,
    TaskType.COMPOUND_HET_EVALUATION,
    TaskType.EXTRACTION_VERIFICATION,
    TaskType.FIGURE_DESCRIPTION,
}

QA_FOLLOWUP_MAX_TURNS = 8


def _agent_for_task_type(task_type: TaskType, paper_id: int) -> Agent | None:
    """The same Agent instance (tools, model, instructions) each handler runs
    for this task type -- None if it has no conversation to ask (see
    QA_UNSUPPORTED_TASK_TYPES)."""
    if task_type in QA_UNSUPPORTED_TASK_TYPES:
        return None
    return {
        TaskType.PAPER_CLASSIFIER: paper_classifier_agent,
        TaskType.PAPER_METADATA: paper_extraction_agent,
        TaskType.VARIANT_EXTRACTION: variant_extraction_agent,
        TaskType.INDIVIDUAL_EXTRACTION: individual_extraction_agent,
        TaskType.INDIVIDUAL_DEMOGRAPHICS: individual_demographics_agent,
        TaskType.SEGREGATION_EVIDENCE_EXTRACTION: segregation_evidence_extractor,
        TaskType.SEGREGATION_ANALYSIS_COMPUTED: segregation_analysis_computed_agent,
        TaskType.VARIANT_HARMONIZATION: variant_harmonization_agent,
        TaskType.INDIVIDUAL_VARIANT_OCCURRENCES: individual_variant_occurrence_agent,
        TaskType.PHENOTYPE_EXTRACTION: patient_phenotype_linking_agent,
        TaskType.HPO_LINKING: hpo_linking_agent,
        TaskType.PAPER_MONDO_LINKING: mondo_linking_agent,
        TaskType.OCCURRENCE_MONDO_LINKING: mondo_linking_agent,
    }.get(task_type)


async def ask_task_agent(
    task_id: int, task_type: TaskType, paper_id: int, question: str
) -> str:
    """Consult the exact agent that ran a given task, in its own session, for
    a read-only follow-up question -- the same model, tools, and memory of
    what it actually considered that produced the stored result, rather than
    a different agent guessing from the current database state or a raw
    transcript. Used by the chat agent's ask_extraction_agent tool.

    Cloning with output_type=str is what makes this read-only: the agent's
    real output_type (e.g. ReasoningBlock[HPOTerm]) would otherwise force
    even a follow-up turn back into that structured shape. The clone shares
    the original's tools and instructions, so it can still look things up
    again if answering the question calls for it. The exchange is appended to
    the same session file as every other turn (store-everything, per
    lib/tasks/agent_session.py), so a later real rerun with additional_context
    will see this Q&A in its history too -- harmless, since nothing here is
    persisted to the paper's extracted data.
    """
    base_agent = _agent_for_task_type(task_type, paper_id)
    if base_agent is None:
        return f'No agent conversation is available for "{task_type.value}".'

    agent_sess = agent_session(task_id)
    if not await agent_sess.get_items(limit=1):
        return (
            f'"{task_type.value}" has not been run yet for this paper/entity, '
            f'so there is nothing to ask about.'
        )

    qa_agent = base_agent.clone(
        output_type=str,
        instructions=(
            f'{base_agent.instructions}\n\n'
            'A curator is now asking a follow-up question about the analysis '
            'you already produced above in this same conversation. Answer '
            'using your memory of what you considered (including any tool '
            'calls you made) -- call a tool again only if double-checking '
            'something is necessary to answer the question. Reply in plain, '
            'conversational text; do not attempt to produce a new structured '
            'extraction result.'
        ),
    )
    result = await Runner.run(
        qa_agent, question, session=agent_sess, max_turns=QA_FOLLOWUP_MAX_TURNS
    )
    return str(result.final_output)


def format_paper_context(paper_markdown: str, gene_symbol: str | None = None) -> str:
    """Format paper and gene context for inclusion in message input.

    The same bytes for every agent and every run on a paper (a curator's note
    rides last, in ``with_curator_note``, never here), so the shared
    prompt-cache prefix holds.

    Args:
        paper_markdown: The full paper content
        gene_symbol: Optional gene symbol to include

    Returns:
        Formatted paper context string
    """
    sections = [
        'PAPER AND GENE CONTEXT',
        f'Paper (fulltext md):\n{paper_markdown}',
    ]
    if gene_symbol:
        sections.append(f'Gene: {gene_symbol}')
    return '\n\n'.join(sections)


def paper_input(
    paper_context: str, instructions: str, task_data: str | None = None
) -> list[TResponseInputItem]:
    """The input every paper-bearing agent gets, in three user items: the paper
    block, the agent's instructions, then this run's data (if any).

    Anthropic caches the prompt prefix up to a cache_control breakpoint, and
    litellm can only place a breakpoint at the end of an input item, so each
    part that is shared has to end an item of its own. On the wire litellm
    folds consecutive user items into one Anthropic user turn with one text
    block each, each block with its breakpoint (verified offline, 2026-09-30),
    so the model reads paper, instructions, data in that order. The prefix
    hierarchy that gives: ``system + paper`` is the same bytes for every agent
    on a paper (``format_paper_context`` with the paper's gene, which is
    static, so pass it everywhere); ``+ instructions`` is the same for every
    run of one agent on that paper (``run_with_manual_output`` appends its
    schema directive here, never to the data); ``+ data`` is what one run
    adds. Data last is also what the instruction constants say ("provided
    below") and Anthropic's long-context guidance (document first, query
    last). Breakpoints: ``lib/agents/model_factory.py``.
    """
    items: list[TResponseInputItem] = [
        {'role': 'user', 'content': paper_context},
        {'role': 'user', 'content': instructions},
    ]
    if task_data is not None:
        items.append({'role': 'user', 'content': task_data})
    return items


async def handle_pdf_parsing(task_id: int) -> None:
    """Parse PDF to markdown and extract images/tables."""
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return
        paper_id = task.paper_id
        paper = session.get(PaperDB, paper_id)
        supplement_format = paper.supplement_format if paper else None

    try:
        await parse_content(paper_id, force=True)
        if supplement_format:
            await parse_content(
                paper_id, force=True, supplement_format=supplement_format
            )
    finally:
        # The parse's buffers are freed by now but glibc keeps the pages; this
        # is the 600 MB a worker otherwise carries for life (lib/core/memory.py).
        release_freed_memory()


async def handle_paper_classifier(task_id: int) -> None:
    """Decide whether the paper has identifiable cases worth extracting."""
    paper_id: int
    gene_symbol: str
    additional_context: str | None
    supplement_format: FileFormat | None
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        paper = session.get(PaperDB, task.paper_id) if task else None
        if not task or not paper:
            return
        paper_id = task.paper_id
        gene_symbol = paper.gene.symbol
        additional_context = task.additional_context
        budget_model = task.budget_model
        context_origin = task.context_origin
        supplement_format = paper.supplement_format

    agent_sess = agent_session(task_id)

    if additional_context is not None and await continues_conversation(
        agent_sess, additional_context, context_origin
    ):
        # Follow-up: the conversation holds the paper, which is this task's
        # only input, so there is no data to restate (build_followup_prompt).
        message: AgentInput = build_followup_prompt(additional_context)
        agent = paper_classifier_agent
    else:
        # Initial query: build full message with paper + instructions
        await agent_sess.clear_session()
        paper_markdown = paper_text(paper_id, supplement_format)
        message = paper_input(
            format_paper_context(paper_markdown, gene_symbol),
            PAPER_CLASSIFIER_AGENT_INSTRUCTIONS,
        )
        agent = paper_classifier_agent
        message = with_curator_note(message, additional_context, context_origin)

    result = await Runner.run(
        agent_on_tier(agent, budget_model), message, session=agent_sess
    )
    log_run_metrics('PAPER_CLASSIFIER', result)

    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        paper = session.get(PaperDB, paper_id)
        if task:
            # If paper is not relevant, skip enqueuing successors
            if not result.final_output.is_paper_relevant.value:
                task.skip_successors = True
        if paper:
            verdict = result.final_output.is_paper_relevant
            relevant = verdict.value
            paper.is_paper_relevant = relevant
            paper.is_paper_relevant_evidence = verdict.model_dump()
            # The tag follows the latest verdict, so a re-run that now passes
            # does not keep it.
            failed = PaperTag.FailedPaperRelevancy.value
            if not relevant and failed not in paper.tags:
                paper.tags.append(failed)
                flag_modified(paper, 'tags')
            elif relevant and failed in paper.tags:
                paper.tags.remove(failed)
                flag_modified(paper, 'tags')


async def handle_paper_metadata(task_id: int) -> None:
    """Extract paper metadata (title, authors, abstract, etc)."""
    paper_id: int
    gene_symbol: str
    additional_context: str | None
    supplement_format: FileFormat | None
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        paper = session.get(PaperDB, task.paper_id)
        if not paper:
            return

        paper_id = task.paper_id
        gene_symbol = paper.gene.symbol
        additional_context = task.additional_context
        budget_model = task.budget_model
        context_origin = task.context_origin
        supplement_format = paper.supplement_format

    agent_sess = agent_session(task_id)

    if additional_context is not None and await continues_conversation(
        agent_sess, additional_context, context_origin
    ):
        # Follow-up: agent has context from conversation
        message: AgentInput = build_followup_prompt(additional_context)
        agent = paper_extraction_agent
    else:
        # Initial query: build full message with paper + instructions
        await agent_sess.clear_session()
        paper_markdown = paper_text(paper_id, supplement_format)
        message = paper_input(
            format_paper_context(paper_markdown, gene_symbol),
            PAPER_EXTRACTION_AGENT_INSTRUCTIONS,
        )
        agent = paper_extraction_agent
        message = with_curator_note(message, additional_context, context_origin)

    result = await run_with_checked_output(
        agent_on_tier(agent, budget_model),
        message,
        citation_check(paper_id),
        session=agent_sess,
    )
    log_run_metrics('PAPER_METADATA', result)

    with session_scope() as session:
        paper = session.get(PaperDB, paper_id)
        if paper:
            result.final_output.apply_to(paper)


async def handle_variant_extraction(task_id: int) -> None:
    """Extract genetic variants from paper."""
    paper_id: int
    gene_symbol: str
    additional_context: str | None
    supplement_format: FileFormat | None
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        paper = session.get(PaperDB, task.paper_id)
        if not paper:
            return

        paper_id = task.paper_id
        gene_symbol = paper.gene.symbol
        additional_context = task.additional_context
        budget_model = task.budget_model
        context_origin = task.context_origin
        supplement_format = paper.supplement_format

    agent_sess = agent_session(task_id)

    if additional_context is not None and await continues_conversation(
        agent_sess, additional_context, context_origin
    ):
        # Follow-up: agent has context from conversation
        message: AgentInput = build_followup_prompt(additional_context)
        agent = variant_extraction_agent
    else:
        # Initial query: build full message with paper + instructions
        await agent_sess.clear_session()
        paper_markdown = paper_text(paper_id, supplement_format)
        message = paper_input(
            format_paper_context(paper_markdown, gene_symbol),
            VARIANT_EXTRACTION_AGENT_INSTRUCTIONS,
        )
        agent = variant_extraction_agent
        message = with_curator_note(message, additional_context, context_origin)

    result, parsed = await run_with_manual_output(
        agent_on_tier(agent, budget_model),
        message,
        VariantExtractionOutput,
        check=citation_check(paper_id),
        session=agent_sess,
    )
    log_run_metrics('VARIANT_EXTRACTION', result)

    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        # Idempotent: delete-then-insert
        session.query(VariantDB).filter(
            VariantDB.paper_id == paper_id,
        ).delete()
        variant_rows = [variant_to_db(paper_id, variant) for variant in parsed.variants]
        session.add_all(variant_rows)
        session.flush()

        def resolve_variant(about: str) -> dict[str, int]:
            labels = [
                (label, row.id)
                for row in variant_rows
                for label in (row.variant, row.hgvs_c, row.hgvs_p, row.hgvs_g)
            ]
            variant_id = match_label(about, labels)
            return {'variant_id': variant_id} if variant_id is not None else {}

        replace_flags(
            session,
            paper_id=paper_id,
            source=TaskType.VARIANT_EXTRACTION.name,
            flags=parsed.flags,
            resolve=resolve_variant,
        )


def paper_figures(paper_id: int) -> list[FigureRef]:
    """Every figure of the anchored document that has an image file, main
    text first: the Docling picture index (the N of figure-N, and of
    documents/{id}/{main,supplement}/images/N.png), which section, the
    caption its line carries if any (its alt text) with where that came
    from (DOCLING, or ADJACENT when anchors.json says the parser adopted the
    block under the picture), and the prose around it, for the describer to
    ask the model which block is the legend when there is none
    (``figure_neighbourhoods``)."""
    figures: list[FigureRef] = []
    for is_supplement in (False, True):
        anchored = document_anchored_md_path(paper_id, supplement=is_supplement)
        if not anchored.exists():
            continue
        markdown = anchored.read_text()
        captions = block_texts(markdown)
        neighbourhoods = figure_neighbourhoods(markdown)
        for anchor in load_anchors(paper_id, supplement=is_supplement):
            parsed_id = parse_anchor(anchor.id)
            if parsed_id is None or parsed_id.kind != AnchorKind.FIGURE:
                continue
            if not document_image_path(
                paper_id, parsed_id.index, supplement=is_supplement
            ).exists():
                continue
            caption = captions.get(anchor.id) or None
            figures.append(
                FigureRef(
                    image_id=parsed_id.index,
                    is_supplement=is_supplement,
                    caption=caption,
                    caption_source=(
                        None
                        if caption is None
                        else CaptionSource.ADJACENT
                        if anchor.caption_adopted
                        else CaptionSource.DOCLING
                    ),
                    nearby=tuple(neighbourhoods.get(anchor.id, [])),
                )
            )
    return figures


async def handle_figure_description(task_id: int) -> None:
    """Describe every readable figure of the paper, one ``figure_descriptions``
    row each (see lib/agents/figure_describer.py). Not an agent run: the
    vision model is asked about each figure directly, so a re-run with
    context puts that context in its prompts rather than into a conversation."""
    paper_id: int
    additional_context: str | None
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return
        paper_id = task.paper_id
        additional_context = task.additional_context
        context_origin = task.context_origin

    figures = paper_figures(paper_id)
    # The describer has no conversation, so a note joins its vision prompts;
    # one that came down from a predecessor is labelled like the agents' are.
    notes = (
        curator_note_section(additional_context, context_origin)
        if additional_context is not None and context_origin is not None
        else additional_context
    )
    # Synchronous vision calls, one or more per figure; off the event loop so
    # the worker's other tasks keep going.
    described = await asyncio.to_thread(describe_figures, paper_id, figures, notes)
    logger.info(
        f'Paper {paper_id}: {len(figures)} figures visited, {len(described)} described'
    )

    with session_scope() as session:
        # Idempotent: delete-then-insert
        session.query(FigureDescriptionDB).filter(
            FigureDescriptionDB.paper_id == paper_id
        ).delete()
        session.add_all(
            figure_description_to_db(paper_id, figure) for figure in described
        )


def paper_text(paper_id: int, supplement_format: FileFormat | None = None) -> str:
    """The paper as the agents read it: ``fulltext_md`` with every described
    figure's description spliced in under its figure id (see
    lib/misc/pdf/figure_text.py). The same bytes for every agent on the paper,
    so the shared prompt-cache prefix holds; it changes when PDF parsing or
    Figure Description re-runs."""
    with session_scope() as session:
        figures = described_figures(session, paper_id)
        return splice_figure_descriptions(
            fulltext_md(paper_id, supplement_format), figures
        )


def citation_check(paper_id: int) -> Check:
    """The rule the output schema cannot express: every citation names a block
    the paper has and every quote is found in it.

    Handed to the repair loop (``run_with_checked_output``) is sent back to the model with the field, the anchor and what was wrong,
    instead of being stored. The block texts are read once per
    run, not per attempt. A figure's text is its legend plus its description,
    so a quote copied from the description checks out.
    """
    texts = paper_citation_texts(paper_id)
    return lambda output: verify_citations(output, texts)


def paper_citation_texts(paper_id: int) -> dict[str, str]:
    """Block id -> text for every block a citation can name, figures as
    their legend plus description (what ``citation_check`` checks against)."""
    with session_scope() as session:
        return figure_texts(
            paper_block_texts(paper_id), described_figures(session, paper_id)
        )


def cited_text(block: dict[str, Any]) -> str:
    """What a stored evidence block cites, as ``quote (anchor)`` per citation
    (just the anchor when the citation has no quote), joined with ``; ``.

    For prompts that name a patient by the text that established it, so a
    later agent can tell "Patient 1" of one paragraph from the "Patient 1"
    of another. Empty for a block with no citations (a curator-typed value,
    or a row from before slice 4 of docs/evidence-anchors-plan.md).
    """
    return '; '.join(
        f'{c["quote"]} ({c["anchor"]})' if c.get('quote') else c['anchor']
        for c in block.get('citations', [])
    )


def individual_extraction_message(
    session: Session, paper_id: int
) -> list[TResponseInputItem]:
    """The initial message the patient extraction agent gets for a paper.

    Paper context (with the figure descriptions spliced in) and the
    instructions. One function so anything that wants to run the agent
    outside the worker (lib/bin/individual_extraction_stability.py) sends
    exactly what production sends.
    """
    paper = session.get(PaperDB, paper_id)
    supplement_format = paper.supplement_format if paper else None
    gene_symbol = paper.gene.symbol if paper else None

    paper_markdown = paper_text(paper_id, supplement_format)
    return paper_input(
        format_paper_context(paper_markdown, gene_symbol),
        INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS,
    )


async def handle_individual_extraction(task_id: int) -> None:
    """Extract patient information from paper."""
    paper_id: int
    additional_context: str | None
    initial_message: list[TResponseInputItem] | None = None
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        paper_id = task.paper_id
        additional_context = task.additional_context
        budget_model = task.budget_model
        context_origin = task.context_origin
        initial_message = individual_extraction_message(session, paper_id)

    agent_sess = agent_session(task_id)

    if additional_context is not None and await continues_conversation(
        agent_sess, additional_context, context_origin
    ):
        # Follow-up: agent has context from conversation, just pass new instructions
        message: AgentInput = build_followup_prompt(additional_context)
        agent = individual_extraction_agent
    else:
        # Initial query: full message with paper + pedigree + instructions
        await agent_sess.clear_session()
        assert initial_message is not None
        message = initial_message
        agent = individual_extraction_agent
        message = with_curator_note(message, additional_context, context_origin)

    result = await run_with_checked_output(
        agent_on_tier(agent, budget_model),
        message,
        citation_check(paper_id),
        session=agent_sess,
    )
    parsed = cast(IndividualExtractionOutput, result.final_output)
    log_run_metrics('INDIVIDUAL_EXTRACTION', result)

    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        # Idempotent: delete existing families and patients, then re-insert both
        session.query(FamilyDB).filter(
            FamilyDB.paper_id == paper_id,
        ).delete()
        session.query(PatientDB).filter(
            PatientDB.paper_id == paper_id,
        ).delete()
        session.flush()

        # Insert families first so we have family IDs for patient assignment
        family_entries_by_id: dict[str, int] = {}
        for entry in parsed.families:
            db_family = family_to_db(paper_id, entry.family)
            session.add(db_family)
            session.flush()
            family_entries_by_id[entry.family.identifier.value] = db_family.id

        # Insert patients (identity only; demographics filled by a later agent)
        inserted: list[tuple[str, str, int]] = []
        for patient_info in parsed.patients:
            db_patient = patient_identity_to_db(paper_id, patient_info)
            # Use family_identifier from patient to find correct family
            family_id_value = patient_info.family_identifier.value
            if family_id_value in family_entries_by_id:
                db_patient.family_id = family_entries_by_id[family_id_value]
                db_patient.family_assignment_evidence = (
                    patient_info.family_identifier.model_dump()
                )
            session.add(db_patient)
            session.flush()
            inserted.append(
                (family_id_value, patient_info.identifier.value, db_patient.id)
            )
        patient_label_ids = individual_labels(inserted)

        def resolve_individual_or_family(about: str) -> dict[str, int]:
            patient_id = match_label(about, patient_label_ids)
            if patient_id is not None:
                return {'patient_id': patient_id}
            family_id = match_label(about, family_entries_by_id.items())
            return {'family_id': family_id} if family_id is not None else {}

        replace_flags(
            session,
            paper_id=paper_id,
            source=TaskType.INDIVIDUAL_EXTRACTION.name,
            flags=parsed.flags,
            resolve=resolve_individual_or_family,
        )


def family_identifier(patient: PatientDB) -> str | None:
    """The family a patient belongs to, as the paper names it."""
    return patient.family.identifier if patient.family else None


async def handle_individual_demographics(task_id: int) -> None:
    """Extract demographics for a single already-identified patient."""
    paper_id: int
    patient_id: int | None = None
    supplement_format: FileFormat | None = None
    additional_context: str | None = None
    patient_data: dict | None = None
    proband_identifier: str | None = None

    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        paper_id = task.paper_id
        patient_id = task.patient_id
        if patient_id is None:
            raise ValueError(
                f'Task {task_id}: INDIVIDUAL_DEMOGRAPHICS requires patient_id'
            )

        additional_context = task.additional_context
        budget_model = task.budget_model
        context_origin = task.context_origin

        paper = session.get(PaperDB, paper_id)
        supplement_format = paper.supplement_format if paper else None
        gene_symbol = paper.gene.symbol if paper else None

        patient_row = session.get(PatientDB, patient_id)
        if not patient_row:
            return

        patient_data = {
            'patient_id': patient_row.id,
            'identifier': patient_row.identifier,
            # The identifier is unique only within its family (two pedigrees
            # each have a II-1). Without the family the agent could not tell
            # which pedigree's II-1 it had: paper 160's three unnumbered
            # pedigrees gave 113 "which pedigree?" flags and wrong sex and
            # affected status (2026-11-11).
            'family_identifier': family_identifier(patient_row),
            'identifier_citations': cited_text(patient_row.identifier_evidence),
            'proband_status': patient_row.proband_status,
        }

        # Find the proband identifier within this patient's family so the agent
        # can determine relationship_to_proband consistently.
        proband_row = (
            session.query(PatientDB)
            .filter(
                PatientDB.family_id == patient_row.family_id,
                PatientDB.proband_status == ProbandStatus.Proband.value,
            )
            .first()
        )
        proband_identifier = proband_row.identifier if proband_row else None

    agent_sess = agent_session(task_id)
    task_data = (
        f'Patient JSON:\n{patient_data}\n\nProband Identifier:\n{proband_identifier}'
    )

    if additional_context is not None and await continues_conversation(
        agent_sess, additional_context, context_origin
    ):
        # Follow-up: agent has context from conversation
        message: AgentInput = build_followup_prompt(additional_context, task_data)
        agent = individual_demographics_agent
    else:
        # Initial query: build full message with paper + patient data + instructions
        await agent_sess.clear_session()
        paper_markdown = paper_text(paper_id, supplement_format)
        message = paper_input(
            format_paper_context(paper_markdown, gene_symbol),
            INDIVIDUAL_DEMOGRAPHICS_AGENT_INSTRUCTIONS,
            task_data,
        )
        agent = individual_demographics_agent
        message = with_curator_note(message, additional_context, context_origin)

    result, parsed = await run_with_manual_output(
        agent_on_tier(agent, budget_model),
        message,
        IndividualDemographics,
        check=citation_check(paper_id),
        session=agent_sess,
    )
    log_run_metrics('INDIVIDUAL_DEMOGRAPHICS', result)

    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        patient_row = session.get(PatientDB, patient_id)
        if not patient_row:
            return
        apply_individual_demographics(patient_row, parsed)
        replace_flags(
            session,
            paper_id=paper_id,
            source=TaskType.INDIVIDUAL_DEMOGRAPHICS.name,
            flags=parsed.flags,
            scope={'patient_id': patient_id},
        )


async def handle_segregation_evidence_extraction(task_id: int) -> None:
    """Extract segregation evidence from paper for a specific family."""
    paper_id: int = 0
    family_id: int | None = None
    supplement_format: FileFormat | None = None
    additional_context: str | None = None
    family_info: dict | None = None

    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        family_id = task.family_id
        if family_id is None:
            raise ValueError(
                f'Task {task_id}: SEGREGATION_EVIDENCE_EXTRACTION requires family_id'
            )

        paper_id = task.paper_id
        paper = session.get(PaperDB, task.paper_id)
        if not paper:
            return

        gene_symbol = paper.gene.symbol
        supplement_format = paper.supplement_format
        additional_context = task.additional_context
        budget_model = task.budget_model
        context_origin = task.context_origin

        family = session.get(FamilyDB, family_id)
        if not family:
            return

        # Load patients in family
        patients = (
            session.query(PatientDB).filter(PatientDB.family_id == family_id).all()
        )

        # Load variant links for this family
        patient_ids = [p.id for p in patients]
        variant_links = (
            session.query(PatientVariantOccurrenceDB)
            .filter(PatientVariantOccurrenceDB.patient_id.in_(patient_ids))
            .all()
            if patient_ids
            else []
        )

        # Build family structure info
        family_info = {
            'family_identifier': family.identifier,
            'patients': [
                {
                    'id': p.id,
                    'identifier': p.identifier,
                    'affected_status': p.affected_status,
                    'proband_status': p.proband_status,
                }
                for p in patients
            ],
            'patient_variant_occurrences': [
                {
                    'patient_id': vl.patient_id,
                    'variant_id': vl.variant_id,
                    'zygosity': vl.zygosity,
                    'variant_inheritance': vl.variant_inheritance,
                }
                for vl in variant_links
            ],
        }

    agent_sess = agent_session(task_id)
    task_data = f'Family Structure: {json.dumps(family_info, indent=2, default=str)}'

    if additional_context is not None and await continues_conversation(
        agent_sess, additional_context, context_origin
    ):
        # Follow-up: agent has context from conversation
        message: AgentInput = build_followup_prompt(additional_context, task_data)
        agent = segregation_evidence_extractor
    else:
        # Initial query: build full message with paper + family data + instructions
        await agent_sess.clear_session()
        paper_markdown = paper_text(paper_id, supplement_format)
        message = paper_input(
            format_paper_context(paper_markdown, gene_symbol),
            SEGREGATION_EVIDENCE_AGENT_INSTRUCTIONS,
            task_data,
        )
        agent = segregation_evidence_extractor
        message = with_curator_note(message, additional_context, context_origin)

    result = await run_with_checked_output(
        agent_on_tier(agent, budget_model),
        message,
        citation_check(paper_id),
        session=agent_sess,
    )
    log_run_metrics('SEGREGATION_EVIDENCE_EXTRACTION', result)

    # Store results in new session
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        session.query(SegregationEvidenceDB).filter(
            SegregationEvidenceDB.family_id == family_id
        ).delete()
        session.flush()

        # Convert and insert
        db_evidence = segregation_evidence_to_db(family_id, result.final_output)
        session.add(db_evidence)

        members = session.query(PatientDB).filter(PatientDB.family_id == family_id)

        def resolve_member(about: str) -> dict[str, int]:
            patient_id = match_label(about, [(m.identifier, m.id) for m in members])
            return {'patient_id': patient_id} if patient_id is not None else {}

        replace_flags(
            session,
            paper_id=paper_id,
            source=TaskType.SEGREGATION_EVIDENCE_EXTRACTION.name,
            flags=result.final_output.flags,
            scope={'family_id': family_id},
            resolve=resolve_member,
        )


class SegregationBasis(NamedTuple):
    """What the segregation agent counts against: the variants that segregate
    and the testing methods that set the family's sequencing methodology."""

    variant_ids: list[int]
    methods: list[str]
    # True when both come from a proband's links; False for the fallback.
    from_proband: bool


def segregation_basis(
    proband_ids: set[int], links: list[PatientVariantOccurrenceDB]
) -> SegregationBasis:
    """The variants a family's segregation is about, and whose testing
    methods set its methodology.

    Normally the proband's: segregation implicates the locus of the proband's
    variant(s), and the SOP (v12, p. 35) grades the methodology by how the
    proband was tested. When no proband has a link -- no member is marked
    proband, or the proband's link is missing (187 families on dev,
    2026-11-23) -- every variant linked in the family and every tested
    member's methods stand in, and the agent flags the result inferred.
    """
    proband_links = [link for link in links if link.patient_id in proband_ids]
    source = proband_links or links
    variant_ids = sorted(
        {link.variant_id for link in source if link.variant_id is not None}
    )
    methods = sorted({m for link in source for m in (link.testing_methods or [])})
    return SegregationBasis(variant_ids, methods, bool(proband_links))


def segregation_genotype(
    links: list[PatientVariantOccurrenceDB], variant_ids: list[int]
) -> dict[str, str]:
    """A family member's genotype for each segregating variant, keyed by
    variant id: "tested carrier" when their link to it names a testing method
    (the paper reports their own result; Unknown when it names none),
    "untested carrier" when the link names none (the occurrence agent placed
    the variant on them by inference: a carrier symbol, a parent named as the
    origin, a parent of a homozygous child), "no result" with no link.

    Per variant, so a sibling tested for one of a compound-het proband's
    variants and only inferred for the other is not read as tested for both;
    and only the segregating variants, so a link to any other variant never
    counts. The ClinGen SOP counts an affected relative only once genotyped;
    the agent counted every affected member, so a family with two of five
    affected members tested reached 5 segregations (dev, paper 181,
    2026-11-23). "No result" covers both untested and tested negative, which
    the links cannot tell apart, so it is never counted as genotyped.
    """
    genotype = {}
    for variant_id in variant_ids:
        own = [link for link in links if link.variant_id == variant_id]
        if not own:
            genotype[str(variant_id)] = 'no result'
        elif any(link.testing_methods for link in own):
            genotype[str(variant_id)] = 'tested carrier'
        else:
            genotype[str(variant_id)] = 'untested carrier'
    return genotype


def obligate_carrier_claim(patient: PatientDB) -> str | None:
    """Who recorded this patient as an obligate carrier, for the segregation
    count: 'curator' when the switch carries a curator's edit note, 'extraction'
    when the demographics step set it, None when it is off.

    Until 2026-12-17 the switch never reached the count, so a curator who
    turned it on changed nothing: on dev 26 people carried it in dominant or
    X-linked families and the count treated 2 of them as obligate carriers.
    The two sources are told apart because a curator's is a decision and the
    step's is a reading the count checks against the pedigree (its older
    values came from a looser definition, "parent of affected child").
    """
    if not patient.is_obligate_carrier:
        return None
    evidence = patient.is_obligate_carrier_evidence or {}
    return 'curator' if evidence.get('human_edit_note') else 'extraction'


async def handle_segregation_analysis_computed(task_id: int) -> None:
    """Compute segregation analysis metrics for a specific family using ClinGen methodology."""
    family_id: int | None = None
    additional_context: str | None = None
    family_info: dict | None = None
    paper_id: int | None = None
    supplement_format: FileFormat | None = None

    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        family_id = task.family_id
        if family_id is None:
            raise ValueError(
                f'Task {task_id}: SEGREGATION_ANALYSIS_COMPUTED requires family_id'
            )

        paper = session.get(PaperDB, task.paper_id)
        if not paper:
            return

        paper_id = task.paper_id
        gene_symbol = paper.gene.symbol
        supplement_format = paper.supplement_format
        additional_context = task.additional_context
        budget_model = task.budget_model
        context_origin = task.context_origin

        family = session.get(FamilyDB, family_id)
        if not family:
            return

        # Load patients in family
        patients = (
            session.query(PatientDB).filter(PatientDB.family_id == family_id).all()
        )

        # Load variant links for this family
        patient_ids = [p.id for p in patients]
        variant_links = (
            session.query(PatientVariantOccurrenceDB)
            .filter(PatientVariantOccurrenceDB.patient_id.in_(patient_ids))
            .all()
            if patient_ids
            else []
        )

        # Load segregation evidence for this family
        seg_evidence = (
            session.query(SegregationEvidenceDB)
            .filter(SegregationEvidenceDB.family_id == family_id)
            .first()
        )

        basis = segregation_basis(
            {p.id for p in patients if p.proband_status == ProbandStatus.Proband.value},
            variant_links,
        )

        # Build input for agent
        family_info = {
            'family_identifier': family.identifier,
            'segregating_variant_ids': basis.variant_ids,
            # Scores a family whose links are all Unknown (scoring_method).
            'paper_inheritance_mode': paper.disease_inheritance_mode,
            'sequencing_methods': {
                'testing_methods': basis.methods,
                'source': 'the proband'
                if basis.from_proband
                else 'every tested member: no proband has a variant link',
            },
            'patients': [
                {
                    'id': p.id,
                    'identifier': p.identifier,
                    'affected_status': p.affected_status,
                    'proband_status': p.proband_status,
                    'relationship_to_proband': p.relationship_to_proband,
                    'sex': p.sex,
                    'obligate_carrier': obligate_carrier_claim(p),
                    'genotype': segregation_genotype(
                        [vl for vl in variant_links if vl.patient_id == p.id],
                        basis.variant_ids,
                    ),
                }
                for p in patients
            ],
            'patient_variant_occurrences': [
                {
                    'patient_id': vl.patient_id,
                    'variant_id': vl.variant_id,
                    'zygosity': vl.zygosity,
                    'inheritance': vl.inheritance,
                    'testing_methods': vl.testing_methods,
                }
                for vl in variant_links
            ],
            'segregation_evidence': {
                'extracted_lod_score': seg_evidence.extracted_lod_score
                if seg_evidence
                else None,
                'has_unexplainable_non_segregations': seg_evidence.has_unexplainable_non_segregations
                if seg_evidence
                else None,
            }
            if seg_evidence
            else None,
        }

    agent_sess = agent_session(task_id)
    task_data = (
        f'Family Structure and Data: {json.dumps(family_info, indent=2, default=str)}'
    )

    if additional_context is not None and await continues_conversation(
        agent_sess, additional_context, context_origin
    ):
        # Follow-up: agent has context from conversation
        message: AgentInput = build_followup_prompt(additional_context, task_data)
    else:
        # Initial query: build full message with paper + family data + instructions
        await agent_sess.clear_session()
        paper_markdown = paper_text(paper_id, supplement_format)
        message = paper_input(
            format_paper_context(paper_markdown, gene_symbol),
            SEGREGATION_ANALYSIS_COMPUTED_AGENT_INSTRUCTIONS,
            task_data,
        )
        message = with_curator_note(message, additional_context, context_origin)

    result = await Runner.run(
        agent_on_tier(segregation_analysis_computed_agent, budget_model),
        message,
        session=agent_sess,
    )
    log_run_metrics('SEGREGATION_ANALYSIS_COMPUTED', result)

    # Store results in new session
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        session.query(SegregationAnalysisComputedDB).filter(
            SegregationAnalysisComputedDB.family_id == family_id
        ).delete()
        session.flush()

        # Convert and insert
        db_computed = segregation_analysis_computed_to_db(
            family_id, result.final_output
        )
        session.add(db_computed)

        members = session.query(PatientDB).filter(PatientDB.family_id == family_id)
        member_labels = [(m.identifier, m.id) for m in members]

        def resolve_member(about: str) -> dict[str, int]:
            patient_id = match_label(about, member_labels)
            return {'patient_id': patient_id} if patient_id is not None else {}

        replace_flags(
            session,
            paper_id=task.paper_id,
            source=TaskType.SEGREGATION_ANALYSIS_COMPUTED.name,
            flags=flags_of(result.final_output),
            scope={'family_id': family_id},
            resolve=resolve_member,
        )


async def handle_variant_harmonization(task_id: int) -> None:
    """Harmonize a variant to standard genomic coordinates."""
    variant_id: int | None = None
    paper_id: int
    additional_context: str | None = None
    variant_input: dict | None = None

    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        variant_id = task.variant_id
        paper_id = task.paper_id
        if variant_id is None:
            raise ValueError(
                f'Task {task_id}: VARIANT_HARMONIZATION requires variant_id'
            )

        additional_context = task.additional_context
        budget_model = task.budget_model
        context_origin = task.context_origin

        paper = session.get(PaperDB, task.paper_id)
        if not paper:
            return

        variant_row = session.get(VariantDB, variant_id)
        if not variant_row:
            return

        # Extract variant payload
        variant_input = {
            'gene_symbol': paper.gene.symbol,
            **{f: getattr(variant_row, f) for f in Variant.model_fields},
        }

    agent_sess = agent_session(task_id)
    task_data = f'Variant JSON:\n{json.dumps(variant_input, indent=2)}'

    if additional_context is not None and await continues_conversation(
        agent_sess, additional_context, context_origin
    ):
        # Follow-up: agent has context from conversation
        message: AgentInput = build_followup_prompt(additional_context, task_data)
    else:
        # Initial query: build full message with variant data + instructions
        await agent_sess.clear_session()
        message = f'{task_data}\n\n{VARIANT_HARMONIZATION_AGENT_INSTRUCTIONS}'
        message = with_curator_note(message, additional_context, context_origin)

    result = await Runner.run(
        agent_on_tier(variant_harmonization_agent, budget_model),
        message,
        max_turns=20,
        session=agent_sess,
    )
    log_run_metrics('VARIANT_HARMONIZATION', result)

    # Check if rate limited (only if harmonization actually failed)
    if result.final_output and result.final_output.value:
        hv = result.final_output.value
        has_resolved = any(
            [
                hv.gnomad_style_coordinates,
                hv.rsid,
                hv.caid,
                hv.hgvs_g,
                hv.hgvs_c,
            ]
        )

        if not has_resolved:
            reasoning_text = result.final_output.reasoning or ''
            # Only raise if reasoning indicates rate limit caused the failure
            # Avoid false positives from "429" appearing in variant coordinates
            if any(
                [
                    'http 429' in reasoning_text.lower(),
                    'too many requests' in reasoning_text.lower(),
                    'rate limit' in reasoning_text.lower()
                    and (
                        'prevented' in reasoning_text.lower()
                        or 'failed' in reasoning_text.lower()
                    ),
                ]
            ):
                raise RateLimitError(
                    f'VARIANT_HARMONIZATION rate limited: {reasoning_text[:200]}'
                )

    # The g., gnomAD coordinates and p. are derived by code from the c. the
    # agent settled on, not taken from what it copied out of tool replies
    # (check_harmonized_variant); where they differ, a flag says so.
    check_flags: list[ReasoningFlag] = []
    if result.final_output and result.final_output.value:
        checked, check_flags = await asyncio.to_thread(
            check_harmonized_variant, result.final_output.value
        )
        result.final_output.value = checked

    # Update DB with results
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        # Idempotent: delete-then-insert
        session.query(HarmonizedVariantDB).filter(
            HarmonizedVariantDB.variant_id == variant_id
        ).delete()

        session.add(harmonized_variant_to_db(variant_id, result.final_output))
        replace_flags(
            session,
            paper_id=task.paper_id,
            source=TaskType.VARIANT_HARMONIZATION.name,
            flags=[*flags_of(result.final_output), *check_flags],
            scope={'variant_id': variant_id},
        )


async def handle_variant_annotation(task_id: int) -> None:
    """Enrich harmonized variants with annotations."""
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        paper = session.get(PaperDB, task.paper_id) if task else None
        if not task or not paper:
            return

        if task.variant_id is None:
            raise ValueError(f'Task {task_id}: VARIANT_ANNOTATION requires variant_id')

        gene_symbol = paper.gene.symbol

        query = (
            session.query(HarmonizedVariantDB)
            .join(VariantDB, HarmonizedVariantDB.variant_id == VariantDB.id)
            .filter(VariantDB.paper_id == task.paper_id)
            .filter(HarmonizedVariantDB.variant_id == task.variant_id)
        )
        rows = query.order_by(VariantDB.id).all()

        # Skip enrichment if harmonization did not succeed
        rows = [r for r in rows if is_harmonized(r)]

        if not rows:
            logger.info(
                f'Task {task_id}: Skipping enrichment - variant failed to harmonize'
            )
            return

        harmonized_variants = [
            HarmonizedVariant(
                gnomad_style_coordinates=r.gnomad_style_coordinates,
                rsid=r.rsid,
                caid=r.caid,
                hgvs_c=r.hgvs_c,
                hgvs_p=r.hgvs_p,
                hgvs_g=r.hgvs_g,
            )
            for r in rows
        ]
        variant_ids = [r.variant_id for r in rows]

    # Offload blocking enrichment to thread (outside session context)
    enriched_variants = await asyncio.to_thread(
        enrich_variants_batch,
        harmonized_variants,
        gene_symbol,
    )

    # Store results in new session
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        # Idempotent: delete-then-insert (for this specific variant)
        session.query(AnnotatedVariantDB).filter(
            AnnotatedVariantDB.variant_id == task.variant_id
        ).delete()

        for var_id, ev in zip(variant_ids, enriched_variants):
            session.add(
                AnnotatedVariantDB(
                    variant_id=var_id,
                    gnomad_style_coordinates=ev.gnomad_style_coordinates,
                    rsid=ev.rsid,
                    caid=ev.caid,
                    clinvar_variation_id=ev.clinvar_variation_id,
                    pathogenicity=ev.pathogenicity,
                    submissions=ev.submissions,
                    stars=ev.stars,
                    exon=ev.exon,
                    intron=ev.intron,
                    vep_consequence=ev.vep_consequence,
                    revel=ev.revel,
                    alphamissense_class=ev.alphamissense_class,
                    alphamissense_score=ev.alphamissense_score,
                    spliceai=ev.spliceai.model_dump() if ev.spliceai else None,
                    gnomad_top_level_af=ev.gnomad_top_level_af,
                    gnomad_ac=ev.gnomad_ac,
                    gnomad_an=ev.gnomad_an,
                    gnomad_popmax_af=ev.gnomad_popmax_af,
                    gnomad_popmax_population=ev.gnomad_popmax_population,
                    gnomad_popmax_ac=ev.gnomad_popmax_ac,
                    gnomad_popmax_an=ev.gnomad_popmax_an,
                )
            )


async def handle_individual_variant_occurrence(task_id: int) -> None:
    """Link patients to variants with inheritance info."""
    paper_id: int
    structured_variants: list
    structured_patients: list
    additional_context: str | None
    supplement_format: FileFormat | None = None
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        paper_id = task.paper_id
        additional_context = task.additional_context
        budget_model = task.budget_model
        context_origin = task.context_origin

        paper = session.get(PaperDB, paper_id)
        supplement_format = paper.supplement_format if paper else None
        gene_symbol = paper.gene.symbol if paper else None

        variant_rows = (
            session.query(VariantDB)
            .filter(VariantDB.paper_id == paper_id)
            .order_by(VariantDB.id)
            .all()
        )
        structured_variants = [
            {
                'variant_id': v.id,
                'variant_quote': v.variant_evidence['value'],
            }
            for v in variant_rows
        ]

        patient_rows = (
            session.query(PatientDB)
            .filter(PatientDB.paper_id == paper_id)
            .order_by(PatientDB.id)
            .all()
        )
        structured_patients = [
            {
                'patient_id': p.id,
                'identifier': p.identifier,
                'family': p.family.identifier,
                'identifier_citations': cited_text(p.identifier_evidence),
            }
            for p in patient_rows
        ]

    agent_sess = agent_session(task_id)
    task_data = f'Variants JSON:\n{structured_variants}\n\nPatients JSON:\n{structured_patients}'

    if additional_context is not None and await continues_conversation(
        agent_sess, additional_context, context_origin
    ):
        # Follow-up: agent has context from conversation
        message: AgentInput = build_followup_prompt(additional_context, task_data)
        agent = individual_variant_occurrence_agent
    else:
        # Initial query: build full message with paper + variant/patient data + instructions
        await agent_sess.clear_session()
        paper_markdown = paper_text(paper_id, supplement_format)
        message = paper_input(
            format_paper_context(paper_markdown, gene_symbol),
            INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS,
            task_data,
        )
        agent = individual_variant_occurrence_agent
        message = with_curator_note(message, additional_context, context_origin)

    result = await run_with_checked_output(
        agent_on_tier(agent, budget_model),
        message,
        citation_check(paper_id),
        session=agent_sess,
    )
    parsed = cast(IndividualVariantOccurrenceOutput, result.final_output)
    log_run_metrics('INDIVIDUAL_VARIANT_OCCURRENCE', result)

    with session_scope() as session:
        # Idempotent: delete-then-insert
        session.query(PatientVariantOccurrenceDB).filter(
            PatientVariantOccurrenceDB.paper_id == paper_id
        ).delete()
        for link in parsed.links:
            session.add(patient_variant_occurrence_to_db(paper_id, link))
        session.flush()

        # Clear any existing pairing and reasoning (idempotent re-run support)
        # Compound het evaluation will be done by a separate agent
        db_links = (
            session.query(PatientVariantOccurrenceDB)
            .filter(PatientVariantOccurrenceDB.paper_id == paper_id)
            .all()
        )
        for db_link in db_links:
            db_link.paired_variant_link_id = None
            db_link.paired_variant_reasoning = None
        session.flush()

        # Update paper-level disease_name if provided by the agent (case-level context)
        if parsed.disease_name is not None:
            paper = session.get(PaperDB, paper_id)
            if paper:
                paper.disease_name = parsed.disease_name.value
                paper.disease_name_evidence = parsed.disease_name.model_dump()

        patient_label_ids = individual_labels(
            (p['family'], p['identifier'], p['patient_id']) for p in structured_patients
        )
        variant_labels = [
            (v['variant_quote'], v['variant_id']) for v in structured_variants
        ]

        def resolve_individual_or_variant(about: str) -> dict[str, int]:
            # "patient / variant" names a pair and links the occurrence row
            # just written for it. A patient alone links that patient's
            # only link when there is exactly one (the agent writes the
            # patient's identifier for most flags about their link); with
            # several, the flag stays on the patient.
            pair = split_pair(about)
            patient_half, variant_half = pair if pair else (about, about)
            links: dict[str, int] = {}
            patient_id = match_label(patient_half, patient_label_ids)
            if patient_id is not None:
                links['patient_id'] = patient_id
            variant_id = match_label(variant_half, variant_labels)
            if variant_id is not None:
                links['variant_id'] = variant_id
            if patient_id is None:
                return links
            query = session.query(
                PatientVariantOccurrenceDB.id, PatientVariantOccurrenceDB.variant_id
            ).filter(
                PatientVariantOccurrenceDB.paper_id == paper_id,
                PatientVariantOccurrenceDB.patient_id == patient_id,
            )
            if variant_id is not None:
                query = query.filter(
                    PatientVariantOccurrenceDB.variant_id == variant_id
                )
            occurrences = query.all()
            if len(occurrences) == 1:
                links['occurrence_id'] = occurrences[0][0]
                links['variant_id'] = occurrences[0][1]
            return links

        replace_flags(
            session,
            paper_id=paper_id,
            source=TaskType.INDIVIDUAL_VARIANT_OCCURRENCES.name,
            flags=parsed.flags,
            resolve=resolve_individual_or_variant,
        )


async def handle_compound_het_evaluation(task_id: int) -> None:
    """Evaluate heterozygous variant pairs for compound heterozygous genotypes."""
    paper_id: int
    patient_id: int | None = None
    supplement_format: FileFormat | None = None

    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        paper_id = task.paper_id
        patient_id = task.patient_id
        budget_model = task.budget_model
        if patient_id is None:
            raise ValueError(
                f'Task {task_id}: COMPOUND_HET_EVALUATION requires patient_id'
            )

        # Load all heterozygous variants for this patient
        het_links = (
            session.query(PatientVariantOccurrenceDB)
            .filter(
                PatientVariantOccurrenceDB.patient_id == patient_id,
                PatientVariantOccurrenceDB.paper_id == paper_id,
                PatientVariantOccurrenceDB.zygosity == Zygosity.heterozygous.value,
            )
            .all()
        )

        # If fewer than 2 heterozygous variants, nothing to evaluate
        if len(het_links) < 2:
            return

        # Load patient and paper data
        patient = session.get(PatientDB, patient_id)
        paper = session.get(PaperDB, paper_id)
        if not patient or not paper:
            return
        gene_symbol = paper.gene.symbol

        supplement_format = paper.supplement_format

        # Build message with patient info and variants; the figure
        # descriptions (pedigree, parental traces) are in the paper text.
        variants_json = [
            {
                'variant_id': link.variant_id,
                'description': (
                    link.variant.variant_evidence.get('value', '')
                    if isinstance(link.variant.variant_evidence, dict)
                    else ''
                ),
            }
            for link in het_links
        ]

        # Get paper markdown
        paper_markdown = paper_text(paper_id, supplement_format)
        message = paper_input(
            format_paper_context(paper_markdown, gene_symbol),
            COMPOUND_HET_AGENT_INSTRUCTIONS,
            f'Patient: {patient.identifier}\n\n'
            f'Heterozygous Variants for This Patient:\n'
            f'{json.dumps(variants_json, indent=2)}',
        )

        agent_to_use = compound_het_agent

    result = await Runner.run(
        agent_on_tier(agent_to_use, budget_model),
        message,
    )
    log_run_metrics('COMPOUND_HET_EVALUATION', result)

    with session_scope() as session:
        het_rows = (
            session.query(PatientVariantOccurrenceDB)
            .filter(
                PatientVariantOccurrenceDB.paper_id == paper_id,
                PatientVariantOccurrenceDB.patient_id == patient_id,
            )
            .all()
        )
        variant_labels = [
            (
                row.variant.variant_evidence.get('value')
                if isinstance(row.variant.variant_evidence, dict)
                else None,
                row.variant_id,
            )
            for row in het_rows
        ]
        occurrence_by_variant = {row.variant_id: row.id for row in het_rows}

        def resolve_het_variant(about: str) -> dict[str, int]:
            # One variant, or a pair as "first / second": the pair links
            # both occurrences so the flag shows on both rows.
            pair = split_pair(about)
            first, second = pair if pair else (about, None)
            variant_id = match_label(first, variant_labels)
            if variant_id is None:
                return {}
            links = {
                'variant_id': variant_id,
                'occurrence_id': occurrence_by_variant[variant_id],
            }
            partner_id = match_label(second, variant_labels) if second else None
            if partner_id is not None and partner_id != variant_id:
                links['paired_occurrence_id'] = occurrence_by_variant[partner_id]
            return links

        replace_flags(
            session,
            paper_id=paper_id,
            source=TaskType.COMPOUND_HET_EVALUATION.name,
            flags=flags_of(result.final_output),
            scope={'patient_id': patient_id},
            resolve=resolve_het_variant,
        )

        # For each pair in the result, set the pairing and reasoning
        for pair in result.final_output.pairs:
            link_a = (
                session.query(PatientVariantOccurrenceDB)
                .filter(
                    PatientVariantOccurrenceDB.patient_id == patient_id,
                    PatientVariantOccurrenceDB.paper_id == paper_id,
                    PatientVariantOccurrenceDB.variant_id == pair.variant_id_a,
                )
                .first()
            )
            link_b = (
                session.query(PatientVariantOccurrenceDB)
                .filter(
                    PatientVariantOccurrenceDB.patient_id == patient_id,
                    PatientVariantOccurrenceDB.paper_id == paper_id,
                    PatientVariantOccurrenceDB.variant_id == pair.variant_id_b,
                )
                .first()
            )

            if link_a and link_b:
                # Bidirectionally set pairing
                link_a.paired_variant_link_id = link_b.id
                link_b.paired_variant_link_id = link_a.id
                # The same evidence on both halves
                reasoning_block = ReasoningBlock[bool](
                    value=True, reasoning=pair.reasoning
                ).model_dump()
                link_a.paired_variant_reasoning = reasoning_block
                link_b.paired_variant_reasoning = reasoning_block
                # JSON columns require flag_modified to track changes
                flag_modified(link_a, 'paired_variant_reasoning')
                flag_modified(link_b, 'paired_variant_reasoning')
                clear_signoff(session, paper_id, [link_a, link_b])

        session.flush()


REUSED_HPO_LINK_PREFIX = 'Reused the link '
ORIGINAL_REASONING_LABEL = 'Original reasoning: '


def _original_hpo_reasoning(source: PhenotypeDB | None) -> str | None:
    """The HPO agent's own reasoning behind the link being copied, so a
    curator reads why the term fits and not only that it was reused. A
    source that was itself a reuse passes on the original it carried, so
    the chain never nests; one reused before that was kept has none."""
    if source is None or source.hpo is None or not source.hpo.reasoning:
        return None
    text = source.hpo.reasoning.strip()
    if text.startswith(REUSED_HPO_LINK_PREFIX):
        _, _, original = text.partition(ORIGINAL_REASONING_LABEL)
        return original.strip() or None
    return text


def reused_hpo_link_reasoning(
    session: Session, cached: CachedHpoLink, paper_id: int
) -> str:
    """Why a phenotype carries an HPO term the agent never chose for it: the
    identical concept was linked before, and that link is copied, along with
    the reasoning the HPO agent gave for it. Names the patient it came from
    (and whether that was in this paper), never the phenotype's database id,
    which a curator cannot follow and which may no longer exist once that
    patient's phenotypes are re-extracted. A curated link carries no agent
    reasoning ('Manually linked by curator' says nothing "by a curator"
    does not), so none is added."""
    source = session.get(PhenotypeDB, cached.source_phenotype_id)
    where = 'elsewhere'
    if source is not None:
        who = source.patient.identifier
        where = (
            f'for {who} in this paper'
            if source.paper_id == paper_id
            else f'for {who} in another paper'
        )
    by = ' by a curator' if cached.curated else ''
    reused = (
        f'{REUSED_HPO_LINK_PREFIX}{cached.hpo_id} ({cached.hpo_name}) already '
        f'made{by} {where} for the identical concept.'
    )
    original = None if cached.curated else _original_hpo_reasoning(source)
    return f'{reused} {ORIGINAL_REASONING_LABEL}{original}' if original else reused


async def handle_phenotype_extraction(task_id: int) -> None:
    """Extract phenotypes for a specific patient in paper."""
    paper_id: int
    patient_id: int | None = None
    supplement_format: FileFormat | None = None
    additional_context: str | None = None
    patient_data: dict | None = None

    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        paper_id = task.paper_id
        patient_id = task.patient_id
        if patient_id is None:
            raise ValueError(
                f'Task {task_id}: PHENOTYPE_EXTRACTION requires patient_id'
            )

        additional_context = task.additional_context
        budget_model = task.budget_model
        context_origin = task.context_origin

        paper = session.get(PaperDB, paper_id)
        supplement_format = paper.supplement_format if paper else None
        gene_symbol = paper.gene.symbol if paper else None

        patient_row = session.get(PatientDB, patient_id)
        if not patient_row:
            return

        patient_data = {
            'patient_id': patient_row.id,
            'identifier': patient_row.identifier,
            # Unique only within its family; see handle_individual_demographics.
            'family_identifier': family_identifier(patient_row),
            'identifier_citations': cited_text(patient_row.identifier_evidence),
            # Without it the agent cannot tell a carrier from an affected
            # relative and gives both the family's disease (paper 45, 2026-09-30).
            'affected_status': patient_row.affected_status,
        }

    agent_sess = agent_session(task_id)
    task_data = f'Structured Patient JSON:\n{[patient_data]}'

    if additional_context is not None and await continues_conversation(
        agent_sess, additional_context, context_origin
    ):
        # Follow-up: agent has context from conversation
        message: AgentInput = build_followup_prompt(additional_context, task_data)
        agent = patient_phenotype_linking_agent
    else:
        # Initial query: build full message with paper + patient data + instructions
        await agent_sess.clear_session()
        paper_markdown = paper_text(paper_id, supplement_format)
        message = paper_input(
            format_paper_context(paper_markdown, gene_symbol),
            PATIENT_PHENOTYPE_LINKING_AGENT_INSTRUCTIONS,
            task_data,
        )
        agent = patient_phenotype_linking_agent
        message = with_curator_note(message, additional_context, context_origin)

    result = await run_with_checked_output(
        agent_on_tier(agent, budget_model),
        message,
        citation_check(paper_id),
        session=agent_sess,
    )
    log_run_metrics('PHENOTYPE_EXTRACTION', result)

    # Update DB with results
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        # A curator's note on this run (its own or inherited) skips the HPO
        # link cache below, so the HPO agent, which inherits it, actually sees it.
        has_curator_notes = additional_context is not None

        # Idempotent: delete-then-insert
        # Phenotypes are scoped by patient_id, which is already run-versioned
        session.query(PhenotypeDB).filter(PhenotypeDB.patient_id == patient_id).delete()

        # Insert results
        parsed_phenotypes = cast(PhenotypeExtractionOutput, result.final_output)
        phenotype_rows: list[PhenotypeDB] = []
        for phenotype in parsed_phenotypes.phenotypes:
            # Ensure patient_id is set on the phenotype
            if phenotype.patient_id is None or phenotype.patient_id != patient_id:
                phenotype.patient_id = patient_id
            phenotype_db = phenotype_to_db(paper_id, phenotype)
            # A concept linked before gets that link now, so it never needs an
            # HPO_LINKING task (enqueue_successors skips phenotypes that
            # already have one).
            # Unless the curator gave the paper global context: a link made
            # without it must not stand in for the HPO agent, which would
            # otherwise never see the context.
            cached = (
                lookup_hpo_link(phenotype_db.concept)
                if is_cacheable(phenotype_db) and not has_curator_notes
                else None
            )
            if cached is not None:
                phenotype_db.hpo = HpoDB(
                    hpo_id=cached.hpo_id,
                    hpo_name=cached.hpo_name,
                    reasoning=reused_hpo_link_reasoning(session, cached, paper_id),
                )
            session.add(phenotype_db)
            phenotype_rows.append(phenotype_db)
        session.flush()

        def resolve_phenotype(about: str) -> dict[str, int]:
            phenotype_id = match_label(
                about, [(row.concept, row.id) for row in phenotype_rows]
            )
            return {'phenotype_id': phenotype_id} if phenotype_id is not None else {}

        replace_flags(
            session,
            paper_id=paper_id,
            source=TaskType.PHENOTYPE_EXTRACTION.name,
            flags=parsed_phenotypes.flags,
            scope={'patient_id': patient_id},
            resolve=resolve_phenotype,
        )


async def handle_hpo_linking(task_id: int) -> None:
    """Link a phenotype to HPO terms."""
    phenotype_id: int | None = None
    paper_id: int
    additional_context: str | None = None
    phenotype_data: dict | None = None

    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        paper_id = task.paper_id
        phenotype_id = task.phenotype_id
        if phenotype_id is None:
            raise ValueError(f'Task {task_id}: HPO_LINKING requires phenotype_id')

        additional_context = task.additional_context
        context_origin = task.context_origin

        phenotype_row = session.get(PhenotypeDB, phenotype_id)
        if not phenotype_row:
            return

        candidates = candidate_terms(str(phenotype_row.concept))

        paper = session.get(PaperDB, paper_id)
        supplement_format = paper.supplement_format if paper else None
        gene_symbol = paper.gene.symbol if paper else None

        # Everything the rest of the handler needs from the row is copied out
        # here: the session commits on exit and expires the row, so reading
        # an attribute of it later raises DetachedInstanceError.
        patient_id = phenotype_row.patient_id
        patient_row = phenotype_row.patient
        evidence = phenotype_row.concept_evidence or {}
        # The concept is a short label; the linker reads it against the paper,
        # starting from the passages it was taken from. Linked from the label
        # alone, it was too literal (curator reports, 2026-11-30).
        phenotype_data = {
            'phenotype_id': phenotype_row.id,
            'individual': patient_row.identifier if patient_row else None,
            'concept': phenotype_row.concept,
            'concept_citations': cited_text(evidence),
            'concept_basis': evidence.get('reasoning'),
            'onset': phenotype_row.onset,
            'location': phenotype_row.location,
            'severity': phenotype_row.severity,
            'modifier': phenotype_row.modifier,
            'negated': phenotype_row.negated,
            'uncertain': phenotype_row.uncertain,
            'family_history': phenotype_row.family_history,
            'candidates': candidates,
        }

    agent_sess = agent_session(task_id)
    task_data = f'Phenotype JSON:\n{json.dumps(phenotype_data, indent=2)}'

    if additional_context is not None and await continues_conversation(
        agent_sess, additional_context, context_origin
    ):
        # Follow-up: agent has context from conversation
        message: AgentInput = build_followup_prompt(additional_context, task_data)
    else:
        # Initial query: the paper, the instructions, then the phenotype, so
        # the paper block and instructions are written to the prompt cache by
        # the paper's first HPO Linking run and read by the rest (the fan-out
        # gate runs that first one alone). A follow-up lands here too when
        # there is no conversation to follow up on -- a link reused from the
        # HPO link cache never ran the agent.
        await agent_sess.clear_session()
        message = paper_input(
            format_paper_context(paper_text(paper_id, supplement_format), gene_symbol),
            HPO_LINKING_AGENT_INSTRUCTIONS,
            task_data,
        )
        message = with_curator_note(message, additional_context, context_origin)

    try:
        result = await Runner.run(
            hpo_linking_agent,
            message,
            max_turns=20,
            session=agent_sess,
        )
        log_run_metrics(
            'HPO_LINKING',
            result,
            paper_id=task_id,
            phenotype_id=phenotype_id,
            concept=phenotype_data['concept'],
        )
        hpo_result = result.final_output
    except MaxTurnsExceeded:
        # An ambiguous phenotype exploring the ontology graph exhausts the
        # turn budget rather than erroring cleanly. A retry from scratch
        # would repeat the same walk at the same cost with no new
        # information to converge faster, so treat this as "no confident
        # match" -- a real outcome the agent itself can return -- instead
        # of a transient failure the worker retries.
        logger.warning(
            f'Task {task_id}: HPO_LINKING exceeded max turns for phenotype '
            f'{phenotype_id}; recording no match instead of retrying'
        )
        hpo_result = ReasoningBlock[HPOTerm](
            value=HPOTerm(id=None, name=None),
            reasoning='Exceeded the tool-call turn budget while exploring the '
            'HPO ontology graph; no confident match was reached.',
        )

    # Store results in new session
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        # Idempotent: delete-then-insert. Any edit history for the old link
        # (edits.hpo_link_id -> hpos.id, ON DELETE CASCADE) is retired by the
        # database the moment this delete fires, along with the row it
        # describes -- the fresh row this agent result produces starts with
        # no edit history of its own, correctly reporting as agent-derived.
        session.query(HpoDB).filter(HpoDB.phenotype_id == phenotype_id).delete()
        session.add(hpo_to_db(phenotype_id, hpo_result))
        # A curator's accept was of the old link (lib/models/phenotype.py).
        phenotype_row = session.get(PhenotypeDB, phenotype_id)
        if phenotype_row is not None:
            unstamp(phenotype_row)
        replace_flags(
            session,
            paper_id=task.paper_id,
            source=TaskType.HPO_LINKING.name,
            flags=flags_of(hpo_result),
            scope={'phenotype_id': phenotype_id, 'patient_id': patient_id},
        )

    # A no-match is left out so one failed walk is not replayed onto every
    # later phenotype sharing the concept.
    if (
        not phenotype_data['negated']
        and not phenotype_data['family_history']
        and hpo_result.value.id is not None
        and hpo_result.value.name is not None
    ):
        remember_hpo_link(
            phenotype_data['concept'],
            hpo_result.value.id,
            hpo_result.value.name,
            phenotype_id,
        )


def _build_mondo_linking_target(
    session: Session, task: TaskDB
) -> MondoLinkingTarget | None:
    """Build the scoped disease text target for a MONDO linking task.

    Args:
        session: Active database session.
        task: MONDO linking task row.

    Returns:
        A paper- or occurrence-scoped target, or None if the task target is gone.
    """
    paper = session.get(PaperDB, task.paper_id)
    if not paper:
        return None

    gene_symbol = paper.gene.symbol

    # Is paper-scoped disease text
    if task.patient_variant_occurrence_id is None:
        return MondoLinkingTarget(
            scope=MondoDiseaseScope.PAPER,
            paper_id=task.paper_id,
            disease_text=paper.disease_name,
            gene_symbol=gene_symbol,
            inheritance_mode=paper.disease_inheritance_mode,
        )

    occurrence = session.get(
        PatientVariantOccurrenceDB, task.patient_variant_occurrence_id
    )
    if not occurrence or occurrence.paper_id != task.paper_id:
        return None

    # Is occurrence-scoped disease text
    return MondoLinkingTarget(
        scope=MondoDiseaseScope.OCCURRENCE,
        paper_id=task.paper_id,
        patient_variant_occurrence_id=occurrence.id,
        disease_text=occurrence.disease_name,
        gene_symbol=gene_symbol,
        inheritance_mode=occurrence.inheritance or paper.disease_inheritance_mode,
    )


async def handle_mondo_linking(task_id: int) -> None:
    """Link a paper or patient-variant occurrence disease name to a MONDO term."""
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return
        target = _build_mondo_linking_target(session, task)
        if target is None:
            return
        paper = session.get(PaperDB, target.paper_id)
        supplement_format = paper.supplement_format if paper else None
        additional_context = task.additional_context
        context_origin = task.context_origin

    query = target.disease_text.strip() if target.disease_text else ''
    selected_mondo_id: str | None = None
    selected_mondo_term: str | None = None
    mondo_match_context: dict | None = None
    # No disease text means no agent run, and so nothing to flag; the task
    # still completes below, clearing the link and any flags a previous run
    # with a disease name left (a paper whose metadata pass found no disease
    # name used to crash here on an unbound `result`).
    flags: list[AnyFlag] = []

    if query:
        agent_sess = agent_session(task_id)
        target_payload = {
            'scope': target.scope.value,
            'patient_variant_occurrence_id': target.patient_variant_occurrence_id,
            'disease_text': target.disease_text,
            'inheritance_mode': target.inheritance_mode,
        }
        task_data = (
            f'MONDO linking target JSON:\n{json.dumps(target_payload, indent=2)}'
        )
        if additional_context is not None and await continues_conversation(
            agent_sess, additional_context, context_origin
        ):
            # Rerun with feedback: continue the existing conversation instead of
            # resending the paper context.
            message: AgentInput = build_followup_prompt(additional_context, task_data)
        else:
            # Lead with the shared paper-context prefix so the API can reuse the
            # cache the other paper agents already warmed, then append the
            # MONDO-specific target and instructions.
            await agent_sess.clear_session()
            paper_markdown = paper_text(target.paper_id, supplement_format)
            message = paper_input(
                format_paper_context(paper_markdown, target.gene_symbol),
                MONDO_LINKING_AGENT_INSTRUCTIONS,
                task_data,
            )
            message = with_curator_note(message, additional_context, context_origin)
        result = await Runner.run(
            mondo_linking_agent,
            message,
            max_turns=25,
            session=agent_sess,
        )
        log_run_metrics(
            'MONDO_LINKING',
            result,
            scope=target.scope.value,
            paper_id=target.paper_id,
            patient_variant_occurrence_id=target.patient_variant_occurrence_id,
            disease_text=query,
            gene_symbol=target.gene_symbol,
        )

        decision = result.final_output.value
        if decision.mondo_id:
            selected_term = get_mondo_term(decision.mondo_id)
            if selected_term is not None:
                selected_mondo_id = selected_term['mondo_id']
                selected_mondo_term = selected_term['label']
        # Persist the agent's raw decision (which may differ from the validated
        # selection above) alongside task provenance for later inspection.
        mondo_match_context = {
            **decision.model_dump(mode='json'),
            'scope': target.scope.value,
            'query': query,
            'agent_reasoning': result.final_output.reasoning,
        }
        flags = flags_of(result.final_output)

    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return

        mondo_scope: dict[str, int] = {}
        if target.patient_variant_occurrence_id is not None:
            mondo_scope['occurrence_id'] = target.patient_variant_occurrence_id
        replace_flags(
            session,
            paper_id=target.paper_id,
            source=task.type.name,
            flags=flags,
            scope=mondo_scope,
        )

        if target.scope is MondoDiseaseScope.PAPER:
            paper = session.get(PaperDB, target.paper_id)
            if paper and paper.disease_name == target.disease_text:
                paper.mondo_id = selected_mondo_id
                paper.mondo_term = selected_mondo_term
                paper.mondo_match_context = mondo_match_context
            return

        occurrence = session.get(
            PatientVariantOccurrenceDB, target.patient_variant_occurrence_id
        )
        if occurrence and occurrence.disease_name == target.disease_text:
            occurrence.mondo_id = selected_mondo_id
            occurrence.mondo_term = selected_mondo_term
            occurrence.mondo_match_context = mondo_match_context
            clear_signoff(session, target.paper_id, [occurrence])


async def handle_extraction_verification(task_id: int) -> None:
    """The pipeline's last pass over a paper (see
    lib.tasks.extraction_verification), one agent call: it names the rows
    whose values disagree with the rest of the extraction, which replace this
    task's open ``inconsistent`` flags (resolved ones are kept, and shown to
    the agent so it does not raise them again), and the open flags that say
    the same thing, which are folded into their earliest. No agent session:
    the input is rebuilt from the database on every run, so a re-run never
    has a stale conversation to continue."""
    with session_scope() as session:
        task = session.get(TaskDB, task_id)
        if not task:
            return
        paper_id = task.paper_id
        budget_model = task.budget_model

    texts = paper_citation_texts(paper_id)
    with session_scope() as session:
        extraction = consistency_input(session, paper_id, texts)
        # This task's own open inconsistencies are about to be replaced:
        # shown as flags, the agent would take them as already raised and
        # leave them out of its answer.
        flags = [
            f
            for f in open_flags(session, paper_id)
            if not (
                f.source == TaskType.EXTRACTION_VERIFICATION.name
                and f.kind == FlagKind.INCONSISTENT.value
            )
        ]
        if extraction is None and len(flags) < 2:
            logger.info(
                f'Paper {paper_id}: no individuals and {len(flags)} open '
                'flag(s), nothing to verify'
            )
            return
        flag_payload = verification_input(flags)

    message = (
        f'{EXTRACTION_VERIFICATION_AGENT_INSTRUCTIONS}\n\n'
        f'The extraction:\n{json.dumps(extraction, indent=2)}\n\n'
        f'Open flags on this paper:\n{json.dumps(flag_payload, indent=2)}'
    )
    result = await run_with_checked_output(
        agent_on_tier(extraction_verification_agent, budget_model),
        message,
        lambda output: verify_citations(output, texts),
    )
    log_run_metrics('EXTRACTION_VERIFICATION', result, paper_id=paper_id)
    output = result.final_output
    if not isinstance(output, ExtractionVerificationOutput):
        raise ValueError(f'Extraction verification returned nothing: {output!r}')

    inconsistencies = one_per_row(output.inconsistencies)
    with session_scope() as session:
        absorbed = apply_merge(session, paper_id, output)
        replace_flags(
            session,
            paper_id=paper_id,
            source=TaskType.EXTRACTION_VERIFICATION.name,
            flags=[
                ExtractionFlag(
                    kind=FlagKind.INCONSISTENT, about=item.about, flag=item.flag
                )
                for item in inconsistencies
            ],
            resolve=consistency_resolver(session, paper_id),
            keep_resolved=True,
        )
    logger.info(
        f'Paper {paper_id}: {absorbed} repeated flag(s) merged, '
        f'{len(inconsistencies)} inconsistency flag(s) raised'
    )


TASK_HANDLERS: dict[TaskType, Callable[[int], Awaitable[None]]] = {
    TaskType.PDF_PARSING: handle_pdf_parsing,
    TaskType.PAPER_CLASSIFIER: handle_paper_classifier,
    TaskType.PAPER_METADATA: handle_paper_metadata,
    TaskType.VARIANT_EXTRACTION: handle_variant_extraction,
    TaskType.FIGURE_DESCRIPTION: handle_figure_description,
    TaskType.INDIVIDUAL_EXTRACTION: handle_individual_extraction,
    TaskType.INDIVIDUAL_DEMOGRAPHICS: handle_individual_demographics,
    TaskType.SEGREGATION_EVIDENCE_EXTRACTION: handle_segregation_evidence_extraction,
    TaskType.SEGREGATION_ANALYSIS_COMPUTED: handle_segregation_analysis_computed,
    TaskType.VARIANT_HARMONIZATION: handle_variant_harmonization,
    TaskType.VARIANT_ANNOTATION: handle_variant_annotation,
    TaskType.INDIVIDUAL_VARIANT_OCCURRENCES: handle_individual_variant_occurrence,
    TaskType.COMPOUND_HET_EVALUATION: handle_compound_het_evaluation,
    TaskType.PHENOTYPE_EXTRACTION: handle_phenotype_extraction,
    TaskType.HPO_LINKING: handle_hpo_linking,
    # Same handler, still dispatching internally on scope (see
    # _build_mondo_linking_target) -- the two TaskTypes disambiguate the
    # pipeline's DAG (predecessors, fan-out) and the frontend's row grouping,
    # not the linking logic itself, which is identical either way.
    TaskType.PAPER_MONDO_LINKING: handle_mondo_linking,
    TaskType.OCCURRENCE_MONDO_LINKING: handle_mondo_linking,
    TaskType.EXTRACTION_VERIFICATION: handle_extraction_verification,
}
