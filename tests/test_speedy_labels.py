"""Speedy label patterns, the REF strip geometry (spec §4.1, §4.2), and processing (spec §4.3, §4.4)."""

import os
from datetime import datetime
from pathlib import Path

import numpy as np
import pypdf
import pypdfium2 as pdfium
import pytest

from shopify_tool import speedy_labels
from shopify_tool.label_printing import PRINT_DPI
from shopify_tool.pdf_processor import (
    CHECKING,
    STAMPING,
    InvalidPDFError,
    ProcessingCancelled,
    create_reference_overlay,
    module_dots,
)
from shopify_tool.speedy_labels import (
    MM,
    PARCEL_RE,
    WAYBILL_RE,
    find_reference,
    process_speedy_labels,
)


def test_ref_is_read_with_cyrillic_label_and_hash_added():
    assert find_reference("реф1: #110114056   реф2: Крем") == "#110114056"
    assert find_reference("РЕФ 1 :123") == "#123"
    assert find_reference("ref1: #123") is None
    assert find_reference("реф1: #١٢٣") is None  # Code128 cannot encode non-ASCII digits


def test_waybill_is_eleven_digits_grouped_or_not():
    assert WAYBILL_RE.search("1 от 2 на 6 386 450 567 8").groups() == ("1", "2", "6 386 450 567 8")
    assert WAYBILL_RE.search("1 от 1 на 63864505678").group(3) == "63864505678"
    assert WAYBILL_RE.search("1 от 1 на 6386450567") is None  # 10 digits
    assert WAYBILL_RE.search("1 от 1 на 638645056789") is None  # 12 digits


def test_synthetic_page_text_matches_all_three_patterns(speedy_pdf, tmp_path):
    path = speedy_pdf(tmp_path / "a.pdf", [{"n": 1, "m": 2}])
    text = pypdf.PdfReader(path).pages[0].extract_text()
    assert find_reference(text) and WAYBILL_RE.search(text) and PARCEL_RE.search(text)


def test_module_dots_is_whole_dots_and_at_most_4():
    dot = 72 / PRINT_DPI
    assert module_dots(100, 100 * 3.9 * dot) == 3
    assert module_dots(100, 100 * 9 * dot) == 4
    assert module_dots(100, 99 * dot) == 0


def test_strip_barcode_block_fits_inside_the_side_margins(tmp_path):
    import numpy as np
    import pypdfium2 as pdfium

    width, height = 283, 417
    strip_pdf = tmp_path / "strip.pdf"
    strip_pdf.write_bytes(create_reference_overlay("#110114056", width, height).getvalue())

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


def _gray(path, index=0):
    return np.asarray(pdfium.PdfDocument(str(path))[index].render(scale=2).to_pil().convert("L"))


def _runs(idx):
    """Centre of each run of consecutive indices."""
    return [float(r.mean()) for r in np.split(idx, np.where(np.diff(idx) > 1)[0] + 1) if r.size]


