# Speedy labels in the Reference tool — design

**Task:** dr-60, "Add Speedy labels to the Reference tool (read реф1 from PDF)". Runner question 107.
**Reference implementation:** `docs/reference/speedy_ref_barcode.py`, the owner's standalone script, copied verbatim
(excluded from ruff). This design ports its behaviour into the app. Where they differ, this document wins and says
why.
**Size:** bounded. One new backend module and a mode in an existing tool. No `shared/` change, no new dependency.

## 1. Intent

Speedy's own label PDFs already print the order reference in their text: `реф1: #110114056`. The warehouse needs that
REF as a scannable Code128 strip at the bottom of each label, as the PostOne flow gives today, without a mapping
CSV. The original Speedy tracking barcode must still scan, so the label is squeezed **vertically only**. Bar widths
stay exactly as Speedy drew them.

The run also records `(order, tracking)` in the session's `shipments.csv` (ADR 0024), the same way the PostOne run
does.

## 2. Goals, non-goals, anti-goals

Goals:
- A **PostOne / Speedy** toggle on the Reference labels card (owner's answer). Speedy mode needs no CSV and takes
  one or more PDFs, merged into one output in pick order.
- Per Speedy page: read `реф1` from the text layer. Squeeze the page into the top `H − strip` with X at 100%. Draw a
  separator, `REF: #NNN` and a Code128 of the REF in a 16 mm strip, with the module width snapped to whole printer
  dots at `PRINT_DPI` (203).
- Skip a page whose parcel barcode line was already seen in this run (the same label downloaded twice).
- Copy a page with no `реф1` through unchanged and report it.
- Write shipments rows: `order_number` = REF, `courier` = `Speedy`, `tracking` = the waybill, `parcel_count`,
  `weight_kg` = the session's volumetric weight (owner's answer: same as PostOne rows), empty when unknown.
- The output goes through the existing print path (driver or raw ZPL), unchanged.

Non-goals:
- No Speedy API, and no reading of the Speedy barcode image. Text layer only, as the reference script does.
- No reordering. Pages keep input order, as the reference script does. The PostOne mode sorts by REF and still does.
- No user setting for strip height or DPI. They are function arguments with defaults (16 mm, `PRINT_DPI`).
- No `--keep-duplicates` switch. Duplicates are always skipped and reported.
- The PostOne mode does not change behaviour.

Anti-goals (a failure even if it "works"):
- Writing to, or overwriting, any picked source PDF. The output always gets a new name in the session's
  `reference_labels/` folder.
- Scaling the label in X. That changes Speedy's bar widths, and the tracking barcode may stop scanning.
- A Speedy-mode failure in `shipments.csv` failing the label run. The PDF is already saved, the same rule as PostOne.

## 3. Facts the design rests on (verified on real labels)

Checked on a copy of a real 47-page Speedy file from the server snapshot (45 Speedy pages, 2 others). Nothing from
it is in the repo.

- Page 283 × 417 pt (99.8 × 147.1 mm), no /Rotate, all boxes equal and at origin 0. One parcel per page. The page is
  almost fully used (about 3.5 mm margins), so the strip has to be made by squeezing.
- The text layer is clean Unicode Cyrillic. **pypdf** (`page.extract_text()`, already used by `pdf_processor`)
  matches all three patterns below on 45/45 Speedy pages. **PyMuPDF is not needed** (the task allowed it only if
  it worked better).
- Line 1 of each label: `1 от 1 на 6 386 450 567 8`, i.e. parcel N **of** M **on** waybill W. W is 11 digits,
  printed in groups.
- The Code128 parcel barcode decodes to 28 digits, printed as text:
  `1 - 000 6 386 450 567 8 - 002 000 401 09 1 9`. It is unique per parcel and contains W.
- `реф1: #` + 9 digits, with `реф2: <product>` on the same line.
- The two non-Speedy pages have a 28-digit line but no `реф1` and no waybill line.

## 4. Backend: `shopify_tool/speedy_labels.py` (new)

