# CAA validation: suggested changes

Written 8 December 2026 from the mismatch review of the two validation sets
(six sensitivity papers, 54 single-proband papers) against dev-caa.
The reports it draws on (`CAA validation - sensitivity papers.pdf`,
`CAA validation - single-proband papers.pdf` and their mismatch workbooks)
are not in the repository.

Status key: **Agreed** = decided in discussion. **Proposed** = recommended,
not yet decided. **Needs tracing** = a count from the review with no root
cause yet. Nothing here has been implemented.

## Summary: what to do, in order

Details for each are in the numbered sections below. Reviewed end to end on
8 December; the order reflects how strong the evidence is, not only how
small the change is.

**Before any change**

- **Keep the scorer.** The scripts and exports that produced the reports are
  in a temporary folder. Without them no change below can be measured.
- **Fix the answer key (section 10)**, at least for the fields being
  changed, so an improvement shows up as one.
- **Batch the occurrence-prompt changes** (items 2 and 4 below, and the
  variant-origin rule of item 6). They edit one prompt and are tested by one
  re-run. Re-running occurrences recreates the rows, which drops curator
  sign-off on those papers, so choose the papers deliberately.

**Do first (evidence solid, change small)**

1. **SpliceAI for indels (section 3).** First check whether VEP really
   returns zero for the four deletions or the parser misreads its record:
   that decides whether this is a parser fix or a change of source.
2. **De novo (section 1, agreed).** Record "inherited" when a relative
   shares the variant or the individual is homozygous. 11 of 14 rows, plus
   three CLCN5 rows in the sensitivity set.
3. **A rejected variant description with a valid one nearby (section 11,
   agreed).** Generalized: when VariantValidator rejects the paper's
   description, look for the nearby position that fits what the paper says,
   checked in code. The exon-boundary case is the first instance, not the
   whole rule. One variant so far; count the rejections on dev-caa first.

**Check, then do**

4. **Linkage and mapping steps in testing methods (section 9).** The prompt
   already allows these, so find out why they are missed and whether any
   family's points change before rewording.
5. **Obligate carrier females in X-linked families (section 8).** Rests on
   one 1996 paper and the tool's own pedigree reading. Find out whether the
   miss is in extraction or in counting.

**Larger, pilot first**

6. **Extract with a flag (section 2).** Start with onset age only, measure,
   then widen. Confirm first that curators can clearly see an inferred flag.
7. **Weeks and gestational ages (section 4).** The gestational-age prompt
   rule is cheap and can go first; the Weeks unit needs a migration.

**Trace before deciding**

8. **Missing REVEL and AlphaMissense (section 7).** Five variants where the
   score exists and the tool stored none.

**Low priority (one case each, or few papers)**

9. Identifiers printed more than one way (section 5): planned, one variant.
10. Pedigree-symbol phenotypes (section 6): six papers of 196.
11. Two-part HPO phrases and the one-off variant-type, functional-data and
    proband-labelling rows (section 7).

**Decisions for you**

- SpliceAI window: stay at 50 bp, or match the curators' 500 bp (section 3).
- PCR convention: list PCR whenever amplification is named, as the curators
  do, or keep it folded into sequencing (section 9).
- Aggregate segregation statements: accept a stated count with a flag, or
  keep requiring named individuals (section 8).
- Nearby-position correction: how wide a window for each kind of
  rejection (section 11).

**Design direction (section 12)**

Sections 1, 2, 5 and 11 are instances of one change in approach: let the
agent propose, verify in code, and put the value in the field, flagged,
where a curator will review it. Section 12 plans it in four pieces (fill
the value instead of parking it in the basis, a
reconciliation pass, propose-and-verify in harmonization, and handing
harmonization the evidence behind its input). Where it lands,
it replaces the per-field prompt rules of section 2 and absorbs sections 5
and 11.

**For the curators (section 10)**

- Feed back the systematic sheet errors: gnomAD single-population values,
  functional data, LOD calculated where one is published, counting
  segregations from the pedigree drawing.

**Known weak spots in this list**

- Most counts come from the single-proband set; the sensitivity set's rows
  were re-read once, late.
- Sections 5 and 11 are planned in detail but rest on one variant each;
  sections 2, 8 and 9 matter more and are less worked out.
- The counts in section 2 are keyword upper bounds, not adjudicated rows.
  The scored evidence for it is small (two onset-age rows and the de novo
  rows), and in some rows the curators' own inference was the wrong one.
