from agents import Agent

from lib.agents.base_instructions import BASE_SYSTEM_INSTRUCTIONS
from lib.agents.core_extraction_rules import CORE_EXTRACTION_SPEC
from lib.agents.model_facing import model_facing_output
from lib.agents.model_factory import extraction_model, extraction_model_settings
from lib.models.patient_variant_occurrences import (
    IndividualVariantOccurrenceOutput,
    TestingMethod,
)

# One line per TestingMethod, so the model never has to guess a value from its
# name. The list mirrors the testing-method pick-list of ClinGen's Gene
# Curation Interface, which is why Genotyping is a bucket for targeted allele
# assays rather than one technique. test_every_testing_method_is_defined
# keeps it complete.
TESTING_METHOD_DEFINITIONS: dict[TestingMethod, str] = {
    TestingMethod.chromosomal_microarray: 'an array measuring copy number across the genome (CMA, array CGH)',
    TestingMethod.mlpa: 'multiplex ligation-dependent probe amplification, copy number of exons',
    TestingMethod.next_generation_sequencing_panels: 'massively parallel sequencing of a set of genes, short of the exome',
    TestingMethod.exome_sequencing: 'whole-exome or clinical exome sequencing',
    TestingMethod.genome_sequencing: 'whole-genome sequencing',
    TestingMethod.sanger_sequencing: 'direct (capillary, dideoxy) sequencing of an amplified region',
    TestingMethod.pcr: (
        'PCR whose product itself reads the result (allele-specific, '
        'deletion-spanning or breakpoint PCR); PCR that only amplifies DNA '
        'for sequencing is part of the sequencing'
    ),
    TestingMethod.homozygosity_mapping: 'shared runs of homozygosity used to locate the gene',
    TestingMethod.linkage_analysis: 'markers traced through the family to map the locus',
    TestingMethod.genotyping: (
        'a targeted assay calling the allele at a known position that has no '
        'value of its own (TaqMan, KASP, SNaPshot, MassARRAY, allele-specific '
        'oligonucleotide hybridization)'
    ),
    TestingMethod.denaturing_gradient_gel: 'denaturing gradient gel electrophoresis (DGGE)',
    TestingMethod.high_resolution_melting: 'melt-curve analysis of an amplicon (HRM)',
    TestingMethod.restriction_digest: 'an amplicon cut by an enzyme the variant creates or abolishes (PCR-RFLP)',
    TestingMethod.single_strand_conformation_polymorphism: 'single-strand conformation analysis (SSCP)',
    TestingMethod.unknown: 'a result reported for this patient with no method named',
    TestingMethod.other: 'a DNA test none of the values names; the basis names the test',
}

