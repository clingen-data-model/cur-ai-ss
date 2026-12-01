# Spec Delta

## Purpose

How a family member's genotype for a segregating variant is determined, and how each genotype counts toward segregation, the LOD estimate and non-segregation under the ClinGen SOP.

## ADDED Requirements

### Requirement: Each family member has a genotype for each segregating variant
Segregation scoring SHALL give each family member one of four genotypes for each segregating variant:
- tested carrier: a link that names a testing method;
- untested carrier: a link that names none;
- tested non-carrier: a tested-negative result;
- no result: neither.

The genotype is per variant. The proband counts as a tested carrier of their own variants.

#### Scenario: Tested negative for one variant, linked to another
- **WHEN** a sibling has a tested-negative result for one of a compound-heterozygous proband's variants and a tested link to the other
- **THEN** the sibling is a tested non-carrier of the first variant and a tested carrier of the second

#### Scenario: No link and no result
- **WHEN** a family member has neither a link nor a tested-negative result for a segregating variant
- **THEN** their genotype for it is "no result", and it is never counted as genotyped

#### Scenario: A result for a variant that does not segregate
- **WHEN** a family member has a tested-negative result only for a variant outside the segregating variants
- **THEN** it does not change their genotype for any segregating variant

### Requirement: Recessive scoring counts tested non-carrier unaffected siblings
For a Recessive family, the unaffected count SHALL include each unaffected sibling of the proband who was tested and shown not to share the proband's genotype. That covers a tested carrier of only one of the variants, and a tested non-carrier of a variant the proband is homozygous for or of both of a compound-heterozygous proband's variants. Siblings with "no result" stay uncounted.

#### Scenario: Homozygous proband, sibling tested negative
- **WHEN** the proband is homozygous and an unaffected sister is a tested non-carrier of the variant
- **THEN** she counts as unaffected, and the LOD includes her in the 0.75 term

#### Scenario: Untested unaffected sibling
- **WHEN** an unaffected brother has no result for the proband's variant
- **THEN** he is not counted, as before

### Requirement: Dominant and X-linked counting ignores tested non-carriers
For Dominant and X-linked families, segregation counting SHALL be unchanged: tested non-carriers SHALL NOT add to or subtract from the segregation count.

#### Scenario: Unaffected tested non-carrier in a dominant family
- **WHEN** an unaffected relative in a Dominant family is a tested non-carrier
- **THEN** the segregation count and LOD are the same as when they have no result

### Requirement: An affected tested non-carrier is a non-segregation unless the paper explains it
An affected family member who is a tested non-carrier of a segregating variant SHALL be treated as a non-segregation that fails the family's minimum criteria. The exception is when Segregation Evidence Extraction finds that the paper explains it, for example as a phenocopy or second diagnosis. In that case it SHALL NOT fail the family, and a flag SHALL record the explanation.

#### Scenario: Unexplained affected non-carrier
- **WHEN** an affected aunt is a tested non-carrier of the proband's variant and the paper gives no explanation
- **THEN** the family fails its minimum criteria for the non-segregation, and the basis names her

#### Scenario: Explained affected non-carrier
- **WHEN** an affected aunt is a tested non-carrier and the paper attributes her disease to a different cause
- **THEN** the family is not failed for her, and an ambiguous flag names her and the explanation

#### Scenario: Published LOD with an affected non-carrier
- **WHEN** a family has a published LOD and an unexplained affected tested non-carrier
- **THEN** the family fails its minimum criteria, as an unexplained non-segregation does today