- About five CLCN5 verdicts in the sensitivity PDF are harsher on the tool
  than section 8 concludes, so that report slightly overstates tool errors.

## 1. De novo: record inherited when the family shows it (Agreed)

**Problem.** Curators answer "is it de novo?". The tool answers "which parent
did this copy come from?" and uses Unknown whenever parents were not tested.
In 14 single-proband rows the curator says not de novo and the tool says
Unknown. The tool missed no actual de novo variant.

**Change.** In the occurrence prompt
(`lib/agents/individual_variant_occurrence_agent.py`, variant inheritance
definitions), widen `Inherited (parent not stated)` to cover inheritance the
family shows, flagged as inferred:

1. The variant is in a relative who shares an ancestor with the patient
   (a sibling, or an affected relative in another generation).
2. The patient is homozygous and the parents are consanguineous.
3. The patient is homozygous, with nothing else known. A homozygous variant
   is not de novo.

**Rows.**
- Segregates through a dominant family (6): MYH6, DSPP, NEFL, FLT4, NYX, IFT140.
- Homozygous, consanguineous or several siblings (3): FGF3, LARGE1, HPCA.
- Lone homozygous proband (2): DGKE, CA2.
- Stated in the paper and missed (3): ALX3 (parents confirmed heterozygous),
  ANO10 (supplement column "Confirmed"), OPTN. A wording change will not
  obviously fix these; look at them separately.

**Check first.** That `Inherited (parent not stated)` is treated as "not de
novo" everywhere it is read downstream. Several verdicts in the first group
rest on the tool's own pedigree reading, not checked against the images.

## 2. Extract with a flag when the tool can see the value (Proposed)

**Problem.** Across fields, the tool leaves a value empty when the paper does
not state it in so many words, even though its own basis names the value. A
curator has to open the field to find it, and the sheet records the inference,
so the empty field scores as a miss. Item 1 is this pattern in one field.

**Rough size**, 54 single-proband papers. Counts are a keyword match on the
basis text of empty fields, so upper bounds; only a few examples per field
were read, and many matches are fair refusals. Examples are quoted from the
tool's stored basis.

| Field | Left empty | Basis names a candidate | Example |
|---|---|---|---|
| Age at onset | 1,843 of 1,927 | ~237 | FANCM Case 12 (curator 26): "NMSC began from age 26 ... but the onset of the syndrome is not defined." Also: "Premature menopause at age 19 ... not described as the onset." |
| Age at death | 1,875 of 1,927 | ~180 | "The implied age would be about 56-57, which is not given by the paper." Most matches are a fair "marked deceased, no age". |
| Age at report | 1,598 of 1,927 | ~74 | Mostly fair: "ages 3, 9 and 13, but does not say which age belongs to which child." |
| Age at diagnosis | 1,807 of 1,927 | ~65 | "Muscle biopsy at about 1 year, but not called a diagnosis age." |
| Variant c. change (as extracted) | 89 of 399 | ~44 | "Table 1 lists '235G>A' without a 'c.' prefix or transcript, so it is not written as hgvs_c here." |
| Variant origin | 638 of 929 | ~17 | "Affected father has no genotype; the mother is wild-type, so the paternal origin is only implied." |
| Sex | 131 of 1,927 | ~12 | "Menorrhagia and post-partum hemorrhage would imply female, but the rules do not allow inferring sex from symptoms." |
| Genome build | 375 of 399 | ~5 | "The exome mapping mentions hg19 in the supplement, but this is not tied to the variant itself." |
| Inheritance mechanism | 26 of 929 | ~1 | "The variant is of uncertain significance, so the mechanism is not assigned." (TUBB1 F24) |

