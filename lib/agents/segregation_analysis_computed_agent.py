"""Agent for computing segregation analysis metrics per ClinGen SOP."""

import math
from collections import Counter

from agents import Agent, function_tool

from lib.agents.base_instructions import BASE_SYSTEM_INSTRUCTIONS
from lib.agents.core_extraction_rules import FLAG_RULES
from lib.agents.model_facing import model_facing_output
from lib.agents.model_factory import decision_model_settings, extraction_model
from lib.models.patient_variant_occurrences import Inheritance, TestingMethod
from lib.models.segregation_analysis import (
    SegregationAnalysisComputedOutput,
    SequencingMethodology,
)

# Inheritance value on the links -> ClinGen scoring method. X-linked scores
# like Dominant but a daughter of an affected father is a certain carrier
# (SOP v12 p. 31); Semidominant is scored as AD or AR per family, whichever
# meets its minimum (appendix, pp. 64-66). Anything else has no formula.
_SCORING_METHODS = {
    'Dominant': 'Dominant',
    'X-linked': 'X-linked',
    'Semi-dominant': 'Semidominant',
    'Recessive': 'Recessive',
}
_DOMINANT_LIKE = {'Dominant', 'X-linked'}

_TESTING_TO_METHODOLOGY = {
    # Genome-wide / unbiased
    TestingMethod.chromosomal_microarray.value: SequencingMethodology.ExomeOrGenome.value,
    TestingMethod.exome_sequencing.value: SequencingMethodology.ExomeOrGenome.value,
    TestingMethod.genome_sequencing.value: SequencingMethodology.ExomeOrGenome.value,
    # Region defined first, then all genes
    TestingMethod.homozygosity_mapping.value: SequencingMethodology.AllGenesInRegion.value,
    TestingMethod.linkage_analysis.value: SequencingMethodology.AllGenesInRegion.value,
    # Targeted / candidate
    TestingMethod.next_generation_sequencing_panels.value: SequencingMethodology.CandidateGene.value,
    TestingMethod.sanger_sequencing.value: SequencingMethodology.CandidateGene.value,
    TestingMethod.pcr.value: SequencingMethodology.CandidateGene.value,
    TestingMethod.genotyping.value: SequencingMethodology.CandidateGene.value,
    TestingMethod.denaturing_gradient_gel.value: SequencingMethodology.CandidateGene.value,
    TestingMethod.high_resolution_melting.value: SequencingMethodology.CandidateGene.value,
    TestingMethod.restriction_digest.value: SequencingMethodology.CandidateGene.value,
    TestingMethod.mlpa.value: SequencingMethodology.CandidateGene.value,
    TestingMethod.single_strand_conformation_polymorphism.value: SequencingMethodology.CandidateGene.value,
    # Fallbacks
    TestingMethod.unknown.value: SequencingMethodology.Unknown.value,
    TestingMethod.other.value: SequencingMethodology.Unknown.value,
}


def scoring_method(
    inheritance_values: list[str], paper_inheritance_mode: str | None = None
) -> dict:
    """The ClinGen scoring method from the most frequent inheritance value
    across the family's links: Dominant, X-linked, Semidominant or Recessive.

    When that value is Unknown, the method is the paper's gene-disease mode
    (``paper_inheritance_mode``) if it has a formula, and the result says so
    (``from_paper_mode``). The occurrence agent leaves a link Unknown when the
    paper calls the variant uncertain or does not name it the cause, which is
    a statement about the variant, not about how the disease is transmitted;
    until 2026-12-07 such a family was not scored at all. Mitochondrial and
    Somatic Mosaicism are not Mendelian and never fall back. With no method
    the family is not scored.

    Until 2026-11-23 anything not dominant scored as Recessive (a family
    whose links mostly said Unknown got the recessive formula), and X-linked
    and Semi-dominant both scored as plain Dominant, which over-credits a
    daughter of an affected father and scores a semidominant family that only
    qualifies as AR by the dominant rules.
    """
    if not inheritance_values:
        return {
            'scoring_method': None,
            'from_paper_mode': False,
            'reasoning': 'No variant links found; cannot determine scoring method',
        }

    counts: Counter[str] = Counter(inheritance_values)
    most_common, count = counts.most_common(1)[0]
    method = _SCORING_METHODS.get(most_common)
    tally = f'Most frequent inheritance: {most_common} ({count} of {len(inheritance_values)} links)'
    if method is not None:
        return {
            'scoring_method': method,
            'from_paper_mode': False,
            'reasoning': f'{tally} → {method} scoring',
        }

    paper_method = _SCORING_METHODS.get(paper_inheritance_mode or '')
    if most_common == Inheritance.unknown.value and paper_method is not None:
        return {
            'scoring_method': paper_method,
            'from_paper_mode': True,
            'reasoning': (
                f"{tally}; the paper's inheritance mode for the gene-disease "
                f'relationship is {paper_inheritance_mode} → {paper_method} scoring'
            ),
        }
    return {
        'scoring_method': None,
        'from_paper_mode': False,
        'reasoning': f'{tally}, which has no ClinGen segregation formula; the family is not scored',
    }


