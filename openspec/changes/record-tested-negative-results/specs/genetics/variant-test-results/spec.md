# Spec Delta

## Purpose

Records that an individual was tested for a variant and found not to carry it, so scoring and curators can tell a tested non-carrier apart from someone never tested.

## ADDED Requirements

### Requirement: Tested-negative results are recorded separately from occurrences
The system SHALL record a tested-negative result as an individual, a variant from the same paper, the testing methods, and a cited passage. A tested-negative result SHALL NOT be an individual–variant occurrence. Occurrences SHALL continue to mean that the individual carries the variant.

#### Scenario: A negative result is not an occurrence
- **WHEN** the paper reports that an individual was tested for a variant and does not carry it
- **THEN** a tested-negative result is recorded for that individual and variant
- **AND** no occurrence is created for them, and the occurrence review, sign-off counts and curation export are unchanged

#### Scenario: One result per individual and variant
- **WHEN** a tested-negative result already exists for an individual and a variant
- **THEN** another one for the same individual and variant is refused

### Requirement: An individual cannot both carry and be negative for a variant
The system SHALL NOT hold both an occurrence and a tested-negative result for the same individual and variant.

#### Scenario: Extraction gives both
- **WHEN** the occurrence extraction returns a link and a tested-negative result for the same individual and variant
- **THEN** the link is kept, the negative result is dropped, and a conflict flag names the individual

#### Scenario: A curator adds a negative where a link exists
- **WHEN** a curator adds a tested-negative result for an individual and variant that has an occurrence
- **THEN** the request is refused, with a message naming the existing occurrence

### Requirement: The occurrence extraction returns tested-negative results
Individual Variant Occurrences SHALL return the paper's tested-negative results alongside its links. This covers each individual the paper reports as tested and not carrying a variant extracted from the paper, with a citation of that report. It SHALL return none from absence alone.

#### Scenario: A pedigree marks a relative negative
- **WHEN** a pedigree marks a family member "−" or "wt/wt" for the family's variant
- **THEN** a tested-negative result is returned for that member, citing the pedigree

#### Scenario: A relative is not reported as tested
- **WHEN** the paper names an affected relative and says nothing about testing them
- **THEN** no tested-negative result is returned for them

#### Scenario: A gene screened negative is not a variant result
- **WHEN** the paper says an individual was screened for other genes and none were found
- **THEN** no tested-negative result is returned, since no extracted variant was tested

### Requirement: A re-run replaces a paper's tested-negative results
Each Individual Variant Occurrences run SHALL replace all of the paper's tested-negative results, including curator-added ones, the same way it replaces all of the paper's links today. The paper snapshot taken before the re-run is the way back.

#### Scenario: Re-run after a prompt change
- **WHEN** Individual Variant Occurrences re-runs on a paper
- **THEN** the paper's tested-negative results are those of the new run only

#### Scenario: A curator's result before a re-run
- **WHEN** a curator added a tested-negative result and Individual Variant Occurrences then re-runs
- **THEN** the curator's result is replaced like the paper's curator-added links, and restoring the earlier snapshot brings it back

### Requirement: Curators can view, add and remove tested-negative results
The Individual panel SHALL list an individual's tested-negative results, each with its variant, testing methods and citation. A curator SHALL be able to add or remove one, and each change SHALL require a note, like other curator edits. Curator-facing text SHALL say "Individual", not patient.

#### Scenario: Viewing results
- **WHEN** a curator opens an individual who has tested-negative results
- **THEN** each result shows its variant, testing methods and cited passage, and the passage can be viewed in the PDF

#### Scenario: Adding a result
- **WHEN** a curator adds a tested-negative result with a note
- **THEN** it is saved as curator-entered, with the note and the curator recorded

#### Scenario: Removing a result
- **WHEN** a curator removes a tested-negative result with a note
- **THEN** it is deleted and the deletion is recorded in the paper's deletion log

### Requirement: Tested-negative results are part of a paper's saved state
Paper snapshots SHALL include tested-negative results, and restoring a snapshot or resetting the paper SHALL restore or remove them along with the paper's other rows.

#### Scenario: Restoring a snapshot
- **WHEN** a paper is restored to a snapshot taken before a tested-negative result was added
- **THEN** that result is gone after the restore
