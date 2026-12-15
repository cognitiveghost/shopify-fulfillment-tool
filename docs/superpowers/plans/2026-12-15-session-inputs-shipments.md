# Session inputs, active-session warning, shipments.csv: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Input CSVs in a session are never overwritten (new copies get `_2`, `_3` and are recorded in `session_info.json`); creating a session while the client has active ones asks first; Reference labels writes `<session>/shipments.csv` through one upsert writer.

**Architecture:** Two module-level helpers in `shopify_tool/session_manager.py` (`store_input`, `session_input_path`) own input naming and every reader goes through them. A new `shopify_tool/shipments.py` owns `shipments.csv` (locked, atomic upsert). `pdf_processor` reports stamped `(ref, tracking)` pairs; `gui/reference_tool.py` turns them into rows on its worker thread. `ActionsHandler.create_new_session` gains a `ConfirmDialog` when active sessions exist.

**Tech Stack:** Python 3.11+/3.14, PySide6, pandas, stdlib `csv`/`filecmp`/`shutil`, pytest + pytest-qt.

**Spec:** `docs/superpowers/specs/2026-12-15-session-inputs-shipments-design.md` (read it first; §-refs below point into it). ADR: `docs/adr/0024-one-shipments-file-per-session.md`.

## Global Constraints

