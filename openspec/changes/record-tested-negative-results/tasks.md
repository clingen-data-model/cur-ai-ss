# Tasks

## 1. Data model and migration

- [ ] 1.1 Add `VariantTestResultDB` (table `variant_test_results`, per design decision 1), its `VariantTestResultResult` enum (`NEGATIVE`), and the Pydantic, response and request models in `lib/models/`, exported from `lib/models/__init__.py`. Verify that `uv run mypy lib` passes.
- [ ] 1.2 Add `explained_non_carriers` (JSON, server default `'[]'`) to `SegregationEvidenceDB` and its response model. Verify that `uv run mypy lib` passes.
- [ ] 1.3 Write one migration that creates the table and adds the column in place, declaring nothing in `deletes_rows_from`. Verify that `test/migrations/test_migration_safety.py` and `test_alembic_upgrade_head` pass. Add a `test_alembic.py` case showing an old `segregation_evidence` row reads back with `[]` and a second `upgrade head` is a no-op.
- [ ] 1.4 Add `variant_test_results` to the snapshot table list in `lib/misc/snapshots.py`, after occurrences. Verify with a snapshot round-trip test that a result is restored and that one added after the snapshot is removed.

## 2. Extraction

- [ ] 2.1 Add `tested_negative: list[TestedNegativeResult]` to `IndividualVariantOccurrenceOutput`, wrapped for the model with `model_facing_output` (the word "basis", never "reasoning"). Verify that `test_no_agent_prose_asks_for_reasoning` passes.
- [ ] 2.2 Extend the occurrence prompt: keep "should not be linked", then add "record it under tested_negative", with pedigree, table and text examples and the counter-examples from the spec (an untested relative, a gene screened negative). Keep the prompt generic, with no paper specifics. Verify with prompt tests in `test/agents/test_core_extraction_rules.py`.
- [ ] 2.3 In `handle_individual_variant_occurrences`, replace the paper's `variant_test_results` together with its occurrences. Drop any negative that conflicts with a link, raising a `conflict` flag scoped to the individual. Verify with handler tests: a re-run replaces negatives, and a conflict keeps the link and flags.
- [ ] 2.4 Document the new output and the conflict rule in `docs/pipeline.md` (Individual Variant Occurrences) and `docs/segregation.md` (where genotypes come from). Verify that the docs name the table and the rule.

## 3. Segregation scoring

- [ ] 3.1 Make `segregation_genotype` return `tested non-carrier` from the paper's negatives, with a link winning. Verify with unit tests in `test/agents/test_segregation_scoring.py` for each scenario in the segregation-scoring spec's genotype requirement.
- [ ] 3.2 Give Segregation Evidence Extraction the family's affected tested non-carriers. Have it return `explained_non_carriers` with a basis and citation per member, and store the field. Verify with prompt tests and a converter test.
- [ ] 3.3 In `handle_segregation_analysis_computed`, compute the non-segregation value passed to the agent: the evidence boolean, OR any affected tested non-carrier of a segregating variant not in `explained_non_carriers`. Verify with handler tests for the unexplained, explained and published-LOD scenarios.
- [ ] 3.4 Update the scoring prompt: the fourth genotype, recessive unaffected siblings counting tested non-carriers, and dominant counting unchanged. Verify with prompt tests, and with a recessive LOD test where a tested-negative sibling enters the 0.75 term.
- [ ] 3.5 Update `docs/segregation.md` (genotypes, recessive counting, non-segregation) and the Segregation section of `docs/pipeline.md`, including what changes for already-scored families. Verify that the docs match the spec scenarios.

## 4. API and UI

- [ ] 4.1 Add `GET`, `POST` and `DELETE /papers/{paper_id}/individuals/{patient_id}/test-results[/{id}]`. `POST` and `DELETE` take the human-edit note. `POST` returns 409 when the individual has a link to that variant, or already has a result for it. `DELETE` goes through `record_deletion`. Verify with API tests in `test/api/` for each case.
- [ ] 4.2 Regenerate the API spec and client (`./bin/generate-api-spec`, `pnpm api:generate`). Verify that `pnpm type-check` passes.
- [ ] 4.3 Add a "Tested negative" section to `PatientDetailPanel.tsx` with variant, methods, citation (View in PDF) and add/remove through the editable-row pattern, with "Individual" in all wording. Verify that `pnpm type-check` and `pnpm lint` pass, and that it works on the local dev stack: list, add with note, remove with note, and the 409 message.
- [ ] 4.4 Document the panel section and the edit rules in `docs/curation.md`. Verify that the doc describes what the panel shows.

## 5. Integration

- [ ] 5.1 On the local dev stack, run Individual Variant Occurrences and the segregation steps on a seeded family with a tested-negative unaffected sibling and an affected non-carrier. Verify that the stored results, the genotype passed to scoring, the recessive LOD and the failed minimum match the spec scenarios.
- [ ] 5.2 Run ruff, `ruff format --check`, mypy and the targeted test files from groups 1–4. Verify that all pass.

## Workflow follow-up

- Decide the timing of the validation-set re-run against this change (design: Open Questions).
- After deploy, re-run Individual Variant Occurrences on the papers to backfill (design: Migration Plan).
- Archive the change once it is merged and deployed.
