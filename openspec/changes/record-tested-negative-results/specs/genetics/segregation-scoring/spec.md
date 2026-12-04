# Spec Delta

## Purpose

How each family member's genotype for a segregating variant is determined, and how it counts toward segregation, the LOD and non-segregation under the ClinGen SOP.

## ADDED Requirements

### Requirement: Four genotypes per segregating variant
Each family member SHALL have, per segregating variant, one of: tested carrier (link with a testing method), untested carrier (link without), tested non-carrier (a negative result), or no result. The proband is a tested carrier of their own variants.

#### Scenario: Negative for one variant, carrier of another
- **WHEN** a sibling is negative for one of a compound-het proband's variants and has a tested link to the other
- **THEN** they are a tested non-carrier of the first and a tested carrier of the second

#### Scenario: No link and no negative
- **WHEN** a member has neither for a segregating variant
- **THEN** their genotype is "no result" and never counts as genotyped

### Requirement: Recessive counts tested non-carrier siblings
For Recessive families, unaffected siblings tested and shown not to share the proband's genotype SHALL count as unaffected, including tested non-carriers. Siblings with no result SHALL NOT count.

#### Scenario: Sibling tested negative
- **WHEN** an unaffected sister of a homozygous proband is a tested non-carrier
- **THEN** she counts in the LOD's 0.75 term

### Requirement: Dominant counting is unchanged
For Dominant and X-linked families, tested non-carriers SHALL NOT change the segregation count.

#### Scenario: Unaffected non-carrier in a dominant family
- **WHEN** an unaffected relative is a tested non-carrier
- **THEN** the count and LOD are as if they had no result

### Requirement: An affected tested non-carrier is a non-segregation
An affected tested non-carrier of a segregating variant SHALL fail the family's minimum criteria, unless Segregation Evidence Extraction finds the paper explains it; then the family SHALL NOT fail for them and a flag SHALL record the explanation.

#### Scenario: Unexplained
- **WHEN** an affected aunt is a tested non-carrier and the paper gives no explanation
- **THEN** the family fails its minimum, and the basis names her

#### Scenario: Explained
- **WHEN** the paper attributes her disease to another cause
- **THEN** the family does not fail for her, and an ambiguous flag names her
