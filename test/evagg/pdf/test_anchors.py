import json

import fitz
import pytest
from docling_core.types.doc import (
    BoundingBox,
    ContentLayer,
    CoordOrigin,
    DocItemLabel,
    DoclingDocument,
    GroupLabel,
    ProvenanceItem,
    Size,
    TableCell,
    TableData,
)

from lib.misc.pdf.anchors import (
    Anchor,
    PageBox,
    _display_to_user,
    _PageFrame,
    anchor_pages,
    anchored_from_markdown,
    block_texts,
    boxes_for_anchor,
    build_anchored,
    display_to_user_point,
    figure_neighbourhoods,
    is_figure_legend,
    load_anchors,
    page_frames,
    parse_anchor,
    user_to_display,
    write_anchored,
)
from lib.misc.pdf.highlight import citations_to_grobid_annotations
from lib.misc.pdf.parse import WordLoc
from lib.misc.pdf.paths import (
    UNRECOVERED_TABLE_MARKER,
    document_image_path,
    document_raw_path,
    document_table_unrecovered_path,
    document_table_vision_markdown_path,
    document_words_json_path,
)
from lib.models.evidence_block import Citation

PAGE_HEIGHT = 800.0


def _bottom_left(l: float, t: float, r: float, b: float) -> ProvenanceItem:
    return ProvenanceItem(
        page_no=1,
        bbox=BoundingBox(l=l, t=t, r=r, b=b, coord_origin=CoordOrigin.BOTTOMLEFT),
        charspan=(0, 1),
    )


def _top_left_cell(l: float, t: float, r: float, b: float) -> BoundingBox:
    return BoundingBox(l=l, t=t, r=r, b=b, coord_origin=CoordOrigin.TOPLEFT)


def _document() -> DoclingDocument:
    """Heading, paragraph, captioned 2x2 table with a grid, captioned figure, list."""
    doc = DoclingDocument(name='test')
    doc.add_page(page_no=1, size=Size(width=600, height=PAGE_HEIGHT))
    doc.add_heading('Results', level=1, prov=_bottom_left(10, 790, 200, 770))
    doc.add_text(
        label=DocItemLabel.TEXT,
        text='Hello world',
        prov=_bottom_left(10, 700, 200, 680),
    )

    cells = []
    for row in range(3):
        for col in range(2):
            cells.append(
                TableCell(
                    text=f'r{row}c{col}',
                    start_row_offset_idx=row,
                    end_row_offset_idx=row + 1,
                    start_col_offset_idx=col,
                    end_col_offset_idx=col + 1,
                    bbox=_top_left_cell(
                        10 + col * 100, 300 + row * 20, 100 + col * 100, 320 + row * 20
                    ),
                    column_header=row == 0,
                )
            )
    caption = doc.add_text(label=DocItemLabel.CAPTION, text='Table 1. Stuff')
    doc.add_table(
        data=TableData(num_rows=3, num_cols=2, table_cells=cells),
        caption=caption,
        prov=_bottom_left(10, 500, 300, 440),
    )

    figure_caption = doc.add_text(
        label=DocItemLabel.CAPTION,
        text='Figure 1. Pedigree',
        prov=_bottom_left(10, 335, 300, 320),
    )
    doc.add_picture(caption=figure_caption, prov=_bottom_left(10, 400, 300, 340))

    group = doc.add_list_group()
    doc.add_list_item('first', parent=group, prov=_bottom_left(10, 200, 300, 190))
    doc.add_list_item('second', parent=group, prov=_bottom_left(10, 190, 300, 180))
    return doc


@pytest.fixture
def paper_id(mocked_root_dir):
    return 1


def test_build_anchored_text_and_ids(paper_id):
    md, anchors = build_anchored(_document(), paper_id=paper_id)

    assert [a.id for a in anchors] == [
        'paragraph-1',
        'table-0',
        'figure-0',
        'paragraph-4',
        'paragraph-5',
    ]
    lines = md.splitlines()
    assert '## Results' in lines  # headers are printed untagged and get no anchor
    assert '[paragraph-1] Hello world' in lines
    assert '[table-0] Table 1. Stuff' in lines
    assert '| anchor | r0c0   | r0c1   |' in lines
    assert '|---|--------|--------|' in lines
    assert '| table-0-row-0 | r1c0   | r1c1   |' in lines
    assert '| table-0-row-1 | r2c0   | r2c1   |' in lines
    assert '[figure-0] Figure 1. Pedigree' in lines  # no images/0.png on disk
    assert '[paragraph-4] - first' in lines
    assert '[paragraph-5] - second' in lines
    assert 'EXTRACTION WARNING' not in md


def test_build_anchored_boxes(paper_id):
    _, anchors = build_anchored(_document(), paper_id=paper_id)
    by_id = {a.id: a for a in anchors}

    # Boxes are in PDF user space (bottom-left origin, y up). With no raw.pdf
    # on disk the page counts as unrotated at the origin, so the displayed
    # frame's conversion is just the y flip and Docling's numbers come
    # through: x = l, y = b, height = t - b.
    assert by_id['paragraph-1'].boxes == [
        PageBox(page_no=1, x=10, y=680, width=190, height=20)
    ]
    # The same for the picture's prov.
    assert by_id['figure-0'].boxes == [
        PageBox(page_no=1, x=10, y=340, width=290, height=60)
    ]
    # The legend is its own text item, kept apart from the picture.
    assert by_id['figure-0'].caption_boxes == [
        PageBox(page_no=1, x=10, y=320, width=290, height=15)
    ]
    assert by_id['paragraph-1'].caption_boxes == []
    table = by_id['table-0']
    assert table.boxes == [PageBox(page_no=1, x=10, y=440, width=290, height=60)]
    # Grid cells are TOPLEFT in the displayed frame; rendered row r is grid row
    # r+1, so row 0 is the cells at t=320..340 -> y = 800 - 340 = 460.
    assert table.row_boxes == [
        [PageBox(page_no=1, x=10, y=460, width=190, height=20)],
        [PageBox(page_no=1, x=10, y=440, width=190, height=20)],
    ]


