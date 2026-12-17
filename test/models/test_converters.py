from lib.models import PaperDB, PaperExtractionOutput, PaperType
from lib.models.converters import (
    apply_individual_demographics,
    harmonized_variant_to_db,
    patient_identity_to_db,
)
from lib.models.evidence_block import Citation, EvidenceBlock, ReasoningBlock
from lib.models.patient import (
    AffectedStatus,
    AgeUnit,
    CountryCode,
    Ethnicity,
    IndividualDemographics,
    OnsetCategory,
    PatientIdentity,
    ProbandStatus,
    Race,
    RelationshipToProband,
    SexAtBirth,
    TwinType,
)
from lib.models.variant import HarmonizedVariant


def test_apply_to_maps_all_fields():
    output = PaperExtractionOutput(
        title='A Novel Variant in BRCA1',
        first_author='Smith',
        journal_name='Nature Genetics',
        abstract='We describe a novel variant...',
        publication_year=2024,
        doi='10.1234/ng.5678',
        pmid='12345678',
        pmcid='PMC9999999',
        paper_types=[PaperType.Research, PaperType.Case_study],
    )
    paper_db = PaperDB(id='test-id', gene_id='1', filename='test.pdf')
    output.apply_to(paper_db)

    assert paper_db.title == 'A Novel Variant in BRCA1'
    assert paper_db.first_author == 'Smith'
    assert paper_db.journal_name == 'Nature Genetics'
    assert paper_db.abstract == 'We describe a novel variant...'
    assert paper_db.publication_year == 2024
    assert paper_db.doi == '10.1234/ng.5678'
    assert paper_db.pmid == '12345678'
    assert paper_db.pmcid == 'PMC9999999'
    assert paper_db.paper_types == ['Research', 'Case Study']


def test_apply_to_handles_none_fields():
    output = PaperExtractionOutput(
        title='Minimal Paper',
        first_author='Doe',
        journal_name=None,
        paper_types=[PaperType.Unknown],
    )
    paper_db = PaperDB(id='test-id-2', gene_id='1', filename='test2.pdf')
    output.apply_to(paper_db)

    assert paper_db.title == 'Minimal Paper'
    assert paper_db.first_author == 'Doe'
    assert paper_db.journal_name is None
    assert paper_db.abstract is None
    assert paper_db.publication_year is None
    assert paper_db.doi is None
    assert paper_db.pmid is None
    assert paper_db.pmcid is None
    assert paper_db.paper_types == ['Unknown']


def _cite(quote: str) -> Citation:
    return Citation(anchor='paragraph-1', quote=quote)


def _identity(
    identifier: str = 'P1',
    family: str = 'Family1',
    proband: ProbandStatus = ProbandStatus.Proband,
) -> PatientIdentity:
    return PatientIdentity(
        identifier=EvidenceBlock(
            value=identifier,
            reasoning='labeled',
            citations=[_cite(f'referred to as {identifier}')],
        ),
        family_identifier=EvidenceBlock(
            value=family, reasoning=f'belongs to {family}', citations=[_cite(family)]
        ),
        proband_status=EvidenceBlock(
            value=proband, reasoning='stated', citations=[_cite('index case')]
        ),
    )


def test_patient_identity_to_db_sets_identity_and_placeholder_demographics():
    row = patient_identity_to_db('paper123', _identity())

    assert row.paper_id == 'paper123'
    # Identity fields come from the agent
    assert row.identifier == 'P1'
    assert row.proband_status == 'Proband'
    assert row.identifier_evidence['value'] == 'P1'
    assert row.identifier_evidence['citations'] == [
        {'anchor': 'paragraph-1', 'quote': 'referred to as P1'}
    ]
    assert row.proband_status_evidence['value'] == 'Proband'

    # Demographics are placeholders until the demographics agent runs
    assert row.sex == 'Unknown'
    assert row.country_of_origin == 'Unknown'
    assert row.race == 'Unknown'
    assert row.ethnicity == 'Unknown'
    assert row.ancestry is None
    assert row.ancestry_evidence['value'] is None
    assert row.age_onset is None
    assert row.age_onset_unit is None
    assert row.onset_category == 'Unknown'
    assert row.affected_status == 'Unknown'
    assert row.age_diagnosis is None
    assert row.age_diagnosis_unit is None
    assert row.age_report is None
    assert row.age_death is None
    assert row.is_obligate_carrier is False
    assert row.relationship_to_proband == 'Unknown'
    assert row.twin_type is None
    # Placeholder evidence blocks are populated (NOT NULL columns)
    assert row.sex_evidence['reasoning'] == 'Not yet extracted'
    assert row.race_evidence['value'] == 'Unknown'


