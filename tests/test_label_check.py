"""Labels fit their stock, and each made label is read back."""

from io import BytesIO

import pandas as pd
import pikepdf
import pypdfium2 as pdfium
import pytest
import zxingcpp
from PIL import Image
from reportlab.graphics.barcode import code128
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from gui.tools_state import barcode_run_warning
from shopify_tool import barcode_processor, label_printing, label_tools, pdf_processor
from shopify_tool.label_check import unreadable_pages


def _lines(*numbers):
    return pd.DataFrame([
        {"Order_Number": n, "Quantity": 1, "Shipping_Provider": "DHL Express Worldwide",
         "Destination_Country": "BG"}
        for n in numbers
    ])


def test_a_module_is_two_or_three_whole_dots_and_long_numbers_go_across():
    assert label_tools.barcode_layout("#1234") == (False, 3)
    assert label_tools.barcode_layout("#ORDER-10234") == (True, 2)
    assert label_tools.barcode_layout("#A-1234567890-1234567-ABCDEFGHIJ") is None
    with pytest.raises(ValueError):
        label_tools.barcode("#A-1234567890-1234567-ABCDEFGHIJ")


def test_fit_line_shrinks_only_what_does_not_fit():
    assert label_tools.fit_line("#1234", 44, max_mm=5) == 5
    assert label_tools.fit_line("#" * 20, 44, max_mm=5) == 3.6


def test_long_and_short_numbers_read_back_and_too_long_ones_are_named(tmp_path):
    long = "#ABCDEFGHIJ-KLMNOPQRST-UVWXYZ"
    outcome = barcode_processor.generate_list_labels(
        _lines("#1234", "#ORDER-10234", long), tmp_path, "DHL", qr=True
    )
    assert outcome["labels"] == 2 and outcome["too_long"] == [long]
    assert outcome["unreadable"] == outcome["qr_unreadable"] == []
    assert outcome["unchecked"] is False
    assert len(pdfium.PdfDocument(outcome["qr_pdf"])) == 3
    assert long in barcode_run_warning(outcome)


def test_no_barcode_pdf_is_left_behind_when_none_fits(tmp_path):
    stale = barcode_processor.barcode_pdf_path(tmp_path, "DHL")
    stale.write_bytes(b"old")
    outcome = barcode_processor.generate_list_labels(
        _lines("#ABCDEFGHIJ-KLMNOPQRST-UVWXYZ"), tmp_path, "DHL"
    )
    assert outcome["pdf"] is None and not stale.exists()


def _code_pdf(value):
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=(100 * mm, 150 * mm))
    code128.Code128(value, barWidth=1.2, barHeight=40).drawOn(c, 10, 10)
    c.showPage()
    c.save()
    return buf.getvalue()


def test_a_wrong_or_missing_code_is_reported():
    pdf = _code_pdf("#1")
    assert unreadable_pages(pdf, {0: "#1"}) == []
    assert unreadable_pages(pdf, {0: "#2"}) == [0]
    assert unreadable_pages(b"not a pdf", {0: "#1"}) is None


def test_the_courier_label_keeps_its_width_and_its_code_still_reads(tmp_path):
    source = tmp_path / "in.pdf"
    source.write_bytes(_code_pdf("TRACK123456"))
    with pikepdf.open(source) as src:
        out = pikepdf.new()
        pdf_processor._stamp_reference(out, src.pages[0], "ORD-12345678")
        made = BytesIO()
        out.save(made)
    page = pdfium.PdfDocument(made.getvalue())[0]
    assert page.get_size() == pytest.approx((100 * mm, 150 * mm), abs=0.01)
    found = {r.text for r in zxingcpp.read_barcodes(page.render(scale=203 / 72).to_pil())}
    assert found == {"TRACK123456", "ORD-12345678"}


@pytest.mark.parametrize("page_mm", [(152, 102), (98, 147), (60, 150)])
def test_raw_print_keeps_the_page_shape(tmp_path, page_mm):
    path = tmp_path / "p.pdf"
    c = canvas.Canvas(str(path), pagesize=(page_mm[0] * mm, page_mm[1] * mm))
    side = 40 * mm
    c.rect(5 * mm, 5 * mm, side, side, fill=1)
    c.showPage()
    c.save()

    image = label_printing.rasterize_pdf(path, target_size_mm=(100, 150))[0]

    assert image.size == (799, 1199)
    left, top, right, bottom = Image.eval(image.convert("L"), lambda v: 255 - v).getbbox()
    assert (right - left) == pytest.approx(bottom - top, abs=2)  # the square stays square


def test_a_page_that_cannot_be_read_calls_no_label_bad():
    assert unreadable_pages(_code_pdf("#1"), {0: "#1", 5: "#2"}) is None


def test_a_square_page_is_not_turned(tmp_path):
    path = tmp_path / "p.pdf"
    c = canvas.Canvas(str(path), pagesize=(100 * mm, 100 * mm))
    c.rect(5 * mm, 85 * mm, 40 * mm, 10 * mm, fill=1)  # wide, at the top
    c.showPage()
    c.save()

    image = label_printing.rasterize_pdf(path, target_size_mm=(150, 100))[0]

    left, top, right, bottom = Image.eval(image.convert("L"), lambda v: 255 - v).getbbox()
    assert right - left > bottom - top


def test_a_second_output_of_the_same_name_replaces_nothing(tmp_path):
    first = pdf_processor.write_new_pdf(tmp_path / "labels.pdf", b"one")
    second = pdf_processor.write_new_pdf(tmp_path / "labels.pdf", b"two")
    assert (first.read_bytes(), second.read_bytes()) == (b"one", b"two")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["labels.pdf", "labels_2.pdf"]


def test_an_old_pdf_held_open_does_not_stop_the_qr_labels(tmp_path, monkeypatch):
    stale = barcode_processor.barcode_pdf_path(tmp_path, "DHL")
    stale.write_bytes(b"old")

    def held(*_a, **_k):
        raise PermissionError("in use")

    monkeypatch.setattr(type(stale), "unlink", held)
    outcome = barcode_processor.generate_list_labels(
        _lines("#ABCDEFGHIJ-KLMNOPQRST-UVWXYZ"), tmp_path, "DHL", qr=True
    )
    assert outcome["stale_pdf"] is True and outcome["qr_pdf"]


def test_a_reference_too_long_for_bars_is_said_to_be_text_only(tmp_path):
    source = tmp_path / "in.pdf"
    source.write_bytes(_code_pdf("TRACK123456"))
    with pikepdf.open(source) as src:
        out = pikepdf.new()
        assert pdf_processor._stamp_reference(out, src.pages[0], "X" * 60) is False
        assert pdf_processor._stamp_reference(out, src.pages[0], "#107480") is True
    warning = pdf_processor.reference_run_warning({"too_long": ["X" * 60]})
    assert "only the text is printed" in warning


def test_the_count_to_replace_leaves_out_numbers_that_do_not_fit():
    lines = _lines("#1", "#1", "#2", "#ABCDEFGHIJ-KLMNOPQRST-UVWXYZ")
    assert barcode_processor.barcode_label_count(lines) == 2
