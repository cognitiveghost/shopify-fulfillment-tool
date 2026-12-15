"""
PDF Processor for Reference Labels.

Processes courier label PDFs by:
1. Reading PDF and CSV mapping
2. Matching pages to reference numbers
3. Adding reference overlays
4. Sorting pages by reference number
5. Saving processed PDF
"""

import csv
import logging
import re
import time
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from io import BytesIO
from pathlib import Path

import pikepdf
from pypdf import PdfReader
from reportlab.graphics.barcode import code128
from reportlab.pdfgen import canvas

from shopify_tool.label_printing import PRINT_DPI

logger = logging.getLogger(__name__)

_CONTENT_SCALE = 0.88

# Code-128 module (narrowest bar) width, sized in whole dots at the raw-ZPL
# print resolution rather than a bare point value. The previous 0.8pt
# landed at 0.8 * 203/72 = 2.26 dots -- a fractional dot count where
# adjacent bars round inconsistently during rasterization and thermal dot
# gain, blurring the barcode into a near-solid block. 4 whole dots gives
# each bar a clean, consistent edge.
_BARCODE_MODULE_DOTS = 4
_BARCODE_BAR_WIDTH = _BARCODE_MODULE_DOTS * 72 / PRINT_DPI


# Custom Exceptions
class PDFProcessorError(Exception):
    """Base exception for PDF processor."""


class InvalidPDFError(PDFProcessorError):
    """Invalid or corrupted PDF file."""


class InvalidCSVError(PDFProcessorError):
    """Invalid CSV mapping file."""


class MappingError(PDFProcessorError):
    """Error matching pages to references."""


class ProcessingCancelled(PDFProcessorError):
    """Raised by a progress callback to stop a run before it saves."""


# What a progress callback is told, as callback(done, total, label): each page
# read, each page stamped, then one SAVING call. Nothing is written before
# SAVING and nothing is called after it, so a callback that raises
# ProcessingCancelled leaves no file (phase 5 spec section 7.1).
READING, STAMPING, SAVING = "Reading labels", "Stamping labels", "Saving"


def pdf_page_count(pdf_path) -> int:
    """How many pages a PDF has.

    Raises:
        InvalidPDFError: If it cannot be opened, or has no pages
    """
    try:
        with pikepdf.open(pdf_path) as pdf:
            pages = len(pdf.pages)
    except Exception as e:
        raise InvalidPDFError(f"Cannot read PDF: {e}") from e
    if pages == 0:
        raise InvalidPDFError("PDF file has no pages")
    return pages


