# CAA validation: suggested changes

From the mismatch review of the two validation sets (six sensitivity papers,
54 single-proband papers) against dev-caa, 8 December 2026. The reports and
workbooks it draws on are not in the repository. Nothing here is implemented.

Status: **Agreed** = decided. **Proposed** = recommended, not decided.
**Trace** = no root cause yet.

## Direction

The pipeline has been explicit and narrow: an agent does only what its rules
name, and leaves a field empty or a variant unresolved when the paper does
not say it in so many words. The review found the cost: the agent often had
the answer and no permitted way to give it.

Every extracted value is already a suggestion until a curator confirms it.
So:

1. **Fill the value, flagged.** A value the agent can name goes in the
   field with an inferred flag, not in the basis text of an empty field.
2. **Propose, then verify in code.** The agent may hypothesise (a typo, a
   position one base off); a deterministic check decides.
3. **The harmonized variant is the exception.** This applies to
   harmonization's output only: the normalized coordinate, CAID and rsID
   are written only when code has verified them, because annotation is
   keyed on them and a wrong one pulls in another variant's data. The
   extracted variant fields follow rule 1 like any other value.
4. **The tool follows the curators' conventions.** Where the tool and the
   curators record the same fact differently, the convention is confirmed
   with the curators and then implemented in the tool (§8). A curator
   error, or a convention that contradicts the SOP, is raised with them
   instead.

## Order of work

| # | Change | Status | Size |
|---|---|---|---|
| 1 | SpliceAI for indels (§3) | Proposed | Small |
| 2 | Fill the value, flagged; includes de novo (§1) | De novo agreed, rest proposed | Small, per field |
| 3 | Harmonization: evidence in, verified candidates out (§2) | Agreed | Medium |
| 4 | Reconciliation pass in Extraction Verification (§1) | Proposed | Small to medium |
| 5 | Testing methods: mapping steps (§5) | Proposed, check first | Small |
| 6 | Obligate carrier females, X-linked (§6) | Proposed, check first | Small |
| 7 | Weeks and gestational ages (§4) | Proposed | Migration |
| 8 | Missing REVEL and AlphaMissense (§7) | Trace | ? |
| 9 | Pedigree-symbol phenotypes, small one-offs (§7) | Low priority | Small |
| 10 | Align with curator conventions: PCR, SpliceAI window (§8) | Agreed in principle; confirm each with curators | Small to medium |

A standing evaluation (§9) is deferred, so each change is checked by
re-running the papers its rows came from and reading the result. Items 2, 5
and the de novo rule edit one prompt (occurrences) and should ship and be tested
together; re-running occurrences drops curator sign-off on those papers.

**Open decisions**
- A stated segregation count ("all seven affected relatives tested"):
  accept with a flag, or keep requiring named individuals (§6).
- Whether individuals need a sign-off stamp once more of their fields are
  inferred (§1).

## 1. Fill the value, flagged (Proposed; de novo part Agreed)

**Problem.** The tool leaves a field empty when the paper does not state the
value in so many words, though its own basis names it.

| Field | Left empty | Basis names a candidate | Example from the stored basis |
|---|---|---|---|
| Age at onset | 1,843 of 1,927 | ~237 | FANCM Case 12 (curator 26): "NMSC began from age 26 ... but the onset of the syndrome is not defined." |
| Age at death | 1,875 | ~180 | "The implied age would be about 56-57." Most are a fair "deceased, no age". |
| Age at report / diagnosis | 1,598 / 1,807 | ~74 / ~65 | "Muscle biopsy at about 1 year, but not called a diagnosis age." |
| Variant c. change | 89 of 399 | ~44 | "'235G>A' without a 'c.' prefix, so it is not written as hgvs_c." |
| Variant origin | 638 of 929 | ~17 | "Mother is wild-type, so the paternal origin is only implied." |
| Sex | 131 | ~12 | "Menorrhagia ... would imply female, but the rules do not allow inferring sex from symptoms." |

Counts are a keyword match over the 54 single-proband papers: upper bounds,
with many fair refusals among them. Country of origin is left out; its
refusals are mostly right.

**Change.**
1. One shared rule in `CORE_EXTRACTION_SPEC`: if you can name the value for
   this row, fill it and flag it inferred; leave a field empty only when you
   cannot. With two candidates, the better one is filled and the flag names
   the other.
2. Soften the prompt lines that forbid a stated inference outright. List
   them first; `docs/pipeline.md` records why some exist.
3. Mark inferred values visibly in the tables and both review dialogs, and
   make clearing one field as quick as accepting it.

**Per field**, as examples under the rule: onset is the age of the earliest
reported feature; death is an age plus a stated interval; sex from
sex-specific clinical facts; a bare coding change written as c.

