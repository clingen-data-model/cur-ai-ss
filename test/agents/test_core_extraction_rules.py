"""The evidence contract every extraction prompt carries speaks in citations."""

import pytest

from lib.agents.compound_het_agent import COMPOUND_HET_AGENT_INSTRUCTIONS
from lib.agents.core_extraction_rules import CORE_EXTRACTION_SPEC, FLAG_RULES
from lib.agents.hpo_linking_agent import HPO_LINKING_AGENT_INSTRUCTIONS
from lib.agents.individual_demographics_agent import (
    INDIVIDUAL_DEMOGRAPHICS_AGENT_INSTRUCTIONS,
)
from lib.agents.individual_extraction_agent import (
    INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS,
)
from lib.agents.individual_variant_occurrence_agent import (
    INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS,
)
from lib.agents.manual_output import _JSON_OUTPUT_DIRECTIVE
from lib.agents.mondo_linking_agent import MONDO_LINKING_AGENT_INSTRUCTIONS
from lib.agents.paper_extraction_agent import PAPER_EXTRACTION_AGENT_INSTRUCTIONS
from lib.agents.patient_phenotype_linking_agent import (
    PATIENT_PHENOTYPE_LINKING_AGENT_INSTRUCTIONS,
)
from lib.agents.segregation_analysis_computed_agent import (
    SEGREGATION_ANALYSIS_COMPUTED_AGENT_INSTRUCTIONS,
)
from lib.agents.segregation_evidence_extractor import (
    SEGREGATION_EVIDENCE_AGENT_INSTRUCTIONS,
)
from lib.agents.variant_extraction_agent import VARIANT_EXTRACTION_AGENT_INSTRUCTIONS
from lib.agents.variant_harmonization_agent import (
    VARIANT_HARMONIZATION_AGENT_INSTRUCTIONS,
)
from lib.models.flag import FlagKind


def test_spec_names_every_id_form_and_the_shortest_span_rule():
    for form in ('[paragraph-N]', '[table-N]', 'table-N-row-R', '[figure-N]', 'supp-'):
        assert form in CORE_EXTRACTION_SPEC
    assert 'shortest verbatim span' in CORE_EXTRACTION_SPEC
    assert '{"anchor", "quote"}' in CORE_EXTRACTION_SPEC  # not a leftover {{ }}
    assert 'EXTRACTION WARNING' in CORE_EXTRACTION_SPEC


def test_spec_tells_the_agent_to_cite_a_header_cell_through_the_table_id():
    assert 'The header row has no id of its own' in CORE_EXTRACTION_SPEC
    assert '"Pat. 1 *"' in CORE_EXTRACTION_SPEC
    assert 'Never cite a data row for text that appears only in the header' in (
        CORE_EXTRACTION_SPEC.replace('\n  ', ' ')
    )


def test_individual_extraction_covers_patient_labels_in_a_header_row():
    text = INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS

    assert 'one patient per column' in text
    assert 'the quote is "Pat. 1 *"' in text


def test_spec_no_longer_asks_for_the_legacy_fields():
    assert '0-based' not in CORE_EXTRACTION_SPEC
    assert 'Count only tables' not in CORE_EXTRACTION_SPEC
    assert 'quote, table_id, or image_id' not in CORE_EXTRACTION_SPEC
    assert 'is_supplement: boolean' not in CORE_EXTRACTION_SPEC


def test_manual_output_directive_speaks_in_citations():
    rendered = _JSON_OUTPUT_DIRECTIVE.format(schema='{}')

    assert 'citations MUST hold at least one {"anchor", "quote"}' in rendered
    assert 'legacy' not in rendered
    assert 'table_id' not in rendered


@pytest.mark.parametrize(
    'instructions',
    [
        PAPER_EXTRACTION_AGENT_INSTRUCTIONS,
        INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS,
        INDIVIDUAL_DEMOGRAPHICS_AGENT_INSTRUCTIONS,
        VARIANT_EXTRACTION_AGENT_INSTRUCTIONS,
        INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS,
        PATIENT_PHENOTYPE_LINKING_AGENT_INSTRUCTIONS,
        SEGREGATION_EVIDENCE_AGENT_INSTRUCTIONS,
    ],
)
def test_every_evidence_producing_prompt_asks_for_citations(instructions):
    assert 'citations' in instructions
    assert (
        '{{' not in instructions
    )  # an f-string escape that leaked into a plain string
    for legacy in (
        'At least one of quote, table_id, or image_id',
        'table or figure number',
        'image_id: integer index',
        'legacy',
        'table_id',
    ):
        assert legacy not in instructions


def test_phenotype_prompt_tells_the_agent_what_to_do_for_an_unaffected_patient():
    """Paper 45: eight unaffected relatives were given the family's hearing loss
    ("assumed to be an affected member") because the agent never saw their status."""
    prompt = PATIENT_PHENOTYPE_LINKING_AGENT_INSTRUCTIONS
    assert 'affected_status' in prompt
    assert 'Unaffected' in prompt
    assert 'assumed to be' in prompt  # named as the forbidden reasoning
    # Attribution decides, not status: a stated finding is extracted regardless.
    assert 'never overrides what the text says' in prompt
    assert 'extract it anyway' in prompt


def test_variant_prompt_keeps_literature_variants_and_labels_them_not_main_focus():
    """Papers 45, 56, 68 and 70 lost their previously reported variants: the paper's
    own are main focus, the others are kept with main_focus false."""
    prompt = VARIANT_EXTRACTION_AGENT_INSTRUCTIONS
    assert 'Extract EVERY variant of the target gene' in prompt
    assert 'Never leave a variant out' in prompt
    assert 'set main_focus to false' in prompt