def _vertical_edges(img):
    dark = img < 128
    band = dark[img.shape[0] // 4 : 3 * img.shape[0] // 4]
    return _runs(np.nonzero(band.sum(axis=0) > 0.9 * band.shape[0])[0])


def _horizontal_edges(img):
    dark = img < 128
    band = dark[:, img.shape[1] // 4 : 3 * img.shape[1] // 4]
    return _runs(np.nonzero(band.sum(axis=1) > 0.9 * band.shape[1])[0])


def test_a_stamped_page_keeps_its_size_and_x_scale(speedy_pdf, tmp_path):
    src = speedy_pdf(tmp_path / "a.pdf", [{}])
    out = process_speedy_labels([src], str(tmp_path / "out"))
    page = pypdf.PdfReader(out["output_file"]).pages[0]
    assert (float(page.mediabox.width), float(page.mediabox.height)) == (283, 417)

    before, after = _gray(src), _gray(out["output_file"])
    v_in, v_out = _vertical_edges(before), _vertical_edges(after)
    assert len(v_in) == len(v_out) == 2  # left and right frame edges
    assert all(abs(a - b) <= 1 for a, b in zip(v_in, v_out))  # X scale is exactly 1

    h_in, h_out = _horizontal_edges(before), _horizontal_edges(after)
    assert len(h_in) == 2 and len(h_out) == 3  # output also has the strip separator
    top_in, bottom_in = h_in
    top_out, bottom_out = h_out[0], h_out[1]
    strip_px = 16 * MM * 2
    assert abs(top_in - top_out) <= 5  # the top stays put, up to the squeeze of the frame
    assert abs((bottom_in - bottom_out) - strip_px) <= 6  # the bottom rises by about the strip


def test_a_page_without_ref_is_copied_unchanged_and_reported(speedy_pdf, tmp_path):
    src = speedy_pdf(tmp_path / "a.pdf", [{}, {"ref": None, "waybill": "63864505670"}])
    alone = speedy_pdf(tmp_path / "alone.pdf", [{"ref": None, "waybill": "63864505670"}])
    out = process_speedy_labels([src], str(tmp_path / "out"))
    assert out["no_ref"] == [("a.pdf", 2)] and out["stamped"] == 1 and out["pages_processed"] == 2
    assert np.array_equal(_gray(out["output_file"], 1), _gray(alone))


def test_a_repeated_parcel_is_skipped_across_files(speedy_pdf, tmp_path):
    a = speedy_pdf(tmp_path / "a.pdf", [{"waybill": "63864505678"}, {"waybill": "63864505679", "ref": "#2"}])
    b = speedy_pdf(tmp_path / "b.pdf", [{"waybill": "63864505679", "ref": "#2"}, {"waybill": "63864505670", "ref": "#3"}])
    out = process_speedy_labels([a, b], str(tmp_path / "out"))
    assert out["duplicates"] == [("b.pdf", 1)]
    assert out["pages_in"] == 4 and out["pages_processed"] == 3
    assert len(pypdf.PdfReader(out["output_file"]).pages) == 3
    assert out["shipments"] == [("#110114056", "63864505678", 1), ("#2", "63864505679", 1), ("#3", "63864505670", 1)]


def test_the_same_file_picked_twice_gives_each_page_once(speedy_pdf, tmp_path):
    a = speedy_pdf(tmp_path / "a.pdf", [{"waybill": "63864505678"}, {"waybill": "63864505679", "ref": "#2"}])
    out = process_speedy_labels([a, a], str(tmp_path / "out"))
    assert out["pages_in"] == 4 and out["pages_processed"] == 2
    assert out["duplicates"] == [("a.pdf", 1), ("a.pdf", 2)]
    assert out["shipments"] == [("#110114056", "63864505678", 1), ("#2", "63864505679", 1)]


def test_two_parcels_of_one_waybill_give_one_shipment_with_the_total(speedy_pdf, tmp_path):
    src = speedy_pdf(tmp_path / "a.pdf", [{"n": 1, "m": 2}, {"n": 2, "m": 2}])
    out = process_speedy_labels([src], str(tmp_path / "out"))
    assert out["stamped"] == 2 and out["duplicates"] == []
    assert out["shipments"] == [("#110114056", "63864505678", 2)]


def test_pages_keep_pick_order(speedy_pdf, tmp_path):
    a = speedy_pdf(tmp_path / "a.pdf", [{"ref": "#9", "waybill": "63864505678"}])
    b = speedy_pdf(tmp_path / "b.pdf", [{"ref": "#1", "waybill": "63864505670"}])
    out = process_speedy_labels([a, b], str(tmp_path / "out"))
    reader = pypdf.PdfReader(out["output_file"])
    assert "REF: #9" in reader.pages[0].extract_text()
    assert "REF: #1" in reader.pages[1].extract_text()


def test_a_stamped_page_without_waybill_is_stamped_but_not_shipped(speedy_pdf, tmp_path):
    src = speedy_pdf(tmp_path / "a.pdf", [{"waybill": None}])
    out = process_speedy_labels([src], str(tmp_path / "out"))
    assert out["stamped"] == 1 and out["shipments"] == []


def test_rerunning_in_the_same_second_never_overwrites(speedy_pdf, tmp_path, monkeypatch):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 16, 12, 0, 0)

    monkeypatch.setattr(speedy_labels, "datetime", Frozen)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    existing = out_dir / "courier_20261216_120000_processed.pdf"
    existing.write_bytes(b"earlier run")
    src = speedy_pdf(tmp_path / "a.pdf", [{}])

    first = process_speedy_labels([src], str(out_dir))["output_file"]
    second = process_speedy_labels([src], str(out_dir))["output_file"]

    assert Path(first).name == "courier_20261216_120000_processed_2.pdf"
    assert Path(second).name == "courier_20261216_120000_processed_3.pdf"
    assert existing.read_bytes() == b"earlier run"


def test_a_source_in_the_output_folder_is_left_alone(speedy_pdf, tmp_path):
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    src = speedy_pdf(out_dir / "a.pdf", [{}])
    before = Path(src).read_bytes()
    out = process_speedy_labels([src], str(out_dir))
    assert Path(src).read_bytes() == before and out["output_file"] != src


def test_an_unreadable_pdf_writes_nothing(speedy_pdf, tmp_path):
    good = speedy_pdf(tmp_path / "good.pdf", [{}])
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    out_dir = tmp_path / "out"
    with pytest.raises(InvalidPDFError, match="bad.pdf"):
        process_speedy_labels([good, bad], str(out_dir))
    assert not out_dir.exists() or not any(out_dir.iterdir())


def test_cancel_before_saving_writes_nothing(speedy_pdf, tmp_path):
    src = speedy_pdf(tmp_path / "a.pdf", [{}])
    out_dir = tmp_path / "out"

    def cancel_on_stamping(done, total, stage):
        if stage == STAMPING:
            raise ProcessingCancelled()

    with pytest.raises(ProcessingCancelled):
        process_speedy_labels([src], str(out_dir), progress_callback=cancel_on_stamping)
    assert not out_dir.exists() or not any(out_dir.iterdir())


def test_sources_are_closed_after_processing(speedy_pdf, tmp_path):
    src = speedy_pdf(tmp_path / "a.pdf", [{}])
    process_speedy_labels([src], str(tmp_path / "out"))
    os.replace(src, src + ".moved")


def test_every_stamped_ref_is_read_back(speedy_pdf, tmp_path):
    src = speedy_pdf(tmp_path / "a.pdf", [{}])
    stages = []
    out = process_speedy_labels([src], str(tmp_path / "out"), lambda d, t, s: stages.append(s))
    assert out["unreadable"] == [] and out["unchecked"] is False
    assert CHECKING in stages


@pytest.mark.parametrize(
    "text, expected",
    [
        ("реф1: #110114056   реф2: Крем", "#110114056"),
        ("реф1: AB12-7   реф2: Крем", "AB12-7"),
        ("реф1:\n#123", None),  # the next line is not the reference
        ("реф1:\n1 от 1 на 6 300 000 000 5", None),
        ("реф1:    реф2: Крем", None),
        ("реф1: 10 234   реф2: Крем", None),
        ("реф1: 10234, 10235", None),
        ("реф1: 10234реф2: Крем", "#10234"),
        ("реф1:\nAB12", None),  # the next line is not the reference
        ("реф1: #ORDER 10234", None),
        ("реф1: EU2 10234   реф2: Крем", None),  # two parts: not cut to the first
        ("реф1: 10234-AB-", None),
        ("реф1: 10234-В", None),
        ("реф1: 10234–5", None),
        ("реф1: 10234.", "#10234"),
        ("реф1: 10234 Крем", None),
        ("TRK#\nACTWGT:\nREF: 10234\nREF: ORDER 10235", None),
        ("TRK#\nACTWGT:\nREF: 10234 (10235)", None),
        ("TRK#\nACTWGT:\nREF: (214) 555-1234", None),
        ("TRK#\nACTWGT:\nREF: 10234 INV: 5", "#10234"),
        ("реф1: AB12В", None),  # a Cyrillic letter: not cut short
        ("TRK# 1234\nACTWGT: 1 KG\nREF: 10234\nINV:", "#10234"),
        ("TRK#\nORIGIN ID:ARGA\nREF: ORD-10234 (214) 555-1234", "ORD-10234"),
        ("TRK#\nORIGIN ID:\n(214) 555-1234 REF: a12b", "a12b"),
        ("(J) JD01 4600\nRef Code: AB12 PO: 7", "AB12"),
        ("EXPRESS WORLDWIDE\nWAYBILL 1\nref: 10234", "#10234"),
        ("TRK#\nACTWGT:\nREF: \nINV: 555", None),  # empty REF: INV is another field
        ("TRK#\nACTWGT:\nREF: ORDER 10234", None),  # two words: unclear
        ("TRK#\nACTWGT:\nREF: 214-555-1234", None),  # a phone number
        ("TRK#\nACTWGT:\nREF: SAMPLE", None),  # no digit
        ("TRK#\nACTWGT:\nREF: 11\nREF: 12", None),  # two different references
        ("TRK#\nACTWGT:\nREF: 11\nREF: 11", "#11"),
        ("TRK#\nACTWGT:\nXREF: 11", None),
        ("Packing list\nREF: 10234", None),  # not a courier label
        ("COMMERCIAL INVOICE\nCarrier: DHL\nRef: INV-2026-001", None),
        ("INVOICE\nEXPRESS WORLDWIDE\nWaybill: 1\nRef: 5", None),
        ("DHL FEDEX WAYBILL\nRef: 5", None),  # a courier's name is not a label
        ("EXPRESS WORLDWIDE\nWAYBILL 1\nTax Ref: 12345", None),
        ("TRK#\nACTWGT:\nREF: ORDER\nREF: 5", None),  # one unreadable REF
    ],
)
def test_find_reference(text, expected):
    assert find_reference(text) == expected


def _field_pdf(path, lines, rotation=0):
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path), pagesize=(288, 432))
    if rotation:
        c.setPageRotation(rotation)
    c.setFont("Helvetica", 9)
    for i, line in enumerate(lines):
        c.drawString(10, 250 - 12 * i, line)
    c.save()
    return str(path)


