# Proposal

## Why

The pipeline records only carriers. An individual–variant occurrence means "this person carries this variant", and the occurrence agent is told to drop negative genotypes ("Negative genotypes (wild-type, homozygous reference, non-carrier) should not be linked"). As a result, segregation scoring cannot tell a relative who was tested and found not to carry the family's variant from one who was never tested. Two ClinGen SOP (v12, pp. 29–32) inputs depend on that difference:

- **Recessive LOD.** Unaffected siblings who were tested and do not share the proband's genotype belong in the 0.75 term. Tested non-carrier siblings are left out today, so recessive LODs err low (accepted for now as conservative).
- **Unexplainable non-segregation.** An affected relative tested negative fails the family. Today only the Segregation Evidence Extraction agent decides this, from its own reading of the paper. Nothing in the data lets the scoring step or a curator check that decision.

The occurrence agent already reads these results from pedigrees, tables and text, then throws them away. Recording them closes both gaps.

## What Changes

- **New record: a tested-negative result.** It holds an individual, a variant, the testing methods and the cited passage. It is stored apart from occurrences, so "occurrence" keeps meaning carrier for every existing consumer: the occurrence review and sign-off, compound-het pairing, occurrence MONDO linking, the curation export and extraction verification.
- **Individual Variant Occurrences** returns the paper's tested-negative results next to its links instead of discarding them. It replaces them on each run, the same way it replaces links.
- **Segregation scoring gains a fourth genotype, "tested non-carrier".**
  - **Recessive:** tested non-carrier unaffected siblings count in the unaffected term.
  - **Non-segregation:** an affected tested non-carrier of a segregating variant is a non-segregation the scoring step can see. Segregation Evidence Extraction still decides whether the paper explains it.
  - **Dominant / X-linked:** counting is unchanged.
- **Curators** see an individual's tested-negative results in the Individual panel. They can add or remove one, with the usual required note.
- **Paper data:** snapshots, paper reset and the deletion log cover the new record like the paper's other rows.
- **Existing papers** get their tested-negative results when Individual Variant Occurrences is re-run. Nothing is backfilled until then.

## Capabilities

### New Capabilities
- `genetics/variant-test-results`: Recording, extracting and curating tested-negative variant results for individuals, separate from carrier occurrences.
- `genetics/segregation-scoring`: How a family member's genotype is derived from their links and test results, and how each genotype counts toward segregation, the LOD estimate and non-segregation. This change specifies only the genotype-dependent requirements. The rest of segregation scoring is documented in `docs/segregation.md` and is left for a later spec.

### Modified Capabilities
<!-- None: the project has no specs yet. -->

## Impact

- **Data:** a new table (plain create, with no rebuild of an existing table), plus its ORM, Pydantic, response and request models.
- **Agents:**
  - `lib/agents/individual_variant_occurrence_agent.py`: prompt and output model (`IndividualVariantOccurrenceOutput`).
  - `lib/agents/segregation_analysis_computed_agent.py`: prompt (genotype rules and recessive counting).
  - `lib/agents/segregation_evidence_extractor.py`: input and prompt wording on non-segregation.
- **Handlers:**
  - `handle_individual_variant_occurrences`: replaces the paper's results with the occurrences.
  - `segregation_genotype` / `handle_segregation_analysis_computed`: read the new record.
- **API:** list, create and delete endpoints for an individual's tested-negative results. The generated frontend client is regenerated.
- **Frontend:** `PatientDetailPanel.tsx` (the Individual panel).
- **Paper data plumbing:** `lib/misc/snapshots.py`, paper reset and the deletion log.
- **Docs:** `docs/segregation.md`, `docs/pipeline.md` and `docs/curation.md`.
- **Behaviour on existing data:** recessive LODs for re-run papers can rise. Families with an affected tested non-carrier can now fail their minimum through the scoring step. Already-scored families keep their stored results until they are re-scored.