def test_patient_prompt_uses_pedigree_labels_even_for_a_single_case_report():
    """Papers 53 and 68 named the patient "patient" and dropped the labeled
    relatives although the pedigree labels them (II-2, II-1)."""
    prompt = INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS
    assert 'use the pedigree label' in prompt
    assert 'this rule does not\n   apply' in prompt
    assert 'including a single case report' in prompt


def test_patient_prompt_names_the_three_haiku_misses():
    """With claude-haiku-5-5 on identical code: paper 53 dropped the "Lam et al."
    comparison column and (once) the role-named parents, paper 65 dropped P21's
    father and mother although each transmitted an allele, and paper 76 returned
    the bare table cells "1"/"2A" where the text says "Individual 5"."""
    prompt = INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS
    assert 'headed by the citation' in prompt
    assert 'is a label for that\n   individual, not an author mention' in prompt
    assert 'The single-case rule names the proband only' in prompt
    assert 'an allele traced to one parent' in prompt
    assert 'never\n       the identifier by itself' in prompt
    assert 'use that one form\n       for every member of the series' in prompt
    assert 'BEFORE RETURNING, CHECK:' in prompt


def test_patient_prompt_makes_candidate_enumeration_a_step():
    """Haiku 5.5 on paper 53 omitted the "Lam et al." column at medium, high and
    max effort alike, then agreed it qualified the moment a follow-up pointed at
    it: it never listed the column as a candidate. The procedure makes listing
    come before deciding."""
    prompt = INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS
    assert 'PROCEDURE -- work in this order' in prompt
    assert '1. Enumerate candidates.' in prompt
    assert 'every row label and every column header in every table' in prompt
    assert '2. Decide each candidate.' in prompt
    assert prompt.index('1. Enumerate candidates.') < prompt.index(
        'Identifier priority rules'
    )
    # The list has to land somewhere the model is obliged to write: an existing
    # free-text field. Haiku went from 0/20 to 6/9 on the citation-headed
    # column once the list had a home; a bare "list before deciding" did nothing.
    assert 'written out in full in the basis of the\nfirst family' in prompt
    assert 'lists every candidate label with\n  its decision' in prompt


def test_patient_prompt_extracts_every_pedigree_symbol_and_role_named_relative():
    """The prompt used to skip pedigree members the paper prints no label for
    and relatives the text names collectively ("the parents"): seven of the
    ten INDIVIDUAL_EXTRACTION exclusion flags on dev were exactly those people,
    genotyped parents and untested siblings included -- the individuals
    segregation evidence is built from. Every symbol is now a patient, married-in
    spouses included, with an "inferred" flag in place of the old "excluded"
    one. The describer's positional label is the last resort, used if and only
    if the paper names the person nowhere: a role in the text ("the proband's
    father") is a label the paper gives and always wins over "I-1"."""
    prompt = INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS
    assert 'A person needs no printed label to count' in prompt
    assert 'labeled or not, affected or not, blood relative or married in' in prompt
    assert '5. Only when the paper names a person nowhere' in prompt
    assert 'a positional label never stands in for a label the paper gives' in prompt
    assert 'Only a symbol the paper names nowhere\ntakes the positional label' in (
        prompt
    )
    assert '"the\n     parents" of one proband are a mother and a father' in prompt
    assert 'A relative is never excluded for lacking a label' in prompt
    assert 'Every individual the pedigree description lists has a patient' in prompt
    # The old rule, in all three of the places it was stated.
    assert 'no label is invented' not in prompt.lower()
    assert "those labels are the describer's, not the paper's" not in prompt
    assert 'assigned by position as no\nlabel at all' not in prompt


def test_patient_prompt_scopes_to_the_target_gene_and_fills_the_schema():
    """A 19-disease exome cohort came back as 33 patients, one per diagnosed
    member, under a prompt that never mentioned the gene it was handed. The
    same pass removed rules the output schema cannot honour: a bare "unknown"
    return, an "Other" proband status, nullable fields, a nullable
    consanguinity, and two proband rules that disagreed (most fully described
    member vs "has no proband") so that one family could end up with none.
    The one family allowed none is spelled out as an exception (see the
    re-reported test below), not left to two rules fighting."""
    prompt = INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS
    assert 'SCOPE -- the target gene' in prompt
    assert 'only reported finding is in another gene is out of' in prompt
    assert 'Every family the paper reports for the first time has exactly one' in (
        prompt
    )
    assert prompt.count('has no proband') == 1
    assert 'False also means "not\n  stated"' in prompt
    assert 'return empty "patients" and\n   "families" lists' in prompt
    assert 'return "unknown"' not in prompt
    assert '"Other" or "Unknown"' not in prompt
    assert 'returned as null' not in prompt


def test_patient_prompt_never_makes_a_re_reported_individual_the_proband():
    """Once every family had to have a proband, a previously published patient
    the paper carries as its own table column, and a boy from the discussion
    whose parents are the evidence, each became the proband of a singleton
    family: three papers over-counted the unrelated probands curators score
    by one each. Curation counts the probands a paper adds."""
    prompt = INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS
    assert 'is never the\n  proband here' in prompt
    assert 'the one exception to\n  the one-proband rule' in prompt
    assert 'no re-reported individual is one' in prompt