@pytest.mark.parametrize("rotation", [0, 90])
def test_a_fedex_label_is_stamped_and_reads_back(tmp_path, rotation):
    src = _field_pdf(tmp_path / "f.pdf", ["TRK# 0000 0000 0000", "ACTWGT: 1 KG", "REF: ORD-10234", "INV:"], rotation)
    out = process_speedy_labels([src], str(tmp_path / "out"))
    assert (out["stamped"], out["no_ref"], out["unreadable"], out["too_long"]) == (1, [], [], [])
    assert out["shipments"] == []
    page = pypdf.PdfReader(out["output_file"]).pages[0]
    assert "REF: ORD-10234" in page.extract_text()


def test_a_reference_too_long_for_bars_is_named(tmp_path):
    ref = "AB" * 17 + "1"
    src = _field_pdf(tmp_path / "d.pdf", ["EXPRESS WORLDWIDE", "WAYBILL 00 0000 0000", f"Ref: {ref}"])
    out = process_speedy_labels([src], str(tmp_path / "out"))
    assert (out["stamped"], out["too_long"], out["unreadable"]) == (1, [ref], [])


def test_an_empty_speedy_ref_stamps_and_ships_nothing(speedy_pdf, tmp_path):
    src = speedy_pdf(tmp_path / "a.pdf", [{"ref": " "}])
    out = process_speedy_labels([src], str(tmp_path / "out"))
    assert (out["stamped"], out["no_ref"], out["shipments"]) == (0, [("a.pdf", 1)], [])
