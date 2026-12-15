# Speedy Reference Labels Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A PostOne/Speedy toggle on the Reference labels card. In Speedy mode it reads `реф1` from one or more
Speedy label PDFs, squeezes each label vertically, adds a 16 mm REF Code128 strip, skips duplicate parcels, reports
pages with no ref, and writes `shipments.csv` rows.

**Architecture:** There is a new Qt-free module, `shopify_tool/speedy_labels.py` (pypdf + reportlab). The existing
`gui/reference_tool.py` gains a mode and a second worker function. `gui/tools_state.py` builds the Speedy payload and
the warning text. `gui/tools_bridge.py`, `gui/tools_widget.py` and `gui/web/tools.js` add the toggle. The PostOne
path is untouched.

**Tech Stack:** Python 3.14, PySide6 (QWebEngine page), pypdf, reportlab, pypdfium2 (tests only), pytest + pytest-qt.

**Spec:** `docs/superpowers/specs/2026-12-16-speedy-reference-labels-design.md`. Read it first: it holds the exact
geometry, regexes, result dict and reasons. The owner's reference script is
`docs/reference/speedy_ref_barcode.py` (pymupdf). Do not import it or add pymupdf.

## Global Constraints

- No new dependency. Do not touch `requirements.txt`. Use pypdf, reportlab and pikepdf only as already installed.
- No `shared/` change.
- Every user-facing string goes through `_()` / `_n()` (or `N_()` at module level) from `shared.i18n`, or `t()` in
  JS, and gets its Bulgarian in `locales/bg.json`. "PostOne", "Speedy" and "реф1" are not translated.
  `tests/test_i18n_catalogue.py` must pass after every task that adds strings.
- Never write to a picked source PDF. The output is always a new file in `<session>/reference_labels/`.
- X scale of the original label is exactly 1. Only Y is squeezed.
- Strip default `strip_mm=16.0`. Printer DPI default is `PRINT_DPI` from `shopify_tool.label_printing` (203).
  Module width = whole dots, from 2 to 4.
- Shipments row: `courier="Speedy"`, `tracking` = 11-digit waybill without spaces, `parcel_count` = M from
  "N от M", `weight_kg` = `order_weights(session).get(order_key(ref), "")`.
- Theme: no hardcoded colours. Reuse the `.segmented` control from `shared/web/kit.css`. No new CSS.
- Gate after each task: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q <the task's test files> tests/test_i18n_catalogue.py`
  and `.venv/bin/ruff check .`. The final task runs the full suite (about 10 min).
- Dev VM rules: use `/usr/bin/git`, one git command per Bash call, and commit with `git commit -F <abs path>`. The
  pytest-guard hook only allows the plain run form above. Write test files with Write/Edit.
- Commit message trailer:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`

## Review Focus

1. **Speedy and non-Speedy pages in one PDF:** pages without `реф1` (other couriers, return slips) come out
   byte-for-byte unchanged and in place, never squeezed. Task 2 pins this.
2. **The same file picked twice, or one label in two downloads:** every repeated parcel page is skipped and
   reported, and shipments get no duplicate row. Task 2 pins two files. Task 2 also pins the same path twice.
3. **Re-running within one second, or an output name that already exists:** a new name every time, nothing
   overwritten. Task 2 pins this.
4. **Switching mode mid-pick or during a run:** a switch clears the picks, and the switch is refused while a run is
   going. Task 4 pins both.
5. **A PDF that can't be read among several picks:** the pick is flagged and Process stays disabled. No partial
   output. Tasks 2 and 4 pin this.

---

## File Structure

| File | Change |
|---|---|
| `shopify_tool/speedy_labels.py` | **create**: regexes, `module_dots`, `create_speedy_strip`, `process_speedy_labels` |
| `tests/conftest.py` | add the `speedy_pdf` factory fixture (synthetic Speedy PDFs) |
| `tests/test_speedy_labels.py` | **create** |
| `gui/tools_state.py` | `ReferenceFacts.mode`, `speedy_run_warning`, Speedy branch in `_reference` |
| `tests/test_tools_state.py` | Speedy payload tests |
| `gui/reference_tool.py` | mode, multi-pick, `_process_speedy`, `_on_result` branch |
| `tests/test_reference_tool.py` | Speedy mode tests |
| `gui/tools_bridge.py`, `gui/tools_widget.py`, `gui/web/tools.js` | the toggle |
| `tests/test_tools_page.py` | toggle tests |
| `locales/bg.json` | Bulgarian for every new string |

---

### Task 1: Synthetic Speedy PDFs, patterns and the strip

**Files:**
- Create: `shopify_tool/speedy_labels.py`
- Modify: `tests/conftest.py` (append a fixture)
- Test: `tests/test_speedy_labels.py`

**Interfaces:**
- Produces, in `shopify_tool/speedy_labels.py`:
  - `REF_RE`, `PARCEL_RE`, `WAYBILL_RE`: the exact patterns from spec §4.1.
  - `MM = 72 / 25.4`
  - `def normalise_ref(raw: str) -> str` (adds `#` when missing)
  - `def module_dots(ref: str, width: float, dpi: int = PRINT_DPI) -> int`
  - `def create_speedy_strip(ref: str, width: float, height: float, strip_mm: float = 16.0, dpi: int = PRINT_DPI) -> BytesIO`
