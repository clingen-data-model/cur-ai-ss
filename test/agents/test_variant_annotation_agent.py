"""The annotation lookups: clinvar_lookup keeps the variation ID of the record
it read the classification from, so the UI can link to that record, and
SpliceAI comes from the SpliceAI Lookup when VEP has none."""

from typing import Any

import pytest
import requests

from lib.agents import variant_annotation_agent as agent
from lib.models.variant import AnnotatedVariant, HarmonizedVariant


class _Response:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict[str, Any]:
        return self._payload


class _Session:
    def __init__(self, ids: list[str], summary: dict[str, Any]) -> None:
        self.ids = ids
        self.summary = summary

    def get(self, url: str, **_: Any) -> _Response:
        if url.endswith('esearch.fcgi'):
            return _Response({'esearchresult': {'idlist': self.ids}})
        return _Response({'result': self.summary})


@pytest.fixture
def clinvar(monkeypatch):
    def install(ids: list[str], summary: dict[str, Any]) -> None:
        monkeypatch.setattr(
            agent, '_get_session_with_retries', lambda: _Session(ids, summary)
        )

    return install


def test_keeps_the_variation_id_of_the_record_it_read(clinvar):
    clinvar(
        ['55601', '99999'],
        {
            'uids': ['55601', '99999'],
            '55601': {
                'germline_classification': {
                    'description': 'Pathogenic',
                    'review_status': 'reviewed by expert panel',
                },
                'supporting_submissions': {'scv': ['a', 'b']},
            },
            '99999': {'germline_classification': {'description': 'Benign'}},
        },
    )

    result = agent.clinvar_lookup('rs80357906', None, None, None)

    assert result.clinvar_variation_id == '55601'
    assert result.pathogenicity == 'Pathogenic'
    assert result.stars == 3
    assert result.submissions == 2


def test_no_record_no_variation_id(clinvar):
    clinvar([], {})

    result = agent.clinvar_lookup('rs1', None, None, None)

    assert result.clinvar_variation_id is None
    assert result.pathogenicity is None


@pytest.mark.parametrize('caid', ['_:CA', 'SCV000804199', 'SUB7928387', ' '])
def test_malformed_caid_is_left_out_of_the_search(monkeypatch, caid):
    """ClinVar reads "_:CA" as the word CA and returns thousands of unrelated
    records; OR'd with the HGVS, the top one became the classification."""
    terms: list[str] = []

    class Session(_Session):
        def get(self, url: str, **kwargs: Any) -> _Response:
            if url.endswith('esearch.fcgi'):
                terms.append(kwargs['params']['term'])
            return super().get(url, **kwargs)

    monkeypatch.setattr(agent, '_get_session_with_retries', lambda: Session([], {}))

    result = agent.clinvar_lookup(None, caid, 'NC_000011.10:g.1dup', None)

    assert terms == ['NC_000011.10:g.1dup']
    assert result.caid is None


def test_only_malformed_ids_means_no_search(monkeypatch):
    monkeypatch.setattr(
        agent, '_get_session_with_retries', lambda: pytest.fail('searched')
    )

    result = agent.clinvar_lookup('rs', '_:CA', None, None)

    assert result.pathogenicity is None


# gnomAD: "Variant not found" is the only answer that leaves the frequency
# empty; anything else means gnomAD did not answer, and that fails the task.


class _GnomadResponse:
    def __init__(self, payload: Any = None, status: int = 200) -> None:
        self._payload = payload
        self.status = status

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise requests.HTTPError(f'{self.status} Client Error')

    def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _gnomad_answers(monkeypatch, response: _GnomadResponse) -> None:
    class _PostSession:
        def post(self, url: str, **_: Any) -> _GnomadResponse:
            return response

    monkeypatch.setattr(agent, '_get_session_with_retries', lambda: _PostSession())


def test_gnomad_not_found_is_an_empty_frequency(monkeypatch):
    _gnomad_answers(
        monkeypatch,
        _GnomadResponse(
            {'errors': [{'message': 'Variant not found'}], 'data': {'variant': None}}
        ),
    )
    result = agent.gnomad_lookup('9-27011970-T-G')
    assert result.gnomad_top_level_af is None
    assert result.gnomad_an is None


def test_gnomad_answer_is_read(monkeypatch):
    _gnomad_answers(
        monkeypatch,
        _GnomadResponse(
            {
                'data': {
                    'variant': {'joint': {'ac': 10, 'an': 1579274, 'populations': []}}
                }
            }
        ),
    )
    result = agent.gnomad_lookup('9-27011970-T-G')
    assert result.gnomad_ac == 10
    assert result.gnomad_top_level_af == pytest.approx(10 / 1579274)


@pytest.mark.parametrize(
    'response',
    [
        # Under load gnomAD has answered ordinary variants with a 400.
        _GnomadResponse(status=400),
        _GnomadResponse(status=503),
        _GnomadResponse({'errors': [{'message': 'Rate limit exceeded'}]}),
        _GnomadResponse(ValueError('Expecting value')),
    ],
    ids=['http-400', 'http-503', 'other-graphql-error', 'unreadable-json'],
)
def test_gnomad_failure_raises(monkeypatch, response):
    _gnomad_answers(monkeypatch, response)
    with pytest.raises(agent.GnomadLookupError):
        agent.gnomad_lookup('9-27011970-T-G')


def test_gnomad_failure_fails_the_batch(monkeypatch):
    def fail(_coordinates: str) -> AnnotatedVariant:
        raise agent.GnomadLookupError('gnomAD lookup failed')

    monkeypatch.setattr(agent, 'gnomad_lookup', fail)
    monkeypatch.setattr(agent, 'clinvar_lookup', lambda *_: AnnotatedVariant())
    monkeypatch.setattr(agent, 'vep_lookup', lambda *_: AnnotatedVariant())
    hv = HarmonizedVariant(
        gnomad_style_coordinates='9-27011970-T-G', hgvs_c='NM_025103.4:c.789+2T>G'
    )
    with pytest.raises(agent.GnomadLookupError):
        agent.enrich_variants_batch([hv], 'IFT74')


