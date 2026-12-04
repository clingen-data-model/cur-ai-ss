# Design

## Context

- `Zygosity` has no negative value, and each occurrence run deletes and re-inserts the paper's links.
- `segregation_genotype` derives three genotypes from links. Non-segregation is a single boolean from the evidence agent.
- Segregation steps run after occurrences (a fan-in), so the occurrence step's data is in place first.

## Goals / Non-Goals

**Goals:** cited, curator-editable negatives; scoring reads them through the existing genotype input.

**Non-Goals:** negatives for variants the paper doesn't extract; negatives in the occurrence review or export; LOD summing; changes to dominant counting.

## Decisions

1. **A separate table, `variant_test_results`.** It has `paper_id`, `patient_id`, `variant_id` (CASCADE), `result` (enum, `NEGATIVE`), `testing_methods`, `evidence`, `source` (agent or curator), and a unique (`patient_id`, `variant_id`).
   - *Rejected: a negative `Zygosity`.* Every occurrence consumer would need a filter, and a missed one treats a non-carrier as a carrier.
2. **Scope: every extracted variant.** Scoring filters to the segregating ones when it reads them.
   - *Rejected: segregating variants only.* That puts the proband rule inside extraction.
3. **Agent output: a `tested_negative` list beside `links`.** The existing citation check covers it.
   - *Rejected:* a per-member field (links are the unit), or a separate task (it would read the paper a second time).
4. **Conflicts:** the handler keeps the link, drops the negative and raises a `conflict` flag. The API returns 409.
5. **Re-runs replace negatives, as they do links.** The pre-run snapshot is the undo.
6. **Non-segregation is decided in code.** The evidence agent gets the affected tested non-carriers and returns `explained_non_carriers`, stored as a new JSON column. The scoring handler passes the evidence boolean OR any affected tested non-carrier not explained.
   - *Rejected: letting the scoring agent compare genotypes itself.* It's a deterministic fact, so code is testable and can't miscount.
7. **API:** `GET`, `POST` and `DELETE /papers/{id}/individuals/{patient_id}/test-results`, with a note on writes. **UI:** a "Tested negative" section in `PatientDetailPanel.tsx`.
8. **Snapshots and the deletion log include the table.** There's no sign-off stamp.

## Risks / Trade-offs

- **The model reads absence as a negative.** → A citation is required, the prompt gives counter-examples, and the validation set will show how often it happens.
- **Scores shift on re-run.** Recessive LODs rise and some families fail their minimum. → This is intended. Stored scores keep their values until re-scored.
- **Curator-added negatives are lost on a re-run.** → Same as links; the snapshot restores them.

## Migration Plan

- **One migration,** in place: create the table and add `segregation_evidence.explained_non_carriers` (default `'[]'`). Downgrade drops both.
- **Deploy.** Nothing changes until a paper is re-run.
- **Backfill** by re-running Individual Variant Occurrences.

## Open Questions

- Whether to re-run the validation set before this lands, after it, or both.
