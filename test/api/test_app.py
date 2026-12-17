import asyncio
import io
import json
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from lib.agents.variant_harmonization_agent import (
    VARIANT_HARMONIZATION_AGENT_INSTRUCTIONS,
)
from lib.api.app import app
from lib.api.auth import get_current_user
from lib.api.db import get_session, session_scope
from lib.core.environment import env
from lib.misc.pdf.paths import document_anchored_md_path, document_image_path
from lib.models import (
    AnnotatedVariantDB,
    ChatMessageDB,
    ChatRole,
    FamilyDB,
    FlagDB,
    GeneDB,
    HarmonizedVariantDB,
    HpoCandidate,
    HpoDB,
    PaperDB,
    PatientDB,
    PatientVariantOccurrenceDB,
    PhenotypeDB,
    SegregationEvidenceDB,
    TaskDB,
    UserDB,
    VariantDB,
)
from lib.models.deletion_log import DeletionLogDB
from lib.models.edit import EditDB
from lib.models.figure import CaptionSource, FigureDescriptionDB
from lib.models.patient import AgeUnit
from lib.tasks import TaskCreateRequest
from lib.tasks.agent_session import chat_session
from lib.tasks.models import TaskStatus, TaskType


@pytest.fixture
def test_pdf():
    # The smallest valid pdf https://pdfa.org/the-smallest-possible-valid-pdf/
    yield io.BytesIO(b"""
%PDF-1.0
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/Parent 2 0 R/Resources<<>>/MediaBox[0 0 9 9]>>endobj
xref
0 4
0000000000 65535 f
0000000009 00000 n
0000000052 00000 n
0000000101 00000 n
trailer<</Root 1 0 R/Size 4>>
startxref
174
%%EOF""")


def _assert_updated_at_recent(updated_at_str: str, max_age_seconds: int = 60) -> None:
    """Assert that updated_at timestamp is within the last minute."""
    updated_at = datetime.fromisoformat(updated_at_str)
    # Handle naive datetimes by assuming UTC
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    age = (now - updated_at).total_seconds()
    assert 0 <= age <= max_age_seconds, (
        f'updated_at is {age}s old, expected within {max_age_seconds}s'
    )


@pytest.fixture
def seeded_genes(db_session):
    db_session.add_all(
        [
            GeneDB(symbol='BRCA1'),
            GeneDB(symbol='BRCA2'),
            GeneDB(symbol='TP53'),
        ]
    )
    db_session.flush()


