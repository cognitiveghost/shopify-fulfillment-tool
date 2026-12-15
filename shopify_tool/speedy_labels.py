"""
Speedy label processing for the Reference tool.

Ports the owner's standalone script, docs/reference/speedy_ref_barcode.py (pymupdf), to pypdf and reportlab.
Reads `реф1` and the parcel/waybill lines from the text layer, squeezes each Speedy label vertically (X stays at 100%
so the tracking barcode still scans) and adds a Code128 REF strip. Geometry and patterns: spec §4.1 and §4.2 in
docs/superpowers/specs/2026-12-16-speedy-reference-labels-design.md.
"""

import re
from io import BytesIO

from reportlab.graphics.barcode.code128 import Code128
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from shopify_tool.label_printing import PRINT_DPI

REF_RE = re.compile(r"реф\s*1\s*:\s*(#?\d+)", re.IGNORECASE)
PARCEL_RE = re.compile(r"^(\d+ - \d{3} \d \d{3} \d{3} \d{3} \d - [\d ]+?)\s*$", re.MULTILINE)
WAYBILL_RE = re.compile(r"(\d+)\s*от\s*(\d+)\s*на\s*(\d(?: ?\d){10})(?!\d)")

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