def test_patient_prompt_examples_are_not_lifted_from_the_eval_papers():
    """The misses were found on papers 53, 65 and 76; an example copied from one
    of them verbatim teaches the model that paper, not the rule."""
    prompt = INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS
    for verbatim in (
        'Lam et al',
        'Indiv ID',
        'Individual 1',
        'P21',
        'inherited from her father',
        'analyzed using WES',
        'TOP2B',
        'COG4',
        'FOXE3',
    ):
        assert verbatim not in prompt, verbatim


def test_spec_disambiguates_a_cell_that_repeats_across_a_table_row():
    """A matrix table (one column per patient) repeats "+" or "Severe" across a row;
    a bare quote of that cell cannot say whose it is."""
    assert 'carries only a flag' in CORE_EXTRACTION_SPEC
    assert 'each row is a patient' in CORE_EXTRACTION_SPEC
    assert (
        'never quote only the row' in CORE_EXTRACTION_SPEC.replace('\n  ', ' ').lower()
    )
    assert '"Hypotonia | + | +"' in CORE_EXTRACTION_SPEC
    assert 'Never quote a flag or repeated cell bare' in CORE_EXTRACTION_SPEC


def test_spec_states_the_flag_rule_once_for_every_agent():
    """Scoping and the one-proband rule make decisions a curator cannot see from
    the output: a cohort member left out, a relative mentioned once and
    dropped, a proband chosen where the paper marks none. Field reasoning only
    covers what was extracted, so the shared spec asks every agent for a flag
    per decision, and each prompt adds only its own examples."""
    assert FLAG_RULES in CORE_EXTRACTION_SPEC
    assert 'FLAGS -- decisions a curator should see' in FLAG_RULES
    # The two things a value's reasoning cannot carry, now as kinds: what a
    # rule kept out, and a call the paper leaves open.
    assert 'a rule here kept out of\n    your output' in CORE_EXTRACTION_SPEC
    assert 'a call the paper itself leaves open' in CORE_EXTRACTION_SPEC
    # Output in its uncertain form beats nothing: a curator deletes in one
    # click and adds by hand.
    assert 'Prefer output a curator can review over nothing' in FLAG_RULES
    assert 'Leave something out only when' in FLAG_RULES
    assert 'Do not flag routine extraction' in CORE_EXTRACTION_SPEC
    assert 'one flag per decision, not per item it touches' in CORE_EXTRACTION_SPEC
    assert 'null when it\n    is about something not extracted' in CORE_EXTRACTION_SPEC
    # The lookup agents have no citations field; the rule says so once.
    assert 'where the block has citations' in FLAG_RULES
    # The bar, after the first local run raised 184 flags on three papers:
    # most were "not stated", rule-required Unknowns and canonical choices.
    assert 'Never flag:' in FLAG_RULES
    assert 'a field the paper does not state' in FLAG_RULES
    assert 'a value a rule here required' in FLAG_RULES
    assert 'as good as the inputs allow' in FLAG_RULES
    assert 'your own process' in FLAG_RULES
    assert 'Most runs raise none or a few' in FLAG_RULES
    # The closed list, after the second run still raised 70: a flag is one of
    # six kinds or it is not a flag, and a decision an upstream task made is
    # not flagged again downstream.
    assert (
        'Every flag is of one kind, and a decision that fits no kind is not a flag'
        in (FLAG_RULES)
    )
    # Every kind but inconsistent, which only Extraction Verification raises
    # from the finished extraction; no extracting agent is offered it.
    for kind in FlagKind:
        if kind is FlagKind.INCONSISTENT:
            assert f'  - {kind.value}: ' not in FLAG_RULES
        else:
            assert f'  - {kind.value}: ' in FLAG_RULES
    assert 'Flag only decisions your own output makes' in FLAG_RULES
    assert 'kind: one of the kinds above' in FLAG_RULES
    # The old template asked for a counterfactual on every flag, and got one.
    assert 'what a curator might decide instead' not in FLAG_RULES


@pytest.mark.parametrize(
    'instructions',
    [
        INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS,
        INDIVIDUAL_DEMOGRAPHICS_AGENT_INSTRUCTIONS,
        VARIANT_EXTRACTION_AGENT_INSTRUCTIONS,
        INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS,
        PATIENT_PHENOTYPE_LINKING_AGENT_INSTRUCTIONS,
        SEGREGATION_EVIDENCE_AGENT_INSTRUCTIONS,
        VARIANT_HARMONIZATION_AGENT_INSTRUCTIONS,
        HPO_LINKING_AGENT_INSTRUCTIONS,
        MONDO_LINKING_AGENT_INSTRUCTIONS,
        COMPOUND_HET_AGENT_INSTRUCTIONS,
        SEGREGATION_ANALYSIS_COMPUTED_AGENT_INSTRUCTIONS,
    ],
)
def test_every_flagging_prompt_carries_the_rule_once_and_names_about(
    instructions,
):
    assert instructions.count('FLAGS -- decisions a curator should see') == 1
    assert '"about" is' in instructions
    # Each task names the kinds it may raise; the rest are not on offer.
    assert 'Kinds:' in instructions