**De novo (Agreed).** Curators answer "is it de novo?"; the tool answers
"which parent?" and says Unknown when parents were untested. In 14
single-proband rows (plus three CLCN5 rows) the curator says not de novo and
the tool says Unknown; the tool missed no actual de novo variant. Record
`Inherited (parent not stated)`, flagged, when:
- a relative who shares an ancestor carries the variant (MYH6, DSPP, NEFL,
  FLT4, NYX, IFT140);
- the individual is homozygous, with or without consanguinity (FGF3,
  LARGE1, HPCA, DGKE, CA2).

Three more rows are stated evidence the tool missed (ALX3, ANO10, OPTN).
Check that this value reads as "not de novo" everywhere downstream.

**Limits.**
- Never fill a value the paper does not tie to this row (ages "3, 9 and 13"
  for three unnamed children; a family-wide onset range).
- Inheritance mechanism is not included (see Decided against).
- Extracted variant fields are included: a c. change read from a bare
  "235G>A" or a build named in the methods goes in its field, flagged. A
  second printed spelling of an identifier has no field today and gets one
  (`other_identifiers`, §2). Only harmonization's output
  waits for a code check (§2). Because harmonization resolves an extracted
  identifier or coordinate directly, it must be told which of its inputs
  are inferred; passing it the evidence blocks (§2, step 1) does that.

**Reconciliation pass.** Extraction Verification runs last and already
reads every value with its basis. Extend it as the safety net:
1. An empty field whose basis names a value: write it, flagged. The count
   per paper measures how well the rule is followed.
2. Checks in code: homozygous with origin Unknown or De novo; onset after
   diagnosis; death before report; an age unit implausible for the person;
   a segregation count above the genotyped members.
3. Later: what one step found and another did not use (a pedigree legend,
   a second identifier spelling).

It never overwrites a filled or curator-edited value, and is capped per
paper and field.

**Rollout.** One field at a time, onset age first, reading every newly
filled value. The curators' inferences are not always right: for COL5A1 the
sheet enters age 1 as a diagnosis age where the paper describes onset.

**Keep in view.** Inferred values feed LOD and points before review.
Sign-off is recorded only for occurrences and HPO terms, not for an
individual's ages or sex.

## 2. Harmonization: evidence in, verified candidates out (Agreed)

**Problem.** Harmonization gets the variant's plain fields as JSON: no
paper, no basis, no citations. It runs a fixed sequence of states with call
limits ("dbsnp_lookup EXACTLY ONCE") and returns nothing when they run out,
even when the cause is visible.

**Two cases.**
- **MASP1 c.891+1G>T** (two probands, four rows). VariantValidator rejects
  it: exon 6 ends at c.892. c.892+1G>T maps to chr3:187253167 C>A (GRCh38)
  with the paper's reference base, and the paper calls it a splice donor
  site in intron 6. ClinVar has neither spelling, so a re-run alone will
  not fix it.
- **BUB1B ss802470619.** dbSNP does not know it. The figures print
  ss804270619, which is rs576524605, chr15:40117088 G>A, the curators'
  coordinate; it matches the paper's alleles and its "44 kb upstream" (43.9
  kb). Extraction noted the second spelling in a basis harmonization never
  sees.

**Change.**
1. **Evidence in.** The input carries the variant's evidence blocks: each
   field's basis and citations with the cited text, as Extraction
   Verification already receives. Add `read_block(anchor)` for the table
   row or caption a citation points into.
2. **Candidates.** A last state, entered only when the others return
   nothing. The agent may propose a few candidates of named kinds, each
   with the passage that motivates it:
   - another spelling the paper prints;
   - a nearby position the transcript accepts (table below).
   Never a free guess.
3. **Verified in code.** `verify_candidate` checks a candidate against what
   the paper states: bases; target gene or stated distance; predicted
   protein; intron, exon or splice-site type (`intron_boundaries` has the
   exon structure). Written only when every applicable check passes, at
   least two applied, and exactly one candidate survives; flagged inferred,
   confidence medium at most, correction stated in the basis.
4. A candidate that passes one check is named in a flag, not written.
5. Lookup limits become a budget per variant.

**Nearby positions, by kind of rejection.**

| Rejection | What confirms a nearby position | Strength |
|---|---|---|
| Intronic offset not at an exon boundary (MASP1) | One boundary in the window; the intron or splice site the paper names | Medium |
| Reference mismatch, protein change stated | Predicted protein is the paper's (already done for exonic changes) | Strong |
| Reference mismatch, deletion or duplication naming its bases | Those bases occur at one place in the window | Medium to strong |
| Reference mismatch, single base, no protein change | One base, which fits by chance one time in four | Weak: flag only |
| Position off the transcript | Another transcript or numbering | Leave to the transcript search |