Country of origin is mostly correct refusal (an author affiliation is not a
patient's origin) and is not part of this.

**Change.** Not a general "be less cautious". One narrow rule per field,
each raising an inferred flag:
- Onset age: with no stated onset, the age of the earliest reported feature
  of the condition.
- Age at death: an age plus a stated interval to death.
- Sex: sex-specific clinical facts (pregnancy, menorrhagia).
- Variant origin: item 1, plus one parent tested negative and the other
  affected.
- Inheritance mechanism: **not included.** Reading the mode from the
  genotype when the paper calls the variant uncertain is the inference
  decided against for TUBB1 F24 (see "Decided against").
- Variant c. change: a bare coding change ("235G>A", "1833delT") written as
  c. Harmonization often recovers these already, so lower value.
- Genome build: the build the paper's methods name, when the paper prints
  coordinates and names only one build.

**Never fill** a value when the paper does not say which person it belongs
to (ages "3, 9 and 13" for three children, a family-wide onset range).

**Check first.** That an inferred flag is clearly visible to curators in the
table and both review dialogs; the approach depends on them noticing it.

**Pilot.** Onset age only, on a few papers; read every newly filled value
before widening. The curators' inferences are not always right either: for
COL5A1 the sheet enters age 1 as a diagnosis age where the paper describes
onset.

## 3. SpliceAI: send indels to the Lookup (Proposed)

**Problem.** The tool keeps VEP's precomputed score and only asks the
SpliceAI Lookup when VEP returns none
(`lib/agents/variant_annotation_agent.py`, `vep_lookup`). For four deletions
VEP's score was stored as about 0 where the Lookup, at the same 50 bp window,
gives AIFM1 0.99, CANT1 0.36, DNAAF6 0.24, DGKE 0.14. Three cross 0.2.

**Change.** Use the Lookup for insertions and deletions; keep VEP for
single-base changes, where the two agreed.

**Not checked.** Whether VEP returns a true zero for these or a record the
parser reads as zero.

**Separate decision: window.** Curators use 500 bp, the tool 50. Matching
them clears 12 rows, all below 0.2 on both sides, so no call changes. It
means the Lookup for every variant, so either self-host the published image
(`weisburd/spliceai-38`) or accept the public API's rate limit.

## 4. Ages: weeks and gestational ages (Proposed)

**Problem.** `AgeUnit` (`lib/models/patient.py`) is Years, Months, Days. The
prompt says to match the unit in the text, so:
- PIGA IV-2 "11 weeks" stored as 11 Months (age at report and at death).
- PIGA IV-4 "10 weeks" stored as 10 Months.
- HYLS1 Fetus 2 "15 weeks' gestation" stored as report age 15 Years.

None of these were scored as mismatches, so they are not in the reports.

**Change.**
- Add `Weeks` to the enum (migration; columns store the member name; anything
  that turns an age into an onset category needs a weeks case).
- Prompt rule: a gestational age is never a postnatal age. Leave the age
  empty and let the onset category carry it. A dedicated gestational-age
  field only if curators want the number.

## 5. Identifiers the paper prints more than one way (Planned, low priority)

**Case.** BUB1B, the one single-proband variant not harmonized.
- The text calls it ss802470619 throughout. dbSNP has no such submission.
- The figures and supplement print ss804270619 (two digits swapped). dbSNP
  resolves it to rs576524605, chr15:40117088 G>A (GRCh38), the curators'
  coordinate.
- It can be confirmed without trusting the id: the alleles match the paper's
  G>A, and the position is 43.9 kb upstream of BUB1B's start
  (chr15:40,160,984), where the paper says "44 kb upstream".
- Extraction saw both spellings but wrote the second only into its notes.
  Harmonization is handed the variant's plain field values, not the notes
  (`handle_variant_harmonization` in `lib/tasks/handlers.py` builds its input
  from `Variant.model_fields`), so it searched for the first spelling only.

### Part 1: extraction passes on every spelling (plan)

**Goal.** When a paper prints an identifier for one variant more than one
way, every spelling reaches harmonization as data.

**Design choice: a new field, not the variant string.**
- Option A, prompt only: append the alternates to the `variant` string
  ("ss802470619 (G>A); also printed ss804270619"). No schema change, but the
  string is the curator-facing name of the variant and would get cluttered.
- Option B, recommended: a new list field on the variant, e.g.
  `other_identifiers`, each entry an identifier exactly as printed with the
  anchor where it appears.

**Steps for option B.**
1. Model (`lib/models/variant.py`): add `other_identifiers` to `Variant`
   (extraction output), `VariantDB` (a JSON column, default empty list),
   `VariantResp`, and the update request if curators should edit it.
2. Migration: a plain `add_column` with a server default of `'[]'`. No
   `batch_alter_table`, so no risk to the cascade children of `variants`.
   Covered by the migration-safety test.
3. Converter (`lib/models/converters.py`): carry the field into `VariantDB`.
4. Extraction prompt (`lib/agents/variant_extraction_agent.py`), a generic
   rule: when the paper writes an identifier for this variant in more than
   one form (a database id printed differently in a figure, table or
   supplement; an rs number beside a submission id; a legacy name beside an
   HGVS one), keep the main form where it goes today and list every other
   printed form in `other_identifiers`, cited. Only forms the paper prints;
   never a guessed correction. No paper-specific wording in the prompt.
5. Harmonization input: nothing to do if the field is on `Variant`, since
   the handler already passes every model field. Confirm in a test.
6. API and UI: regenerate the client; show the list read-only in the Variant
   panel so a curator can see what was tried.
7. Tests: extraction output round-trips the field; the harmonization input
   contains it; migration test with a realistic row.

**Not in part 1.** Harmonization using the alternates. Until part 2 is done
the field is carried but ignored, so part 1 alone changes no result.

### Part 2: harmonization tries each spelling and verifies the hit (to plan)

- Search each printed identifier. `dbsnp_lookup` is limited to one call per
  variant today; that becomes one per printed identifier.
- Verify deterministically before accepting: the record's alleles match the
  paper's, and its position fits what the paper says (in or near the target
  gene, or at a stated distance from it).