def test_occurrence_prompt_links_a_parent_named_as_a_variants_origin():
    """A parental-inheritance statement is enough for a carrier link, flagged
    as inferred rather than left out: segregation reads parental genotypes
    from these links, and a run that excluded them (the COG4 paper, third
    local run) left segregation with nothing while another paper's run
    linked every parent -- the policy had to be stated."""
    prompt = INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS
    assert "A parent named as the origin of a patient's variant carries it" in prompt
    assert 'Make the link in every case' in prompt
    assert 'the link is flagged as inferred\n  (below)' in prompt
    assert "Not\n  a parent named as a variant's origin" in prompt
    assert 'both parents of a homozygous child' in prompt
    # Two of three runs after the parent rule arrived dropped the child's own
    # link for the variant whose origin was named: the parent's link replaced
    # it rather than joining it. The check makes that an explicit miss.
    assert (
        "A parent's link is in addition to the child's, never instead of it" in prompt
    )
    assert 'A compound-heterozygous patient has one link per variant' in prompt
    # Naming a parent as the allele's origin supports "at least one copy", not
    # a genotype: zygosity is Unknown unless the paper gives the parent's own
    # result -- which it can do in the pedigree as well as in the text.
    assert 'then zygosity\n  is Unknown with that in its basis' in prompt
    assert "depends on whether the paper reports that parent's own genotype" in (prompt)


def test_occurrence_prompt_gives_a_labelled_person_the_familys_testing_method():
    """Paper 106 (CHST3): Figure 1 prints A/G under both parents of each
    family, with a trace and a digest lane under each, and the Methods say
    the PCR products were sequenced in both directions. The four affected
    children got Sanger Sequencing from that sentence; the four parents, whose
    zygosity came from the label, got no method, because only a chromatogram
    counted as a report that a parent was tested. A printed genotype is such
    a report, and the method is the one the paper names for the family."""
    prompt = INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS
    assert 'so is a genotype label printed against them' in prompt
    assert 'a person\n  with a printed genotype was genotyped' in prompt
    assert (
        'the one the\n  paper says it used to find or confirm the variant in that family'
        in (prompt)
    )
    assert '`Unknown` when the paper names none' in prompt
    # Until 2026-11-23 an unstated method was an empty list and Unknown was
    # banned (paper 111 used the one, every other paper the other). An empty
    # list now means an inferred link, so a reported result with no named
    # method is Unknown again, and Genotyping keeps meaning the assay.
    assert '`Unknown`\n  when the paper names none' in prompt
    assert 'Never\n  `Unknown`' not in prompt


def test_occurrence_prompt_reads_a_pedigree_genotype_label_as_a_stated_genotype():
    """Paper 101 (CASP2): all nine parents came back with zygosity Unknown,
    with reasoning "own genotype not stated in the text", while the pedigree
    printed "+/-" under each genotyped parent with a chromatogram beside it
    and the text said "healthy family members had either heterozygous or
    wild-type alleles". The rule listed a table cell and a sentence as the
    ways a paper states a parent's genotype and put "a pedigree drawing the
    parent as a carrier" with the inferences; a genotype label is a result,
    a carrier symbol is a convention, and the prompt has to say which."""
    prompt = INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS
    assert 'a genotype label printed against the person in the pedigree' in prompt
    assert "is the paper stating that person's result, exactly as a table cell" in (
        prompt
    )
    assert 'a half-filled or dotted\n    carrier symbol with no label' in prompt
    assert (
        'healthy family members\n    had either heterozygous or wild-type alleles'
        in (prompt)
    )
    assert 'stated rather than inferred, and the link is not flagged' in prompt
    assert 'A chromatogram, lane or trace shown for the person is\n  such a report' in (
        prompt
    )
    # The flag kind no longer calls every pedigree-sourced zygosity inferred.
    assert 'Not a zygosity read from a genotype label in the pedigree' in prompt
    assert 'carries at least one copy and nothing more, so zygosity is Unknown' not in (
        prompt
    )


def test_occurrence_prompt_takes_a_whole_cohort_genotype_statement_as_stated():
    """The prompt already read a sentence about the tested relatives as a
    group as each relative's result, but scored anything else from "group
    context" moderate and flagged it inferred -- so a paper that gives every
    proband's zygosity in one sentence left every link Unknown. The same rule
    the demographics and phenotype prompts carry: a statement about every
    member of a group the paper puts the patient in is a statement about
    them; a share places nobody; a group whose members differ leaves the
    differing value to each patient's own result."""
    prompt = INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS
    assert 'A statement about every member of the cohort or of a family' in prompt
    assert 'stated, cited to the sentence, high confidence, not\n  flagged' in prompt
    assert (
        'A share\n  of the group ("most", "15 of 18 probands") places nobody' in prompt
    )
    assert "leaves the zygosity\n  to each patient's own result" in prompt
    assert 'or a statement about every\n  member of a group' in prompt  # confidence
    assert 'or from a statement\n  about every member of the cohort or family' in prompt
    assert 'inferred from group/pedigree context' not in prompt


def test_compound_het_prompt_takes_a_whole_cohort_phase_statement_as_established():
    """Same rule as the other paper-reading prompts: phase confirmed for every
    compound heterozygous patient in the cohort is confirmed for this one."""
    prompt = COMPOUND_HET_AGENT_INSTRUCTIONS
    assert 'said about every compound heterozygous patient in the cohort' in prompt
    assert (
        'a\n  statement about part of the group ("in most families") is not' in prompt
    )


def test_patient_prompt_flag_examples_cover_the_three_kinds_of_decision():
    prompt = INDIVIDUAL_EXTRACTION_AGENT_INSTRUCTIONS
    assert 'FLAGS for this task' in prompt
    assert 'a rule here left out -- an earlier\n  study' in prompt
    assert 'a patient too, under that role; an empty record' in prompt
    assert '- inferred: a patient whose identifier is a positional label' in prompt
    assert 'a proband chosen where the paper marks none' in prompt
    # Proband and family membership are this task's to flag, nobody else's.
    assert 'a flag about them is raised\nhere or nowhere' in prompt
    assert 'has a flag\n  in "flags"; nothing routine does.' in prompt