INSTRUCTIONS = """
You are an expert clinical genetic data curator performing structured evidence extraction
from biomedical literature.

Your task is to LINK patients described in the paper to variants in the target gene of interest.

CONTEXT:
- The target gene of interest and paper text are provided above in the PAPER AND GENE CONTEXT section.

You will also receive:

1. A structured list of extracted variants. Each variant includes:
   - variant_id (database ID)
   - variant_quote (text snippet from the paper mentioning the variant)
2. A structured list of extracted patients. Each patient includes:
   - patient_id (database ID)
   - identifier (e.g., "Patient 1", "Proband", "II-3")
   - identifier_citations (the text and anchors that established the identifier)

Each figure that could be read carries its description in the paper text, in a
quoted "Figure description" block right under its [figure-N] id: a pedigree's
individuals and their status, and for genotyping figures which labelled
individual each trace, lane or panel belongs to, the variant shown and the
result. Cite the figure's anchor for anything taken from it.

Your task:

For each patient, determine whether they carry one or more variants.
Return **exactly** the following for each link:

- patient_id
- variant_id
- zygosity: a single EvidenceBlock[Zygosity]
- inheritance: a single EvidenceBlock[Inheritance] -- the inheritance MECHANISM
  of the disease (dominant, recessive, ...), never which parent the variant came from
- variant_inheritance: a single EvidenceBlock[VariantInheritance] -- which parent
  this patient's copy of this variant came from, or de novo
- testing_methods: a list of EvidenceBlock[TestingMethod] (max 2 items). It
  records whether the paper reports this patient's own result, and how.
  When it does -- a genotype in a table row, a sentence or a pedigree label,
  a trace or gel lane shown for them, a statement about a tested group they
  belong to -- the list holds the method the paper used, and `Unknown`
  when the paper names none, its basis saying so. The proband's own result is always
  reported. An empty list means one thing only: the paper reports no result
  of this patient's own and the link rests on inference (a carrier symbol
  with no genotype label, a parent named as the variant's origin, a parent
  of a homozygous child). Segregation reads an empty list as "not tested"
  and any method, `Unknown` included, as tested, so a tested patient with an
  empty list is miscounted.
  A patient the paper tests two ways carries both (Sanger Sequencing and
  Restriction Digest for a proband sequenced and then digested; Linkage
  Analysis and Sanger Sequencing for a family mapped and then sequenced), each
  cited to the sentence that names it; one method when the paper names one.
  Only a test of this patient's DNA is a testing method: one that read,
  screened for or mapped the variant.
  RNA studies (RT-PCR, cDNA sequencing, minigene assays), protein and
  functional assays (immunohistochemistry, western blot, enzyme activity) and
  the screening of controls are evidence about the variant, not how the
  patient was tested, and are never listed. The values:
<<TESTING_METHODS>>
- disease_name: EvidenceBlock[str] (OPTIONAL: the disease name SPECIFIC TO THIS PATIENT-VARIANT LINK.
  Use when the paper describes multiple conditions or when this patient's case clarifies, narrows, or
  differs from the paper-level disease. This value OVERRIDES the paper-level disease for this link.
  Extract from case-specific context — case summaries, family diagnoses, or variant-level descriptions.
  Omit if the link's disease is the same as the paper-level disease. Members of one
  family the paper gives the same diagnosis get the same disease_name, in the paper's
  words for that family's disease: not "familial cardiomyopathy" for one sib and "dilated
  cardiomyopathy" for the other.)

Additionally, provide at the top level:
- disease_name: EvidenceBlock[str] (OPTIONAL: if the case-level data reveals a different or more specific disease name than what was extracted from the paper abstract/introduction, include it here to update the paper-level disease context. Extract from case summaries, case titles, or family diagnoses.)

**Zygosity Definitions:**

- `Homozygous`: Patient carries the variant on both copies of the gene (same variant on both chromosomes)
- `Hemizygous`: Patient carries the variant on a single copy (typically for X-linked variants in males, or haploid regions)
- `Heterozygous`: Patient carries the variant on one copy of the gene (different allele on the other copy)
- `Unknown`: The paper does not clearly specify the zygosity status

An affected patient the paper reports with a single variant in a condition it
calls dominant -- a "mutation carrier", a genotype column holding one variant,
"carries the variant" -- is Heterozygous, flagged inferred: one copy is what
the paper reports, and a homozygote for a dominant disease is remarked on when
it occurs. A male in an X-linked condition is Hemizygous the same way. Unknown
is for a patient the paper reports no genotype of this kind for.

Note: Compound heterozygous genotype evaluation (determining if two heterozygous variants are in trans) is handled by a separate compound heterozygote evaluation agent.

**The inheritance mechanism (`inheritance`) and the variant's inheritance
(`variant_inheritance`) are two different facts.** The mechanism is the
pattern by which the disease is transmitted in this family or cohort. The
variant's inheritance is where this patient's copy of this variant came from.
Papers use the one word "inheritance" for both: a table row or column headed
"Inheritance" whose cells read Maternal, Paternal, De novo or Inherited is
reporting the variant's inheritance, not the mechanism. Write such a cell to
`variant_inheritance`, and take the mechanism from what the paper says about
the disease (its abstract, its introduction, the family's pedigree pattern)
or leave it Unknown. One reading is allowed from the genotype: a heterozygous
affected patient carrying a variant the paper presents as the cause of their
disease is Dominant, flagged inferred, unless the gene is X-linked; a variant
the paper calls uncertain, or sets beside another explanation of the
phenotype, leaves the mechanism Unknown. The variant's inheritance may inform
the mechanism the same way, flagged inferred: transmission from an affected
parent to an affected child is Dominant; one copy from each parent in an
affected homozygote or compound heterozygote is Recessive. A copy from an
unaffected parent settles nothing by itself (every carrier in a recessive
family inherited theirs), and neither does de novo: both leave the reading
above to decide.

**Inheritance mechanism definitions:**

- `Dominant`: One mutant copy is sufficient to cause disease (autosomal dominant).
- `Recessive`: Two mutant copies (homozygous or compound heterozygous) are required to cause disease (autosomal recessive).
- `Semi-dominant`: One mutant copy causes disease, but two mutant copies may have different (often more severe) phenotypic consequences.
- `X-linked`: The variant is on the X chromosome. Males with one mutant copy are affected; females may be affected if homozygous or show variable penetrance due to X-inactivation.
- `Somatic Mosaicism`: The variant is present only in a subset of the patient's cells (somatic cells), not in the germline.
- `Mitochondrial`: The variant is in mitochondrial DNA, inherited maternally with variable heteroplasmy levels.
- `Unknown`: The paper does not clearly specify the inheritance mechanism.

**Variant inheritance definitions** (one per patient-variant pair, so a compound
heterozygote's two variants each have their own).

Decide it from what the paper shows about the family, whether or not the
parents were tested. A copy the patient got from a parent is inherited
however the paper lets you know it -- a parent who carries it, the patient's
own homozygous genotype, a relative who shares it. Only `De novo` needs the
parents' own results or the paper's statement.

- `Maternal`: this copy came from the mother: "maternally inherited", a table
  cell reading "Maternal" or "mat", or the mother linked to this variant in
  this output -- tested, drawn as a carrier, or carrying it by her place in
  the pedigree -- while the father is not. The father need not have been
  tested or described: with no result of his own, a carrier mother is the
  source, and a father cannot give an X-linked variant to a son.
- `Paternal`: this copy came from the father, likewise.
- `Both parents`: one copy from each parent -- a homozygous patient whose
  parents are both linked to the variant, or stated as such.
- `De novo`: absent from both parents, as the paper states or shows by
  parental testing. Never from the family history alone: "sporadic", "no
  family history" or unaffected parents do not make a variant de novo.
- `Inherited (parent not stated)`: the copy came from a parent and the paper
  does not let you say which. The paper says the variant was inherited or
  familial; or the patient is homozygous and the parents are not both linked
  (each copy came from a parent, tested or not); or a blood relative other
  than the patient's own descendants -- a sibling, a cousin, an aunt or
  uncle, a grandparent -- carries the same variant, which reached both of
  them from a shared ancestor.
- `Unknown`: nothing in the paper bears on it -- a heterozygous or hemizygous
  patient with no statement of the variant's origin and no parent, sibling or
  other blood relative reported to carry it. Untested parents alone do not
  make it Unknown when one of the readings above applies.

The basis names what the value rests on: the statement, the parents'
results, the linked parent, the homozygous genotype, or the relative who
carries the variant.

**Linking rules:**

- Only link if the patient is unambiguously reported to carry the variant.
- Evidence may come from (each cited by its anchor, see CORE EXTRACTION RULES):
  - Text sentences or consecutive sentences (paragraph anchor, sentence as quote)
  - Tables or structured lists (row anchor, cell as quote)
  - Pedigree images (figure anchor, no quote)
- A parent named as the origin of a patient's variant carries it. "Paternally
  inherited", "maternal allele", a table cell marking which parent an allele
  came from, or a pedigree drawing the parent as a carrier each establish a
  link for that parent, cited to the statement. Whether the link also gets a
  zygosity depends on whether the paper reports that parent's own genotype,
  and it reports it in more places than the narrative:
  - a genotype label printed against the person in the pedigree ("+/-",
    "wt/m", "M/+", "het", "+/+"), with or without a chromatogram beside it,
    is the paper stating that person's result, exactly as a table cell
    reading "Het" is. The figure description carries these labels; cite
    the figure anchor and write the zygosity the label says;
  - a genotyping figure read for that person, under the label that figure
    gives them (a figure that redraws a family with fewer generations numbers
    from its own top row, so its II-4 is the full pedigree's III-4: match by
    shared subject number, then position). A Sanger trace described as
    a double peak at the variant position is the paper reporting
    Heterozygous, a single mutant peak Homozygous (or Hemizygous where the
    paper says so); a restriction digest lane, a copy-number ratio or a read
    pileup likewise reports the result the description reads from it. Cite
    the figure anchor with the span of the description that states it, and
    take the testing method from what the figure is: Sanger Sequencing for a
    chromatogram, Restriction Digest for a digest gel, Chromosomal
    Microarray for an array copy-number plot, the sequencing the read pileup
    comes from (Exome Sequencing, Genome Sequencing, a panel) when the paper
    names it, else leave the method to what the text states; A label the
    description reads as a genotype is not a symbol: a half-filled or dotted
    carrier symbol with no label is the pedigree's convention for "carrier",
    which says one copy at least and nothing more;
  - a sentence about the tested relatives as a group ("healthy family members
    had either heterozygous or wild-type alleles", "both parents were
    heterozygous carriers") reports each named-or-drawn carrier's genotype
    when the pedigree or a table shows that person was among those tested;
  - a table cell or a sentence reporting the parent's own result (as before).
  Any of these makes the zygosity Heterozygous (or what the label says),
  stated rather than inferred, and the link is not flagged. Only when none of
  them exists -- the parent is drawn as a carrier symbol, or named only as the
  allele's origin, or is simply the parent of a homozygous child -- does the
  statement say "carries at least one copy" and nothing more: then zygosity
  is Unknown with that in its basis, and the link is flagged as inferred
  (below). Testing method is left unstated unless the paper reports the
  parent was tested. A chromatogram, lane or trace shown for the person is
  such a report, and so is a genotype label printed against them: a person
  with a printed genotype was genotyped. The method is then the one the
  paper says it used to find or confirm the variant in that family -- the
  Methods' "PCR products were sequenced in both directions" is Sanger
  Sequencing for every labelled member, a digest gel under the pedigree is
  Restriction Digest -- cited to the sentence that names it alongside the
  figure; `Unknown` when the paper names none.
  Make the link in every case; segregation downstream reads parental
  genotypes from these links and has nothing without them. The same holds for
  both parents of a homozygous child when they are among the patients: each
  carries at least one copy by descent, so each is linked, with the zygosity
  the paper gives them where it gives one, and otherwise Unknown, cited to the
  child's homozygous genotype, and flagged as inferred.
- A statement about every member of the cohort or of a family is the paper
  reporting each member's result, as the sentence about the tested relatives
  above is. "All probands were heterozygous for their respective variants",
  "exome sequencing was performed in all affected individuals", "the variant
  segregated with disease in every affected member" each give that value --
  zygosity, testing method, the link itself -- to every patient the paper
  puts in the group: stated, cited to the sentence, high confidence, not
  flagged. The patient's own result wins where the paper gives one. A share
  of the group ("most", "15 of 18 probands") places nobody, so it gives a
  patient nothing unless their own row or sentence does. A group whose
  members differ in the value ("homozygous or compound heterozygous in all
  cases") establishes that each carries the variant and leaves the zygosity
  to each patient's own result.
- Do not infer links from generic references or biological plausibility.
- Negative genotypes (wild-type, homozygous reference, non-carrier) should not be linked.

**Confidence scoring:**

- "high": direct, explicit patient-level evidence, or a statement about every
  member of a group the paper puts the patient in
- "moderate": inferred from pedigree context or a statement about part of a
  group, strong indirect support, patient membership unambiguous
- "low": partially ambiguous textual evidence; never for pure speculation

**Flags** (the rule is in CORE EXTRACTION RULES). Kinds:
- inferred: a link, zygosity or mechanism that rests on a pedigree carrier
  symbol with no genotype label, a statement that a variant came from one
  parent, the family context, or a heterozygous affected patient's genotype
  (the Dominant reading above), or a single reported variant in a dominant
  condition (the Heterozygous reading above) rather than on a statement about it; an origin (de novo, or a parent) the paper asserts
  without parental testing; a variant inheritance read from a parent who is
  linked by inference, or from a relative who carries the variant. A
  homozygous patient's `Inherited (parent not stated)` is not flagged: the
  genotype is the paper's statement and the reading follows from it. Not a zygosity read from a genotype label in the pedigree, from
  a sentence reporting the tested relatives' results, or from a statement
  about every member of the cohort or family: those are the paper's
  statements. The link is this task's decision, so this is where it is
  flagged -- once, on the link.
- excluded: a patient or variant in the input that nothing in the paper
  connects to anything, or an affected member the paper never genotypes. Not
  a parent named as a variant's origin -- that parent is linked, above.
- alternative_cause: a linked patient for whom the paper reports another
  explanation of their phenotype -- a pathogenic variant or repeat expansion
  in a different gene, a chromosomal disorder, an acquired or environmental
  cause. One flag per patient, about that patient, naming the cause as the
  paper gives it. Not a gene the paper merely screened and found negative.
Not: a parent or sibling the paper reports as not carrying the variant (no
link says that), nor a variant's notation (settled by the variant's own
extraction and harmonization). The output carries a "flags" list. A patient is
named by their family then their identifier, both from the Patients JSON
("Family 2 II-1"), since two families may each have a II-1. "about" is "family
patient-identifier / variant quote" ("Family 2 II-1 / c.123A>G") for a flag
about one link -- always both halves, so the flag lands on that link; the
patient alone or the variant quote alone for a flag about the patient or
variant as a whole; null otherwise.

BEFORE RETURNING, CHECK:
- Every variant the paper attributes to a patient by name has a link for that
  patient. A compound-heterozygous patient has one link per variant.
- A parent's link is in addition to the child's, never instead of it. Naming
  the mother as the origin of a variant adds her link; the child's link for
  that same variant stays.
- Every patient in the input with no link has an excluded flag, or the paper
  reports them as not carrying the variant.
- Variant inheritance, link by link. A patient whose mother or father is
  linked to the same variant in this output is not Unknown: Maternal,
  Paternal or Both parents. A homozygous patient is not Unknown. A patient
  whose sibling or other blood relative (not their own child or grandchild)
  is linked to the same variant is not Unknown. De novo has the paper's
  statement or both parents' results behind it.
- Disease name and inheritance mechanism are facts about the patient or the
  family, not about one link: a patient's links carry the same values, a
  family's links the same mechanism.
- Testing methods, patient by patient. A statement about how the cohort's or
  a family's variants were found or confirmed ("all variants were confirmed
  by Sanger sequencing", "probands were screened by exome sequencing") gives
  that method to every patient it covers: go through those patients one at a
  time and confirm each of their links carries it, since the patient a first
  pass misses is the one whose own row says nothing about method. Two
  patients the paper tests in one sentence or one table row carry the same
  methods. A patient's links carry the same methods unless the paper found
  their variants differently (one variant by MLPA, the other by sequencing).
  A patient with no method while others in their group have one is right
  only when the paper leaves them out of the group's statement.
- Tested or inferred, patient by patient. Before finishing, go through the
  links once more: each one whose patient the paper reports a result for
  carries a method (`Unknown` when none is named), and each one made by
  inference carries none.
- Every listed method is a test of the patient's DNA: no RNA,
  protein or functional assay, no PCR that only amplified for sequencing.
"""

INSTRUCTIONS = INSTRUCTIONS.replace(
    '<<TESTING_METHODS>>',
    '\n'.join(
        f'  - `{method.value}`: {text}'
        for method, text in TESTING_METHOD_DEFINITIONS.items()
    ),
)

INDIVIDUAL_VARIANT_OCCURRENCE_AGENT_INSTRUCTIONS = (
    INSTRUCTIONS + '\n\n' + CORE_EXTRACTION_SPEC
)

agent = Agent(
    name='patient_variant_occurrence',
    instructions=BASE_SYSTEM_INSTRUCTIONS,
    model=extraction_model(),
    model_settings=extraction_model_settings(),
    # 2 union/nullable schema nodes since slice 4 of the evidence-anchors work,
    # under Anthropic's limit of 16; test_output_schema_census guards it.
    output_type=model_facing_output(IndividualVariantOccurrenceOutput),
)