def process_reference_labels(
    pdf_path: str,
    csv_path: str,
    output_dir: str,
    progress_callback: Callable[[int, int, str], None] | None = None
) -> dict:
    """
    Process PDF with reference labels.

    Args:
        pdf_path: Path to input PDF
        csv_path: Path to CSV mapping file
        output_dir: Output directory for processed PDF
        progress_callback: Optional callback(done, total, label), called per
            page with one of READING, STAMPING or SAVING as the label. It may
            raise ProcessingCancelled to stop the run: nothing is written
            before SAVING.

    Returns:
        dict: {
            'output_file': str,
            'pages_processed': int,
            'matched': int,
            'unmatched': int,
            'duplicate_refs': list,
            'missing_refs': list,
            'name_matched': int,
            'barcode_matched': int,
            'shipments': list[tuple[str, str]],  # (ref, tracking) for stamped refs only
            'processing_time': float
        }

    Raises:
        InvalidPDFError: If PDF is invalid or cannot be read
        InvalidCSVError: If CSV is invalid or has wrong format
        ProcessingCancelled: When progress_callback raised it
        PDFProcessorError: For other processing errors
    """
    start_time = time.time()

    logger.info(f"Starting PDF processing: {pdf_path}")

    src = None
    try:
        # Step 1: Load and validate PDF
        try:
            src = pikepdf.open(pdf_path)
            total_pages = len(src.pages)

            if total_pages == 0:
                raise InvalidPDFError("PDF file has no pages")

            logger.info(f"PDF loaded: {total_pages} pages")

        except Exception as e:
            raise InvalidPDFError(f"Cannot read PDF: {e}")

        # Step 2: Load and validate CSV mapping
        try:
            mapping = load_csv_mapping(csv_path)

            if not mapping:
                raise InvalidCSVError("CSV file is empty or has no valid mappings")

            logger.info(f"CSV loaded: {len(mapping['by_postone'])} mappings")

        except PDFProcessorError:
            raise
        except Exception as e:
            raise InvalidCSVError(f"Cannot read CSV: {e}")

        # Step 3: Read every page's text (the slow half), then match references
        page_data_list = []

        page_texts = _page_texts(pdf_path, total_pages, progress_callback)

        for i, page in enumerate(src.pages):
            # Match reference
            ref_data = match_reference(page_texts[i], mapping)

            if ref_data:
                logger.debug(f"Page {i+1} matched: {ref_data['ref']}")
            else:
                logger.debug(f"Page {i+1} not matched")

            # Store page data
            page_data_list.append({
                'page': page,
                'ref': ref_data['ref'] if ref_data else None,
                'original_order': i,
                'verified': ref_data['verified'] if ref_data else False,
                'method': ref_data['method'] if ref_data else None,
                'customs': is_customs_page(page_texts[i]),
            })

        _barcode_pass(pdf_path, page_data_list, mapping)

        # Step 4: Sort pages by reference number
        sorted_pages = sort_pages_by_reference(page_data_list)

        # Step 5: Add reference overlays
        out = pikepdf.new()

        stamped_refs = []
        label_refs = []  # stamped refs on non-customs pages: only these can be duplicates
        name_matched = 0
        barcode_matched = 0
        for done, page_data in enumerate(sorted_pages, start=1):
            page, ref = page_data['page'], page_data['ref']
            stamped = False
            if ref:
                try:
                    _stamp_reference(out, page, ref)
                    stamped_refs.append(ref)
                    if not page_data['customs']:
                        label_refs.append(ref)
                    name_matched += page_data['method'] == 'name'
                    barcode_matched += page_data['method'] == 'barcode'
                    stamped = True
                except Exception:
                    logger.exception(f"Failed to add overlay for ref {ref}; page kept unstamped")
            if not stamped:
                out.pages.append(page)
            if progress_callback:
                progress_callback(done, total_pages, STAMPING)

        # "matched" is pages actually stamped, not pages a REF was found for
        matched = len(stamped_refs)
        unmatched = total_pages - matched
        label_counts = Counter(label_refs)
        duplicate_refs = sorted((r for r, n in label_counts.items() if n > 1), key=reference_sort_key)
        missing_refs = sorted(mapping['refs'] - set(stamped_refs), key=reference_sort_key)
        stamped = set(stamped_refs)
        shipments = [
            (ref, t)
            for ref in sorted((r for r in mapping['by_ref'] if r in stamped), key=reference_sort_key)
            for t in mapping['by_ref'][ref]
        ]
        logger.info(f"Matching complete: {matched} matched, {unmatched} unmatched")

        # Step 6: Save output PDF. The last call a callback gets: a run that
        # has begun saving always finishes.
        if progress_callback:
            progress_callback(total_pages, total_pages, SAVING)

        output_file = Path(output_dir) / generate_output_filename()

        out.save(output_file)

        processing_time = time.time() - start_time

        logger.info(
            f"PDF processing complete: {output_file} "
            f"({processing_time:.1f}s)"
        )

        return {
            'output_file': str(output_file),
            'pages_processed': total_pages,
            'matched': matched,
            'unmatched': unmatched,
            'duplicate_refs': duplicate_refs,
            'missing_refs': missing_refs,
            'name_matched': name_matched,
            'barcode_matched': barcode_matched,
            'shipments': shipments,
            'processing_time': processing_time
        }

    except PDFProcessorError:
        # Re-raise our custom errors
        raise
    except Exception as e:
        # Catch all other errors
        logger.exception("Unexpected error during PDF processing")
        raise PDFProcessorError(f"Unexpected error: {e}")
    finally:
        if src is not None:
            src.close()