def test_an_upload_keeps_a_grant_made_while_it_ran(
    client, test_pdf, db_session, seeded_genes, test_user
):
    """The upload takes one off in SQL. Taken off the value the request had
    read, it wrote back over an admin's grant committed in between."""
    test_user.max_papers = 2
    db_session.flush()
    # The grant, as another request would commit it: in the table, not in
    # the upload's already-loaded user.
    db_session.execute(
        update(UserDB).where(UserDB.id == test_user.id).values(max_papers=12),
        execution_options={'synchronize_session': False},
    )

    response = client.put(
        '/papers',
        files={'uploaded_file': ('job-1.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )

    assert response.status_code == 201
    db_session.refresh(test_user)
    assert test_user.max_papers == 11


def test_queue_new_paper(client, test_pdf, db_session, seeded_genes):
    count = db_session.scalar(select(func.count(GeneDB.id)))
    assert count == 3
    response = client.put(
        '/papers',
        files={'uploaded_file': ('job-1.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},  # <- add this
    )
    assert response.status_code == 201
    data = response.json()
    assert data['id']  # Paper ID will be generated from content
    assert data['filename'] == 'job-1.pdf'
    assert 'tasks' in data
    assert len(data['tasks']) > 0
    assert all(task['status'] == TaskStatus.PENDING.value for task in data['tasks'])
    _assert_updated_at_recent(data['updated_at'])
    count = db_session.scalar(select(func.count(PaperDB.id)))
    assert count == 1


def test_queue_existing_paper_fails(client, db_session, test_pdf, seeded_genes):
    # Second upload: same content/name triggers conflict
    response = client.put(
        '/papers',
        files={'uploaded_file': ('job-1.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )
    db_session.commit()  # 👈 make first request durable
    response2 = client.put(
        '/papers',
        files={'uploaded_file': ('job-1.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )
    assert response2.status_code == 409
    assert response2.json()['detail'] == 'Paper with this content already exists'


def test_get_paper_success(client, test_pdf, seeded_genes):
    upload_response = client.put(
        '/papers',
        files={'uploaded_file': ('job-1.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )
    assert upload_response.status_code == 201
    data_upload = upload_response.json()
    paper_id = data_upload['id']
    _assert_updated_at_recent(data_upload['updated_at'])
    get_response = client.get(f'/papers/{paper_id}')
    assert get_response.status_code == 200
    data_get = get_response.json()
    assert data_get['id'] == paper_id
    assert data_get['filename'] == 'job-1.pdf'
    assert data_get['gene_symbol'] == 'BRCA1'
    assert 'tasks' in data_get
    assert len(data_get['tasks']) > 0
    _assert_updated_at_recent(data_get['updated_at'])


def test_get_paper_exposes_mondo_components(client, db_session, seeded_paper):
    """Decomposed MONDO/HPO disease components are surfaced on the paper response."""
    seeded_paper.mondo_id = 'MONDO:0020757'
    seeded_paper.mondo_term = 'sporadic hemiplegic migraine'
    seeded_paper.mondo_match_context = {
        'match_type': 'primary_partial',
        'mondo_id': 'MONDO:0020757',
        'term': 'sporadic hemiplegic migraine',
        'agent_reasoning': 'decomposed into two clinical axes',
        'components': [
            {
                'text': 'Recurrent hemiplegic migraine',
                'normalized_text': 'sporadic hemiplegic migraine',
                'role': 'primary',
                'category': 'disease',
                'mapping_status': 'mapped',
                'mapped_ontology': 'MONDO',
                'mondo': {
                    'mondo_id': 'MONDO:0020757',
                    'label': 'sporadic hemiplegic migraine',
                },
                'hpo': None,
                'confidence': 'high',
                'relationship': 'exact',
                'reasoning': 'exact label match',
            },
            {
                'text': 'intractable hypomagnesemia',
                'normalized_text': 'hypomagnesemia',
                'role': 'component',
                'category': 'phenotype',
                'mapping_status': 'mapped',
                'mapped_ontology': 'HPO',
                'mondo': None,
                'hpo': {'id': 'HP:0002917', 'name': 'Hypomagnesemia'},
                'confidence': 'high',
                'relationship': 'exact',
                'reasoning': 'phenotype maps to HPO',
            },
        ],
    }
    db_session.flush()

    response = client.get(f'/papers/{seeded_paper.id}')
    assert response.status_code == 200
    data = response.json()

    # Primary term still flows through the existing mondo field.
    assert data['mondo']['value']['mondo_id'] == 'MONDO:0020757'

    components = data['mondo_components']
    assert len(components) == 2
    primary, secondary = components
    assert primary['role'] == 'primary'
    assert primary['mapped_ontology'] == 'MONDO'
    assert primary['mondo']['mondo_id'] == 'MONDO:0020757'
    assert secondary['role'] == 'component'
    assert secondary['mapped_ontology'] == 'HPO'
    assert secondary['hpo']['id'] == 'HP:0002917'


def test_get_paper_mondo_components_empty_without_context(client, seeded_paper):
    """Papers without MONDO linking return an empty component list, not null."""
    response = client.get(f'/papers/{seeded_paper.id}')
    assert response.status_code == 200
    assert response.json()['mondo_components'] == []


def test_get_paper_not_found(client):
    response = client.get('/papers/999')
    assert response.status_code == 404
    assert response.json()['detail'] == 'Paper not found'


def test_update_paper_metadata(client, test_pdf, db_session, seeded_genes, test_user):
    response = client.put(
        '/papers',
        files={'uploaded_file': ('job-1.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )
    data = response.json()
    paper_id = data['id']
    _assert_updated_at_recent(data['updated_at'])
    response2 = client.patch(
        f'/papers/{paper_id}',
        json={'title': 'Updated Title', 'first_author': 'John Doe'},
    )
    assert response2.status_code == 200
    data2 = response2.json()
    assert data2['title'] == 'Updated Title'
    assert data2['first_author'] == 'John Doe'
    _assert_updated_at_recent(data2['updated_at'])
    response3 = client.patch(
        f'/papers/999',
        json={'title': 'Another Title'},
    )
    assert response3.status_code == 404

    # A human edit note on the disease field stamps a per-field editor snapshot
    # into its evidence block (which must already exist — see _apply_field skip).
    paper_db = db_session.get(PaperDB, paper_id)
    paper_db.disease_name = 'Marfan syndrome'
    paper_db.disease_name_evidence = {
        'value': 'Marfan syndrome',
        'reasoning': 'Stated in abstract',
        'quote': 'a patient with Marfan syndrome',
    }
    db_session.flush()

    response4 = client.patch(
        f'/papers/{paper_id}',
        json={'disease_name_human_edit_note': 'Corrected disease name'},
    )
    assert response4.status_code == 200
    evidence = response4.json()['disease_name_evidence']
    assert evidence['human_edit_note'] == 'Corrected disease name'
    assert evidence['edited_by_user_id'] == test_user.id
    assert evidence['edited_by_name'] == 'Test User'
    assert evidence['edited_at'] is not None

    # A note on an unextracted (null-evidence) disease field is silently skipped
    # rather than producing an invalid note-only block.
    paper_db = db_session.get(PaperDB, paper_id)
    paper_db.disease_inheritance_mode_evidence = None
    db_session.flush()
    response5 = client.patch(
        f'/papers/{paper_id}',
        json={'disease_inheritance_mode_human_edit_note': 'should be ignored'},
    )
    assert response5.status_code == 200
    assert response5.json()['disease_inheritance_mode_evidence'] is None


def test_update_paper_rejects_more_than_two_paper_types(client, test_pdf, seeded_genes):
    response = client.put(
        '/papers',
        files={'uploaded_file': ('job-1.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )
    paper_id = response.json()['id']

    response2 = client.patch(
        f'/papers/{paper_id}',
        json={'paper_types': ['Case Study', 'Case Series']},
    )
    assert response2.status_code == 200
    assert response2.json()['paper_types'] == ['Case Study', 'Case Series']

    response3 = client.patch(
        f'/papers/{paper_id}',
        json={'paper_types': ['Case Study', 'Case Series', 'Cohort Analysis']},
    )
    assert response3.status_code == 422


def test_list_paper(client, test_pdf, seeded_genes):
    response = client.put(
        '/papers',
        files={'uploaded_file': ('job-1.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )
    response2 = client.put(
        '/papers',
        files={
            'uploaded_file': (
                'job-2.pdf',
                io.BytesIO(test_pdf.getvalue().replace(b'9 9', b'10 9')),
                'application/pdf',
            )
        },
        data={'gene_symbol': 'BRCA1'},
    )
    response = client.get('/papers')
    assert response.status_code == 200
    jobs = response.json()
    assert len(jobs) == 2
    for job in jobs:
        _assert_updated_at_recent(job['updated_at'])


def test_list_papers_summarizes_tasks_into_a_status(
    client, test_pdf, db_session, seeded_genes
):
    """The list response carries a status, not the task list it came from.

    Embedding tasks measured at 90.5% of this response in production (9,092
    objects across 95 papers) to render one badge each, so the list view gets
    the summary and the DAG fetches the full list per paper.
    """
    response = client.put(
        '/papers',
        files={'uploaded_file': ('job-1.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )
    response2 = client.put(
        '/papers',
        files={
            'uploaded_file': (
                'job-2.pdf',
                io.BytesIO(test_pdf.getvalue().replace(b'9 9', b'10 9')),
                'application/pdf',
            )
        },
        data={'gene_symbol': 'BRCA1'},
    )
    response = client.get('/papers')
    assert response.status_code == 200
    jobs = response.json()
    assert len(jobs) == 2
    assert all(job['gene_symbol'] == 'BRCA1' for job in jobs)
    # A freshly uploaded paper has one PENDING task (PDF parsing).
    assert all(job['status'] == 'pending' for job in jobs)
    assert all('tasks' not in job for job in jobs)
    # Dropped alongside tasks, and genuinely unread by any list view. An earlier
    # version of this list also held proband_count, which the Streamlit
    # dashboard does read -- see the test below.
    for absent in ('abstract', 'mondo'):
        assert all(absent not in job for job in jobs)
    for job in jobs:
        _assert_updated_at_recent(job['updated_at'])


def test_list_papers_carries_what_the_streamlit_dashboard_renders(
    client, test_pdf, seeded_genes
):
    """GET /papers has two consumers, and #142 only checked one.

    Narrowing the response to PaperSummaryResp was measured against the gene
    table's needs. The Streamlit dashboard reads the same endpoint and renders
    disease, PMID, proband count and last-modified-by, none of which survived --
    so it raised 282 validation errors on every load and nobody noticed, because
    the columns it lost were not the ones being optimised.
    """
    client.put(
        '/papers',
        files={'uploaded_file': ('p.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )

    jobs = client.get('/papers').json()

    assert jobs
    for field in ('disease_name', 'pmid', 'proband_count', 'updated_by'):
        assert all(field in job for job in jobs), field


def test_list_papers_counts_children_without_loading_them(
    client, test_pdf, db_session, seeded_genes
):
    """Counts still land even though the rows behind them are never loaded."""
    client.put(
        '/papers',
        files={'uploaded_file': ('job-1.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )
    job = client.get('/papers').json()[0]

    assert job['patient_count'] == 0
    assert job['variant_count'] == 0
    assert job['patient_variant_occurrences_count'] == 0


def test_list_papers_counts_only_probands_as_probands(
    client, test_pdf, db_session, seeded_genes
):
    """proband_count is its own grouped COUNT with a filter, not patient_count."""
    paper_id = client.put(
        '/papers',
        files={'uploaded_file': ('job-1.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    ).json()['id']
    family = FamilyDB(
        paper_id=paper_id,
        identifier='Family 1',
        identifier_evidence=dict(
            value='Family 1', reasoning='test family', quote='Family 1'
        ),
        consanguinity=False,
        consanguinity_evidence=dict(value=False, reasoning='test family', quote='test'),
    )
    db_session.add(family)
    db_session.flush()
    for identifier, proband_status in (('P1', 'Proband'), ('P2', 'Unknown')):
        fields = _patient_required_fields(identifier)
        fields['proband_status'] = proband_status
        db_session.add(
            PatientDB(
                paper_id=paper_id,
                family_id=family.id,
                identifier=identifier,
                **fields,
            )
        )
    db_session.commit()

    job = next(j for j in client.get('/papers').json() if j['id'] == paper_id)

    assert job['patient_count'] == 2
    assert job['proband_count'] == 1


def test_delete_paper(client, test_pdf, db_session, seeded_genes, test_user):
    response = client.delete(
        f'/papers/999',
    )
    assert response.status_code == 204
    assert (
        db_session.query(DeletionLogDB).filter(DeletionLogDB.entity_id == 999).count()
        == 0
    )

    response2 = client.put(
        '/papers',
        files={'uploaded_file': ('job-1.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )
    paper_id = response2.json()['id']
    response3 = client.delete(
        f'/papers/{paper_id}',
    )
    assert response3.status_code == 204
    result = db_session.execute(select(func.count(PaperDB.id)))
    assert result.scalar_one() == 0

    log_entry = (
        db_session.query(DeletionLogDB)
        .filter(
            DeletionLogDB.entity_type == 'paper', DeletionLogDB.entity_id == paper_id
        )
        .one()
    )
    assert log_entry.paper_id == paper_id
    assert log_entry.deleted_by_user_id == test_user.id

    # The paper no longer exists, but its own deletion entry must stay visible.
    log_response = client.get(f'/papers/{paper_id}/deletion-log')
    assert log_response.status_code == 200
    assert [row['entity_type'] for row in log_response.json()] == ['paper']


def test_search_genes_by_prefix(client, seeded_genes):
    # Test searching for genes starting with 'BR'
    response = client.get('/genes/search?prefix=BR')
    assert response.status_code == 200
    genes = response.json()
    assert len(genes) == 2
    assert all(gene['symbol'].startswith('BR') for gene in genes)
    symbols = {gene['symbol'] for gene in genes}
    assert symbols == {'BRCA1', 'BRCA2'}


def test_search_genes_by_prefix_single_result(client, seeded_genes):
    # Test searching for genes starting with 'TP'
    response = client.get('/genes/search?prefix=TP')
    assert response.status_code == 200
    genes = response.json()
    assert len(genes) == 1
    assert genes[0]['symbol'] == 'TP53'


def test_search_genes_by_prefix_no_match(client, seeded_genes):
    # Test searching for genes with no matches
    response = client.get('/genes/search?prefix=XYZ')
    assert response.status_code == 200
    genes = response.json()
    assert len(genes) == 0


@pytest.fixture
def seeded_paper(db_session):
    gene = GeneDB(symbol='BRCA1')
    db_session.add(gene)
    db_session.flush()
    paper = PaperDB(
        content_hash='abc123',
        gene_id=gene.id,
        filename='test.pdf',
    )
    db_session.add(paper)
    db_session.flush()
    # Create default family for tests
    family = FamilyDB(
        paper_id=paper.id,
        identifier='Family 1',
        identifier_evidence=dict(
            value='Family 1', reasoning='test family', quote='Family 1'
        ),
        consanguinity=False,
        consanguinity_evidence=dict(value=False, reasoning='test family', quote='test'),
    )
    db_session.add(family)
    db_session.flush()
    paper.default_family_id = family.id
    return paper


def test_get_patients_empty(client, seeded_paper):
    response = client.get(f'/papers/{seeded_paper.id}/individuals')
    assert response.status_code == 200
    assert response.json() == []


def _patient_required_fields(identifier: str = 'P1') -> dict:
    return dict(
        proband_status='Unknown',
        sex='Unknown',
        country_of_origin='Unknown',
        race='Unknown',
        ethnicity='Unknown',
        affected_status='Unknown',
        identifier_evidence=dict(
            value=identifier, reasoning='test evidence', quote='test context'
        ),
        proband_status_evidence=dict(
            value='Unknown', reasoning='test evidence', quote='test context'
        ),
        sex_evidence=dict(
            value='Unknown', reasoning='test evidence', quote='test context'
        ),
        age_diagnosis_evidence=dict(
            value=None, reasoning='test evidence', quote='test context'
        ),
        age_report_evidence=dict(
            value=None, reasoning='test evidence', quote='test context'
        ),
        age_death_evidence=dict(
            value=None, reasoning='test evidence', quote='test context'
        ),
        country_of_origin_evidence=dict(
            value='Unknown', reasoning='test evidence', quote='test context'
        ),
        race_evidence=dict(
            value='Unknown', reasoning='test evidence', quote='test context'
        ),
        ethnicity_evidence=dict(
            value='Unknown', reasoning='test evidence', quote='test context'
        ),
        affected_status_evidence=dict(
            value='Unknown', reasoning='test evidence', quote='test context'
        ),
        family_assignment_evidence=dict(
            value='Family 1', reasoning='test evidence', quote='test context'
        ),
    )


def test_get_patients_returns_ordered_by_position(client, db_session, seeded_paper):
    # Get the default family created in seeded_paper fixture
    family = db_session.query(FamilyDB).filter_by(paper_id=seeded_paper.id).first()
    # Insert patients in order (they'll get auto-incrementing IDs)
    db_session.add(
        PatientDB(
            paper_id=seeded_paper.id,
            family_id=family.id,
            identifier='P3',
            **_patient_required_fields('P3'),
        )
    )
    db_session.add(
        PatientDB(
            paper_id=seeded_paper.id,
            family_id=family.id,
            identifier='P1',
            **_patient_required_fields('P1'),
        )
    )
    db_session.add(
        PatientDB(
            paper_id=seeded_paper.id,
            family_id=family.id,
            identifier='P2',
            **_patient_required_fields('P2'),
        )
    )
    db_session.flush()

    response = client.get(f'/papers/{seeded_paper.id}/individuals')
    assert response.status_code == 200
    patients = response.json()
    assert len(patients) == 3
    # Verify ordering by ID (insertion order) - patients get auto-incrementing IDs
    patient_ids = [p['id'] for p in patients]
    assert patient_ids == sorted(patient_ids)  # IDs should be in ascending order
    assert [p['identifier'] for p in patients] == ['P3', 'P1', 'P2']


def test_get_patients_paper_not_found(client):
    response = client.get('/papers/999/individuals')
    assert response.status_code == 404
    assert response.json()['detail'] == 'Paper not found'


def test_get_figures_lists_each_described_figure_main_text_first(
    client, db_session, seeded_paper
):
    """One entry per described figure with its kinds and the anchor the
    agents cite. image_id is the Docling picture index (the N of figure-N), so
    the image is documents/{id}/{main,supplement}/images/N.png."""
    db_session.add_all(
        [
            FigureDescriptionDB(
                paper_id=seeded_paper.id,
                image_id=4,
                kinds=['Pedigree'],
                description='ped',
                is_supplement=True,
            ),
            FigureDescriptionDB(
                paper_id=seeded_paper.id,
                image_id=2,
                kinds=['Chromatogram', 'Gel'],
                caption='Figure 2. Sanger traces of the proband.',
                caption_source=CaptionSource.MODEL_CHOSEN,
                description='traces',
            ),
        ]
    )
    db_session.flush()

    resp = client.get(f'/papers/{seeded_paper.id}/figures').json()

    assert [(f['anchor'], f['kinds']) for f in resp] == [
        ('figure-2', ['Chromatogram', 'Gel']),
        ('supp-figure-4', ['Pedigree']),
    ]
    assert resp[0]['caption'] == 'Figure 2. Sanger traces of the proband.'
    assert resp[0]['caption_source'] == 'Model chose'
    assert resp[1]['caption'] is None  # nothing gave it a legend
    assert resp[1]['caption_source'] is None
    assert resp[1]['image_id'] == 4
    assert resp[1]['is_supplement'] is True
    assert resp[1]['description'] == 'ped'
    assert resp[1]['image_url'] == str(
        document_image_path(seeded_paper.id, 4, supplement=True)
    )


def test_get_figures_is_empty_without_described_figures(client, seeded_paper):
    assert client.get(f'/papers/{seeded_paper.id}/figures').json() == []
    assert client.get('/papers/999999/figures').status_code == 404


def test_get_patients_returns_stored_citations(client, db_session, seeded_paper):
    """A stored evidence dict carrying citations comes back through the response
    model unchanged; blocks stored before the field existed come back with []."""
    family = db_session.query(FamilyDB).filter_by(paper_id=seeded_paper.id).first()
    fields = _patient_required_fields('P1')
    fields['sex_evidence'] = dict(
        value='Unknown',
        reasoning='test evidence',
        citations=[dict(anchor='table-1-row-2', quote='F')],
    )
    db_session.add(
        PatientDB(
            paper_id=seeded_paper.id, family_id=family.id, identifier='P1', **fields
        )
    )
    db_session.flush()

    patient = client.get(f'/papers/{seeded_paper.id}/individuals').json()[0]

    assert patient['sex_evidence']['citations'] == [
        {'anchor': 'table-1-row-2', 'quote': 'F'}
    ]
    assert patient['identifier_evidence']['citations'] == []


def test_update_patient_with_human_edit_note(
    client, db_session, seeded_paper, test_user
):
    """Test updating a patient with human_edit_note on evidence."""
    # Get the default family created in seeded_paper fixture
    family = db_session.query(FamilyDB).filter_by(paper_id=seeded_paper.id).first()
    # Create a patient
    patient = PatientDB(
        paper_id=seeded_paper.id,
        family_id=family.id,
        identifier='P1',
        **_patient_required_fields('P1'),
    )
    db_session.add(patient)
    db_session.flush()
    patient_id = patient.id

    # Update patient with evidence notes
    response = client.patch(
        f'/papers/{seeded_paper.id}/individuals/{patient_id}',
        json={
            'identifier_human_edit_note': 'This is a human note about identifier',
            'proband_status_human_edit_note': 'Proband confirmed by clinician',
        },
    )
    assert response.status_code == 200
    resp_json = response.json()

    # Verify the evidence notes were set in the response
    assert (
        resp_json['identifier_evidence']['human_edit_note']
        == 'This is a human note about identifier'
    )
    assert (
        resp_json['proband_status_evidence']['human_edit_note']
        == 'Proband confirmed by clinician'
    )
    # Other evidence should have null notes (only the specified ones were updated)
    assert resp_json['sex_evidence']['human_edit_note'] is None

    # The edited field's evidence block carries a per-field editor snapshot...
    identifier_evidence = resp_json['identifier_evidence']
    assert identifier_evidence['edited_by_user_id'] == test_user.id
    assert identifier_evidence['edited_by_name'] == 'Test User'
    assert identifier_evidence['edited_at'] is not None
    # ...while untouched fields stay unattributed.
    assert resp_json['sex_evidence']['edited_by_user_id'] is None
    assert resp_json['sex_evidence']['edited_by_name'] is None


def test_patient_field_edit_history_is_append_only_and_cascades_on_delete(
    client, db_session, seeded_paper, test_user
):
    """Each *_human_edit_note patch appends a row to the edits table (not an
    upsert), the response always reflects only the latest one, and deleting
    the patient cascades its edit history away."""
    family = db_session.query(FamilyDB).filter_by(paper_id=seeded_paper.id).first()
    patient = PatientDB(
        paper_id=seeded_paper.id,
        family_id=family.id,
        identifier='P1',
        **_patient_required_fields('P1'),
    )
    db_session.add(patient)
    db_session.flush()
    patient_id = patient.id

    for note in ('First note', 'Second note'):
        response = client.patch(
            f'/papers/{seeded_paper.id}/individuals/{patient_id}',
            json={'identifier_human_edit_note': note},
        )
        assert response.status_code == 200

    resp_json = response.json()
    assert resp_json['identifier_evidence']['human_edit_note'] == 'Second note'
    assert resp_json['identifier_evidence']['edited_by_user_id'] == test_user.id

    edit_rows = (
        db_session.query(EditDB)
        .filter(EditDB.patient_id == patient_id, EditDB.field_name == 'identifier')
        .order_by(EditDB.edited_at)
        .all()
    )
    assert len(edit_rows) == 2, 'each patch should append, not overwrite, a row'

    response = client.delete(f'/papers/{seeded_paper.id}/individuals/{patient_id}')
    assert response.status_code == 204
    remaining = db_session.query(EditDB).filter(EditDB.patient_id == patient_id).count()
    assert remaining == 0, 'deleting the patient should cascade its edit history away'


def test_edited_by_reflects_current_deactivation_state(
    client, db_session, seeded_paper, test_user
):
    """Attribution is resolved live from the user row, not frozen at edit
    time -- deactivating the editor afterward should surface on their past
    edits without needing to re-edit anything."""
    family = db_session.query(FamilyDB).filter_by(paper_id=seeded_paper.id).first()
    patient = PatientDB(
        paper_id=seeded_paper.id,
        family_id=family.id,
        identifier='P1',
        **_patient_required_fields('P1'),
    )
    db_session.add(patient)
    db_session.flush()
    patient_id = patient.id

    response = client.patch(
        f'/papers/{seeded_paper.id}/individuals/{patient_id}',
        json={'identifier_human_edit_note': 'A note'},
    )
    assert response.status_code == 200
    assert response.json()['identifier_evidence']['edited_by_is_active'] is True

    test_user.is_active = False
    db_session.flush()

    response = client.get(f'/papers/{seeded_paper.id}/individuals')
    patient_resp = next(p for p in response.json() if p['id'] == patient_id)
    evidence = patient_resp['identifier_evidence']
    assert evidence['edited_by_name'] == 'Test User'
    assert evidence['edited_by_is_active'] is False


def test_update_patient_rejects_wrong_paper_scope(client, db_session, seeded_paper):
    other_paper = PaperDB(
        content_hash='other-paper',
        gene_id=seeded_paper.gene_id,
        filename='other.pdf',
    )
    db_session.add(other_paper)
    db_session.flush()

    other_family = FamilyDB(
        paper_id=other_paper.id,
        identifier='Other Family',
        identifier_evidence=dict(
            value='Other Family', reasoning='test family', quote='Other Family'
        ),
        consanguinity=False,
        consanguinity_evidence=dict(value=False, reasoning='test family', quote='test'),
    )
    db_session.add(other_family)
    db_session.flush()

    patient = PatientDB(
        paper_id=other_paper.id,
        family_id=other_family.id,
        identifier='P-other',
        **_patient_required_fields('P-other'),
    )
    db_session.add(patient)
    db_session.flush()

    response = client.patch(
        f'/papers/{seeded_paper.id}/individuals/{patient.id}',
        json={'identifier': 'Wrongly scoped edit'},
    )

    assert response.status_code == 404
    assert response.json()['detail'] == 'Individual not found'
    db_session.refresh(patient)
    assert patient.identifier == 'P-other'


def test_get_variants_harmonized_and_enriched(client, db_session, seeded_paper):
    # Create a variant with evidence blocks
    variant = VariantDB(
        paper_id=seeded_paper.id,
        transcript='NM_007294.3',
        protein_accession='NP_009225.1',
        genomic_accession='NC_000017.11',
        lrg_accession=None,
        gene_accession='NG_005905.2',
        genomic_coordinates='17:41196312',
        genome_build='GRCh38',
        rsid='rs80357906',
        caid='CA123456',
        hgvs_c='c.68_69delAG',
        hgvs_p='p.Glu23ValfsTer17',
        hgvs_g='g.41196312_41196313delAG',
        variant_type='Frameshift Deletion',
        functional_evidence=True,
        main_focus=True,
        # Stored JSON: transcript carries the new citations key; the rest are
        # legacy rows still holding the retired quote key, which must load.
        transcript_evidence={
            'value': 'NM_007294.3',
            'reasoning': 'test',
            'citations': [{'anchor': 'paragraph-1', 'quote': 'test'}],
        },
        protein_accession_evidence={
            'value': 'NP_009225.1',
            'reasoning': 'test',
            'quote': 'test',
        },
        genomic_accession_evidence={
            'value': 'NC_000017.11',
            'reasoning': 'test',
            'quote': 'test',
        },
        lrg_accession_evidence={'value': None, 'reasoning': 'test'},
        gene_accession_evidence={
            'value': 'NG_005905.2',
            'reasoning': 'test',
            'quote': 'test',
        },
        genomic_coordinates_evidence={
            'value': '17:41196312',
            'reasoning': 'test',
            'quote': 'test',
        },
        genome_build_evidence={'value': 'GRCh38', 'reasoning': 'test', 'quote': 'test'},
        rsid_evidence={'value': 'rs80357906', 'reasoning': 'test', 'quote': 'test'},
        caid_evidence={'value': 'CA123456', 'reasoning': 'test', 'quote': 'test'},
        variant_evidence={
            'value': 'c.68_69delAG',
            'reasoning': 'test',
            'quote': 'test',
        },
        hgvs_c_evidence={'value': 'c.68_69delAG', 'reasoning': 'test', 'quote': 'test'},
        hgvs_p_evidence={
            'value': 'p.Glu23ValfsTer17',
            'reasoning': 'test',
            'quote': 'test',
        },
        hgvs_g_evidence={
            'value': 'g.41196312_41196313delAG',
            'reasoning': 'test',
            'quote': 'test',
        },
        variant_type_evidence={
            'value': 'Frameshift Deletion',
            'reasoning': 'test',
            'quote': 'test',
        },
        functional_evidence_evidence={
            'value': True,
            'reasoning': 'test',
            'quote': 'test',
        },
        main_focus_evidence={
            'value': True,
            'reasoning': 'test',
            'quote': 'test',
            'citations': [{'anchor': 'table-1-row-2', 'quote': 'test'}],
        },
    )
    db_session.add(variant)
    db_session.flush()

    # Create harmonized variant
    harmonized = HarmonizedVariantDB(
        variant_id=variant.id,
        gnomad_style_coordinates='17:41196312:AG:A',
        rsid='rs80357906',
        caid='CA123456',
        hgvs_c='c.68_69delAG',
        hgvs_p='p.Glu23ValfsTer17',
        hgvs_g='g.41196312_41196313delAG',
        reasoning='Successfully harmonized to gnomAD coordinates',
    )
    db_session.add(harmonized)
    db_session.flush()

    # Create enriched variant
    enriched = AnnotatedVariantDB(
        variant_id=variant.id,
        clinvar_variation_id='55601',
        pathogenicity='Pathogenic',
        submissions=15,
        stars=3,
        exon='1/24',
        intron='1/23',
        revel=0.89,
        alphamissense_class='likely_pathogenic',
        alphamissense_score=0.75,
        spliceai={'max_score': 0.2, 'effect_type': 'DS_DG', 'position': -7},
        gnomad_style_coordinates='17:41196312:AG:A',
        rsid='rs80357906',
        caid='CA123456',
        gnomad_top_level_af=0.0001,
        gnomad_popmax_af=0.0003,
        gnomad_popmax_population='eas',
    )
    db_session.add(enriched)
    db_session.commit()

    # Get variants for the paper
    response = client.get(f'/papers/{seeded_paper.id}/variants')
    assert response.status_code == 200
    variants = response.json()
    assert len(variants) == 1

    v = variants[0]
    # Check basic variant data
    assert v['transcript'] == 'NM_007294.3'
    assert v['variant_type'] == 'Frameshift Deletion'
    assert v['main_focus'] is True

    # Check evidence block structure
    assert v['transcript_evidence']['value'] == 'NM_007294.3'
    assert v['transcript_evidence']['reasoning'] == 'test'
    assert v['transcript_evidence']['citations'] == [
        {'anchor': 'paragraph-1', 'quote': 'test'}
    ]

    # Check main_focus evidence: the retired quote key is not served, the
    # citations are
    assert v['main_focus_evidence']['value'] is True
    assert v['main_focus_evidence']['reasoning'] == 'test'
    assert v['main_focus_evidence']['citations'] == [
        {'anchor': 'table-1-row-2', 'quote': 'test'}
    ]
    assert 'quote' not in v['main_focus_evidence']
    # A legacy row with only the quote key still loads, with no citations
    assert v['protein_accession_evidence']['citations'] == []
    assert 'quote' not in v['protein_accession_evidence']

    # Check harmonized data (wrapped in ReasoningBlock)
    assert v['harmonized_variant'] is not None
    assert v['harmonized_variant']['value'] is not None
    assert (
        v['harmonized_variant']['value']['gnomad_style_coordinates']
        == '17:41196312:AG:A'
    )
    assert v['harmonized_variant']['value']['rsid'] == 'rs80357906'
    assert v['harmonized_variant']['value']['caid'] == 'CA123456'
    assert (
        v['harmonized_variant']['reasoning']
        == 'Successfully harmonized to gnomAD coordinates'
    )

    # Check enriched data
    assert v['annotated_variant'] is not None
    assert v['annotated_variant']['clinvar_variation_id'] == '55601'
    assert v['annotated_variant']['pathogenicity'] == 'Pathogenic'
    assert v['annotated_variant']['submissions'] == 15
    assert v['annotated_variant']['stars'] == 3
    assert v['annotated_variant']['exon'] == '1/24'
    assert v['annotated_variant']['intron'] == '1/23'
    assert v['annotated_variant']['revel'] == 0.89
    assert v['annotated_variant']['alphamissense_class'] == 'likely_pathogenic'
    assert v['annotated_variant']['alphamissense_score'] == 0.75
    assert v['annotated_variant']['spliceai'] == {
        'max_score': 0.2,
        'effect_type': 'DS_DG',
        'position': -7,
    }
    assert v['annotated_variant']['gnomad_top_level_af'] == 0.0001
    assert v['annotated_variant']['gnomad_popmax_af'] == 0.0003
    assert v['annotated_variant']['gnomad_popmax_population'] == 'eas'


def _ev(value: object = None, quote: str | None = 'test') -> dict:
    """Minimal evidence_block JSON stub for the variant fixture."""
    d: dict = {'value': value, 'reasoning': 'test'}
    if quote is not None and value is not None:
        d['citations'] = [{'anchor': 'paragraph-1', 'quote': quote}]
    return d


def _create_patient_variant_occurrence(
    db_session,
    paper: PaperDB,
    variant: VariantDB,
    disease_name: str | None = 'test disease',
    patient: PatientDB | None = None,
) -> PatientVariantOccurrenceDB:
    if patient is None:
        patient_number = db_session.scalar(select(func.count(PatientDB.id))) + 1
        patient_identifier = f'PVO Test Patient {patient_number}'
        patient = PatientDB(
            paper_id=paper.id,
            family_id=paper.default_family_id,
            identifier=patient_identifier,
            **_patient_required_fields(patient_identifier),
        )
        db_session.add(patient)
        db_session.flush()

    occurrence = PatientVariantOccurrenceDB(
        paper_id=paper.id,
        patient_id=patient.id,
        variant_id=variant.id,
        zygosity='Heterozygous',
        zygosity_evidence=_ev('Heterozygous'),
        inheritance='Dominant',
        inheritance_evidence=_ev('Dominant'),
        variant_inheritance='Unknown',
        variant_inheritance_evidence=_ev('Unknown'),
        testing_methods=['Sanger Sequencing'],
        testing_methods_evidence=[_ev('Sanger Sequencing')],
        disease_name=disease_name,
        disease_name_evidence=_ev(disease_name) if disease_name is not None else None,
    )
    db_session.add(occurrence)
    db_session.flush()
    return occurrence


def _create_variant(db_session, paper: PaperDB, variant_str: str) -> VariantDB:
    """A bare VariantDB for tests that just need a distinct variant_id to
    link occurrences to (e.g. compound-het pairing), without the
    harmonized/annotated rows seeded_variant/seeded_unharmonized_variant
    also set up."""
    variant = VariantDB(
        paper_id=paper.id,
        variant=variant_str,
        variant_type='Missense',
        functional_evidence=False,
        main_focus=False,
        transcript_evidence=_ev(),
        protein_accession_evidence=_ev(),
        genomic_accession_evidence=_ev(),
        lrg_accession_evidence=_ev(),
        gene_accession_evidence=_ev(),
        genomic_coordinates_evidence=_ev(),
        genome_build_evidence=_ev(),
        rsid_evidence=_ev(),
        caid_evidence=_ev(),
        variant_evidence=_ev(variant_str),
        hgvs_c_evidence=_ev(),
        hgvs_p_evidence=_ev(),
        hgvs_g_evidence=_ev(),
        variant_type_evidence=_ev('Missense'),
        functional_evidence_evidence=_ev(False),
        main_focus_evidence=_ev(False),
    )
    db_session.add(variant)
    db_session.flush()
    return variant


@pytest.fixture
def seeded_variant(db_session, seeded_paper):
    """Create a variant with a harmonized variant for PATCH tests."""
    variant = VariantDB(
        paper_id=seeded_paper.id,
        variant='c.68_69delAG',
        transcript='NM_007294.3',
        genome_build='GRCh38',
        rsid='rs80357906',
        hgvs_c='c.68_69delAG',
        hgvs_p='p.Glu23ValfsTer17',
        variant_type='Frameshift Deletion',
        functional_evidence=True,
        main_focus=False,
        transcript_evidence=_ev('NM_007294.3'),
        protein_accession_evidence=_ev(),
        genomic_accession_evidence=_ev(),
        lrg_accession_evidence=_ev(),
        gene_accession_evidence=_ev(),
        genomic_coordinates_evidence=_ev(),
        genome_build_evidence=_ev('GRCh38'),
        rsid_evidence=_ev('rs80357906'),
        caid_evidence=_ev(),
        variant_evidence=_ev('c.68_69delAG'),
        hgvs_c_evidence=_ev('c.68_69delAG'),
        hgvs_p_evidence=_ev('p.Glu23ValfsTer17'),
        hgvs_g_evidence=_ev(),
        variant_type_evidence=_ev('Frameshift Deletion'),
        functional_evidence_evidence=_ev(True),
        main_focus_evidence=_ev(False),
    )
    db_session.add(variant)
    db_session.flush()
    harmonized = HarmonizedVariantDB(
        variant_id=variant.id,
        gnomad_style_coordinates='17:41196312:AG:A',
        rsid='rs80357906',
        hgvs_c='c.68_69delAG',
        hgvs_p='p.Glu23ValfsTer17',
        reasoning='Harmonized via VariantValidator',
    )
    db_session.add(harmonized)
    db_session.flush()
    db_session.add(
        AnnotatedVariantDB(
            variant_id=variant.id,
            pathogenicity='Pathogenic',
            submissions=3,
            stars=2,
            gnomad_top_level_af=0.0001,
        )
    )
    db_session.flush()
    return variant


@pytest.fixture
def seeded_unharmonized_variant(db_session, seeded_paper):
    """Create a variant without a harmonized variant row for PATCH tests."""
    variant = VariantDB(
        paper_id=seeded_paper.id,
        variant='c.100A>G',
        transcript='NM_000000.1',
        genome_build='GRCh38',
        hgvs_c='c.100A>G',
        hgvs_p='p.Lys34Arg',
        variant_type='Missense',
        functional_evidence=False,
        main_focus=False,
        transcript_evidence=_ev('NM_000000.1'),
        protein_accession_evidence=_ev(),
        genomic_accession_evidence=_ev(),
        lrg_accession_evidence=_ev(),
        gene_accession_evidence=_ev(),
        genomic_coordinates_evidence=_ev(),
        genome_build_evidence=_ev('GRCh38'),
        rsid_evidence=_ev(),
        caid_evidence=_ev(),
        variant_evidence=_ev('c.100A>G'),
        hgvs_c_evidence=_ev('c.100A>G'),
        hgvs_p_evidence=_ev('p.Lys34Arg'),
        hgvs_g_evidence=_ev(),
        variant_type_evidence=_ev('Missense'),
        functional_evidence_evidence=_ev(False),
        main_focus_evidence=_ev(False),
    )
    db_session.add(variant)
    db_session.flush()
    return variant


def test_update_variant_extracted_fields(client, seeded_paper, seeded_variant):
    """PATCH variant_type, functional_evidence, and main_focus."""
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={
            'variant_type': 'Frameshift',
            'functional_evidence': False,
            'main_focus': True,
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data['variant_type'] == 'Frameshift'
    assert data['functional_evidence'] is False
    assert data['main_focus'] is True
    # Untouched fields remain
    assert data['transcript'] == 'NM_007294.3'


def test_update_variant_harmonized_fields(
    client, seeded_paper, seeded_variant, test_user
):
    """PATCH harmonized variant fields through the variant endpoint."""
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={
            'harmonized_variant': {
                'hgvs_g': 'g.41196312_41196313del',
                'caid': 'CA999999',
            },
        },
    )
    assert response.status_code == 200
    data = response.json()
    hv = data['harmonized_variant']['value']
    assert hv['hgvs_g'] == 'g.41196312_41196313del'
    assert hv['caid'] == 'CA999999'
    # Other harmonized fields preserved
    assert hv['rsid'] == 'rs80357906'
    assert hv['hgvs_c'] == 'c.68_69delAG'
    # Harmonized edits surface entity-level attribution on the harmonized block.
    assert hv['updated_by_user_id'] == test_user.id
    assert hv['updated_by']['name'] == 'Test User'


def test_update_variant_harmonized_field_records_edit_history(
    client, db_session, seeded_paper, seeded_variant, test_user
):
    """Editing a harmonized field records an edits-table row keyed by
    harmonized_variant_id, and surfaces as the shared block's
    edited_by attribution -- what EvidencePopover's "edited by curator"
    warning keys off of."""
    hv_id = seeded_variant.harmonized_variant.id
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={
            'harmonized_variant': {
                'caid': 'CA999999',
                'human_edit_note': 'Registry lookup by hand',
            }
        },
    )
    assert response.status_code == 200
    block = response.json()['harmonized_variant']
    assert 'manually_entered' not in block
    assert block['edited_by_name'] == 'Test User'
    assert block['edited_at'] is not None
    # The block says the variant was edited; field_edits says which field,
    # so the panel marks the CAID row alone and not all six.
    field_edits = block['value']['field_edits']
    assert list(field_edits) == ['caid']
    assert field_edits['caid']['edited_by_name'] == 'Test User'
    assert field_edits['caid']['edited_at'] is not None
    assert field_edits['caid']['human_edit_note'] == 'Registry lookup by hand'

    edit_rows = (
        db_session.query(EditDB)
        .filter(EditDB.harmonized_variant_id == hv_id, EditDB.field_name == 'caid')
        .all()
    )
    assert len(edit_rows) == 1
    assert edit_rows[0].old_value is None  # seeded_variant's harmonized caid was unset
    assert edit_rows[0].note == 'Registry lookup by hand'


def test_update_variant_harmonized_edit_queues_annotation(
    client, db_session, seeded_paper, seeded_variant
):
    """A changed harmonized value clears the annotations looked up from the
    old one and queues the lookup again, for that variant alone; saving the
    value a field already has does neither."""

    def annotation_tasks():
        return (
            db_session.query(TaskDB)
            .filter(
                TaskDB.paper_id == seeded_paper.id,
                TaskDB.type == TaskType.VARIANT_ANNOTATION,
            )
            .all()
        )

    url = f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}'
    assert (
        client.patch(
            url, json={'harmonized_variant': {'rsid': 'rs80357906'}}
        ).status_code
        == 200
    )  # already this value
    assert annotation_tasks() == []

    assert (
        client.patch(url, json={'harmonized_variant': {'caid': 'CA999999'}}).status_code
        == 200
    )
    [task] = annotation_tasks()
    assert task.variant_id == seeded_variant.id
    assert task.status == TaskStatus.PENDING
    assert task.skip_successors is True


def test_update_variant_harmonized_unchanged_value_records_no_edit(
    client, db_session, seeded_paper, seeded_variant
):
    """Re-saving a field's existing value is not an edit -- no history row,
    no warning."""
    hv_id = seeded_variant.harmonized_variant.id
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={'harmonized_variant': {'rsid': 'rs80357906'}},  # already this value
    )
    assert response.status_code == 200
    assert response.json()['harmonized_variant']['edited_at'] is None
    assert (
        db_session.query(EditDB).filter(EditDB.harmonized_variant_id == hv_id).count()
        == 0
    )


def test_update_variant_harmonized_edit_history_cascades_with_variant(
    client, db_session, seeded_paper, seeded_variant
):
    """Deleting the variant (and its harmonized row) cascades its edit
    history away, same guarantee as every other entity's edits rows."""
    hv_id = seeded_variant.harmonized_variant.id
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={'harmonized_variant': {'caid': 'CA999999'}},
    )
    assert response.status_code == 200
    assert (
        db_session.query(EditDB).filter(EditDB.harmonized_variant_id == hv_id).count()
        == 1
    )

    response = client.delete(f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}')
    assert response.status_code == 204
    assert (
        db_session.query(EditDB).filter(EditDB.harmonized_variant_id == hv_id).count()
        == 0
    )


def test_update_variant_human_edit_note(client, seeded_paper, seeded_variant):
    """PATCH with a human edit note on an evidence block."""
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={
            'variant_type': 'Frameshift',
            'variant_type_human_edit_note': 'Reclassified by curator',
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data['variant_type'] == 'Frameshift'
    assert data['variant_type_evidence']['human_edit_note'] == 'Reclassified by curator'


def test_update_variant_not_found(client, seeded_paper):
    """404 for nonexistent variant id."""
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/999',
        json={'variant_type': 'Missense'},
    )
    assert response.status_code == 404


def test_update_variant_partial(client, seeded_paper, seeded_variant):
    """Partial PATCH only changes the specified fields."""
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={'main_focus': True},
    )
    assert response.status_code == 200
    data = response.json()
    assert data['main_focus'] is True
    assert data['variant_type'] == 'Frameshift Deletion'
    assert data['functional_evidence'] is True


@pytest.mark.parametrize(
    'field',
    ['variant_type', 'functional_evidence', 'main_focus'],
)
def test_update_variant_rejects_null_non_nullable_fields(
    client, seeded_paper, seeded_variant, field
):
    """PATCH rejects explicit null for non-nullable VariantDB columns."""
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={field: None},
    )
    assert response.status_code == 422


def test_update_variant_edit_harmonized_clears_enrichment(
    client, db_session, seeded_paper, seeded_variant
):
    """Editing a harmonized field deletes the downstream enriched row."""
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={'harmonized_variant': {'hgvs_g': 'g.41196312_41196313del'}},
    )
    assert response.status_code == 200
    assert response.json()['annotated_variant'] is None
    # Row is actually gone, not just hidden from the response.
    remaining = (
        db_session.query(AnnotatedVariantDB)
        .filter(AnnotatedVariantDB.variant_id == seeded_variant.id)
        .count()
    )
    assert remaining == 0


def test_update_variant_edit_harmonized_hgvs_p_also_clears_enrichment(
    client, seeded_paper, seeded_variant
):
    """Uniform sibling treatment: editing hgvs_p (currently not an enrichment
    lookup input) still clears enrichment, so a future lookup that starts
    reading hgvs_p cannot silently produce stale annotations.
    """
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={'harmonized_variant': {'hgvs_p': 'p.Glu23Ter'}},
    )
    assert response.status_code == 200
    assert response.json()['annotated_variant'] is None


def test_update_variant_edit_harmonized_preserves_reasoning(
    client, seeded_paper, seeded_variant
):
    """A harmonized-field edit leaves the LLM reasoning untouched: it is the
    agent's explanation of its original choices and must remain auditable.
    The curator's rationale goes into human_edit_note fields instead.
    """
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={'harmonized_variant': {'caid': 'CA999999'}},
    )
    assert response.status_code == 200
    assert (
        response.json()['harmonized_variant']['reasoning']
        == 'Harmonized via VariantValidator'
    )


def test_update_variant_edit_extracted_only_preserves_derived(
    client, seeded_paper, seeded_variant
):
    """Editing variant_type / functional_evidence / main_focus leaves
    harmonized reasoning and enrichment untouched (assumption A1).
    """
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={'variant_type': 'Frameshift', 'main_focus': True},
    )
    assert response.status_code == 200
    data = response.json()
    assert data['annotated_variant'] is not None
    assert data['annotated_variant']['pathogenicity'] == 'Pathogenic'
    assert data['harmonized_variant']['reasoning'] == 'Harmonized via VariantValidator'


def test_update_variant_edit_only_note_preserves_derived(
    client, seeded_paper, seeded_variant
):
    """PATCHing only a human_edit_note does not invalidate any derived data."""
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={'variant_type_human_edit_note': 'Reviewed'},
    )
    assert response.status_code == 200
    data = response.json()
    assert data['annotated_variant'] is not None
    assert data['harmonized_variant']['reasoning'] == 'Harmonized via VariantValidator'


def test_update_variant_rejects_old_flat_harmonized_shape(
    client, seeded_paper, seeded_variant
):
    """Old top-level harmonized_* fields are rejected instead of ignored."""
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={'harmonized_hgvs_g': 'g.41196312_41196313del'},
    )
    assert response.status_code == 422


def test_update_variant_rejects_null_harmonized_variant(
    client, seeded_paper, seeded_variant
):
    """Omitting harmonized_variant is allowed, but explicit null is not."""
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={'harmonized_variant': None},
    )
    assert response.status_code == 422


def test_update_variant_clears_nested_harmonized_field(
    client, seeded_paper, seeded_variant
):
    """Nested harmonized fields may be explicitly cleared with null."""
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}',
        json={'harmonized_variant': {'hgvs_p': None}},
    )
    assert response.status_code == 200
    hv = response.json()['harmonized_variant']['value']
    assert hv['hgvs_p'] is None
    assert hv['rsid'] == 'rs80357906'
    assert hv['hgvs_c'] == 'c.68_69delAG'


def test_enqueue_all_instances_for_splatted_task(client, seeded_paper, db_session):
    """Test re-enqueueing a splatted task with no entity IDs re-queues all instances."""
    # Create families and splatted tasks
    family1 = FamilyDB(
        paper_id=seeded_paper.id,
        identifier='fam1',
        identifier_evidence={},
        consanguinity=False,
        consanguinity_evidence={},
    )
    family2 = FamilyDB(
        paper_id=seeded_paper.id,
        identifier='fam2',
        identifier_evidence={},
        consanguinity=False,
        consanguinity_evidence={},
    )
    db_session.add_all([family1, family2])
    db_session.flush()

    # Create per-family tasks and mark them as completed
    task1 = TaskDB(
        paper_id=seeded_paper.id,
        type=TaskType.SEGREGATION_EVIDENCE_EXTRACTION,
        family_id=family1.id,
        status=TaskStatus.COMPLETED,
    )
    task2 = TaskDB(
        paper_id=seeded_paper.id,
        type=TaskType.SEGREGATION_EVIDENCE_EXTRACTION,
        family_id=family2.id,
        status=TaskStatus.COMPLETED,
    )
    db_session.add_all([task1, task2])
    db_session.commit()

    # Re-enqueue without entity IDs - should reset all instances to PENDING
    response = client.post(
        f'/papers/{seeded_paper.id}/tasks',
        json=TaskCreateRequest(
            type=TaskType.SEGREGATION_EVIDENCE_EXTRACTION,
        ).model_dump(),
    )
    assert response.status_code == 200
    tasks = response.json()
    assert len(tasks) == 2
    assert all(t['status'] == 'Pending' for t in tasks)
    assert {t['family_id'] for t in tasks} == {family1.id, family2.id}


def test_enqueue_clears_additional_context_without_context(
    client, seeded_paper, db_session
):
    """Re-enqueueing without additional_context clears the old context and
    resets the task to run fresh."""
    task = TaskDB(
        paper_id=seeded_paper.id,
        type=TaskType.HPO_LINKING,
        status=TaskStatus.COMPLETED,
        additional_context='old context',
        context_origin=TaskType.PHENOTYPE_EXTRACTION,
    )
    db_session.add(task)
    db_session.commit()

    response = client.post(
        f'/papers/{seeded_paper.id}/tasks',
        json=TaskCreateRequest(
            type=TaskType.HPO_LINKING,
        ).model_dump(),
    )
    assert response.status_code == 200
    tasks = response.json()
    assert len(tasks) == 1
    assert tasks[0]['additional_context'] is None
    assert tasks[0]['context_origin'] is None
    assert tasks[0]['status'] == 'Pending'


def test_create_task_records_updated_by(client, seeded_paper, test_user):
    """A user-triggered task records who enqueued it and surfaces updated_by."""
    response = client.post(
        f'/papers/{seeded_paper.id}/tasks',
        json=TaskCreateRequest(type=TaskType.VARIANT_EXTRACTION).model_dump(),
    )
    assert response.status_code == 200
    tasks = response.json()
    assert len(tasks) == 1
    assert tasks[0]['updated_by_user_id'] == test_user.id
    assert tasks[0]['updated_by'] == {
        'id': test_user.id,
        'email': 'tester@example.com',
        'first_name': 'Test',
        'last_name': 'User',
        'name': 'Test User',
        'avatar_updated_at': None,
        'avatar_url': None,
    }


def test_create_task_scoped_to_variant(client, seeded_paper, seeded_variant, test_user):
    """A variant-scoped enqueue creates a single task carrying the scope + editor."""
    response = client.post(
        f'/papers/{seeded_paper.id}/tasks',
        json=TaskCreateRequest(
            type=TaskType.VARIANT_HARMONIZATION,
            variant_id=seeded_variant.id,
        ).model_dump(),
    )
    assert response.status_code == 200
    tasks = response.json()
    assert len(tasks) == 1
    assert tasks[0]['variant_id'] == seeded_variant.id
    assert tasks[0]['type'] == TaskType.VARIANT_HARMONIZATION.value
    assert tasks[0]['updated_by_user_id'] == test_user.id


def test_a_note_on_pdf_parsing_is_the_run_all_note(
    client, db_session, seeded_paper, test_user
):
    """There is no run-all endpoint: queuing the root task with a note through
    the task endpoint re-runs everything, and the note comes down to every
    descendant (test_successor_graph), labelled as given for the whole run."""
    db_session.add(
        TaskDB(
            paper_id=seeded_paper.id,
            type=TaskType.INDIVIDUAL_EXTRACTION,
            status=TaskStatus.COMPLETED,
        )
    )
    db_session.commit()

    with patch('lib.api.app.write_snapshot_safe'):
        response = client.post(
            f'/papers/{seeded_paper.id}/tasks',
            json=TaskCreateRequest(
                type=TaskType.PDF_PARSING,
                additional_context='Ignore the supplement cohort.',
            ).model_dump(),
        )

    assert response.status_code == 200
    (task,) = response.json()
    assert task['type'] == TaskType.PDF_PARSING.value
    assert task['status'] == 'Pending'
    assert task['additional_context'] == 'Ignore the supplement cohort.'
    assert task['context_origin'] is None
    assert task['updated_by_user_id'] == test_user.id
    # The previous run's downstream rows are cleared so they cannot satisfy a
    # fan-in gate for this run.
    db_session.expire_all()
    assert (
        db_session.query(TaskDB)
        .filter(
            TaskDB.paper_id == seeded_paper.id,
            TaskDB.type == TaskType.INDIVIDUAL_EXTRACTION,
        )
        .count()
        == 0
    )
    assert (
        'paper_global_additional_context'
        not in client.get(f'/papers/{seeded_paper.id}').json()
    )


def test_create_task_requires_authentication(unauth_client, seeded_paper):
    """Anonymous task enqueue is rejected."""
    response = unauth_client.post(
        f'/papers/{seeded_paper.id}/tasks',
        json=TaskCreateRequest(type=TaskType.VARIANT_EXTRACTION).model_dump(),
    )
    assert response.status_code == 401


def test_send_chat_message_answers_question(client, seeded_paper):
    """A plain question is answered in prose and both turns are persisted."""
    mock_result = MagicMock()
    mock_result.final_output = 'This paper has one family.'

    with patch('agents.Runner.run', return_value=mock_result):
        response = client.post(
            f'/papers/{seeded_paper.id}/chat/messages',
            json={'message': 'How many families are in this paper?'},
        )
    assert response.status_code == 200
    reply = response.json()
    assert reply['role'] == 'assistant'
    assert reply['content'] == 'This paper has one family.'

    messages = client.get(f'/papers/{seeded_paper.id}/chat/messages').json()
    assert [m['role'] for m in messages] == ['user', 'assistant']
    assert messages[0]['content'] == 'How many families are in this paper?'
    assert messages[1]['content'] == 'This paper has one family.'


def test_send_chat_message_queues_task(client, seeded_paper):
    """An action request stores the tool's confirmation verbatim, not
    whatever the model additionally said."""
    mock_result = MagicMock()
    mock_result.final_output = 'ignored -- the confirmation wins'

    async def fake_run(agent, message, *, context=None, **kwargs):
        context.confirmation = 'Queued the "Variant Extraction" task.'
        return mock_result

    with patch('agents.Runner.run', side_effect=fake_run):
        response = client.post(
            f'/papers/{seeded_paper.id}/chat/messages',
            json={'message': 're-run variant extraction'},
        )
    assert response.status_code == 200
    reply = response.json()
    assert reply['content'] == 'Queued the "Variant Extraction" task.'


def test_send_chat_message_holds_no_write_lock_while_the_agent_runs(
    client, db_session, seeded_paper
):
    """The endpoint flushed the user's message and kept that transaction
    open through the agent run, so the queue_task tool, writing through a
    connection of its own, waited out SQLite's busy timeout and failed with
    "database is locked" on every queue from chat (paper 127, 2026-11-06).
    This runs the real tool inside the run, the way the agent does."""
    from agents.tool_context import ToolContext

    from lib.agents.chat_agent import _make_queue_task_tool

    # The tool reads and writes through a connection of its own, so the
    # seeded rows must be committed for it to see the paper at all.
    db_session.commit()
    mock_result = MagicMock()
    mock_result.final_output = 'ignored -- the confirmation wins'
    captured = {}

    async def fake_run(agent, message, *, context=None, **kwargs):
        tool = _make_queue_task_tool(seeded_paper.id, 1)
        args = '{"task_type": "Variant Extraction"}'
        captured['reply'] = await tool.on_invoke_tool(
            ToolContext(
                context=context,
                tool_name='queue_task',
                tool_call_id='call-1',
                tool_arguments=args,
            ),
            args,
        )
        return mock_result

    with (
        patch('agents.Runner.run', side_effect=fake_run),
        patch('lib.agents.chat_agent.write_snapshot_safe'),
    ):
        response = client.post(
            f'/papers/{seeded_paper.id}/chat/messages',
            json={'message': 're-run variant extraction'},
        )
    assert response.status_code == 200
    assert captured['reply'].startswith('Queued "Finding variants"')
    assert response.json()['content'] == captured['reply']

    db_session.expire_all()
    task = (
        db_session.query(TaskDB)
        .filter(
            TaskDB.paper_id == seeded_paper.id,
            TaskDB.type == TaskType.VARIANT_EXTRACTION,
        )
        .one()
    )
    assert task.status == TaskStatus.PENDING
    messages = client.get(f'/papers/{seeded_paper.id}/chat/messages').json()
    assert [m['role'] for m in messages] == ['user', 'assistant']


def test_send_chat_message_uses_full_chat_instructions_and_all_tools(
    client, seeded_paper
):
    """Regression: make_chat_agent once passed BASE_SYSTEM_INSTRUCTIONS (the
    generic structured-extraction prompt) instead of CHAT_AGENT_INSTRUCTIONS,
    so the ACTIONS/QUESTIONS routing logic silently never reached the model."""
    from lib.agents.chat_agent import CHAT_AGENT_INSTRUCTIONS

    mock_result = MagicMock()
    mock_result.final_output = 'irrelevant'
    captured = {}

    async def fake_run(agent, message, *, context=None, **kwargs):
        captured['agent'] = agent
        return mock_result

    with patch('agents.Runner.run', side_effect=fake_run):
        response = client.post(
            f'/papers/{seeded_paper.id}/chat/messages',
            json={'message': 'anything'},
        )
    assert response.status_code == 200
    assert captured['agent'].instructions == CHAT_AGENT_INSTRUCTIONS
    assert {t.name for t in captured['agent'].tools} == {
        'list_paper_entities',
        'ask_extraction_agent',
        'queue_task',
    }


def test_list_chat_messages(client, db_session, seeded_paper, test_user):
    db_session.add_all(
        [
            ChatMessageDB(
                paper_id=seeded_paper.id,
                role=ChatRole.USER,
                content='hi',
                created_by_user_id=test_user.id,
            ),
            ChatMessageDB(
                paper_id=seeded_paper.id,
                role=ChatRole.ASSISTANT,
                content='hello',
            ),
        ]
    )
    db_session.commit()

    response = client.get(f'/papers/{seeded_paper.id}/chat/messages')
    assert response.status_code == 200
    messages = response.json()
    assert [m['content'] for m in messages] == ['hi', 'hello']
    assert messages[0]['created_by_user_id'] == test_user.id
    assert messages[1]['created_by_user_id'] is None


def test_send_chat_message_requires_authentication(unauth_client, seeded_paper):
    response = unauth_client.post(
        f'/papers/{seeded_paper.id}/chat/messages',
        json={'message': 'hello'},
    )
    assert response.status_code == 401


def test_clear_chat_messages(client, db_session, seeded_paper, test_user):
    """Clearing wipes stored messages and the agent's own turn history, so the
    next message starts from just the paper's current DB state."""
    db_session.add_all(
        [
            ChatMessageDB(
                paper_id=seeded_paper.id,
                role=ChatRole.USER,
                content='hi',
                created_by_user_id=test_user.id,
            ),
            ChatMessageDB(
                paper_id=seeded_paper.id, role=ChatRole.ASSISTANT, content='hello'
            ),
        ]
    )
    db_session.commit()

    asyncio.run(
        chat_session(seeded_paper.id).add_items([{'role': 'user', 'content': 'hi'}])
    )

    response = client.delete(f'/papers/{seeded_paper.id}/chat/messages')
    assert response.status_code == 204

    assert client.get(f'/papers/{seeded_paper.id}/chat/messages').json() == []
    assert asyncio.run(chat_session(seeded_paper.id).get_items()) == []


def test_clear_chat_messages_requires_authentication(unauth_client, seeded_paper):
    response = unauth_client.delete(f'/papers/{seeded_paper.id}/chat/messages')
    assert response.status_code == 401


def test_clear_chat_messages_missing_paper_is_a_noop(client):
    response = client.delete('/papers/999999/chat/messages')
    assert response.status_code == 204


def test_update_occurrence(client, db_session, seeded_paper, seeded_variant, test_user):
    occurrence = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant
    )

    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence.id}',
        json={
            'zygosity': 'Homozygous',
            'zygosity_human_edit_note': 'Corrected from Table 2',
            'testing_methods': ['Exome Sequencing'],
            'testing_methods_note': 'Confirmed via supplement',
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body['zygosity'] == 'Homozygous'
    assert body['testing_methods'] == ['Exome Sequencing']
    assert body['testing_methods_note'] == 'Confirmed via supplement'
    # Untouched fields are preserved.
    assert body['inheritance'] == 'Dominant'
    assert body['variant_inheritance'] == 'Unknown'

    # Per-field attribution snapshot on the edited evidence block.
    zygosity_evidence = body['zygosity_evidence']
    assert zygosity_evidence['human_edit_note'] == 'Corrected from Table 2'
    assert zygosity_evidence['edited_by_user_id'] == test_user.id
    assert zygosity_evidence['edited_by_name'] == 'Test User'
    # Occurrence was seeded with zygosity='Heterozygous' -- the edit history
    # should capture that as previous_value alongside the new value.
    assert zygosity_evidence['previous_value'] == 'Heterozygous'
    assert zygosity_evidence['value'] == 'Homozygous'

    # A second edit's previous_value reflects the value right before *that*
    # edit (what the first edit changed it to), not the original seeded value
    # -- edits.old_value is captured per-edit, but only the latest edit per
    # field is ever surfaced (see latest_edits_for), so only one hop back is
    # visible at a time.
    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence.id}',
        json={'zygosity': 'Hemizygous', 'zygosity_human_edit_note': 'Re-corrected'},
    )
    assert resp.status_code == 200
    zygosity_evidence = resp.json()['zygosity_evidence']
    assert zygosity_evidence['previous_value'] == 'Homozygous'
    assert zygosity_evidence['value'] == 'Hemizygous'

    # More than two testing methods is rejected.
    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence.id}',
        json={
            'testing_methods': [
                'Exome Sequencing',
                'Sanger Sequencing',
                'Genotyping',
            ]
        },
    )
    assert resp.status_code == 422

    # Missing occurrence is a 404.
    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/999999',
        json={'zygosity': 'Hemizygous'},
    )
    assert resp.status_code == 404


def test_update_occurrence_disease_name(
    client, db_session, seeded_paper, seeded_variant, test_user
):
    occurrence = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant, disease_name='Original Disease'
    )

    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence.id}',
        json={
            'disease_name': 'Corrected Disease',
            'disease_name_human_edit_note': 'Corrected per clinician note',
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body['disease_name'] == 'Corrected Disease'
    disease_name_evidence = body['disease_name_evidence']
    assert disease_name_evidence['human_edit_note'] == 'Corrected per clinician note'
    assert disease_name_evidence['edited_by_user_id'] == test_user.id
    assert disease_name_evidence['edited_by_name'] == 'Test User'
    assert disease_name_evidence['previous_value'] == 'Original Disease'
    assert disease_name_evidence['value'] == 'Corrected Disease'

    # Clearing the disease name is a valid patch too.
    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence.id}',
        json={'disease_name': None},
    )
    assert resp.status_code == 200
    assert resp.json()['disease_name'] is None


def test_update_occurrence_disease_name_with_no_prior_evidence(
    client, db_session, seeded_paper, seeded_variant
):
    """An occurrence whose disease_name was never extracted has no evidence
    block to annotate -- PatchModel._apply_field skips the note rather than
    fabricating one, but the raw value still saves (matches the existing
    documented behavior for every other optional evidence field)."""
    occurrence = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant, disease_name=None
    )

    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence.id}',
        json={
            'disease_name': 'Newly Added Disease',
            'disease_name_human_edit_note': 'Added by curator',
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body['disease_name'] == 'Newly Added Disease'
    assert body['disease_name_evidence'] is None


def test_pair_occurrence(
    client, db_session, seeded_paper, seeded_variant, seeded_unharmonized_variant
):
    occurrence_a = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant
    )
    occurrence_b = _create_patient_variant_occurrence(
        db_session,
        seeded_paper,
        seeded_unharmonized_variant,
        patient=db_session.get(PatientDB, occurrence_a.patient_id),
    )

    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence_a.id}/pair',
        json={'paired_occurrence_id': occurrence_b.id},
    )
    assert resp.status_code == 200
    body = {row['id']: row for row in resp.json()}
    assert set(body.keys()) == {occurrence_a.id, occurrence_b.id}
    assert body[occurrence_a.id]['paired_variant_link_id'] == occurrence_b.id
    assert body[occurrence_b.id]['paired_variant_link_id'] == occurrence_a.id
    for row in body.values():
        block = row['paired_variant_reasoning']
        assert block['value'] is True
        assert block['reasoning'] == 'Manually paired by curator.'
        assert block['edited_by_name'] == 'Test User'
        assert block['edited_at'] is not None
    for occurrence in (occurrence_a, occurrence_b):
        assert (
            db_session.query(EditDB)
            .filter(
                EditDB.occurrence_id == occurrence.id,
                EditDB.field_name == 'paired_variant',
            )
            .count()
            == 1
        )


def test_pair_occurrence_rejects_self_pair(
    client, db_session, seeded_paper, seeded_variant
):
    occurrence = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant
    )
    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence.id}/pair',
        json={'paired_occurrence_id': occurrence.id},
    )
    assert resp.status_code == 400


def test_pair_occurrence_rejects_different_patient(
    client, db_session, seeded_paper, seeded_variant, seeded_unharmonized_variant
):
    occurrence_a = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant
    )
    occurrence_b = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_unharmonized_variant
    )
    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence_a.id}/pair',
        json={'paired_occurrence_id': occurrence_b.id},
    )
    assert resp.status_code == 400


def test_pair_occurrence_missing_partner(
    client, db_session, seeded_paper, seeded_variant
):
    occurrence = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant
    )
    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence.id}/pair',
        json={'paired_occurrence_id': 999999},
    )
    assert resp.status_code == 404

    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/999999/pair',
        json={'paired_occurrence_id': occurrence.id},
    )
    assert resp.status_code == 404