Window: one base for intronic offsets, wider where the confirmation is
strong. Never applied to a description VariantValidator accepts as written.

**Where a second spelling goes.** A new list field on the variant,
`other_identifiers`: every other form the paper prints for this variant,
exactly as printed, each with its citation. Today there is nowhere to put
one. The `variant` field holds one name, `rsid` takes only "rs" plus
digits, and a submission id such as ss802470619 lives inside the variant's
name; the second spelling ended up in a basis, which is the parking that §1
rules out. Extraction does not judge which spelling is the typo: the form
the paper uses most is the name, the rest go in the list, and harmonization
tries each.
- Model, a JSON column added with a plain `add_column` (no table rebuild),
  converter, a generic extraction prompt rule (only forms the paper prints,
  never a guessed correction), and a read-only list in the Variant panel.
- Harmonization receives it with no further work: its input is built from
  the variant model's fields.

**Before building.** Search stored harmonization notes on dev-caa for
rejections, to see what else this touches. The table's rows beyond MASP1
are reasoned, not observed.

## 3. SpliceAI for indels (Proposed)

The tool keeps VEP's precomputed score and asks the SpliceAI Lookup only
when VEP returns none (`vep_lookup`). For four deletions the stored score
is about 0 where the Lookup, at the same 50 bp window, gives AIFM1 0.99,
CANT1 0.36, DNAAF6 0.24, DGKE 0.14; three cross 0.2.

- First check whether VEP returns a true zero or the parser misreads it.
- Then: Lookup for insertions and deletions, VEP for single-base changes.
- Window: curators use 500 bp, the tool 50. Under the conventions rule (§8)
  the tool moves to 500 once the curators confirm it. That clears 12 rows,
  none crossing 0.2, and needs the Lookup for every variant: self-host
  `weisburd/spliceai-38` or accept the public rate limit.

## 4. Weeks and gestational ages (Proposed; gestational part Agreed)

`AgeUnit` is Years, Months, Days, and the prompt says to match the unit in
the text. Two separate problems came out of it; neither was scored.

