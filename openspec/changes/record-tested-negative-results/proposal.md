# Proposal

## Why

Occurrences record carriers only, and the occurrence agent is told to drop negative genotypes. So segregation can't tell a relative tested negative from one never tested:

- Recessive LODs leave out tested-negative unaffected siblings, so they err low.
- An affected relative tested negative (a non-segregation) is caught only if the evidence agent notices it, with nothing to check that against.

## What Changes

- Store tested-negative results (individual, variant, testing methods, citation) apart from occurrences, which keep meaning "carrier".
- Individual Variant Occurrences returns them instead of discarding them.
- Segregation scoring gains a "tested non-carrier" genotype:
  - Recessive counts tested non-carrier unaffected siblings.
  - An affected tested non-carrier is a non-segregation unless the paper explains it.
  - Dominant counting is unchanged.
- Curators view, add and remove them in the Individual panel.
- Snapshots, reset and the deletion log include them.
- Existing papers pick them up when Individual Variant Occurrences is re-run.

## Capabilities

### New Capabilities
- `genetics/variant-test-results`: recording, extracting and curating tested-negative results.
- `genetics/segregation-scoring`: member genotypes and how they count. Covers only the genotype rules; the rest of segregation scoring stays in `docs/segregation.md`.

### Modified Capabilities
<!-- None: the project has no specs yet. -->

## Impact

- **New table and models.** Also a new column on `segregation_evidence`.
- **Agents:** occurrence, segregation evidence and segregation scoring prompts and outputs.
- **Handlers:** `handle_individual_variant_occurrences`, `segregation_genotype`, `handle_segregation_analysis_computed`.
- **API and UI:** individual test-result endpoints, and `PatientDetailPanel.tsx`.
- **Supporting code and docs:** snapshots, `docs/segregation.md`, `docs/pipeline.md`, `docs/curation.md`.
- **Scores change on re-run.** Recessive LODs can rise, and some families can fail their minimum.