- Repo rules (`CLAUDE.md`): every user-facing string through `_()` / `_n()` from `shared.i18n`, with Bulgarian added to `locales/bg.json`; theme tokens only (no new styling is needed here); no new dependencies; no `pyproject.toml`; no unused imports.
- No edit under `shared/` and no edit in the packing-tool repo.
- Tooling: `.venv/bin/python` only (`python` is not on PATH). Tests: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q <path>`. Lint: `.venv/bin/ruff check .` (or `ruff check .`).
- Git: `/usr/bin/git`, one plain git command per Bash call, commit with `git commit -F <absolute path to message file>`. Commit message ends with the attribution lines from the session's system reminder.
- The pytest-guard hook blocks Bash text containing "pytest" except the plain run form above; write test files with Write/Edit.
- Never read or quote `~/Desktop/production info/` or `~/Desktop/Server./` data in code or tests; use synthetic fixtures.
- File names (exact): `orders_export.csv`, `inventory.csv`, `merged_orders.csv`, `merged_stock.csv`, `shipments.csv`, `shipments.csv.lock`; temp prefix `.shipments_tmp_`.
- `shipments.csv` columns (exact order): `order_number,courier,tracking,parcel_count,weight_kg`; encoding `utf-8-sig`.

## Review Focus

1. **A re-run in a restored session** (stock path = the session's own `input/inventory.csv`) must not create `inventory_2.csv`. Pinned in Task 2 (`test_a_rerun_from_the_session_copy_adds_no_file`).
2. **Two sources with identical bytes but different paths** (operator re-picks the same export from Downloads) must not create `_2`. Pinned in Task 1 (`test_identical_bytes_reuse_the_current_copy`).
3. **Old session with no `session_info.json` or no `orders_file`/`stock_file` key** must still find `inventory.csv`. Pinned in Task 1 (`test_session_input_path_falls_back_to_legacy_names`) and kept green by the existing lot/restore tests.
4. **`shipments.csv` open in Excel / replace fails** must leave the old file intact, no temp file behind, and the label run must still succeed with a warning. Pinned in Task 5 (`test_a_failed_replace_keeps_the_old_file`) and Task 7 (`test_a_failing_shipments_write_still_returns_the_labels`).
5. **Creating a session in a test or script while sessions are active** must not hang on the modal. Pinned in Task 4 (patches in the two existing tests and `scripts/render_guide.py`).

---

### Task 1: `store_input` and `session_input_path`

**Files:**
- Modify: `shopify_tool/session_manager.py` (add two module-level functions after the imports/constants, before `class SessionManager`; add `import filecmp`, `import shutil` if absent)
- Create: `tests/test_session_inputs.py`

**Interfaces:**
- Produces:
  - `store_input(src, input_dir, base_name: str, current_name: str | None = None) -> str` returns the file name (not path) used inside `input_dir`.
  - `session_input_path(session_path, kind: str) -> Path | None`, where `kind` is `"orders"` or `"stock"`.

- [ ] **Step 1: Write the failing tests** in `tests/test_session_inputs.py` (use `tmp_path`, plain files):
  - `test_a_new_input_takes_the_base_name`: empty `input/`, `store_input(src, d, "orders_export.csv") == "orders_export.csv"` and bytes equal src.
  - `test_an_existing_input_is_never_overwritten`: `input/orders_export.csv` holds `b"old"`, src holds `b"new"` → returns `"orders_export_2.csv"`; `orders_export.csv` still `b"old"`; `_2` is `b"new"`.
  - `test_numbering_continues_past_the_last_copy`: base and `_2` exist → `"orders_export_3.csv"`.
  - `test_a_source_inside_input_is_used_in_place`: src = `input/inventory_2.csv` → returns `"inventory_2.csv"`, file count in `input/` unchanged.
  - `test_identical_bytes_reuse_the_current_copy`: `input/inventory.csv` == src bytes (src elsewhere), `current_name="inventory.csv"` → returns `"inventory.csv"`, no new file.
  - `test_different_bytes_from_the_current_copy_make_a_new_one`: as above with different bytes → `"inventory_2.csv"`.
  - `test_a_failed_copy_leaves_no_partial_file`: monkeypatch `shopify_tool.session_manager.shutil.copyfileobj` to raise `OSError`; `pytest.raises(OSError)`; `input/` has no `orders_export*.csv`.
  - `test_session_input_path_follows_session_info`: `session_info.json` `{"stock_file": "inventory_2.csv"}` and that file exists → returns `<session>/input/inventory_2.csv`.
  - `test_session_input_path_falls_back_to_legacy_names`: no `session_info.json`, `input/inventory.csv` exists → that path; same for a `session_info.json` without the key; `"orders"` → `input/orders_export.csv`.
  - `test_session_input_path_null_key_means_none`: `{"stock_file": null}` with a stale `input/inventory.csv` present → `None`.
  - `test_session_input_path_missing_file_is_none`: recorded name absent on disk → `None`.

- [ ] **Step 2: Run, expect FAIL** (ImportError): `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_session_inputs.py`

- [ ] **Step 3: Implement** both functions per spec §2.2 and §2.3. Key points: "inside input" test is `Path(src).resolve().parent == Path(input_dir).resolve()`; reuse check is `filecmp.cmp(src, input_dir/current_name, shallow=False)` only when that file exists; new file via `open(dest, "xb")` + `shutil.copyfileobj` + `shutil.copystat`, looping `_2, _3, …` on `FileExistsError`, unlinking `dest` and re-raising on any other exception after the create. `session_input_path`: legacy names `{"orders": "orders_export.csv", "stock": "inventory.csv"}`; read `session_info.json` with `json.load` in a `try` (missing/unreadable → legacy); key present and `None` → `None`.

- [ ] **Step 4: Run, expect PASS** (same command), plus `tests/test_session_manager.py`.

- [ ] **Step 5: Commit** `feat(sessions): store inputs without overwriting; session_input_path`.

---

### Task 2: Analysis copies through `store_input`; lot table follows session_info

**Files:**
- Modify: `shopify_tool/core.py` `_validate_and_prepare_inputs` (~L519-543) and `session_lot_table` (~L988-1000, docstring too)
- Test: `tests/test_core_inputs.py`, `tests/test_lot_allocation.py`

**Interfaces:**
- Consumes: `store_input`, `session_input_path` (Task 1), imported from `shopify_tool.session_manager`.

- [ ] **Step 1: Write the failing tests** in `tests/test_core_inputs.py` (reuse its `files`, `_run`, `Profiles` helpers and the pattern of `test_a_given_session_path_is_reused`):
  - `test_a_rerun_with_new_files_keeps_the_first_copies`: create session; run once; write different orders content to a new file in `tmp_path`; run again with `session_path`; assert `input/orders_export.csv` text still `ORDERS`, `input/orders_export_2.csv` holds the new text, and `json.load(session_info.json)["orders_file"] == "orders_export_2.csv"`, `["stock_file"] == "inventory.csv"`.
  - `test_a_rerun_with_the_same_files_adds_no_copy`: run twice with the same `stock, orders` → `sorted(p.name for p in input.glob("*.csv")) == ["inventory.csv", "orders_export.csv"]`.
  - `test_a_rerun_from_the_session_copy_adds_no_file`: second run passes `stock=<session>/input/inventory.csv` → no `inventory_2.csv`; `stock_file == "inventory.csv"`.
  - In `tests/test_lot_allocation.py`, next to the existing `session_lot_table` test (~L92-102): `test_lots_come_from_the_recorded_stock_file` (`session_info.json` `{"stock_file": "inventory_2.csv"}`, lots only in `inventory_2.csv`, a different `inventory.csv` present → lots from `_2`) and `test_a_null_stock_file_has_no_lots` (`{"stock_file": null}` → `None`).

- [ ] **Step 2: Run, expect FAIL**: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_core_inputs.py tests/test_lot_allocation.py`