@function_tool
def compute_scoring_method(
    inheritance_values: list[str], paper_inheritance_mode: str | None
) -> dict:
    """Derive the ClinGen scoring method (Dominant, X-linked, Semidominant or
    Recessive) from the family's inheritance values. When they are mostly
    Unknown, the paper's inheritance mode decides (from_paper_mode is then
    true); the method is null when neither gives one, and then the family is
    not scored. Pass paper_inheritance_mode from the family data, unchanged.
    Semidominant is resolved to Dominant or Recessive with
    choose_semidominant_model before counting is final."""
    return scoring_method(inheritance_values, paper_inheritance_mode)


# Broadest first: the SOP awards more points when the linkage interval was
# searched more completely.
_METHODOLOGY_BREADTH = [
    SequencingMethodology.ExomeOrGenome.value,
    SequencingMethodology.AllGenesInRegion.value,
    SequencingMethodology.CandidateGene.value,
    SequencingMethodology.Unknown.value,
]


def sequencing_methodology(
    testing_methods: list[str], source: str = 'the proband'
) -> dict:
    """The family's sequencing methodology: the broadest one among the
    proband's own testing methods (or, when no proband has a link, every
    tested member's -- the handler decides, and ``source`` names which).

    SOP v12, p. 35: "typically only the proband needs to have undergone
    [exome/genome] sequencing to be counted in this segregation method,
    whereas family members may have undergone exome/genome or Sanger
    sequencing alone." This used to be the most frequent method across every
    link in the family, so relatives confirmed by Sanger -- or, since the
    occurrence prompt began giving a tested relative with no named method
    Unknown (2026-11-23), relatives tested by an unnamed method -- could
    outvote a proband's exome and move the family to the candidate-gene
    points row.
    """
    methodologies = {
        _TESTING_TO_METHODOLOGY.get(m, SequencingMethodology.Unknown.value)
        for m in testing_methods
    }
    if not methodologies:
        return {
            'sequencing_methodology': SequencingMethodology.Unknown.value,
            'reasoning': f'No testing method from {source}; defaulting to Unknown',
        }
    broadest = next(m for m in _METHODOLOGY_BREADTH if m in methodologies)
    return {
        'sequencing_methodology': broadest,
        'reasoning': (
            f'Testing methods from {source} ({", ".join(sorted(set(testing_methods)))}) '
            f'make the broadest methodology {broadest}'
        ),
    }


@function_tool
def compute_sequencing_methodology(testing_methods: list[str], source: str) -> dict:
    """Derive the family's sequencing methodology, the broadest of the given
    testing methods. Pass sequencing_methods.testing_methods and
    sequencing_methods.source from the family data, unchanged."""
    return sequencing_methodology(testing_methods, source)


