"""
Courier label processing for the Reference tool: Speedy, DHL and FedEx.

Ports the owner's standalone script, docs/reference/speedy_ref_barcode.py (pymupdf), to pypdf and reportlab.
Reads the reference (Speedy `реф1`, DHL and FedEx `REF:`) and the Speedy parcel/waybill lines from the text layer,
squeezes each label vertically (X stays at 100% so the tracking barcode still scans) and adds a Code128 REF strip.
A page whose reference is missing or unclear is copied unchanged and reported: a guessed one would put the wrong
label on a parcel. Geometry and Speedy patterns: spec §4.1 and §4.2 in
docs/superpowers/specs/2026-12-16-speedy-reference-labels-design.md.

DHL and FedEx write no shipments rows. The DHL rules come from public descriptions, not from a real DHL label.
"""

import logging
import re
from datetime import datetime
from io import BytesIO
from pathlib import Path
from time import perf_counter

from pypdf import PdfReader, PdfWriter, Transformation

from shopify_tool.pdf_processor import (
    MM,
    SAVING,
    STAMPING,
    STRIP_MM,
    InvalidPDFError,
    check_strips,
    create_reference_overlay,
    reference_fits,
    write_new_pdf,
)

logger = logging.getLogger(__name__)

# A reference: ASCII letters and digits (Code128 takes nothing else), joined by - . _ /
_TOKEN = r"#?[A-Za-z0-9]+(?:[-._/][A-Za-z0-9]+)*"
_SPACE = r"[^\S\n]*"  # never onto the next line: that is the next field
# Speedy. Digits alone may be followed by anything after a space, or sit on the line below. A reference with
# letters or separators must end the line or be followed by `реф2:`, so it is never cut short.
REF_RE = re.compile(
    rf"реф\s*1\s*:(?:{_SPACE}({_TOKEN})(?={_SPACE}(?:$|реф))|\s*(#?[0-9]+)(?=[,;.]?(?:\s|$)|реф))",
    re.IGNORECASE | re.MULTILINE,
)
# DHL and FedEx: the rest of the line after `REF:`. _field_value takes off what is not the reference.
# The field starts its line or follows a phone number: "Tax Ref:" is another field.
FIELD_REF_RE = re.compile(
    rf"(?:^|[\d)]){_SPACE}REF(?:{_SPACE}CODE)?{_SPACE}:([^\n]*)", re.IGNORECASE | re.MULTILINE
)
# What may share the line: the next field, then a phone number with its area code in brackets.
_NEXT_FIELD_RE = re.compile(r"(?:^|\s)[A-Za-z]+:.*")
_BRACKET_PHONE_RE = re.compile(r"\(\d{2,4}\)[\s\d.-]{5,}$")
_PHONE_RE = re.compile(r"\d{3}[-.]\d{3}[-.]\d{4}")
# What says a page is a FedEx or DHL label, so a "Ref:" on an invoice or a packing slip is not stamped.
# A courier's name is not enough. FedEx prints at least two of its field names; DHL Express prints a (J)JD
# piece number, or its product name beside the word WAYBILL.
_FEDEX_MARKS = tuple(re.compile(mark, re.IGNORECASE) for mark in (r"TRK#", r"ORIGIN ID:", r"ACTWGT:"))
_DHL_PIECE_RE = re.compile(r"\(J\)\s*J?JD", re.IGNORECASE)
_DHL_PRODUCT_RE = re.compile(r"EXPRESS (?:WORLDWIDE|DOMESTIC|EASY|9:00|10:30|12:00)|ECONOMY SELECT", re.IGNORECASE)
_WAYBILL_WORD_RE = re.compile(r"WAYBILL", re.IGNORECASE)
_INVOICE_RE = re.compile(r"INVOICE|PACKING (?:LIST|SLIP)", re.IGNORECASE)
PARCEL_RE = re.compile(r"^(\d+ - \d{3} \d \d{3} \d{3} \d{3} \d - [\d ]+?)\s*$", re.MULTILINE)
WAYBILL_RE = re.compile(r"([0-9]+)\s*от\s*([0-9]+)\s*на\s*([0-9](?: ?[0-9]){10})(?![0-9])")

def normalise_ref(raw: str) -> str:
    """"123" reads as the order "#123". A reference that starts with a letter is printed as it is."""
    return "#" + raw if raw[0].isdigit() else raw


