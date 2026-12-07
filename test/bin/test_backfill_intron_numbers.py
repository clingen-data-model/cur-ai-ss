"""lib.bin.backfill_intron_numbers stores VEP's intron number only when VEP
still gives the exon and consequence already stored on the row."""

import pytest

from lib.bin import backfill_intron_numbers as script
from lib.models import (
    AnnotatedVariantDB,
    GeneDB,
    HarmonizedVariantDB,
    PaperDB,
    VariantDB,
)
from lib.models.variant import AnnotatedVariant


def _ev(value=None):
    return {'value': value, 'reasoning': '', 'quote': '', 'citations': []}


def _variant(session, paper, rsid, exon, consequence, intron=None):
    variant = VariantDB(
        paper_id=paper.id,
        variant_type='Missense',
        functional_evidence=False,
        main_focus=False,
        **{
            f'{field}_evidence': _ev()
            for field in (
                'transcript',
                'protein_accession',
                'genomic_accession',
                'lrg_accession',
                'gene_accession',
                'genomic_coordinates',
                'genome_build',
                'rsid',
                'caid',
                'variant',
                'hgvs_c',
                'hgvs_p',
                'hgvs_g',
                'variant_type',
                'functional_evidence',
                'main_focus',
            )
        },
    )
    session.add(variant)
    session.flush()
    session.add(
        HarmonizedVariantDB(
            variant_id=variant.id,
            rsid=rsid,
            hgvs_c=f'NM_1.1:c.{variant.id}+1G>A',
            reasoning='r',
        )
    )
    annotated = AnnotatedVariantDB(
        variant_id=variant.id,
        rsid=rsid,
        exon=exon,
        vep_consequence=consequence,
        intron=intron,
    )
    session.add(annotated)
    session.flush()
    return annotated


@pytest.fixture
def paper(db_session):
    gene = GeneDB(symbol='MSX1')
    db_session.add(gene)
    db_session.flush()
    paper = PaperDB(content_hash='abc123', gene_id=gene.id, filename='msx1.pdf')
    db_session.add(paper)
    db_session.flush()
    return paper


@pytest.fixture
def vep(monkeypatch):
    """VEP as the backfill sees it today, keyed by rsID; records each query."""
    answers = {
        'rs1': AnnotatedVariant(intron='13/14', vep_consequence='splice_donor_variant'),
        'rs2': AnnotatedVariant(
            exon='4/15', intron='3-4/14', vep_consequence='feature_truncation'
        ),
        'rs3': AnnotatedVariant(exon='2/8', vep_consequence='missense_variant'),
        'rs4': AnnotatedVariant(intron='2/6', vep_consequence='intron_variant'),
    }
    calls: list[tuple] = []

    def annotations(rsid, hgvs_g, hgvs_c, gene_symbol, with_spliceai):
        calls.append((rsid, hgvs_g, hgvs_c, gene_symbol, with_spliceai))
        return answers.get(rsid)

    monkeypatch.setattr(
        script.variant_annotation_agent, '_vep_annotations', annotations
    )
    monkeypatch.setattr(script, 'REQUEST_INTERVAL_S', 0)
    return calls


def test_fills_only_rows_vep_still_agrees_with(db_session, paper, vep):
    splice = _variant(db_session, paper, 'rs1', None, 'splice_donor_variant')
    deletion = _variant(db_session, paper, 'rs2', '4/15', 'feature_truncation')
    exonic = _variant(db_session, paper, 'rs3', '2/8', 'missense_variant')
    moved = _variant(db_session, paper, 'rs4', None, 'splice_region_variant')
    no_answer = _variant(db_session, paper, 'rs9', None, 'splice_donor_variant')
    already = _variant(db_session, paper, 'rs1', None, 'splice_donor_variant', '1/2')
    unannotated = _variant(db_session, paper, 'rs1', None, None)
    db_session.commit()

    script.backfill()
    db_session.expire_all()

    assert splice.intron == '13/14'
    assert deletion.intron == '3-4/14'
    assert exonic.intron is None
    assert moved.intron is None
    assert no_answer.intron is None
    assert already.intron == '1/2'
    assert unannotated.intron is None
    # VEP is asked as annotation asks it, for the paper's gene, without SpliceAI.
    assert ('rs1', None, f'NM_1.1:c.{splice.variant_id}+1G>A', 'MSX1', False) in vep
    assert len(vep) == 5


def test_dry_run_writes_nothing(db_session, paper, vep):
    row = _variant(db_session, paper, 'rs1', None, 'splice_donor_variant')
    db_session.commit()

    script.backfill(dry_run=True)
    db_session.expire_all()

    assert row.intron is None