- Produces, in `tests/conftest.py`: the fixture `speedy_pdf`, a factory
  `speedy_pdf(path, pages: list[dict]) -> str`. Each page dict takes the optional keys `ref` (str, for example
  `"#110114056"`, or None for no `реф1` line), `waybill` (11-digit str or None), `n`, `m` (ints, default 1),
  `parcel` (bool, default True). Missing keys default to `ref="#110114056"`, `waybill="63864505678"`.

- [ ] **Step 1: Add the `speedy_pdf` fixture to `tests/conftest.py`**

  It uses reportlab at `pagesize=(283, 417)`. Register `shared/assets/fonts/Inter-Regular.ttf` once as TTFont
  `"Inter"`, size 8. Per page it draws:
  - when `waybill`: `f"{n} от {m} на {w[0]} {w[1:4]} {w[4:7]} {w[7:10]} {w[10]}"` at (10, 405)
  - when `ref`: `f"реф1: {ref}   реф2: Крем"` at (10, 120)
  - when `parcel` and `waybill`: `f"{n} - 000 {w[0]} {w[1:4]} {w[4:7]} {w[7:10]} {w[10]} - 002 000 401 09 {n} 9"` at (20, 30)
  - always a stroked frame `rect(20, 20, 243, 377)` (x 20 to 263, y 20 to 397), used by the squeeze test

  It returns `str(path)`.

- [ ] **Step 2: Write the failing tests in `tests/test_speedy_labels.py`**

```python
from shopify_tool.speedy_labels import REF_RE, WAYBILL_RE, PARCEL_RE, normalise_ref, module_dots, create_speedy_strip, MM
import pypdf

def test_ref_is_read_with_cyrillic_label_and_hash_added():
    assert REF_RE.search("реф1: #110114056   реф2: Крем").group(1) == "#110114056"
    assert normalise_ref(REF_RE.search("РЕФ 1 :123").group(1)) == "#123"
    assert REF_RE.search("ref1: #123") is None

def test_waybill_is_eleven_digits_grouped_or_not():
    assert WAYBILL_RE.search("1 от 2 на 6 386 450 567 8").groups() == ("1", "2", "6 386 450 567 8")
    assert WAYBILL_RE.search("1 от 1 на 63864505678").group(3) == "63864505678"
    assert WAYBILL_RE.search("1 от 1 на 6386450567") is None      # 10 digits
    assert WAYBILL_RE.search("1 от 1 на 638645056789") is None    # 12 digits

def test_synthetic_page_text_matches_all_three_patterns(speedy_pdf, tmp_path):
    path = speedy_pdf(tmp_path / "a.pdf", [{"n": 1, "m": 2}])
    text = pypdf.PdfReader(path).pages[0].extract_text()
    assert REF_RE.search(text) and WAYBILL_RE.search(text) and PARCEL_RE.search(text)

def test_module_dots_is_whole_dots_between_2_and_4():
    # values checked against reportlab: 112 / 57 / 167 modules respectively
    assert module_dots("#110114056", 283) == 3      # a real 9-digit REF on the real label width
    assert module_dots("#2", 283) == 4              # capped at 4
    assert module_dots("#1234567890123456789", 150) == 2   # floored at 2

def test_strip_barcode_block_fits_inside_the_side_margins():
    # draw the strip and check every drawn barcode bar lies in [3mm, width-3mm]
    ...
```

  For the last test, read the strip PDF with pypdf and check `module_dots(...)` × `72/203` × the module count, plus
  the text width, is ≤ `283 − 6·MM`. Compute the module count as in spec §4.2. Or render it with pypdfium2 and
  assert no dark pixel in the outer 3 mm columns. Either is fine.

