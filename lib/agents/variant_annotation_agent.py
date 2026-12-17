import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, List, Optional, Tuple, cast

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from lib.core.environment import env
from lib.core.logging import setup_logging
from lib.models.variant import (
    AnnotatedVariant,
    HarmonizedVariant,
    SpliceAI,
    well_formed_caid,
    well_formed_rsid,
)

setup_logging()
logger = logging.getLogger(__name__)

GNOMAD_BASE = 'https://gnomad.broadinstitute.org/api'
# gnomAD's answer for a variant it has no record of: the one GraphQL error
# that means "absent", so the frequency is left empty. Any other error, an
# HTTP error or an unreadable reply means the question went unanswered.
GNOMAD_NOT_FOUND = 'Variant not found'


class GnomadLookupError(RuntimeError):
    """gnomAD did not answer, as opposed to answering that it has no record.

    Raised out of the annotation task so the worker retries it and, if gnomAD
    keeps failing, marks it Failed. Until 2026-11 a failure was logged and the
    variant stored with no frequency, which the curation deck prints as
    "gnomAD: MISSING", a claim that the variant is absent. Two bulk
    re-annotations (2026-09-18, 2026-10-15) lost the frequencies of variants
    gnomAD does have that way (IFT74 c.789+2T>G, paper 90, among them): under
    sustained load gnomAD answered some requests with HTTP 400, which the
    session's retry list does not cover, and the same coordinates gave a
    normal answer when asked again later.
    """


EUTILS_BASE = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils'
VEP_BASE = 'https://rest.ensembl.org'
# SpliceAI comes from the SpliceAI Lookup first, and from the precomputed
# score VEP's plugin returns only when the Lookup does not answer.
#
# The Lookup (the GRCh38 API in the README of
# github.com/broadinstitute/SpliceAI-lookup; SPLICEAI_LOOKUP_URL) runs the
# model, so it scores what the precomputed set lacks or gets wrong: IFT74
# c.789+2T>G (paper 90) had no VEP score and DS_DL 0.998 here, and for the
# deletion AIFM1 c.603_605del VEP's set gave 0 where the model gives 0.99
# (validation set, 2026-12). Until 2026-12-17 VEP was asked first, the Lookup
# only when VEP returned nothing, and at 50 bp to match VEP.
#
# It is asked the way curators read it on spliceailookup.broadinstitute.org,
# whose page the SPA links to: 500 bp either side, raw scores. At VEP's 50 bp
# the model cannot see a site further out, so weak effects 60 to 420 bp away
# read as 0 (12 validation rows).
SPLICEAI_LOOKUP_DISTANCE = 500
SPLICEAI_LOOKUP_MASK = 0
# The model skips a ref allele longer than twice its distance, and the Lookup
# answered a ~3 kb delins with an error.
SPLICEAI_LOOKUP_MAX_SPAN_BP = 2 * SPLICEAI_LOOKUP_DISTANCE
# The public API allows only several requests a minute per user and answers
# the rest with an error. Calls from one worker process are spaced
# SPLICEAI_LOOKUP_MIN_INTERVAL_S apart, and one refused for its rate waits and
# asks again; after that the variant keeps VEP's score. The README's docker
# image (weisburd/spliceai-38) serves the same API without a limit.
SPLICEAI_LOOKUP_RATE_WAIT_S = 60
SPLICEAI_LOOKUP_ATTEMPTS = 3
# VEP's precomputed scores: 50 bp either side, SNVs and short indels only.
# Its plugin did not answer at all for a 20.4 kb deletion (paper 90,
# 2026-11-30; the same query without SpliceAI=2 returned in seconds), so a
# variant above this span is not asked with it.
VEP_SPLICEAI_DISTANCE = 50
VEP_SPLICEAI_MAX_SPAN_BP = 100
VEP_TIMEOUT_S = 30
# VEP's REVEL and AlphaMissense plugins leave some protein changes unscored
# that dbNSFP, which VEP also serves, has a score for (validation set,
# 2026-12): REVEL for a start-codon change (UROD c.3G>A 0.676, MGP c.2T>C
# 0.425: the plugin answers only for missense_variant), REVEL the plugin puts
# on other transcripts than MANE Select (PPARG c.490C>T 0.957), and
# AlphaMissense for an exon the plugin's file lacks (three MASP1 variants).
# So every query also asks for dbNSFP's columns, and a score the plugins did
# not give is read from them.
DBNSFP_FIELDS = 'REVEL_score,AlphaMissense_score,Ensembl_transcriptid,aaref,aaalt'
# AlphaMissense's published class cutoffs (the same ones the SPA's legend
# shows), for a score read from dbNSFP, which carries no class in VEP's form.
ALPHAMISSENSE_BENIGN_BELOW = 0.34
ALPHAMISSENSE_PATHOGENIC_ABOVE = 0.564