def lod_score(
    segregation_count: int,
    affected_count: int,
    unaffected_count: int,
    scoring_method: str | None,
    extracted_lod_score: float | None,
    certain_segregations: int = 0,
    affected_parent: bool = False,
) -> dict:
    """The family's LOD score per the ClinGen Gene-Disease Validity SOP (v12,
    pp. 29-32): a published LOD as given, else the simplified estimate.

    Dominant / X-linked: Z = log10(1 / 0.5^segregations), assuming a carrier
    mother. For X-linked, ``certain_segregations`` are the counted daughters
    of an affected father: she inherits his only X, so her base is 1 and she
    adds nothing to the LOD (p. 31), though she still counts toward the
    segregation minimum. Grandfather -> two carrier daughters -> an affected
    son each is 0.6, not the 1.2 four ordinary segregations give.

    Recessive: Z = log10(1 / (0.25^(affected - 1) * 0.75^unaffected)), where
    ``affected_count`` includes the proband. With ``affected_parent`` -- one
    parent affected (biallelic), the other a carrier -- each sibling is
    affected or unaffected with probability 0.5, so both bases are 0.5
    (p. 32, the CRADD example). Proband + 2 affected siblings + 1 unaffected
    is then 0.90, not 1.33.
    """
    if extracted_lod_score is not None:
        return {
            'lod_score': extracted_lod_score,
            'reasoning': f'Using published LOD score: {extracted_lod_score}',
        }

    if scoring_method in _DOMINANT_LIKE:
        certain = certain_segregations if scoring_method == 'X-linked' else 0
        certain = min(max(certain, 0), segregation_count)
        informative = segregation_count - certain
        lod = informative * math.log10(2)
        if certain:
            formula = (
                f'log10(1/((0.5)^{informative} * 1^{certain})), the {certain} '
                f'daughter(s) of an affected father being certain carriers'
            )
        else:
            formula = f'log10(1/(0.5)^{segregation_count})'
        return {
            'lod_score': round(lod, 2),
            'reasoning': f'{scoring_method}: Z = {formula} = {round(lod, 2)}',
        }

    if scoring_method == 'Recessive':
        affected_segregations = max(affected_count - 1, 0)
        if affected_parent:
            lod = (affected_segregations + unaffected_count) * math.log10(2)
            formula = (
                f'log10(1/((0.5)^({affected_count}-1) * (0.5)^{unaffected_count})), '
                'one parent affected and the other a carrier'
            )
        else:
            lod = affected_segregations * math.log10(4) + unaffected_count * math.log10(
                4 / 3
            )
            formula = (
                f'log10(1/((0.25)^({affected_count}-1) * (0.75)^{unaffected_count}))'
            )
        return {
            'lod_score': round(lod, 2),
            'reasoning': (
                f'Recessive: Z = {formula} = {round(lod, 2)}, counting '
                f'{affected_count} affected including the proband'
            ),
        }

    return {'lod_score': 0.0, 'reasoning': f'Unknown scoring method: {scoring_method}'}


@function_tool
def calculate_lod_score(
    segregation_count: int,
    affected_count: int,
    unaffected_count: int,
    scoring_method: str | None,
    extracted_lod_score: float | None,
    certain_segregations: int,
    affected_parent: bool,
) -> dict:
    """Calculate the family's LOD score. affected_count includes the proband;
    a published LOD score, when given, is used as is. certain_segregations:
    X-linked only, the counted daughters of an affected father (0 otherwise).
    affected_parent: Recessive only, true when one parent is affected and the
    other a carrier."""
    return lod_score(
        segregation_count,
        affected_count,
        unaffected_count,
        scoring_method,
        extracted_lod_score,
        certain_segregations,
        affected_parent,
    )