def test_pair_occurrence_clears_stale_partner_symmetrically(
    client, db_session, seeded_paper, seeded_variant, seeded_unharmonized_variant
):
    variant_c = _create_variant(db_session, seeded_paper, 'c.300A>G')
    variant_d = _create_variant(db_session, seeded_paper, 'c.400A>G')

    occurrence_a = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant
    )
    patient = db_session.get(PatientDB, occurrence_a.patient_id)
    occurrence_b = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_unharmonized_variant, patient=patient
    )
    occurrence_c = _create_patient_variant_occurrence(
        db_session, seeded_paper, variant_c, patient=patient
    )
    # D is paired with B before the test's own pairing calls, to exercise
    # clearing a stale partner that came from a prior (agent or manual) run.
    occurrence_d = _create_patient_variant_occurrence(
        db_session, seeded_paper, variant_d, patient=patient
    )

    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence_b.id}/pair',
        json={'paired_occurrence_id': occurrence_d.id},
    )
    assert resp.status_code == 200

    # Re-pairing B to A must clear D (B's stale old partner) reciprocally,
    # at this step -- not left dangling for a later call to discover.
    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence_a.id}/pair',
        json={'paired_occurrence_id': occurrence_b.id},
    )
    assert resp.status_code == 200
    body = {row['id']: row for row in resp.json()}
    assert body[occurrence_d.id]['paired_variant_link_id'] is None
    assert body[occurrence_d.id]['paired_variant_reasoning'] is None

    # Re-pair A with C -- B (A's old partner) should come back unpaired.
    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence_a.id}/pair',
        json={'paired_occurrence_id': occurrence_c.id},
    )
    assert resp.status_code == 200
    body = {row['id']: row for row in resp.json()}
    assert body[occurrence_a.id]['paired_variant_link_id'] == occurrence_c.id
    assert body[occurrence_c.id]['paired_variant_link_id'] == occurrence_a.id
    assert body[occurrence_b.id]['paired_variant_link_id'] is None
    assert body[occurrence_b.id]['paired_variant_reasoning'] is None

    # D was never touched by this last call -- confirm it's still unpaired
    # in the DB, not just absent from this response.
    db_session.refresh(occurrence_d)
    assert occurrence_d.paired_variant_link_id is None