def test_other_source_failure_still_soft(monkeypatch):
    def fail(*_: Any) -> AnnotatedVariant:
        raise RuntimeError('VEP down')

    monkeypatch.setattr(
        agent,
        'gnomad_lookup',
        lambda c: AnnotatedVariant(
            gnomad_style_coordinates=c, gnomad_an=2, gnomad_ac=1
        ),
    )
    monkeypatch.setattr(agent, 'clinvar_lookup', lambda *_: AnnotatedVariant())
    monkeypatch.setattr(agent, 'vep_lookup', fail)
    hv = HarmonizedVariant(
        gnomad_style_coordinates='9-27011970-T-G', hgvs_c='NM_025103.4:c.789+2T>G'
    )
    [result] = agent.enrich_variants_batch([hv], 'IFT74')
    assert result.gnomad_an == 2


# --- VEP and SpliceAI on variants SpliceAI cannot score ---------------------

# A 20.4 kb deletion that VEP's SpliceAI plugin never answered for (paper 90,
# 2026-11-30): with SpliceAI=2 the query hung past 90 s, without it VEP
# returned in seconds.
_LARGE_DELETION_G = 'NC_000009.12:g.27040565_27060992del'
_VEP_ANSWER = [
    {
        'transcript_consequences': [
            {
                'gene_symbol': 'IFT74',
                'mane_select': 'NM_025103.4',
                'impact': 'HIGH',
                'exon': '14-19/20',
                'intron': '13-19/19',
                'consequence_terms': ['feature_truncation'],
            }
        ]
    }
]


class _VepSession:
    """Answers VEP queries in turn: an exception is raised, a payload returned."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.urls: list[str] = []

    def get(self, url: str, **_: Any) -> _Response:
        self.urls.append(url)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return _Response(answer)


@pytest.mark.parametrize(
    ('coordinates', 'hgvs_g', 'span'),
    [
        ('9-26962052-C-T', None, 1),
        ('9-27040564-' + 'A' * 300 + '-A', None, 300),
        (None, _LARGE_DELETION_G, 20428),
        (None, 'NC_000009.12:g.26959922_26962969delinsTTA', 3048),
        (None, 'NC_000009.12:g.100_101insACGTACGT', 8),
        (None, 'NC_000009.12:g.26962052C>T', 1),
        (None, None, None),
        ('not-coordinates', 'NM_025103.4:c.789+2T>G', None),
    ],
)
def test_variant_span(coordinates, hgvs_g, span):
    assert agent.variant_span(coordinates, hgvs_g) == span


def test_large_deletion_asks_neither_source_for_spliceai(monkeypatch):
    vep = _VepSession(_VEP_ANSWER)
    monkeypatch.setattr(agent, '_vep_session', lambda: vep)
    monkeypatch.setattr(
        agent, 'spliceai_lookup', lambda *_: pytest.fail('asked the Lookup')
    )
    result = agent.vep_lookup(None, _LARGE_DELETION_G, None, 'IFT74')
    assert 'SpliceAI' not in vep.urls[0]
    assert 'REVEL=1' in vep.urls[0]
    assert result.exon == '14-19/20'
    assert result.intron == '13-19/19'
    assert result.spliceai is None


def test_small_variant_still_asks_for_spliceai(monkeypatch):
    vep = _VepSession(_VEP_ANSWER)
    monkeypatch.setattr(agent, '_vep_session', lambda: vep)
    asked: list[str] = []
    monkeypatch.setattr(
        agent, 'spliceai_lookup', lambda coords, _: asked.append(coords)
    )
    agent.vep_lookup(
        None, 'NC_000009.12:g.26962052C>T', None, 'IFT74', '9-26962052-C-T'
    )
    assert 'SpliceAI=2' in vep.urls[0]
    assert asked == ['9-26962052-C-T']


def test_vep_timeout_with_spliceai_asks_again_without_it(monkeypatch):
    vep = _VepSession(requests.exceptions.ReadTimeout('stalled'), _VEP_ANSWER)
    monkeypatch.setattr(agent, '_vep_session', lambda: vep)
    monkeypatch.setattr(agent, 'spliceai_lookup', lambda *_: None)
    result = agent.vep_lookup(None, 'NC_000009.12:g.26962052C>T', None, 'IFT74')
    assert ['SpliceAI=2' in url for url in vep.urls] == [True, False]
    assert result.exon == '14-19/20'
    assert result.vep_consequence == 'feature_truncation'


def test_vep_timeout_without_spliceai_gives_up(monkeypatch):
    vep = _VepSession(requests.exceptions.ReadTimeout('stalled'))
    monkeypatch.setattr(agent, '_vep_session', lambda: vep)
    result = agent.vep_lookup(None, _LARGE_DELETION_G, None, 'IFT74')
    assert len(vep.urls) == 1
    assert result.exon is None


def test_vep_session_does_not_retry_a_read_timeout():
    """A real slow server: the read timeout surfaces as requests' ReadTimeout
    (which vep_lookup catches as Timeout) after one request, not as a
    ConnectionError after six."""
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    hits: list[float] = []

    class Slow(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hits.append(time.monotonic())
            time.sleep(1)

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Slow)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(requests.exceptions.ReadTimeout):
            agent._vep_session().get(
                f'http://127.0.0.1:{server.server_port}/', timeout=0.2
            )
    finally:
        server.shutdown()
    assert len(hits) == 1
