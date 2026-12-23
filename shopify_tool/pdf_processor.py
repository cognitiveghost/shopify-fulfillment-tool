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
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from io import BytesIO
from pathlib import Path

import pikepdf
from pypdf import PdfReader
from reportlab.graphics.barcode import code128
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from shared.atomic_write import replace_with_retry
from shared.fonts import FONTS_DIR
from shared.i18n import _, _n
from shopify_tool.label_check import unreadable_pages
from shopify_tool.label_printing import PDFIUM_LOCK, PRINT_DPI

logger = logging.getLogger(__name__)

MM = 72 / 25.4
# The strip added under a courier label: separator, `REF: ref` and its Code128.
STRIP_MM = 16.0
# The reference label stock. A larger courier page is printed shrunk onto it.
REFERENCE_MEDIA_MM = (100.0, 150.0)
_REF_FONT, _REF_SIZE = "Helvetica-Bold", 11
_REF_MARGIN, _REF_GAP = 3 * MM, 4 * MM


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
# Between STAMPING and SAVING: each made label is read back.
CHECKING = "Checking labels"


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
            page with one of READING, STAMPING, CHECKING or SAVING as the label. It may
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
            'unreadable': list,  # refs whose strip barcode did not read back
            'unchecked': bool,  # the read-back check could not run
            'too_long': list,  # refs printed as text only, too long for bars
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
        ref_pages = {}  # output page index -> the ref its strip must read back as
        text_only = set()  # refs too long for bars
        label_refs = []  # stamped refs on non-customs pages: only these can be duplicates
        name_matched = 0
        barcode_matched = 0
        for done, page_data in enumerate(sorted_pages, start=1):
            page, ref = page_data['page'], page_data['ref']
            stamped = False
            if ref:
                try:
                    has_bars = _stamp_reference(out, page, ref)
                    stamped_refs.append(ref)
                    if has_bars:
                        ref_pages[len(out.pages) - 1] = ref
                    else:
                        text_only.add(ref)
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

        # Step 6: Read every stamped label back.
        made = BytesIO()
        out.save(made)
        failed = check_strips(made.getvalue(), ref_pages, total_pages, progress_callback)

        # Step 7: Save output PDF. The last call a callback gets: a run that
        # has begun saving always finishes.
        if progress_callback:
            progress_callback(total_pages, total_pages, SAVING)

        output_file = write_new_pdf(Path(output_dir) / generate_output_filename(), made.getvalue())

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
            'unreadable': sorted({ref_pages[i] for i in failed or []}, key=reference_sort_key),
            'unchecked': failed is None,
            'too_long': sorted(text_only, key=reference_sort_key),
            'processing_time': processing_time
        }

    except (PDFProcessorError, OSError):
        # OSError: the folder can't be written, which the caller words itself.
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


def check_strips(pdf: bytes, ref_pages: dict[int, str], total: int, progress_callback=None):
    """Read back each stamped strip. See label_check.unreadable_pages."""
    progress = (lambda done, count: progress_callback(done, count, CHECKING)) if progress_callback else None
    return unreadable_pages(
        pdf, ref_pages, strip_pt=STRIP_MM * MM, media_mm=REFERENCE_MEDIA_MM, progress=progress
    )