- Store with an inferred flag and a note naming the spelling that resolved.
- Never guess spellings the paper does not print.

**Size.** One variant in 60 papers; submission ids appear mostly in older
papers. Do it alongside other harmonization work (section 11). The
alternative is for a curator to enter the coordinate by hand; how easy that
is in the current UI was not checked.

## 6. Pedigree-symbol phenotypes (Proposed, low priority)

**Problem.** The HPO prompt
(`lib/agents/patient_phenotype_linking_agent.py`) says the pedigree figure is
not a source of phenotypes. Of 196 papers on dev-caa, 6 have a legend mapping
symbols to named findings (CLCN5 1996, SAMD9L 2016, LIPE 2014, MSH2 2002,
EDARADD 2021, B2M), 3 more probably do, and 4 encode severity only. Only
CLCN5 has no other source for its phenotypes.

**Change.** Allow a finding from the figure description when the legend maps
a symbol, fill or colour to a named finding, cited to the figure anchor and
marked uncertain. Plain "affected" shading stays excluded.

**Risk.** The vision model's reading of which quadrant is filled. CLCN5's
legend was garbled in parsing, so it would still not be fixed.

## 7. Needs tracing, and small one-offs

- **REVEL missing:** PPARG and LZTR1 (missense), UROD and MGP (start codon).
  dbNSFP has the curators' score; the tool stored none.
- **AlphaMissense missing:** one MASP1 variant where Ensembl VEP returns none,
  even on the MANE transcript. Possibly the same cause as REVEL.
- **MASP1 not harmonized:** traced; see section 11.
- **Two-part HPO phrases:** several of the tool's real HPO misses (RBM10) are
  phrases naming two findings where it linked one half.
- **Variant type:** IFT140 deletion spanning the exon-intron boundary typed
  as frameshift; Ensembl VEP calls it a splice-donor variant.
- **Functional data:** credited from an assay that was not variant-specific
  (AFG3L2) and from a cited earlier study (DNASE1L3).
- **Proband labelling, CLCN5:** a family whose pedigree marks no proband was
  left with none, and the "previously reported" rule was applied to a family
  whose mutation is new in this paper.

## 8. Segregation counts in large pedigrees (Discussed, open)

**What the reports show.** About 10 sensitivity rows (all CLCN5) and COL5A1
in the single-proband set have the tool's segregation or affected count below
the curators'.

**What is going on.** The SOP counts a segregation only for someone whose
genotype is known: affected tested carriers, plus obligate carriers whether
tested or not (`docs/segregation.md`, from the ClinGen SOP v12, pp. 29-36;
not re-read against the SOP itself). The tool follows that rule.
- **CLCN5:** the curators counted the affected symbols drawn on the pedigree
  (proband + 8, proband + 9), and their LOD is 0.3 x the affected count,
  which includes the proband. The genotype evidence is a gel whose lanes are
  unlabelled in two of the three families, so most of the gap is "drawn
  affected" versus "shown genotyped", a curator convention and not a tool
  fault.