- [ ] **Step 3: Implement.** In `_validate_and_prepare_inputs`: read `info = session_manager.get_session_info(working_path) or {}`; `orders_name = store_input(orders_file_path, input_dir, "orders_export.csv", info.get("orders_file"))`; `stock_name = store_input(stock_file_path, input_dir, "inventory.csv", info.get("stock_file")) if stock_file_path else None`; log which name was used; record both via the existing `update_session_info` call. Keep the existing `except` clauses. Drop the now-unused `shutil` import from `core.py` only if nothing else uses it. In `session_lot_table`: `path = session_input_path(session_path, "stock")`; `None` → return `None`.

- [ ] **Step 4: Run, expect PASS**, plus `tests/audit/test_05_sessions_sweep.py tests/replay`.

- [ ] **Step 5: Commit** `feat(core): session inputs are never overwritten`.

---

### Task 3: GUI and script readers follow session_info; merged files never overwritten

**Files:**
- Modify: `gui/ui_manager.py` (~L680-683), `gui/main_window_pyside.py` `_restore_session_inputs` (~L1188-1220, loop + docstring "under fixed names" → "under the names recorded in session_info.json"), `gui/file_handler.py` `merge_and_save_files` (~L720-736), `scripts/build_replay_fixtures.py` `_orders_file` (~L70), `scripts/render_guide.py` (~L187)
- Test: `tests/test_session_restore.py`, `tests/test_file_handler.py`

**Interfaces:**
- Consumes: `store_input`, `session_input_path` (Task 1).

- [ ] **Step 1: Write the failing tests:**
  - `tests/test_session_restore.py`: `test_restore_uses_the_recorded_stock_copy`: follow the file's existing setup; `session_info` `stock_file = "inventory_2.csv"`, both `inventory.csv` and `inventory_2.csv` exist → after restore `mw.stock_file_path` ends with `inventory_2.csv`.
  - `tests/test_file_handler.py` (use its `main_window` fixture and the pattern of `test_the_merged_file_is_written_with_the_override`): `test_a_second_merge_in_a_session_keeps_the_first`: give `main_window.session_path = main_window.session_manager.create_session(<the fixture's client>)`; merge file A → path1; merge different file B → path2; assert `Path(path1).name == "merged_orders.csv"`, `Path(path2).name == "merged_orders_2.csv"`, both in `<session>/input`, path1's content unchanged.

