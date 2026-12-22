"""Reads made labels back, so a bad one is named before it is printed.

Each page is rasterised at the printer's resolution and thresholded to black and
white, as the print path does, and must decode to the value it was made from.
This proves the file, not the printer: darkness and alignment are not covered.
"""

import logging
from pathlib import Path

from shopify_tool.label_printing import PDFIUM_LOCK, PRINT_DPI

logger = logging.getLogger(__name__)


def unreadable_pages(pdf, expected: dict[int, str], *, strip_pt: float | None = None,
                     media_mm: tuple[float, float] | None = None, progress=None) -> list[int] | None:
    """The page indexes of expected whose code does not read back.

    Args:
        pdf: The PDF, as bytes or a path.
        expected: {page index: the text a code on that page must decode to}.
        strip_pt: Read only this much of the page's bottom (the REF strip).
        media_mm: The label the page prints on. A larger page is shrunk to fit
            it, so it is read at that size.
        progress: Optional callback(done, total). What it raises stops the check.

    Returns:
        The failed page indexes, or None when the check could not run: that says
        nothing about the labels, so none is called bad.
    """
    try:
        import pypdfium2 as pdfium
        import zxingcpp

        # Read whole first: a share that drops half way must not look like bad labels.
        data = bytes(pdf) if isinstance(pdf, bytes) else Path(pdf).read_bytes()
        with PDFIUM_LOCK:
            doc = pdfium.PdfDocument(data)
    except Exception:
        logger.warning("Labels could not be checked", exc_info=True)
        return None
    failed = []
    try:
        for done, (index, value) in enumerate(sorted(expected.items()), start=1):
            try:
                with PDFIUM_LOCK:  # one page at a time, so a print is not kept waiting
                    image = _render(doc, index, strip_pt, media_mm)
                if value not in [r.text for r in zxingcpp.read_barcodes(image)]:
                    failed.append(index)
            except Exception:
                logger.warning(f"Label on page {index + 1} could not be checked", exc_info=True)
                return None
            if progress:
                progress(done, len(expected))
    finally:
        with PDFIUM_LOCK:
            doc.close()
    return failed


def _render(doc, index, strip_pt, media_mm):
    """The page (or its bottom strip) in black and white, as the printer sees it."""
    page = doc[index]
    try:
        width, height = page.get_size()
        fit = 1.0
        if media_mm:
            w_pt, h_pt = (mm * 72 / 25.4 for mm in media_mm)
            # Either way round: the raw print path turns a page to suit the label.
            fit = min(1.0, max(min(w_pt / width, h_pt / height), min(h_pt / width, w_pt / height)))
        crop = (0, 0, 0, max(0.0, height - strip_pt) if strip_pt else 0)
        bitmap = page.render(scale=fit * PRINT_DPI / 72, crop=crop, grayscale=True)
        try:
            return bitmap.to_pil().point(lambda v: 255 if v > 127 else 0)
        finally:
            bitmap.close()
    finally:
        page.close()