- [ ] **Step 3: Run them and see them fail** (ImportError)

  Run: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_speedy_labels.py`

- [ ] **Step 4: Implement the module-level parts of `shopify_tool/speedy_labels.py`**

  Geometry is exactly spec §4.2. Use `reportlab.graphics.barcode.code128.Code128(ref, barWidth=1, quiet=False).width`
  as the module count, and draw it with `barWidth=dots * 72 / dpi, barHeight=bar_h, quiet=False`. Add a module
  docstring that names the reference script and the spec.

- [ ] **Step 5: Run the tests and see them pass**, then run `ruff check .`

- [ ] **Step 6: Commit** `shopify_tool/speedy_labels.py`, `tests/conftest.py`, `tests/test_speedy_labels.py` with the
  message "Speedy labels: ref/waybill/parcel patterns and the REF strip".

---

### Task 2: `process_speedy_labels`

**Files:**
- Modify: `shopify_tool/speedy_labels.py`
- Test: `tests/test_speedy_labels.py`

**Interfaces:**
- Consumes: Task 1's patterns, `normalise_ref` and `create_speedy_strip`, and from `shopify_tool.pdf_processor`:
  `STAMPING`, `SAVING`, `ProcessingCancelled`, `InvalidPDFError`.
- Produces:
  `def process_speedy_labels(pdf_paths: list[str], output_dir: str, progress_callback=None, strip_mm: float = 16.0, dpi: int = PRINT_DPI) -> dict`
  returns the dict in spec §4.4: keys `mode`, `output_file`, `pages_in`, `pages_processed`, `stamped`, `no_ref`,
  `duplicates`, `shipments`, `processing_time`. `no_ref` and `duplicates` are lists of `(file_name, page_no)`, 1-based.
  `shipments` is a list of `(ref, waybill, parcel_total)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_stamped_page_keeps_its_size_and_x_scale(speedy_pdf, tmp_path):
    src = speedy_pdf(tmp_path / "a.pdf", [{}])
    out = process_speedy_labels([src], str(tmp_path / "out"))
    page = pypdf.PdfReader(out["output_file"]).pages[0]
    assert (float(page.mediabox.width), float(page.mediabox.height)) == (283, 417)
    # render input and output at scale 2 with pypdfium2; find the frame's leftmost/rightmost dark
    # columns: equal within 1 px. Its bottom edge moved up by about the strip height
    # (16*MM*2 px, within 4 px); its top edge stays within 4 px.

def test_a_page_without_ref_is_copied_unchanged_and_reported(speedy_pdf, tmp_path):
    src = speedy_pdf(tmp_path / "a.pdf", [{}, {"ref": None}])
    out = process_speedy_labels([src], str(tmp_path / "out"))
    assert out["no_ref"] == [("a.pdf", 2)] and out["stamped"] == 1 and out["pages_processed"] == 2
    # rendered page 2 of the output equals rendered page 1 of a one-page {"ref": None} source, pixel for pixel

def test_a_repeated_parcel_is_skipped_across_files(speedy_pdf, tmp_path):
    a = speedy_pdf(tmp_path / "a.pdf", [{"waybill": "63864505678"}, {"waybill": "63864505679", "ref": "#2"}])
    b = speedy_pdf(tmp_path / "b.pdf", [{"waybill": "63864505679", "ref": "#2"}, {"waybill": "63864505670", "ref": "#3"}])
    out = process_speedy_labels([a, b], str(tmp_path / "out"))
    assert out["duplicates"] == [("b.pdf", 1)]
    assert out["pages_in"] == 4 and out["pages_processed"] == 3
    assert out["shipments"] == [("#110114056", "63864505678", 1), ("#2", "63864505679", 1), ("#3", "63864505670", 1)]

def test_the_same_file_picked_twice_gives_each_page_once(speedy_pdf, tmp_path): ...
    # [a, a] -> pages_processed == pages of a, duplicates lists every page of the second copy