def test_apply_individual_demographics_overwrites_placeholders():
    row = patient_identity_to_db('paper123', _identity())

    demographics = IndividualDemographics(
        sex=EvidenceBlock(
            value=SexAtBirth.Female,
            reasoning='stated female',
            citations=[_cite('female patient')],
        ),
        age_diagnosis=EvidenceBlock(
            value=5,
            reasoning='age at diagnosis noted',
            citations=[_cite('diagnosed at 5')],
        ),
        age_diagnosis_unit=AgeUnit.Years,
        age_report=EvidenceBlock(
            value=10,
            reasoning='age at report noted',
            citations=[_cite('reported at 10')],
        ),
        age_report_unit=AgeUnit.Years,
        age_death=EvidenceBlock(
            value=None,
            reasoning='no death information available',
            citations=[Citation(anchor='figure-1')],
        ),
        country_of_origin=EvidenceBlock(
            value=CountryCode.Japan,
            reasoning='origin stated',
            citations=[_cite('from Japan')],
        ),
        race=EvidenceBlock(
            value=Race.Asian,
            reasoning='race stated',
            citations=[_cite('East Asian descent')],
        ),
        ethnicity=EvidenceBlock(
            value=Ethnicity.Not_Hispanic_or_Latino,
            reasoning='ethnicity stated',
            citations=[_cite('East Asian descent')],
        ),
        ancestry=EvidenceBlock(
            value='East Asian',
            reasoning='descent stated',
            citations=[_cite('East Asian descent')],
        ),
        age_onset=EvidenceBlock(
            value=3, reasoning='onset stated', citations=[_cite('onset at 3 months')]
        ),
        age_onset_unit=AgeUnit.Months,
        onset_category=EvidenceBlock(
            value=OnsetCategory.Infantile,
            reasoning='3 months is infantile by HPO bounds',
            citations=[_cite('onset at 3 months')],
        ),
        affected_status=EvidenceBlock(
            value=AffectedStatus.Affected,
            reasoning='clearly affected',
            citations=[_cite('affected individual')],
        ),
    )
    apply_individual_demographics(row, demographics)

    # Identity is untouched
    assert row.identifier == 'P1'
    assert row.proband_status == 'Proband'
    # Demographics now reflect the agent output
    assert row.sex == 'Female'
    assert row.age_diagnosis == 5
    assert row.age_diagnosis_unit == 'Years'
    assert row.age_report == 10
    assert row.age_report_unit == 'Years'
    assert row.age_death is None
    assert row.age_death_unit is None
    assert row.country_of_origin == 'Japan'
    assert row.race == 'Asian'
    assert row.ethnicity == 'Not Hispanic or Latino'
    assert row.ancestry == 'East Asian'
    assert row.ancestry_evidence['value'] == 'East Asian'
    assert row.age_onset == 3
    assert row.age_onset_unit == 'Months'
    assert row.onset_category == 'Infantile'
    assert row.onset_category_evidence['value'] == 'Infantile'
    assert row.affected_status == 'Affected'
    assert row.sex_evidence['value'] == 'Female'
    assert row.race_evidence['citations'] == [
        {'anchor': 'paragraph-1', 'quote': 'East Asian descent'}
    ]