def test_compound_het_prompt_flags_suggested_pairs_instead_of_grading_them():
    prompt = COMPOUND_HET_AGENT_INSTRUCTIONS
    assert 'confidence' not in prompt.lower()
    assert 'WHAT ONLY SUGGESTS A PAIR (output it, and flag it)' in prompt
    assert (
        'Not: a pair the paper establishes\noutright -- say nothing about it in "flags"'
        in prompt
    )


def test_demographics_prompt_reads_sex_from_the_pedigree_and_kinship_words():
    """Paper 101 (CASP2) came back with 10 of 22 patients' sex Unknown while the
    pedigree description gave a sex for every one of them; 86 patients across
    20 papers on dev carried the same reasoning. The field rule said "stated in
    text or pedigree" and guideline 1 listed "a sex from a pedigree symbol or a
    kinship word" among the values the paper merely implies -- so the same run
    read Male from one square and refused the next. A square or circle is the
    paper stating sex in pedigree notation, and "her brother" states it in
    words; neither is an inference."""
    prompt = INDIVIDUAL_DEMOGRAPHICS_AGENT_INSTRUCTIONS
    assert 'a square is the paper stating Male and a circle\n      Female' in prompt
    assert '"her brother" states Male for the brother' in prompt
    assert 'none of them\n    leaves sex Unknown' in prompt
    assert (
        'A pedigree symbol, a kinship word and a cohort or family\n   description are not implications'
        in prompt
    )
    assert 'a sex from a pedigree symbol or a kinship word' not in prompt
    # Text and figure disagreeing is a conflict to surface, not a coin flip.
    assert 'take the text\n    and raise a conflict flag' in prompt
    assert 'a "brother" drawn\n     as a circle' in prompt


def test_demographics_prompt_takes_ancestry_and_status_from_the_cohort_description():
    """Paper 109 (PKD1, "41 unrelated Thai families" in "an Asian population")
    came back with race Asian and country Thailand for most probands and
    Unknown for the rest, each run citing the no-inference guideline the
    other way; affected status was Unknown for a proband of the ADPKD cohort
    and Affected-by-genotype for another. Curators read a cohort description
    as the paper stating that fact for every member, so the prompt says so,
    says which groups count and which do not (a share, a mixed cohort), and
    keeps it off the flag list."""
    prompt = INDIVIDUAL_DEMOGRAPHICS_AGENT_INSTRUCTIONS
    assert 'COHORT AND FAMILY DESCRIPTIONS:' in prompt
    assert 'the paper stating\nthat fact for every member of the group' in prompt
    assert 'This is routine extraction, not a flag' in prompt
    # Each of the five fields points at the rule; sex lists what states it, so
    # the cohort sentence has to be on that list.
    for field in ('sex', 'country_of_origin', 'race', 'ethnicity', 'affected_status'):
        head = prompt.index(f'- {field} (')
        assert 'COHORT AND FAMILY DESCRIPTIONS' in prompt[head : head + 1300], field
    assert '"all affected\n      individuals were male"' in prompt
    # The enum is the census one, so a nationality maps to it deterministically.
    assert 'East, South and Southeast\n    Asia are Asian (Japanese, Chinese' in prompt
    assert (
        'An origin that is none\n    of those (a Finnish, Japanese or Nigerian population) states Not Hispanic'
        in prompt
    )
    # The limits: the patient's own statement wins, a share places nobody, a
    # mixed cohort fills only the field its parts agree on, an unaffected
    # relative is not a member of the disease cohort.
    assert 'A statement about the patient themself wins' in prompt
    assert (
        '("most were of European descent", "9 of 23 families were Finnish")' in prompt
    )
    assert 'Finnish and Estonian are both White' in prompt
    assert 'leaves the one that differs (country) Unknown' in prompt
    assert 'does not become Affected\n  because the cohort is' in prompt
    # The old openings that let a run refuse the cohort are gone, and genotype
    # alone still does not make a patient Affected.
    assert 'Extract from explicit geographic references\n' not in prompt
    assert 'Affected: explicitly reported condition' not in prompt
    assert 'a genotype alone is not\n    a report of the condition' in prompt
    assert 'a value taken from the cohort or family description' in prompt


def test_phenotype_prompt_takes_a_whole_cohort_finding_as_stated():
    """Paper 112 (ADAM22): "All affected individuals presented moderate-profound
    global developmental delay", scored 20/20 in the abstract, reached 7 of
    the 20 patients. The prompt said a cohort statement was evidence and then
    listed any finding taken from one as uncertain and flagged, so runs split
    between extracting it and leaving it. It is stated, for every member of a
    group the paper puts the patient in; a share ("12 of 20") places nobody."""
    prompt = PATIENT_PHENOTYPE_LINKING_AGENT_INSTRUCTIONS
    assert 'is the paper\nstating that finding for every member of the group' in prompt
    assert 'uncertain: false, cited to that\nsentence' in prompt
    assert (
        '"all affected\nindividuals" covers an Affected patient and not an Unaffected relative'
        in prompt
    )
    assert '"most", "the majority", 12 of 17 --\nnames nobody' in prompt
    # The column and the cohort sentence are two findings, not one, and the
    # dedup step keeps a pair the paper joins with a slash.
    assert 'the patient has both, and they are not duplicates' in prompt
    assert "are different by the paper's own account" in prompt
    assert 'the splitting rule below made them separate\nentries' in prompt
    # The flag kind keeps only the case where membership is unclear.
    assert 'a group the paper does not clearly place\n  them in' in prompt
    assert 'through a cohort-level or family-level sentence' not in prompt
    # The shared rule no longer calls every cohort sentence an inference.
    assert 'a family-level or cohort-level sentence' not in FLAG_RULES
    assert 'a group the paper does not place it in' in FLAG_RULES