def _field_value(rest: str) -> str:
    return _BRACKET_PHONE_RE.sub("", _NEXT_FIELD_RE.sub("", rest.strip()).strip()).strip()


def _is_courier_label(text: str) -> bool:
    if sum(bool(mark.search(text)) for mark in _FEDEX_MARKS) >= 2 or _DHL_PIECE_RE.search(text):
        return True
    return bool(_DHL_PRODUCT_RE.search(text) and _WAYBILL_WORD_RE.search(text) and not _INVOICE_RE.search(text))


def _is_reference(value: str) -> bool:
    """A digit is required: a word alone is a label's own text, not an order."""
    if not re.fullmatch(_TOKEN, value) or _PHONE_RE.fullmatch(value):
        return False
    return any(c.isdigit() for c in value)


def find_reference(text: str) -> str | None:
    """The label's reference, or None when there is none or it is unclear."""
    speedy = REF_RE.search(text)
    if speedy:
        found = {speedy.group(1) or speedy.group(2)}
    elif _is_courier_label(text):
        found = {value for value in map(_field_value, FIELD_REF_RE.findall(text)) if value}
        # One REF: that can't be read makes the whole label unclear.
        if not all(_is_reference(value) for value in found):
            return None
    else:
        return None
    refs = {normalise_ref(value) for value in found if _is_reference(value)}
    return refs.pop() if len(refs) == 1 else None


def process_speedy_labels(
    pdf_paths: list[str],
    output_dir: str,
    progress_callback=None,
) -> dict:
    """Squeeze each label that has a reference and add the REF strip, in pick order. Spec §4.3, §4.4."""
    started = perf_counter()
    sources = []
    for p in pdf_paths:
        try:
            sources.append((Path(p).name, list(PdfReader(BytesIO(Path(p).read_bytes())).pages)))
        except Exception as e:  # any unreadable file aborts the run before anything is written
            raise InvalidPDFError(f"Cannot read {Path(p).name}: {e}") from e

    total = sum(len(pages) for _, pages in sources)
    strip = STRIP_MM * MM
    ref_pages: dict[int, str] = {}
    too_long: set[str] = set()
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
                    logger.warning(f"Duplicate parcel skipped: {name} page {page_no}")
                    continue
                seen_parcels.add(parcel.group(1))

            ref = find_reference(text)
            if ref is None:
                writer.add_page(page)
                no_ref.append((name, page_no))
                logger.warning(f"Label page without a clear reference copied unchanged: {name} page {page_no}")
                continue

            if page.rotation:  # FedEx pages can be rotated; pypdf only turns a page that is in a writer
                page = PdfWriter().add_page(page)
                page.transfer_rotation_to_content()
            box = page.trimbox
            x0, y0, w, h = float(box.left), float(box.bottom), float(box.width), float(box.height)
            squeeze = Transformation().translate(-x0, -y0).scale(1, (h - strip) / h).translate(0, strip)
            out_page = writer.add_blank_page(w, h)
            out_page.merge_transformed_page(page, squeeze)
            out_page.merge_page(PdfReader(create_reference_overlay(ref, w, h)).pages[0])
            if reference_fits(ref, w):
                ref_pages[len(writer.pages) - 1] = ref
            else:
                too_long.add(ref)  # text only, so there is nothing to read back
            stamped += 1

            waybill = WAYBILL_RE.search(text)
            if waybill:
                shipments.setdefault((ref, waybill.group(3).replace(" ", "")), int(waybill.group(2)))

    made = BytesIO()
    writer.write(made)
    failed = check_strips(made.getvalue(), ref_pages, total, progress_callback)

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if progress_callback:
        progress_callback(total, total, SAVING)
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
    out_path = write_new_pdf(out_dir / f"courier_{stamp}_processed.pdf", made.getvalue())

    return {
        "mode": "speedy",
        "output_file": str(out_path),
        "pages_in": total,
        "pages_processed": len(writer.pages),
        "stamped": stamped,
        "no_ref": no_ref,
        "duplicates": duplicates,
        "shipments": [(ref, waybill, parcels) for (ref, waybill), parcels in shipments.items()],
        "unreadable": sorted({ref_pages[i] for i in failed or []}),
        "unchecked": failed is None,
        "too_long": sorted(too_long),
        "processing_time": perf_counter() - started,
    }
