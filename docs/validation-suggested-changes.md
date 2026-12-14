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

**Reason.** The tool leaves a field empty when the paper does not state the
value in so many words, though its own basis names it. A keyword match over
the 54 single-proband papers finds about 237 such onset ages, 180 death
ages, 74 report ages, 65 diagnosis ages, 44 c. changes, 17 variant origins
and 12 sexes. These are upper bounds, with many fair refusals among them;
the adjudicated misses are two onset ages (FANCM, LZTR1).

**Solution.**
1. One shared rule in `CORE_EXTRACTION_SPEC`: if you can name the value for
   this row, fill it and flag it inferred; with two candidates, fill the
   better one and name the other in the flag.
2. Soften the prompt lines that forbid a stated inference, after listing
   them against `docs/pipeline.md`, which records why some exist.
3. Mark inferred values in the tables and both review dialogs, and make
   clearing one as quick as accepting it.
4. Never fill a value the paper does not tie to this row. Inheritance
   mechanism is excluded (see Decided against).
5. Extracted variant fields are included; only harmonization's output waits
   for a code check (§2, step 2 tells it which inputs are inferred).

Roll out one field at a time, onset age first, reading every newly filled
value. Inferred values feed LOD and points before review, and sign-off
covers only occurrences and HPO terms.

**De novo (Agreed).**

*Reason.* Curators answer "is it de novo?"; the tool answers "which
parent?" and says Unknown when the parents were untested. In 14
single-proband rows (plus three CLCN5 rows) the curator says not de novo and
the tool says Unknown. The tool missed no actual de novo variant.

*Solution.* Record `Inherited (parent not stated)`, flagged, when a relative
who shares an ancestor carries the variant (MYH6, DSPP, NEFL, FLT4, NYX,
IFT140), or when the individual is homozygous, with or without consanguinity
(FGF3, LARGE1, HPCA, DGKE, CA2). Check that this value reads as "not de
novo" everywhere downstream. Three more rows are stated evidence the tool
missed (ALX3, ANO10, OPTN); they need tracing, not this rule.

**Reconciliation pass (Proposed).**

*Reason.* Extraction Verification runs last and already reads every value
with its basis, so it can catch what the rule above misses.

*Solution.* It writes an empty field whose basis names a value, flagged, and
runs checks in code: homozygous with origin Unknown or De novo; onset after
diagnosis; death before report; an age unit implausible for the person; a
segregation count above the genotyped members. It never overwrites a filled
or curator-edited value, and is capped per paper and field.

## 2. Harmonization: evidence in, verified candidates out (Agreed)

**Reason.** Harmonization sees only the variant's plain fields, and returns
nothing when its fixed sequence of lookups runs out, even when the paper
shows the cause. MASP1 c.891+1G>T is one base off: c.892+1G>T has the
paper's reference base and is the "splice donor site in intron 6" the paper
names. BUB1B ss802470619 is a misprint of ss804270619, which the figures
print and which is the curators' coordinate.

**Solution.**
1. A new list field on the variant, `other_identifiers`, holds every other
   form the paper prints, exactly as printed and cited; harmonization tries
   each.
2. Harmonization also receives the variant's evidence blocks (basis and
   cited text): they hold the facts a candidate is checked against, and say
   which inputs are inferred (§1).
3. When everything else returns nothing, the agent may propose a few
   candidates: another printed spelling, or a nearby position the
   transcript accepts. Never a free guess.
4. Code checks each candidate against what the paper states (bases, gene or
   stated distance, predicted protein, intron or exon), and writes it only
   when at least two checks apply, all pass and exactly one candidate
   survives; it is flagged inferred. A candidate that passes one check is
   named in a flag instead.
5. Lookup limits become a budget per variant.

Before building, search dev-caa's stored harmonization notes for rejections,
to see what else this touches.

## 3. SpliceAI for indels (Proposed)

**Reason.** The tool keeps VEP's precomputed score and asks the SpliceAI
Lookup only when VEP returns none. For four deletions the stored score is
about 0 where the Lookup, at the same 50 bp window, gives AIFM1 0.99, CANT1
0.36, DNAAF6 0.24 and DGKE 0.14; three cross 0.2.

**Solution.** First check whether VEP returns a true zero or the parser
misreads it. Then use the Lookup for insertions and deletions, and VEP for
single-base changes. The window moves from 50 bp to the curators' 500 once
they confirm it (§8): that clears 12 rows, none crossing 0.2, and needs the
Lookup for every variant, self-hosted (`weisburd/spliceai-38`) or at the
public rate limit.

## 4. Weeks and gestational ages (Proposed; gestational part Agreed)

**Gestational age (Agreed): never filled into an age field.**

*Reason.* A gestational age counts weeks of pregnancy; the age fields
(report, onset, diagnosis, death) count from birth. HYLS1 Fetus 2, "15
weeks' gestation", was stored as report age 15 Years.