def test_apply_individual_demographics_maps_segregation_analysis_fields():
    """Segregation analysis fields carried on demographics are applied."""
    row = patient_identity_to_db('paper_seg', _identity())

    demographics = IndividualDemographics(
        sex=EvidenceBlock(
            value=SexAtBirth.Male, reasoning='stated', citations=[_cite('male')]
        ),
        age_diagnosis=EvidenceBlock(
            value=None, reasoning='no age', citations=[Citation(anchor='table-1')]
        ),
        age_report=EvidenceBlock(
            value=None, reasoning='no age', citations=[Citation(anchor='table-1')]
        ),
        age_death=EvidenceBlock(
            value=None,
            reasoning='no death info',
            citations=[Citation(anchor='table-1')],
        ),
        country_of_origin=EvidenceBlock(
            value=CountryCode.Unknown, reasoning='not stated'
        ),
        race=EvidenceBlock(value=Race.Unknown, reasoning='not stated'),
        ethnicity=EvidenceBlock(value=Ethnicity.Unknown, reasoning='not stated'),
        affected_status=EvidenceBlock(
            value=AffectedStatus.Affected,
            reasoning='disease',
            citations=[_cite('affected')],
        ),
        is_obligate_carrier=EvidenceBlock(
            value=True,
            reasoning='pedigree position indicates carrier',
            citations=[_cite('mother of affected child')],
        ),
        relationship_to_proband=EvidenceBlock(
            value=RelationshipToProband.Parent,
            reasoning='stated as parent',
            citations=[_cite('father')],
        ),
        twin_type=EvidenceBlock(
            value=TwinType.Monozygotic,
            reasoning='explicitly stated',
            citations=[_cite('identical twins')],
        ),
    )
    apply_individual_demographics(row, demographics)

    assert row.is_obligate_carrier is True
    assert row.relationship_to_proband == 'Parent'
    assert row.twin_type == 'Monozygotic'
    assert row.is_obligate_carrier_evidence['value'] is True
    assert row.is_obligate_carrier_evidence['citations'] == [
        {'anchor': 'paragraph-1', 'quote': 'mother of affected child'}
    ]
    assert row.relationship_to_proband_evidence['value'] == 'Parent'
    assert row.twin_type_evidence['value'] == 'Monozygotic'


def test_harmonized_variant_to_db_with_all_fields():
    """Test converting HarmonizedVariant with all fields populated."""
    harmonized_data = HarmonizedVariant(
        gnomad_style_coordinates='1-55051215-G-A',
        rsid='rs80356779',
        caid='CA123456',
        hgvs_c='NM_007294.3:c.4675G>A',
        hgvs_p='NP_007295.3:p.Arg1559Lys',
        hgvs_g='NC_000017.11:g.41197819G>A',
    )
    reasoning_block = ReasoningBlock(
        value=harmonized_data,
        reasoning='Successfully normalized via VariantValidator and allele registry lookup.',
    )

    result = harmonized_variant_to_db(42, reasoning_block)

    assert result.variant_id == 42
    assert result.gnomad_style_coordinates == '1-55051215-G-A'
    assert result.rsid == 'rs80356779'
    assert result.caid == 'CA123456'
    assert result.hgvs_c == 'NM_007294.3:c.4675G>A'
    assert result.hgvs_p == 'NP_007295.3:p.Arg1559Lys'
    assert result.hgvs_g == 'NC_000017.11:g.41197819G>A'
    assert (
        result.reasoning
        == 'Successfully normalized via VariantValidator and allele registry lookup.'
    )


def test_harmonized_variant_to_db_with_none_value():
    """Test converting HarmonizedVariant with None value."""
    reasoning_block = ReasoningBlock(
        value=None,
        reasoning='Could not normalize variant: insufficient data',
    )

    result = harmonized_variant_to_db(99, reasoning_block)

    assert result.variant_id == 99
    assert result.gnomad_style_coordinates is None
    assert result.rsid is None
    assert result.caid is None
    assert result.hgvs_c is None
    assert result.hgvs_p is None
    assert result.hgvs_g is None
    assert result.reasoning == 'Could not normalize variant: insufficient data'