Session-agnostic, Qt-free, like `pdf_processor`. It uses pypdf to read and write (PostOne writes with pikepdf; pypdf
is used here because its `merge_transformed_page` takes a non-uniform scale, which pikepdf's `add_overlay` does not), reportlab for the strip, and
`PRINT_DPI` from `shopify_tool.label_printing`. It reuses `READING`, `STAMPING`, `SAVING`, `ProcessingCancelled` and
`InvalidPDFError` from `shopify_tool.pdf_processor`.

### 4.1 Patterns

```python
REF_RE = re.compile(r"реф\s*1\s*:\s*(#?\d+)", re.IGNORECASE)                          # from the script
PARCEL_RE = re.compile(r"^(\d+ - \d{3} \d \d{3} \d{3} \d{3} \d - [\d ]+?)\s*$", re.M)   # script's TRK_RE
WAYBILL_RE = re.compile(r"(\d+)\s*от\s*(\d+)\s*на\s*(\d(?: ?\d){10})(?!\d)")            # parcel N of M on W
```

- REF: `m.group(1)`, with `#` prepended when missing (script behaviour). That string is what is printed, encoded,
  and written as `order_number`.
- Duplicate key: `PARCEL_RE.group(1)`, as in the script. A page without a parcel line is never a duplicate.
- Waybill: `WAYBILL_RE.group(3)` with spaces removed, which gives 11 digits. `parcel_total` = `int(group(2))`.

### 4.2 The strip: `create_speedy_strip(ref, width, height, strip_mm=16.0, dpi=PRINT_DPI) -> BytesIO`

A one-page reportlab PDF the size of the label, with everything inside the bottom `strip = strip_mm * 72 / 25.4` pt.
This is the script's geometry, flipped to PDF's bottom-up coordinates (`mm = 72 / 25.4`, `dot = 72 / dpi`):

- Separator: a line at `y = strip − 1.5`, from `x = 4` to `width − 4`, width 0.8 pt.
- Text `f"REF: {ref}"` in Helvetica-Bold 11. `text_w = stringWidth(...)`.
- Barcode: `reportlab.graphics.barcode.code128.Code128`. The module count is the width of
  `Code128(ref, barWidth=1, quiet=False)`. Quiet zone is 10 modules each side, for fitting only.
  - `avail = width − 2·3mm − text_w − 4mm`
  - `dots = max(2, min(4, int(avail / ((modules + 20) · dot))))`, `module_w = dots · dot`
  - The barcode is drawn with `barWidth=module_w, quiet=False`. `bc_w = modules · module_w`.
- Block `text_w + 4mm + bc_w`, centred horizontally. `x = (width − block) / 2`.
- Bars from `y = 2mm` up to `y = strip − 1.5 − 2.5mm`. Text baseline at `2mm + bar_h / 2 − 11·0.35`.
- Expose the snap as a pure helper `module_dots(ref, width, dpi=PRINT_DPI) -> int` so tests can check it.

`module_w` is always a whole number of dots at `dpi`. That is the rule `pdf_processor._BARCODE_MODULE_DOTS` exists
for (fractional dots blur on thermal heads).

### 4.3 The squeeze

For a page with a REF, the output page is a blank page of the same visual size. It gets:

1. The source page, transformed by `Transformation().translate(−x0, −y0).scale(1, (H − strip) / H).translate(0, strip)`
   via pypdf `merge_transformed_page`, where `(x0, y0, W, H)` come from the source TrimBox. X scale is exactly 1.
2. The strip page from 4.2, merged on top (`merge_page`).

Call `transfer_rotation_to_content()` on the source page first, so a rotated page is squeezed along its visual
height. Real Speedy pages have no rotation, so this is defensive. Read W and H after it.

A page without a REF is added with `writer.add_page(page)`, with no transform and no strip.

### 4.4 `process_speedy_labels(pdf_paths, output_dir, progress_callback=None, strip_mm=16.0, dpi=PRINT_DPI) -> dict`

- Read every path up front as `pypdf.PdfReader(BytesIO(Path(p).read_bytes()))`, so no file handle on a source stays
  open (Windows cannot replace or delete an open file; see `test_source_pdf_is_closed_after_processing` in
  `tests/test_pdf_processor.py`). A read error raises `InvalidPDFError` naming the file. Nothing is written in that
  case.
- Walk the files in the given order, and the pages in order. `progress_callback(done, total, STAMPING)` per page,
  where total is all pages of all files. It may raise `ProcessingCancelled`. Nothing is written before `SAVING`.
- Per page: extract text once. Duplicate check → REF → squeeze, or copy unchanged.
- Output path: `output_dir / f"speedy_{YYYYmmdd_HHMMSS}_processed.pdf"`, local time as in
  `pdf_processor.generate_output_filename`. **If it exists, append `_2`, `_3`, … until it doesn't.** This is the
  no-overwrite guarantee. The source files sit outside `output_dir` in normal use, and even when they don't, an
  existing name is never reused. `output_dir` is created if missing. Write through a temp file in the same folder,
  then `shared.atomic_write.replace_with_retry` (the share can hold a file briefly), so a crash never leaves a half
  PDF under the final name. Remove the temp file on failure.
- Returns:

```python
{
    "mode": "speedy",
    "output_file": str,
    "pages_in": int,            # all pages of all inputs
    "pages_processed": int,     # pages in the output (pages_in - duplicates)
    "stamped": int,
    "no_ref": [(file_name, page_no), ...],      # 1-based, copied unchanged
    "duplicates": [(file_name, page_no), ...],  # 1-based, skipped
    "shipments": [(ref, waybill, parcel_total), ...],  # one per (ref, waybill), first-seen order
    "processing_time": float,
}
```

A stamped page with no waybill line gives no shipments entry. It is still stamped. `logger.warning` each
`no_ref` and duplicate page with its file and page number.

## 5. Shipments

In `gui/reference_tool.py`, a new worker function `_process_speedy(pdf_paths, folder, report, session)` mirrors
`_process`. It runs `process_speedy_labels`, and then, if `session` and `result["shipments"]`, it calls:

```python
weights = order_weights(session)
upsert_shipments(session, [
    {"order_number": ref, "courier": "Speedy", "tracking": waybill,
     "parcel_count": parcel_total, "weight_kg": weights.get(order_key(ref), "")}
    for ref, waybill, parcel_total in result["shipments"]
])
```

The failure handling is exactly `_process`'s: catch `Exception`, `logger.exception`, set `result["shipments_error"]`.

**Owner's answer (runner question 109): one row per `(order, waybill)`, `parcel_count` = M from "N от M", not a
fixed 1.** The task said parcels=1, which is what every real page shows (`1 от 1`). For a 2-parcel waybill both pages carry the same `(ref, waybill)`, which upserts to one row. M is
then the true parcel count, where 1 would be wrong.

**My call: tracking is the 11-digit waybill**, not the 28-digit parcel code. The waybill is what Speedy's tracking
and a later Shopify fulfilment take. The 28-digit code is used only as the duplicate key.

## 6. GUI

### 6.1 State: `gui/reference_tool.py`

- `self._mode: str = "postone"`, with values `"postone"` and `"speedy"`. It lives in memory, so every app start
  begins in PostOne mode. **My call.** Remembering it is a small later change if operators ask.
- `set_mode(mode)`: ignored when not `_editable()` or when the mode is unchanged. Otherwise it sets the mode, clears
  both picks and paths, drops the result (`_drop_result`) and emits `changed`. Inputs belong to a mode.
- `set_session` keeps the mode and clears the picks, as today.
- Speedy mode `choose("pdf")`: `QFileDialog.getOpenFileNames` with title `_("Select the Speedy label PDFs")` and the
  PDF filter, then `load_many(paths)`. `choose("csv")` is ignored in Speedy mode.
- `load_many(paths)`: `pdf_page_count` for each path. If any one fails, the pick is a problem pick (`PDF_PROBLEM`).
  Otherwise `PickedFile(name, total_pages)`, where `name` is the file name for one file and `", ".join(names)` for
  several (the row clips it). Stores `self._speedy_paths: list[str]`. Then `_drop_result()` and `changed`.
- `clear("pdf")` in Speedy mode also empties `_speedy_paths`.
- `start()` in Speedy mode needs only the pdf pick, no problem, and a folder. Run label `READING` → total = page
  count. It runs `_process_speedy(list(self._speedy_paths), folder, report, session)` on the same pool/Worker
  pattern.
- `_on_result`: the existing toast logic, except that the "needs checking" test is `speedy_run_warning(result)` when
  `result.get("mode") == "speedy"` and `reference_run_warning(result)` otherwise. The log line uses `stamped` for
  Speedy (the existing line reads `matched` and `unmatched`, which Speedy results lack).
- `facts()` passes `mode=self._mode`.

### 6.2 Payload: `gui/tools_state.py`

- `ReferenceFacts.mode: str = "postone"`.
- `speedy_run_warning(result) -> str | None` lives here, translated:
  - `no_ref` non-empty: `_n("{count} page has no реф1 and was left as it was: {pages}.", ...)`.
  - `duplicates` non-empty: `_n("{count} duplicate label skipped: {pages}.", ...)`.
  - `{pages}` lists the first 5 as `file p.N`, comma-joined, then `_(" and {more} more")`. The rest are in the log.
  - Both parts are joined with a space. It returns None when both lists are empty.
- `_reference` in Speedy mode:
  - `"mode": facts.mode` in the payload, in both modes.
  - `"csv"`: the row payload is still built (the JS skips it in Speedy mode).
  - Reasons, in order: quiet/locked → none. A bad PDF pick → `_("Fix the Speedy label PDFs to process.")` (danger).
    No pick → `_("Choose the Speedy label PDFs.")`. A result with a warning → the warning (warning tone). A result
    with no warning → `_n("{count} label stamped.", "{count} labels stamped.", stamped)`. Otherwise
    `_n("{count} page", "{count} pages", pages)` + `.`.
  - `can_run`: `not quiet and not locked and pdf_ok and bool(facts.folder)`. No CSV.
- The PostOne branch is unchanged.

### 6.3 Bridge and widget

- `gui/tools_bridge.py`: `refModeChanged = Signal(str)` and a `@Slot(str) setRefMode(value)` that emits it only for
  `"postone"` or `"speedy"`. Same pattern as `setOption`.
- `gui/tools_widget.py`: `bridge.refModeChanged.connect(self.reference.set_mode)`.

### 6.4 Page: `gui/web/tools.js`

- In `referenceCard`, a first row before the PDF row: `row("courier", t("Labels from"), <segmented>)`. Reuse the
  existing `.segmented` / `.segment` markup and its arrow-key handler (as in `printRow`), with
  `role="radiogroup"`, `aria-label` `t("Labels from")`, segments `PostOne` and `Speedy` (proper names, not
  translated), `data-act="ref-mode"`, `data-value`, `data-key="reference-courier-<value>"` (`reference-mode-*` is taken by print mode), disabled when `disabled`.
- The click dispatcher: `case "ref-mode": bridge.setRefMode(data.value); break;`.
- Skip `fileRow("csv", ...)` when `card.mode === "speedy"`.
- **Reused component:** the segmented control from `shared/web/kit.css` (`.segmented`). No new CSS, no new token.
- **Mockup:** `docs/design/ui-refresh/mockups/tools.html` has no Speedy mode. The departure is one added row, built
  from the existing segmented control.

### 6.5 Strings

Every new user-facing string goes through `_()`/`_n()`/`N_()` in Python or `t()` in JS, with Bulgarian in
`locales/bg.json`. `tests/test_i18n_catalogue.py` must pass. "PostOne", "Speedy" and "реф1" stay as written.

## 7. Tests (pinned by the task)

Synthetic PDFs only, never a real label. Generate them with reportlab at 283 × 417 pt. Register
`shared/assets/fonts/Inter-Regular.ttf` as a TTFont so Cyrillic lands in the text layer. A throwaway check confirmed
that pypdf extracts `реф1: #110114056`, `1 от 2 на 6 386 450 567 8` and the 28-digit line from such a page, and that
all three patterns match. Put the builder in a test helper. Each page has a parcel line, a waybill line and a REF
line, each optional.

- `tests/test_speedy_labels.py`:
  - REF regex: `реф1: #110114056` → `#110114056`. `РЕФ 1 :123` → `#123` (case, spaces, `#` added). No `реф1` →
    no match.
  - Waybill regex: grouped and ungrouped 11 digits match. 10 or 12 digits do not.
  - Duplicate skip: two files where file B repeats a parcel line from file A. The output has one page fewer,
    `duplicates == [("b.pdf", n)]`, and shipments have no repeat.
  - Strip geometry: `module_dots` returns an int in 2..4. A long REF on a narrow page gives fewer dots than a short
    REF on a 283 pt page. For a 283 pt page and `#110114056`, the barcode block fits inside `width − 2·3mm`.
    `module_dots * 72 / 203` is a whole number of dots by construction (assert on the integer).
  - Squeeze: for a stamped page, the output page size equals the input's, and the merged content transform has X
    scale 1. Check this by rendering. Draw a full-width vertical-edge rectangle on the synthetic page, render input
    and output with pypdfium2 (installed), and compare the rectangle's left and right pixel columns: equal within 1
    px. Its top is still near the top and its bottom has moved up by about the strip height.
  - No-ref page untouched: its output page has the same content stream bytes, or the same rendered pixels, as the
    input page, and it is listed in `no_ref`.
  - Never overwrite: run twice in the same second (monkeypatch the clock) and get two distinct files. A source PDF
    placed in `output_dir` keeps its bytes, and the output name differs from it.
  - Merge order: the pages of [a.pdf, b.pdf] come out a-then-b, unsorted.
- `tests/test_reference_tool.py` (extend):
  - `set_mode("speedy")` clears picks. `start()` in Speedy mode with a session writes `shipments.csv` rows with
    `courier == "Speedy"`, tracking = 11-digit waybill, `parcel_count` = M, and a weight when the session has one.
  - A shipments failure in Speedy mode raises the same "shipments.csv was not updated" toast.
- `tests/test_tools_page.py` or the tools_state tests (wherever `_reference` is tested): Speedy mode payload hides
  nothing in Python, `can_run` needs no CSV, and the reasons are as in 6.2.

Gate: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` and `ruff check .`.

## 8. Windows-only / manual checks (flag in the PR)

- Print a stamped Speedy label on the real Zebra at 203 dpi, through both driver and raw-ZPL modes. Scan the Speedy
  tracking barcode and the REF strip with the warehouse scanner.
- Pick several PDFs from the UNC share in the multi-file dialog.

## 9. Left to the builder

- Internal helper names and how to share the Worker plumbing between `_process` and `_process_speedy`.
- Exact Bulgarian wording (natural, matching the catalogue's tone).
- Whether the synthetic-PDF helper lives in `tests/conftest.py` or the test module.