- [ ] **Step 2: Run, expect FAIL**: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_session_restore.py tests/test_file_handler.py`

- [ ] **Step 3: Implement** (spec §2.3 table):
  - `ui_manager`: `stock = session_input_path(session_path, "stock")`; if `None`, `bar.set_stock_age("")` and return (same as the `OSError` branch).
  - `_restore_session_inputs`: replace the loop body with `path = session_input_path(session_path, "stock")`; skip if `None`; otherwise as today. Keep the "stock only" comment. Drop `input_dir`/`info` lookups only if nothing else in the method uses them.
  - `merge_and_save_files`: session mode writes `merged_df.to_csv(...)` to a `tempfile.mkstemp(suffix=".csv")` path (close the fd first), then `name = store_input(tmp, input_dir, f"merged_{file_type}.csv")`, unlink tmp in a `finally`, `merged_path = input_dir / name`. Non-session mode unchanged.
  - `build_replay_fixtures._orders_file`: `session_input_path(session, "orders")`, falling back to the old merged-first logic when it returns `None`.
  - `render_guide.py`: `orders = session_input_path(latest, "orders")`.

- [ ] **Step 4: Run, expect PASS**, plus `tests/test_shell.py tests/test_stale_session.py`.

- [ ] **Step 5: Commit** `feat(gui): input readers follow session_info; merges never overwrite`.

---

### Task 4: Confirm before creating a session while others are active

**Files:**
- Modify: `gui/actions_handler.py` `create_new_session` (~L74-90); import `ConfirmDialog` from `gui.components` (as `gui/barcode_tool.py:19` does)
- Modify: `locales/bg.json` (add every new string, keep the file's key order convention)
- Modify: `tests/test_stale_session.py::test_a_failed_new_session_keeps_the_open_one` (~L155), `tests/audit/test_05_sessions_sweep.py::test_a_new_session_starts_without_the_previous_orders` (~L165), `scripts/render_guide.py` (~L182): patch `ConfirmDialog.ask` to return True before `create_new_session()`
- Create: `tests/test_new_session_warning.py`

**Interfaces:**
- Consumes: `SessionManager.list_client_sessions(client_id, status_filter="active") -> list[dict]` (existing; dicts carry `session_name`, `session_path`).

- [ ] **Step 1: Write the failing tests** in `tests/test_new_session_warning.py`. Copy the `main_window` fixture from `tests/test_stale_session.py:12-24` (client `"acme"`). Monkeypatch `shared.components.confirm_dialog.ConfirmDialog.ask` with a recorder returning a set value:
  - `test_no_active_session_creates_without_asking`: no sessions → `create_new_session()` → recorder empty, one session folder exists.
  - `test_an_active_session_asks_and_cancel_creates_nothing`: `create_session("acme")` first; recorder returns False → after the call, still one session; `main_window.session_path` unchanged; recorder called once with `verb == "Create session"`, `title == "Start another session?"`, and the first session's name in `body`.
  - `test_accepting_creates_the_session`: recorder returns True → two sessions.
  - `test_more_than_five_are_summarised`: 7 active sessions → body contains 5 `•` lines and `"…and 2 more"`.
  - `test_a_failing_lookup_still_creates`: monkeypatch `main_window.session_manager.list_client_sessions` to raise `OSError` → no ask, session created.
  - `test_completed_sessions_do_not_count`: one session set to `completed` via `update_session_status` → no ask.

- [ ] **Step 2: Run, expect FAIL**: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_new_session_warning.py`