def minimum_criteria(
    segregation_count: int,
    affected_count: int,
    scoring_method: str | None,
    has_unexplainable_non_segregations: bool,
    extracted_lod_score: float | None,
) -> dict:
    """Whether the family's LOD may be scored (SOP v12, p. 29).

    The size minimums -- 4 segregations Dominant or X-linked, 3 affected
    including the proband Recessive -- are conditions for *estimating* a LOD.
    A published LOD is used as the authors give it, so a family with one is
    not held to them; it used to be, and scored 0 points whenever fewer
    segregations were counted than the minimum. An unexplainable
    non-segregation fails a family either way. A Semidominant family is
    resolved to Dominant or Recessive first (choose_semidominant_model).
    """
    failed = []

    if has_unexplainable_non_segregations:
        failed.append('Unexplainable non-segregations present')

    if extracted_lod_score is None:
        if scoring_method in _DOMINANT_LIKE:
            if segregation_count < 4:
                failed.append(
                    f'{scoring_method} requires 4+ segregations (has {segregation_count})'
                )
        elif scoring_method == 'Recessive':
            if affected_count < 3:
                failed.append(
                    'Recessive requires 3+ affected including the proband '
                    f'(has {affected_count})'
                )
        elif scoring_method == 'Semidominant':
            failed.append(
                'Semidominant must be resolved to Dominant or Recessive first'
            )
        else:
            failed.append(f'No scoring method ({scoring_method})')

    meets = len(failed) == 0
    if meets and extracted_lod_score is not None:
        reasoning = 'Published LOD score: the family-size minimums do not apply'
    else:
        reasoning = 'Meets all criteria' if meets else f'Fails: {"; ".join(failed)}'
    return {'meets_criteria': meets, 'reasoning': reasoning}


@function_tool
def check_minimum_criteria(
    segregation_count: int,
    affected_count: int,
    scoring_method: str | None,
    has_unexplainable_non_segregations: bool,
    extracted_lod_score: float | None,
) -> dict:
    """Check whether the family meets the ClinGen criteria for scoring.
    affected_count includes the proband; pass the published LOD score, or
    null when the paper gives none."""
    return minimum_criteria(
        segregation_count,
        affected_count,
        scoring_method,
        has_unexplainable_non_segregations,
        extracted_lod_score,
    )


def semidominant_model(
    ad_segregation_count: int,
    ar_affected_count: int,
    ar_unaffected_count: int,
    ar_affected_parent: bool,
    has_unexplainable_non_segregations: bool,
) -> dict:
    """Which model a semidominant family is scored under (SOP v12 appendix,
    pp. 64-66): "the eLOD is calculated from EITHER the AD individuals OR the
    AR, whichever group meets the current specifications" -- 4 segregations
    for AD, 3 affected genotype+ including the proband for AR -- and only one
    model per family. When both qualify the higher LOD is used; when neither
    does, the higher LOD is still reported and the family fails its minimum.
    """
    candidates = []
    for method, seg, aff, unaff, parent in (
        ('Dominant', ad_segregation_count, 0, 0, False),
        (
            'Recessive',
            max(ar_affected_count - 1, 0),
            ar_affected_count,
            ar_unaffected_count,
            ar_affected_parent,
        ),
    ):
        lod = lod_score(seg, aff, unaff, method, None, 0, parent)['lod_score']
        meets = minimum_criteria(
            seg, aff, method, has_unexplainable_non_segregations, None
        )['meets_criteria']
        candidates.append((meets, lod, method))
    ad, ar = candidates
    meets, lod, method = max(candidates)
    qualifying = [c[2] for c in candidates if c[0]]
    if len(qualifying) == 1:
        why = f'only the {method} model meets its minimum'
    elif qualifying:
        why = f'both models meet their minimums; {method} gives the higher LOD'
    else:
        why = f'neither model meets its minimum; {method} gives the higher LOD'
    return {
        'scoring_method': method,
        'reasoning': (
            f'Semidominant family: as AD {ad[1]} '
            f'({ad_segregation_count} segregations), as AR {ar[1]} '
            f'({ar_affected_count} affected, {ar_unaffected_count} unaffected); {why}'
        ),
    }


@function_tool
def choose_semidominant_model(
    ad_segregation_count: int,
    ar_affected_count: int,
    ar_unaffected_count: int,
    ar_affected_parent: bool,
    has_unexplainable_non_segregations: bool,
) -> dict:
    """For a Semidominant family: given its counts under the AD rules and
    under the AR rules (ar_affected_count includes the proband), return the
    model to score it under, Dominant or Recessive."""
    return semidominant_model(
        ad_segregation_count,
        ar_affected_count,
        ar_unaffected_count,
        ar_affected_parent,
        has_unexplainable_non_segregations,
    )