def _page_texts(pdf_path: str, total_pages: int, progress_callback=None) -> list[str]:
    """Each page's text, read by pypdf: reference matching was tuned
    against its extraction (spec D4). A file pypdf cannot open still
    processes -- its pages just come out unmatched.

    progress_callback is told (i, total_pages, READING) after each page. It
    is called outside the per-page try, so a ProcessingCancelled it raises
    is not swallowed as an extraction failure."""
    try:
        reader = PdfReader(pdf_path)
    except Exception:
        logger.warning(f"pypdf could not open {pdf_path}; pages will be unmatched", exc_info=True)
        if progress_callback:
            progress_callback(total_pages, total_pages, READING)
        return [""] * total_pages
    texts = []
    for i in range(total_pages):
        try:
            texts.append(reader.pages[i].extract_text() or "")
        except Exception as e:
            logger.warning(f"Failed to extract text from page {i+1}: {e}")
            texts.append("")
        if progress_callback:
            progress_callback(i + 1, total_pages, READING)
    return texts


def _stamp_reference(out: pikepdf.Pdf, page: pikepdf.Page, ref: str) -> None:
    """Append page to out, its content shrunk into the top of a same-size
    page with the reference strip below.

    Courier PDFs set varied /Rotate values; add_overlay bakes the rotation
    in, so the new page takes the courier page's *visual* size and the
    strip always lands on the visual bottom.
    """
    # The TrimBox (CropBox by default), not the MediaBox: add_overlay places
    # the page by its TrimBox, so a 4x6 label cropped on Letter stock sizes
    # from the label, not the sheet.
    box = page.trimbox
    width, height = float(box[2] - box[0]), float(box[3] - box[1])
    rotate = int(page.obj.get("/Rotate", 0)) % 360
    if rotate:
        # Couriers write -90 as often as 270; add_overlay only honours
        # 90/180/270 and treats anything else as upright.
        page.obj.Rotate = rotate
    if rotate % 180:
        width, height = height, width

    # Keep the strip's Pdf referenced until add_overlay returns: a
    # temporary raises "getFormXObjectForPage called with a direct object".
    strip = pikepdf.open(create_reference_overlay(ref, width, height))
    out.add_blank_page(page_size=(width, height))
    stamped = out.pages[-1]
    try:
        stamped.add_overlay(
            page,
            pikepdf.Rectangle(
                width * (1 - _CONTENT_SCALE) / 2,
                height * (1 - _CONTENT_SCALE),
                width * (1 + _CONTENT_SCALE) / 2,
                height,
            ),
        )
        stamped.add_overlay(strip.pages[0], pikepdf.Rectangle(0, 0, width, height))
    except Exception:
        del out.pages[-1]
        raise


def load_csv_mapping(csv_path: str) -> dict:
    """
    Load CSV mapping file.

    CSV Format (from Shipments-Green Delivery):
    Column 0: PostOne ID (R/P + 10 digits)
    Column 1: Tracking Number
    Column 2: Reference Number
    Column 6: Client Name

    Args:
        csv_path: Path to CSV file

    Returns:
        Dict with five mappings and the row count:
        {
            'by_postone': {postone_id: {ref, name}},
            'by_tracking': {tracking: {ref, name}},
            'by_name': {normalized_name: [{ref, name}, ...]},  # distinct packs
            'by_ref': {ref: [tracking, ...]},  # non-empty tracking only, CSV order
            'refs': {every non-empty REF in the CSV},
            'rows': int  # usable rows
        }

    Raises:
        InvalidCSVError: If CSV cannot be read or is invalid
    """
    logger.debug(f"Loading CSV mapping: {csv_path}")

    # Read raw bytes once to avoid repeated network/disk I/O per encoding attempt
    try:
        raw_bytes = Path(csv_path).read_bytes()
    except OSError as e:
        raise InvalidCSVError(f"Could not read CSV file: {e}")

    encodings = ['utf-8-sig', 'utf-8', 'cp1251', 'latin-1']

    for encoding in encodings:
        # Fresh per attempt: a failed encoding can leave partial rows behind
        mappings = {
            'by_postone': {},
            'by_tracking': {},
            'by_name': {},
            'by_ref': {},
            'refs': set(),
        }
        try:
            text = raw_bytes.decode(encoding)
            reader = csv.reader(text.splitlines())
            header = next(reader, None)

            if not header:
                continue

            row_count = 0
            for row in reader:
                if len(row) < 7:
                    continue

                p_number = row[0].strip()
                tracking = row[1].strip()
                ref_num = row[2].strip()
                client_name = row[6].strip()

                data_pack = {'ref': ref_num, 'name': client_name}

                if p_number:
                    mappings['by_postone'][p_number] = data_pack
                if tracking:
                    mappings['by_tracking'][tracking] = data_pack
                if ref_num:
                    mappings['refs'].add(ref_num)
                if ref_num and tracking:
                    mappings['by_ref'].setdefault(ref_num, []).append(tracking)
                if client_name:
                    packs = mappings['by_name'].setdefault(normalize_text(client_name), [])
                    if all(p['ref'] != ref_num for p in packs):
                        packs.append(data_pack)

                row_count += 1

            if row_count > 0:
                logger.info(f"CSV loaded with encoding {encoding}: {row_count} rows")
                mappings['rows'] = row_count
                return mappings

        except UnicodeDecodeError:
            continue
        except Exception as e:
            logger.warning(f"Failed to parse CSV with encoding {encoding}: {e}")
            continue

    raise InvalidCSVError("Could not read CSV file with any supported encoding")


