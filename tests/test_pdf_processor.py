"""Tests for shopify_tool.pdf_processor's reference-overlay content-shrink +
barcode strip. See
docs/superpowers/specs/2026-08-10-print-polish-and-reference-barcode-design.md."""
import inspect
import sys

import pytest
from pypdf import PdfReader
from reportlab.pdfgen import canvas

from shopify_tool import pdf_processor


def _make_courier_pdf(path, width_pt=288, height_pt=432, name="Acme Warehouse Co"):
    c = canvas.Canvas(str(path), pagesize=(width_pt, height_pt))
    c.drawString(20, height_pt - 20, name)
    c.showPage()
    c.save()


class TestExtractPostoneNumber:
    def test_number_split_from_its_letter_by_a_line_break(self):
        # Rotated label text (InPost) extracts as "P\n8732810087".
        assert pdf_processor.extract_postone_number("uwagi P\n8732810087\n#1") == "P8732810087"

    def test_unbroken_number_wins_over_a_split_one(self):
        text = "R\n1111111111 then P2222222222"
        assert pdf_processor.extract_postone_number(text) == "P2222222222"


class TestCreateReferenceOverlaySignature:
    def test_order_number_parameter_removed(self):
        params = list(inspect.signature(pdf_processor.create_reference_overlay).parameters)
        assert params == ["reference_number", "page_width", "page_height"]


class TestCreateReferenceOrderMapRemoved:
    def test_function_no_longer_exists(self):
        assert not hasattr(pdf_processor, "create_reference_order_map")


class TestCreateReferenceOverlayContent:
    def test_shows_ref_text_without_counter_prefix(self):
        overlay_pdf = pdf_processor.create_reference_overlay("REF-001", 288, 432)
        text = PdfReader(overlay_pdf).pages[0].extract_text()
        assert "REF: REF-001" in text
        assert "1. REF" not in text


class TestProcessReferenceLabelsShrink:
    def test_matched_page_shrinks_content_but_keeps_page_size(self, tmp_path):
        pdf_path = tmp_path / "courier.pdf"
        _make_courier_pdf(pdf_path)

        csv_path = tmp_path / "mapping.csv"
        csv_path.write_text(
            "PostOne,Tracking,Reference,Col3,Col4,Col5,Name\n"
            ",,REF-001,,,,Acme Warehouse Co\n"
        )

        output_dir = tmp_path / "out"
        output_dir.mkdir()

        result = pdf_processor.process_reference_labels(str(pdf_path), str(csv_path), str(output_dir))

        assert result["matched"] == 1
        reader = PdfReader(result["output_file"])
        assert len(reader.pages) == 1
        page = reader.pages[0]
        # Shrink is a content transform, not a page-size change -- the
        # output page must stay the same physical size as the courier
        # label stock.
        assert float(page.mediabox.width) == pytest.approx(288)
        assert float(page.mediabox.height) == pytest.approx(432)
        assert "REF: REF-001" in page.extract_text()


class TestProcessReferenceLabelsRotation:
    def test_rotated_page_normalized_before_shrink(self, tmp_path):
        """Courier PDFs vary in /Rotate (some ship pre-rotated label stock).
        The strip must always land on the true visual bottom, not the raw
        mediabox's unrotated bottom edge."""
        pdf_path = tmp_path / "courier.pdf"
        _make_courier_pdf(pdf_path, width_pt=288, height_pt=432)

        reader = PdfReader(str(pdf_path))
        writer_page = reader.pages[0]
        writer_page.rotate(90)
        from pypdf import PdfWriter
        rotated_writer = PdfWriter()
        rotated_writer.add_page(writer_page)
        rotated_pdf_path = tmp_path / "courier_rotated.pdf"
        with open(rotated_pdf_path, "wb") as f:
            rotated_writer.write(f)

        csv_path = tmp_path / "mapping.csv"
        csv_path.write_text(
            "PostOne,Tracking,Reference,Col3,Col4,Col5,Name\n"
            ",,REF-001,,,,Acme Warehouse Co\n"
        )
        output_dir = tmp_path / "out"
        output_dir.mkdir()

        result = pdf_processor.process_reference_labels(
            str(rotated_pdf_path), str(csv_path), str(output_dir)
        )
        assert result["matched"] == 1

        out_page = PdfReader(result["output_file"]).pages[0]
        # Rotation baked into content and reset -- mediabox now reflects the
        # true visual page (swapped from the original 288x432 mediabox).
        assert out_page.rotation == 0
        assert float(out_page.mediabox.width) == pytest.approx(432)
        assert float(out_page.mediabox.height) == pytest.approx(288)