def _write_pdf(paper_id: int, *, width: float, height: float, rotation: int) -> None:
    """A one-page raw.pdf in the paper's document dir, as write_anchored_document leaves it."""
    path = document_raw_path(paper_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = fitz.open()
    pdf.new_page(width=width, height=height).set_rotation(rotation)
    pdf.save(path)


def test_rotated_page_boxes_come_out_in_user_space(paper_id):
    # Paper 74 page 7 in miniature: a 595x794 page with /Rotate 90, so it is
    # displayed 794 wide and 595 tall and Docling reports size=794x595.
    _write_pdf(paper_id, width=595, height=794, rotation=90)
    doc = DoclingDocument(name='rotated')
    doc.add_page(page_no=1, size=Size(width=794, height=595))
    # Text prov: displayed frame like everything else since docling 2.142, a
    # row of the table read across the displayed page (docling-core would
    # clamp the user-space strip of the same row, t=693, to the page's 595).
    doc.add_text(
        label=DocItemLabel.TEXT,
        text='Any ICD (ICD + CRT-D) 30.1%',
        prov=_bottom_left(64, 262, 693, 231),
    )
    # Table prov: displayed frame, BOTTOMLEFT over the displayed height 595.
    cells = [
        TableCell(
            text=f'r{row}c{col}',
            start_row_offset_idx=row,
            end_row_offset_idx=row + 1,
            start_col_offset_idx=col,
            end_col_offset_idx=col + 1,
            bbox=_top_left_cell(
                60 + col * 300, 180 + row * 20, 360 + col * 300, 200 + row * 20
            ),
            column_header=row == 0,
        )
        for row in range(2)
        for col in range(2)
    ]
    doc.add_table(
        data=TableData(num_rows=2, num_cols=2, table_cells=cells),
        prov=_bottom_left(59, 418, 730, 188),
    )

    _, anchors = build_anchored(doc, paper_id=paper_id)
    by_id = {a.id: a for a in anchors}

    # Displayed TOPLEFT (64, 333, 693, 364); rotation-90 inverse x = Y, y = X:
    # a tall strip, the row running up the unrotated page.
    assert by_id['paragraph-0'].boxes == [
        PageBox(page_no=1, x=333, y=64, width=31, height=629)
    ]
    # Displayed TOPLEFT (59, 177, 730, 407) the same way.
    table = by_id['table-0']
    assert table.boxes == [PageBox(page_no=1, x=177, y=59, width=230, height=671)]
    # Data row cells: displayed TOPLEFT (60, 200, 660, 220) -> x 200..220, y 60..660.
    assert table.row_boxes == [[PageBox(page_no=1, x=200, y=60, width=20, height=600)]]
    # The text strip lies inside the table box, as it does on the real page.
    text_box, table_box = by_id['paragraph-0'].boxes[0], table.boxes[0]
    assert (
        table_box.x <= text_box.x
        and text_box.x + text_box.width <= table_box.x + table_box.width
    )
    assert (
        table_box.y <= text_box.y
        and text_box.y + text_box.height <= table_box.y + table_box.height
    )


def _viewport_forward(x: float, y: float, frame: _PageFrame) -> tuple[float, float]:
    """pdf.js's user-space -> displayed mapping, as written in the section comment."""
    if frame.rotation == 90:
        return y - frame.y0, x - frame.x0
    if frame.rotation == 180:
        return frame.x1 - x, y - frame.y0
    if frame.rotation == 270:
        return frame.y1 - y, frame.x1 - x
    return x - frame.x0, frame.y1 - y


@pytest.mark.parametrize('rotation', [0, 90, 180, 270])
def test_display_to_user_inverts_the_viewport_mapping(rotation):
    # An offset visible box (paper 96 style) on every rotation: a user-space
    # rectangle mapped forward to the display and back must come out unchanged.
    frame = _PageFrame(rotation, 34.0, 44.0, 621.0, 826.0)
    l, b, r, t = 100.0, 300.0, 250.0, 380.0
    (x_a, y_a), (x_b, y_b) = (
        _viewport_forward(l, b, frame),
        _viewport_forward(r, t, frame),
    )
    displayed = BoundingBox(
        l=min(x_a, x_b),
        t=min(y_a, y_b),
        r=max(x_a, x_b),
        b=max(y_a, y_b),
        coord_origin=CoordOrigin.TOPLEFT,
    )

    assert _display_to_user(displayed, frame, page_height=0) == (l, b, r, t)


@pytest.mark.parametrize('rotation', [0, 90, 180, 270])
def test_user_to_display_is_the_viewport_mapping(rotation):
    # The highlight endpoint's direction: a user-space box lands where pdf.js
    # would draw its corners, as a top-left-origin (x, y, width, height).
    frame = _PageFrame(rotation, 34.0, 44.0, 621.0, 826.0)
    box = PageBox(page_no=1, x=100.0, y=300.0, width=150.0, height=80.0)
    (x_a, y_a), (x_b, y_b) = (
        _viewport_forward(100.0, 300.0, frame),
        _viewport_forward(250.0, 380.0, frame),
    )

    assert user_to_display(box, {1: frame}) == (
        min(x_a, x_b),
        min(y_a, y_b),
        abs(x_a - x_b),
        abs(y_a - y_b),
    )
    assert user_to_display(box, {}) is None  # no such page: nothing to draw


def test_page_frames_reads_rotation_and_visible_box(paper_id):
    _write_pdf(paper_id, width=595, height=794, rotation=90)

    assert page_frames(document_raw_path(paper_id)) == {
        1: _PageFrame(90, 0.0, 0.0, 595.0, 794.0)
    }
    assert page_frames(document_raw_path(paper_id, supplement=True)) == {}


# Paper 176 (PMID 33993107), Table 1, in miniature. Docling read the table
# with one row merged and another split, so its grid has as many rows as the
# rebuilt text but not the same ones:
#
#    rebuilt text (agents cite it)                   Docling's grid rows
#    row 0  Parental genotype                        Parental genotype Father | NA
#    row 1  Father | NA                              Mother | NA
#    row 2  Mother | NA                              Age at onset | 8 d
#    row 3  Age at onset | 8 d          <- cited     Age at diagnosis | 3 y   <- grid row 3
#    row 4  Age at diagnosis | 3 y                   Laboratory findings (range
#    row 5  Laboratory findings (range               from onset to diagnosis)
#           from onset to diagnosis)
#
# Pairing them by position gave row 3 the rectangle of "Age at diagnosis".
GRID_ROWS = [
    ('Parental genotype Father', 'NA'),
    ('Mother', 'NA'),
    ('Age at onset', '8 d'),
    ('Age at diagnosis', '3 y'),
    ('Laboratory findings (range', ''),
    ('from onset to diagnosis)', ''),
]
REBUILT_TABLE = (
    '| Patients | 1 |\n|---|---|\n'
    '| Parental genotype | |\n'
    '| Father | NA |\n'
    '| Mother | NA |\n'
    '| Age at onset | 8 d |\n'
    '| Age at diagnosis | 3 y |\n'
    '| Laboratory findings (range from onset to diagnosis) | |\n'
)


def misread_table_document() -> DoclingDocument:
    """One table on a 600x800 page whose grid is GRID_ROWS under a header row:
    grid row k is displayed at top 300 + 20k, so data row k-1 is at user y
    480 - 20k .. 500 - 20k (row "Age at onset", k=3, at 420..440)."""
    doc = DoclingDocument(name='misread')
    doc.add_page(page_no=1, size=Size(width=600, height=PAGE_HEIGHT))
    cells = []
    for row, texts in enumerate([('Patients', '1'), *GRID_ROWS]):
        for col, text in enumerate(texts):
            cells.append(
                TableCell(
                    text=text,
                    start_row_offset_idx=row,
                    end_row_offset_idx=row + 1,
                    start_col_offset_idx=col,
                    end_col_offset_idx=col + 1,
                    bbox=_top_left_cell(
                        10 + col * 100, 300 + row * 20, 100 + col * 100, 320 + row * 20
                    ),
                    column_header=row == 0,
                )
            )
    doc.add_table(
        data=TableData(num_rows=len(GRID_ROWS) + 1, num_cols=2, table_cells=cells),
        prov=_bottom_left(10, 500, 300, 360),
    )
    return doc


def test_rebuilt_table_rows_have_no_rectangles_even_when_the_counts_agree(paper_id):
    """The grid's rows are Docling's reading, which the rebuild replaced as
    corrupt: its rectangles are not the rebuilt rows', so none is kept and a
    row resolves to the table's rectangle (the highlighter then finds the
    quote among the PDF's words inside it; see test_highlight)."""
    vision = document_table_vision_markdown_path(paper_id, 0)
    vision.parent.mkdir(parents=True)
    vision.write_text(REBUILT_TABLE)

    md, anchors = build_anchored(misread_table_document(), paper_id=paper_id)

    assert '| table-0-row-3 | Age at onset | 8 d |' in md
    table = next(a for a in anchors if a.id == 'table-0')
    assert table.row_boxes == [[]] * 6
    table_box = [PageBox(page_no=1, x=10, y=360, width=290, height=140)]
    assert boxes_for_anchor('table-0-row-3', anchors) == table_box


def test_docling_table_rows_keep_their_rectangles(paper_id):
    """The same table shown as Docling read it: the rows are the grid's own,
    so each keeps its rectangle -- row 2 is "Age at onset" there, at 420..440."""
    md, anchors = build_anchored(misread_table_document(), paper_id=paper_id)

    assert '| table-0-row-2 | Age at onset' in md
    table = next(a for a in anchors if a.id == 'table-0')
    assert table.row_boxes[2] == [PageBox(page_no=1, x=10, y=420, width=190, height=20)]


def _line_words(texts: list[str], y: float) -> list[WordLoc]:
    """One printed line of a table: words left to right at user y..y+16, in
    docling-parse's corner order (BL, BR, TR, TL)."""
    words, x = [], 12.0
    for text in texts:
        x1 = x + 8 * len(text)
        words.append(
            WordLoc(
                word=text,
                page_idx=1,
                x0=x,
                y0=y,
                x1=x1,
                y1=y,
                x2=x1,
                y2=y + 16,
                x3=x,
                y3=y + 16,
            )
        )
        x = x1 + 4
    return words


def test_rebuilt_table_row_citation_highlights_its_own_line(paper_id):
    """End to end on the miniature of paper 176's Table 1: a citation of
    rebuilt row 3, "Age at onset", lights up the PDF's "Age at onset 8 d" line
    (user y 422..438), not "Age at diagnosis 3 y" below it, which is where its
    position-paired grid rectangle used to put it."""
    vision = document_table_vision_markdown_path(paper_id, 0)
    vision.parent.mkdir(parents=True)
    vision.write_text(REBUILT_TABLE)
    md, anchors = build_anchored(misread_table_document(), paper_id=paper_id)
    write_anchored(paper_id, md, anchors)
    _write_pdf(paper_id, width=600, height=PAGE_HEIGHT, rotation=0)
    words = [
        *_line_words(['Age', 'at', 'onset', '8', 'd'], 422),
        *_line_words(['Age', 'at', 'diagnosis', '3', 'y'], 402),
    ]
    document_words_json_path(paper_id).write_text(
        json.dumps([w.model_dump() for w in words])
    )

    out = citations_to_grobid_annotations(
        paper_id,
        [Citation(anchor='table-0-row-3', quote='Age at onset | 8 d')],
        (1.0, 0.0, 0.0),
    )

    # One box over the onset line's words: x 12..124, and y flipped to the
    # page top (800 - 438 = 362), 16 tall.
    assert [(a.page, a.x, a.y, a.width, a.height) for a in out] == [
        (1, 12.0, 362.0, 112.0, 16.0)
    ]


def test_vision_corrected_table_with_other_row_count_has_no_row_boxes(paper_id):
    vision = document_table_vision_markdown_path(paper_id, 0)
    vision.parent.mkdir(parents=True)
    vision.write_text('| A | B |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n| 5 | 6 |\n')

    md, anchors = build_anchored(_document(), paper_id=paper_id)

    assert '| table-0-row-2 | 5 | 6 |' in md
    table = next(a for a in anchors if a.id == 'table-0')
    assert table.row_boxes == [[], [], []]  # rows known, rectangles not trusted
    assert table.boxes  # the table box itself is still there


def test_unrecovered_table_gets_warning_marker(paper_id):
    marker = document_table_unrecovered_path(paper_id, 0)
    marker.parent.mkdir(parents=True)
    marker.touch()

    md, _ = build_anchored(_document(), paper_id=paper_id)

    assert UNRECOVERED_TABLE_MARKER.format(table_id=0) in md
    assert md.index('[table-0]') < md.index('EXTRACTION WARNING') < md.index('| anchor')


def test_figure_with_image_renders_image_reference(paper_id):
    image = document_image_path(paper_id, 0)
    image.parent.mkdir(parents=True)
    image.write_bytes(b'png')

    md, anchors = build_anchored(_document(), paper_id=paper_id)

    assert f'[figure-0] ![Figure 1. Pedigree]({image})' in md.splitlines()
    # A caption Docling linked itself is not an adopted one.
    assert not next(a for a in anchors if a.id == 'figure-0').caption_adopted


def test_supplement_ids_are_prefixed(paper_id):
    md, anchors = build_anchored(_document(), paper_id=paper_id, supplement=True)

    assert anchors[0].id == 'supp-paragraph-1'
    assert '| supp-table-0-row-0 |' in md


def test_document_without_pages_has_no_boxes(paper_id):
    doc = DoclingDocument(name='docx')
    doc.add_text(label=DocItemLabel.TEXT, text='No layout here')

    md, anchors = build_anchored(doc, paper_id=paper_id)

    assert md == '[paragraph-0] No layout here\n'
    assert anchors == [Anchor(id='paragraph-0')]


def test_write_and_load_round_trip(paper_id):
    md, anchors = build_anchored(_document(), paper_id=paper_id)
    write_anchored(paper_id, md, anchors)
    assert load_anchors(paper_id) == anchors


def test_anchored_from_markdown():
    md, anchors = anchored_from_markdown(
        '# Sheet 1\n\n'
        'Some intro text.\n\n'
        '| A | B |\n|---|---|\n| 1 | 2 |\n\n'
        '![chart](/x/images/0.png)\n'
    )

    assert md == (
        '# Sheet 1\n\n'
        '[supp-paragraph-0] Some intro text.\n\n'
        '[supp-table-0]\n\n| anchor | A | B |\n|---|---|---|\n| supp-table-0-row-0 | 1 | 2 |\n\n'
        '[supp-figure-0] ![chart](/x/images/0.png)\n'
    )
    assert anchors == [
        Anchor(id='supp-paragraph-0'),
        Anchor(id='supp-table-0', row_boxes=[[]]),
        Anchor(id='supp-figure-0'),
    ]


@pytest.mark.parametrize(
    'anchor_id, expected',
    [
        ('paragraph-12', (False, 'paragraph', 12, None)),
        ('table-1', (False, 'table', 1, None)),
        ('table-1-row-7', (False, 'table', 1, 7)),
        ('figure-0', (False, 'figure', 0, None)),
        ('supp-table-1-row-7', (True, 'table', 1, 7)),
        ('supp-figure-3', (True, 'figure', 3, None)),
    ],
)
def test_parse_anchor_accepts_grammar(anchor_id, expected):
    parsed = parse_anchor(anchor_id)
    assert parsed is not None
    assert (parsed.supplement, parsed.kind, parsed.index, parsed.row) == expected


@pytest.mark.parametrize(
    'anchor_id',
    ['t1.r3', 'paragraph-', 'row-3', 'paragraph-1-row-2', 'Table-1', ' table-1', ''],
)
def test_parse_anchor_rejects_malformed(anchor_id):
    assert parse_anchor(anchor_id) is None


def test_boxes_for_anchor():
    table_box = PageBox(page_no=1, x=0, y=0, width=10, height=10)
    row_box = PageBox(page_no=1, x=0, y=5, width=10, height=1)
    anchors = [
        Anchor(id='paragraph-3', boxes=[table_box]),
        Anchor(id='table-1', boxes=[table_box], row_boxes=[[row_box], []]),
    ]

    assert boxes_for_anchor('paragraph-3', anchors) == [table_box]
    assert boxes_for_anchor('table-1', anchors) == [table_box]
    assert boxes_for_anchor('table-1-row-0', anchors) == [row_box]
    assert boxes_for_anchor('table-1-row-1', anchors) == [table_box]  # untrusted row
    assert boxes_for_anchor('table-1-row-2', anchors) == []  # no such row
    assert boxes_for_anchor('figure-9', anchors) == []
    assert boxes_for_anchor('nonsense', anchors) == []


def test_anchor_pages_is_the_first_page_of_each_item():
    def box(page_no):
        return PageBox(page_no=page_no, x=0, y=0, width=10, height=10)

    anchors = [
        Anchor(id='paragraph-3', boxes=[box(2), box(3)]),  # runs onto page 3
        Anchor(id='table-1', boxes=[box(5)], row_boxes=[[box(5)]]),
        Anchor(id='figure-0', boxes=[]),  # a document without pages
    ]

    assert anchor_pages(anchors) == {'paragraph-3': 2, 'table-1': 5}


def test_inline_group_is_one_paragraph_with_every_items_boxes(paper_id):
    doc = DoclingDocument(name='inline')
    doc.add_page(page_no=1, size=Size(width=600, height=PAGE_HEIGHT))
    group = doc.add_inline_group()
    doc.add_text(
        label=DocItemLabel.TEXT,
        text='inline a',
        parent=group,
        prov=_bottom_left(10, 700, 100, 680),
    )
    doc.add_text(
        label=DocItemLabel.TEXT,
        text='inline b',
        parent=group,
        prov=_bottom_left(100, 700, 200, 680),
    )

    md, anchors = build_anchored(doc, paper_id=paper_id)

    assert md == '[paragraph-0] inline a inline b\n'
    assert [a.id for a in anchors] == ['paragraph-0']
    assert [b.x for b in anchors[0].boxes] == [10, 100]


def test_key_value_group_tags_each_child(paper_id):
    # The serializer folds a key-value area into one blank-line-separated part;
    # 58 such parts in prod ('Received: ...' / 'Accepted: ...' blocks).
    doc = DoclingDocument(name='kv')
    doc.add_page(page_no=1, size=Size(width=600, height=PAGE_HEIGHT))
    group = doc.add_group(label=GroupLabel.KEY_VALUE_AREA, name='group')
    doc.add_text(
        label=DocItemLabel.TEXT,
        text='Received: 6 May 2021',
        parent=group,
        prov=_bottom_left(10, 700, 100, 680),
    )
    doc.add_text(
        label=DocItemLabel.TEXT,
        text='Accepted: 7 June 2021',
        parent=group,
        prov=_bottom_left(10, 680, 100, 660),
    )

    md, anchors = build_anchored(doc, paper_id=paper_id)

    assert (
        md
        == '[paragraph-0] Received: 6 May 2021\n\n[paragraph-1] Accepted: 7 June 2021\n'
    )
    assert [(a.id, a.boxes[0].y) for a in anchors] == [
        ('paragraph-0', 680),
        ('paragraph-1', 660),
    ]


def test_carriage_return_in_cell_does_not_cut_the_row(paper_id):
    # Docling's markdown export maps '\n' in a cell to a space but leaves '\r'.
    doc = DoclingDocument(name='cr')
    doc.add_page(page_no=1, size=Size(width=600, height=PAGE_HEIGHT))
    rows = [['Measure', 'Value'], ['Age (years)\r\n55.6 ± 1.9', '55.6'], ['Sex', 'F']]
    cells = [
        TableCell(
            text=text,
            start_row_offset_idx=r,
            end_row_offset_idx=r + 1,
            start_col_offset_idx=c,
            end_col_offset_idx=c + 1,
            column_header=r == 0,
        )
        for r, row in enumerate(rows)
        for c, text in enumerate(row)
    ]
    doc.add_table(data=TableData(num_rows=3, num_cols=2, table_cells=cells))

    md, anchors = build_anchored(doc, paper_id=paper_id)

    row_lines = [line for line in md.splitlines() if line.startswith('| table-0-row-')]
    assert len(row_lines) == 2
    assert row_lines[0].startswith('| table-0-row-0 | Age (years)')
    assert '55.6 ± 1.9' in row_lines[0]
    assert row_lines[0].count('|') == 4
    assert len(anchors[0].row_boxes) == 2


def test_other_text_kinds_become_paragraphs_and_furniture_is_dropped(paper_id):
    doc = DoclingDocument(name='misc')
    doc.add_page(page_no=1, size=Size(width=600, height=PAGE_HEIGHT))
    doc.add_title('A title')
    doc.add_text(
        label=DocItemLabel.PAGE_HEADER,
        text='running head',
        content_layer=ContentLayer.FURNITURE,
    )
    doc.add_text(label=DocItemLabel.FOOTNOTE, text='a footnote')
    doc.add_code(text='x = 1')
    doc.add_formula(text='E=mc^2')

    md, anchors = build_anchored(doc, paper_id=paper_id)

    assert (
        md
        == (
            '# A title\n\n'
            '[paragraph-2] a footnote\n\n'
            '[paragraph-3]\n```\nx = 1\n```\n\n'  # tag on its own line keeps the fence valid
            '[paragraph-4] $$E=mc^2$$\n'
        )
    )
    assert 'running head' not in md
    assert [a.id for a in anchors] == ['paragraph-2', 'paragraph-3', 'paragraph-4']


def test_zero_area_prov_boxes_are_dropped(paper_id):
    doc = DoclingDocument(name='degenerate')
    doc.add_page(page_no=1, size=Size(width=600, height=PAGE_HEIGHT))
    item = doc.add_text(
        label=DocItemLabel.TEXT, text='wrapped', prov=_bottom_left(10, 700, 200, 680)
    )
    # Docling artefacts seen in prod: a zero-width and a zero-height fragment.
    item.prov.append(_bottom_left(292, 357, 292, 350))
    item.prov.append(_bottom_left(292, 357, 400, 357))

    _, anchors = build_anchored(doc, paper_id=paper_id)

    assert anchors[0].boxes == [PageBox(page_no=1, x=10, y=680, width=190, height=20)]


def test_text_clipped_off_the_page_is_left_out(paper_id):
    """Paper 67 draws pages 3 and 5 on page 4 too, 730 points above and below
    it, where the viewer clips them. Docling keeps that text as page-4 items
    with off-page prov; they must not become paragraphs, since a reader can
    only see (and a curator only check) the copy on the page it belongs to."""
    doc = DoclingDocument(name='clipped')
    doc.add_page(page_no=1, size=Size(width=600, height=PAGE_HEIGHT))
    doc.add_text(
        label=DocItemLabel.TEXT, text='visible', prov=_bottom_left(10, 700, 200, 680)
    )
    doc.add_text(
        label=DocItemLabel.TEXT, text='below', prov=_bottom_left(161, -362, 552, -371)
    )
    doc.add_text(
        label=DocItemLabel.TEXT, text='above', prov=_bottom_left(6, 931, 72, 923)
    )
    doc.add_heading('Clipped heading', level=1, prov=_bottom_left(10, -398, 200, -408))
    # Straddling the bottom edge: part of it shows, so it stays, with the box
    # docling-core clamps to the page (the 5 points below it are cut off).
    doc.add_text(
        label=DocItemLabel.TEXT, text='edge', prov=_bottom_left(10, 5, 200, -5)
    )
    # Wrapped across a page break: one fragment clipped, one not -- kept, with
    # only the visible fragment's box.
    wrapped = doc.add_text(
        label=DocItemLabel.TEXT, text='wrapped', prov=_bottom_left(10, 60, 200, 40)
    )
    wrapped.prov.append(_bottom_left(10, -20, 200, -40))
    group = doc.add_list_group()
    doc.add_list_item('seen', parent=group, prov=_bottom_left(10, 200, 300, 190))
    doc.add_list_item('unseen', parent=group, prov=_bottom_left(10, -200, 300, -210))

    md, anchors = build_anchored(doc, paper_id=paper_id)

    assert md == (
        '[paragraph-0] visible\n\n[paragraph-4] edge\n\n[paragraph-5] wrapped\n\n'
        '[paragraph-6] - seen\n'
    )
    assert [(a.id, a.boxes) for a in anchors] == [
        ('paragraph-0', [PageBox(page_no=1, x=10, y=680, width=190, height=20)]),
        ('paragraph-4', [PageBox(page_no=1, x=10, y=0, width=190, height=5)]),
        ('paragraph-5', [PageBox(page_no=1, x=10, y=40, width=190, height=20)]),
        ('paragraph-6', [PageBox(page_no=1, x=10, y=190, width=290, height=10)]),
    ]


def test_blank_items_produce_neither_text_nor_anchor(paper_id):
    doc = DoclingDocument(name='blank')
    doc.add_page(page_no=1, size=Size(width=600, height=PAGE_HEIGHT))
    doc.add_formula(text='')  # Docling emits these for unrecognised equation regions
    doc.add_text(label=DocItemLabel.TEXT, text='   ')
    doc.add_text(label=DocItemLabel.TEXT, text='real')

    md, anchors = build_anchored(doc, paper_id=paper_id)

    assert md == '[paragraph-2] real\n'
    assert [a.id for a in anchors] == ['paragraph-2']


# --- block_texts: reading an anchored document back ---------------------------


def test_block_texts_over_a_built_document(paper_id):
    md, anchors = build_anchored(_document(), paper_id=paper_id)

    texts = block_texts(md)

    assert texts['paragraph-1'] == 'Hello world'
    assert texts['table-0'] == (
        'Table 1. Stuff\n| r0c0   | r0c1   |\n| r1c0   | r1c1   |\n| r2c0   | r2c1   |'
    )
    assert texts['table-0-row-0'] == '| r1c0   | r1c1   |'
    assert texts['table-0-row-1'] == '| r2c0   | r2c1   |'
    assert texts['figure-0'] == 'Figure 1. Pedigree'
    assert texts['paragraph-4'] == '- first'
    assert texts['paragraph-5'] == '- second'
    # Every anchor has a text, every row id too, and headings have none.
    assert set(texts) == {a.id for a in anchors} | {'table-0-row-0', 'table-0-row-1'}
    assert not any('Results' in text for text in texts.values())


def test_block_texts_skips_the_unrecovered_marker(paper_id):
    marker = document_table_unrecovered_path(paper_id, 0)
    marker.parent.mkdir(parents=True)
    marker.touch()
    md, _ = build_anchored(_document(), paper_id=paper_id)

    texts = block_texts(md)

    assert 'EXTRACTION WARNING' not in texts['table-0']
    assert texts['table-0'].startswith('Table 1. Stuff\n| r0c0')


def test_block_texts_uses_image_alt_text(paper_id):
    image = document_image_path(paper_id, 0)
    image.parent.mkdir(parents=True)
    image.write_bytes(b'png')
    md, _ = build_anchored(_document(), paper_id=paper_id)

    assert block_texts(md)['figure-0'] == 'Figure 1. Pedigree'


def test_block_texts_over_plain_markdown_output():
    md, _ = anchored_from_markdown(
        '# Sheet 1\n\nSome intro text.\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n'
        '![chart](/x/images/0.png)\n'
    )

    assert block_texts(md) == {
        'supp-paragraph-0': 'Some intro text.',
        'supp-table-0': '| A | B |\n| 1 | 2 |',  # no caption
        'supp-table-0-row-0': '| 1 | 2 |',
        'supp-figure-0': 'chart',
    }


def test_block_texts_hand_written_layouts():
    md = (
        '## Heading\n\n'
        '[paragraph-3]\n```\nline one\n\nline three\n```\n\n'
        '[paragraph-4] First line\nsecond line\n\n'
        '[figure-1] ![Fig. 1 | legend](/x/images/1.png)\n\n'
        '[table-2] Caption\n\n'
        '| anchor | A | B |\n|---|---|---|\n'
        '| table-2-row-0 | a<br>b | c \r d |\n'
        'Trailing note, not a row\n\n'
        '[1] a bracketed reference, not a tag\n'
    )

    texts = block_texts(md)

    assert texts['paragraph-3'] == '```\nline one\n\nline three\n```'
    assert texts['paragraph-4'] == 'First line\nsecond line'
    assert texts['figure-1'] == 'Fig. 1 | legend'
    assert texts['table-2'] == 'Caption\n| A | B |\n| a<br>b | c \r d |'
    assert texts['table-2-row-0'] == '| a<br>b | c \r d |'
    assert '[1]' not in ''.join(texts)
    assert set(texts) == {
        'paragraph-3',
        'paragraph-4',
        'figure-1',
        'table-2',
        'table-2-row-0',
    }


@pytest.mark.parametrize('rotation', [0, 90, 180, 270])
def test_display_to_user_point_inverts_user_to_display(rotation):
    """One inverse serves Docling's prov boxes and docling-parse's words, so it
    must undo the forward mapping exactly, offsets included, at every rotation."""
    frame = _PageFrame(rotation, 34.0, 251.76, 620.0, 827.76)
    box = PageBox(page_no=1, x=100.0, y=400.0, width=50.0, height=20.0)
    X, Y, width, height = user_to_display(box, {1: frame})
    corners = [
        display_to_user_point(X, Y, frame),
        display_to_user_point(X + width, Y + height, frame),
    ]
    xs, ys = zip(*corners, strict=True)
    assert (min(xs), min(ys), max(xs), max(ys)) == pytest.approx(
        (100.0, 400.0, 150.0, 420.0)
    )


# --- orphan figure legends (see the rule above _legend_item in anchors.py) ---


@pytest.mark.parametrize(
    'text',
    [
        pytest.param('Figure 2. Pedigrees and Disease Localization', id='title-period'),
        pytest.param('Fig. 1.', id='label-alone'),
        pytest.param('Fig 3. No period after Fig', id='fig-no-period'),
        pytest.param('Figure S1: Kinase assay', id='supplement-colon'),
        pytest.param('Figure 3 | Genomic analyses', id='nature-bar'),
        pytest.param('Supplementary Figure 1. Sanger sequencing', id='supplementary'),
        pytest.param('FIGURE 1 Pedigree of family A', id='wiley-caps-no-punctuation'),
        pytest.param('Figure 1A. The proband', id='panel-letter'),
        pytest.param('  Figure 4.', id='leading-space'),
    ],
)
def test_a_block_that_opens_like_a_legend_is_one(text):
    assert is_figure_legend(text)


@pytest.mark.parametrize(
    'text',
    [
        pytest.param('Figure 1 shows the pedigree of family A.', id='prose-reference'),
        pytest.param('Figures 1 and 2 summarise the cohort.', id='plural-reference'),
        pytest.param('As in Figure 2. the proband', id='reference-mid-sentence'),
        pytest.param('Table 1. Clinical features', id='table-legend'),
        pytest.param('(A) Pedigrees of families 1-7.', id='panel-description'),
        pytest.param('Figure', id='label-without-number'),
        pytest.param('', id='empty'),
    ],
)
def test_a_block_that_merely_mentions_a_figure_is_not_a_legend(text):
    assert not is_figure_legend(text)


_ORPHANED = """## Results

[figure-0] ![Figure 1. Photographs](x/0.png)

[figure-1] ![](x/1.png)

## Figure 2. Pedigrees and Disease Localization

[paragraph-3] (A) Pedigrees of families 1-7. (B) Linkage analysis.

[paragraph-4] Fig. 3.

[figure-2] ![](x/2.png)

[figure-3] ![](x/3.png)

[paragraph-6] Figure 4 shows nothing: this is body prose.

[figure-4] ![](x/4.png)

[table-0] Table 2. Variants

| anchor | a |
|---|---|
| table-0-row-0 | 1 |

[figure-5] ![](x/5.png)

[figure-6] ![](x/6.png)

## Supplementary Figure 1. Sanger traces of every proband
"""


def _uncaptioned_picture_document(*, legend_first: bool, legend: str, heading: bool):
    """A page with one picture and one text block beside it (a heading or a
    paragraph), the text before or after the picture, plus a trailing
    paragraph so the walk has something after the legend."""
    doc = DoclingDocument(name='test')
    doc.add_page(page_no=1, size=Size(width=600, height=PAGE_HEIGHT))

    def add_legend() -> None:
        prov = _bottom_left(10, 335, 300, 320)
        if heading:
            doc.add_heading(legend, level=1, prov=prov)
        else:
            doc.add_text(label=DocItemLabel.TEXT, text=legend, prov=prov)

    if legend_first:
        add_legend()
    doc.add_picture(prov=_bottom_left(10, 400, 300, 340))
    if not legend_first:
        add_legend()
    doc.add_text(
        label=DocItemLabel.TEXT,
        text='(A) Pedigrees of families 1-7.',
        prov=_bottom_left(10, 315, 300, 300),
    )
    return doc


def test_build_anchored_adopts_a_heading_legend_below_an_uncaptioned_picture(
    paper_id,
):
    """Case 1: the bold legend title Docling labelled a section header, right
    under the picture. It becomes the figure's caption, with its box as the
    caption box, and is not printed as a heading; the panel description
    under it stays a paragraph of its own."""
    doc = _uncaptioned_picture_document(
        legend_first=False, legend='Figure 2. Pedigrees and Disease', heading=True
    )

    md, anchors = build_anchored(doc, paper_id=paper_id)

    lines = md.splitlines()
    assert '[figure-0] Figure 2. Pedigrees and Disease' in lines
    assert not any(line.startswith('## Figure') for line in lines)
    assert '[paragraph-1] (A) Pedigrees of families 1-7.' in lines
    figure = anchors[0]
    assert figure.id == 'figure-0'
    assert figure.caption_adopted  # anchors.json says this was the rule, not Docling
    assert len(figure.caption_boxes) == 1
    assert figure.caption_boxes != figure.boxes
    assert [a.id for a in anchors] == ['figure-0', 'paragraph-1']


def test_build_anchored_adopts_a_paragraph_legend_under_an_uncaptioned_picture(
    paper_id,
):
    """Case 2: the legend labelled plain text, under the picture. The
    paragraph is consumed into the figure line, like a Docling caption, so
    there is no paragraph-0; the paragraph after it is untouched."""
    doc = _uncaptioned_picture_document(
        legend_first=False, legend='Fig. 1. The affected kindred', heading=False
    )

    md, anchors = build_anchored(doc, paper_id=paper_id)

    lines = md.splitlines()
    assert '[figure-0] Fig. 1. The affected kindred' in lines
    assert [a.id for a in anchors] == ['figure-0', 'paragraph-1']
    assert len(anchors[0].caption_boxes) == 1
    assert anchors[0].caption_adopted


def test_build_anchored_does_not_adopt_a_legend_above_the_picture(paper_id):
    """Only the block under the picture is tried: a legend set above it
    stays a paragraph (none of dev's recoveries was above; the describer's
    question covers the rest)."""
    doc = _uncaptioned_picture_document(
        legend_first=True, legend='Fig. 1. The affected kindred', heading=False
    )

    md, anchors = build_anchored(doc, paper_id=paper_id)

    assert '[paragraph-0] Fig. 1. The affected kindred' in md.splitlines()
    assert [a.id for a in anchors] == ['paragraph-0', 'figure-0', 'paragraph-1']
    assert not anchors[1].caption_adopted


def test_build_anchored_does_not_adopt_prose_beside_an_uncaptioned_picture(
    paper_id,
):
    """A paragraph that merely opens with a figure reference stays a
    paragraph: the picture is left without a caption rather than given the
    wrong one."""
    doc = _uncaptioned_picture_document(
        legend_first=False, legend='Figure 1 shows the whole kindred.', heading=False
    )

    md, anchors = build_anchored(doc, paper_id=paper_id)

    lines = md.splitlines()
    assert '[figure-0] <!-- image -->' in lines
    assert '[paragraph-0] Figure 1 shows the whole kindred.' in lines
    assert anchors[0].caption_boxes == []
    assert not anchors[0].caption_adopted
    assert [a.id for a in anchors] == ['figure-0', 'paragraph-0', 'paragraph-1']


def test_build_anchored_gives_a_legend_to_the_picture_above_it_only(paper_id):
    """Two uncaptioned pictures around one legend: the one above it adopts
    it, the one below gets nothing. Case 3, the shared legend of a run of
    panels, is deliberately not spread by rule."""
    doc = DoclingDocument(name='test')
    doc.add_page(page_no=1, size=Size(width=600, height=PAGE_HEIGHT))
    doc.add_picture(prov=_bottom_left(10, 500, 300, 440))
    doc.add_heading(
        'Supplementary Figure 1. Sanger traces',
        level=1,
        prov=_bottom_left(10, 435, 300, 420),
    )
    doc.add_picture(prov=_bottom_left(10, 415, 300, 340))

    md, anchors = build_anchored(doc, paper_id=paper_id)

    assert md.splitlines() == [
        '[figure-0] Supplementary Figure 1. Sanger traces',
        '',
        '[figure-1] <!-- image -->',
    ]
    assert [len(a.caption_boxes) for a in anchors] == [1, 0]


def test_figure_neighbourhoods_list_the_prose_around_each_figure():
    """Headings and paragraphs within the radius on either side, in reading
    order, labelled by anchor id, or for a heading (which has none) by its
    block index, so that no two blocks in view share a label; tables and
    other figures are passed over without counting."""
    nearby = figure_neighbourhoods(_ORPHANED, radius=2)

    assert nearby['figure-1'] == [
        ('heading-0', 'Results'),
        ('heading-3', 'Figure 2. Pedigrees and Disease Localization'),
        ('paragraph-3', '(A) Pedigrees of families 1-7. (B) Linkage analysis.'),
    ]
    assert nearby['figure-5'] == [
        ('paragraph-4', 'Fig. 3.'),
        ('paragraph-6', 'Figure 4 shows nothing: this is body prose.'),
        ('heading-14', 'Supplementary Figure 1. Sanger traces of every proband'),
    ]
    assert set(nearby) == {f'figure-{i}' for i in range(7)}