*Solution.* A prompt rule in the demographics step: a gestational age ("15
WG", "terminated at 20 weeks", "born at 34 weeks") is never written to an
age field, in any unit. The fields stay empty, the onset category says
Antenatal, and the age stays in the basis. This is not an exception to §1,
which fills a value the agent can name for the field. No gestational-age
field is added.

**Weeks (Proposed).**

*Reason.* "11 weeks old" is an ordinary postnatal age, and `AgeUnit` has no
weeks. PIGA IV-2 "11 weeks" and IV-4 "10 weeks" were stored as 11 and 10
Months.

*Solution.* Add `Weeks` to the enum: a migration, and a weeks case wherever
an age becomes an onset category.

## 5. Testing methods (Proposed, check first)

**Reason.** The field is how this individual's DNA was tested, up to two
methods. On 52 rows the curator's first method is among the tool's in 20,
any method matches in 37, and the sets are equal in 12. The tool drops
mapping steps, which put a family on the higher points row: linkage in
MYH6, FLT4, ALX3 and COL5A1, homozygosity mapping in OPTN, SNP arrays in
DNAAF1 and AIFM1. About 10 more rows are curators writing PCR for
amplify-then-sequence.

**Solution.** Mapping in this individual's family is one of the two
methods, ahead of a confirmation step. First find out why the existing
wording is not followed, and whether any family's points change. List PCR
as the curators do once they confirm it (§8); it has no effect on points.
Score this field as set overlap, not "first method".

## 6. Segregation counts in large pedigrees (Open)

**Reason.** The SOP counts a segregation only for a known genotype, and the
tool follows it (`docs/segregation.md`). In CLCN5 (about 10 rows) the
curators counted affected symbols in the drawing; in COL5A1 they used a
stated total for relatives the paper never lists. One real tool gap:
obligate carrier females are left out in X-linked families.

**Solution.** Find out whether the obligate-carrier miss is in extraction
or in counting, and fix it there. Decide whether a stated count ("all seven
affected relatives tested") is accepted with a flag; it has nowhere to go
today. About five CLCN5 verdicts marked CAA bug on the figure count alone
would be fairer as Both or Neither.

## 7. Trace, low priority and one-offs

- **REVEL missing** (Trace): PPARG, LZTR1, UROD, MGP, though dbNSFP has the
  score; AlphaMissense missing for one MASP1 variant. Possibly one cause.
- **Pedigree-symbol phenotypes** (Low): six of 196 papers have a legend
  mapping symbols to findings, and only CLCN5 has no other source. Allow a
  finding the legend names, marked uncertain.
- **Two-part HPO phrases:** the tool linked one half (RBM10).
- **Variant type:** IFT140 deletion across the exon-intron boundary typed
  as frameshift; VEP says splice donor.
- **Functional data:** credited from a non-variant-specific assay (AFG3L2)
  and a cited earlier study (DNASE1L3).
- **Proband labelling, CLCN5:** a family left with no proband.

## 8. Curator conventions (Agreed in principle)

**Reason.** The tool and the curators sometimes record the same fact
differently, and the review counted each as a mismatch. Some differences
are curator conventions the tool should follow; others are curator errors
it should not copy.

**Solution.** Confirm each convention with the curators, then implement it
in the tool.
- **Align:** PCR listed for amplify-then-sequence, and the mapping step
  recorded (§5); SpliceAI at 500 bp (§3); de novo "no" for a homozygous or
  shared variant, and onset as the age of the first reported feature (§1).
- **Confirm first:** which method is "Testing method 1"; exon numbers
  written against the exon count; an age entered as diagnosis where the
  paper describes onset (COL5A1).
- **Do not copy, raise with them:** gnomAD as one population's frequency;
  functional data marked against what the paper tested; a LOD calculated
  where one is published; segregations counted from drawn symbols, which
  contradicts the SOP (§6); de novo recorded inconsistently.

Keep one short conventions list in the repo, agreed with the curators, that
the prompts are written against.

## 9. A standing evaluation (Deferred)

**Reason.** There is no repeatable way to measure a change: the scorer and
exports that produced the reports were in a temporary folder, and only the
reports are kept. The sheet also has about as many errors as the tool (56
curator-side to 42 tool-side in single-proband fields), so headline
agreement understates the tool.

**Solution.** Deferred on 8 December. When picked up: the scorer and a
corrected answer key in the repo, run on a fixed set of papers before and
after each change, with age units and assay synonyms compared. Until then
each change is checked on the papers named in its section.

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
- §2 rests on two variants; its nearby-position step is reasoned beyond MASP1.
- Six families on dev-caa were last scored before PR #570 (papers 41, 72,
  83, 186, 153, 197); a re-run updates the stored reason, not the score.