**Gestational age (Agreed): never filled into an age field.** A gestational
age counts weeks of pregnancy from before birth. The age fields (report,
onset, diagnosis, death) count from birth, so it is not a value for any of
them. HYLS1 Fetus 2, "15 weeks' gestation", was stored as report age 15
Years.
- Prompt rule in the demographics step: a gestational age ("15 WG",
  "terminated at 20 weeks", "detected at 22 weeks' gestation", "born at 34
  weeks") is never written to an age field, in any unit.
- The age fields stay empty for it, and the onset category says Antenatal,
  which the prompt already supports.
- This is not an exception to the fill rule of §1: that rule fills a value
  the agent can name *for the field*. A gestational age is not an age at
  onset, diagnosis, report or death. It stays in the basis.
- No gestational-age field is added.

**Weeks (Proposed).** "11 weeks old" is an ordinary postnatal age. PIGA
IV-2 "11 weeks" and IV-4 "10 weeks" were stored as 11 and 10 Months. Add
`Weeks` to the enum: a migration, and a weeks case wherever an age becomes
an onset category.

## 5. Testing methods (Proposed, check first)

The field is how this individual's DNA was tested, finding as well as
confirming, up to two methods; the prompt already allows mapping steps.
Agreement on 52 rows: curator's first method among the tool's 20, any
method 37, same set 12.

- **Mapping steps matter**: linkage and homozygosity mapping put a family
  on the higher points row. The tool lacks linkage in MYH6, FLT4, ALX3 and
  COL5A1, homozygosity mapping in OPTN, SNP arrays in DNAAF1 and AIFM1; it
  kept only the sequencing next to the variant. The curator is wrong in two
  linkage rows (TERC), and the tool has linkage the curator lacks in two.
- **Change:** mapping in this individual's family is one of the two
  methods, ahead of a confirmation step. First find out why the existing
  wording is not followed, and whether any family's points change.
- **PCR:** about 10 rows are curators writing PCR for amplify-then-sequence,
  which the tool's prompt folds into sequencing. Under the conventions rule
  (§8) the tool lists PCR as the curators do, once they confirm that is the
  intent. No effect on points.
- Score this field as set overlap, not "first method".

## 6. Segregation counts in large pedigrees (Open)

The SOP counts a segregation only for a known genotype: affected tested
carriers, plus obligate carriers (`docs/segregation.md`). The tool follows
that.

- **CLCN5** (about 10 rows): curators counted affected symbols in the
  drawing, and their LOD is 0.3 x the affected count including the proband.
  Gel lanes are unlabelled in two of three families. Mostly a curator
  convention.
- **COL5A1:** curators used stated totals; the seven relatives are never
  listed, so the tool has no one to count.

**Tool gaps.** Obligate carrier females are left out in X-linked families
(one family counted as its five affected males): find out whether the miss
is in extraction or counting. A stated count has nowhere to go (decision).

About five CLCN5 verdicts in the sensitivity PDF are marked CAA bug on the
figure count alone; Both or Neither would be fairer.

## 7. Trace, low priority and one-offs

- **REVEL missing** (Trace): PPARG, LZTR1, UROD, MGP; dbNSFP has the score.
  **AlphaMissense missing** for one MASP1 variant. Possibly one cause.
- **Pedigree-symbol phenotypes** (Low): the HPO prompt excludes the
  pedigree figure. Six of 196 papers have a legend mapping symbols to
  findings (CLCN5, SAMD9L, LIPE, MSH2, EDARADD 2021, B2M); only CLCN5 has
  no other source, and its legend is garbled. Allow a finding when the
  legend names it, marked uncertain. Risk: the vision model's reading of
  fills.
- **Two-part HPO phrases:** the tool linked one half (RBM10).
- **Variant type:** IFT140 deletion across the exon-intron boundary typed
  as frameshift; VEP says splice donor.
- **Functional data:** credited from a non-variant-specific assay (AFG3L2)
  and a cited earlier study (DNASE1L3).
- **Proband labelling, CLCN5:** a family left with no proband; the
  "previously reported" rule applied to a mutation new in this paper.

## 8. Curator conventions (Agreed in principle)

**Rule.** The tool should record things the way the curators do. For each
difference below: confirm the convention with the curators, then implement
it in the tool. The table separates conventions from errors, because only
the first should be copied.

**Conventions: align the tool**

| Field | Curators | Tool today | Change |
|---|---|---|---|
| Testing method | PCR listed when a region is amplified and then sequenced (about 10 rows) | PCR only when the product itself reads the result | List PCR as curators do (§5) |
| Testing method | The mapping step that found the locus is recorded | Often only the sequencing | Mapping is one of the two methods (§5) |
| SpliceAI | 500 bp window | 50 bp | Move to 500 (§3) |
| De novo | "No" for a homozygous variant or one shared with relatives | Unknown unless parents were tested | Record inherited, flagged (§1) |
| Onset age | Age of the first reported feature | Empty unless the paper says "onset" | Fill, flagged (§1) |

**To confirm before aligning** (may be a convention, may be a slip)

- Which method goes in "Testing method 1" and which in "2".
- Exon and intron numbers written against the exon count ("intron 6/11").
- Age entered as diagnosis where the paper describes onset (COL5A1).

**Not to copy: raise with the curators**

- gnomAD entered as one population's frequency, not the maximum (6 rows).
- Functional data marked No where the paper tests the variant, or Yes where
  it tested others (10 rows).
- A LOD calculated where the paper publishes one.
- Segregations counted from affected symbols in the drawing, and LOD as 0.3
  x the affected count including the proband. This contradicts the SOP's
  rule that only genotyped members count (§6), so it needs the curators'
  view before either side changes.
- De novo recorded inconsistently: Unknown where the paper names the
  carrier parent, "no" with no relative tested and no family evidence.

**How.** One short conventions list, agreed with the curators and kept in
the repo, that the prompts are written against. It would also be the basis for
a corrected answer key, if the evaluation of §9 is picked up.

## 9. A standing evaluation (Deferred)

Skipped for now (decided 8 December). Recorded for when it is picked up:

- The idea: the scorer and a corrected answer key in the repo, run on a
  fixed set of papers before and after each change.
- The scorer, exports and build scripts that produced the reports are in a
  temporary folder and may not survive; the reports themselves do.
- Until then, a change is checked on the specific papers named in its
  section, and the general fill rule of §1 goes one field at a time.
- The sheet has about as many errors as the tool: single-proband fields, 56
  curator-side to 42 tool-side. Most "tool only" HPO terms are findings the
  paper reports and the sheet did not code (291 and 125), so headline
  agreement understates the tool.
- Blind spots: age units were never compared, and one assay named two ways
  counts as a miss.

## Decided against

- **Inferring a segregation mode** when neither the links nor the paper
  give one (TUBB1 F24). It stays unscored for a curator to set: the
  inference moves the LOD to 0.3 but not the points, and would score a
  recessive family with one variant found as dominant.
- **A separate "suggestion" state** with its own accept and reject. Every
  value is already a suggestion.
- **Tested-negative siblings** left out of a recessive LOD: accepted as
  conservative.

## Weak spots in this list

- Most counts come from the single-proband set.
- §1's counts are keyword upper bounds; its adjudicated evidence is the de
  novo rows and two onset-age rows.
- §2 rests on two variants.
- Six families on dev-caa were last scored before PR #570 (papers 41, 72,
  83, 186, 153, 197); a re-run updates the stored reason, not the score.
