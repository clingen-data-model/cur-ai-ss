import io
import shutil
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw, ImageFont

from lib.misc.pdf import parse
from lib.misc.pdf.parse import (
    is_scanned,
    ocr_if_scanned,
    ocr_pdf,
    parse_words_json,
)


def scanned_pdf(text: str = 'CLCN5 mutations in seven families') -> bytes:
    """A one-page PDF that is only a picture of text, as a scanner makes:
    more words than SCANNED_WORDS_PER_PAGE once read."""
    page = Image.new('RGB', (1700, 2200), 'white')
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(size=56)
    for line in range(14):
        draw.text((120, 150 + 140 * line), text, fill='black', font=font)
    out = io.BytesIO()
    page.save(out, format='PDF', resolution=200)
    return out.getvalue()


def test_a_picture_of_text_is_scanned():
    assert is_scanned(scanned_pdf())


def test_a_typeset_paper_is_not_scanned(test_file_contents):
    assert not is_scanned(test_file_contents('ACN3-7-1962.pdf', mode='rb'))


async def test_a_scan_is_replaced_by_its_ocr(tmp_path):
    raw = tmp_path / 'raw.pdf'
    scan = scanned_pdf()
    raw.write_bytes(scan)

    with patch.object(parse, 'ocr_pdf', return_value=b'%PDF-ocr') as ocr:
        content = await ocr_if_scanned(raw, scan)

    ocr.assert_called_once_with(scan)
    # The viewer serves raw.pdf, so it must be the file words.json is read from.
    assert content == raw.read_bytes() == b'%PDF-ocr'


async def test_a_typeset_paper_is_left_alone(tmp_path, test_file_contents):
    raw = tmp_path / 'raw.pdf'
    paper = test_file_contents('ACN3-7-1962.pdf', mode='rb')
    raw.write_bytes(paper)

    with patch.object(parse, 'ocr_pdf') as ocr:
        content = await ocr_if_scanned(raw, paper)

    ocr.assert_not_called()
    assert content == raw.read_bytes() == paper


async def test_a_scan_is_kept_when_ocr_is_unavailable(tmp_path):
    raw = tmp_path / 'raw.pdf'
    scan = scanned_pdf()
    raw.write_bytes(scan)

    with patch.object(parse.shutil, 'which', return_value=None):
        content = await ocr_if_scanned(raw, scan)

    assert content == raw.read_bytes() == scan


async def test_a_docx_is_never_checked(tmp_path):
    with patch.object(parse, 'is_scanned') as check:
        content = await ocr_if_scanned(tmp_path / 'raw.docx', b'PK\x03\x04')
    check.assert_not_called()
    assert content == b'PK\x03\x04'


@pytest.mark.skipif(shutil.which('ocrmypdf') is None, reason='ocrmypdf not installed')
def test_ocr_gives_a_scan_words_with_positions():
    ocred = ocr_pdf(scanned_pdf())

    assert ocred is not None
    assert not is_scanned(ocred)
    words = parse_words_json(io.BytesIO(ocred))
    assert 'CLCN5' in {w.word for w in words}
    assert all(w.page_idx == 1 for w in words)
