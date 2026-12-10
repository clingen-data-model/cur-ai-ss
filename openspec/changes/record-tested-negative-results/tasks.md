# Tasks

## 1. Data

- [ ] 1.1 Add `VariantTestResultDB` and its models, and add `explained_non_carriers` to segregation evidence. Verify: mypy.
- [ ] 1.2 Write the migration, in place. Verify: migration safety, `upgrade head`, and an old-row read-back test.
- [ ] 1.3 Add the table to snapshots. Verify: a snapshot round-trip test.

## 2. Extraction

- [ ] 2.1 Add a `tested_negative` list to the occurrence output, with "basis" wording, and the prompt section with its counter-examples. Verify: prompt tests, `test_no_agent_prose_asks_for_reasoning`.
- [ ] 2.2 Make the handler replace negatives with links and drop conflicts with a flag. Verify: handler tests.
- [ ] 2.3 Update the docs (`pipeline.md`, `segregation.md`). Verify: they name the table and the conflict rule.

## 3. Scoring

- [ ] 3.1 Add the "tested non-carrier" genotype to `segregation_genotype`. Verify: unit tests for each genotype scenario.
- [ ] 3.2 Give the evidence agent the affected non-carriers and have it return `explained_non_carriers`. Verify: prompt and converter tests.
- [ ] 3.3 Compute non-segregation in the scoring handler. Verify: tests for the unexplained and explained cases.
- [ ] 3.4 Update the scoring prompt (recessive siblings, dominant unchanged). Verify: prompt tests and a recessive LOD test.
- [ ] 3.5 Update `docs/segregation.md`. Verify: it matches the spec scenarios.

## 4. API and UI

- [ ] 4.1 Add the test-results endpoints: notes on writes, 409 on a conflict or a duplicate, deletes logged. Verify: API tests.
- [ ] 4.2 Regenerate the client and add the panel section. Verify: type-check, lint, and a run on the local stack.
- [ ] 4.3 Update `docs/curation.md`. Verify: it describes the panel.

## 5. Integration

- [ ] 5.1 On the local stack, seed a family with a negative sibling and an affected non-carrier, and run occurrences and segregation. Verify: the results match the spec.

## Workflow follow-up

- Decide the validation re-run timing.
- After deploy, re-run occurrences to backfill.
- Archive once merged and deployed.
