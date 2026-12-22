"""Vector barcode/QR rendering and text-fit helpers, exposed to blabel
templates as `label_tools`.

Ported from cognitiveghost/barcode_tool's app/core/label_tools.py, trimmed
to what this app's two label templates need. Not ported: datamatrix,
hiro_square, pil_to_html_imgdata, now -- other label modes barcode_tool
supports that this app doesn't need.
"""

from __future__ import annotations

import base64
import re
from io import BytesIO

import barcode as python_barcode
import qrcode
import qrcode.image.svg
from blabel.label_tools import wrap

from shopify_tool.label_printing import PRINT_DPI

_SVG_DATA_URI = "data:image/svg+xml;charset=utf-8;base64,"

# JetBrains Mono (and any monospace) advances 0.6em per character -- see
# templates/assets/fonts/fonts.css, the only font these templates use.
_MONO_CHAR_WIDTH = 0.6


# The barcode's room on the 68mm label, in printer dots: beside the info
# column, and across the whole label for a number too long for that.
_BESIDE_DOTS, _ACROSS_DOTS = 371, 543
_QUIET_MODULES = 10  # white each side of the bars


def _modules(data) -> str:
    return python_barcode.get_barcode_class("code128")(str(data)).build()[0]


def barcode_layout(data) -> tuple[bool, int] | None:
    """(across the whole label, printer dots per bar module) for data, or None
    when the label is too narrow to print it readably. A module is a whole
    number of dots, 2 or 3: a fraction of a dot prints bars of uneven width."""
    total = len(_modules(data)) + 2 * _QUIET_MODULES
    for across, room in ((False, _BESIDE_DOTS), (True, _ACROSS_DOTS)):
        dots = min(3, room // total)
        if dots >= 2:
            return across, dots
    return None


def barcode(data) -> dict:
    """Vector Code-128 for a label: {"src", "width_mm", "across"}."""
    layout = barcode_layout(data)
    if layout is None:
        raise ValueError(f"{data!r} is too long for a barcode label")
    across, dots = layout
    bars = _modules(data)
    rects = "".join(
        f'<rect x="{m.start()}" width="{len(m.group())}" height="1"/>' for m in re.finditer("1+", bars)
    )
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {len(bars)} 1" '
        f'preserveAspectRatio="none">{rects}</svg>'
    )
    return {
        "src": _SVG_DATA_URI + base64.b64encode(svg.encode()).decode(),
        "width_mm": round(len(bars) * dots * 25.4 / PRINT_DPI, 4),
        "across": across,
    }


def qr_code(data, border: int = 2, **qr_code_params) -> str:
    """Vector QR code as an <img src=...> SVG data URI."""
    qr = qrcode.QRCode(
        border=border, image_factory=qrcode.image.svg.SvgPathImage, **qr_code_params
    )
    qr.add_data(str(data))
    buffer = BytesIO()
    qr.make_image().save(buffer)
    return _SVG_DATA_URI + base64.b64encode(buffer.getvalue()).decode()


def fit_font_block(
    text,
    box_width_mm: float,
    box_height_mm: float,
    max_mm: float,
    min_mm: float = 2.0,
    line_height: float = 1.25,
) -> float:
    """Largest font size (mm) at which wrapped `text` still fits the box.

    Assumes a monospace font (see _MONO_CHAR_WIDTH) for a cheap
    character-count width estimate instead of real glyph measurement --
    correct for JetBrains Mono, the only font these templates bundle.
    """
    text = str(text or "")
    if not text:
        return max_mm
    size = max_mm
    while size > min_mm:
        chars_per_line = max(1, int(box_width_mm / (size * _MONO_CHAR_WIDTH)))
        lines = sum(
            len(wrap(part, chars_per_line).splitlines()) or 1
            for part in text.splitlines()
        ) or 1
        if lines * size * line_height <= box_height_mm:
            break
        size = round(size - 0.1, 2)
    return max(size, min_mm)


def fit_line(text, box_width_mm: float, max_mm: float, min_mm: float = 2.0) -> float:
    """Largest font size (mm) at which monospace `text` stays on one line."""
    chars = len(str(text or "")) or 1
    size = int(box_width_mm / (chars * _MONO_CHAR_WIDTH) * 10) / 10
    return max(min_mm, min(max_mm, size))