def normalize_text(text: str) -> str:
    """
    Normalize text for comparison (remove extra spaces, lowercase).

    Args:
        text: Input text

    Returns:
        str: Normalized text
    """
    if not text:
        return ""
    return re.sub(r'\s+', ' ', str(text)).strip().lower()


def _has_tracking(tracking: str, text: str, compact: str) -> bool:
    """
    True when tracking (8+ chars) stands alone as a token in text, ignoring
    whitespace inside it. compact is text upper-cased with whitespace removed,
    a cheap prefilter computed once per text.
    """
    if len(tracking) < 8 or tracking.upper() not in compact:
        return False
    pattern = (r"(?<![A-Z0-9])" + r"\s*".join(map(re.escape, tracking.upper()))
               + r"(?![A-Z0-9])")
    return re.search(pattern, text, re.IGNORECASE) is not None


def match_reference(page_text: str, mapping: dict) -> dict | None:
    """
    Match page text to reference using 3-step verification:
    1. PostOne ID (R/P + 10 digits)
    2. Tracking number
    3. Client name (fallback)

    Args:
        page_text: Extracted text from PDF page
        mapping: Mapping dictionary from load_csv_mapping()

    Returns:
        Dict with {'ref': str, 'verified': bool} or None if no match
    """
    # Step 1: Try PostOne ID
    postone_id = extract_postone_number(page_text)
    if postone_id and postone_id in mapping['by_postone']:
        data = mapping['by_postone'][postone_id]
        is_verified = check_name_presence(data['name'], page_text)

        logger.debug(
            f"Matched by PostOne ID: {postone_id} → {data['ref']} "
            f"(verified: {is_verified})"
        )

        return {
            'ref': data['ref'],
            'verified': is_verified,
            'method': 'postone'
        }

    # Step 2: Tracking number. Whitespace in the page is ignored, and the number
    # must stand alone as a token, so one printed inside a longer number never
    # matches. Short tracking values (under 8 chars) are too weak to trust.
    compact = re.sub(r"\s+", "", page_text).upper()
    refs = {}
    for tracking, data in mapping['by_tracking'].items():
        if _has_tracking(tracking, page_text, compact):
            refs.setdefault(data['ref'], (tracking, data))
    if len(refs) == 1:
        ref, (tracking, data) = next(iter(refs.items()))
        is_verified = check_name_presence(data['name'], page_text)

        logger.debug(
            f"Matched by Tracking: {tracking} → {ref} "
            f"(verified: {is_verified})"
        )

        return {
            'ref': ref,
            'verified': is_verified,
            'method': 'tracking'
        }
    if refs:
        logger.info(f"Tracking match ambiguous across {len(refs)} REFs, trying name")

    # Step 3: Name fallback. Only whole-word matches count, a name inside a
    # longer matching name gives way to it, and the page matches only if one
    # name is left and it carries one REF. Anything else would guess
    # between customers (AUDIT-04-7).
    page_text_norm = normalize_text(page_text)
    found = [
        name for name in mapping['by_name']
        if len(name) > 5 and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", page_text_norm)
    ]
    found = [n for n in found if not any(n != o and n in o for o in found)]
    if len(found) == 1 and len(mapping['by_name'][found[0]]) == 1:
        data = mapping['by_name'][found[0]][0]
        logger.debug(f"Matched by Name: {found[0]} → {data['ref']} (unverified)")
        return {'ref': data['ref'], 'verified': False, 'method': 'name'}
    if found:
        logger.info(f"Name fallback refused, ambiguous: {found}")
    return None