def write_pdf(path: Path, data: bytes) -> None:
    """Writes beside the target and swaps in, so a dropped share leaves no half file."""
    # Its own temp name: two PCs may be writing the same file.
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_bytes(data)
        replace_with_retry(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_new_pdf(path: Path, data: bytes) -> Path:
    """write_pdf under the first free name from path on (name, name_2, ...),
    so no run replaces an earlier one, its own or another PC's."""
    free, n = path, 2
    while True:
        try:
            free.open("xb").close()  # claims the name
            break
        except FileExistsError:
            free, n = path.with_name(f"{path.stem}_{n}{path.suffix}"), n + 1
    try:
        write_pdf(free, data)
    except BaseException:
        free.unlink(missing_ok=True)
        raise
    return free


def _stamp_reference(out: pikepdf.Pdf, page: pikepdf.Page, ref: str) -> bool:
    """Append page to out, its content squeezed up to leave the reference strip
    below it. Only the height shrinks, so barcodes across the label keep their
    bar widths.

    Returns False when ref is too long for bars and only its text was printed.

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
        stamped.add_overlay(page, pikepdf.Rectangle(0, 0, width, height))
        lift = STRIP_MM * MM
        squeeze = f"q 1 0 0 {(height - lift) / height:.6f} 0 {lift:.4f} cm".encode()
        stamped.contents_add(pikepdf.Stream(out, squeeze), prepend=True)
        stamped.contents_add(pikepdf.Stream(out, b"Q"))
        stamped.add_overlay(strip.pages[0], pikepdf.Rectangle(0, 0, width, height))
    except Exception:
        del out.pages[-1]
        raise
    return reference_fits(ref, width)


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
        # A page naming only PostOne IDs the CSV lacks is not this row's parcel,
        # whoever it is addressed to.
        ids = _standalone_postone_ids(page_text)
        if (ids and not ids & mapping['by_postone'].keys()
                and any(p['ref'] == data['ref'] for p in mapping['by_postone'].values())):
            logger.info(f"Name fallback refused: page ID {', '.join(sorted(ids))} is not in the CSV")
            return None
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
        with PDFIUM_LOCK:
            doc = pdfium.PdfDocument(pdf_path)
    except Exception:
        logger.warning(f"Barcode fallback unavailable for {pdf_path}", exc_info=True)
        return {}
    values = {}
    try:
        for i in indices:
            try:
                with PDFIUM_LOCK:
                    page = doc[i]
                    bitmap = page.render(scale=300 / 72, grayscale=True)
                    image = bitmap.to_numpy().copy()
                    bitmap.close()
                    page.close()
                values[i] = [r.text for r in zxingcpp.read_barcodes(image)]
            except Exception as e:
                logger.warning(f"Barcode read failed on page {i+1}: {e}")
    finally:
        with PDFIUM_LOCK:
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


# Not a phone number ("P 0888123456"), and not the start of a longer code ("R1234567890BG").
_POSTONE_ID_RE = re.compile(r"(?<![A-Z0-9])([RP])(?:(\d{10})|\s+([1-9]\d{9}))(?![A-Z0-9])")


def _standalone_postone_ids(text: str) -> set[str]:
    return {m[1] + (m[2] or m[3]) for m in _POSTONE_ID_RE.finditer(text)}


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
    return shown + (_(" and {more} more", more=len(refs) - cap) if len(refs) > cap else "")


def check_warning(result) -> list[str]:
    """What the read-back check found, one sentence each."""
    parts = []
    if result.get("too_long"):
        parts.append(_n(
            "REF {refs} is too long for a barcode: only the text is printed.",
            "REFs {refs} are too long for a barcode: only the text is printed.",
            len(result["too_long"]), refs=_ref_list(result["too_long"]),
        ))
    if result.get("unreadable"):
        parts.append(_(
            "The barcode for REF {refs} doesn't read back. Check those labels before printing.",
            refs=_ref_list(result["unreadable"]),
        ))
    if result.get("unchecked"):
        parts.append(_("The labels couldn't be checked by reading them back. Details are in Logs."))
    return parts


def reference_run_warning(result) -> str | None:
    """The inline warning for a run that needs checking before printing,
    or None. Duplicate and missing REFs both mean a parcel may get the
    wrong label or none (AUDIT-04-8)."""
    parts = []
    if result.get("duplicate_refs"):
        parts.append(_("REF {refs} is on more than one page", refs=_ref_list(result["duplicate_refs"])))
    if result.get("missing_refs"):
        parts.append(_("no page for REF {refs}", refs=_ref_list(result["missing_refs"])))
    found = [_("Check before printing: {what}.", what="; ".join(parts))] if parts else []
    return " ".join(found + check_warning(result)) or None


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


def _modules(ref: str) -> float:
    return code128.Code128(ref, barWidth=1, quiet=False).width


def module_dots(modules: float, avail: float) -> int:
    """Whole printer dots per Code128 module that fit in avail points, at most 4.
    Under 2 the bars do not print reliably."""
    return min(4, int(avail / (modules * 72 / PRINT_DPI)))


def _strip_dots(ref: str, page_width: float) -> tuple[int, bool]:
    """(printer dots per bar module, text above the bars) for a strip of this
    width. Under 2 dots there is no room for bars at all."""
    modules = _modules(ref)
    avail = page_width - 2 * _REF_MARGIN
    text_w = stringWidth(f"REF: {ref}", _REF_FONT, _REF_SIZE)
    # 20 modules of quiet zone, 10 each side of the bars.
    dots = module_dots(modules + 20, avail - text_w - _REF_GAP)
    if dots >= 2:
        return dots, False
    # The margins are the quiet zone here.
    return module_dots(modules, avail), True


def reference_fits(ref: str, page_width: float) -> bool:
    """Whether a strip of this width has room for the reference's bars."""
    return _strip_dots(ref, page_width)[0] >= 2


def _text_only_overlay(text: str, page_width: float, page_height: float) -> BytesIO:
    """The strip for a reference Code-128 can't carry (Cyrillic): the text alone.

    Helvetica has no Cyrillic and printed black boxes, so this one uses Inter.
    """
    if "Inter-Bold" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("Inter-Bold", str(FONTS_DIR / "Inter-Bold.ttf")))
    strip = STRIP_MM * MM
    size = min(_REF_SIZE, _REF_SIZE * (page_width - 2 * _REF_MARGIN) / stringWidth(text, "Inter-Bold", _REF_SIZE))
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=(page_width, page_height))
    c.setLineWidth(0.8)
    c.line(4, strip - 1.5, page_width - 4, strip - 1.5)
    c.setFont("Inter-Bold", size)
    c.drawCentredString(page_width / 2, (strip - 1.5) / 2 - size * 0.35, text)
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def create_reference_overlay(reference_number: str, page_width: float, page_height: float) -> BytesIO:
    """One-page PDF of the label size with only the bottom strip drawn.

    `REF: ref` and its barcode sit side by side. A reference too long for that
    puts the text above bars of the full width. One too long even then is
    written as text only, and the read-back check reports it.
    """
    strip = STRIP_MM * MM
    if not reference_number.isascii():
        return _text_only_overlay(f"REF: {reference_number}", page_width, page_height)
    dot = 72 / PRINT_DPI
    text = f"REF: {reference_number}"
    text_w = stringWidth(text, _REF_FONT, _REF_SIZE)
    modules = _modules(reference_number)
    avail = page_width - 2 * _REF_MARGIN
    dots, stacked = _strip_dots(reference_number, page_width)
    sep_y = strip - 1.5
    bar_bottom = 2 * MM
    bar_h = sep_y - 2.5 * MM - bar_bottom

    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=(page_width, page_height))
    c.setLineWidth(0.8)
    c.line(4, sep_y, page_width - 4, sep_y)

    if not stacked:
        bar_w = modules * dots * dot
        x = (page_width - (text_w + _REF_GAP + bar_w)) / 2
        c.setFont(_REF_FONT, _REF_SIZE)
        c.drawString(x, bar_bottom + bar_h / 2 - _REF_SIZE * 0.35, text)
        bar_x = x + text_w + _REF_GAP
    else:
        size = min(_REF_SIZE, _REF_SIZE * avail / text_w)
        c.setFont(_REF_FONT, size)
        c.drawString((page_width - text_w * size / _REF_SIZE) / 2, sep_y - 1.5 * MM - size * 0.75, text)
        bar_h = sep_y - 2.5 * MM - size - bar_bottom
        bar_x = (page_width - modules * dots * dot) / 2
    if dots >= 2:
        code128.Code128(reference_number, barWidth=dots * dot, barHeight=bar_h, quiet=False).drawOn(
            c, bar_x, bar_bottom
        )
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_output_filename() -> str:
    """
    Generate output filename with timestamp.

    Returns:
        str: Filename like "labels_20250115_143022_processed.pdf"
    """
    timestamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
    return f"labels_{timestamp}_processed.pdf"