class TestCreateReferenceOverlayBarcode:
    def test_draws_code128_barcode_with_reference_value(self, monkeypatch):
        from reportlab.graphics.barcode import code128

        calls = []
        original_draw_on = code128.Code128.drawOn

        def spy_draw_on(self, canv, x, y, **kwargs):
            calls.append((self.value, x, y))
            return original_draw_on(self, canv, x, y, **kwargs)

        monkeypatch.setattr(code128.Code128, "drawOn", spy_draw_on)

        pdf_processor.create_reference_overlay("REF-001", 288, 432)

        assert len(calls) == 1
        value, x, y = calls[0]
        assert value == "REF-001"
        assert x > 0
        assert y >= 0

    def test_overlay_still_valid_single_page_pdf(self):
        overlay_pdf = pdf_processor.create_reference_overlay("REF-001", 288, 432)
        reader = PdfReader(overlay_pdf)
        assert len(reader.pages) == 1

    def test_barcode_module_width_is_whole_dots_at_print_dpi(self, monkeypatch):
        # 0.8pt (the old value) is 2.26 dots at 203 DPI -- a fractional dot
        # count where rasterization rounds bars inconsistently, blurring
        # the barcode into a near-solid block. barWidth must land on a
        # clean whole-dot count.
        from reportlab.graphics.barcode import code128

        from shopify_tool.label_printing import PRINT_DPI

        calls = []
        original_init = code128.Code128.__init__

        def spy_init(self, value, **kwargs):
            calls.append(kwargs.get("barWidth"))
            return original_init(self, value, **kwargs)

        monkeypatch.setattr(code128.Code128, "__init__", spy_init)

        pdf_processor.create_reference_overlay("REF-001", 288, 432)

        assert len(calls) == 1
        module_dots = calls[0] * PRINT_DPI / 72
        assert module_dots == pytest.approx(round(module_dots))
        assert module_dots >= 3


class TestCreateReferenceOverlayLayout:
    def test_ref_and_barcode_block_is_horizontally_centered(self, monkeypatch):
        from reportlab.graphics.barcode import code128
        from reportlab.pdfgen import canvas as canvas_mod

        page_width = 288
        draw_string_calls = []
        original_draw_string = canvas_mod.Canvas.drawString

        def spy_draw_string(self, x, y, text, **kwargs):
            draw_string_calls.append((x, y, text))
            return original_draw_string(self, x, y, text, **kwargs)

        monkeypatch.setattr(canvas_mod.Canvas, "drawString", spy_draw_string)

        barcode_calls = []
        original_draw_on = code128.Code128.drawOn

        def spy_draw_on(self, canv, x, y, **kwargs):
            barcode_calls.append((x, self.width))
            return original_draw_on(self, canv, x, y, **kwargs)

        monkeypatch.setattr(code128.Code128, "drawOn", spy_draw_on)

        pdf_processor.create_reference_overlay("REF-001", page_width, 432)

        text_x, _text_y, text = draw_string_calls[0]
        barcode_x, barcode_width = barcode_calls[0]

        block_start = text_x
        block_end = barcode_x + barcode_width
        block_center = (block_start + block_end) / 2

        # The combined REF-text + barcode block sits centered on the page,
        # not left-margin-anchored -- "bottom middle", not "bottom left".
        assert block_center == pytest.approx(page_width / 2, abs=1.0)
        assert text == "REF: REF-001"

    def test_separator_line_drawn_at_strip_boundary(self, monkeypatch):
        from reportlab.pdfgen import canvas as canvas_mod

        page_height = 432
        line_calls = []
        original_line = canvas_mod.Canvas.line

        def spy_line(self, x1, y1, x2, y2, **kwargs):
            line_calls.append((x1, y1, x2, y2))
            return original_line(self, x1, y1, x2, y2, **kwargs)

        monkeypatch.setattr(canvas_mod.Canvas, "line", spy_line)

        pdf_processor.create_reference_overlay("REF-001", 288, page_height)

        assert len(line_calls) == 1
        x1, y1, x2, y2 = line_calls[0]
        strip_height = page_height * (1 - pdf_processor._CONTENT_SCALE)
        # Horizontal line at the top of the reference strip -- the boundary
        # between the shrunk courier content and the added strip.
        assert y1 == pytest.approx(strip_height)
        assert y1 == pytest.approx(y2)
        assert x2 > x1


