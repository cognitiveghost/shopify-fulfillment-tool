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

from shopify_tool.pdf_processor import (
    MM,
    SAVING,
    STAMPING,
    STRIP_MM,
    InvalidPDFError,
    check_strips,
    create_reference_overlay,
    write_pdf,
)

logger = logging.getLogger(__name__)

REF_RE = re.compile(r"реф\s*1\s*:\s*(#?[0-9]+)", re.IGNORECASE)
PARCEL_RE = re.compile(r"^(\d+ - \d{3} \d \d{3} \d{3} \d{3} \d - [\d ]+?)\s*$", re.MULTILINE)
WAYBILL_RE = re.compile(r"([0-9]+)\s*от\s*([0-9]+)\s*на\s*([0-9](?: ?[0-9]){10})(?![0-9])")

def normalise_ref(raw: str) -> str:
    return raw if raw.startswith("#") else "#" + raw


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
    strip = STRIP_MM * MM
    ref_pages: dict[int, str] = {}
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
            out_page.merge_page(PdfReader(create_reference_overlay(ref, w, h)).pages[0])
            ref_pages[len(writer.pages) - 1] = ref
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
    out_path = _next_output_path(out_dir)
    write_pdf(out_path, made.getvalue())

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
        "processing_time": perf_counter() - started,
    }