def test_two_parcels_of_one_waybill_give_one_shipment_with_the_total(speedy_pdf, tmp_path):
    src = speedy_pdf(tmp_path / "a.pdf", [{"n": 1, "m": 2}, {"n": 2, "m": 2}])
    out = process_speedy_labels([src], str(tmp_path / "out"))
    assert out["stamped"] == 2 and out["duplicates"] == []
    assert out["shipments"] == [("#110114056", "63864505678", 2)]

def test_pages_keep_pick_order(speedy_pdf, tmp_path):
    # a.pdf ref "#9", b.pdf ref "#1" -> output page 1 text contains "#9", page 2 "#1"

def test_a_stamped_page_without_waybill_is_stamped_but_not_shipped(speedy_pdf, tmp_path):
    # {"waybill": None} -> stamped == 1, shipments == []

def test_rerunning_in_the_same_second_never_overwrites(speedy_pdf, tmp_path, monkeypatch):
    # freeze the module's clock (monkeypatch speedy_labels' datetime or its name helper) so both runs build
    # the same base name; put a file with that base name and known bytes in output_dir first:
    # three distinct output files, the pre-existing one byte-identical, and names end _2 / _3

def test_a_source_in_the_output_folder_is_left_alone(speedy_pdf, tmp_path):
    out_dir = tmp_path / "out"; out_dir.mkdir()
    src = speedy_pdf(out_dir / "a.pdf", [{}]); before = Path(src).read_bytes()
    out = process_speedy_labels([src], str(out_dir))
    assert Path(src).read_bytes() == before and out["output_file"] != src

def test_an_unreadable_pdf_writes_nothing(speedy_pdf, tmp_path):
    # [good, not-a-pdf] -> raises InvalidPDFError; out dir has no PDF and no temp file

def test_cancel_before_saving_writes_nothing(speedy_pdf, tmp_path):
    # a progress_callback raising ProcessingCancelled on the first STAMPING call -> raises, no file written

def test_sources_are_closed_after_processing(speedy_pdf, tmp_path):
    # after the run, os.replace(src, src + ".moved") succeeds (sources were read into memory)
```

  The `...` bodies follow the comment under each. Match the assertions to spec §4.4.

- [ ] **Step 2: Run them and see them fail**

- [ ] **Step 3: Implement `process_speedy_labels`** as spec §4.3 and §4.4 say. That covers reading each source
  into `BytesIO`, `pypdf.PdfWriter`, `transfer_rotation_to_content()`, `add_blank_page(W, H)`, and
  `merge_transformed_page` with
  `Transformation().translate(-x0, -y0).scale(1, (H - strip) / H).translate(0, strip)`. Then `merge_page` of the
  strip, and `add_page` for no-ref pages. Progress is `progress_callback(i, total, STAMPING)` per page and
  `(total, total, SAVING)` before writing. The output name is `speedy_{%Y%m%d_%H%M%S}_processed.pdf` with `_2`,
  `_3` on a clash. Write a temp file in `output_dir`, then `shared.atomic_write.replace_with_retry`, and unlink the
  temp file on failure. Log each no-ref and duplicate page with `logger.warning`.

- [ ] **Step 4: Run the tests and see them pass**, then run `ruff check .`

- [ ] **Step 5: Commit** with the message "Speedy labels: process, merge and dedupe label PDFs".

---

### Task 3: Payload, the Speedy warning, and its strings

**Files:**
- Modify: `gui/tools_state.py` (`ReferenceFacts` at about line 57, `_reference` at about line 264)
- Modify: `locales/bg.json`
- Test: `tests/test_tools_state.py`

**Interfaces:**
- Consumes: the result dict from Task 2 (keys only. No import of `speedy_labels` is needed here).
- Produces:
  - `ReferenceFacts.mode: str = "postone"` (values `"postone"` and `"speedy"`)
  - `def speedy_run_warning(result: dict) -> str | None` in `gui/tools_state.py`
  - The payload `state["reference"]["mode"]` holds the mode string in both modes.

- [ ] **Step 1: Write the failing tests** (use the file's `reference(**over)` and `make_state` helpers)

```python
SPEEDY_RESULT = {"mode": "speedy", "output_file": "x.pdf", "pages_in": 3, "pages_processed": 3,
                 "stamped": 3, "no_ref": [], "duplicates": [], "shipments": [], "processing_time": 0.1}

def test_speedy_mode_needs_no_csv():
    state = make_state(reference=reference(mode="speedy", csv=None))
    assert state["reference"]["mode"] == "speedy" and state["reference"]["can_run"] is True