def _get_session_with_retries() -> requests.Session:
    """Create requests session with automatic retry logic."""
    session = requests.Session()
    retry_strategy = Retry(
        total=5,
        backoff_factor=2,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=['GET', 'POST'],
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    return session


def _vep_session() -> requests.Session:
    """A session for VEP that retries rate limits and server errors but not a
    read timeout. A VEP query that times out tends to time out again (the
    SpliceAI plugin on a large deletion never answers), and retrying it five
    times with backoff held one annotation for four minutes."""
    session = requests.Session()
    retry_strategy = Retry(
        total=5,
        read=False,
        backoff_factor=2,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=['GET', 'POST'],
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    return session


def variant_span(
    gnomad_style_coordinates: str | None, hgvs_g: str | None
) -> int | None:
    """The number of reference or inserted bases the variant spans, whichever
    is larger: from its gnomAD-style coordinates (chrom-pos-ref-alt), else
    from the range and inserted sequence of its g. HGVS. None when neither
    tells."""
    if gnomad_style_coordinates:
        parts = gnomad_style_coordinates.split('-')
        if len(parts) == 4:
            return max(len(parts[2]), len(parts[3]))
    if hgvs_g:
        description = hgvs_g.rpartition(':')[2]
        span = 1
        if match := re.search(r'g\.(\d+)_(\d+)', description):
            span = int(match.group(2)) - int(match.group(1)) + 1
        elif not re.search(r'g\.\d+', description):
            return None
        if match := re.search(r'(?:ins|dup)([ACGTN]+)$', description):
            span = max(span, len(match.group(1)))
        return span
    return None


def spliceai_applies(
    gnomad_style_coordinates: str | None, hgvs_g: str | None, max_span_bp: int
) -> bool:
    """Whether a SpliceAI source that scores variants up to ``max_span_bp``
    can score this one. A variant whose span cannot be read is treated as
    small."""
    span = variant_span(gnomad_style_coordinates, hgvs_g)
    return span is None or span <= max_span_bp


CLINVAR_GOLD_STARS_LOOKUP = {
    'no classification for the single variant': 0,
    'no classification provided': 0,
    'no assertion criteria provided': 0,
    'no classifications from unflagged records': 0,
    'criteria provided, single submitter': 1,
    'criteria provided, conflicting classifications': 1,
    'criteria provided, multiple submitters, no conflicts': 2,
    'reviewed by expert panel': 3,
    'practice guideline': 4,
}


def clinvar_lookup(
    rsid: Optional[str],
    caid: Optional[str],
    hgvs_g: Optional[str],
    hgvs_c: Optional[str],
) -> AnnotatedVariant:
    headers = {'content-type': 'application/json'}
    # A malformed identifier is not just useless here: ClinVar reads "_:CA"
    # as the word CA and returns thousands of unrelated records, OR'd ahead
    # of the HGVS terms, and the top one became the classification.
    rsid = well_formed_rsid(rsid)
    caid = well_formed_caid(caid)
    result_variant = AnnotatedVariant(rsid=rsid, caid=caid)

    if not (caid or rsid or hgvs_g or hgvs_c):
        return result_variant

    session = _get_session_with_retries()

    term_parts = []

    if rsid:
        term_parts.append(rsid)

    if caid:
        term_parts.append(caid)

    if hgvs_g:
        term_parts.append(hgvs_g)

    if hgvs_c:
        term_parts.append(hgvs_c)

    term = ' OR '.join(term_parts)

    # Step 1: ESearch
    esearch_params = cast(
        dict[str, str | int],
        {
            'db': 'clinvar',
            'term': term,
            'retmax': 100,
            'retmode': 'json',
            'sort': 'relevance',
        },
    )

    if env.NCBI_API_KEY:
        esearch_params['api_key'] = env.NCBI_API_KEY
    if env.NCBI_EMAIL:
        esearch_params['email'] = env.NCBI_EMAIL

    try:
        r = session.get(
            f'{EUTILS_BASE}/esearch.fcgi',
            params=esearch_params,
            headers=headers,
            timeout=10,
        )
        r.raise_for_status()
        ids = r.json().get('esearchresult', {}).get('idlist', [])
    except requests.exceptions.RequestException as e:
        logger.error(f'ClinVar esearch failed for {term}: {e}')
        return result_variant
    except ValueError as e:
        logger.error(f'ClinVar esearch JSON parse failed for {term}: {e}')
        return result_variant

    if not ids:
        return result_variant

    # Step 2: ESummary
    esummary_params = {
        'db': 'clinvar',
        'id': ','.join(ids),
        'retmode': 'json',
        'rettype': 'vcv',
    }

    if env.NCBI_API_KEY:
        esummary_params['api_key'] = env.NCBI_API_KEY
    if env.NCBI_EMAIL:
        esummary_params['email'] = env.NCBI_EMAIL

    try:
        r = session.get(
            f'{EUTILS_BASE}/esummary.fcgi',
            params=esummary_params,
            headers=headers,
            timeout=10,
        )
        r.raise_for_status()
        summary = r.json().get('result', {})
    except requests.exceptions.RequestException as e:
        logger.error(f'ClinVar esummary failed for {term}: {e}')
        return result_variant
    except ValueError as e:
        logger.error(f'ClinVar esummary JSON parse failed for {term}: {e}')
        return result_variant

    uids = summary.get('uids', [])
    if not uids:
        return result_variant

    # ClinVar's esummary uid is the variation ID, which is also the record's
    # page (clinvar/variation/<id>/); kept so a curator can open the record
    # the classification came from.
    result_variant.clinvar_variation_id = str(uids[0])
    record = summary.get(uids[0], {})
    germline = record.get('germline_classification', {})

    result_variant.pathogenicity = germline.get('description', '')
    result_variant.submissions = len(
        record.get('supporting_submissions', {}).get('scv', [])
    )
    review_status = germline.get('review_status', '').strip().lower()
    result_variant.stars = CLINVAR_GOLD_STARS_LOOKUP.get(review_status, 0)
    return result_variant


def vep_lookup(
    rsid: str | None,
    hgvs_g: str | None,
    hgvs_c: str | None,
    gene_symbol: str,
    gnomad_style_coordinates: str | None = None,
) -> AnnotatedVariant:
    """Query Ensembl VEP for a given variant identifier and extract key
    annotations from the most relevant transcript.

    SpliceAI is the SpliceAI Lookup's score when the variant has coordinates
    and the Lookup answers, whether or not VEP did; otherwise the precomputed
    score VEP returned, which is marked with its 50 bp distance. A variant
    too large for a source (spliceai_applies) is not asked of it."""
    with_vep_spliceai = spliceai_applies(
        gnomad_style_coordinates, hgvs_g, VEP_SPLICEAI_MAX_SPAN_BP
    )
    result_variant = _vep_annotations(
        rsid, hgvs_g, hgvs_c, gene_symbol, with_vep_spliceai
    ) or AnnotatedVariant(rsid=rsid)
    if gnomad_style_coordinates and spliceai_applies(
        gnomad_style_coordinates, hgvs_g, SPLICEAI_LOOKUP_MAX_SPAN_BP
    ):
        looked_up = spliceai_lookup(gnomad_style_coordinates, gene_symbol)
        if looked_up is not None:
            result_variant.spliceai = looked_up
    return result_variant


def _vep_annotations(
    rsid: str | None,
    hgvs_g: str | None,
    hgvs_c: str | None,
    gene_symbol: str,
    with_spliceai: bool = True,
) -> AnnotatedVariant | None:
    """VEP's annotations of the variant, or None when VEP did not answer.

    A query with SpliceAI that times out is asked once more without it, so a
    variant the plugin stalls on still gets its consequence, exon, REVEL and
    AlphaMissense: until 2026-11-30 it was stored with none of them."""
    params = f'mane=1&numbers=1&REVEL=1&AlphaMissense=1&dbNSFP={DBNSFP_FIELDS}'
    if with_spliceai:
        params += '&SpliceAI=2'
    path, variant_id = _vep_path(rsid, hgvs_g, hgvs_c)
    ext = f'{path}?{params}'

    session = _vep_session()
    headers = {'Content-Type': 'application/json'}

    try:
        logger.info(f'VEP request: {VEP_BASE + ext}')
        r = session.get(VEP_BASE + ext, headers=headers, timeout=VEP_TIMEOUT_S)
        r.raise_for_status()
        data = r.json()
    except requests.exceptions.Timeout as e:
        if with_spliceai:
            logger.warning(
                f'VEP timed out for {variant_id} with SpliceAI; asking without it: {e}'
            )
            return _vep_annotations(rsid, hgvs_g, hgvs_c, gene_symbol, False)
        logger.error(f'VEP lookup failed for {variant_id}: {e}')
        return None
    except requests.exceptions.RequestException as e:
        logger.error(f'VEP lookup failed for {variant_id}: {e}')
        return None
    except ValueError as e:
        logger.error(f'VEP JSON parse failed for {variant_id}: {e}')
        return None

    result_variant = AnnotatedVariant(rsid=rsid)

    if not data:
        return result_variant

    variant = data[0]
    transcripts = variant.get('transcript_consequences', [])
    if not transcripts:
        return result_variant

    # A variant near two genes gets a transcript_consequences entry per gene
    # (e.g. downstream_gene_variant in one, missense_variant in the other),
    # so restrict to the paper's curated gene before ranking transcripts.
    gene_transcripts = [t for t in transcripts if t.get('gene_symbol') == gene_symbol]
    transcripts = gene_transcripts or transcripts

    # Prioritize MANE Select transcript within the gene; break ties by highest
    # impact, then by whether the transcript actually carries predictor scores
    # (REVEL/AlphaMissense/SpliceAI are consequence-specific and can be absent
    # on one equally-severe transcript but present on another).
    IMPACT_RANK = {'HIGH': 3, 'MODERATE': 2, 'LOW': 1, 'MODIFIER': 0}
    mane_transcripts = [t for t in transcripts if t.get('mane_select')]
    candidates = mane_transcripts or transcripts
    tx = max(
        candidates,
        key=lambda t: (
            IMPACT_RANK.get(t.get('impact', 'MODIFIER').upper(), 0),
            bool(t.get('revel') or t.get('alphamissense') or t.get('spliceai')),
        ),
    )

    # Populate fields
    result_variant.exon = tx.get('exon')
    result_variant.intron = tx.get('intron')
    result_variant.vep_consequence = ', '.join(tx.get('consequence_terms', [])) or None
    result_variant.revel = tx.get('revel')
    result_variant.alphamissense_class = tx.get('alphamissense', {}).get('am_class')
    result_variant.alphamissense_score = tx.get('alphamissense', {}).get(
        'am_pathogenicity'
    )

    # Convert SpliceAI dict to Pydantic model
    if tx.get('spliceai'):
        result_variant.spliceai = SpliceAI.from_raw(
            tx['spliceai'], VEP_SPLICEAI_DISTANCE
        )

    revel, alphamissense = dbnsfp_scores(tx)
    if result_variant.revel is None:
        result_variant.revel = revel
    if result_variant.alphamissense_score is None and alphamissense is not None:
        result_variant.alphamissense_score = alphamissense
        result_variant.alphamissense_class = alphamissense_class(alphamissense)

    return result_variant


def _vep_path(
    rsid: str | None, hgvs_g: str | None, hgvs_c: str | None
) -> tuple[str, str]:
    """VEP's REST path for the variant, and the identifier it was built from."""
    if hgvs_g is not None:
        return f'/vep/human/hgvs/{hgvs_g}', hgvs_g
    if hgvs_c is not None:
        return f'/vep/human/hgvs/{hgvs_c}', hgvs_c
    if rsid is not None:
        return f'/vep/human/id/{rsid}', rsid
    raise ValueError('Requires rsid or hgvs_g or hgvs_c')


def alphamissense_class(score: float) -> str:
    """AlphaMissense's class for a score, in the words VEP's plugin uses."""
    if score < ALPHAMISSENSE_BENIGN_BELOW:
        return 'likely_benign'
    if score > ALPHAMISSENSE_PATHOGENIC_ABOVE:
        return 'likely_pathogenic'
    return 'ambiguous'


def _dbnsfp_values(raw: Any) -> list[float | None]:
    """One of dbNSFP's comma-separated columns as numbers, '.' as None."""
    values: list[float | None] = []
    for item in str(raw or '').split(','):
        try:
            values.append(float(item))
        except ValueError:
            values.append(None)
    return values


def dbnsfp_scores(tx: dict) -> tuple[float | None, float | None]:
    """REVEL and AlphaMissense for a transcript's protein change, from the
    dbNSFP columns VEP put on it.

    dbNSFP has one row per amino-acid substitution, with a value per
    transcript in each column, in the order of ``Ensembl_transcriptid``. The
    row must be this transcript's substitution (``aaref``/``aaalt`` against
    its ``amino_acids``), or it describes another protein change. REVEL is
    one score for the substitution, so a value on any transcript of the row
    is the score, this transcript's own first. AlphaMissense differs by
    isoform (MASP1 c.1451G>A: 0.9977 and 0.9913), so only this transcript's
    own value is taken."""
    amino_acids = tx.get('amino_acids')
    aaref, aaalt = tx.get('aaref'), tx.get('aaalt')
    if amino_acids and aaref and aaalt and amino_acids != f'{aaref}/{aaalt}':
        return None, None
    ids = str(tx.get('ensembl_transcriptid') or '').split(',')
    revels = _dbnsfp_values(tx.get('revel_score'))
    alphamissenses = _dbnsfp_values(tx.get('alphamissense_score'))
    own = ids.index(tx['transcript_id']) if tx.get('transcript_id') in ids else None

    def own_value(values: list[float | None]) -> float | None:
        # A column shorter than the id list cannot be lined up with it.
        if own is None or len(values) != len(ids):
            return None
        return values[own]

    revel = own_value(revels)
    if revel is None:
        revel = max((v for v in revels if v is not None), default=None)
    return revel, own_value(alphamissenses)


_lookup_lock = threading.Lock()
_lookup_last_call = 0.0


def _wait_for_lookup_turn() -> None:
    """Space this process's SpliceAI Lookup calls. Annotation runs several
    variants at once, each in its own thread, and the public API refuses more
    than several requests a minute."""
    global _lookup_last_call
    with _lookup_lock:
        wait = _lookup_last_call + env.SPLICEAI_LOOKUP_MIN_INTERVAL_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _lookup_last_call = time.monotonic()


def _is_rate_limit(error: Any) -> bool:
    text = str(error).lower()
    return 'rate' in text or 'too many' in text or 'limit' in text


def spliceai_lookup(gnomad_style_coordinates: str, gene_symbol: str) -> SpliceAI | None:
    """SpliceAI scores from the SpliceAI Lookup. Prefers the curated gene's
    MANE Select transcript, as vep_lookup does; None when the service fails,
    keeps refusing for its rate limit, or has no scores."""
    params: dict[str, str | int] = {
        'hg': 38,
        'variant': f'chr{gnomad_style_coordinates.removeprefix("chr")}',
        'distance': SPLICEAI_LOOKUP_DISTANCE,
        'mask': SPLICEAI_LOOKUP_MASK,
        'bc': 'basic',
    }
    session = _get_session_with_retries()
    data: dict = {}
    for attempt in range(1, SPLICEAI_LOOKUP_ATTEMPTS + 1):
        _wait_for_lookup_turn()
        try:
            logger.info(f'SpliceAI Lookup request: {gnomad_style_coordinates}')
            r = session.get(
                f'{env.SPLICEAI_LOOKUP_URL}/spliceai/', params=params, timeout=60
            )
            r.raise_for_status()
            data = r.json()
        except requests.exceptions.RequestException as e:
            logger.error(f'SpliceAI Lookup failed for {gnomad_style_coordinates}: {e}')
            return None
        except ValueError as e:
            logger.error(
                f'SpliceAI Lookup JSON parse failed for {gnomad_style_coordinates}: {e}'
            )
            return None

        error = data.get('error')
        if not error:
            break
        if _is_rate_limit(error) and attempt < SPLICEAI_LOOKUP_ATTEMPTS:
            logger.warning(
                f'SpliceAI Lookup rate limit for {gnomad_style_coordinates}; '
                f'waiting {SPLICEAI_LOOKUP_RATE_WAIT_S} s: {error}'
            )
            time.sleep(SPLICEAI_LOOKUP_RATE_WAIT_S)
            continue
        logger.error(f'SpliceAI Lookup error for {gnomad_style_coordinates}: {error}')
        return None

    scores = data.get('scores') or []
    scores = [s for s in scores if s.get('g_name') == gene_symbol] or scores
    if not scores:
        return None
    # t_priority 'MS' is MANE Select; otherwise take the highest-scoring
    # transcript, since every transcript is scored at the same position.
    mane = [s for s in scores if s.get('t_priority') == 'MS']
    return max(
        (SpliceAI.from_raw(s, SPLICEAI_LOOKUP_DISTANCE) for s in mane or scores),
        key=lambda sa: sa.max_score,
    )


def gnomad_lookup(gnomad_style_coordinates: str) -> AnnotatedVariant:
    headers = {'content-type': 'application/json'}

    result_variant = AnnotatedVariant(gnomad_style_coordinates=gnomad_style_coordinates)

    query = """
    query ($variantId: String!) {
      variant(variantId: $variantId, dataset: gnomad_r4) {
        variantId
        joint {
          ac
          an
          populations {
            id
            ac
            an
          }
        }
      }
    }
    """

    session = _get_session_with_retries()

    # ---------------------
    # Step 1: GraphQL POST
    # ---------------------
    try:
        r = session.post(
            GNOMAD_BASE,
            json={
                'query': query,
                'variables': {'variantId': gnomad_style_coordinates},
            },
            headers={
                **headers,
                'User-Agent': 'Mozilla/5.0',  # required by gnomAD
            },
            timeout=10,
        )
        r.raise_for_status()
        payload = r.json()
    except requests.exceptions.RequestException as e:
        raise GnomadLookupError(
            f'gnomAD lookup failed for {gnomad_style_coordinates}: {e}'
        ) from e
    except ValueError as e:
        raise GnomadLookupError(
            f'gnomAD answered {gnomad_style_coordinates} with unreadable JSON: {e}'
        ) from e

    errors = payload.get('errors')
    if errors:
        if all(e.get('message') == GNOMAD_NOT_FOUND for e in errors):
            logger.info(f'{gnomad_style_coordinates} is not in gnomAD')
            return result_variant
        raise GnomadLookupError(
            f'gnomAD GraphQL error for {gnomad_style_coordinates}: {errors}'
        )

    variant = payload.get('data', {}).get('variant')
    if not variant:
        return result_variant

    joint = variant.get('joint')
    if not joint:
        return result_variant

    # ---------------------
    # Step 2: Compute top-level AF
    # ---------------------
    ac = joint.get('ac') or 0
    an = joint.get('an') or 0

    result_variant.gnomad_ac = ac
    result_variant.gnomad_an = an

    if an:
        result_variant.gnomad_top_level_af = ac / an

    # ---------------------
    # Step 3: Filter populations
    # ---------------------
    populations = joint.get('populations') or []
    valid_pops: List[Tuple[str, float, int, int]] = []

    for pop in populations:
        pop_id = pop.get('id')
        pop_ac = pop.get('ac') or 0
        pop_an = pop.get('an') or 0

        if not pop_id:
            continue
        if pop_id == 'remaining':
            continue
        if pop_id in {'XX', 'XY'}:
            continue
        if pop_id.endswith('_XX') or pop_id.endswith('_XY'):
            continue
        if pop_an < 2000:
            continue
        if pop_an == 0:
            continue

        af = pop_ac / pop_an
        valid_pops.append((pop_id, af, pop_ac, pop_an))

    if not valid_pops:
        return result_variant

    popmax_population, popmax_af, popmax_ac, popmax_an = max(
        valid_pops, key=lambda x: x[1]
    )

    result_variant.gnomad_popmax_population = popmax_population
    result_variant.gnomad_popmax_af = popmax_af
    result_variant.gnomad_popmax_ac = popmax_ac
    result_variant.gnomad_popmax_an = popmax_an

    return result_variant


def enrich_variant(hv: HarmonizedVariant, gene_symbol: str) -> AnnotatedVariant:
    annotated = AnnotatedVariant(
        gnomad_style_coordinates=hv.gnomad_style_coordinates,
        rsid=hv.rsid,
        caid=hv.caid,
    )

    futures = []
    results: List[AnnotatedVariant] = []

    with ThreadPoolExecutor(max_workers=3) as executor:
        # Submit tasks conditionally
        if hv.gnomad_style_coordinates:
            futures.append(executor.submit(gnomad_lookup, hv.gnomad_style_coordinates))

        if hv.rsid or hv.caid or hv.hgvs_g or hv.hgvs_c:
            futures.append(
                executor.submit(clinvar_lookup, hv.rsid, hv.caid, hv.hgvs_g, hv.hgvs_c)
            )

        if hv.rsid or hv.hgvs_g or hv.hgvs_c:
            futures.append(
                executor.submit(
                    vep_lookup,
                    hv.rsid,
                    hv.hgvs_g,
                    hv.hgvs_c,
                    gene_symbol,
                    hv.gnomad_style_coordinates,
                )
            )

        # Collect results as they complete
        for future in as_completed(futures):
            try:
                result = future.result()
                if isinstance(result, AnnotatedVariant):
                    results.append(result)
            except GnomadLookupError:
                # Fails the task rather than storing no frequency; see the class.
                raise
            except Exception as e:
                # Fail-soft: log individual tool failure
                variant_id = (
                    hv.gnomad_style_coordinates or hv.rsid or hv.hgvs_g or hv.hgvs_c
                )
                logger.error(
                    f'Enrichment tool failed for {variant_id}: {e}', exc_info=True
                )
                continue

    # Deterministic merge phase
    # (merge after all threads complete to avoid race conditions)
    for result in results:
        for field_name, field_info in result.model_fields.items():
            value = getattr(result, field_name, None)
            if value is not None:
                setattr(annotated, field_name, value)
    return annotated


def enrich_variants_batch(
    harmonized_variants: List[HarmonizedVariant],
    gene_symbol: str,
) -> List[AnnotatedVariant]:
    results: List[AnnotatedVariant] = []

    for i, hv in enumerate(harmonized_variants, 1):
        logger.info(
            f'Enriching variant {i}/{len(harmonized_variants)}: {hv.gnomad_style_coordinates or hv.rsid}'
        )
        try:
            annotated = enrich_variant(hv, gene_symbol)
            results.append(annotated)
        except GnomadLookupError:
            raise
        except Exception as e:
            logger.exception(f'Failed to enrich variant: {e}')

    return results