def match_barcodes(values: list[str], mapping: dict) -> dict | None:
    """
    Match decoded barcode texts to a REF. A value equal to a PostOne key gives
    its REF; a tracking key (8+ chars) standing alone as a token inside a value
    gives its REF (Packeta's "40858732093-14008" carries "40858732093").
    One REF across all hits matches, anything else does not.
    """
    refs = set()
    for value in values:
        if value in mapping['by_postone']:
            refs.add(mapping['by_postone'][value]['ref'])
        compact = re.sub(r"\s+", "", value).upper()
        for tracking, data in mapping['by_tracking'].items():
            if _has_tracking(tracking, value, compact):
                refs.add(data['ref'])
    if len(refs) == 1:
        return {'ref': refs.pop(), 'verified': False, 'method': 'barcode'}
    return None


def _barcode_values(pdf_path: str, indices: list[int]) -> dict[int, list[str]]:
    """
    Decoded barcode texts per page index. Empty when zxing-cpp or pdfium cannot
    load: those pages then stay unmatched, as before the fallback existed.
    """
    try:
        import pypdfium2 as pdfium
        import zxingcpp
        doc = pdfium.PdfDocument(pdf_path)
    except Exception:
        logger.warning(f"Barcode fallback unavailable for {pdf_path}", exc_info=True)
        return {}
    values = {}
    try:
        for i in indices:
            try:
                image = doc[i].render(scale=300 / 72, grayscale=True).to_numpy()
                values[i] = [r.text for r in zxingcpp.read_barcodes(image)]
            except Exception as e:
                logger.warning(f"Barcode read failed on page {i+1}: {e}")
    finally:
        doc.close()
    return values


def _barcode_pass(pdf_path: str, page_data_list: list, mapping: dict) -> None:
    """Match the pages text could not match by their barcodes."""
    # ponytail: no progress phase for the barcode pass; add one if all-image PDFs make Cancel feel stuck.
    unmatched = [p for p in page_data_list if p['ref'] is None]
    if not unmatched:
        return
    values = _barcode_values(pdf_path, [p['original_order'] for p in unmatched])
    for p in unmatched:
        found = match_barcodes(values.get(p['original_order'], []), mapping)
        if found:
            p.update(ref=found['ref'], verified=found['verified'], method=found['method'])


def extract_postone_number(text: str) -> str | None:
    """
    Extract PostOne number (R or P + 10 digits) from text.

    Args:
        text: Input text

    Returns:
        str: PostOne number or None
    """
    try:
        match = re.search(r'[RP]\d{10}', text)
        if match:
            return match.group(0)
        # Rotated label text (InPost) can extract as "P\n8732810087".
        match = re.search(r'([RP])\s+(\d{10})', text)
        return match.group(1) + match.group(2) if match else None
    except Exception:
        return None


def is_customs_page(text: str) -> bool:
    """A CN23 customs declaration: it repeats its parcel's REF, so it is not a duplicate label."""
    return "customs declaration" in text.lower() and extract_postone_number(text) is None


