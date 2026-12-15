"""Speedy label patterns, the REF strip geometry (spec §4.1, §4.2)."""

import pypdf

from shopify_tool.label_printing import PRINT_DPI
from shopify_tool.speedy_labels import (
    MM,
    PARCEL_RE,
    REF_RE,
    WAYBILL_RE,
    create_speedy_strip,
    module_dots,
    normalise_ref,
)


def test_ref_is_read_with_cyrillic_label_and_hash_added():
    assert REF_RE.search("реф1: #110114056   реф2: Крем").group(1) == "#110114056"
    assert normalise_ref(REF_RE.search("РЕФ 1 :123").group(1)) == "#123"
    assert REF_RE.search("ref1: #123") is None


def test_waybill_is_eleven_digits_grouped_or_not():
    assert WAYBILL_RE.search("1 от 2 на 6 386 450 567 8").groups() == ("1", "2", "6 386 450 567 8")
    assert WAYBILL_RE.search("1 от 1 на 63864505678").group(3) == "63864505678"
    assert WAYBILL_RE.search("1 от 1 на 6386450567") is None  # 10 digits
    assert WAYBILL_RE.search("1 от 1 на 638645056789") is None  # 12 digits


def test_synthetic_page_text_matches_all_three_patterns(speedy_pdf, tmp_path):
    path = speedy_pdf(tmp_path / "a.pdf", [{"n": 1, "m": 2}])
    text = pypdf.PdfReader(path).pages[0].extract_text()
    assert REF_RE.search(text) and WAYBILL_RE.search(text) and PARCEL_RE.search(text)


def test_module_dots_is_whole_dots_between_2_and_4():
    # Code128 module counts: 112 / 57 / 167
    assert module_dots("#110114056", 283) == 3  # a real 9-digit REF on the real label width
    assert module_dots("#2", 283) == 4  # capped at 4
    assert module_dots("#1234567890123456789", 150) == 2  # floored at 2


def test_strip_barcode_block_fits_inside_the_side_margins(tmp_path):
    import numpy as np
    import pypdfium2 as pdfium

    width, height = 283, 417
    strip_pdf = tmp_path / "strip.pdf"
    strip_pdf.write_bytes(create_speedy_strip("#110114056", width, height).getvalue())

    scale = PRINT_DPI / 72  # one printer dot is one pixel
    page = pdfium.PdfDocument(str(strip_pdf))[0]
    dark = np.asarray(page.render(scale=scale).to_pil().convert("L")) < 128
    px_h, px_w = dark.shape

    # Bar band in PDF points, bottom-up (spec §4.2): from 2 mm to strip - 1.5 - 2.5 mm.
    strip = 16 * MM
    band_bottom, band_top = 2 * MM, strip - 1.5 - 2.5 * MM
    rows = dark[round(px_h - band_top * scale) : round(px_h - band_bottom * scale)]
    cols = np.nonzero(rows.any(axis=0))[0]

    assert cols.size, "the strip drew no barcode or text"
    margin = 3 * MM * scale
    assert cols[0] >= margin - 1
    assert cols[-1] <= px_w - margin + 1