_MAPPING = "PostOne,Tracking,Reference,Col3,Col4,Col5,Name\n,,REF-001,,,,Acme Warehouse Co\n"


class TestProcessReferenceLabelsPikepdf:
    def _run(self, tmp_path, pdf_path):
        csv_path = tmp_path / "mapping.csv"
        csv_path.write_text(_MAPPING)
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        return pdf_processor.process_reference_labels(str(pdf_path), str(csv_path), str(out_dir))

    def test_rotate_270_bakes_to_visual_size(self, tmp_path):
        import pikepdf

        pdf_path = tmp_path / "courier.pdf"
        _make_courier_pdf(pdf_path, width_pt=288, height_pt=432)
        with pikepdf.open(pdf_path, allow_overwriting_input=True) as pdf:
            pdf.pages[0].Rotate = 270
            pdf.save(pdf_path)
        result = self._run(tmp_path, pdf_path)
        page = PdfReader(result["output_file"]).pages[0]
        assert page.rotation == 0
        assert (float(page.mediabox.width), float(page.mediabox.height)) == (432, 288)
        assert "REF: REF-001" in page.extract_text()

    @pytest.mark.parametrize("rotate", [90, 270, -90])
    def test_rotated_label_fills_its_visual_page(self, qapp, tmp_path, rotate):
        """Couriers write /Rotate -90 as often as 270. qpdf's add_overlay only
        honours 0/90/180/270, so an unnormalized -90 left the label portrait,
        shrunk into the middle of a landscape page."""
        import pikepdf
        from PySide6.QtCore import QSize
        from PySide6.QtPdf import QPdfDocument

        pdf_path = tmp_path / "courier.pdf"
        c = canvas.Canvas(str(pdf_path), pagesize=(288, 432))
        c.rect(0, 0, 288, 432, fill=1)  # ink edge to edge
        c.setFillColorRGB(1, 1, 1)
        c.drawString(20, 400, "Acme Warehouse Co")
        c.showPage()
        c.save()
        with pikepdf.open(pdf_path, allow_overwriting_input=True) as pdf:
            pdf.pages[0].Rotate = rotate
            pdf.save(pdf_path)

        result = self._run(tmp_path, pdf_path)
        assert result["matched"] == 1

        doc = QPdfDocument()
        doc.load(result["output_file"])
        image = doc.render(0, QSize(432, 288))
        # Content sits in the top 88%; scan well above the strip.
        # Unpainted pixels render transparent, so count opaque dark ones.
        row = [image.pixelColor(x, image.height() // 3) for x in range(image.width())]
        dark = [x for x, px in enumerate(row) if px.alpha() > 128 and px.lightness() < 128]
        assert dark and (max(dark) - min(dark)) / image.width() > 0.8

    def test_cropped_label_on_letter_sizes_from_crop(self, tmp_path):
        """A 4x6 label cropped out of a Letter sheet: the stamped page is the
        label's size, not the sheet's with the label blown up to fill it."""
        import pikepdf

        pdf_path = tmp_path / "courier.pdf"
        _make_courier_pdf(pdf_path, width_pt=612, height_pt=792)
        with pikepdf.open(pdf_path, allow_overwriting_input=True) as pdf:
            pdf.pages[0].CropBox = pikepdf.Array([0, 360, 288, 792])
            pdf.save(pdf_path)
        result = self._run(tmp_path, pdf_path)
        page = PdfReader(result["output_file"]).pages[0]
        assert (float(page.mediabox.width), float(page.mediabox.height)) == (288, 432)
        assert "REF: REF-001" in page.extract_text()

    def test_unmatched_page_passes_through_untouched(self, tmp_path):
        pdf_path = tmp_path / "other.pdf"
        c = canvas.Canvas(str(pdf_path), pagesize=(288, 432))
        c.drawString(20, 400, "Nobody we know")
        c.save()
        result = self._run(tmp_path, pdf_path)
        assert result["unmatched"] == 1
        page = PdfReader(result["output_file"]).pages[0]
        assert "REF:" not in page.extract_text()
        assert (float(page.mediabox.width), float(page.mediabox.height)) == (288, 432)

    def test_file_pypdf_cannot_open_still_processes_unmatched(self, tmp_path, monkeypatch):
        pdf_path = tmp_path / "courier.pdf"
        _make_courier_pdf(pdf_path)

        def broken(*_a, **_k):
            raise ValueError("pypdf choked")

        monkeypatch.setattr(pdf_processor, "PdfReader", broken)
        result = self._run(tmp_path, pdf_path)
        assert result["matched"] == 0 and result["unmatched"] == 1

    def test_source_pdf_is_closed_after_processing(self, tmp_path, monkeypatch):
        """Windows cannot replace or delete a file pikepdf still holds open.
        A closed pikepdf.Pdf raises nothing on access, so spy on close()
        itself; patching the class attribute works."""
        import pikepdf

        opened, closed = [], []
        real_open, real_close = pikepdf.open, pikepdf.Pdf.close

        def spy_open(*a, **k):
            pdf = real_open(*a, **k)
            opened.append(pdf)
            return pdf

        def spy_close(self):
            closed.append(self)
            return real_close(self)

        monkeypatch.setattr(pikepdf, "open", spy_open)
        monkeypatch.setattr(pikepdf.Pdf, "close", spy_close)
        pdf_path = tmp_path / "courier.pdf"
        _make_courier_pdf(pdf_path)
        self._run(tmp_path, pdf_path)
        assert any(c is opened[0] for c in closed)  # opened[0] is the source

    def test_mixed_batch_stamps_matched_and_keeps_unmatched_rotation(self, tmp_path):
        import pikepdf

        pdf_path = tmp_path / "mixed.pdf"
        c = canvas.Canvas(str(pdf_path), pagesize=(288, 432))
        c.drawString(20, 400, "Nobody we know")
        c.showPage()
        c.drawString(20, 400, "Acme Warehouse Co")
        c.showPage()
        c.save()
        with pikepdf.open(pdf_path, allow_overwriting_input=True) as pdf:
            pdf.pages[0].Rotate = 90
            pdf.save(pdf_path)

        result = self._run(tmp_path, pdf_path)

        assert (result["matched"], result["unmatched"]) == (1, 1)
        pages = PdfReader(result["output_file"]).pages
        assert "REF: REF-001" in pages[0].extract_text()  # matched sorts first
        assert "REF:" not in pages[1].extract_text()
        assert pages[1].rotation == 90


def _two_page_run(tmp_path):
    """A two-page courier PDF (one page matches), its mapping and an empty out dir."""
    pdf_path = tmp_path / "two.pdf"
    c = canvas.Canvas(str(pdf_path), pagesize=(288, 432))
    c.drawString(20, 400, "Nobody we know")
    c.showPage()
    c.drawString(20, 400, "Acme Warehouse Co")
    c.showPage()
    c.save()
    csv_path = tmp_path / "mapping.csv"
    csv_path.write_text(_MAPPING)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    return str(pdf_path), str(csv_path), out_dir


class TestProgressAndCancel:
    """Phase 5 spec section 7.1: counted progress, and a cancel that writes nothing."""

    def test_a_run_reports_each_page_read_each_page_stamped_then_saving(self, tmp_path):
        pdf_path, csv_path, out_dir = _two_page_run(tmp_path)
        calls = []
        pdf_processor.process_reference_labels(
            pdf_path, csv_path, str(out_dir), progress_callback=lambda *a: calls.append(a)
        )
        assert calls == [
            (1, 2, pdf_processor.READING),
            (2, 2, pdf_processor.READING),
            (1, 2, pdf_processor.STAMPING),
            (2, 2, pdf_processor.STAMPING),
            (2, 2, pdf_processor.SAVING),
        ]

    def test_the_labels_are_the_words_the_page_shows(self):
        assert (pdf_processor.READING, pdf_processor.STAMPING, pdf_processor.SAVING) == (
            "Reading labels",
            "Stamping labels",
            "Saving",
        )

    @pytest.mark.parametrize("phase", [pdf_processor.READING, pdf_processor.STAMPING])
    def test_cancelling_in_a_counted_phase_writes_no_file(self, tmp_path, phase):
        pdf_path, csv_path, out_dir = _two_page_run(tmp_path)

        def cancel(_done, _total, label):
            if label == phase:
                raise pdf_processor.ProcessingCancelled

        with pytest.raises(pdf_processor.ProcessingCancelled):
            pdf_processor.process_reference_labels(
                pdf_path, csv_path, str(out_dir), progress_callback=cancel
            )
        assert list(out_dir.iterdir()) == []

    def test_cancelled_is_one_of_the_processors_own_errors(self):
        # So process_reference_labels' "except PDFProcessorError: raise" lets
        # it through instead of wrapping it as an unexpected error.
        assert issubclass(pdf_processor.ProcessingCancelled, pdf_processor.PDFProcessorError)

    def test_a_pdf_pypdf_cannot_open_still_reports_the_reading_phase(
        self, tmp_path, monkeypatch
    ):
        pdf_path, csv_path, out_dir = _two_page_run(tmp_path)

        def broken(*_a, **_k):
            raise ValueError("pypdf choked")

        monkeypatch.setattr(pdf_processor, "PdfReader", broken)
        calls = []
        pdf_processor.process_reference_labels(
            pdf_path, csv_path, str(out_dir), progress_callback=lambda *a: calls.append(a)
        )
        assert calls[0] == (2, 2, pdf_processor.READING)
        assert calls[-1] == (2, 2, pdf_processor.SAVING)

    def test_no_callback_still_runs(self, tmp_path):
        pdf_path, csv_path, out_dir = _two_page_run(tmp_path)
        result = pdf_processor.process_reference_labels(pdf_path, csv_path, str(out_dir))
        assert result["pages_processed"] == 2


class TestPdfPageCount:
    def test_counts_the_pages(self, tmp_path):
        pdf_path, _csv, _out = _two_page_run(tmp_path)
        assert pdf_processor.pdf_page_count(pdf_path) == 2

    def test_a_file_that_is_not_a_pdf_is_invalid(self, tmp_path):
        bad = tmp_path / "notes.pdf"
        bad.write_text("this is not a pdf")
        with pytest.raises(pdf_processor.InvalidPDFError):
            pdf_processor.pdf_page_count(str(bad))

    def test_a_missing_file_is_invalid(self, tmp_path):
        with pytest.raises(pdf_processor.InvalidPDFError):
            pdf_processor.pdf_page_count(str(tmp_path / "gone.pdf"))

    def test_a_pdf_with_no_pages_is_invalid(self, tmp_path):
        import pikepdf

        empty = tmp_path / "empty.pdf"
        pikepdf.new().save(empty)
        with pytest.raises(pdf_processor.InvalidPDFError):
            pdf_processor.pdf_page_count(str(empty))


class TestCsvMappingRows:
    def test_the_mapping_says_how_many_rows_it_used(self, tmp_path):
        csv_path = tmp_path / "mapping.csv"
        csv_path.write_text(
            "PostOne,Tracking,Reference,Col3,Col4,Col5,Name\n"
            ",,REF-001,,,,Acme Warehouse Co\n"
            "short,row\n"
            ",,REF-002,,,,Borealis Ltd\n"
        )
        assert pdf_processor.load_csv_mapping(str(csv_path))["rows"] == 2

    def test_a_csv_with_no_seven_column_row_is_invalid(self, tmp_path):
        csv_path = tmp_path / "mapping.csv"
        csv_path.write_text("Order,Tracking,Date\n#1,TR1,2026-09-30\n")
        with pytest.raises(pdf_processor.InvalidCSVError):
            pdf_processor.load_csv_mapping(str(csv_path))


class TestReferenceShipments:
    _CSV = (
        "PostOne,Tracking,Reference,Col3,Col4,Col5,Name\n"
        ",T1,#1,,,,Acme Warehouse Co\n"
        ",T2,#2,,,,Borealis Ltd\n"
    )

    def _run(self, tmp_path, pages):
        pdf_path = tmp_path / "run.pdf"
        c = canvas.Canvas(str(pdf_path), pagesize=(288, 432))
        for text in pages:
            c.drawString(20, 400, text)
            c.showPage()
        c.save()
        csv_path = tmp_path / "mapping.csv"
        csv_path.write_text(self._CSV)
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        return pdf_processor.process_reference_labels(str(pdf_path), str(csv_path), str(out_dir))

    def test_shipments_hold_only_stamped_refs(self, tmp_path):
        result = self._run(tmp_path, ["Acme Warehouse Co"])
        assert result["shipments"] == [("#1", "T1")]

    def test_shipments_are_empty_when_nothing_matched(self, tmp_path):
        result = self._run(tmp_path, ["Nobody we know"])
        assert result["shipments"] == []


def _mapping(tracking_to_ref: dict) -> dict:
    return {
        'by_postone': {},
        'by_tracking': {t: {'ref': ref, 'name': ""} for t, ref in tracking_to_ref.items()},
        'by_name': {},
        'refs': set(tracking_to_ref.values()),
        'rows': len(tracking_to_ref),
    }


class TestTrackingMatch:
    def test_tracking_printed_with_spaces_matches(self):
        m = _mapping({"9L37349396976": "#119850"})
        assert pdf_processor.match_reference("Poids\n9L 3734939697 6\nSite", m)["ref"] == "#119850"

    def test_ten_digit_tracking_matches(self):
        m = _mapping({"9819014181": "#120090"})
        r = pdf_processor.match_reference("AWB Nr\n9819014181\nOrigin", m)
        assert (r["ref"], r["method"]) == ("#120090", "tracking")

    def test_tracking_inside_a_longer_number_does_not_match(self):
        m = _mapping({"9L37349396973": "#1"})
        assert pdf_processor.match_reference("x 119L 37349396973 y", m) is None

    def test_short_or_empty_tracking_never_matches(self):
        m = _mapping({"1234": "#1", "": "#2"})
        assert pdf_processor.match_reference("ref 1234 here", m) is None

    def test_two_trackings_for_different_refs_is_no_tracking_match(self):
        m = _mapping({"AB12345678": "#1", "CD87654321": "#2"})
        assert pdf_processor.match_reference("AB12345678 CD87654321", m) is None

    def test_two_trackings_for_the_same_ref_match(self):
        m = _mapping({"AB12345678": "#1", "CD87654321": "#1"})
        assert pdf_processor.match_reference("AB12345678 CD87654321", m)["ref"] == "#1"


def _barcode_only_pdf(path, value):
    """A page with no text layer, only a Code-128 drawn as vector bars (mimics Packeta)."""
    from reportlab.graphics.barcode import code128

    c = canvas.Canvas(str(path), pagesize=(360, 286))
    code128.Code128(value, barHeight=60, barWidth=1.2).drawOn(c, 20, 100)
    c.showPage()
    c.save()


class TestBarcodeFallback:
    def test_match_barcodes_exact_postone(self):
        m = {**_mapping({}), "by_postone": {"P3362241198": {"ref": "#119770", "name": ""}}}
        assert pdf_processor.match_barcodes(["P3362241198"], m)["ref"] == "#119770"

    def test_match_barcodes_tracking_as_token_inside_value(self):
        r = pdf_processor.match_barcodes(["40858732093-14008"], _mapping({"40858732093": "#121000"}))
        assert (r["ref"], r["method"], r["verified"]) == ("#121000", "barcode", False)

    def test_match_barcodes_tracking_inside_longer_digits_does_not_match(self):
        assert pdf_processor.match_barcodes(["408587320939"], _mapping({"40858732093": "#1"})) is None

    def test_match_barcodes_ambiguous_or_none(self):
        m = _mapping({"AB12345678": "#1", "CD87654321": "#2"})
        assert pdf_processor.match_barcodes(["AB12345678", "CD87654321"], m) is None
        assert pdf_processor.match_barcodes(["ZZZ"], m) is None

    def _run_packeta(self, tmp_path):
        pdf = tmp_path / "packeta.pdf"
        _barcode_only_pdf(pdf, "40858732093-14008")
        csv_path = tmp_path / "m.csv"
        csv_path.write_text("PostOne,Tracking,Reference,C3,C4,C5,Product\nP3286312240,40858732093,#121000,,,,X\n")
        out = tmp_path / "out"
        out.mkdir()
        return pdf_processor.process_reference_labels(str(pdf), str(csv_path), str(out))

    def test_textless_page_matches_by_barcode(self, tmp_path):
        r = self._run_packeta(tmp_path)
        assert (r["matched"], r["barcode_matched"], r["missing_refs"]) == (1, 1, [])

    def test_run_completes_when_zxing_is_missing(self, tmp_path, monkeypatch):
        monkeypatch.setitem(sys.modules, "zxingcpp", None)  # makes `import zxingcpp` raise ImportError
        r = self._run_packeta(tmp_path)
        assert (r["matched"], r["unmatched"], r["barcode_matched"]) == (0, 1, 0)


class TestCustomsPages:
    """Spec 4.3: a CN23 customs declaration repeats the REF of its parcel's label, so it is not a duplicate."""

    _CSV = "PostOne,Tracking,Reference,C3,C4,C5,Product\nP3286312240,AB12345678,#7,,,,X\n"

    def _run(self, tmp_path, page_texts):
        pdf_path = tmp_path / "pages.pdf"
        c = canvas.Canvas(str(pdf_path), pagesize=(288, 432))
        for text in page_texts:
            for row, line in enumerate(text.split("\n")):
                c.drawString(20, 400 - 20 * row, line)
            c.showPage()
        c.save()
        csv_path = tmp_path / "m.csv"
        csv_path.write_text(self._CSV)
        out = tmp_path / "out"
        out.mkdir()
        return pdf_processor.process_reference_labels(str(pdf_path), str(csv_path), str(out))

    def test_a_customs_page_with_the_same_ref_is_not_a_duplicate(self, tmp_path):
        r = self._run(tmp_path, ["P3286312240 Acme", "Customs Declaration - CN23\nAB12345678"])
        assert (r["duplicate_refs"], r["matched"]) == ([], 2)

    def test_two_label_pages_with_the_same_ref_are_still_a_duplicate(self, tmp_path):
        r = self._run(tmp_path, ["P3286312240 Acme", "P3286312240 Acme"])
        assert r["duplicate_refs"] == ["#7"]

    def test_is_customs_page_needs_the_heading_and_no_postone(self):
        assert pdf_processor.is_customs_page("Customs Declaration - CN23") is True
        assert pdf_processor.is_customs_page("CN22 P1234567890 label") is False
