# Spec Delta

## Purpose

Records that an individual was tested for a variant and does not carry it, so scoring and curators can tell a tested non-carrier from someone never tested.

## ADDED Requirements

### Requirement: Tested-negative results are separate from occurrences
The system SHALL record a tested-negative result as an individual, a variant from the same paper, testing methods and a citation, at most one per individual and variant. It SHALL NOT create an occurrence; occurrences keep meaning "carrier".

#### Scenario: Negative result recorded
- **WHEN** the paper reports an individual tested and not carrying a variant
- **THEN** a tested-negative result is recorded and no occurrence is created

### Requirement: Carrier and negative are exclusive
The system SHALL NOT hold both an occurrence and a tested-negative result for the same individual and variant.

#### Scenario: Extraction returns both
- **WHEN** a run returns a link and a negative for the same individual and variant
- **THEN** the link is kept, the negative dropped, and a conflict flag names the individual

#### Scenario: Curator adds a negative where a link exists
- **WHEN** a curator adds a negative for a linked individual and variant
- **THEN** the request is refused

### Requirement: Occurrence extraction returns negatives
Individual Variant Occurrences SHALL return each individual the paper reports as tested and not carrying an extracted variant, citing that report. It SHALL NOT infer a negative from absence.

#### Scenario: Pedigree marks a relative negative
- **WHEN** a pedigree marks a relative "−" or "wt/wt" for the variant
- **THEN** a negative is returned for them, citing the pedigree

#### Scenario: Relative not reported as tested
- **WHEN** the paper says nothing about testing a relative
- **THEN** no negative is returned for them

### Requirement: Re-runs replace negatives
Each Individual Variant Occurrences run SHALL replace all of the paper's negatives, curator-added ones included, as it replaces links.

#### Scenario: Re-run
- **WHEN** Individual Variant Occurrences re-runs on a paper
- **THEN** the paper's negatives are the new run's, and the pre-run snapshot restores the old ones

### Requirement: Curators can view, add and remove negatives
The Individual panel SHALL list an individual's negatives with variant, testing methods and citation. Adding or removing one SHALL require a note; a removal SHALL be recorded in the deletion log.

#### Scenario: Curator removes a negative
- **WHEN** a curator removes a negative with a note
- **THEN** it is deleted and appears in the paper's deletion log

### Requirement: Negatives are part of a paper's saved state
Snapshots SHALL include negatives, and restoring a snapshot or resetting the paper SHALL restore or remove them.

#### Scenario: Snapshot restore
- **WHEN** a paper is restored to a snapshot taken before a negative was added
- **THEN** that negative is gone