def test_postone_payload_carries_its_mode():
    assert make_state()["reference"]["mode"] == "postone"

def test_speedy_reasons():
    r = lambda **o: make_state(reference=reference(mode="speedy", csv=None, **o))["reference"]
    assert r(pdf=None)["reason"] == "Choose the Speedy label PDFs."
    assert r(pdf=BAD_PDF)["reason"] == "Fix the Speedy label PDFs to process." and r(pdf=BAD_PDF)["tone"] == "danger"
    assert r()["reason"] == "120 pages."
    assert r(result=SPEEDY_RESULT)["reason"] == "3 labels stamped."

def test_speedy_warning_lists_no_ref_and_duplicate_pages():
    res = {**SPEEDY_RESULT, "no_ref": [("a.pdf", 2)], "duplicates": [("b.pdf", 1), ("b.pdf", 2)]}
    assert speedy_run_warning(res) == ("1 page has no реф1 and was left as it was: a.pdf p.2. "
                                       "2 duplicate labels skipped: b.pdf p.1, b.pdf p.2.")
    assert make_state(reference=reference(mode="speedy", csv=None, result=res))["reference"]["tone"] == "warning"
    assert speedy_run_warning(SPEEDY_RESULT) is None

def test_speedy_warning_shows_five_pages_then_a_count():
    res = {**SPEEDY_RESULT, "no_ref": [("a.pdf", n) for n in range(1, 8)]}
    assert speedy_run_warning(res).endswith("a.pdf p.5 and 2 more.")
```

- [ ] **Step 2: Run them and see them fail**

- [ ] **Step 3: Implement** spec §6.2. Keep the PostOne branch byte-identical. The English strings are exactly the
  ones in the tests:
  - `_n("{count} page has no реф1 and was left as it was: {pages}.", "{count} pages have no реф1 and were left as they were: {pages}.", n)`
  - `_n("{count} duplicate label skipped: {pages}.", "{count} duplicate labels skipped: {pages}.", n)`
  - `_(" and {more} more")`, with the page format `f"{name} p.{page}"` (the `p.` is not translated, so the
    string stays a file reference)
  - `_("Choose the Speedy label PDFs.")`, `_("Fix the Speedy label PDFs to process.")`
  - `_n("{count} label stamped.", "{count} labels stamped.", n)`
  - The ready reason reuses the existing `_n("{count} page", "{count} pages", ...)` followed by `"."`. If a bare
    `"."` concatenation trips the i18n guard, add `_("{pages}.")` instead. Look at how the existing PostOne ready
    reason does it (`_("{pages}, {rows}.")`).

  Add the Bulgarian to `locales/bg.json`, following that file's plural format for existing `_n` entries.

- [ ] **Step 4: Run** `tests/test_tools_state.py tests/test_i18n_catalogue.py` and see them pass, then run ruff.

- [ ] **Step 5: Commit** with the message "Tools state: Speedy mode payload and run warning".

---

### Task 4: Speedy mode in `ReferenceTool`

**Files:**
- Modify: `gui/reference_tool.py`
- Modify: `locales/bg.json`
- Test: `tests/test_reference_tool.py`

**Interfaces:**
- Consumes: `process_speedy_labels` (Task 2), `speedy_run_warning` and `ReferenceFacts.mode` (Task 3),
  `upsert_shipments`, `order_weights` and `order_key` from `shopify_tool.shipments` (already imported).
- Produces:
  - `ReferenceTool.set_mode(mode: str) -> None`
  - `ReferenceTool.load_many(paths: list[str]) -> None`
  - Module-level `_process_speedy(pdf_paths, folder, report, session=None) -> dict`
  - `facts()` returns `ReferenceFacts(..., mode=self._mode)`.

- [ ] **Step 1: Write the failing tests** (reuse `_tool`, `_finish`, `_caught`, `_shipments` and the `opened`
  fixture in the file)

```python
def _speedy(host, tmp_path, speedy_pdf, pages=None):
    session = tmp_path / "2026-12-16_1"; session.mkdir()
    tool, pool = _tool(host, str(session))
    tool.set_mode("speedy")
    src = speedy_pdf(tmp_path / "speedy.pdf", pages or [{"n": 1, "m": 2}, {"n": 2, "m": 2}, {"ref": "#2", "waybill": "63864505679"}])
    tool.load_many([src])
    return tool, pool, str(session)