def test_occurrence_prompt_offers_the_alternative_cause_kind():
    """Two sibs linked to the target gene also carried a pathogenic repeat
    expansion in another ALS gene, the likelier cause of their disease; the
    variant tables are scoped to the target gene, so the finding had no
    field and reached the curator only in an inheritance basis after a
    re-run with a note."""
    prompt = INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS
    assert (
        '- alternative_cause: a linked patient for whom the paper reports another'
        in prompt
    )
    assert 'gene the paper merely screened and found negative' in prompt


def test_occurrence_prompt_gives_one_family_one_disease_name():
    """Two sibs with one diagnosis came out as "familial ALS" and "ALS" and
    so linked to two MONDO terms, until a curator's note asked for one."""
    prompt = INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS
    assert 'get the same disease_name' in prompt
    assert 'not "familial cardiomyopathy" for one sib and' in prompt


def test_occurrence_prompt_checks_patient_and_family_facts_agree_across_links():
    """The mechanism, disease name and methods are filled per link, and sibs
    with one basis came out with different mechanisms; the final checklist
    now says which values are the patient's or the family's, not the link's."""
    prompt = INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS
    checklist = prompt[prompt.index('BEFORE RETURNING, CHECK') :]
    assert "a patient's links carry the same values" in checklist
    assert "family's links the same mechanism" in checklist
    assert 'in one sentence or one table row carry the same' in checklist


def test_occurrence_prompt_reads_dominant_from_a_heterozygous_affected_carrier():
    """Two curators on two papers asked for it: a heterozygous affected
    patient whose variant the paper presents as causal is a dominant case
    by the paper's own claim, and was coming out Unknown for want of the
    word. A variant the paper calls uncertain or sets beside another cause
    stays Unknown, so the reading never props up a weak case."""
    prompt = INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS
    assert (
        'a heterozygous\naffected patient carrying a variant the paper presents as the cause'
        in prompt
    )
    assert 'is Dominant, flagged inferred, unless the gene is X-linked' in prompt
    assert (
        'sets beside another explanation of the\nphenotype, leaves the mechanism Unknown'
        in prompt
    )
    assert '(the Dominant reading above)' in prompt
    assert (
        'transmission from an affected\nparent to an affected child is Dominant'
        in prompt
    )
    assert 'A copy from an\nunaffected parent settles nothing by itself' in prompt


def test_a_descent_is_ancestry_and_not_the_country():
    """A Brazilian family of Italian descent (MODY2, PMID 23085272) got Italy
    as the country for some members and Brazil for others: the word had no
    field of its own. ancestry holds it, and the country rule says a descent
    is not a country."""
    prompt = INDIVIDUAL_DEMOGRAPHICS_AGENT_INSTRUCTIONS
    assert '- ancestry (EvidenceBlock[str | None]):' in prompt
    country = prompt[
        prompt.index('- country_of_origin (') : prompt.index('- ancestry (')
    ]
    assert 'A descent is\n    not a country' in country
    assert 'Brazil here and\n    Italian in ancestry' in country
    ancestry = prompt[prompt.index('- ancestry (') : prompt.index('- race (')]
    assert 'a country alone is not a descent' in ancestry
    assert 'COHORT AND FAMILY DESCRIPTIONS' in ancestry


def test_an_onset_age_has_its_own_field_and_is_not_a_diagnosis_age():
    """Seizures from 0.1 months (ADAM22, PMID 35373813) became a diagnosis age
    for one sib and nothing for the other; a congenital onset (TBC1D8B, PMID
    30661770) had no integer to be. age_onset and HPO's onset bucket hold
    them, and the ages rule tells the four moments apart."""
    from lib.models.patient import IndividualDemographics, OnsetCategory

    prompt = INDIVIDUAL_DEMOGRAPHICS_AGENT_INSTRUCTIONS
    assert '- age_diagnosis, age_report, age_death, age_onset (' in prompt
    assert 'An onset is not a diagnosis age' in prompt
    assert 'unless the paper equates the two' in prompt
    assert '- onset_category (EvidenceBlock[enum: Antenatal, Congenital' in prompt
    assert 'Neonatal is the first 28 days' in prompt
    assert [c.value for c in OnsetCategory][:3] == [
        'Antenatal',
        'Congenital',
        'Neonatal',
    ]
    assert 'age_onset_unit' in IndividualDemographics.model_fields


def test_curator_feedback_rules_of_2026_10_29():
    """Five one-line rules from the curators' feedback document, each in the
    prompt it belongs to: a patient tested two ways carries both methods; a
    single reported variant in a dominant condition is Heterozygous, inferred;
    a LOD computed across several families is flagged on each; a phenotype
    read from a number names its threshold and is inferred when the paper
    states none; a cohort statement covers the people the paper examined."""
    occurrence = INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS
    assert 'A patient the paper tests two ways carries both' in occurrence
    assert 'is Heterozygous, flagged inferred' in occurrence
    assert '(the Heterozygous reading above)' in occurrence
    segregation = SEGREGATION_EVIDENCE_AGENT_INSTRUCTIONS
    assert 'computes jointly across several families is this' in segregation
    assert (
        'computes jointly across several families, carried by each of them'
        in segregation
    )
    phenotype = PATIENT_PHENOTYPE_LINKING_AGENT_INSTRUCTIONS
    assert 'A finding read from a number against a normal range' in phenotype
    assert (
        'against a threshold the paper does not state, naming the threshold'
        in phenotype
    )
    assert 'not a relative it knows only by report' in phenotype