- [ ] **Step 3: Implement** in `create_new_session`, after the client check and before the progress dialog: a private `_confirm_despite_active(self) -> bool` method (True = go on). It calls `list_client_sessions(..., status_filter="active")` in `try/except Exception` (log via `self.log.exception`, return True), returns True for an empty list, else builds the body and calls `ConfirmDialog.ask(self.mw, title=_("Start another session?"), body=body, verb=_("Create session"))`. Body (exact copy, spec §3): `_n("{client} has {count} active session:", "{client} has {count} active sessions:", n, client=client, count=n)`, then `"• " + name` for the first 5 (name = `info.get("session_name") or Path(info.get("session_path", "")).name`), then `_("…and {count} more", count=n - 5)` if `n > 5`, then a blank line and `_("Finish or close them in Sessions if they are done.")`; join with `"\n"`. Add the Bulgarian from spec §3 to `locales/bg.json` (plural key in the form the catalogue already uses for `_n`; copy an existing `_n` entry's shape). Patch the two existing tests and `render_guide.py` as listed under Files.

- [ ] **Step 4: Run, expect PASS**: the new file plus `tests/test_stale_session.py tests/audit/test_05_sessions_sweep.py tests/test_i18n_catalogue.py tests/test_actions_handler.py`.

- [ ] **Step 5: Commit** `feat(sessions): confirm before a new session while others are active`.

---

### Task 5: `shopify_tool/shipments.py`, the one writer

**Files:**
- Create: `shopify_tool/shipments.py`
- Create: `tests/test_shipments.py`

**Interfaces:**
- Produces:
  - `FILE_NAME = "shipments.csv"`, `COLUMNS = ["order_number", "courier", "tracking", "parcel_count", "weight_kg"]`
  - `upsert_shipments(session_path, rows) -> int` (rows: iterable of dicts; returns number of rows given)
  - `order_weights(session_path) -> dict[str, float]`
  - `order_key(order_number) -> str` = `str(order_number).strip().lstrip("#")` (public, Task 7 uses it)

- [ ] **Step 1: Write the failing tests** in `tests/test_shipments.py` (`tmp_path` as the session dir; read back with `csv.DictReader(open(..., encoding="utf-8-sig"))`):
  - `test_the_first_write_creates_the_file`: one row `{order_number "#1001", courier "PostOne", tracking "T1"}` → file exists, header == `COLUMNS`, row has `parcel_count "1"`, `weight_kg ""`; return value 1.
  - `test_the_same_key_is_replaced_in_place`: write A(#1,T1), B(#2,T2); then A(#1,T1, weight 1.5) → rows in order #1, #2 and #1's `weight_kg == "1.5"`.
  - `test_new_keys_are_appended`: then C(#3,T3) → 3 rows, C last.
  - `test_two_parcels_of_one_order_are_two_rows`: (#1,T1) and (#1,T2) → 2 rows.
  - `test_writing_twice_is_byte_identical`: same rows twice → `read_bytes()` equal.
  - `test_no_rows_touches_nothing`: `upsert_shipments(tmp_path, []) == 0`, no `shipments.csv` and no `.lock`.
  - `test_an_empty_tracking_raises_and_writes_nothing`: existing file; call with tracking `"  "` → `ValueError`; bytes unchanged.
  - `test_a_failed_replace_keeps_the_old_file`: existing file; monkeypatch `shopify_tool.shipments.replace_with_retry` to raise `PermissionError` → raises; bytes unchanged; `list(tmp_path.glob(".shipments_tmp_*")) == []`.
  - `test_order_weights_without_state_is_empty`: `order_weights(tmp_path) == {}`.
  - `test_order_weights_reads_the_state`: write `analysis/current_state.pkl` with a DataFrame `Order_Number ["#1","#1","#2","#3"]`, `Order_Volumetric_Weight [1.234, 1.234, 0.0, float("nan")]` via `to_pickle` → `{"1": 1.234}`.
  - `test_order_weights_without_the_column_is_empty`: pkl with only `Order_Number` → `{}`.

- [ ] **Step 2: Run, expect FAIL**: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_shipments.py`

- [ ] **Step 3: Implement** per spec §4.2 and §4.4 (`order_weights`). Lock and atomic write follow `shopify_tool/session_state.py:44-66` exactly: `with open(path.with_name(FILE_NAME + ".lock"), "a+") as lock, locked_file(lock):`, `tempfile.mkstemp(dir=session_path, prefix=".shipments_tmp_", suffix=".tmp")`, write with `csv.DictWriter(f, COLUMNS)` (`newline=""`, `encoding="utf-8-sig"`), `replace_with_retry(tmp, path)`, unlink tmp on `BaseException`. Validate all rows (strip; empty order_number/tracking → `ValueError`) before taking the lock. Store values as strings: `parcel_count` `str(int(row.get("parcel_count") or 1))`; `weight_kg` `""` if missing/empty else `str(round(float(w), 3))`. Module docstring names ADR 0024. Add a `ponytail:` comment on the merge noting that the whole file is rewritten per call, fine at session scale (hundreds of rows).

- [ ] **Step 4: Run, expect PASS** (same command) and `ruff check shopify_tool/shipments.py tests/test_shipments.py`.

- [ ] **Step 5: Commit** `feat(shipments): one upsert writer for <session>/shipments.csv`.

---

### Task 6: `pdf_processor` reports the stamped `(ref, tracking)` pairs

**Files:**
- Modify: `shopify_tool/pdf_processor.py` `load_csv_mapping` (~L329-418) and `process_reference_labels` (~L87-250, docstring + return dict)
- Test: `tests/test_reference_matching.py` (mapping) and `tests/test_pdf_processor.py` (result)

**Interfaces:**
- Produces: `mapping["by_ref"]: dict[str, list[str]]` (non-empty tracking only, CSV order); `result["shipments"]: list[tuple[str, str]]`.

- [ ] **Step 1: Write the failing tests**, following each file's existing CSV/PDF fixture helpers:
  - `test_by_ref_lists_each_refs_tracking_numbers`: CSV rows (R1,T1,"#1"), (R2,T2,"#1"), (R3,"","#2") → `by_ref == {"#1": ["T1", "T2"]}`.
  - `test_shipments_hold_only_stamped_refs`: a run where `#1` is stamped and `#2` is in the CSV but on no page → `result["shipments"] == [("#1", "T1")]`.
  - `test_shipments_are_empty_when_nothing_matched`: no page matched → `[]`.

- [ ] **Step 2: Run, expect FAIL**: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_reference_matching.py tests/test_pdf_processor.py`

- [ ] **Step 3: Implement.** Add `'by_ref': {}` to the per-encoding `mappings` dict; append the tracking when both ref and tracking are non-empty. Result: `stamped = set(stamped_refs)`; `shipments = [(ref, t) for ref in sorted((r for r in mapping['by_ref'] if r in stamped), key=reference_sort_key) for t in mapping['by_ref'][ref]]`. Document both in the docstrings.

- [ ] **Step 4: Run, expect PASS** (same command).

- [ ] **Step 5: Commit** `feat(reference): report stamped ref/tracking pairs`.

---

### Task 7: Reference labels writes shipments.csv

**Files:**
- Modify: `gui/reference_tool.py` (`_process` ~L62, `set_session` ~L119, `start` ~L198, `_on_result` ~L245); `locales/bg.json` (1 key)
- Test: `tests/test_reference_tool.py`

**Interfaces:**
- Consumes: `upsert_shipments`, `order_weights`, `order_key` (Task 5); `result["shipments"]` (Task 6).

- [ ] **Step 1: Write the failing tests** in `tests/test_reference_tool.py`, using its `host`, `files`, `_tool`, `_finish`, `_caught` helpers (the opened-session fixture gives a session path; the CSV fixture must contain a REF that matches a page, as the file's existing matched-run tests do):
  - `test_a_run_in_a_session_writes_shipments`: `_finish` → `<session>/shipments.csv` exists with a row for the stamped REF, `courier == "PostOne"`, `parcel_count == "1"`.
  - `test_the_weight_comes_from_the_session_state`: before the run, write `<session>/analysis/current_state.pkl` with that REF's order number (with or without `#`) and `Order_Volumetric_Weight` 0.75 → `weight_kg == "0.75"`.
  - `test_a_changed_folder_still_writes_to_the_session`: after `change_folder` to another dir (monkeypatch the dialog as the existing change-folder test does) → `shipments.csv` is in the session dir, not the chosen folder.
  - `test_a_failing_shipments_write_still_returns_the_labels`: monkeypatch `gui.reference_tool.upsert_shipments` to raise `OSError("locked")` → result has `output_file`, `result["shipments_error"] == "locked"`; the toast text is `"Labels saved, but shipments.csv was not updated. Details are in Logs."`.

- [ ] **Step 2: Run, expect FAIL**: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_reference_tool.py`

- [ ] **Step 3: Implement** per spec §4.4. Import at module level `from shopify_tool.shipments import order_key, order_weights, upsert_shipments` (the failure test patches `gui.reference_tool.upsert_shipments`). `set_session` stores `self._session = session_path` (also initialise `self._session = None` in `__init__`); `start` passes it as the last positional arg to `_process`; `_process(pdf_path, csv_path, folder, report, session=None)`, after the processor returns: if `session` and `result.get("shipments")`, build rows with `weights = order_weights(session)` and `weight_kg = weights.get(order_key(ref), "")`, then `upsert_shipments(session, rows)` inside `try/except Exception` → `logger.exception(...)`, `result["shipments_error"] = str(e)`. `_on_result`: when `result.get("shipments_error")`, emit `self.toast.emit(_("Labels saved, but shipments.csv was not updated. Details are in Logs."), str(output.parent))` instead of the normal toast, but still after `_open`. Add the Bulgarian: `"Етикетите са запазени, но shipments.csv не беше обновен. Подробности има в Журнал."` (check the catalogue's word for "Logs" and use it).

- [ ] **Step 4: Run, expect PASS**: `tests/test_reference_tool.py tests/test_i18n_catalogue.py`.

- [ ] **Step 5: Commit** `feat(reference): write shipments.csv for stamped labels`.

---

### Task 8: Full gate

- [ ] **Step 1:** `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` (about 10 min on the VM; run in the background). Expected: all pass. The only tolerated failures are ones that also fail on `origin/main` (historically 3 `test_label_printing` ZPL tests); name any such failure in the run note.
- [ ] **Step 2:** `ruff check .` → clean.
- [ ] **Step 3:** Push the branch. The PR body (Stage C) must include the courier-path table from spec §4.3 and the Windows-only checks from spec §7.