def test_switching_mode_clears_the_picks(host, files):
    tool, _pool = _ready(host, files)
    tool.set_mode("speedy")
    assert tool.facts().mode == "speedy" and tool.facts().pdf is None and tool.facts().csv is None

def test_mode_cannot_change_while_running(host, files):
    tool, _pool = _ready(host, files); tool.start()
    tool.set_mode("speedy")
    assert tool.facts().mode == "postone"

def test_speedy_choose_takes_several_files(host, tmp_path, speedy_pdf, monkeypatch):
    # monkeypatch QFileDialog.getOpenFileNames to return ([a, b], "") -> pick name "a.pdf, b.pdf", count = pages of both

def test_one_unreadable_file_flags_the_speedy_pick(host, tmp_path, speedy_pdf):
    # load_many([good, not_a_pdf]) -> facts().pdf.problem == PDF_PROBLEM; start() hands nothing to the pool

def test_speedy_runs_without_a_csv_and_writes_shipments(host, tmp_path, speedy_pdf, opened):
    tool, pool, session = _speedy(host, tmp_path, speedy_pdf)
    tool.start()
    result = _finish(tool, pool)
    assert result["mode"] == "speedy" and Path(result["output_file"]).parent == Path(session) / "reference_labels"
    assert _shipments(session) == [
        {"order_number": "#110114056", "courier": "Speedy", "tracking": "63864505678", "parcel_count": "2", "weight_kg": ""},
        {"order_number": "#2", "courier": "Speedy", "tracking": "63864505679", "parcel_count": "1", "weight_kg": ""},
    ]

def test_speedy_rows_take_the_volumetric_weight(host, tmp_path, speedy_pdf, opened, monkeypatch):
    # monkeypatch gui.reference_tool.order_weights to return {"110114056": 1.25} -> first row weight_kg "1.25"

def test_a_speedy_shipments_failure_keeps_the_labels_and_warns(host, tmp_path, speedy_pdf, opened, monkeypatch):
    # monkeypatch gui.reference_tool.upsert_shipments to raise OSError -> toast text is
    # "Labels saved, but shipments.csv was not updated. Details are in Logs." and the output PDF exists

def test_a_clean_speedy_run_toasts_and_one_with_a_no_ref_page_does_not(host, tmp_path, speedy_pdf, opened):
    # pages without {"ref": None}: one toast; with a {"ref": None} page: no toast (warning stays in the footer)
```

- [ ] **Step 2: Run them and see them fail**

- [ ] **Step 3: Implement** spec §6.1:
  - `self._mode = "postone"` and `self._speedy_paths: list[str] = []`
  - `set_mode`: refused when not `_editable()`, a no-op when unchanged, ignored unless the value is `"postone"` or
    `"speedy"`. Otherwise clear both picks and paths and `_speedy_paths`, `_drop_result()`, emit `changed`.
  - `choose("pdf")` in Speedy mode: `QFileDialog.getOpenFileNames(self._host, _("Select the Speedy label PDFs"), "", _(pattern))`,
    using the existing PDF pattern from `_DIALOG`. Define the new title as an `N_()` constant beside `_DIALOG`.
    `choose("csv")` in Speedy mode returns.
  - `load_many`: as spec §6.1. The pick's `count` is the sum of `pdf_page_count`.
  - `clear("pdf")` in Speedy mode also empties `_speedy_paths`.
  - `start()` in Speedy mode: needs a good pdf pick and a folder only. Worker fn `_process_speedy` with
    `list(self._speedy_paths)`.
  - `_process_speedy`: calls `speedy_labels.process_speedy_labels(pdf_paths, folder, report)`, then does the
    shipments upsert exactly as spec §5 shows, with the same `try/except Exception` → `result["shipments_error"]`
    as `_process`.
  - `_on_result`: when `result.get("mode") == "speedy"`, use `speedy_run_warning` for the "needs checking" test and
    log `stamped`. Otherwise use today's code.

  Add the Bulgarian for the new dialog title to `locales/bg.json`.

- [ ] **Step 4: Run** `tests/test_reference_tool.py tests/test_i18n_catalogue.py`. All existing PostOne tests must
  still pass. Then run ruff.

- [ ] **Step 5: Commit** with the message "Reference tool: Speedy mode with multi-PDF pick and shipments".

---

### Task 5: The toggle on the page

**Files:**
- Modify: `gui/tools_bridge.py` (signals at about line 31, slots like `setOption` at about line 79)
- Modify: `gui/tools_widget.py` (connections at about line 73)
- Modify: `gui/web/tools.js` (`referenceCard` at about line 286, the click dispatcher at about line 404)
- Modify: `locales/bg.json`
- Test: `tests/test_tools_page.py`

**Interfaces:**
- Consumes: `state["reference"]["mode"]` (Task 3), `ReferenceTool.set_mode` (Task 4).
- Produces: `ToolsBridge.refModeChanged = Signal(str)`, `@Slot(str) ToolsBridge.setRefMode(value)`.

- [ ] **Step 1: Write the failing page tests** (patterned on `test_the_mode_switch_shows_and_reports_the_mode`,
  using `_show`, `_attr`, `_click`, `_key`, `_caught`, `make_state`). Import `reference` / `ReferenceFacts` the way
  that file builds states.

```python
def test_the_courier_switch_shows_and_reports_the_mode(qtbot, page):
    view, bridge = page
    _show(qtbot, view, bridge, make_state())
    assert _attr(qtbot, view, _key("reference-courier-postone"), "aria-checked") == "true"
    seen = _caught(bridge.refModeChanged)
    _click(qtbot, view, _key("reference-courier-speedy"))
    qtbot.waitUntil(lambda: seen == [("speedy",)])

