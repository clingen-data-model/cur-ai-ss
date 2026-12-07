from sqlalchemy import and_, select
from sqlalchemy.orm import Session, joinedload

from lib.misc.curation.models import CurationSummaryRow, SectionContent
from lib.misc.pdf.paths import document_image_path
from lib.models.family import FamilyDB
from lib.models.figure import pedigree_figure
from lib.models.paper import PaperDB
from lib.models.patient import AffectedStatus, PatientDB, ProbandStatus
from lib.models.patient_variant_occurrences import PatientVariantOccurrenceDB
from lib.models.phenotype import HpoDB, PhenotypeDB
from lib.models.segregation_analysis import (
    SegregationAnalysisComputedDB,
    SegregationEvidenceDB,
)
from lib.models.variant import (
    AnnotatedVariantDB,
    HarmonizedVariantDB,
    VariantDB,
    get_variant_description,
)

# Eight decimal places, the count the UI shows (formatAf in
# frontend/src/lib/alleleFrequency.ts).
AF_DECIMAL_PLACES = 8


def _change(hgvs: str) -> str:
    """An HGVS description without its reference sequence: "NM_004341.5:c.98T>G"
    is "c.98T>G"."""
    return hgvs.split(':', 1)[-1].strip()


def _same_protein(paper: str, harmonized: str) -> bool:
    """One protein change written either way ("L33R" is "p.(Leu33Arg)"); a form
    the residue parser does not read, such as "p.?", only when written alike."""

    def bare(p: str) -> str:
        return _change(p).removeprefix('p.').strip('()')

    if bare(paper) == bare(harmonized):
        return True
    # Imported here: the agent module brings the LLM stack, which the API
    # leaves out of its startup (test_api_starts_without_the_agent_stack).
    from lib.agents.variant_harmonization_agent import same_protein_change

    return same_protein_change(paper, harmonized)


def variant_heading(variant: VariantDB) -> tuple[str, str | None]:
    """The Variant Info title, and the paper's own nomenclature where it says
    something the title does not.

    The title is the harmonized coding change with the protein change after it,
    "NM_004341.5:c.98T>G (p.Leu33Arg)". The paper's c. and p. are given beside
    it only when they differ, so a variant is named once on the slide unless
    the paper wrote it otherwise (a typo, a legacy numbering, a change
    harmonization moved), which is when a curator needs to see both. A
    variant harmonization found nothing for is titled with the paper's own.
    """
    hv = variant.harmonized_variant
    harmonized = hv and (
        hv.hgvs_c or hv.hgvs_g or hv.gnomad_style_coordinates or hv.rsid
    )
    if not harmonized:
        if not variant.hgvs_c:
            # The paper's wording of the variant, protein change and all.
            return get_variant_description(
                variant.id, None, variant.variant_evidence
            ), None
        title = variant.hgvs_c
        if variant.hgvs_p:
            title = f'{title} ({_change(variant.hgvs_p)})'
        return title, None

    assert hv is not None
    title = harmonized
    reported: list[str] = []
    if variant.hgvs_c and _change(variant.hgvs_c) != _change(hv.hgvs_c or ''):
        reported.append(variant.hgvs_c)
    title_p = hv.hgvs_p
    if variant.hgvs_p:
        if title_p is None:
            # Nothing harmonized to compare with: the paper's is the title's.
            title_p = variant.hgvs_p
        elif not _same_protein(variant.hgvs_p, title_p):
            reported.append(variant.hgvs_p)
    if title_p:
        title = f'{title} ({_change(title_p)})'
    return title, ' '.join(reported) or None


def clinvar_and_caid_lines(variant: VariantDB) -> list[str]:
    """The Variant Info lines for ClinVar's classification and the CAID.

    The CAID is printed whenever harmonization found one. It used to be
    printed only for a variant ClinVar did not have, as a stand-in for the
    missing record, so a variant with a classification showed no CAID, and
    curators, who look a variant up in ClinGen's tools by it, reported its
    CAID missing (ALK c.3733T>G and c.3520T>G, paper 86; SLC39A13
    c.483_491del, paper 88).
    """
    annotated = variant.annotated_variant
    lines = [
        f'ClinVar: {annotated.pathogenicity}'
        if annotated and annotated.pathogenicity
        else 'ClinVar: MISSING'
    ]
    caid = variant.harmonized_variant.caid if variant.harmonized_variant else None
    if caid:
        lines.append(f'CAID: {caid}')
    return lines