def test_a_genotype_from_a_redrawn_pedigree_finds_its_patient():
    """The gel under a shortened redrawing of the family labels people from
    its own top row; the occurrence agent matches them to the full pedigree's
    patients rather than linking a label nobody carries."""
    prompt = INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS
    assert 'redraws a family with fewer generations' in prompt
    assert "its II-4 is the full pedigree's III-4" in prompt


def test_testing_methods_are_dna_tests_checked_patient_by_patient():
    """Curators found testing methods assigned inconsistently: a cohort-wide
    confirmation missed on one proband, RNA and protein assays listed as
    methods, amplification PCR counted. The occurrence prompt defines what
    counts as a method and checks each patient against the group's statement
    before returning."""
    prompt = INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS
    assert "Only a test of this patient's DNA is a testing method" in prompt
    assert 'screened for or mapped the variant' in prompt
    assert (
        'PCR that only amplifies DNA for sequencing is part of the sequencing' in prompt
    )
    assert 'Testing methods, patient by patient.' in prompt
    assert 'go through those patients one at a' in prompt
    assert 'found\n  their variants differently' in prompt


def test_a_diagnosis_that_names_a_finding_is_a_phenotype():
    """A tumour, an organ abnormality or a lab abnormality written as a
    diagnosis was dropped under a blanket "no disease names" rule; only a
    syndrome or a disorder defined by more than one finding is skipped, and
    a doubtful case is extracted."""
    prompt = PATIENT_PHENOTYPE_LINKING_AGENT_INSTRUCTIONS
    assert '- Diagnoses or disease names' not in prompt
    assert 'A diagnosis that names a finding -- a tumour, a' in prompt
    assert 'A tumour or other\nneoplasm, a malformation' in prompt
    assert 'Only skip diagnoses that name a syndrome or a disorder' in prompt
    assert 'When you cannot tell whether a diagnosis names a finding' in prompt


def test_hpo_prompt_takes_numbers_only_from_the_paper_or_hpo():
    """The HPO linker had cited reference ranges and grading scales of its own
    (a hearing band HPO puts elsewhere, a lipid 'cutoff' HPO does not have)
    and given a bare lab value a direction the concept never stated. Since it
    reads the paper (2026-11-30), a range or direction the paper gives counts;
    one from memory still does not."""
    hpo = HPO_LINKING_AGENT_INSTRUCTIONS
    assert 'never\nfrom memory' in hpo
    assert 'a reference range the paper itself gives may be used' in hpo
    assert 'A bare value ("<analyte> <number> <unit>") the paper gives' in hpo
    assert "with a mismatch flag naming the value and\n  HPO's range" in hpo
    assert 'definition, comment (str or null)' in hpo
    assert 'a bare measured value whose direction the paper does not' in hpo
    assert 'outside the numeric range HPO defines for the term' in hpo


def test_hpo_prompt_reads_the_concept_against_the_paper():
    """Linked from the concept label alone, links were too literal; the
    linker now reads the cited passages, but links only this phenotype."""
    hpo = HPO_LINKING_AGENT_INSTRUCTIONS
    assert "Link the finding the paper describes, not the label's literal words" in hpo
    assert 'Do not link other\nfindings the paper reports' in hpo
    assert 'concept_citations (str)' in hpo
    assert 'onset, location, severity, modifier' in hpo


def test_phenotype_prompt_names_a_measured_finding_in_words():
    """A measured finding is written with its direction in words, never as
    the bare measurement, and a normal value is not a phenotype; the
    inferred-threshold rule of 2026-10-29 stays."""
    phenotype = PATIENT_PHENOTYPE_LINKING_AGENT_INSTRUCTIONS
    assert 'its direction first, with the measurement after it' in phenotype
    assert 'never\n  the bare measurement' in phenotype
    assert 'A value inside the normal range' in phenotype
    assert 'A finding read from a number against a normal range' in phenotype


def test_segregation_prompt_counts_only_genotyped_members_per_the_sop():
    """An affected relative counts once tested, an untested one only as an
    obligate carrier; recessive counts include the proband and only tested
    siblings; a published LOD skips the size minimums (SOP v12)."""
    seg = SEGREGATION_ANALYSIS_COMPUTED_AGENT_INSTRUCTIONS
    assert 'affected relative counts only once tested' in seg
    assert 'An obligate carrier counts whatever their phenotype' in seg
    assert 'The proband is included.' in seg
    assert 'A sibling with "no result" is not counted' in seg
    assert 'A published LOD is not held to the\n     size minimums.' in seg
    assert 'number of affected siblings ONLY' not in seg
    assert 'Read the genotype variant by variant' in seg
    assert 'never counts. The proband is the' in seg
    assert '- unresolved: no scoring method' in seg
    assert 'methodology was not taken from a proband' in seg


def test_occurrence_prompt_keeps_an_empty_method_for_inference_only():
    """Segregation reads an empty method list as untested, so a reported
    result always carries a method, Unknown when none is named."""
    occurrence = INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS
    assert 'An empty list means one thing only' in occurrence
    assert 'and `Unknown`\n  when the paper names none' in occurrence
    assert 'Tested or inferred, patient by patient.' in occurrence
    assert 'an\n  empty list when the paper does not say how' not in occurrence