def test_speedy_mode_hides_the_csv_row(qtbot, page):
    # a state with reference mode "speedy": no element matches _key("csv-choose") / _key("csv-clear") in REF;
    # the pdf row is still there

def test_set_ref_mode_ignores_unknown_values():
    # ToolsBridge().setRefMode("dhl") emits nothing; setRefMode("speedy") emits ("speedy",)
```

  Check how that file builds a state with custom reference facts (`make_state(reference=...)`) and copy it.

- [ ] **Step 2: Run them and see them fail**

- [ ] **Step 3: Implement**
  - Bridge: the signal, and a slot that emits only for `"postone"` / `"speedy"`. Follow the guard style of
    `setOption`.
  - Widget: `bridge.refModeChanged.connect(self.reference.set_mode)`.
  - JS, in `referenceCard`, as the first row: `row("courier", t("Labels from"), ...)` holding
    `<div class="segmented" role="radiogroup" aria-label="${t("Labels from")}">` with two
    `<button class="segment" role="radio" aria-checked tabindex data-act="ref-mode" data-value="postone|speedy" data-key="reference-courier-<value>">`
    labelled `PostOne` / `Speedy`, disabled with `off(disabled)`. Copy the segment markup from `printRow`. Skip
    `fileRow("csv", ...)` when `card.mode === "speedy"`. Add `case "ref-mode": bridge.setRefMode(data.value); break;`
    to the dispatcher. Arrow keys already work for any `.segment`.
  - Add the Bulgarian for "Labels from" to `locales/bg.json`. Check how JS `t()` strings are listed there (the
    i18n guard scans JS too).

- [ ] **Step 4: Run** `tests/test_tools_page.py tests/test_i18n_catalogue.py` and ruff.

- [ ] **Step 5: Render check:** with `QT_QPA_PLATFORM=offscreen`, show the tools page in Speedy and PostOne mode
  in light and dark themes, grab the view to PNG files in a temp dir, and look at them. The toggle row must align
  with the other rows, and nothing may clip at the narrow width used by
  `test_the_cards_sit_side_by_side_and_stack_when_the_page_is_narrow`.

- [ ] **Step 6: Full gate:** `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` (run it in the background,
  about 10 min) and `.venv/bin/ruff check .`. Three `test_label_printing` ZPL tests were known to fail on main in
  October. Compare any failure against `origin/main` before blaming this branch.

- [ ] **Step 7: Commit** with the message "Tools page: PostOne/Speedy toggle on Reference labels".

---

## PR notes (Stage C)

- Draft PR from `dr/60-add-speedy-labels-to-the-reference-tool` to `main`.
- Windows-only checks, from spec §8: print a stamped Speedy label on the Zebra at 203 dpi in both print modes, and
  scan the Speedy tracking barcode and the REF strip. Also do a multi-file pick from the UNC share.
- No `shared/` change, so packing-tool needs nothing.
- `docs/reference/speedy_ref_barcode.py` is the owner's script, kept verbatim and excluded from ruff. The app does
  not use it.
