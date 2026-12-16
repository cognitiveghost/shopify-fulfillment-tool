"""
Speedy label processing for the Reference tool.

Ports the owner's standalone script, docs/reference/speedy_ref_barcode.py (pymupdf), to pypdf and reportlab.
Reads `реф1` and the parcel/waybill lines from the text layer, squeezes each Speedy label vertically (X stays at 100%
so the tracking barcode still scans) and adds a Code128 REF strip. Geometry and patterns: spec §4.1 and §4.2 in
docs/superpowers/specs/2026-12-16-speedy-reference-labels-design.md.
"""

import logging
import re
from datetime import datetime
from io import BytesIO
from pathlib import Path
from time import perf_counter

from pypdf import PdfReader, PdfWriter, Transformation
from reportlab.graphics.barcode.code128 import Code128
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from shared.atomic_write import replace_with_retry
from shopify_tool.label_printing import PRINT_DPI
from shopify_tool.pdf_processor import SAVING, STAMPING, InvalidPDFError

logger = logging.getLogger(__name__)

REF_RE = re.compile(r"реф\s*1\s*:\s*(#?[0-9]+)", re.IGNORECASE)
PARCEL_RE = re.compile(r"^(\d+ - \d{3} \d \d{3} \d{3} \d{3} \d - [\d ]+?)\s*$", re.MULTILINE)
WAYBILL_RE = re.compile(r"([0-9]+)\s*от\s*([0-9]+)\s*на\s*([0-9](?: ?[0-9]){10})(?![0-9])")

MM = 72 / 25.4
_REF_FONT, _REF_SIZE = "Helvetica-Bold", 11


def normalise_ref(raw: str) -> str:
    return raw if raw.startswith("#") else "#" + raw


def _modules(ref: str) -> float:
    return Code128(ref, barWidth=1, quiet=False).width


def module_dots(ref: str, width: float, dpi: int = PRINT_DPI) -> int:
    """Whole printer dots per Code128 module, 2 to 4, that fit beside the REF text in the side margins."""
    dot = 72 / dpi
    text_w = stringWidth(f"REF: {ref}", _REF_FONT, _REF_SIZE)
    avail = width - 6 * MM - text_w - 4 * MM
    return max(2, min(4, int(avail / ((_modules(ref) + 20) * dot))))


def create_speedy_strip(ref: str, width: float, height: float, strip_mm: float = 16.0, dpi: int = PRINT_DPI) -> BytesIO:
    """One-page PDF of the label size with only the bottom strip drawn: separator, `REF: ref` and the Code128."""
    strip = strip_mm * MM
    dot = 72 / dpi
    module_w = module_dots(ref, width, dpi) * dot
    text = f"REF: {ref}"
    text_w = stringWidth(text, _REF_FONT, _REF_SIZE)
    bc_w = _modules(ref) * module_w
    x0 = (width - (text_w + 4 * MM + bc_w)) / 2

    sep_y = strip - 1.5
    bar_bottom = 2 * MM
    bar_h = sep_y - 2.5 * MM - bar_bottom

    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=(width, height))
    c.setLineWidth(0.8)
    c.line(4, sep_y, width - 4, sep_y)
    c.setFont(_REF_FONT, _REF_SIZE)
    c.drawString(x0, bar_bottom + bar_h / 2 - _REF_SIZE * 0.35, text)
    Code128(ref, barWidth=module_w, barHeight=bar_h, quiet=False).drawOn(c, x0 + text_w + 4 * MM, bar_bottom)
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def _next_output_path(out_dir: Path) -> Path:
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
    path, n = out_dir / f"speedy_{stamp}_processed.pdf", 2
    while path.exists():
        path, n = out_dir / f"speedy_{stamp}_processed_{n}.pdf", n + 1
    return path


def process_speedy_labels(
    pdf_paths: list[str],
    output_dir: str,
    progress_callback=None,
    strip_mm: float = 16.0,
    dpi: int = PRINT_DPI,
) -> dict:
    """Squeeze each Speedy label that has a реф1 and add the REF strip, in pick order. Spec §4.3, §4.4."""
    started = perf_counter()
    sources = []
    for p in pdf_paths:
        try:
            sources.append((Path(p).name, list(PdfReader(BytesIO(Path(p).read_bytes())).pages)))
        except Exception as e:  # any unreadable file aborts the run before anything is written
            raise InvalidPDFError(f"Cannot read {Path(p).name}: {e}") from e

    total = sum(len(pages) for _, pages in sources)
    strip = strip_mm * MM
    writer = PdfWriter()
    seen_parcels: set[str] = set()
    shipments: dict[tuple[str, str], int] = {}
    no_ref, duplicates = [], []
    stamped = done = 0

    for name, pages in sources:
        for page_no, page in enumerate(pages, start=1):
            if progress_callback:
                progress_callback(done, total, STAMPING)
            done += 1
            try:
                text = page.extract_text() or ""
            except Exception as e:
                raise InvalidPDFError(f"Cannot read {name} page {page_no}: {e}") from e

            parcel = PARCEL_RE.search(text)
            if parcel:
                if parcel.group(1) in seen_parcels:
                    duplicates.append((name, page_no))
                    logger.warning(f"Speedy duplicate parcel skipped: {name} page {page_no}")
                    continue
                seen_parcels.add(parcel.group(1))

            ref_match = REF_RE.search(text)
            if not ref_match:
                writer.add_page(page)
                no_ref.append((name, page_no))
                logger.warning(f"Speedy page without реф1 copied unchanged: {name} page {page_no}")
                continue

            ref = normalise_ref(ref_match.group(1))
            if page.rotation:  # Speedy labels are unrotated; pypdf warns when rotating a page outside a writer
                page.transfer_rotation_to_content()
            box = page.trimbox
            x0, y0, w, h = float(box.left), float(box.bottom), float(box.width), float(box.height)
            squeeze = Transformation().translate(-x0, -y0).scale(1, (h - strip) / h).translate(0, strip)
            out_page = writer.add_blank_page(w, h)
            out_page.merge_transformed_page(page, squeeze)
            out_page.merge_page(PdfReader(create_speedy_strip(ref, w, h, strip_mm, dpi)).pages[0])
            stamped += 1

            waybill = WAYBILL_RE.search(text)
            if waybill:
                shipments.setdefault((ref, waybill.group(3).replace(" ", "")), int(waybill.group(2)))

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if progress_callback:
        progress_callback(total, total, SAVING)
    out_path = _next_output_path(out_dir)
    tmp_path = out_path.with_name(out_path.name + ".tmp")
    try:
        with open(tmp_path, "wb") as f:
            writer.write(f)
        replace_with_retry(tmp_path, out_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    return {
        "mode": "speedy",
        "output_file": str(out_path),
        "pages_in": total,
        "pages_processed": len(writer.pages),
        "stamped": stamped,
        "no_ref": no_ref,
        "duplicates": duplicates,
        "shipments": [(ref, waybill, parcels) for (ref, waybill), parcels in shipments.items()],
        "processing_time": perf_counter() - started,
    }