def format_af(af: float) -> str:
    """A gnomAD allele frequency as a plain decimal, never scientific notation.

    Eight fixed decimals, so every frequency on a slide has the same width
    and the rarest gnomAD can report (one allele in about 1.6 million,
    6e-7) still shows two digits; five decimals printed that as 0.00000,
    which reads as absent from gnomAD. A true zero is a real value (counted,
    never seen) and stays "0".
    """
    if af == 0:
        return '0'
    return f'{af:.{AF_DECIMAL_PLACES}f}'


def build_curation_row(paper_id: int, session: Session) -> list[CurationSummaryRow]:
    """Assemble curation summary rows for a single paper (one row per proband).

    Returns one CurationSummaryRow per proband, each with that proband's variants,
    phenotypes, and shared family-level data.
    """
    # 1. Publication & Testing (shared across all rows from this paper)
    paper = session.get(PaperDB, paper_id)
    if not paper:
        raise ValueError(f'Paper {paper_id} not found')

    # Check for patients - if none, return empty list
    first_patient = (
        session.query(PatientDB).filter(PatientDB.paper_id == paper_id).first()
    )
    if not first_patient:
        return []

    author_year = (
        f'{paper.first_author or "Unknown"} et al., {paper.publication_year or "?"}'
    )
    pmid_str = f'PMID: {paper.pmid}' if paper.pmid else ''
    publication_part = f'{author_year} {pmid_str}'.strip()

    # Get unique testing methods
    testing_links = (
        session.query(PatientVariantOccurrenceDB)
        .filter(PatientVariantOccurrenceDB.paper_id == paper_id)
        .all()
    )
    testing_methods_set = set()
    for link in testing_links:
        if link.testing_methods:
            testing_methods_set.update(link.testing_methods)
    testing_str = ', '.join(sorted(testing_methods_set)) if testing_methods_set else ''

    publication_and_testing_sections = []
    if publication_part:
        publication_and_testing_sections.append(
            SectionContent(title='Publication', content=publication_part)
        )
    if testing_str:
        publication_and_testing_sections.append(
            SectionContent(title='Testing Methods', content=testing_str)
        )

    # 2. Get all probands and build a row for each
    probands = (
        session.query(PatientDB)
        .filter(
            and_(
                PatientDB.paper_id == paper_id,
                PatientDB.proband_status == ProbandStatus.Proband.value,
            )
        )
        .all()
    )

    if not probands:
        return []

    # 3. Get all families and cache family-level data
    families = (
        session.query(FamilyDB)
        .join(PatientDB, FamilyDB.id == PatientDB.family_id)
        .filter(PatientDB.paper_id == paper_id)
        .distinct()
        .all()
    )

    # Family size across ALL patients in this paper (not just probands), so a
    # genuinely single-patient family skips the family header below - mirrors
    # the UI's treatment of single-individual families (no segregation to show).
    family_patient_counts: dict[int, int] = {}
    for family in families:
        family_patient_counts[family.id] = (
            session.query(PatientDB)
            .filter(PatientDB.family_id == family.id, PatientDB.paper_id == paper_id)
            .count()
        )

    family_segregation_map: dict[int, list[SectionContent]] = {}
    family_score_map: dict[int, list[SectionContent]] = {}

    for family in families:
        seg_sections = []
        seg_evidence = (
            session.query(SegregationEvidenceDB)
            .filter(SegregationEvidenceDB.family_id == family.id)
            .first()
        )
        if seg_evidence:
            if seg_evidence.extracted_lod_score is not None:
                seg_sections.append(
                    SectionContent(
                        title=f'Family "{family.identifier}"',
                        content=f'Extracted LOD: {seg_evidence.extracted_lod_score}',
                    )
                )
            if seg_evidence.has_unexplainable_non_segregations:
                seg_sections.append(
                    SectionContent(
                        title=f'Family "{family.identifier}"',
                        content='Has unexplainable non-segregations',
                    )
                )

        seg_computed = (
            session.query(SegregationAnalysisComputedDB)
            .filter(SegregationAnalysisComputedDB.family_id == family.id)
            .first()
        )
        if seg_computed:
            seg_info = (
                f'Segregation count: {seg_computed.segregation_count}\n'
                f'Computed LOD: {seg_computed.computed_lod_score}'
            )
            seg_sections.append(
                SectionContent(title=f'Family "{family.identifier}"', content=seg_info)
            )

        family_segregation_map[family.id] = seg_sections

        score_sections = []
        if seg_computed:
            score_sections.append(
                SectionContent(
                    title=f'Family "{family.identifier}"',
                    content=str(seg_computed.points_assigned),
                )
            )
        family_score_map[family.id] = score_sections

    # 4. Build one row per proband
    rows: list[CurationSummaryRow] = []
    pedigree = pedigree_figure(session, paper_id)
    pedigree_image_path_str = None
    if pedigree:
        path = document_image_path(
            paper_id, pedigree.image_id, supplement=pedigree.is_supplement
        )
        if path.exists():
            pedigree_image_path_str = str(path)

    for proband in probands:
        family = proband.family

        # Build proband section once (reused for each variant)
        proband_section = []
        sex_str = proband.sex or ''
        age_parts = []
        if proband.age_report is not None and proband.age_report_unit:
            age_parts.append(
                f'{proband.age_report} {proband.age_report_unit.value.lower()}'
            )
        if proband.age_death is not None and proband.age_death_unit:
            age_parts.append(
                f'(†{proband.age_death} {proband.age_death_unit.value.lower()})'
            )
        if proband.age_onset is not None and proband.age_onset_unit:
            age_parts.append(
                f'(onset {proband.age_onset} {proband.age_onset_unit.value.lower()})'
            )
        age_str = ' '.join(age_parts)
        country_str = (
            f'Country: {proband.country_of_origin}'
            if proband.country_of_origin != 'Unknown'
            else ''
        )
        ancestry_str = f'Ancestry: {proband.ancestry}' if proband.ancestry else ''
        demographic = ', '.join(
            filter(None, [sex_str, age_str, country_str, ancestry_str])
        )

        is_single_patient_family = family_patient_counts.get(family.id, 0) <= 1
        if is_single_patient_family:
            # No family structure to speak of - skip the family header, but
            # keep the consanguinity note on the proband line itself.
            proband_line = f'  - {proband.identifier}'
            if demographic:
                proband_line += f' ({demographic})'
            if family.consanguinity:
                proband_line += ' (Consanguineous)'
            proband_lines = [proband_line]
        else:
            family_header = f'Family "{family.identifier}"'
            if family.consanguinity:
                family_header += ' (Consanguineous)'
            proband_lines = [family_header, f'  - {proband.identifier}']
            if demographic:
                proband_lines[-1] += f' ({demographic})'

        proband_section.append(
            SectionContent(title='', content='\n'.join(proband_lines))
        )

        # Build clinical presentation once (reused for each variant)
        clinical_sections = []
        phenotypes = (
            session.query(PhenotypeDB)
            .filter(PhenotypeDB.patient_id == proband.id)
            .all()
        )
        if phenotypes:
            phenotype_concepts = [pheno.concept for pheno in phenotypes]
            if phenotype_concepts:
                clinical_sections.append(
                    SectionContent(
                        title='',
                        content=', '.join(phenotype_concepts),
                    )
                )

        # Affected family members (only for single-proband papers)
        if len(probands) == 1:
            affected_relatives = (
                session.query(PatientDB)
                .filter(
                    and_(
                        PatientDB.family_id == proband.family_id,
                        PatientDB.id != proband.id,
                        PatientDB.affected_status == AffectedStatus.Affected.value,
                    )
                )
                .all()
            )
            if affected_relatives:
                from lib.models.patient import RelationshipToProband

                relative_lines = []
                for relative in affected_relatives:
                    rel_type = (
                        relative.relationship_to_proband
                        if relative.relationship_to_proband
                        and relative.relationship_to_proband != 'Unknown'
                        else 'Unknown relation'
                    )
                    relative_lines.append(f'{rel_type} ({relative.identifier})')

                if relative_lines:
                    clinical_sections.append(
                        SectionContent(
                            title='Other Affected Family Members',
                            content='\n'.join(relative_lines),
                        )
                    )

        # Get variants linked to this proband
        variant_links = (
            session.query(PatientVariantOccurrenceDB)
            .filter(PatientVariantOccurrenceDB.patient_id == proband.id)
            .all()
        )

        # Create one row per proband/variant pair
        if variant_links:
            for link in variant_links:
                variant = link.variant
                variant_parts = []

                # 1. Zygosity / variant inheritance (first)
                zygosity_info = link.zygosity if link.zygosity != 'Unknown' else ''
                if link.variant_inheritance and link.variant_inheritance != 'Unknown':
                    zygosity_info = (
                        f'{zygosity_info} ({link.variant_inheritance.lower()})'.strip()
                    )
                if zygosity_info:
                    variant_parts.append(f'Zygosity: {zygosity_info}')

                # 1b. Variant type
                if variant.variant_type and variant.variant_type != 'Unknown':
                    variant_parts.append(f'Type: {variant.variant_type}')

                # 1c. Inheritance
                if link.inheritance and link.inheritance != 'Unknown':
                    variant_parts.append(f'Inheritance: {link.inheritance}')

                # 2. The paper's nomenclature, only where it is not the title's
                variant_title, reported = variant_heading(variant)
                if reported:
                    variant_parts.append(f'Reported in paper: {reported}')

                # 3. Exon
                if variant.annotated_variant and variant.annotated_variant.exon:
                    variant_parts.append(f'Exon: {variant.annotated_variant.exon}')
                if variant.annotated_variant and variant.annotated_variant.intron:
                    variant_parts.append(f'Intron: {variant.annotated_variant.intron}')

                # 4. gnomAD MAF
                if variant.annotated_variant:
                    if variant.annotated_variant.gnomad_top_level_af is not None:
                        variant_parts.append(
                            f'gnomAD MAF: {format_af(variant.annotated_variant.gnomad_top_level_af)}'
                        )
                    else:
                        variant_parts.append('gnomAD: MISSING')
                else:
                    variant_parts.append('gnomAD: MISSING')

                # 5. ClinVar classification, then the CAID
                variant_parts.extend(clinvar_and_caid_lines(variant))

                # Keep REVEL and SpliceAI
                if variant.annotated_variant:
                    if variant.annotated_variant.revel is not None:
                        variant_parts.append(
                            f'REVEL: {variant.annotated_variant.revel:.3f}'
                        )
                    if variant.annotated_variant.spliceai and isinstance(
                        variant.annotated_variant.spliceai, dict
                    ):
                        max_score = variant.annotated_variant.spliceai.get(
                            'max_score', 0
                        )
                        if max_score > 0:
                            variant_parts.append(f'SpliceAI: {max_score:.3f}')

                variant_section = [
                    SectionContent(
                        title=variant_title,
                        content='\n'.join(variant_parts) if variant_parts else '',
                    )
                ]

                # Functional/Segregation - specific to this variant
                functional_sections = []

                # Functional evidence for this variant
                if variant.functional_evidence and variant.functional_evidence_evidence:
                    ev_dict = variant.functional_evidence_evidence
                    if isinstance(ev_dict, dict) and 'reasoning' in ev_dict:
                        functional_sections.append(
                            SectionContent(
                                title='Functional Evidence',
                                content=ev_dict['reasoning'],
                            )
                        )

                # Segregation data (only if > 0 segregations)
                seg_computed = (
                    session.query(SegregationAnalysisComputedDB)
                    .filter(SegregationAnalysisComputedDB.family_id == family.id)
                    .first()
                )
                if seg_computed and seg_computed.segregation_count > 0:
                    seg_parts = [
                        f'Segregation count: {seg_computed.segregation_count}',
                        f'Computed LOD: {seg_computed.computed_lod_score}',
                    ]
                    functional_sections.append(
                        SectionContent(
                            title=f'Segregation (Family "{family.identifier}")',
                            content='\n'.join(seg_parts),
                        )
                    )

                # Score - family-level data (cached)
                score_sections = family_score_map.get(family.id, [])

                # Create one row for this proband/variant pair
                rows.append(
                    CurationSummaryRow(
                        paper_id=paper_id,
                        patient_id=proband.id,
                        publication_and_testing=publication_and_testing_sections,
                        proband=proband_section,
                        variant_info=variant_section,
                        clinical_presentation=clinical_sections,
                        functional_segregation=functional_sections,
                        score=score_sections,
                        pedigree_image_path=pedigree_image_path_str,
                    )
                )
        else:
            # No variants for this proband - create one row anyway
            variant_section = [
                SectionContent(title='Variants', content='No variants for this proband')
            ]
            score_sections = family_score_map.get(family.id, [])
            rows.append(
                CurationSummaryRow(
                    paper_id=paper_id,
                    patient_id=proband.id,
                    publication_and_testing=publication_and_testing_sections,
                    proband=proband_section,
                    variant_info=variant_section,
                    clinical_presentation=clinical_sections,
                    functional_segregation=[],
                    score=score_sections,
                    pedigree_image_path=pedigree_image_path_str,
                )
            )

    return rows
