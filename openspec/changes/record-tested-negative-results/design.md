# Design

## Context

- **Occurrences are carriers only.** `patient_variant_occurrences` has no negative zygosity (`Zygosity` is Homozygous, Hemizygous, Heterozygous or Unknown). The occurrence prompt says "Negative genotypes … should not be linked". Each Individual Variant Occurrences run deletes all of the paper's occurrences and inserts the new run's.
- **Genotypes are worked out at scoring time.** `segregation_genotype` (`lib/tasks/handlers.py`) derives three genotypes from the links: tested carrier, untested carrier and no result. `handle_segregation_analysis_computed` passes them to the scoring agent. The agent counts members itself, using tools for the arithmetic.
- **Non-segregation comes from the evidence agent alone.** It is a single boolean (`has_unexplainable_non_segregations`) set by Segregation Evidence Extraction from its own reading of the paper, and the scoring step cannot check it.
- **Ordering:** Segregation Evidence Extraction runs after both Individual Variant Occurrences and the last Individual Demographics run (a fan-in in `enqueue_successors`). Any data the occurrence step records is therefore in place before either segregation step runs.
- **Paper state:** snapshots (`lib/misc/snapshots.py`) list each paper table explicitly. Deletions go through `record_deletion`.

## Goals / Non-Goals

**Goals:**
- Tested-negative results are stored and cited like other extracted values, and curators can correct them.
- Segregation scoring uses them through the existing genotype input, so the scoring agent's counting rules change in only one place.

**Non-Goals:**
- Negative results for genes or variants the paper does not extract, such as "no other pathogenic variants on the panel".
- Showing negatives in the occurrence review, sign-off or the curation export.
- Summing LODs across families, which is still out of scope.
- Changes to Dominant or X-linked counting.

## Decisions

### 1. A separate table, not a negative occurrence
`variant_test_results` holds:
- `id`, `paper_id`
- `patient_id` and `variant_id`, both foreign keys with ON DELETE CASCADE
- `result`: an enum with one member for now, `NEGATIVE`, stored by name
- `testing_methods`: a JSON list of `TestingMethod`
- `evidence`: an evidence block with value, basis and citations
- `source`: agent or curator
- `created_by_user_id` and timestamps

It also has a unique constraint on (`patient_id`, `variant_id`).

- **Why not a `Zygosity.absent` value on occurrences?** Every occurrence consumer would need a filter: the review and its sign-off counts, compound-het pairing, occurrence MONDO linking, the curation export and extraction verification. Missing any one of them silently treats a non-carrier as a carrier. A separate table fails safe: code that doesn't know about it ignores it.
- **Why the `result` enum, with one member?** It leaves room for a later "tested, inconclusive" without another table. It costs one column.
- **Migration risk is low.** This is a plain `CREATE TABLE`, with no `batch_alter_table` rebuild. It follows the CLAUDE.md migration rules and `test_migration_safety.py` covers it.

### 2. Scope: every variant extracted from the paper
The occurrence agent records negatives for any variant row in the paper, not only the family's segregating variants. Scoring filters to the segregating variants when it reads them, as it already does for links.

Rejected alternative: segregating variants only. That would mean the agent applying the proband rule while extracting, which is logic that belongs to scoring, and it would drop negatives a curator may still want to see.

### 3. The agent emits a list beside its links
`IndividualVariantOccurrenceOutput` gains `tested_negative: list[TestedNegativeResult]`. Each entry has the patient id, variant id, testing methods, and an evidence block with citations. The prompt rule "should not be linked" stays, and is followed by "record it under tested_negative instead", with its own examples for a pedigree, a table and text.

Rejected alternatives:
- **A per-member field:** members aren't the unit of the output; links are.
- **A separate agent or task:** a second read of the paper, at extra cost, for information the occurrence agent already reads.

The output's citations go through the existing `citation_check`.