def test_harmonized_variant_to_db_with_partial_fields():
    """Test converting HarmonizedVariant with only some fields populated."""
    harmonized_data = HarmonizedVariant(
        gnomad_style_coordinates='12-25389391-C-T',
        rsid='rs1003702',
        caid=None,  # Explicitly None
        hgvs_c='NM_001267550.1:c.7271C>T',
        hgvs_p=None,  # Missing
        hgvs_g=None,
    )
    reasoning_block = ReasoningBlock(
        value=harmonized_data,
        reasoning='Normalized via transcript-based projection.',
    )

    result = harmonized_variant_to_db(5, reasoning_block)

    assert result.variant_id == 5
    assert result.gnomad_style_coordinates == '12-25389391-C-T'
    assert result.rsid == 'rs1003702'
    assert result.caid is None
    assert result.hgvs_c == 'NM_001267550.1:c.7271C>T'
    assert result.hgvs_p is None
    assert result.hgvs_g is None
    assert result.reasoning == 'Normalized via transcript-based projection.'


def test_apply_individual_demographics_stores_citations():
    """The stored evidence dict carries the citations the agent produced."""
    row = patient_identity_to_db('paper_cite', _identity())
    demographics = IndividualDemographics(
        sex=EvidenceBlock(
            value=SexAtBirth.Female,
            reasoning='stated',
            citations=[Citation(anchor='table-1-row-2', quote='F')],
        ),
        age_diagnosis=EvidenceBlock(value=None, reasoning='no age'),
        age_report=EvidenceBlock(value=None, reasoning='no age'),
        age_death=EvidenceBlock(value=None, reasoning='no death info'),
        country_of_origin=EvidenceBlock(
            value=CountryCode.Unknown, reasoning='not stated'
        ),
        race=EvidenceBlock(value=Race.Unknown, reasoning='not stated'),
        ethnicity=EvidenceBlock(value=Ethnicity.Unknown, reasoning='not stated'),
        affected_status=EvidenceBlock(
            value=AffectedStatus.Unknown, reasoning='not stated'
        ),
    )

    apply_individual_demographics(row, demographics)

    assert row.sex_evidence['citations'] == [{'anchor': 'table-1-row-2', 'quote': 'F'}]
    assert 'quote' not in row.sex_evidence
    assert row.race_evidence['citations'] == []


def test_variant_to_db_keeps_the_papers_other_names_with_their_evidence():
    """A second printed form of a variant (BUB1B's ss802470619 in the text,
    ss804270619 in the figures) is stored as a string beside its evidence
    block, in the same order, so harmonization can be given the strings."""
    from lib.models.converters import variant_to_db
    from lib.models.evidence_block import EvidenceBlock
    from lib.models.variant import Variant, VariantType

    def block(value):
        return EvidenceBlock(
            value=value, reasoning='printed', citations=[_cite(str(value))]
        )

    variant = Variant(
        variant=block('ss802470619'),
        transcript=block(None),
        protein_accession=block(None),
        genomic_accession=block(None),
        lrg_accession=block(None),
        gene_accession=block(None),
        genomic_coordinates=block(None),
        genome_build=block(None),
        rsid=block(None),
        caid=block(None),
        hgvs_c=block(None),
        hgvs_p=block(None),
        hgvs_g=block(None),
        other_names=[block('ss804270619'), block('G>A, 44 kb upstream')],
        variant_type=block(VariantType.non_coding),
        functional_evidence=block(True),
        main_focus=block(True),
    )
    row = variant_to_db(7, variant)
    assert row.other_names == ['ss804270619', 'G>A, 44 kb upstream']
    assert [b['value'] for b in row.other_names_evidence] == row.other_names
    assert row.other_names_evidence[0]['reasoning'] == 'printed'

    # A variant printed one way: the field can be left out altogether.
    fields = variant.model_dump()
    del fields['other_names']
    plain = variant_to_db(7, Variant(**fields))
    assert plain.other_names == []
    assert plain.other_names_evidence == []