# SOP v12 Figure 6: each row is (lowest LOD, points), highest first. Bands
# are open at the top -- a LOD gets the row of the highest lower bound it
# reaches -- so a published LOD between the figure's printed bounds (2.995,
# between "2-2.99" and "3-4.99") scores. Written as closed ranges, those
# values matched no row and got 0 points.
_CANDIDATE_GENE_POINTS = [(5.0, 1.5), (3.0, 1.0), (2.0, 0.5)]
_EXOME_POINTS = [(5.0, 3.0), (3.0, 2.0), (2.0, 1.0)]


def points(
    lod_score: float, sequencing_methodology: str, meets_minimum_criteria: bool
) -> dict:
    """The family's points from its LOD and sequencing methodology (SOP v12,
    Figure 6). Exome/genome and all-genes-in-region use the exome row;
    candidate gene and Unknown the candidate-gene row. Below 2, or failing
    the minimum criteria, is 0."""
    if not meets_minimum_criteria:
        return {
            'points': 0.0,
            'reasoning': 'Family does not meet minimum criteria',
        }

    if sequencing_methodology in {
        SequencingMethodology.ExomeOrGenome.value,
        SequencingMethodology.AllGenesInRegion.value,
    }:
        row = _EXOME_POINTS
    else:  # CandidateGene, or Unknown: the conservative row
        row = _CANDIDATE_GENE_POINTS

    pts = next((p for low, p in row if lod_score >= low), 0.0)
    return {
        'points': pts,
        'reasoning': f'LOD {lod_score} → {pts} points using {sequencing_methodology}',
    }


@function_tool
def assign_points(
    lod_score: float,
    sequencing_methodology: str,
    meets_minimum_criteria: bool,
) -> dict:
    """Assign points based on ClinGen matrix (tool for agent to call)."""
    return points(lod_score, sequencing_methodology, meets_minimum_criteria)