### 4. Conflicts are resolved in the handler
When a run returns a link and a negative for the same individual and variant, the handler keeps the link, drops the negative, and raises a `conflict` flag scoped to that individual (source `INDIVIDUAL_VARIANT_OCCURRENCES`). The same check guards the curator API, which returns a 409.

### 5. Re-runs replace everything, as for links
The handler deletes all of the paper's `variant_test_results` with its occurrences, inside the same transaction. Keeping curator rows across re-runs would make negatives behave differently from links, and the pre-run snapshot is already the undo for both.

### 6. Scoring: a fourth genotype, and a checkable non-segregation
- **`segregation_genotype`** reads the paper's negatives and returns `tested non-carrier` for a member who has one. A link still wins, which matches decision 4.
- **The scoring prompt** gains the fourth genotype, plus the recessive unaffected rule in the segregation-scoring spec.
- **Segregation Evidence Extraction** is given each affected tested non-carrier in its input.
  - It returns a new field, `explained_non_carriers`: the member identifiers the paper explains away, each with a basis and citation.
  - It keeps returning `has_unexplainable_non_segregations` for negatives the paper reports that weren't extracted.
  - The new field is stored on `segregation_evidence` as an in-place `ADD COLUMN` (JSON, default `[]`).
- **The scoring handler** decides non-segregation in code: it is the evidence boolean, OR any affected tested non-carrier of a segregating variant who isn't in `explained_non_carriers`. That value is what the scoring agent gets. A miscount by the model can't hide a recorded negative result, and the evidence agent stays the judge of whether a case is explained.

Rejected alternative: letting the scoring agent compare genotypes with affected status itself. That is a deterministic fact; computing it in code makes it testable and removes one decision from the model.

### 7. API and UI
- **Routes**, following the Individual naming: `GET`, `POST` and `DELETE /papers/{paper_id}/individuals/{patient_id}/test-results[/{id}]`. `POST` and `DELETE` take the human-edit note like other curator edits.
- **`PatientDetailPanel.tsx`** gains a "Tested negative" section listing variant, methods and citation (with View in PDF), plus add and remove controls built on the existing editable-row pattern.

### 8. Paper state
- `variant_test_results` is added to the snapshot table list, after `patient_variant_occurrences`.
- Deletes go through `record_deletion`, so the deletion log and paper reset cover it.
- No sign-off stamp: negatives are not reviewed rows.

## Risks / Trade-offs

- **The model reads absence as a negative.** → The spec requires a cited report of the result. The prompt gives counter-examples (untested relatives, screened-negative genes). The validation set will show the false-positive rate.
- **More families fail their minimums.** Recorded affected non-carriers now fail a family when the evidence agent missed them. → This is the intended SOP behaviour, but scores on re-run papers can drop. The PR and the re-run note will call it out.
- **Recessive LODs rise.** → Also intended. Already-scored families keep their stored values until they are re-scored.
- **Curator-added negatives are lost on a re-run.** → Same as links today. The snapshot taken before the re-run restores them.
- **The occurrence prompt gets longer.** → One new section, placed after the existing genotype rules, so the shared prompt-cache prefix (paper block, then instructions) is unchanged.

## Migration Plan

1. **One migration:** create `variant_test_results`, and add `segregation_evidence.explained_non_carriers` (JSON, server default `'[]'`). Both are in place, with no rebuild. Downgrade drops both.
2. **Deploy.** Existing papers have no negatives, so scoring behaves exactly as today until a paper is re-run.
3. **Backfill** by re-running Individual Variant Occurrences on the papers that matter, which cascades to segregation. For the validation set, this rides on its full re-run from Paper Classifier.
4. **Rollback:** revert the code and downgrade. The migration removes only the new table and column.

## Open Questions

- **Timing against the validation-set re-run.** Re-run the 53 `ValidationSet` papers now and again after this lands, or once after it lands. This changes when the validation numbers are produced, not the specs or tasks.
- **Panel layout.** Whether the "Tested negative" section sits under the individual's variants or in its own collapsible group. Settle this during implementation.