- **COL5A1:** the curators used numbers stated in the text ("eight affected
  individuals", seven affected relatives sampled and segregating). The tool
  counts extracted individuals, and those seven are never listed one by one.

**Real tool gaps.**
1. Obligate carrier females in X-linked pedigrees are left out (mothers of
   carriers, daughters of affected men). One family was counted as its five
   affected males only. Small and specific.
2. An aggregate statement ("found in all seven affected relatives tested")
   has nowhere to go. Design question: accept a stated count, flagged as
   inferred, or keep requiring named individuals.

**Not done.** About five CLCN5 rows in the sensitivity PDF are marked CAA bug
on the figure count alone; "Both" or "Neither" would be fairer. Left as they
are for now.

**Raise with curators.** Counting from the drawing, and LOD = 0.3 x affected
count including the proband.

## 9. Testing methods: mapping steps and PCR (Proposed)

**What the field is.** How this individual's DNA was tested for the variant:
finding it as well as confirming it, up to two methods, same pick-list as the
curators' "Testing method 1" and "Testing method 2". The prompt already
allows mapping steps ("Linkage Analysis and Sanger Sequencing for a family
mapped and then sequenced").

**Agreement, 52 single-proband rows.** Curator's first method among the
tool's: 20. Any curated method among the tool's: 37. Same set: 12.

**Linkage analysis is the part that affects scoring.** The proband's methods
pick the row of the SOP points table: linkage and homozygosity mapping use
the higher row (with exome), targeted assays the candidate-gene row.

| Situation | Rows | Papers |
|---|---|---|
| Paper did linkage, curator has it, tool does not | 4 | MYH6, FLT4, ALX3, COL5A1 |
| Curator has linkage, wrong for this proband | 2 | TERC and one other |
| Tool has linkage, curator does not | 2 | AP3B1 and one other |

In the four misses the genome-wide scan is described for the family early in
the paper and the tool kept only the sequencing or digest next to the variant.
The other mapping misses are homozygosity mapping (OPTN) and SNP arrays
(DNAAF1, AIFM1).

**Change.** Prompt addition: when the locus was mapped in this individual's
family by linkage or homozygosity mapping before sequencing, the mapping is
one of the two methods and takes priority over a confirmation step such as a
digest. The existing rule keeps it to the family actually mapped.

**PCR convention (decision).** About 10 rows: curators write PCR when a
region was amplified and then sequenced; the tool's prompt folds that into
sequencing. No effect on points.

**Scoring.** "First method found" penalises ordering nobody defined; score
this field as set overlap.

**Not checked.** Whether any of the four families would change points (needs
LOD of at least 2 and the minimum criteria; MYH6 is the likeliest). What the
curators systematically put in column 1 versus column 2.

## 10. The answer key and the scorer

- **The sheet has about as many errors as the tool.** Single-proband fields:
  56 curator-side to 42 tool-side. HPO: most "tool only" terms are findings
  the paper reports and the sheet did not code (291 single-proband, 125
  sensitivity), so headline agreement understates the tool, HPO precision
  most of all.
- **Systematic curator patterns to feed back:** gnomAD entered as one
  population's frequency and not the maximum (6); functional data (10); a LOD
  calculated where the paper publishes one; de novo recorded inconsistently;
  segregations counted from the drawing (section 8).
- **Rescore against a corrected key** before treating these numbers as a
  benchmark, or a real improvement can show as no change.
- **Scorer blind spots:** age units were never compared (the weeks errors in
  section 4 went unscored), and one assay named two ways counts as a miss.

## 11. Harmonization: a rejected description with a valid one nearby (Agreed)

**Generalized (see "The general rule" below).** This section began as one
case, an intronic position one base off an exon boundary. The rule should
not be that narrow: the boundary is one kind of evidence for one kind of
rejection.

**Case.** MASP1 c.891+1G>T (sensitivity set, two probands, four mismatch
rows). It is one variant, not two as first noted. Checked 8 December 2026:
- VariantValidator rejects it on NM_139125.3 and .4: "Position c.891+1 does
  not correspond with an exon boundary". Exon 6 ends at c.892.
- c.892+1G>T maps cleanly to chr3:187253167 C>A (GRCh38), no warnings, with
  the reference base the paper states (G on the transcript; the gene is on
  the reverse strand).
- The paper calls it a splice donor site in intron 6, as read during
  adjudication; not re-verified, dev-caa was unreachable.
- ClinVar has no record under either spelling, so the existing fallback
  cannot rescue it.
- Last harmonized 9 November, before warnings reached the agent. A re-run
  would now explain the failure but still return nothing: the 7 December
  intron fix covers a variant named by its intron ("IVS6+1"), not one named
  by a c. position.

**Decision.** Allow inference to a nearby base, with the boundary check done
deterministically and not left to the model.

**How (feasible with what exists).** `intron_boundaries` in
`lib/agents/variant_harmonization_agent.py` already reads the transcript's
exon structure from VariantValidator. Add a deterministic tool, called only
after an exon-boundary error on an intronic description (c.N+k or c.N-k):
1. List the transcript's exon boundaries within a small distance of N
   (start with 1 base; 2 is the open question).
2. For "+k" consider only exon ends, for "-k" only exon starts.
3. Rebuild the description from each candidate boundary and validate it with
   VariantValidator; drop any whose reference base is not the paper's.
4. Return the candidates with their intron numbers, so the agent only has to
   compare them with what the paper says.

**Agent rule.** Accept a candidate only when exactly one survives, and say
the correction in the basis ("c.891+1 is not at a boundary; exon 6 of
NM_139125.4 ends at c.892"). Confidence medium at most, inferred flag
raised. When the paper also names the intron, exon or splice-site type, it
must agree. More than one survivor, or none: behave as now.

**Why the paper's own statement still matters.** For a donor +1 the
reference is nearly always G, so the base alone is weak evidence; the
existing prompt notes one stated base fits a wrong boundary one time in
four. Exactly one boundary within one base is the main safeguard.

### The general rule

**When.** VariantValidator rejects the paper's description on the chosen
transcript, for any of its reasons, and the existing fallbacks (another
transcript, ClinVar, dbSNP) return nothing.

**Then.** Search a small window around the stated position for a
description the transcript accepts, and keep it only if code can confirm it
against what the paper states. What counts as confirmation depends on what
the paper gives:

| Rejection | What can confirm a nearby position | Strength |
|---|---|---|
| Intronic offset not at an exon boundary (this case) | Exactly one boundary within the window; the intron, exon or splice-site type the paper names | Medium |
| Reference base does not match, protein change stated | The predicted protein change is the paper's | Strong. Already done for exonic changes by the numbering window (State 0); extend the same idea to other rejections |
| Reference base does not match, a deletion or duplication naming its bases | The stated bases occur at exactly one place in the window | Medium to strong, by length |
| Reference base does not match, single base, no protein change | Nothing beyond one base, which fits by chance one time in four | Weak: named in a flag, never written |
| Position past the end of the transcript, or in the wrong region (UTR for a coding change) | Usually another transcript or numbering scheme, not a nearby base | Leave to the transcript search |

**Shape.** One deterministic tool, `nearby_valid_descriptions(transcript,
description, window)`, returning every description in the window the
transcript accepts, each with its predicted protein, its exon or intron and
its distance from the stated position. The agent compares those with the
paper; acceptance follows section 12C: every applicable check passes, at
least two applied, exactly one candidate survives. Otherwise the candidate
is named in a flag and nothing is written.

**Window.** Start at one base for intronic offsets. For a stated protein
change or a multi-base deletion the confirmation is strong enough to allow
a wider window (the numbering window is already three positions).

**Not a licence to shift.** A correction is stated in the basis with the
warning that prompted it, flagged inferred, and never applied to a
description VariantValidator accepts as written.

**Before building.** Search the stored harmonization notes across all papers
on dev-caa for exon-boundary rejections, to see how many other variants this
would touch and whether any would be corrected wrongly.

## 12. Design direction: propose, verify, suggest (Plan)

**Why.** The pipeline has been explicit and narrow: each agent does only
what its rules name, and leaves a field empty or a variant unresolved when
the paper does not say it in so many words. This review found the cost. The
agent often had the answer and no permitted way to give it: a second
spelling of an identifier, an onset age named in its own basis, a position
one base from an exon boundary. Sections 1, 2, 5 and 11 are instances.

**Principle.** Let the agent propose freely. Put the strictness in what
checks the proposal and in how it reaches the curator, not in what the agent
may consider.

Four pieces. A to C are each useful alone; D pairs with C.

### Prerequisite: a standing evaluation

Without a way to measure, tight rules were the only protection against
regressions. Before A to C: the scorer and a corrected answer key in the
repo, run on a fixed set of papers before and after a change (section 10).

### A. Fill the value; do not park it in the basis

**Revised 8 December.** The first draft of this piece added a separate
"suggestion" state with its own accept and reject. That is redundant: every
value the tool extracts is already a suggestion. Nothing is final until a
curator confirms it. The problem is narrower. The tool finds a value and
writes it into the basis text of an empty field, where it is neither
suggested nor reviewable.

**Rule.** When an agent's basis would name a specific value for this row,
that value goes in the field, with an inferred flag saying what it rests on.
The basis explains a value; it is not a place to leave one.

**Steps.**
1. One shared rule in the extraction spec every agent reads
   (`CORE_EXTRACTION_SPEC`), not one rule per field: if you can name the
   value, fill it and flag it as inferred; leave a field empty only when
   you cannot name a value for this row. The per-field notes of section 2
   become examples under it, not separate rules.
2. Remove or soften the prompt lines that forbid a stated inference
   outright (sex from sex-specific clinical facts; variant origin "Unknown
   when parents were not tested"; onset only when the word is used). List
   them first; each was written for a reason, and docs/pipeline.md records
   some.
3. Keep the one hard limit: no value the paper does not tie to this row
   (ages "3, 9 and 13" for three unnamed children, a family-wide range).
4. When there are two candidates, the better one goes in the field and the
   flag names the other.
5. Make an inferred value look different from a stated one wherever
   curators read it (the tables and both review dialogs), and make clearing
   a single field as quick as accepting it. Today reject in the occurrence
   review deletes the whole occurrence.

**What this leaves out, and why.**
- No new flag columns, endpoints or accept flow.
- Variant identity is the exception to "fill it": a coordinate is written
  only when code has verified it (C). An unverified candidate is named in
  the flag, because a wrong coordinate pulls in another variant's
  frequency, ClinVar record and scores.

**Two things to keep in view.**
- Inferred values feed the computed steps (segregation counts, LOD,
  points) before anyone reviews them. They are flagged and provisional like
  everything else, but a curator reading a score should be able to see that
  it rests on an inferred input.
- Confirmation is only recorded for occurrences and HPO terms. Ages, sex
  and the other individual fields have no sign-off stamp, so "everything
  must be confirmed" is true as practice but not enforced there. More
  inferred values in those fields raises the question of whether the
  individual needs a stamp too.

### B. Reconciliation: one pass over the finished extraction

**What.** Extraction Verification runs last, reads the extracted values
with their basis and the cited blocks, and raises `inconsistent` flags
(`lib/tasks/extraction_verification.py`). Extend it to find gaps as well as
contradictions. It is the safety net for A: what the extraction steps still
leave in the basis, this pass moves into the field, flagged.

**Three sub-passes, cheapest first.**
1. *Empty field, basis names a value.* Input the step already builds: each
   empty field with its basis. No paper needed. Output: the value written
   to the field with an inferred flag and the passage. Its count per paper
   is also the measure of how well rule A is being followed.
2. *Deterministic checks.* Code, not a model: a homozygous variant with
   origin Unknown or De novo; onset after diagnosis; death before report; an
   age unit implausible for the person described; a segregation count above
   the family's genotyped members. Each raises a flag, and writes the
   value where the fix is determined (homozygous: not de novo).
3. *One step found it, another did not use it.* The figure description
   holds a pedigree legend the phenotype step ignored (section 6);
   extraction's notes hold an identifier harmonization never saw (section
   5). Input: the upstream basis beside the downstream row. Output: a
   flagged value, or a queued re-run of the downstream step with the fact
   as its note.

**Guards.**
- The hard limit of A applies: no value the paper does not tie to one
  person.
- A cap per paper and per field, so a noisy paper cannot bury the review in
  flags.
- It never overwrites a value a step filled or a curator edited.

**Measure.** On the validation papers: how many values it fills, how many
match the corrected key, how many a curator would have to clear.

### C. Propose and verify in harmonization

**What.** Harmonization is a fixed sequence of states with call limits
("clinvar_lookup EXACTLY ONCE", "dbsnp_lookup EXACTLY ONCE"). When the
sequence runs out it returns nothing, even if the agent can see what went
wrong. Add a way out that is checked by code.

**Steps.**
1. A deterministic tool, `verify_candidate`: the agent gives a candidate
   (an HGVS description, a coordinate or an identifier) and the facts the
   paper states about the variant. The tool resolves the candidate and
   reports each check as pass, fail or not applicable:
   - reference and alternate bases match the paper's;
   - the position is in the target gene, or at the distance the paper states;
   - the predicted protein change is the paper's;
   - the intron, exon or splice-site type is the paper's
     (`intron_boundaries` already reads the exon structure).
2. A new last state before finalization, entered only when the existing
   states return nothing: the agent may propose a small number of
   candidates, each with the sentence or figure in the paper that motivates
   it. Candidates come from the paper or from a named, limited kind of
   correction (another printed spelling; the nearest exon boundary within
   one base), never from free guessing.
3. Acceptance is the tool's verdict, not the agent's: every applicable
   check passes, at least two independent checks applied, and exactly one
   candidate survives. The result is stored with an inferred flag, medium
   confidence at most, and the correction stated in the basis.
4. A candidate that passes only one check is not written. It is named in
   an unresolved flag on the variant, with the check it passed.
5. Replace "exactly once" with a budget of lookups per variant, so trying a
   second spelling is allowed.
6. Sections 5 (part 2) and 11 become the first two candidate kinds, not
   separate mechanisms.

**Measure.** The two known cases (BUB1B, MASP1) resolve to the curators'
coordinates; no variant that harmonizes today changes; and a search of the
stored harmonization notes across all papers shows what else would be
touched.

### D. Hand a step the evidence behind its input

**What.** Some steps are handed bare values with nothing of how they were
found, so they cannot use judgement about context or typos.

**Where this is true (read from `lib/tasks/handlers.py`).**
- *Harmonization* is the clear case. It gets the variant's plain fields as
  JSON and no paper: not the basis, not the citations, not the passage. The
  extraction note that would have resolved BUB1B ("figures and the
  supplement print it as ss804270619") was one column away and never sent.
- *Annotation* is lookups only and needs nothing more.
- Every other agent step is given the paper's text. For those the limit is
  the rule, not the view: segregation has the paper but counts from the
  genotype fields by design, so the aggregate statements of section 8 are a
  rule decision and not a visibility gap.

**Steps.**
1. Harmonization input carries the evidence blocks of the variant it is
   resolving: for each field its basis and its citations with the text of
   the cited blocks (`paper_block_texts`), the same shape Extraction
   Verification already receives. A few hundred tokens per variant, not the
   paper.
2. A `read_block(anchor)` tool for harmonization, so it can look at the
   table row, caption or neighbouring block a citation points into without
   being handed the whole paper.
3. Prompt: the evidence is context for choosing and checking candidates
   (C); it is never itself a source of coordinates or identifiers the paper
   does not print.
4. Audit the other steps for the weaker form of the same gap: a step that
   has the paper but not the upstream step's basis for the row it is working
   on (the occurrence step and extraction's notes on a variant; the
   phenotype step and the figure descriptions). Not done yet; this list is
   from reading the handlers' inputs, not from tracing each prompt.

**Effect on section 5.** With step 1, harmonization would see the second
spelling of the BUB1B identifier without the new `other_identifiers` field
and its migration. Try D first; keep the structured field as the fallback
if a note in free text proves too easy to overlook. Either way it needs C's
lookup budget and verification to act on it.

**Cost.** Tokens, and somewhat less predictable runs. D1 is small; do it
with C, since each is of little use without the other.

### Order and size

| Step | Depends on | Size |
|---|---|---|
| Evaluation in the repo, corrected key | nothing | Medium, mostly existing scripts |
| A. Fill, do not park | nothing | Small: prompt rules, plus the UI mark for inferred values |
| B1. Empty field, basis names a value | nothing | Small |
| B2. Deterministic checks | nothing | Small |
| C. Propose and verify | nothing | Medium |
| D. Evidence handed to harmonization | nothing; pairs with C | Small |
| B3. Cross-step gaps | re-run plumbing | Larger, do last |

### Risks

- **Flag fatigue.** More inferred values means more flags. If curators stop
  reading them, an inference passes as a stated fact. The visible mark on
  inferred values and the caps in B are the mitigation; watch how often
  inferred values are cleared.
- **Predictability.** A candidate step is harder to debug than a state
  machine. The stored basis has to say which candidate, which checks, and
  which passage.
- **Over-filling.** A general "fill it" rule is broader than the per-field
  rules it replaces. The hard limit in A and the before-and-after
  evaluation are what keep it honest.

### Not checked

Whether the tables and review dialogs can already mark a field as
inferred, which prompt lines forbid inference today, and what Extraction
Verification's input costs in tokens once empty fields are added (B1).

## Decided against

- **Segregation with no stated mode.** TUBB1 F24 (two affected heterozygous
  carriers, neither the links nor the paper give a mode) stays unscored for a
  curator to set. Inferring the mode from zygosity was drafted and dropped:
  it changes the LOD to 0.3 but not the points, and would score a recessive
  family with one variant found as dominant.
- **Tested-negative siblings** left out of a recessive LOD: accepted earlier
  as conservative.

## Housekeeping, no code

Six families on dev-caa were last scored before PR #570 (papers 41, 72, 83,
186, 153, 197). All are single-carrier families, so a re-run updates the
stored reason, not the score.