def test_a_non_segregation_needs_a_reported_negative_test():
    """SOP v12 p. 29: a non-segregation is genotype-negative and affected. The
    prompt had judged it from the links, which hold carriers only, so an
    untested affected relative read as a non-carrier and failed the family."""
    segregation = SEGREGATION_EVIDENCE_AGENT_INSTRUCTIONS
    assert 'TESTED and\n     found NOT to carry' in segregation
    assert 'The patient-variant links record carriers -- tested ones, and untested' in (
        segregation
    )
    assert 'The missing link is never the\n     evidence' in segregation
    assert 'Use the family structure and variant information provided' not in (
        segregation
    )


def test_segregation_prompt_handles_the_sops_pedigree_adjustments():
    """SOP v12: base 1 for daughters of an affected father (X-linked), base
    0.5 with an affected parent (recessive), and a semidominant family scored
    as AD or AR, whichever meets its minimum."""
    seg = SEGREGATION_ANALYSIS_COMPUTED_AGENT_INSTRUCTIONS
    assert '**X-linked, affected father**' in seg
    assert 'certain_segregations' in seg
    assert '- affected_parent: true when one of the sibship' in seg
    assert '- Semidominant: count the family twice' in seg
    assert 'choose_semidominant_model' in seg
    assert 'INPUT (database-derived, no paper text)' not in seg


def test_every_testing_method_is_defined():
    """Each value the model can choose is defined in the prompt, Genotyping
    included: the enum mirrors the GCI pick-list, where it is a bucket for
    targeted allele assays."""
    from lib.agents.individual_variant_occurrence_agent import (
        TESTING_METHOD_DEFINITIONS,
    )
    from lib.models.patient_variant_occurrences import TestingMethod

    assert set(TESTING_METHOD_DEFINITIONS) == set(TestingMethod)
    prompt = INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS
    assert '<<TESTING_METHODS>>' not in prompt
    for method in TestingMethod:
        assert f'  - `{method.value}`: ' in prompt


def test_segregation_prompt_traces_obligate_carriers_along_the_whole_line():
    """Validation set, 2026-12, CLCN5 (dev paper 193, X-linked). The carrier
    females were extracted and linked, and the pedigree description gave every
    parent, but the count left them out: in family 9/95 the mothers of three
    affected cousins and their shared mother ("not obligate carriers by the
    pedigree test"), in 10/92 a woman whose sons and mother were all counted
    ("her own parentage as a link in the carrier line is not established").
    The rule named only a parent on one side and a child on the other, and
    the patient list the agent leaned on names nobody's parents."""
    prompt = SEGREGATION_ANALYSIS_COMPUTED_AGENT_INSTRUCTIONS
    assert (
        'on the line of descent that joins\n     two people known to carry it' in prompt
    )
    # Phenotype and genotype do not rule anyone out.
    assert (
        '"untested\n     carrier" and "no result" people are exactly who this is for'
        in prompt
    )
    # Parentage comes from the pedigree, not the list.
    assert 'Find them from the pedigree, not from the patient list' in prompt
    assert 'lists\n     them under Relationships' in prompt
    # The whole line, traced between every two tested carriers.
    assert 'for every two tested\n     carriers (the proband is one)' in prompt
    assert (
        'every person on\n     that line between them is an obligate carrier' in prompt
    )
    assert (
        'A person is one segregation however many reasons there are to count' in prompt
    )
    # X-linked: through the mother.
    assert 'a son does not get his X from his father' in prompt
    assert 'when nothing says which\n     parent, neither is counted' in prompt
    assert "one of\n     the couple's own children on the line is a son" in prompt
    assert 'the line you traced and where it failed' in prompt


def test_segregation_prompt_sets_one_carrier_aside_when_no_proband_is_marked():
    """The SOP counts affected relatives minus the proband. Of 11 dominant or
    X-linked families on dev with no proband marked (2026-12-17), 3 counted
    every tested affected carrier as a segregation, one too many: CLCN5
    families 9/95 (5 tested males, 5 segregations) and 10/92 among them."""
    prompt = SEGREGATION_ANALYSIS_COMPUTED_AGENT_INSTRUCTIONS
    assert (
        'When no patient is marked as the proband, the family still has an index\ncase'
        in prompt
    )
    assert (
        'one affected tested carrier stands as the proband and is not counted\nas a segregation'
        in prompt
    )
    assert 'Never count every affected tested carrier as a segregation' in prompt


def test_a_recorded_obligate_carrier_is_counted_or_checked_by_who_recorded_it():
    """A curator's switch is a decision and is counted; the demographics
    step's is a reading the count checks against the pedigree, since its
    older values came from "parent of affected child"."""
    prompt = SEGREGATION_ANALYSIS_COMPUTED_AGENT_INSTRUCTIONS
    assert '- "curator": a curator set it. That is a decision: count them' in prompt
    assert 'raise an inferred flag saying so' in prompt
    assert (
        'Treat it as a pointer to someone worth tracing, not as\n         the answer'
        in prompt
    )
    assert '- null: nobody recorded it. Your trace alone decides' in prompt

    demographics = INDIVIDUAL_DEMOGRAPHICS_AGENT_INSTRUCTIONS
    assert 'parent of affected child' not in demographics
    assert (
        'on the line of descent\n    that joins two people who carry it' in demographics
    )
    assert (
        'Not True for the parent of a single affected child of a dominant'
        in demographics
    )