def test_pair_occurrence_unpair(
    client, db_session, seeded_paper, seeded_variant, seeded_unharmonized_variant
):
    occurrence_a = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant
    )
    occurrence_b = _create_patient_variant_occurrence(
        db_session,
        seeded_paper,
        seeded_unharmonized_variant,
        patient=db_session.get(PatientDB, occurrence_a.patient_id),
    )
    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence_a.id}/pair',
        json={'paired_occurrence_id': occurrence_b.id},
    )
    assert resp.status_code == 200

    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence_a.id}/pair',
        json={'paired_occurrence_id': None},
    )
    assert resp.status_code == 200
    body = {row['id']: row for row in resp.json()}
    assert body[occurrence_a.id]['paired_variant_link_id'] is None
    assert body[occurrence_b.id]['paired_variant_link_id'] is None

    # Unpairing an already-unpaired occurrence is a no-op, not an error.
    resp = client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence_a.id}/pair',
        json={'paired_occurrence_id': None},
    )
    assert resp.status_code == 200
    assert resp.json()[0]['paired_variant_link_id'] is None


def test_pair_occurrence_requires_authentication(
    unauth_client, db_session, seeded_paper, seeded_variant
):
    occurrence = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant
    )
    resp = unauth_client.patch(
        f'/papers/{seeded_paper.id}/occurrences/{occurrence.id}/pair',
        json={'paired_occurrence_id': None},
    )
    assert resp.status_code == 401