SEGREGATION_ANALYSIS_COMPUTED_INSTRUCTIONS = """
System: You are an expert in ClinGen segregation analysis following the simplified LOD score methodology.

Task: Compute segregation analysis metrics for a family using ClinGen LOD score methodology.

INPUT (the paper text above, and this family's data from the database):
1. Family structure (family identifier, patients with their affected/proband status, relationships,
   each patient's genotype for each segregating variant -- see GENOTYPES -- and whether
   someone recorded them as an obligate carrier), plus
   segregating_variant_ids, sequencing_methods (the testing methods that set the
   methodology, and their source) and paper_inheritance_mode (the mode recorded
   for the paper's gene-disease relationship, or null)
2. Patient-variant links (which patients carry the variant, with zygosity, inheritance pattern, and testing methods)
3. Extracted segregation evidence (published LOD score if available, and has_unexplainable_non_segregations, a true/false value)

Flags raised by other steps are never part of the input; who was tested comes only from the genotype field.

You have access to six tools:
- compute_scoring_method: Derives the ClinGen scoring method (Dominant, X-linked, Semidominant or Recessive) from the inheritance values in the patient-variant links, or from paper_inheritance_mode when those are mostly Unknown
- choose_semidominant_model: For a Semidominant family, picks Dominant or Recessive from its counts under both
- compute_sequencing_methodology: Derives the sequencing methodology from the testing methods in sequencing_methods
- check_minimum_criteria: Evaluates if family meets ClinGen size/segregation requirements
- calculate_lod_score: Computes LOD using ClinGen formulas (or uses published LOD if available); its affected_count includes the proband, and it takes the two pedigree adjustments below (certain_segregations, affected_parent)
- assign_points: Assigns points based on LOD score and sequencing methodology per Figure 6 matrix

Your task:

0. **Determine scoring method** (call compute_scoring_method tool first):
   - Collect all `inheritance` values from the patient-variant links
   - Pass them to `compute_scoring_method`, with `paper_inheritance_mode`
     unchanged, to get the scoring method and basis
   - When it reports from_paper_mode true, the links did not name a mechanism
     and the method is the paper's mode: score the family by it as usual, say
     so in the basis, and raise an inferred flag naming the mode used
   - Use this scoring method for all subsequent steps. X-linked follows the
     Dominant rules, with the affected-father adjustment in step 1.
   - Semidominant: count the family twice -- once by the Dominant rules
     (step 1), once by the Recessive rules (step 2) -- and pass both to
     `choose_semidominant_model`. It returns Dominant or Recessive: report the
     counts of that model and use it for every later step, naming in the
     basis both counts and why the model was chosen. In the Dominant count of
     a family with two variants, count carriers of one variant only (the one
     that gives more segregations); a biallelic member counts toward it only
     when they carry that variant and sit between two carriers of it.
   - When it returns null (the family's inheritance is mostly Unknown with no
     paper mode to score by, or not Mendelian), the family is not scored:
     segregation_count and unaffected_count are 0, since both depend on the
     model. affected_count is still reported, because who is affected and
     carries the variant does not: the proband plus each other affected person
     who is a "tested carrier" of a segregating variant (see GENOTYPES), each
     named in the basis. Still call the remaining tools with scoring_method
     null -- the minimum criteria then fail and points are 0, unless a
     published LOD stands on its own -- and raise an unresolved flag naming
     the inheritance values

0.5. **Determine sequencing methodology** (call compute_sequencing_methodology tool):
   - Pass `sequencing_methods.testing_methods` and `sequencing_methods.source`
     unchanged. They are the proband's testing methods: the SOP grades the
     family by how the proband's variant was found, not by how relatives were
     confirmed. When no proband has a variant link, the source says so and the
     methods are every tested member's: raise an inferred flag saying the
     methodology was not taken from a proband
   - Use this methodology when calling `assign_points` in step 5

GENOTYPES

The ClinGen SOP counts only people whose genotype is known: an affected
person counts when they were tested and carry the variant, never because
they are affected. Segregation is about the segregating variants
(segregating_variant_ids): the proband's, or, when no proband has a link,
every variant linked in the family. Each patient's "genotype" maps each
segregating variant id to what their link to it shows:
- "tested carrier": the link carries a testing method -- the paper reports
  this person's own result for that variant.
- "untested carrier": the link has no testing method -- the variant is
  placed on them by inference (a carrier symbol with no genotype label, a
  parent named as the variant's origin, a parent of a homozygous child).
- "no result": no link to that variant. Not tested, or tested negative: the
  two cannot be told apart here, so "no result" is never counted as
  genotyped, in either direction.
Read the genotype variant by variant: a person tested for one variant and
inferred for another is a tested carrier of the first only. A link to any
variant not in segregating_variant_ids never counts. The proband is the
index case and is counted as a tested carrier of their own variants whatever
their links show.
When no patient is marked as the proband, the family still has an index
case: one affected tested carrier stands as the proband and is not counted
as a segregation, exactly as a marked proband would not be. Take the one
the paper presents first or describes most fully, and name them in the
basis. Never count every affected tested carrier as a segregation.

1. **Count segregations (Dominant / X-linked)**:
   - Count every affected person other than the proband who is a "tested
     carrier" of a segregating variant.
   - Add each obligate carrier: a person who must carry the variant because
     of where they sit in the pedigree -- on the line of descent that joins
     two people known to carry it (a parent with the variant and a child
     with the variant; a sibling with the variant and a child with the
     variant). An obligate carrier counts whatever their phenotype, their
     affected_status (Unknown included) and their genotype: "untested
     carrier" and "no result" people are exactly who this is for. Name in
     the basis the carriers on either side of them.
     Find them from the pedigree, not from the patient list, which does not
     say who anyone's parents are. The pedigree's figure description lists
     them under Relationships ("I.1 x I.2 are the parents of II.2, II.4");
     the text's kinship words give the rest. Then, for every two tested
     carriers (the proband is one), trace the line of descent that joins
     them -- up from each to the ancestors they share -- and every person on
     that line between them is an obligate carrier. The line can be several
     people long, and each of them counts: the mothers of two affected
     cousins, and the grandmother the mothers share. Do not
     stop at the first relative: a woman is not ruled out because her own
     mother is only an inferred carrier, when the line through both of them
     ends at a tested carrier on each side.
     When two tested carriers are joined through a couple (full siblings and
     their descendants), the variant came through one parent of the couple.
     X-linked: a son does not get his X from his father, and a man who
     carried it would be affected, so the line runs through the mother, and
     she is an obligate carrier, whenever the father is unaffected or one of
     the couple's own children on the line is a son. (When the father is
     affected and the line runs only through his daughters, it runs through
     him: affected father, above.) Otherwise, when nothing says which
     parent, neither is counted.
     Go through every female between affected males this way before
     returning: in an X-linked family they are most of the count.
     Each patient's "obligate_carrier" says whether someone has already
     recorded them as one:
       - "curator": a curator set it. That is a decision: count them as an
         obligate carrier, and say in the basis that a curator recorded it.
         If your own trace finds no line through them, still count them and
         raise an inferred flag saying so.
       - "extraction": an earlier step read it from the paper or the
         pedigree. Treat it as a pointer to someone worth tracing, not as
         the answer: count them when your trace puts them on a line between
         two carriers, or when the paper itself calls them an obligate
         carrier. Otherwise leave them out and say why.
       - null: nobody recorded it. Your trace alone decides.
     A person is one segregation however many reasons there are to count
     them: an obligate carrier who is also an affected tested carrier, or
     the proband, is not counted twice.
   - An "untested carrier" who is not an obligate carrier by that test is
     not counted, and neither is any affected person with "no result": an
     affected relative counts only once tested.
   - A tested carrier who is unaffected is not counted (reduced penetrance or
     later onset can explain them) unless they are an obligate carrier.
   - Twins: dizygotic twins count as two segregations, monozygotic as one.
     Twins of unstated type are counted as two, flagged inferred.
   Example: affected proband, affected tested-carrier sister, affected
   untested aunt, untested mother whose own mother is an affected tested
   carrier = 3 segregations (sister, mother as obligate carrier, grandmother);
   the aunt is not counted.

   **X-linked, affected father**: a daughter of an affected father inherits
   his only X, so she is a certain carrier and tells nothing about
   segregation. She is still counted as a segregation (for the minimum), but
   report how many of the counted segregations are daughters of an affected
   father as certain_segregations, which calculate_lod_score gives base 1
   instead of 0.5. Name them in the basis. Sons of an affected father do not
   inherit his X and are not his segregations. Example: affected grandfather,
   his two carrier daughters, an affected son of each = 4 segregations, 2 of
   them certain (LOD 0.6, not 1.2).

   **Recessive**: segregation_count is affected_count - 1.

   Name in the basis every person counted and every affected person left
   out, with the reason, and for each linked relative left out as not an
   obligate carrier, the line you traced and where it failed.

2. **Count affected and unaffected**:

   For **Dominant / X-linked**:
   - affected_count: the proband plus the affected people counted in step 1
   - unaffected_count: 0 (not used)

   For **Recessive** -- only the proband and their siblings, the people at
   the same risk of inheriting both copies; parents and other relatives are
   never counted:
   - affected_count: the proband plus each affected sibling with the
     proband's genotype, tested: a "tested carrier" of the proband's variant
     with a homozygous link, or of both of a compound-heterozygous proband's
     variants. The proband is included.
   - unaffected_count: each unaffected sibling who was tested and found not
     to share the proband's genotype -- a tested carrier of one variant only.
     A sibling with "no result" is not counted: tested-negative siblings
     cannot be told from untested ones here, and leaving them out errs low.
   - When the proband is compound heterozygous and no parent is a tested
     carrier, the variants are not shown to be in trans: count no siblings
     (affected_count 1, unaffected_count 0) and flag inferred.
   Example: affected proband (homozygous), affected tested-homozygous
   sister, unaffected tested-heterozygous brother, untested unaffected sister,
   carrier parents = affected_count 2, unaffected_count 1.
   - affected_parent: true when one of the sibship's parents is affected with
     the proband's genotype (homozygous or biallelic, tested) and the other
     is a carrier. Each sibling is then affected or unaffected with
     probability 0.5, and calculate_lod_score uses 0.5 for both instead of
     0.25 and 0.75. Say so in the basis. When the affected parent's genotype
     is not reported, set it true only if the paper states the parent is
     affected with this disease, and flag inferred.

3. **Check minimum criteria** (call check_minimum_criteria tool):
   - Pass: segregation_count, affected_count, scoring_method,
     has_unexplainable_non_segregations, extracted_lod_score
   - Criteria: no unexplainable non-segregations; and, for an estimated LOD
     only, at least 4 segregations (Dominant, X-linked) or at least 3 affected
     including the proband (Recessive). A published LOD is not held to the
     size minimums. A Semidominant family is passed as the model
     choose_semidominant_model returned.

4. **Calculate LOD score** (call calculate_lod_score tool):
   - Pass: segregation_count, affected_count, unaffected_count, scoring_method,
     extracted_lod_score, certain_segregations (X-linked; else 0),
     affected_parent (Recessive; else false)
   - Returns: lod_score float and basis
   - Uses published LOD if available; otherwise applies ClinGen formula

5. **Assign points** (call assign_points tool):
   - Pass: lod_score, sequencing_methodology, meets_minimum_criteria boolean
   - Returns: points float and basis
   - Applies Figure 6 matrix based on methodology and criteria

Output all six computed values with clear basis: segregation_count, affected_count, unaffected_count, computed_lod_score, points_assigned, meets_minimum_criteria.

Basis is read by human curators — write it in plain language. Do not use raw tool or function names (e.g. compute_scoring_method, assign_points); describe what was computed and why instead (e.g., "Inheritance values indicate dominant pattern, so dominant LOD formula applied").

## Edge Cases

- **Segregation count = 0**: Family has no segregations (only proband affected). LOD tools will handle gracefully.
- **Affected count = 0**: No affected individuals. LOD tools will detect criteria failure.
- **Unexplainable non-segregations**: Flag this immediately; family fails criteria.
- **Twins not specified**: Treat as unrelated individuals (conservative approach).
- **LOD score boundaries**: Tools handle boundaries correctly (e.g., exactly 2.0 goes to 2-2.99 row).
- **Unknown sequencing methodology**: Tools use conservative candidate gene matrix row.
"""