def check_name_presence(name: str, page_text: str) -> bool:
    """
    Check if parts of the name exist in the page text.

    Args:
        name: Full name to check
        page_text: Page text to search

    Returns:
        bool: True if significant part of name is found
    """
    if not name or not page_text:
        return False

    page_text_norm = normalize_text(page_text)

    # Split name into words (filter out short words)
    parts = [p.lower() for p in name.split() if len(p) > 2]

    if not parts:
        return False

    # Check if majority of name parts are in text
    matches = sum(1 for part in parts if part in page_text_norm)

    return matches >= (len(parts) / 2)


def reference_sort_key(ref) -> tuple:
    """Numeric-shaped REFs ("#107", "42") by value, then every other REF
    alphabetically. A tracking-shaped REF has digits inside it, but they
    are not its number (AUDIT-04-11)."""
    ref = str(ref)
    m = re.fullmatch(r"#?(\d+)", ref)
    return (0, int(m.group(1)), ref) if m else (1, 0, ref)


def _ref_list(refs, cap=5):
    shown = ", ".join(refs[:cap])
    return shown + (f" (+{len(refs) - cap} more)" if len(refs) > cap else "")


def reference_run_warning(result) -> str | None:
    """The inline warning for a run that needs checking before printing,
    or None. Duplicate and missing REFs both mean a parcel may get the
    wrong label or none (AUDIT-04-8)."""
    parts = []
    if result.get("duplicate_refs"):
        parts.append(f"REF {_ref_list(result['duplicate_refs'])} is on more than one page")
    if result.get("missing_refs"):
        parts.append(f"no page for REF {_ref_list(result['missing_refs'])}")
    return f"Check before printing: {'; '.join(parts)}." if parts else None


def sort_pages_by_reference(page_data_list: list) -> list:
    """
    Sort pages by reference number (numerical order).

    Args:
        page_data_list: List of page data dicts

    Returns:
        list: Sorted page data list (matched first, then unmatched)
    """
    # Separate matched and unmatched pages
    matched_pages = [p for p in page_data_list if p['ref'] is not None]
    unmatched_pages = [p for p in page_data_list if p['ref'] is None]

    # Sort matched pages by reference number
    matched_pages.sort(key=lambda p: (*reference_sort_key(p['ref']), p['original_order']))

    logger.debug(
        f"Sorted {len(matched_pages)} matched pages, "
        f"{len(unmatched_pages)} unmatched pages"
    )

    # Return matched pages first, then unmatched
    return matched_pages + unmatched_pages


def create_reference_overlay(
    reference_number: str,
    page_width: float,
    page_height: float
) -> BytesIO:
    """
    Create PDF overlay with the Reference Number and a horizontal Code-128
    barcode encoding it, centered as one block in the bottom-middle of the
    strip freed up by _stamp_reference()'s content shrink,
    with a separator line marking the strip off from the original content.

    Args:
        reference_number: Reference number to display and encode
        page_width: Page width in points
        page_height: Page height in points

    Returns:
        BytesIO: PDF overlay buffer
    """
    packet = BytesIO()
    can = canvas.Canvas(packet, pagesize=(page_width, page_height))

    strip_height = page_height * (1 - _CONTENT_SCALE)
    margin = 8

    # Separator: marks the boundary between the shrunk courier content above
    # and the added reference strip below, so the two are never mistaken for
    # one continuous original label.
    can.setLineWidth(0.75)
    can.line(margin, strip_height, page_width - margin, strip_height)

    can.setFont("Helvetica-Bold", 10)
    text = f"REF: {reference_number}"
    text_width = can.stringWidth(text, "Helvetica-Bold", 10)

    bar_height = strip_height * 0.6
    barcode = code128.Code128(reference_number, barHeight=bar_height, barWidth=_BARCODE_BAR_WIDTH)

    gap = 12
    block_width = text_width + gap + barcode.width
    block_x = (page_width - block_width) / 2

    text_y = strip_height / 2 - 3
    can.drawString(block_x, text_y, text)
    barcode.drawOn(can, block_x + text_width + gap, (strip_height - bar_height) / 2)

    can.save()
    packet.seek(0)

    return packet


def generate_output_filename() -> str:
    """
    Generate output filename with timestamp.

    Returns:
        str: Filename like "labels_20250115_143022_processed.pdf"
    """
    timestamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
    return f"labels_{timestamp}_processed.pdf"