def test_create_family(client, seeded_paper):
    resp = client.post(
        f'/papers/{seeded_paper.id}/families', json={'identifier': 'Family 2'}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body['identifier'] == 'Family 2'
    assert body['consanguinity'] is False
    assert (
        body['identifier_evidence']['human_edit_note'] == 'Manually entered by curator.'
    )
    # Creation-time edit history has no old_value -- the entity didn't exist
    # before this row, so there's nothing for previous_value to hold.
    assert body['identifier_evidence']['previous_value'] is None
    assert body['identifier_evidence']['value'] == 'Family 2'

    resp = client.post('/papers/999999/families', json={'identifier': 'Family X'})
    assert resp.status_code == 404


def test_create_family_requires_authentication(unauth_client, seeded_paper):
    resp = unauth_client.post(
        f'/papers/{seeded_paper.id}/families', json={'identifier': 'Family 2'}
    )
    assert resp.status_code == 401


def _patient_create_body(family_id: int, identifier: str = 'New Patient') -> dict:
    return {
        'family_id': family_id,
        'identifier': identifier,
        'proband_status': 'Unknown',
        'affected_status': 'Unknown',
        'sex': 'Unknown',
        'country_of_origin': 'Unknown',
        'race': 'Unknown',
        'ethnicity': 'Unknown',
    }


def test_create_patient(client, db_session, seeded_paper, test_user):
    family = (
        db_session.query(FamilyDB).filter(FamilyDB.paper_id == seeded_paper.id).one()
    )

    resp = client.post(
        f'/papers/{seeded_paper.id}/individuals',
        json=_patient_create_body(family.id),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body['identifier'] == 'New Patient'
    assert (
        body['identifier_evidence']['human_edit_note'] == 'Manually entered by curator.'
    )
    assert body['identifier_evidence']['edited_by_user_id'] == test_user.id

    resp = client.post(
        f'/papers/{seeded_paper.id}/individuals',
        json=_patient_create_body(999999),
    )
    assert resp.status_code == 404


def test_create_variant(client, seeded_paper):
    resp = client.post(
        f'/papers/{seeded_paper.id}/variants', json={'variant': 'c.100A>G'}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body['variant_description'] == 'c.100A>G'
    assert body['variant_type'] == 'Unknown'
    assert body['functional_evidence'] is False
    assert body['main_focus'] is False
    # Every curator-entered field is attributed from its creation-time edits
    # row -- including the raw accession/HGVS fields, which are plain
    # (note-less) evidence blocks.
    for field in ('variant_evidence', 'caid_evidence', 'hgvs_c_evidence'):
        assert body[field]['edited_by_name'] == 'Test User'
        assert body[field]['edited_at'] is not None
        assert 'manually_entered' not in body[field]

    resp = client.post('/papers/999999/variants', json={'variant': 'c.1A>G'})
    assert resp.status_code == 404


def test_create_occurrence(client, db_session, seeded_paper, seeded_variant):
    family = (
        db_session.query(FamilyDB).filter(FamilyDB.paper_id == seeded_paper.id).one()
    )
    patient = PatientDB(
        paper_id=seeded_paper.id,
        family_id=family.id,
        identifier='Occurrence Test Patient',
        **_patient_required_fields('Occurrence Test Patient'),
    )
    db_session.add(patient)
    db_session.commit()

    resp = client.post(
        f'/papers/{seeded_paper.id}/occurrences',
        json={'patient_id': patient.id, 'variant_id': seeded_variant.id},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body['zygosity'] == 'Unknown'
    assert body['inheritance'] == 'Unknown'
    assert body['variant_inheritance'] == 'Unknown'
    assert body['testing_methods'] == []

    resp = client.post(
        f'/papers/{seeded_paper.id}/occurrences',
        json={'patient_id': 999999, 'variant_id': seeded_variant.id},
    )
    assert resp.status_code == 404


def test_create_occurrence_attributes_testing_methods(
    client, db_session, seeded_paper, seeded_variant
):
    family = (
        db_session.query(FamilyDB).filter(FamilyDB.paper_id == seeded_paper.id).one()
    )
    patient = PatientDB(
        paper_id=seeded_paper.id,
        family_id=family.id,
        identifier='Testing Methods Patient',
        **_patient_required_fields('Testing Methods Patient'),
    )
    db_session.add(patient)
    db_session.commit()

    resp = client.post(
        f'/papers/{seeded_paper.id}/occurrences',
        json={
            'patient_id': patient.id,
            'variant_id': seeded_variant.id,
            'testing_methods': ['Chromosomal Microarray'],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    [block] = body['testing_methods_evidence']
    assert block['edited_by_name'] == 'Test User'
    assert block['edited_at'] is not None
    assert body['zygosity_evidence']['edited_at'] is not None


def test_delete_patient(client, db_session, seeded_paper, test_user):
    family = (
        db_session.query(FamilyDB).filter(FamilyDB.paper_id == seeded_paper.id).one()
    )
    patient = PatientDB(
        paper_id=seeded_paper.id,
        family_id=family.id,
        identifier='Deletable',
        **_patient_required_fields('Deletable'),
    )
    db_session.add(patient)
    db_session.commit()
    patient_id = patient.id

    resp = client.delete(f'/papers/{seeded_paper.id}/individuals/{patient_id}')
    assert resp.status_code == 204
    assert db_session.get(PatientDB, patient_id) is None

    log_entry = (
        db_session.query(DeletionLogDB)
        .filter(
            DeletionLogDB.entity_type == 'patient',
            DeletionLogDB.entity_id == patient_id,
        )
        .one()
    )
    assert log_entry.paper_id == seeded_paper.id
    assert log_entry.identifier_snapshot == 'Deletable'
    assert log_entry.deleted_by_user_id == test_user.id

    resp = client.delete(f'/papers/{seeded_paper.id}/individuals/999999')
    assert resp.status_code == 404


def test_delete_family(client, db_session, seeded_paper, test_user):
    """A family with individuals is refused, with what to do first; once
    they are gone it is deleted and logged like any other delete."""
    family_id = client.post(
        f'/papers/{seeded_paper.id}/families', json={'identifier': 'Family 9'}
    ).json()['id']
    patient = PatientDB(
        paper_id=seeded_paper.id,
        family_id=family_id,
        identifier='Member',
        **_patient_required_fields('Member'),
    )
    db_session.add(patient)
    db_session.commit()

    resp = client.delete(f'/papers/{seeded_paper.id}/families/{family_id}')
    assert resp.status_code == 409
    assert 'delete all individuals in the family first' in resp.json()['detail']
    assert db_session.get(FamilyDB, family_id) is not None

    client.delete(f'/papers/{seeded_paper.id}/individuals/{patient.id}')
    resp = client.delete(f'/papers/{seeded_paper.id}/families/{family_id}')
    assert resp.status_code == 204
    db_session.expire_all()
    assert db_session.get(FamilyDB, family_id) is None

    log_entry = (
        db_session.query(DeletionLogDB)
        .filter(
            DeletionLogDB.entity_type == 'family',
            DeletionLogDB.entity_id == family_id,
        )
        .one()
    )
    assert log_entry.identifier_snapshot == 'Family 9'
    assert log_entry.deleted_by_user_id == test_user.id

    resp = client.delete(f'/papers/{seeded_paper.id}/families/999999')
    assert resp.status_code == 404


def test_delete_variant(client, db_session, seeded_paper, seeded_variant, test_user):
    variant_id = seeded_variant.id
    resp = client.delete(f'/papers/{seeded_paper.id}/variants/{variant_id}')
    assert resp.status_code == 204
    assert db_session.get(VariantDB, variant_id) is None

    log_entry = (
        db_session.query(DeletionLogDB)
        .filter(
            DeletionLogDB.entity_type == 'variant',
            DeletionLogDB.entity_id == variant_id,
        )
        .one()
    )
    assert log_entry.paper_id == seeded_paper.id
    assert log_entry.deleted_by_user_id == test_user.id

    resp = client.delete(f'/papers/{seeded_paper.id}/variants/999999')
    assert resp.status_code == 404


def test_delete_occurrence(client, db_session, seeded_paper, seeded_variant, test_user):
    occurrence = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant
    )
    occurrence_id = occurrence.id

    resp = client.delete(f'/papers/{seeded_paper.id}/occurrences/{occurrence_id}')
    assert resp.status_code == 204
    assert db_session.get(PatientVariantOccurrenceDB, occurrence_id) is None

    log_entry = (
        db_session.query(DeletionLogDB)
        .filter(
            DeletionLogDB.entity_type == 'occurrence',
            DeletionLogDB.entity_id == occurrence_id,
        )
        .one()
    )
    assert log_entry.paper_id == seeded_paper.id
    assert log_entry.deleted_by_user_id == test_user.id

    resp = client.delete(f'/papers/{seeded_paper.id}/occurrences/999999')
    assert resp.status_code == 404


def test_list_deletion_log(client, db_session, seeded_paper, seeded_variant, test_user):
    occurrence = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant
    )
    resp = client.delete(f'/papers/{seeded_paper.id}/occurrences/{occurrence.id}')
    assert resp.status_code == 204
    resp = client.delete(f'/papers/{seeded_paper.id}/variants/{seeded_variant.id}')
    assert resp.status_code == 204

    resp = client.get(f'/papers/{seeded_paper.id}/deletion-log')
    assert resp.status_code == 200
    rows = resp.json()
    assert [row['entity_type'] for row in rows] == ['occurrence', 'variant']
    assert all(row['deleted_by']['id'] == test_user.id for row in rows)


def test_enqueue_task_with_patient_variant_occurrence_scope(
    client, seeded_paper, seeded_variant, db_session
):
    from lib.tasks import TaskCreateRequest

    occurrence = _create_patient_variant_occurrence(
        db_session,
        seeded_paper,
        seeded_variant,
    )

    response = client.post(
        f'/papers/{seeded_paper.id}/tasks',
        json=TaskCreateRequest(
            type=TaskType.OCCURRENCE_MONDO_LINKING,
            patient_variant_occurrence_id=occurrence.id,
        ).model_dump(),
    )
    assert response.status_code == 200
    tasks = response.json()
    assert len(tasks) == 1
    assert tasks[0]['patient_variant_occurrence_id'] == occurrence.id
    assert tasks[0]['status'] == 'Pending'

    task = db_session.get(TaskDB, tasks[0]['id'])
    task.status = TaskStatus.COMPLETED
    db_session.commit()

    response = client.post(
        f'/papers/{seeded_paper.id}/tasks',
        json=TaskCreateRequest(
            type=TaskType.OCCURRENCE_MONDO_LINKING,
            patient_variant_occurrence_id=occurrence.id,
        ).model_dump(),
    )
    assert response.status_code == 200
    tasks = response.json()
    assert len(tasks) == 1
    assert tasks[0]['id'] == task.id
    assert tasks[0]['patient_variant_occurrence_id'] == occurrence.id
    assert tasks[0]['status'] == 'Pending'


def test_paper_metadata_successor_enqueues_paper_mondo_linking(
    db_session, seeded_paper
):
    from lib.tasks.misc import enqueue_successors

    task = TaskDB(
        paper_id=seeded_paper.id,
        type=TaskType.PAPER_METADATA,
        status=TaskStatus.COMPLETED,
    )
    db_session.add(task)
    db_session.flush()

    enqueue_successors(db_session, task)

    mondo_task = (
        db_session.query(TaskDB)
        .filter(
            TaskDB.paper_id == seeded_paper.id,
            TaskDB.type == TaskType.PAPER_MONDO_LINKING,
        )
        .one()
    )
    assert mondo_task.status == TaskStatus.PENDING
    assert mondo_task.patient_variant_occurrence_id is None


def test_individual_variant_occurrence_successor_enqueues_paper_and_occurrence_mondo(
    db_session, seeded_paper, seeded_variant
):
    """Re-links paper-level MONDO linking, and fans out occurrence-level MONDO
    linking for patient variant occurrences with nonblank disease names --
    two distinct task types, since the paper-level task is a single row
    re-triggered in place, never a fan-out."""
    from lib.tasks.misc import enqueue_successors

    occurrence_one = _create_patient_variant_occurrence(
        db_session,
        seeded_paper,
        seeded_variant,
        disease_name='disease one',
    )
    occurrence_two = _create_patient_variant_occurrence(
        db_session,
        seeded_paper,
        seeded_variant,
        disease_name='disease two',
    )
    # This occurrence has a blank disease name so enqueue_successors
    # should not queue a MONDO linking task for it.
    _create_patient_variant_occurrence(
        db_session,
        seeded_paper,
        seeded_variant,
        disease_name='   ',
    )
    # Segregation is a fan-in of occurrences and the patients' demographics
    # (test/tasks/test_successor_graph.py); with patient extraction in and no
    # per-patient demographics rows, the demographics side counts as ready.
    db_session.add(
        TaskDB(
            paper_id=seeded_paper.id,
            type=TaskType.INDIVIDUAL_EXTRACTION,
            status=TaskStatus.COMPLETED,
        )
    )
    task = TaskDB(
        paper_id=seeded_paper.id,
        type=TaskType.INDIVIDUAL_VARIANT_OCCURRENCES,
        status=TaskStatus.COMPLETED,
    )
    db_session.add(task)
    db_session.flush()

    enqueue_successors(db_session, task)

    paper_mondo_task = (
        db_session.query(TaskDB)
        .filter(
            TaskDB.paper_id == seeded_paper.id,
            TaskDB.type == TaskType.PAPER_MONDO_LINKING,
        )
        .one()
    )
    assert paper_mondo_task.status == TaskStatus.PENDING
    assert paper_mondo_task.patient_variant_occurrence_id is None

    occurrence_mondo_tasks = (
        db_session.query(TaskDB)
        .filter(
            TaskDB.paper_id == seeded_paper.id,
            TaskDB.type == TaskType.OCCURRENCE_MONDO_LINKING,
        )
        .all()
    )
    assert len(occurrence_mondo_tasks) == 2
    assert {task.patient_variant_occurrence_id for task in occurrence_mondo_tasks} == {
        occurrence_one.id,
        occurrence_two.id,
    }
    assert all(task.status == TaskStatus.PENDING for task in occurrence_mondo_tasks)

    segregation_task = (
        db_session.query(TaskDB)
        .filter(
            TaskDB.paper_id == seeded_paper.id,
            TaskDB.type == TaskType.SEGREGATION_EVIDENCE_EXTRACTION,
        )
        .one()
    )
    assert segregation_task.family_id == seeded_paper.default_family_id


def test_update_variant_rejects_harmonized_update_before_harmonization(
    client, seeded_paper, seeded_unharmonized_variant
):
    """A valid harmonized update conflicts with a variant lacking a harmonized row."""
    response = client.patch(
        f'/papers/{seeded_paper.id}/variants/{seeded_unharmonized_variant.id}',
        json={'harmonized_variant': {'hgvs_g': 'g.100A>G'}},
    )
    assert response.status_code == 409
    assert (
        response.json()['detail'] == 'Variant has not been harmonized by the server yet'
    )


def test_no_cache_headers_on_api_endpoints(client):
    """Test that API endpoints don't get static file cache headers."""
    response = client.get('/status')
    assert response.status_code == 200
    # Should not have the static file cache header
    cache_control = response.headers.get('Cache-Control')
    assert cache_control is None


# ---------------------------------------------------------------------------
# Authentication on domain endpoints
#
# Pure auth-flow tests (register/login/me/change-password) live in test_auth.py;
# these cover how the domain (PATCH) endpoints enforce and record the user.
# ---------------------------------------------------------------------------


def test_patch_requires_authentication(unauth_client, seeded_paper):
    # No current-user override here: the PATCH endpoint must reject anonymous edits.
    resp = unauth_client.patch(
        f'/papers/{seeded_paper.id}', json={'title': 'New Title'}
    )
    assert resp.status_code == 401


def test_patch_patient_records_updated_by(client, db_session, seeded_paper, test_user):
    family = db_session.query(FamilyDB).filter_by(paper_id=seeded_paper.id).first()
    patient = PatientDB(
        paper_id=seeded_paper.id,
        family_id=family.id,
        identifier='P1',
        **_patient_required_fields('P1'),
    )
    db_session.add(patient)
    db_session.flush()

    resp = client.patch(
        f'/papers/{seeded_paper.id}/individuals/{patient.id}',
        json={'identifier': 'P1-edited'},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body['updated_by_user_id'] == test_user.id
    assert body['updated_by'] == {
        'id': test_user.id,
        'email': 'tester@example.com',
        'first_name': 'Test',
        'last_name': 'User',
        'name': 'Test User',
        # Attribution renders an avatar wherever it appears, so the summary
        # carries the same avatar fields as the signed-in user's response.
        'avatar_updated_at': None,
        'avatar_url': None,
    }


def test_update_family_records_attribution(client, db_session, seeded_paper, test_user):
    family = db_session.query(FamilyDB).filter_by(paper_id=seeded_paper.id).first()
    family.identifier_evidence = {
        'value': 'F1',
        'reasoning': 'Family label in Table 1',
        'quote': 'Family F1',
    }
    db_session.flush()

    resp = client.patch(
        f'/papers/{seeded_paper.id}/families/{family.id}',
        json={
            'identifier': 'F1-edited',
            'identifier_human_edit_note': 'Corrected label',
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body['identifier'] == 'F1-edited'
    # Entity-level attribution.
    assert body['updated_by_user_id'] == test_user.id
    assert body['updated_by']['name'] == 'Test User'
    # Per-field snapshot on the edited evidence block.
    evidence = body['identifier_evidence']
    assert evidence['human_edit_note'] == 'Corrected label'
    assert evidence['edited_by_user_id'] == test_user.id
    assert evidence['edited_by_name'] == 'Test User'

    # Wrong-paper / missing family is a 404.
    assert (
        client.patch(
            f'/papers/{seeded_paper.id}/families/999999',
            json={'identifier': 'x'},
        ).status_code
        == 404
    )


def test_update_segregation_evidence_records_attribution(
    client, db_session, seeded_paper, test_user
):
    family = db_session.query(FamilyDB).filter_by(paper_id=seeded_paper.id).first()
    evidence = SegregationEvidenceDB(
        family_id=family.id,
        extracted_lod_score=2.0,
        extracted_lod_score_evidence={
            'value': 2.0,
            'reasoning': 'Reported in text',
            'quote': 'LOD score of 2.0',
        },
        has_unexplainable_non_segregations=False,
        has_unexplainable_non_segregations_evidence={
            'value': False,
            'reasoning': 'No exceptions noted',
        },
    )
    db_session.add(evidence)
    db_session.flush()

    resp = client.patch(
        f'/papers/{seeded_paper.id}/segregation-analysis/{family.id}',
        json={
            'extracted_lod_score': 3.5,
            'extracted_lod_score_human_edit_note': 'Recomputed',
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    # The edited value is reflected (apply_to writes it into the evidence block
    # the Resp renders), with the per-field editor snapshot.
    lod = body['extracted_lod_score']
    assert lod['value'] == 3.5
    assert lod['human_edit_note'] == 'Recomputed'
    assert lod['edited_by_user_id'] == test_user.id
    assert lod['edited_by_name'] == 'Test User'
    # Entity-level attribution surfaces on the combined response too.
    assert body['updated_by_user_id'] == test_user.id
    assert body['updated_by']['name'] == 'Test User'

    assert (
        client.patch(
            f'/papers/{seeded_paper.id}/segregation-analysis/999999',
            json={'extracted_lod_score': 1.0},
        ).status_code
        == 404
    )


def test_update_me_toggles_notification_preference(client, test_user):
    assert test_user.notify_on_paper_complete is False

    response = client.patch('/auth/me', json={'notify_on_paper_complete': True})

    assert response.status_code == 200
    assert response.json()['notify_on_paper_complete'] is True
    assert test_user.notify_on_paper_complete is True


def test_update_me_ignores_omitted_fields(client, test_user):
    """A partial body leaves everything it does not name alone."""
    test_user.notify_on_paper_complete = True

    response = client.patch('/auth/me', json={})

    assert response.status_code == 200
    assert test_user.notify_on_paper_complete is True


def test_update_me_cannot_grant_admin(client, test_user):
    """Administrative fields are absent from the request model, so naming one
    is rejected rather than quietly ignored."""
    assert test_user.is_admin is False

    response = client.patch('/auth/me', json={'is_admin': True, 'max_papers': 9999})

    assert response.status_code == 422
    assert test_user.is_admin is False


def _seed_two_users(db_session):
    from lib.models import UserDB

    a = UserDB(
        email='a@example.com', hashed_password='x', first_name='Ada', last_name='L'
    )
    b = UserDB(
        email='b@example.com', hashed_password='x', first_name='Bo', last_name='R'
    )
    db_session.add_all([a, b])
    db_session.flush()
    return a, b


def test_papers_list_reports_every_toucher(
    client, test_pdf, db_session, seeded_genes, test_user
):
    """A paper can have several collaborators; papers.updated_by_user_id alone
    would only ever name the most recent one."""
    other, _ = _seed_two_users(db_session)
    paper_id = client.put(
        '/papers',
        files={'uploaded_file': ('p.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    ).json()['id']

    # A second user touches the same paper through a task.
    task = db_session.query(TaskDB).filter(TaskDB.paper_id == paper_id).first()
    task.updated_by_user_id = other.id
    db_session.flush()

    collaborators = client.get('/papers').json()[0]['collaborators']

    assert {c['id'] for c in collaborators} == {test_user.id, other.id}


def test_papers_list_filters_to_one_users_papers(
    client, test_pdf, db_session, seeded_genes, test_user
):
    other, _ = _seed_two_users(db_session)
    mine = client.put(
        '/papers',
        files={'uploaded_file': ('mine.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    ).json()['id']
    theirs = client.put(
        '/papers',
        files={
            'uploaded_file': (
                'theirs.pdf',
                io.BytesIO(test_pdf.getvalue().replace(b'9 9', b'10 9')),
                'application/pdf',
            )
        },
        data={'gene_symbol': 'BRCA2'},
    ).json()['id']
    # Reassign the second paper wholesale to the other user.
    db_session.get(PaperDB, theirs).updated_by_user_id = other.id
    for task in db_session.query(TaskDB).filter(TaskDB.paper_id == theirs):
        task.updated_by_user_id = other.id
    db_session.flush()

    ids = [p['id'] for p in client.get(f'/papers?touched_by={test_user.id}').json()]

    assert ids == [mine]
    assert theirs not in ids


def test_papers_filter_is_empty_for_a_user_who_has_touched_nothing(
    client, test_pdf, db_session, seeded_genes
):
    """65 of 95 papers on dev have no human toucher, so an empty result is a
    normal outcome rather than an error."""
    stranger, _ = _seed_two_users(db_session)
    client.put(
        '/papers',
        files={'uploaded_file': ('p.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )

    assert client.get(f'/papers?touched_by={stranger.id}').json() == []


def test_papers_list_is_unfiltered_without_the_param(
    client, test_pdf, db_session, seeded_genes
):
    client.put(
        '/papers',
        files={'uploaded_file': ('p.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )

    assert len(client.get('/papers').json()) == 1


def test_collaborators_lists_only_people_who_touched_something(
    client, test_pdf, db_session, seeded_genes, test_user
):
    """The filter's options should be everyone who can usefully narrow the list
    -- not every account, and not only those visible in the current rows."""
    toucher, bystander = _seed_two_users(db_session)
    paper_id = client.put(
        '/papers',
        files={'uploaded_file': ('p.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    ).json()['id']
    task = db_session.query(TaskDB).filter(TaskDB.paper_id == paper_id).first()
    task.updated_by_user_id = toucher.id
    db_session.flush()

    people = client.get('/papers/collaborators').json()
    ids = {p['id'] for p in people}

    assert test_user.id in ids
    assert toucher.id in ids
    assert bystander.id not in ids


def test_collaborators_is_empty_when_nothing_is_touched(client, db_session):
    assert client.get('/papers/collaborators').json() == []


def test_collaborators_are_name_sorted(client, test_pdf, db_session, seeded_genes):
    client.put(
        '/papers',
        files={'uploaded_file': ('p.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    )
    names = [p['name'] for p in client.get('/papers/collaborators').json()]

    assert names == sorted(names, key=str.lower)


def test_active_papers_lists_only_work_in_flight(
    client, test_pdf, db_session, seeded_genes
):
    idle = client.put(
        '/papers',
        files={'uploaded_file': ('idle.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    ).json()['id']
    busy = client.put(
        '/papers',
        files={
            'uploaded_file': (
                'busy.pdf',
                io.BytesIO(test_pdf.getvalue().replace(b'9 9', b'10 9')),
                'application/pdf',
            )
        },
        data={'gene_symbol': 'BRCA2'},
    ).json()['id']
    # The idle paper's tasks are finished; the busy one has work running.
    for task in db_session.query(TaskDB).filter(TaskDB.paper_id == idle):
        task.status = TaskStatus.COMPLETED
    for task in db_session.query(TaskDB).filter(TaskDB.paper_id == busy):
        task.status = TaskStatus.RUNNING
    db_session.flush()

    active = client.get('/papers/active').json()

    assert [p['id'] for p in active] == [busy]


def test_active_papers_counts_waiting_work_as_in_flight(
    client, test_pdf, db_session, seeded_genes
):
    """Work the user is waiting on counts even though nothing executes it yet.

    PENDING is where a task waits to be claimed -- the scheduler polls every
    10s, and PDF parsing runs one at a time, so a second paper waits there for
    the whole of the first one's parse. An earlier version matched only
    RUNNING, so a paper just queued read as idle.
    """
    waiting = TaskStatus.PENDING
    paper_id = client.put(
        '/papers',
        files={'uploaded_file': ('p.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    ).json()['id']
    for task in db_session.query(TaskDB).filter(TaskDB.paper_id == paper_id):
        task.status = waiting
    db_session.flush()

    assert [p['id'] for p in client.get('/papers/active').json()] == [paper_id]


def test_active_papers_say_when_their_tasks_last_changed(
    client, test_pdf, db_session, seeded_genes
):
    """The header polls this list while anything runs; the stamp is how it
    tells that a task of a paper finished, and refreshes that paper's page."""
    paper_id = client.put(
        '/papers',
        files={'uploaded_file': ('p.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    ).json()['id']
    tasks = db_session.query(TaskDB).filter(TaskDB.paper_id == paper_id).all()
    for task in tasks:
        task.status = TaskStatus.PENDING
    db_session.flush()
    latest = max(task.updated_at for task in tasks)

    (paper,) = client.get('/papers/active').json()

    stamp = datetime.fromisoformat(paper['tasks_changed_at'])
    assert stamp.replace(tzinfo=None) == latest.replace(tzinfo=None)


def test_active_papers_count_their_tasks_by_type(
    client, test_pdf, db_session, seeded_genes
):
    """The popover's collapsed rows name the step a paper is on from these
    counts, so only the row a curator opens fetches the paper's task list."""
    paper_id = client.put(
        '/papers',
        files={'uploaded_file': ('p.pdf', test_pdf, 'application/pdf')},
        data={'gene_symbol': 'BRCA1'},
    ).json()['id']
    db_session.query(TaskDB).filter(TaskDB.paper_id == paper_id).delete()
    for task_type, task_status in [
        (TaskType.PDF_PARSING, TaskStatus.COMPLETED),
        (TaskType.VARIANT_HARMONIZATION, TaskStatus.COMPLETED),
        (TaskType.VARIANT_HARMONIZATION, TaskStatus.RUNNING),
        (TaskType.VARIANT_HARMONIZATION, TaskStatus.FAILED),
        (TaskType.VARIANT_HARMONIZATION, TaskStatus.PENDING),
    ]:
        db_session.add(TaskDB(paper_id=paper_id, type=task_type, status=task_status))
    db_session.flush()

    (paper,) = client.get('/papers/active').json()

    counts = {c['type']: c for c in paper['task_counts']}
    assert counts == {
        TaskType.PDF_PARSING.value: {
            'type': TaskType.PDF_PARSING.value,
            'total': 1,
            'running': 0,
            'completed': 1,
            'failed': 0,
        },
        TaskType.VARIANT_HARMONIZATION.value: {
            'type': TaskType.VARIANT_HARMONIZATION.value,
            'total': 4,
            'running': 1,
            'completed': 1,
            'failed': 1,
        },
    }


def test_active_papers_is_empty_when_nothing_runs(client, db_session):
    """The common case: the indicator renders nothing rather than a zero."""
    assert client.get('/papers/active').json() == []


def _seed_patient(db_session, seeded_paper, identifier='Phenotype Test Patient'):
    family = (
        db_session.query(FamilyDB).filter(FamilyDB.paper_id == seeded_paper.id).one()
    )
    patient = PatientDB(
        paper_id=seeded_paper.id,
        family_id=family.id,
        identifier=identifier,
        **_patient_required_fields(identifier),
    )
    db_session.add(patient)
    db_session.commit()
    return patient


def _fake_ontology(names: dict[str, str]) -> MagicMock:
    ontology = MagicMock()
    ontology.get_term_name.side_effect = lambda term_id: names.get(term_id)
    return ontology


def test_create_phenotype(client, db_session, seeded_paper):
    patient = _seed_patient(db_session, seeded_paper)

    resp = client.post(
        f'/papers/{seeded_paper.id}/individuals/{patient.id}/phenotypes',
        json={'concept': 'Seizures'},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body['concept'] == 'Seizures'
    assert body['concept_evidence']['edited_by_name'] == 'Test User'
    assert body['concept_evidence']['edited_at'] is not None
    # No hpos row is created when hpo_id is omitted -- the response falls
    # back to the same "not yet linked" reasoning a pipeline-extracted but
    # unlinked phenotype would show.
    assert body['hpo'] == {
        'value': None,
        'reasoning': 'HPO linking not yet performed',
        'edited_by_user_id': None,
        'edited_by_name': None,
        'edited_by_is_active': None,
        'edited_at': None,
    }

    resp = client.post(
        f'/papers/{seeded_paper.id}/individuals/999999/phenotypes',
        json={'concept': 'Seizures'},
    )
    assert resp.status_code == 404

    resp = client.post(
        '/papers/999999/individuals/1/phenotypes',
        json={'concept': 'Seizures'},
    )
    assert resp.status_code == 404


def test_phenotypes_are_listed_alphabetically(client, db_session, seeded_paper):
    patient = _seed_patient(db_session, seeded_paper, 'Sorted Phenotypes Patient')
    for concept in ['seizures', 'Ataxia', 'microcephaly', 'Hypotonia']:
        resp = client.post(
            f'/papers/{seeded_paper.id}/individuals/{patient.id}/phenotypes',
            json={'concept': concept},
        )
        assert resp.status_code == 200

    resp = client.get(f'/papers/{seeded_paper.id}/individuals/{patient.id}/phenotypes')
    assert resp.status_code == 200
    assert [p['concept'] for p in resp.json()] == [
        'Ataxia',
        'Hypotonia',
        'microcephaly',
        'seizures',
    ]


def test_create_phenotype_with_hpo_id(client, db_session, seeded_paper):
    patient = _seed_patient(db_session, seeded_paper, 'Phenotype HPO Patient')
    ontology = _fake_ontology({'HP:0001250': 'Seizure'})

    with patch('lib.api.phenotype_edits.get_ontology', return_value=ontology):
        resp = client.post(
            f'/papers/{seeded_paper.id}/individuals/{patient.id}/phenotypes',
            json={'concept': 'Seizures', 'hpo_id': 'HP:0001250'},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body['hpo']['value'] == {'id': 'HP:0001250', 'name': 'Seizure'}
        assert body['hpo']['reasoning'] == 'Manually linked by curator'
        assert body['hpo']['edited_by_name'] == 'Test User'

        resp = client.post(
            f'/papers/{seeded_paper.id}/individuals/{patient.id}/phenotypes',
            json={'concept': 'Seizures', 'hpo_id': 'HP:9999999'},
        )
        assert resp.status_code == 400


def test_relink_phenotype_hpo(client, db_session, seeded_paper):
    patient = _seed_patient(db_session, seeded_paper, 'Relink Patient')
    phenotype = PhenotypeDB(
        paper_id=seeded_paper.id,
        patient_id=patient.id,
        concept='Seizures',
        concept_evidence=dict(value='Seizures', reasoning='test', quote='test'),
    )
    db_session.add(phenotype)
    db_session.commit()
    ontology = _fake_ontology({'HP:0001250': 'Seizure'})

    with patch('lib.api.phenotype_edits.get_ontology', return_value=ontology):
        resp = client.patch(
            f'/papers/{seeded_paper.id}/phenotypes/{phenotype.id}/hpo',
            json={'hpo_id': 'HP:0001250'},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body['hpo']['value'] == {'id': 'HP:0001250', 'name': 'Seizure'}
        assert body['hpo']['reasoning'] == 'Manually linked by curator'
        assert body['hpo']['edited_by_name'] == 'Test User'

        resp = client.patch(
            f'/papers/{seeded_paper.id}/phenotypes/{phenotype.id}/hpo',
            json={'hpo_id': None},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body['hpo']['value'] is None
        assert body['hpo']['reasoning'] == 'Unlinked by curator'
        assert body['hpo']['edited_by_name'] == 'Test User'
        assert body['hpo']['edited_at'] is not None
        # Re-linking updates the existing hpos row rather than creating a
        # second one -- phenotype_id is unique on that table.
        assert (
            db_session.query(HpoDB).filter(HpoDB.phenotype_id == phenotype.id).count()
            == 1
        )

        resp = client.patch(
            f'/papers/{seeded_paper.id}/phenotypes/{phenotype.id}/hpo',
            json={'hpo_id': 'HP:9999999'},
        )
        assert resp.status_code == 400

    resp = client.patch(
        f'/papers/{seeded_paper.id}/phenotypes/999999/hpo',
        json={'hpo_id': None},
    )
    assert resp.status_code == 404


def _stampable_phenotype(db_session, seeded_paper, patient, concept='Seizures'):
    phenotype = PhenotypeDB(
        paper_id=seeded_paper.id,
        patient_id=patient.id,
        concept=concept,
        concept_evidence=dict(value=concept, reasoning='test', quote='test'),
    )
    db_session.add(phenotype)
    db_session.commit()
    return phenotype


def test_phenotype_signoff_stamps_and_takes_back(client, db_session, seeded_paper):
    patient = _seed_patient(db_session, seeded_paper, 'Signoff Patient')
    first = _stampable_phenotype(db_session, seeded_paper, patient, 'Seizures')
    second = _stampable_phenotype(db_session, seeded_paper, patient, 'Ataxia')
    url = f'/papers/{seeded_paper.id}/phenotypes/signoff'

    resp = client.post(url, json={'phenotype_ids': [first.id]})
    assert resp.status_code == 200
    [body] = resp.json()
    assert body['id'] == first.id
    assert body['reviewed_at'] is not None
    assert body['reviewed_by']['email'] == 'tester@example.com'

    listed = client.get(
        f'/papers/{seeded_paper.id}/individuals/{patient.id}/phenotypes'
    ).json()
    assert {p['id']: p['reviewed_at'] is not None for p in listed} == {
        first.id: True,
        second.id: False,
    }

    resp = client.post(url, json={'phenotype_ids': [first.id], 'reviewed': False})
    assert resp.status_code == 200
    assert resp.json()[0]['reviewed_at'] is None
    assert resp.json()[0]['reviewed_by'] is None


def test_phenotype_signoff_refuses_unknown_ids_and_stamps_nothing(
    client, db_session, seeded_paper
):
    patient = _seed_patient(db_session, seeded_paper, 'Signoff Refusal Patient')
    phenotype = _stampable_phenotype(db_session, seeded_paper, patient)

    resp = client.post(
        f'/papers/{seeded_paper.id}/phenotypes/signoff',
        json={'phenotype_ids': [phenotype.id, 999999]},
    )
    assert resp.status_code == 404
    db_session.refresh(phenotype)
    assert phenotype.reviewed_at is None


def test_relinking_clears_the_phenotype_stamp(client, db_session, seeded_paper):
    """The stamp accepted the old term; the new one has not been reviewed."""
    patient = _seed_patient(db_session, seeded_paper, 'Relink Stamp Patient')
    phenotype = _stampable_phenotype(db_session, seeded_paper, patient)
    client.post(
        f'/papers/{seeded_paper.id}/phenotypes/signoff',
        json={'phenotype_ids': [phenotype.id]},
    )
    ontology = _fake_ontology({'HP:0001250': 'Seizure'})

    with patch('lib.api.phenotype_edits.get_ontology', return_value=ontology):
        resp = client.patch(
            f'/papers/{seeded_paper.id}/phenotypes/{phenotype.id}/hpo',
            json={'hpo_id': 'HP:0001250'},
        )
    assert resp.status_code == 200
    assert resp.json()['reviewed_at'] is None


def test_opening_the_hpo_review_snapshots_the_paper(client, db_session, seeded_paper):
    """A rejection in the review deletes the phenotype; this snapshot is the
    undo."""
    patient = _seed_patient(db_session, seeded_paper, 'II-1')

    with patch('lib.api.app.write_snapshot_safe') as snapshot:
        resp = client.post(
            f'/papers/{seeded_paper.id}/individuals/{patient.id}/phenotypes/review'
        )
        assert resp.status_code == 204
        missing = client.post(
            f'/papers/{seeded_paper.id}/individuals/999999/phenotypes/review'
        )
        assert missing.status_code == 404

    snapshot.assert_called_once()
    description = snapshot.call_args.kwargs['description']
    assert description.startswith('Before HPO review: ')
    assert description.endswith('II-1')


def test_create_phenotype_records_edit_history(client, db_session, seeded_paper):
    patient = _seed_patient(db_session, seeded_paper, 'Edit History Patient')

    resp = client.post(
        f'/papers/{seeded_paper.id}/individuals/{patient.id}/phenotypes',
        json={'concept': 'Seizures'},
    )
    assert resp.status_code == 200
    phenotype_id = resp.json()['id']
    edits = db_session.query(EditDB).filter(EditDB.phenotype_id == phenotype_id).all()
    assert {e.field_name for e in edits} == {'concept'}

    ontology = _fake_ontology({'HP:0001250': 'Seizure'})
    with patch('lib.api.phenotype_edits.get_ontology', return_value=ontology):
        resp = client.post(
            f'/papers/{seeded_paper.id}/individuals/{patient.id}/phenotypes',
            json={'concept': 'Ataxia', 'hpo_id': 'HP:0001250'},
        )
    assert resp.status_code == 200
    phenotype_id = resp.json()['id']
    concept_edits = (
        db_session.query(EditDB).filter(EditDB.phenotype_id == phenotype_id).all()
    )
    assert {e.field_name for e in concept_edits} == {'concept'}
    hpo_row = db_session.query(HpoDB).filter(HpoDB.phenotype_id == phenotype_id).one()
    hpo_edits = db_session.query(EditDB).filter(EditDB.hpo_link_id == hpo_row.id).all()
    assert {e.field_name for e in hpo_edits} == {'hpo'}


def test_relink_phenotype_hpo_records_edit_history(client, db_session, seeded_paper):
    patient = _seed_patient(db_session, seeded_paper, 'Relink Edit History Patient')
    phenotype = PhenotypeDB(
        paper_id=seeded_paper.id,
        patient_id=patient.id,
        concept='Seizures',
        concept_evidence=dict(value='Seizures', reasoning='test', quote='test'),
        hpo=HpoDB(hpo_id='HP:0001250', hpo_name='Seizure', reasoning='Fuzzy match'),
    )
    db_session.add(phenotype)
    db_session.commit()

    ontology = _fake_ontology({'HP:0002066': 'Gait ataxia'})
    with patch('lib.api.phenotype_edits.get_ontology', return_value=ontology):
        resp = client.patch(
            f'/papers/{seeded_paper.id}/phenotypes/{phenotype.id}/hpo',
            json={'hpo_id': 'HP:0002066'},
        )
    assert resp.status_code == 200
    assert resp.json()['hpo']['edited_at'] is not None

    db_session.refresh(phenotype)
    edit = (
        db_session.query(EditDB)
        .filter(EditDB.hpo_link_id == phenotype.hpo.id, EditDB.field_name == 'hpo')
        .one()
    )
    assert edit.old_value == '"HP:0001250"'


def test_deleting_hpo_link_cascades_its_edit_history(client, db_session, seeded_paper):
    # handle_hpo_linking's delete-then-insert (an agent re-run) deletes just
    # the HpoDB row, not the parent phenotype -- edits.hpo_link_id must
    # CASCADE so a prior curator relink's history doesn't survive as a stale,
    # now-incorrect "manually entered" signal for the link the agent just
    # replaced.
    patient = _seed_patient(db_session, seeded_paper, 'Cascade Patient')
    phenotype = PhenotypeDB(
        paper_id=seeded_paper.id,
        patient_id=patient.id,
        concept='Seizures',
        concept_evidence=dict(value='Seizures', reasoning='test', quote='test'),
    )
    db_session.add(phenotype)
    db_session.commit()

    ontology = _fake_ontology({'HP:0001250': 'Seizure'})
    with patch('lib.api.phenotype_edits.get_ontology', return_value=ontology):
        client.patch(
            f'/papers/{seeded_paper.id}/phenotypes/{phenotype.id}/hpo',
            json={'hpo_id': 'HP:0001250'},
        )
    db_session.refresh(phenotype)
    hpo_id = phenotype.hpo.id
    assert db_session.query(EditDB).filter(EditDB.hpo_link_id == hpo_id).count() == 1

    # Simulate handle_hpo_linking's delete-then-insert of a fresh, agent-only
    # link for the same phenotype.
    db_session.query(HpoDB).filter(HpoDB.id == hpo_id).delete()
    db_session.add(
        HpoDB(
            phenotype_id=phenotype.id,
            hpo_id='HP:0002066',
            hpo_name='Gait ataxia',
            reasoning='Fuzzy match',
        )
    )
    db_session.commit()

    assert db_session.query(EditDB).filter(EditDB.hpo_link_id == hpo_id).count() == 0
    resp = client.get(f'/papers/{seeded_paper.id}/individuals/{patient.id}/phenotypes')
    [body] = resp.json()
    assert body['hpo']['edited_at'] is None


def test_extracted_hpo_link_has_no_curator_attribution(
    client, db_session, seeded_paper
):
    # An HpoDB row built the way the extraction pipeline builds one (see
    # lib/models/converters.py's hpo_to_db) never goes through a curator
    # endpoint, so it has no 'hpo' edits row -- it must carry no edited_*
    # attribution rather than reporting a curator edit.
    patient = _seed_patient(db_session, seeded_paper, 'Extraction Patient')
    phenotype = PhenotypeDB(
        paper_id=seeded_paper.id,
        patient_id=patient.id,
        concept='Seizures',
        concept_evidence=dict(value='Seizures', reasoning='test', quote='test'),
        hpo=HpoDB(hpo_id='HP:0001250', hpo_name='Seizure', reasoning='Fuzzy match'),
    )
    db_session.add(phenotype)
    db_session.commit()

    resp = client.get(f'/papers/{seeded_paper.id}/individuals/{patient.id}/phenotypes')
    assert resp.status_code == 200
    [body] = resp.json()
    assert body['hpo']['edited_at'] is None


def test_delete_phenotype(client, db_session, seeded_paper, test_user):
    patient = _seed_patient(db_session, seeded_paper, 'Delete Phenotype Patient')
    phenotype = PhenotypeDB(
        paper_id=seeded_paper.id,
        patient_id=patient.id,
        concept='Seizures',
        concept_evidence=dict(value='Seizures', reasoning='test', quote='test'),
        hpo=HpoDB(hpo_id='HP:0001250', hpo_name='Seizure', reasoning='Fuzzy match'),
    )
    db_session.add(phenotype)
    db_session.commit()
    phenotype_id = phenotype.id
    hpo_id = phenotype.hpo.id

    resp = client.delete(f'/papers/999999/phenotypes/{phenotype_id}')
    assert resp.status_code == 404

    resp = client.delete(f'/papers/{seeded_paper.id}/phenotypes/{phenotype_id}')
    assert resp.status_code == 204
    assert db_session.get(PhenotypeDB, phenotype_id) is None
    # Cascade: the linked hpos row goes with it.
    assert db_session.get(HpoDB, hpo_id) is None

    log_entry = (
        db_session.query(DeletionLogDB)
        .filter(
            DeletionLogDB.entity_type == 'phenotype',
            DeletionLogDB.entity_id == phenotype_id,
        )
        .one()
    )
    assert log_entry.paper_id == seeded_paper.id
    assert log_entry.identifier_snapshot == 'Seizures'
    assert log_entry.deleted_by_user_id == test_user.id

    resp = client.delete(f'/papers/{seeded_paper.id}/phenotypes/{phenotype_id}')
    assert resp.status_code == 404


def test_search_hpo_terms(client):
    fake_candidates = [
        HpoCandidate(id='HP:0001250', name='Seizure', similarity_score=95.0),
    ]
    with patch('lib.api.app.find_matching_hpo_terms', return_value=fake_candidates):
        resp = client.get('/hpo/search', params={'text': 'seizure'})
        assert resp.status_code == 200
        assert resp.json() == [
            {'id': 'HP:0001250', 'name': 'Seizure', 'similarity_score': 95.0}
        ]

    resp = client.get('/hpo/search', params={'text': 'a'})
    assert resp.status_code == 422


def _seed_phenotype(db_session, patient, concept='Seizures', **kw) -> PhenotypeDB:
    phenotype = PhenotypeDB(
        paper_id=patient.paper_id,
        patient_id=patient.id,
        concept=concept,
        concept_evidence=dict(value=concept, reasoning='test', quote='test'),
        **kw,
    )
    db_session.add(phenotype)
    db_session.flush()
    return phenotype


def _hpo_linking_phenotype_ids(db_session, paper_id) -> set[int]:
    return {
        t.phenotype_id
        for t in db_session.query(TaskDB).filter(
            TaskDB.paper_id == paper_id, TaskDB.type == TaskType.HPO_LINKING
        )
    }


def test_phenotype_extraction_queues_hpo_linking_whatever_the_patients_variants(
    db_session, seeded_paper, seeded_variant
):
    """Every phenotype the run produced gets a linking task, linked to a
    variant or not -- except one the extraction already linked from the
    cache. Linking used to wait for a variant occurrence, which left a
    curator's phenotype re-run linking nothing."""
    from lib.tasks.misc import enqueue_successors

    linked = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant
    ).patient
    unlinked = _seed_patient(db_session, seeded_paper, 'No Variant Patient')
    linked_phenotype = _seed_phenotype(db_session, linked)
    already_linked = _seed_phenotype(db_session, linked, 'Ataxia')
    already_linked.hpo = HpoDB(hpo_id='HP:0001251', hpo_name='Ataxia', reasoning='x')
    unlinked_phenotype = _seed_phenotype(db_session, unlinked)

    for patient in (linked, unlinked):
        task = TaskDB(
            paper_id=seeded_paper.id,
            type=TaskType.PHENOTYPE_EXTRACTION,
            patient_id=patient.id,
            status=TaskStatus.COMPLETED,
        )
        db_session.add(task)
        db_session.flush()
        enqueue_successors(db_session, task)

    assert _hpo_linking_phenotype_ids(db_session, seeded_paper.id) == {
        linked_phenotype.id,
        unlinked_phenotype.id,
    }


def test_individual_variant_occurrences_queues_no_hpo_linking(
    db_session, seeded_paper, seeded_variant
):
    """Linking hangs off phenotype extraction alone now; occurrences
    completing queues none, so an occurrences re-run never re-links."""
    from lib.tasks.misc import enqueue_successors

    occurrence = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant
    )
    _seed_phenotype(db_session, occurrence.patient)
    task = TaskDB(
        paper_id=seeded_paper.id,
        type=TaskType.INDIVIDUAL_VARIANT_OCCURRENCES,
        status=TaskStatus.COMPLETED,
    )
    db_session.add(task)
    db_session.flush()

    enqueue_successors(db_session, task)

    assert _hpo_linking_phenotype_ids(db_session, seeded_paper.id) == set()


def test_create_occurrence_does_not_queue_hpo_linking(
    client, db_session, seeded_paper, seeded_variant
):
    patient = _seed_patient(db_session, seeded_paper, 'Hand Linked Patient')
    _seed_phenotype(db_session, patient)
    db_session.commit()

    resp = client.post(
        f'/papers/{seeded_paper.id}/occurrences',
        json={
            'patient_id': patient.id,
            'variant_id': seeded_variant.id,
            'zygosity': 'Heterozygous',
            'inheritance': 'Unknown',
            'variant_inheritance': 'Unknown',
            'testing_methods': [],
        },
    )
    assert resp.status_code == 200
    assert _hpo_linking_phenotype_ids(db_session, seeded_paper.id) == set()


def test_load_hpo_link_cache(db_session, seeded_paper):
    from lib.tasks.hpo_link_cache import load_hpo_link_cache

    patient = _seed_patient(db_session, seeded_paper, 'Cache Patient')

    def link(concept, hpo_id, **kw):
        phenotype = _seed_phenotype(db_session, patient, concept, **kw)
        phenotype.hpo = HpoDB(hpo_id=hpo_id, hpo_name=hpo_id, reasoning='x')
        db_session.flush()
        return phenotype

    curated = link('Seizures', 'HP:CURATED')
    db_session.add(EditDB(hpo_link_id=curated.hpo.id, field_name='hpo'))
    link('  seizures ', 'HP:LATER_AGENT')
    link('Short stature', 'HP:FIRST')
    link('short  STATURE', 'HP:SECOND')
    link('No seizures', 'HP:NEGATED', negated=True)
    link('Maternal ataxia', 'HP:FAMILY', family_history=True)
    link('Unmatched', None)
    # A concept carrying a measurement is reused like any other; a stale
    # link is replaced by re-running the paper, not kept out of the cache.
    link('LDL cholesterol 132 mg/dl', 'HP:AGENT_MEASURED')
    measured = link('HDL cholesterol 44 mg/dl', 'HP:CURATED_MEASURED')
    db_session.add(EditDB(hpo_link_id=measured.hpo.id, field_name='hpo'))
    link('HDL cholesterol 44 mg/dl', 'HP:LATER_AGENT_MEASURED')
    db_session.flush()

    cache = load_hpo_link_cache(db_session)

    assert {key: entry.hpo_id for key, entry in cache.items()} == {
        'seizures': 'HP:CURATED',
        'short stature': 'HP:SECOND',
        'ldl cholesterol 132 mg/dl': 'HP:AGENT_MEASURED',
        'hdl cholesterol 44 mg/dl': 'HP:CURATED_MEASURED',
    }
    assert cache['seizures'].curated
    assert cache['seizures'].source_phenotype_id == curated.id


def test_phenotype_extraction_takes_cached_hpo_links(
    db_session, seeded_paper, monkeypatch
):
    from lib.models import ExtractedPhenotype, PhenotypeExtractionOutput
    from lib.tasks import hpo_link_cache
    from lib.tasks.handlers import handle_phenotype_extraction

    patient = _seed_patient(db_session, seeded_paper, 'Cache Hit Patient')
    task = TaskDB(
        paper_id=seeded_paper.id,
        type=TaskType.PHENOTYPE_EXTRACTION,
        patient_id=patient.id,
        status=TaskStatus.RUNNING,
        # No curator note: a note on the run, like paper-wide notes, skips the
        # cache so the HPO agent sees it (test_a_note_on_the_run_skips_the_cache).
    )
    anchored = document_anchored_md_path(seeded_paper.id)
    anchored.parent.mkdir(parents=True, exist_ok=True)
    anchored.write_text('[paragraph-1] The proband had q.\n')
    db_session.add(task)
    db_session.commit()
    # The source of the cached link: a phenotype on another patient in this
    # paper, named in the reused reasoning instead of its id.
    origin_patient = _seed_patient(db_session, seeded_paper, 'Origin Patient')
    origin = PhenotypeDB(
        paper_id=seeded_paper.id,
        patient_id=origin_patient.id,
        concept='Seizures',
        concept_evidence={'value': 'Seizures', 'reasoning': 'r', 'citations': []},
    )
    db_session.add(origin)
    db_session.commit()
    monkeypatch.setattr(
        hpo_link_cache,
        '_cache',
        {
            'seizures': hpo_link_cache.CachedHpoLink(
                'HP:0001250', 'Seizure', origin.id, True
            )
        },
    )
    monkeypatch.setattr(hpo_link_cache, '_loaded_at', time.monotonic())

    def extracted(concept, **kw):
        return ExtractedPhenotype(
            patient_id=patient.id,
            concept=dict(
                value=concept,
                reasoning='r',
                citations=[dict(anchor='paragraph-1', quote='q')],
            ),
            onset=None,
            location=None,
            severity=None,
            modifier=None,
            **kw,
        )

    result = MagicMock()
    result.final_output = PhenotypeExtractionOutput(
        phenotypes=[
            extracted('SEIZURES'),
            extracted('Seizures', negated=True),
            extracted('Ataxia'),
        ]
    )
    with patch('lib.tasks.handlers.Runner.run', return_value=result):
        asyncio.run(handle_phenotype_extraction(task.id))

    db_session.expire_all()
    rows = {
        (p.concept, p.negated): p
        for p in db_session.query(PhenotypeDB).filter(
            PhenotypeDB.patient_id == patient.id
        )
    }
    hit = rows[('SEIZURES', False)].hpo
    assert (hit.hpo_id, hit.hpo_name) == ('HP:0001250', 'Seizure')
    assert hit.reasoning == (
        'Reused the link HP:0001250 (Seizure) already made by a curator '
        'for Origin Patient in this paper for the identical concept.'
    )
    assert str(origin.id) not in hit.reasoning.replace('HP:0001250', '')
    assert rows[('Seizures', True)].hpo is None
    assert rows[('Ataxia', False)].hpo is None


@pytest.mark.parametrize(
    ('source_reasoning', 'curated', 'expected_tail'),
    [
        # The agent's link: its reasoning comes along.
        (
            'Recurrent unprovoked seizures.',
            False,
            ' Original reasoning: Recurrent unprovoked seizures.',
        ),
        # A reuse of a reuse passes on the original, never nesting the chain.
        (
            'Reused the link HP:0001250 (Seizure) already made for X in another '
            'paper for the identical concept. Original reasoning: Fits.',
            False,
            ' Original reasoning: Fits.',
        ),
        # A reuse from before the original was carried has none to pass on.
        (
            'Reused the link HP:0001250 (Seizure) already made for X in another '
            'paper for the identical concept.',
            False,
            '',
        ),
        # A curator's link: 'Manually linked by curator' adds nothing.
        ('Manually linked by curator', True, ''),
    ],
)
def test_reused_hpo_link_reasoning_carries_the_original(
    db_session, seeded_paper, source_reasoning, curated, expected_tail
):
    from lib.tasks.handlers import reused_hpo_link_reasoning
    from lib.tasks.hpo_link_cache import CachedHpoLink

    origin_patient = _seed_patient(db_session, seeded_paper, 'Origin Patient')
    origin = PhenotypeDB(
        paper_id=seeded_paper.id,
        patient_id=origin_patient.id,
        concept='Seizures',
        concept_evidence={'value': 'Seizures', 'reasoning': 'r', 'citations': []},
        hpo=HpoDB(hpo_id='HP:0001250', hpo_name='Seizure', reasoning=source_reasoning),
    )
    db_session.add(origin)
    db_session.commit()

    reasoning = reused_hpo_link_reasoning(
        db_session,
        CachedHpoLink('HP:0001250', 'Seizure', origin.id, curated),
        seeded_paper.id,
    )

    by = ' by a curator' if curated else ''
    assert reasoning == (
        f'Reused the link HP:0001250 (Seizure) already made{by} for Origin '
        f'Patient in this paper for the identical concept.{expected_tail}'
    )


def test_backfill_adds_the_original_to_old_reused_hpo_links(db_session, seeded_paper):
    """lib.bin.backfill_reused_hpo_reasoning finds the original by concept and
    term, as the cache would, and leaves curated, already-filled and orphaned
    reuses, and their updated_at, as they are."""
    from lib.bin.backfill_reused_hpo_reasoning import backfill

    patient = _seed_patient(db_session, seeded_paper, 'Backfill Patient')
    reused = 'Reused the link {} already made{} for X in another paper for the identical concept.'

    def phenotype(concept, hpo_id, reasoning):
        row = PhenotypeDB(
            paper_id=seeded_paper.id,
            patient_id=patient.id,
            concept=concept,
            concept_evidence={'value': concept, 'reasoning': 'r', 'citations': []},
            hpo=HpoDB(hpo_id=hpo_id, hpo_name='n', reasoning=reasoning),
        )
        db_session.add(row)
        db_session.commit()
        return row.hpo

    phenotype('Seizures', 'HP:0001250', 'Old agent reasoning.')
    phenotype('seizures ', 'HP:0001250', 'Agent reasoning.')
    plain = phenotype('SEIZURES', 'HP:0001250', reused.format('HP:0001250 (n)', ''))
    by_curator = phenotype(
        'Seizures', 'HP:0001250', reused.format('HP:0001250 (n)', ' by a curator')
    )
    filled = phenotype(
        'Seizures',
        'HP:0001250',
        reused.format('HP:0001250 (n)', '') + ' Original reasoning: Kept.',
    )
    orphan = phenotype('Ataxia', 'HP:0001251', reused.format('HP:0001251 (n)', ''))
    stamp = plain.updated_at

    assert backfill(db_session) == (1, 1)
    db_session.commit()
    db_session.expire_all()

    assert plain.reasoning.endswith(
        'identical concept. Original reasoning: Agent reasoning.'
    )
    assert plain.updated_at == stamp
    assert 'Original reasoning' not in by_curator.reasoning
    assert filled.reasoning.endswith('Original reasoning: Kept.')
    assert 'Original reasoning' not in orphan.reasoning
    assert backfill(db_session) == (0, 1)


def test_phenotype_extraction_skips_cached_hpo_links_given_a_curator_note(
    db_session, seeded_paper, monkeypatch
):
    """A link made without the curator's note, which comes down to HPO linking,
    must not stand in for the HPO agent, which would never see it."""
    from lib.models import ExtractedPhenotype, PhenotypeExtractionOutput
    from lib.tasks import hpo_link_cache
    from lib.tasks.handlers import handle_phenotype_extraction

    patient = _seed_patient(db_session, seeded_paper, 'Context Patient')
    task = TaskDB(
        paper_id=seeded_paper.id,
        type=TaskType.PHENOTYPE_EXTRACTION,
        patient_id=patient.id,
        status=TaskStatus.RUNNING,
        additional_context='Treat all seizures as febrile.',
        context_origin=TaskType.PDF_PARSING,
    )
    anchored = document_anchored_md_path(seeded_paper.id)
    anchored.parent.mkdir(parents=True, exist_ok=True)
    anchored.write_text('[paragraph-1] The proband had q.\n')
    db_session.add(task)
    db_session.commit()
    origin_patient = _seed_patient(db_session, seeded_paper, 'Origin Patient')
    origin = PhenotypeDB(
        paper_id=seeded_paper.id,
        patient_id=origin_patient.id,
        concept='Seizures',
        concept_evidence={'value': 'Seizures', 'reasoning': 'r', 'citations': []},
    )
    db_session.add(origin)
    db_session.commit()
    monkeypatch.setattr(
        hpo_link_cache,
        '_cache',
        {
            'seizures': hpo_link_cache.CachedHpoLink(
                'HP:0001250', 'Seizure', origin.id, True
            )
        },
    )
    monkeypatch.setattr(hpo_link_cache, '_loaded_at', time.monotonic())

    result = MagicMock()
    result.final_output = PhenotypeExtractionOutput(
        phenotypes=[
            ExtractedPhenotype(
                patient_id=patient.id,
                concept=dict(
                    value='Seizures',
                    reasoning='r',
                    citations=[dict(anchor='paragraph-1', quote='q')],
                ),
                onset=None,
                location=None,
                severity=None,
                modifier=None,
            )
        ]
    )
    with patch('lib.tasks.handlers.Runner.run', return_value=result):
        asyncio.run(handle_phenotype_extraction(task.id))

    db_session.expire_all()
    row = (
        db_session.query(PhenotypeDB).filter(PhenotypeDB.patient_id == patient.id).one()
    )
    assert row.hpo is None  # left for HPO_LINKING to link, with the context


def _first_message(run) -> str:
    """The first message a patched Runner.run was given, as text."""
    message = run.call_args.args[1]
    return message if isinstance(message, str) else json.dumps(message)


def test_variant_harmonization_prompt_carries_an_inherited_note_last(
    db_session, seeded_paper, seeded_variant
):
    from lib.tasks.handlers import handle_variant_harmonization

    task = TaskDB(
        paper_id=seeded_paper.id,
        type=TaskType.VARIANT_HARMONIZATION,
        variant_id=seeded_variant.id,
        status=TaskStatus.RUNNING,
        additional_context='Use GRCh37 throughout.',
        context_origin=TaskType.VARIANT_EXTRACTION,
    )
    db_session.add(task)
    db_session.commit()

    with patch(
        'lib.tasks.handlers.Runner.run', side_effect=RuntimeError('stop')
    ) as run:
        with pytest.raises(RuntimeError):
            asyncio.run(handle_variant_harmonization(task.id))

    message = _first_message(run)
    assert message.endswith('\nUse GRCh37 throughout.')
    assert 'supplied to Variant Extraction' in message
    assert message.index(VARIANT_HARMONIZATION_AGENT_INSTRUCTIONS[:80]) < message.index(
        'Use GRCh37 throughout.'
    )


def test_hpo_linking_prompt_carries_an_inherited_note_last(db_session, seeded_paper):
    from lib.tasks.handlers import handle_hpo_linking

    patient = _seed_patient(db_session, seeded_paper, 'HPO Patient')
    phenotype = _seed_phenotype(db_session, patient)
    task = TaskDB(
        paper_id=seeded_paper.id,
        type=TaskType.HPO_LINKING,
        phenotype_id=phenotype.id,
        status=TaskStatus.RUNNING,
        additional_context='Onset was in infancy.',
        context_origin=TaskType.PHENOTYPE_EXTRACTION,
    )
    db_session.add(task)
    db_session.commit()

    with (
        patch('lib.tasks.handlers.paper_text', return_value='paper'),
        patch('lib.tasks.handlers.candidate_terms', return_value=[]),
        patch('lib.tasks.handlers.Runner.run', side_effect=RuntimeError('stop')) as run,
    ):
        with pytest.raises(RuntimeError):
            asyncio.run(handle_hpo_linking(task.id))

    note = run.call_args.args[1][-1]['content']
    assert note.endswith('\nOnset was in infancy.')
    assert 'supplied to Phenotype Extraction' in note


def test_hpo_linking_reads_the_phenotype_against_the_paper(db_session, seeded_paper):
    """The linker gets the paper, its instructions, then the phenotype with
    the passages it came from and its qualifiers: from the concept label
    alone its links were too literal. Paper first and instructions second so
    both are prompt-cache prefixes the paper's other HPO runs read."""
    from lib.agents.hpo_linking_agent import HPO_LINKING_AGENT_INSTRUCTIONS
    from lib.tasks.handlers import handle_hpo_linking

    patient = _seed_patient(db_session, seeded_paper, 'Proband II-1')
    phenotype = PhenotypeDB(
        paper_id=seeded_paper.id,
        patient_id=patient.id,
        concept='Hypoplasia',
        concept_evidence=dict(
            value='Hypoplasia',
            reasoning='stated for the proband',
            citations=[dict(anchor='paragraph-4', quote='a thin corpus callosum')],
        ),
        location='corpus callosum',
    )
    db_session.add(phenotype)
    db_session.flush()
    task = TaskDB(
        paper_id=seeded_paper.id,
        type=TaskType.HPO_LINKING,
        phenotype_id=phenotype.id,
        status=TaskStatus.RUNNING,
    )
    db_session.add(task)
    db_session.commit()

    with (
        patch('lib.tasks.handlers.paper_text', return_value='THE PAPER BODY'),
        patch('lib.tasks.handlers.candidate_terms', return_value=[]),
        patch('lib.tasks.handlers.Runner.run', side_effect=RuntimeError('stop')) as run,
    ):
        with pytest.raises(RuntimeError):
            asyncio.run(handle_hpo_linking(task.id))

    paper, instructions, data = [item['content'] for item in run.call_args.args[1]]
    assert 'THE PAPER BODY' in paper
    assert instructions == HPO_LINKING_AGENT_INSTRUCTIONS
    assert '"individual": "Proband II-1"' in data
    assert '"concept_citations": "a thin corpus callosum (paragraph-4)"' in data
    assert '"concept_basis": "stated for the proband"' in data
    assert '"location": "corpus callosum"' in data


def test_hpo_linking_stores_the_link_after_its_first_session_closed(
    db_session, seeded_paper
):
    """The handler reads the phenotype in one session and stores the link in
    another. Everything it needs from the row has to be copied out of the
    first, which commits and expires the row on exit: reading an attribute
    of it from the second raised DetachedInstanceError (seen on dev-caa as
    a failed HPO Linking task)."""
    from lib.models.evidence_block import ReasoningBlock
    from lib.models.phenotype import HPOTerm
    from lib.tasks.handlers import handle_hpo_linking

    patient = _seed_patient(db_session, seeded_paper, 'Stored Patient')
    phenotype = _seed_phenotype(db_session, patient)
    task = TaskDB(
        paper_id=seeded_paper.id,
        type=TaskType.HPO_LINKING,
        phenotype_id=phenotype.id,
        status=TaskStatus.RUNNING,
    )
    db_session.add(task)
    db_session.commit()

    result = MagicMock()
    result.final_output = ReasoningBlock[HPOTerm](
        value=HPOTerm(id='HP:0001250', name='Seizure'), reasoning='exact match'
    )
    with (
        patch('lib.tasks.handlers.paper_text', return_value='paper'),
        patch('lib.tasks.handlers.candidate_terms', return_value=[]),
        patch('lib.tasks.handlers.Runner.run', return_value=result),
        patch('lib.tasks.handlers.remember_hpo_link'),
    ):
        asyncio.run(handle_hpo_linking(task.id))

    link = db_session.query(HpoDB).filter(HpoDB.phenotype_id == phenotype.id).one()
    assert (link.hpo_id, link.hpo_name) == ('HP:0001250', 'Seizure')


def test_hpo_link_cache_reloads_after_interval(db_session, seeded_paper, monkeypatch):
    """A curator's relink lands in the API process; the worker's cache only
    sees it by reloading from the database."""
    from lib.tasks import hpo_link_cache

    patient = _seed_patient(db_session, seeded_paper, 'Reload Patient')
    phenotype = _seed_phenotype(db_session, patient)
    phenotype.hpo = HpoDB(hpo_id='HP:OLD', hpo_name='Old', reasoning='x')
    db_session.commit()
    now = [1000.0]
    monkeypatch.setattr(hpo_link_cache.time, 'monotonic', lambda: now[0])
    monkeypatch.setattr(hpo_link_cache, '_cache', None)

    assert hpo_link_cache.lookup_hpo_link('Seizures').hpo_id == 'HP:OLD'

    phenotype.hpo.hpo_id = 'HP:NEW'
    db_session.commit()
    now[0] += hpo_link_cache.RELOAD_INTERVAL_S
    assert hpo_link_cache.lookup_hpo_link('Seizures').hpo_id == 'HP:OLD'

    now[0] += 1
    assert hpo_link_cache.lookup_hpo_link('Seizures').hpo_id == 'HP:NEW'


def test_create_task_refused_while_paper_has_tasks_in_flight(
    client, db_session, seeded_paper
):
    running = TaskDB(
        paper_id=seeded_paper.id, type=TaskType.HPO_LINKING, status=TaskStatus.RUNNING
    )
    db_session.add(running)
    db_session.commit()

    with patch('lib.api.app.write_snapshot_safe') as snapshot:
        resp = client.post(
            f'/papers/{seeded_paper.id}/tasks',
            json={'type': 'Paper MONDO Linking', 'skip_successors': False},
        )

    assert resp.status_code == 409
    assert resp.json()['detail'] == (
        '1 task still pending or running (Matching phenotypes to HPO terms). '
        'Wait for it to finish before re-running.'
    )
    # Refused before the pre-rerun snapshot: a mid-run snapshot is the thing
    # this guard exists to prevent.
    snapshot.assert_not_called()
    assert (
        db_session.query(TaskDB)
        .filter(TaskDB.type == TaskType.PAPER_MONDO_LINKING)
        .count()
        == 0
    )

    running.status = TaskStatus.COMPLETED
    db_session.commit()
    with patch('lib.api.app.write_snapshot_safe'):
        resp = client.post(
            f'/papers/{seeded_paper.id}/tasks',
            json={'type': 'Paper MONDO Linking', 'skip_successors': False},
        )
    assert resp.status_code == 200


def test_chat_queue_task_refused_while_paper_has_tasks_in_flight(
    db_session, seeded_paper, test_user
):
    from agents.tool_context import ToolContext

    from lib.agents.chat_agent import ChatRunContext, _make_queue_task_tool

    db_session.add(
        TaskDB(
            paper_id=seeded_paper.id,
            type=TaskType.HPO_LINKING,
            status=TaskStatus.PENDING,
        )
    )
    db_session.commit()
    run_context = ChatRunContext()
    tool = _make_queue_task_tool(seeded_paper.id, test_user.id)

    with patch('lib.agents.chat_agent.write_snapshot_safe') as snapshot:
        args = '{"task_type": "Paper MONDO Linking"}'
        reply = asyncio.run(
            tool.on_invoke_tool(
                ToolContext(
                    context=run_context,
                    tool_name='queue_task',
                    tool_call_id='call-1',
                    tool_arguments=args,
                ),
                args,
            )
        )

    assert reply == (
        '1 task still pending or running (Matching phenotypes to HPO terms). '
        'Wait for it to finish before re-running.'
    )
    assert run_context.confirmation is None
    snapshot.assert_not_called()


def _seed_flag(db_session, seeded_paper, *, subject, patient_id=None):
    flag = FlagDB(
        paper_id=seeded_paper.id,
        patient_id=patient_id,
        source='INDIVIDUAL_EXTRACTION',
        kind='excluded',
        subject=subject,
        evidence={
            'value': subject,
            'reasoning': 'rule 2: nothing stated about them',
            'citations': [{'anchor': 'paragraph-3', 'quote': 'her sister'}],
        },
    )
    db_session.add(flag)
    db_session.flush()
    return flag


def test_list_flags_links_the_patient_and_puts_open_flags_first(
    client, db_session, seeded_paper
):
    patient = _seed_patient(db_session, seeded_paper, identifier='Patient 1')
    about_patient = _seed_flag(
        db_session, seeded_paper, subject='chosen as proband', patient_id=patient.id
    )
    about_nobody = _seed_flag(db_session, seeded_paper, subject='untested sister')

    resp = client.post(
        f'/papers/{seeded_paper.id}/flags/{about_patient.id}/resolve',
        json={'note': 'agree'},
    )
    assert resp.status_code == 200

    resp = client.get(f'/papers/{seeded_paper.id}/flags')
    assert resp.status_code == 200
    rows = resp.json()
    assert [r['subject'] for r in rows] == ['untested sister', 'chosen as proband']
    assert rows[0]['patient_id'] is None
    assert rows[0]['resolved_by'] is None
    assert rows[0]['evidence']['citations'][0]['anchor'] == 'paragraph-3'
    assert rows[1]['patient_id'] == patient.id
    assert rows[1]['resolution_note'] == 'agree'
    assert rows[1]['resolved_by'] is not None
    assert about_nobody.resolved_at is None


def test_resolve_flag_is_one_way(client, db_session, seeded_paper, test_user):
    """A resolution is who looked, when, and what they decided; there is no
    reopen, so a second resolve is refused rather than re-attributed."""
    flag = _seed_flag(db_session, seeded_paper, subject='untested sister')

    resp = client.post(
        f'/papers/{seeded_paper.id}/flags/{flag.id}/resolve',
        json={'note': 'curator added her by hand'},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body['resolved_by_user_id'] == test_user.id
    assert body['resolved_by']['id'] == test_user.id
    assert body['resolved_at'] is not None
    assert body['resolution_note'] == 'curator added her by hand'

    resp = client.post(f'/papers/{seeded_paper.id}/flags/{flag.id}/resolve', json={})
    assert resp.status_code == 409
    body = client.get(f'/papers/{seeded_paper.id}/flags').json()[0]
    assert body['resolution_note'] == 'curator added her by hand'


def test_resolve_flags_in_bulk_keeps_earlier_resolutions(
    client, db_session, seeded_paper, test_user
):
    """'Resolve all' sends the ids it was showing; one that was resolved in
    the meantime keeps its own note rather than being refused or
    overwritten, and an id from nowhere fails the whole request."""
    first = _seed_flag(db_session, seeded_paper, subject='broader term')
    second = _seed_flag(db_session, seeded_paper, subject='qualifier dropped')
    third = _seed_flag(db_session, seeded_paper, subject='severity dropped')
    resp = client.post(
        f'/papers/{seeded_paper.id}/flags/{third.id}/resolve',
        json={'note': 'looked at this one'},
    )
    assert resp.status_code == 200

    resp = client.post(
        f'/papers/{seeded_paper.id}/flags/resolve',
        json={
            'flag_ids': [first.id, second.id, third.id],
            'note': 'HPO terms accepted',
        },
    )
    assert resp.status_code == 200
    by_id = {row['id']: row for row in resp.json()}
    assert set(by_id) == {first.id, second.id, third.id}
    assert by_id[first.id]['resolution_note'] == 'HPO terms accepted'
    assert by_id[second.id]['resolution_note'] == 'HPO terms accepted'
    assert by_id[first.id]['resolved_by']['id'] == test_user.id
    assert by_id[third.id]['resolution_note'] == 'looked at this one'

    resp = client.post(
        f'/papers/{seeded_paper.id}/flags/resolve',
        json={'flag_ids': [first.id, 999999], 'note': 'x'},
    )
    assert resp.status_code == 404
    resp = client.post(
        f'/papers/{seeded_paper.id}/flags/resolve', json={'flag_ids': []}
    )
    assert resp.status_code == 422


def test_flag_endpoints_404_for_the_wrong_paper(client, db_session, seeded_paper):
    flag = _seed_flag(db_session, seeded_paper, subject='untested sister')
    assert client.get('/papers/999999/flags').status_code == 404
    resp = client.post(f'/papers/999999/flags/{flag.id}/resolve', json={})
    assert resp.status_code == 404
    resp = client.post('/papers/999999/flags/resolve', json={'flag_ids': [flag.id]})
    assert resp.status_code == 404


def test_deleting_a_patient_drops_the_flag_about_them(client, db_session, seeded_paper):
    patient = _seed_patient(db_session, seeded_paper, identifier='Patient 1')
    _seed_flag(db_session, seeded_paper, subject='about P1', patient_id=patient.id)
    _seed_flag(db_session, seeded_paper, subject='about nobody')

    resp = client.delete(f'/papers/{seeded_paper.id}/individuals/{patient.id}')
    assert resp.status_code == 204
    db_session.expire_all()
    rows = client.get(f'/papers/{seeded_paper.id}/flags').json()
    assert [r['subject'] for r in rows] == ['about nobody']


def test_rerun_flag_scopes_the_task_to_what_the_agent_runs_on(
    client, db_session, seeded_paper, test_user
):
    """A per-patient agent's flag re-runs that agent for that patient, with
    the note as follow-up context; a paper-level agent's flag re-runs the
    whole paper even though the flag names a patient."""
    patient = _seed_patient(db_session, seeded_paper, identifier='Patient 1')
    per_patient = _seed_flag(
        db_session, seeded_paper, subject='pair not phased', patient_id=patient.id
    )
    per_patient.source = 'COMPOUND_HET_EVALUATION'
    paper_wide = _seed_flag(
        db_session, seeded_paper, subject='chosen as proband', patient_id=patient.id
    )
    db_session.flush()

    resp = client.post(
        f'/papers/{seeded_paper.id}/flags/{per_patient.id}/rerun',
        json={'note': 'the parents were tested, see table 2'},
    )
    assert resp.status_code == 200, resp.text
    task = resp.json()
    assert task['type'] == TaskType.COMPOUND_HET_EVALUATION.value
    assert task['patient_id'] == patient.id
    assert task['updated_by_user_id'] == test_user.id
    assert task['additional_context'] == (
        'A curator reviewed your flag "pair not phased". '
        'Their note: the parents were tested, see table 2'
    )

    # The queued task makes the paper busy, which refuses a second rerun
    # (same guard as POST /tasks); let it finish first.
    from lib.tasks.models import TaskDB, TaskStatus

    db_session.query(TaskDB).update({'status': TaskStatus.COMPLETED})
    db_session.flush()

    resp = client.post(
        f'/papers/{seeded_paper.id}/flags/{paper_wide.id}/rerun',
        json={'skip_successors': True},
    )
    assert resp.status_code == 200, resp.text
    task = resp.json()
    assert task['type'] == TaskType.INDIVIDUAL_EXTRACTION.value
    assert task['patient_id'] is None
    assert task['skip_successors'] is True
    assert (
        task['additional_context']
        == 'A curator reviewed your flag "chosen as proband".'
    )


def test_rerun_flag_refuses_a_scoped_agent_with_no_row_to_run_on(
    client, db_session, seeded_paper
):
    flag = _seed_flag(db_session, seeded_paper, subject='no phenotype matched')
    flag.source = 'HPO_LINKING'
    db_session.flush()

    resp = client.post(f'/papers/{seeded_paper.id}/flags/{flag.id}/rerun', json={})
    assert resp.status_code == 409
    assert 'per phenotype' in resp.json()['detail']

    resp = client.post(f'/papers/{seeded_paper.id}/flags/{flag.id + 99}/rerun', json={})
    assert resp.status_code == 404


def test_flag_about_a_pair_carries_both_occurrences(
    client, db_session, seeded_paper, seeded_variant, seeded_unharmonized_variant
):
    occurrence_a = _create_patient_variant_occurrence(
        db_session, seeded_paper, seeded_variant
    )
    occurrence_b = _create_patient_variant_occurrence(
        db_session,
        seeded_paper,
        seeded_unharmonized_variant,
        patient=db_session.get(PatientDB, occurrence_a.patient_id),
    )
    flag = _seed_flag(
        db_session,
        seeded_paper,
        subject='phase inferred from one parent',
        patient_id=occurrence_a.patient_id,
    )
    flag.occurrence_id = occurrence_a.id
    flag.paired_occurrence_id = occurrence_b.id
    db_session.flush()

    resp = client.get(f'/papers/{seeded_paper.id}/flags')
    assert resp.status_code == 200
    [row] = resp.json()
    assert (row['occurrence_id'], row['paired_occurrence_id']) == (
        occurrence_a.id,
        occurrence_b.id,
    )

    # Deleting either half takes the flag with it.
    resp = client.delete(f'/papers/{seeded_paper.id}/occurrences/{occurrence_b.id}')
    assert resp.status_code in (200, 204)
    assert client.get(f'/papers/{seeded_paper.id}/flags').json() == []


def test_paper_document_splices_each_figure_description_under_its_figure(
    client, db_session, seeded_paper
):
    """The Markdown tab shows what the agents read: the anchored text with
    every described figure's block quoted under its id, in the section the
    figure belongs to."""
    from lib.misc.pdf.figure_text import figure_description_block
    from lib.misc.pdf.paths import document_anchored_md_path

    main = document_anchored_md_path(seeded_paper.id)
    main.parent.mkdir(parents=True, exist_ok=True)
    main.write_text('[paragraph-0] Text.\n\n[figure-1] ![](x/1.png)\n')
    supplement = document_anchored_md_path(seeded_paper.id, supplement=True)
    supplement.parent.mkdir(parents=True, exist_ok=True)
    supplement.write_text('[supp-figure-1] ![Fig S1](x/1.png)\n')
    rows = [
        FigureDescriptionDB(
            paper_id=seeded_paper.id, image_id=1, kinds=['Pedigree'], description='main'
        ),
        FigureDescriptionDB(
            paper_id=seeded_paper.id,
            image_id=1,
            is_supplement=True,
            kinds=['Gel'],
            description='supp',
        ),
    ]
    db_session.add_all(rows)
    db_session.commit()

    resp = client.get(f'/papers/{seeded_paper.id}/document').json()

    assert resp['main'] == (
        '[paragraph-0] Text.\n\n[figure-1] ![](x/1.png)\n'
        + figure_description_block(rows[0])
        + '\n'
    )
    assert resp['supplement'] == (
        '[supp-figure-1] ![Fig S1](x/1.png)\n'
        + figure_description_block(rows[1])
        + '\n'
    )


def test_create_task_carries_the_quick_run_flag(client, seeded_paper):
    """The Rerun dialog's "Quick run" box: the task runs on the budget model
    and says so in the response, so the timeline can mark it."""
    response = client.post(
        f'/papers/{seeded_paper.id}/tasks',
        json=TaskCreateRequest(
            type=TaskType.VARIANT_EXTRACTION, budget_model=True
        ).model_dump(),
    )
    assert response.status_code == 200
    assert response.json()[0]['budget_model'] is True
    assert TaskCreateRequest(type=TaskType.VARIANT_EXTRACTION).budget_model is False


def test_get_paper_carries_the_classifier_basis(client, db_session, seeded_paper):
    """The verdict block is on the paper response, so the page can show why a
    paper was judged not relevant; a paper classified before the column
    existed carries None."""
    response = client.get(f'/papers/{seeded_paper.id}')
    assert response.json()['is_paper_relevant_evidence'] is None

    seeded_paper.is_paper_relevant = False
    seeded_paper.is_paper_relevant_evidence = {
        'value': False,
        'reasoning': 'No identifiable cases for the target gene.',
    }
    db_session.flush()

    body = client.get(f'/papers/{seeded_paper.id}').json()
    assert body['is_paper_relevant'] is False
    assert body['is_paper_relevant_evidence'] == {
        'value': False,
        'reasoning': 'No identifiable cases for the target gene.',
    }


def test_patient_ancestry_round_trips_through_create_and_patch(
    client, db_session, seeded_paper
):
    """ancestry is free text the paper gives ("Italian"), separate from the
    country enum and the race buckets. A created patient carries it with a
    manual evidence block, a patch with a note annotates that block, and
    clearing it writes None."""
    family = db_session.query(FamilyDB).filter_by(paper_id=seeded_paper.id).first()
    response = client.post(
        f'/papers/{seeded_paper.id}/individuals',
        json={
            'family_id': family.id,
            'identifier': 'P9',
            'proband_status': 'Unknown',
            'affected_status': 'Unknown',
            'sex': 'Unknown',
            'country_of_origin': 'Brazil',
            'race': 'White',
            'ethnicity': 'Unknown',
            'ancestry': 'Italian',
        },
    )
    assert response.status_code == 200, response.text
    created = response.json()
    assert created['ancestry'] == 'Italian'
    assert created['ancestry_evidence']['value'] == 'Italian'
    patient_id = created['id']

    response = client.patch(
        f'/papers/{seeded_paper.id}/individuals/{patient_id}',
        json={'ancestry': 'Ashkenazi Jewish', 'ancestry_human_edit_note': 'per text'},
    )
    assert response.status_code == 200, response.text
    patched = response.json()
    assert patched['ancestry'] == 'Ashkenazi Jewish'
    assert patched['ancestry_evidence']['human_edit_note'] == 'per text'

    response = client.patch(
        f'/papers/{seeded_paper.id}/individuals/{patient_id}', json={'ancestry': None}
    )
    assert response.status_code == 200, response.text
    assert response.json()['ancestry'] is None


def test_an_age_in_weeks_is_stored_and_read_back(client, db_session, seeded_paper):
    """`AgeUnit.Weeks` was added without a migration, since the unit columns
    are plain VARCHAR with no CHECK. A wrong enum value fails only when the
    row is read, so read it back through the API and the ORM. PIGA IV-2,
    "11 weeks", had been stored as 11 Months."""
    family = db_session.query(FamilyDB).filter_by(paper_id=seeded_paper.id).first()
    body = _patient_create_body(family.id, 'P-weeks') | {
        'age_report': 11,
        'age_report_unit': 'Weeks',
    }
    response = client.post(f'/papers/{seeded_paper.id}/individuals', json=body)
    assert response.status_code == 200, response.text
    created = response.json()
    assert (created['age_report'], created['age_report_unit']) == (11, 'Weeks')

    response = client.get(f'/papers/{seeded_paper.id}/individuals')
    assert response.status_code == 200, response.text
    db_session.expire_all()
    row = db_session.get(PatientDB, created['id'])
    assert row.age_report_unit is AgeUnit.Weeks


def test_patient_onset_round_trips_through_create_and_patch(
    client, db_session, seeded_paper
):
    """age_onset follows the other ages (value, unit, evidence) and
    onset_category is HPO's bucket; both nullable for rows that predate them."""
    family = db_session.query(FamilyDB).filter_by(paper_id=seeded_paper.id).first()
    body = _patient_create_body(family.id, 'P8') | {
        'age_onset': 3,
        'age_onset_unit': 'Months',
        'onset_category': 'Infantile',
    }
    response = client.post(f'/papers/{seeded_paper.id}/individuals', json=body)
    assert response.status_code == 200, response.text
    created = response.json()
    assert (created['age_onset'], created['age_onset_unit']) == (3, 'Months')
    assert created['onset_category'] == 'Infantile'
    assert created['onset_category_evidence']['value'] == 'Infantile'
    patient_id = created['id']

    response = client.patch(
        f'/papers/{seeded_paper.id}/individuals/{patient_id}',
        json={
            'age_onset': 7,
            'age_onset_unit': 'Years',
            'age_onset_human_edit_note': 'table 1',
            'onset_category': 'Juvenile',
        },
    )
    assert response.status_code == 200, response.text
    patched = response.json()
    assert (patched['age_onset'], patched['age_onset_unit']) == (7, 'Years')
    assert patched['age_onset_evidence']['human_edit_note'] == 'table 1'
    assert patched['onset_category'] == 'Juvenile'

    response = client.post(
        f'/papers/{seeded_paper.id}/individuals',
        json=_patient_create_body(family.id, 'P7'),
    )
    assert response.status_code == 200, response.text
    bare = response.json()
    assert bare['age_onset'] is None and bare['onset_category'] is None
    assert bare['onset_category_evidence'] is None


# --- direct edits from the chat -------------------------------------------------


def _proposal(*edits, request='add seizures to the patient'):
    from lib.models.chat_message import ChatProposal

    return ChatProposal(request=request, edits=list(edits))


def _chat_reply(
    client,
    paper_id,
    message,
    *,
    edits=(),
    text='Here you go.',
    note='',
    request_messages=1,
):
    """Send a chat message whose model answers with ``text`` and ``edits``
    (dicts, as its structured output holds them)."""
    from lib.agents.chat_agent import ChatReply

    result = MagicMock()
    result.final_output = ChatReply.model_validate(
        {
            'message': text,
            'edits': list(edits),
            'note': note,
            'request_messages': request_messages,
        }
    )
    with patch('agents.Runner.run', AsyncMock(return_value=result)):
        return client.post(
            f'/papers/{paper_id}/chat/messages', json={'message': message}
        )


def _post_reply_with(client, paper_id, proposal, message='add seizures to the patient'):
    """A chat reply carrying ``proposal`` as it stands after checking: the
    model output some edit, and ``propose`` built this from it."""
    with patch(
        'lib.api.app.propose', return_value=("Here's the change I'd make.", proposal)
    ):
        return _chat_reply(
            client,
            paper_id,
            message,
            edits=[{'entity': 'phenotype', 'action': 'delete', 'entity_id': 1}],
        )


def test_the_models_edits_become_a_proposal_to_confirm(
    client, db_session, seeded_paper
):
    """The model answers once. Edits that check out are stored on the reply,
    pending, for the curator to confirm; nothing is written. Edits that do
    not come back as a reply saying why, with nothing proposed and nothing
    sent back to the model."""
    patient = _seed_patient(db_session, seeded_paper)
    texts = {'paragraph-3': 'She had recurrent seizures from age two.'}
    message = 'add seizures to the patient -- "recurrent seizures"'

    def create(**extra):
        return {
            'entity': 'phenotype',
            'action': 'create',
            'parent_id': patient.id,
            'values': [{'field': 'concept', 'value': 'Seizures'}],
            **extra,
        }

    with patch('lib.tasks.handlers.paper_citation_texts', return_value=texts):
        # A quote the curator did not give, an HPO term and a relink: each
        # is told to the curator, and nothing is proposed.
        refused = _chat_reply(
            client,
            seeded_paper.id,
            'add seizures to this patient',
            edits=[
                create(quote='recurrent seizures'),
                {
                    **create(),
                    'values': [
                        {'field': 'concept', 'value': 'Ataxia'},
                        {'field': 'hpo_id', 'value': 'HP:0001251'},
                    ],
                },
                {
                    'entity': 'phenotype',
                    'action': 'update',
                    'entity_id': 1,
                    'values': [{'field': 'hpo_id', 'value': 'HP:0001250'}],
                },
            ],
        ).json()
        assert refused['proposal'] is None
        lines = refused['content'].splitlines()
        assert lines[0] == "I couldn't propose those changes, and nothing was changed:"
        assert 'is not in your message' in lines[1]
        assert 'added without an HPO term' in lines[2]
        assert 'HPO picker' in lines[3]

        reply = _chat_reply(
            client,
            seeded_paper.id,
            message,
            edits=[create(quote='recurrent seizures')],
            request_messages=2,
        ).json()
        assert reply['content'] == (
            "Here's the change I'd make. Review it and confirm to make it."
        )
        assert reply['proposal_status'] == 'pending'
        assert reply['proposal']['request'] == (
            f'Curator in chat: "add seizures to this patient" / "{message}"'
        )
        (edit,) = reply['proposal']['edits']
        assert edit['owner_label'] == 'Family 1 Phenotype Test Patient'
        assert [(c['label'], c['new']) for c in edit['changes']] == [
            ('Phenotype', 'Seizures'),
            # Added unlinked: the chat never picks an HPO term.
            ('HPO term', None),
        ]
        # The code, not the model, found the block the curator's quote is in.
        assert edit['citation'] == {
            'anchor': 'paragraph-3',
            'quote': 'recurrent seizures',
        }
        assert db_session.query(PhenotypeDB).count() == 0

        # A quote the curator gave that the paper does not hold.
        missing = _chat_reply(
            client,
            seeded_paper.id,
            'add seizures -- "words the paper never says"',
            edits=[create(quote='words the paper never says')],
        ).json()
        assert 'not in the paper word for word' in missing['content']

        # No edits: the model's message is the reply.
        plain = _chat_reply(
            client,
            seeded_paper.id,
            'add seizures to II-3',
            text='Which II-3: Family 1 or Family 2?',
        ).json()
        assert plain['content'] == 'Which II-3: Family 1 or Family 2?'
        assert plain['proposal'] is None
    assert db_session.query(PhenotypeDB).count() == 0


def test_applying_a_proposal_writes_it_as_the_curator(client, db_session, seeded_paper):
    from lib.models.chat_message import ProposedCitation, ProposedEdit

    patient = _seed_patient(db_session, seeded_paper)
    proposal = _proposal(
        ProposedEdit(
            entity='phenotype',
            action='create',
            label='Seizures',
            owner_label='Family 1 Phenotype Test Patient',
            citation=ProposedCitation(anchor='paragraph-3', quote='recurrent seizures'),
            payload={
                'patient_id': patient.id,
                'request': {'concept': 'Seizures'},
            },
        )
    )
    reply = _post_reply_with(client, seeded_paper.id, proposal).json()
    assert reply['proposal_status'] == 'pending'
    assert reply['proposal']['request'] == 'add seizures to the patient'
    assert db_session.query(PhenotypeDB).count() == 0

    with patch(
        'lib.api.phenotype_edits.get_ontology',
        return_value=_fake_ontology({'HP:0001250': 'Seizure'}),
    ):
        applied = client.post(
            f'/papers/{seeded_paper.id}/chat/messages/{reply["id"]}/apply'
        )
    assert applied.status_code == 200
    body = applied.json()
    assert body['proposal_status'] == 'applied'
    assert body['proposal']['resolved_by_name'] == 'Test User'
    assert body['proposal_resolved_at'] is not None

    phenotype = db_session.query(PhenotypeDB).one()
    assert phenotype.concept == 'Seizures'
    assert phenotype.hpo is None
    evidence = phenotype.concept_evidence
    assert evidence['human_edit_note'] == 'add seizures to the patient'
    # The note is shown once, as the note; the reasoning only says where the
    # entry came from.
    assert evidence['reasoning'] == 'Entered by the curator through the paper chat.'
    assert evidence['citations'] == [
        {'anchor': 'paragraph-3', 'quote': 'recurrent seizures'}
    ]
    assert db_session.query(EditDB).filter(EditDB.field_name == 'concept').count() == 1

    again = client.post(f'/papers/{seeded_paper.id}/chat/messages/{reply["id"]}/apply')
    assert again.status_code == 409


def test_a_proposal_applies_all_or_nothing(client, db_session, seeded_paper):
    """An addition and the removal of a phenotype deleted since: the
    removal fails, so the addition is not made either."""
    from lib.models.chat_message import ProposedEdit

    patient = _seed_patient(db_session, seeded_paper)
    phenotype = PhenotypeDB(
        paper_id=seeded_paper.id,
        patient_id=patient.id,
        concept='Seizures',
        concept_evidence=dict(value='Seizures', reasoning='test'),
    )
    db_session.add(phenotype)
    db_session.commit()
    proposal = _proposal(
        ProposedEdit(
            entity='phenotype',
            action='create',
            label='Ataxia',
            payload={'patient_id': patient.id, 'request': {'concept': 'Ataxia'}},
        ),
        ProposedEdit(
            entity='phenotype', action='delete', entity_id=999999, label='Gone'
        ),
    )
    reply = _post_reply_with(client, seeded_paper.id, proposal).json()
    # The request's session commits the reply in the app; here the test's
    # session is the app's, so commit it before the failed apply rolls back.
    db_session.commit()

    with patch(
        'lib.api.phenotype_edits.get_ontology',
        return_value=_fake_ontology({'HP:0001250': 'Seizure'}),
    ):
        resp = client.post(
            f'/papers/{seeded_paper.id}/chat/messages/{reply["id"]}/apply'
        )
    assert resp.status_code == 409
    assert resp.json()['detail'].startswith('Nothing was changed')
    db_session.expire_all()
    assert db_session.query(PhenotypeDB).filter_by(concept='Ataxia').count() == 0
    assert db_session.get(PhenotypeDB, phenotype.id) is not None
    assert (
        client.get(f'/papers/{seeded_paper.id}/chat/messages').json()[-1][
            'proposal_status'
        ]
        == 'pending'
    )


def test_cancelling_a_proposal_changes_nothing(client, db_session, seeded_paper):
    from lib.models.chat_message import ProposedEdit

    patient = _seed_patient(db_session, seeded_paper)
    proposal = _proposal(
        ProposedEdit(
            entity='phenotype',
            action='create',
            label='Seizures',
            payload={'patient_id': patient.id, 'request': {'concept': 'Seizures'}},
        )
    )
    reply = _post_reply_with(client, seeded_paper.id, proposal).json()

    resp = client.post(f'/papers/{seeded_paper.id}/chat/messages/{reply["id"]}/cancel')
    assert resp.status_code == 200
    assert resp.json()['proposal_status'] == 'cancelled'
    assert db_session.query(PhenotypeDB).count() == 0
    assert (
        client.post(
            f'/papers/{seeded_paper.id}/chat/messages/{reply["id"]}/apply'
        ).status_code
        == 409
    )


def test_a_proposal_waits_while_a_task_runs(client, db_session, seeded_paper):
    from lib.models.chat_message import ProposedEdit
    from lib.tasks.models import TaskDB

    patient = _seed_patient(db_session, seeded_paper)
    db_session.add(
        TaskDB(
            paper_id=seeded_paper.id,
            type=TaskType.PHENOTYPE_EXTRACTION,
            status=TaskStatus.RUNNING,
            patient_id=patient.id,
        )
    )
    db_session.commit()
    proposal = _proposal(
        ProposedEdit(
            entity='phenotype',
            action='create',
            label='Seizures',
            payload={'patient_id': patient.id, 'request': {'concept': 'Seizures'}},
        )
    )
    reply = _post_reply_with(client, seeded_paper.id, proposal).json()

    resp = client.post(f'/papers/{seeded_paper.id}/chat/messages/{reply["id"]}/apply')
    assert resp.status_code == 409
    assert db_session.query(PhenotypeDB).count() == 0


def _prepare(db_session, paper_id, edits, message, texts=None):
    """What propose_edits would put on the card, without the tool wrapper."""
    from lib.api.direct_edits import CuratorWords, EditRequest, prepare_edits

    edits, _ = prepare_edits(
        db_session,
        paper_id,
        [EditRequest.model_validate(e) for e in edits],
        texts or {},
        CuratorWords(said=message, note=message),
    )
    return edits


def _apply_prepared(client, db_session, paper_id, edits, message):
    reply = _post_reply_with(
        client, paper_id, _proposal(*edits, request=message), message=message
    ).json()
    db_session.commit()
    return client.post(f'/papers/{paper_id}/chat/messages/{reply["id"]}/apply')


def test_chat_edits_reach_every_entity(client, db_session, seeded_paper):
    """One proposal that adds a family, changes an individual (with the
    curator's quote), records an occurrence and retypes a variant: the card
    shows each change, and Apply writes them as the forms do, noted with the
    curator's message."""
    patient = _seed_patient(db_session, seeded_paper)
    variant_id = client.post(
        f'/papers/{seeded_paper.id}/variants', json={'hgvs_c': 'c.123A>G'}
    ).json()['id']
    message = (
        'add Family 9, consanguineous; the patient is female -- "She was the '
        'first child" -- and homozygous for c.123A>G by Sanger; it is missense'
    )
    texts = {'paragraph-2': 'She was the first child of healthy parents.'}
    edits = _prepare(
        db_session,
        seeded_paper.id,
        [
            {
                'entity': 'family',
                'action': 'create',
                'values': [
                    {'field': 'identifier', 'value': 'Family 9'},
                    {'field': 'consanguinity', 'value': True},
                ],
            },
            {
                'entity': 'patient',
                'action': 'update',
                'entity_id': patient.id,
                'values': [{'field': 'sex', 'value': 'Female'}],
                'quote': 'She was the first child',
            },
            {
                'entity': 'occurrence',
                'action': 'create',
                'parent_id': patient.id,
                'values': [
                    {'field': 'variant_id', 'value': variant_id},
                    {'field': 'zygosity', 'value': 'Homozygous'},
                    {'field': 'testing_methods', 'value': ['Sanger Sequencing']},
                ],
            },
            {
                'entity': 'variant',
                'action': 'update',
                'entity_id': variant_id,
                'values': [{'field': 'variant_type', 'value': 'Missense'}],
            },
        ],
        message,
        texts,
    )
    family_edit, patient_edit, occurrence_edit, variant_edit = edits
    assert family_edit.payload['request'] == {
        'identifier': 'Family 9',
        'consanguinity': True,
    }
    assert [(c.label, c.new) for c in family_edit.changes] == [
        ('Identifier', 'Family 9'),
        ('Consanguinity', 'Yes'),
    ]
    assert patient_edit.owner_label == 'Family 1'
    assert [(c.label, c.old, c.new) for c in patient_edit.changes] == [
        ('Sex', 'Unknown', 'Female')
    ]
    assert patient_edit.citation.anchor == 'paragraph-2'
    # Stored as the request the individual form would send, note included.
    assert patient_edit.payload['request'] == {
        'sex': 'Female',
        'sex_human_edit_note': message,
    }
    assert occurrence_edit.label == 'c.123A>G'
    assert occurrence_edit.owner_label == 'Family 1 Phenotype Test Patient'
    assert [(c.label, c.new) for c in occurrence_edit.changes] == [
        ('Zygosity', 'Homozygous'),
        ('Testing methods', 'Sanger Sequencing'),
    ]
    assert [(c.old, c.new) for c in variant_edit.changes] == [('Unknown', 'Missense')]

    resp = _apply_prepared(client, db_session, seeded_paper.id, edits, message)
    assert resp.status_code == 200, resp.text
    db_session.expire_all()

    family = db_session.query(FamilyDB).filter(FamilyDB.identifier == 'Family 9').one()
    assert family.consanguinity is True
    assert family.consanguinity_evidence['human_edit_note'] == message

    patient = db_session.get(PatientDB, patient.id)
    assert patient.sex == 'Female'
    assert patient.sex_evidence['human_edit_note'] == message
    assert patient.sex_evidence['citations'] == [
        {'anchor': 'paragraph-2', 'quote': 'She was the first child'}
    ]
    assert (
        db_session.query(EditDB)
        .filter(EditDB.patient_id == patient.id, EditDB.field_name == 'sex')
        .count()
        == 1
    )

    occurrence = db_session.query(PatientVariantOccurrenceDB).one()
    assert (occurrence.patient_id, occurrence.variant_id) == (patient.id, variant_id)
    assert occurrence.zygosity == 'Homozygous'
    assert occurrence.testing_methods == ['Sanger Sequencing']
    assert occurrence.zygosity_evidence['human_edit_note'] == message
    assert occurrence.testing_methods_evidence[0]['value'] == 'Sanger Sequencing'

    variant = db_session.get(VariantDB, variant_id)
    assert variant.variant_type == 'Missense'
    assert variant.variant_type_evidence['human_edit_note'] == message


def test_chat_edits_are_refused_with_what_to_fix(client, db_session, seeded_paper):
    """Every problem comes back to the model numbered, so it can fix them:
    a value outside a choice (with the choices), a field the entity has not,
    a change to what a field already is, a duplicate occurrence, a
    harmonized field on an unharmonized variant, and a family with members."""
    from lib.api.direct_edits import EditProblem

    patient = _seed_patient(db_session, seeded_paper)
    variant_id = client.post(
        f'/papers/{seeded_paper.id}/variants', json={'hgvs_c': 'c.123A>G'}
    ).json()['id']
    client.post(
        f'/papers/{seeded_paper.id}/occurrences',
        json={'patient_id': patient.id, 'variant_id': variant_id},
    )
    family = (
        db_session.query(FamilyDB).filter(FamilyDB.paper_id == seeded_paper.id).one()
    )

    def update(entity, entity_id, field, value):
        return {
            'entity': entity,
            'action': 'update',
            'entity_id': entity_id,
            'values': [{'field': field, 'value': value}],
        }

    with pytest.raises(EditProblem) as raised:
        _prepare(
            db_session,
            seeded_paper.id,
            [
                update('patient', patient.id, 'sex', 'woman'),
                update('patient', patient.id, 'favourite_colour', 'blue'),
                {
                    'entity': 'occurrence',
                    'action': 'create',
                    'parent_id': patient.id,
                    'values': [{'field': 'variant_id', 'value': variant_id}],
                },
                update('variant', variant_id, 'hgvs_p', 'p.Lys41Arg'),
                {'entity': 'family', 'action': 'delete', 'entity_id': family.id},
            ],
            'fix things',
        )
    problems = [p.removeprefix('- ') for p in str(raised.value).splitlines()]
    assert problems[0].startswith("sex: 'woman' is not a valid value; one of")
    assert "'Female'" in problems[0]
    assert problems[1].startswith('a individual has no settable field')
    assert 'already carries c.123A>G' in problems[2]
    assert 'has not been harmonized yet' in problems[3]
    assert 'delete all individuals in the family first' in problems[4]

    # A choice in another case is the same choice, stored as the field spells it.
    (edit,) = _prepare(
        db_session,
        seeded_paper.id,
        [update('patient', patient.id, 'sex', 'female')],
        'they are female',
    )
    assert edit.payload['request']['sex'] == 'Female'

    # A value restated alongside a real change is left out, not refused.
    (edit,) = _prepare(
        db_session,
        seeded_paper.id,
        [
            {
                'entity': 'patient',
                'action': 'update',
                'entity_id': patient.id,
                'values': [
                    {'field': 'sex', 'value': 'Unknown'},
                    {'field': 'age_report', 'value': 18},
                ],
            }
        ],
        'they are 18',
    )
    assert [c.field for c in edit.changes] == ['age_report']
    assert 'sex' not in edit.payload['request']


def test_a_bulk_edit_leaves_out_rows_already_as_asked(client, db_session, seeded_paper):
    """ "Make every carrier male" where one already is: that individual's
    edit changes nothing, so it is left out and the reply says so, and the
    rest are proposed. Alone, an edit that changes nothing is refused."""
    from lib.api.direct_edits import CuratorWords, EditRequest, propose

    first = _seed_patient(db_session, seeded_paper, identifier='II-1')
    second = _seed_patient(db_session, seeded_paper, identifier='II-2')
    already = _seed_patient(db_session, seeded_paper, identifier='II-3')
    already.sex = 'Male'
    db_session.commit()

    def to_male(patient):
        return EditRequest.model_validate(
            {
                'entity': 'patient',
                'action': 'update',
                'entity_id': patient.id,
                'values': [{'field': 'sex', 'value': 'Male'}],
            }
        )

    words = CuratorWords(said='make every carrier male', note='every carrier male')
    reply, proposal = propose(
        db_session,
        seeded_paper.id,
        [to_male(first), to_male(second), to_male(already)],
        {},
        words,
    )
    assert proposal is not None
    assert [edit.entity_id for edit in proposal.edits] == [first.id, second.id]
    assert reply.splitlines() == [
        "Here are the 2 changes I'd make. Review them and confirm to make them all.",
        'Left out, already as you asked:',
        "- II-3: sex is already 'Male'",
    ]

    reply, proposal = propose(
        db_session, seeded_paper.id, [to_male(already)], {}, words
    )
    assert proposal is None
    assert reply.splitlines()[1] == "- II-3: sex is already 'Male'"


def test_chat_deletes_go_through_the_deletion_log(client, db_session, seeded_paper):
    """An occurrence, its variant and its individual in one request: the
    occurrence goes with either of the others, so its own delete is dropped
    and the dialog says what each delete takes. Then the emptied family.
    Each delete is logged as the delete endpoints log it; a change to a row
    the same request deletes is refused."""
    from lib.api.direct_edits import EditProblem
    from lib.models.deletion_log import DeletionLogDB

    patient = _seed_patient(db_session, seeded_paper)
    variant_id = client.post(
        f'/papers/{seeded_paper.id}/variants', json={'hgvs_c': 'c.123A>G'}
    ).json()['id']
    occurrence_id = client.post(
        f'/papers/{seeded_paper.id}/occurrences',
        json={'patient_id': patient.id, 'variant_id': variant_id},
    ).json()['id']
    family = (
        db_session.query(FamilyDB).filter(FamilyDB.paper_id == seeded_paper.id).one()
    )
    db_session.query(PatientDB).filter(
        PatientDB.family_id == family.id, PatientDB.id != patient.id
    ).delete()
    db_session.commit()

    db_session.add(
        PhenotypeDB(
            paper_id=seeded_paper.id,
            patient_id=patient.id,
            concept='Seizures',
            concept_evidence={'value': 'Seizures', 'reasoning': 'test'},
        )
    )
    db_session.commit()
    message = 'remove all of it'

    with pytest.raises(EditProblem, match='deleted by this request'):
        _prepare(
            db_session,
            seeded_paper.id,
            [
                {
                    'entity': 'patient',
                    'action': 'update',
                    'entity_id': patient.id,
                    'values': [{'field': 'sex', 'value': 'Female'}],
                },
                {'entity': 'patient', 'action': 'delete', 'entity_id': patient.id},
            ],
            message,
        )

    first = _prepare(
        db_session,
        seeded_paper.id,
        [
            {'entity': 'occurrence', 'action': 'delete', 'entity_id': occurrence_id},
            {'entity': 'variant', 'action': 'delete', 'entity_id': variant_id},
            {'entity': 'patient', 'action': 'delete', 'entity_id': patient.id},
        ],
        message,
    )
    assert [(e.entity.value, e.label) for e in first] == [
        ('variant', 'c.123A>G'),
        ('patient', 'Phenotype Test Patient'),
    ]
    assert [(c.label, c.new) for e in first for c in e.changes] == [
        ('Also removes', '1 occurrence(s)'),
        ('Also removes', '1 occurrence(s) and 1 phenotype(s)'),
    ]
    assert (
        _apply_prepared(client, db_session, seeded_paper.id, first, message).status_code
        == 200
    )

    # The family is empty now, so its removal can be proposed.
    second = _prepare(
        db_session,
        seeded_paper.id,
        [{'entity': 'family', 'action': 'delete', 'entity_id': family.id}],
        message,
    )
    assert (
        _apply_prepared(
            client, db_session, seeded_paper.id, second, message
        ).status_code
        == 200
    )
    db_session.expire_all()
    assert db_session.get(FamilyDB, family.id) is None
    assert db_session.get(PatientVariantOccurrenceDB, occurrence_id) is None
    logged = {
        (row.entity_type, row.entity_id) for row in db_session.query(DeletionLogDB)
    }
    assert logged >= {
        ('variant', variant_id),
        ('patient', patient.id),
        ('family', family.id),
    }


def test_list_paper_entities_labels_every_row(client, db_session, seeded_paper):
    """The model matches the curator's words itself, against rows that carry
    the label the card will show, family joined in, and no evidence blocks."""
    from agents.tool_context import ToolContext

    from lib.agents.chat_agent import ChatRunContext, _make_list_entities_tool

    patient = _seed_patient(db_session, seeded_paper, identifier='II-3')
    variant_id = client.post(
        f'/papers/{seeded_paper.id}/variants',
        json={'variant': 'C7696T', 'hgvs_c': 'c.7696C>T'},
    ).json()['id']
    client.post(
        f'/papers/{seeded_paper.id}/occurrences',
        json={'patient_id': patient.id, 'variant_id': variant_id},
    )
    db_session.add(
        PhenotypeDB(
            paper_id=seeded_paper.id,
            patient_id=patient.id,
            concept='Seizures',
            concept_evidence={'value': 'Seizures', 'reasoning': 'test'},
        )
    )
    db_session.commit()

    tool = _make_list_entities_tool(seeded_paper.id)
    raw = asyncio.run(
        tool.on_invoke_tool(
            ToolContext(
                context=ChatRunContext(),
                tool_name='list_paper_entities',
                tool_call_id='call-1',
                tool_arguments='{}',
            ),
            '{}',
        )
    )
    entities = json.loads(raw)
    by_id = {p['id']: p for p in entities['patients']}
    assert by_id[patient.id]['label'] == 'Family 1 II-3'
    assert entities['variants'][0]['label'] == 'C7696T'
    assert entities['occurrences'][0]['label'] == 'Family 1 II-3: C7696T'
    phenotype = entities['phenotypes'][0]
    assert (phenotype['label'], phenotype['individual']) == (
        'Seizures',
        'Family 1 II-3',
    )
    assert not any(
        key.endswith('_evidence')
        for rows in entities.values()
        for row in rows
        for key in row
    )


def test_an_edits_note_carries_the_exchange(client, db_session, seeded_paper):
    """A follow-up like "try again" says nothing on its own: the note is the
    chat's line for what was asked, then the messages the model says the
    request spans, so a cancelled proposal does not cut it short and an
    earlier unrelated question stays out. An applied proposal starts the next
    exchange, whatever the model says."""
    patient = _seed_patient(db_session, seeded_paper, identifier='IV:3')
    _chat_reply(client, seeded_paper.id, 'how many families are there?', text='One.')
    to_male = {
        'entity': 'patient',
        'action': 'update',
        'entity_id': patient.id,
        'values': [{'field': 'sex', 'value': 'Male'}],
    }
    _chat_reply(client, seeded_paper.id, 'make IV:3 a male', text='Which IV:3?')
    first = _chat_reply(
        client,
        seeded_paper.id,
        'the latter',
        edits=[to_male],
        note='Set IV:3 to male.',
        request_messages=2,
    ).json()
    db_session.commit()
    client.post(f'/papers/{seeded_paper.id}/chat/messages/{first["id"]}/cancel')
    again = _chat_reply(
        client,
        seeded_paper.id,
        'try again',
        edits=[to_male],
        note='Set IV:3 to male.',
        request_messages=3,
    ).json()
    note = (
        'Set IV:3 to male. -- Curator in chat: "make IV:3 a male" / "the latter" / '
        '"try again"'
    )
    assert again['proposal']['request'] == note
    assert again['proposal']['edits'][0]['payload']['request'] == {
        'sex': 'Male',
        'sex_human_edit_note': note,
    }
    db_session.commit()
    assert (
        client.post(
            f'/papers/{seeded_paper.id}/chat/messages/{again["id"]}/apply'
        ).status_code
        == 200
    )
    db_session.expire_all()
    assert db_session.get(PatientDB, patient.id).sex_evidence['human_edit_note'] == note

    # After an applied proposal, the next request starts its own exchange.
    back = {**to_male, 'values': [{'field': 'sex', 'value': 'Female'}]}
    later = _chat_reply(
        client,
        seeded_paper.id,
        'make her female',
        edits=[back],
        note='Set IV:3 to female.',
        request_messages=4,
    ).json()
    assert later['proposal']['request'] == (
        'Set IV:3 to female. -- Curator in chat: "make her female"'
    )


def test_a_proposal_overtaken_by_another_edit_is_refused(
    client, db_session, seeded_paper
):
    """An update shows each value as it was when proposed; if a form edit has
    changed it since, confirming would overwrite that unseen, so nothing is
    changed and the curator is told what moved."""
    patient = _seed_patient(db_session, seeded_paper, identifier='IV:3')
    edits = _prepare(
        db_session,
        seeded_paper.id,
        [
            {
                'entity': 'patient',
                'action': 'update',
                'entity_id': patient.id,
                'values': [{'field': 'sex', 'value': 'Female'}],
            }
        ],
        'IV:3 is female',
    )
    assert (
        client.patch(
            f'/papers/{seeded_paper.id}/individuals/{patient.id}',
            json={'sex': 'Male', 'sex_human_edit_note': 'checked the pedigree'},
        ).status_code
        == 200
    )
    resp = _apply_prepared(client, db_session, seeded_paper.id, edits, 'IV:3 is female')
    assert resp.status_code == 409
    assert 'IV:3 Sex is now Male, not Unknown' in resp.json()['detail']
    db_session.expire_all()
    assert db_session.get(PatientDB, patient.id).sex == 'Male'


def test_chat_knows_each_step_by_the_name_curators_see():
    """Curators see a step's label (the timeline, the Rerun dialog), so the
    chat is given it beside the value task_type takes."""
    from lib.agents.chat_agent import CHAT_AGENT_INSTRUCTIONS

    assert (
        '"Variant Extraction" (shown to curators as "Finding variants")'
        in CHAT_AGENT_INSTRUCTIONS
    )
    assert '(shown to curators as "Matching phenotypes to HPO terms")' in (
        CHAT_AGENT_INSTRUCTIONS
    )


def test_a_phenotype_already_there_is_left_out_beside_other_edits(
    client, db_session, seeded_paper
):
    """Adding a phenotype the individual already has is already as asked: it
    is left out of a proposal with other edits, as an unchanged value is,
    and refused only on its own."""
    from lib.api.direct_edits import CuratorWords, EditRequest, propose

    patient = _seed_patient(db_session, seeded_paper, identifier='II-1')
    client.post(
        f'/papers/{seeded_paper.id}/individuals/{patient.id}/phenotypes',
        json={'concept': 'Seizures'},
    )
    db_session.commit()
    add_seizures = EditRequest.model_validate(
        {
            'entity': 'phenotype',
            'action': 'create',
            'parent_id': patient.id,
            'values': [{'field': 'concept', 'value': 'seizures'}],
        }
    )
    to_male = EditRequest.model_validate(
        {
            'entity': 'patient',
            'action': 'update',
            'entity_id': patient.id,
            'values': [{'field': 'sex', 'value': 'Male'}],
        }
    )
    words = CuratorWords(said='II-1 is male and has seizures', note='II-1')

    reply, proposal = propose(
        db_session, seeded_paper.id, [to_male, add_seizures], {}, words
    )
    assert proposal is not None
    assert [edit.entity for edit in proposal.edits] == ['patient']
    assert reply.splitlines()[-1] == '- Family 1 II-1 already has "seizures"'

    reply, proposal = propose(db_session, seeded_paper.id, [add_seizures], {}, words)
    assert proposal is None
    assert 'already has "seizures"' in reply