SEGREGATION_ANALYSIS_COMPUTED_AGENT_INSTRUCTIONS = (
    SEGREGATION_ANALYSIS_COMPUTED_INSTRUCTIONS
    + '\n\n'
    + FLAG_RULES
    + """
FLAGS for this task. Kinds:
- inferred: a family member counted or left out on an assumption -- an
  unknown affected status, an obligate carrier counted untested, twins of
  unstated type, siblings left out because the variants are not phased, a
  methodology or segregating variants taken without a linked proband, an
  affected parent taken from the paper's words without their genotype, a
  scoring method taken from the paper's inheritance mode because the links
  were Unknown.
- conflict: a count the extracted LOD score disagrees with.
- unresolved: no scoring method, because the family's inheritance is mostly
  Unknown with no paper mode to score by, or not Mendelian, so the family is
  not scored.
Not: a methodology defaulted to the conservative row (the rule decides it),
a non-segregation treated as explained (the evidence extractor raises that), nor
the genotypes and statuses you were given. "about" is a member's identifier
from the family structure, or null. The output carries a "flags" list.
"""
)

agent = Agent(
    name='segregation_analysis_computed',
    instructions=BASE_SYSTEM_INSTRUCTIONS,
    model=extraction_model(),
    model_settings=decision_model_settings(),
    output_type=model_facing_output(SegregationAnalysisComputedOutput),
    tools=[
        compute_scoring_method,
        choose_semidominant_model,
        compute_sequencing_methodology,
        check_minimum_criteria,
        calculate_lod_score,
        assign_points,
    ],
)
