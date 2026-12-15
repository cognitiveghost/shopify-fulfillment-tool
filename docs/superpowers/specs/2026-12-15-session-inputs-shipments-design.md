# Protect session inputs, warn on active sessions, one shipments.csv per session

Task: Todoist "Protect session inputs and write one shipments.csv per session" (dev-runner run 140,
branch `dr/58-protect-session-inputs-and-write-one-shi`).
Classification: **bounded**. Three independent parts (A, B, C), all in this repo. Packing Tool needs no change (§5).

No mockup. The only new UI is one confirm dialog, built from the existing `ConfirmDialog` (§3), and one warning toast (§4.5).

## 1. Why

- **A.** Every analysis run copies the chosen CSVs to `<session>/input/orders_export.csv` and `input/inventory.csv`
  with `shutil.copy2`, overwriting the earlier copy. A re-run with different files destroys the record of what the
  session first ran on. The copy happens before validation, so even a failed re-run overwrites. Merging several files
  also overwrites `input/merged_orders.csv` / `merged_stock.csv`.
- **B.** Operators start a new session while the client still has active ones, and nothing tells them.
- **C.** There is no record per session of which tracking number belongs to which order.

## 2. Part A: input files are never overwritten

### 2.1 Rule

Nothing ever overwrites a file in `<session>/input/`. A new input gets a new name: `orders_export.csv`, then
`orders_export_2.csv`, `orders_export_3.csv`, and so on. The same applies to `inventory.csv` and the merged files
`merged_orders.csv` / `merged_stock.csv`. `session_info.json` records the name actually used in `orders_file` /
`stock_file`, and every reader follows those keys.

Scope (my call): the rule covers the operator's input CSVs, meaning these four base names and their `_N` siblings.
`input/shopify_config.json` is the run's config snapshot, rewritten atomically on every run
(`core.py` ~L1372). It is not an input the operator chose, so it stays as it is.

### 2.2 The one helper

New function in `shopify_tool/session_manager.py` (module level, not a method, so `core.py` and `gui/` can both call it):

```python
def store_input(src, input_dir, base_name: str, current_name: str | None = None) -> str:
    """Put src into input_dir without overwriting anything; return the file name used."""
```

Steps, in order:
1. **Already there.** If `src` is a file inside `input_dir` (compare `Path(src).resolve().parent` with
   `Path(input_dir).resolve()`), return `Path(src).name` and copy nothing. This covers a restored session, whose stock
   path is the session's own copy, and merged files, which are already written into `input/`.
2. **Unchanged.** If `current_name` is given, `input_dir/current_name` exists, and
   `filecmp.cmp(src, that, shallow=False)` holds, return `current_name` and copy nothing. A re-run with the same file
   does not pile up `_2`, `_3` copies.
3. **New file.** Otherwise try `base_name`, then `{stem}_2{suffix}`, `{stem}_3{suffix}`, and so on. For each candidate,
   open it with `open(dest, "xb")` (exclusive create, so two PCs can't claim the same name), copy the bytes with
   `shutil.copyfileobj`, close it, then `shutil.copystat(src, dest)`. On `FileExistsError`, try the next number. If the
   copy fails after the create, unlink the partial `dest` and re-raise. Return `dest.name`.

`base_name` is `"orders_export.csv"`, `"inventory.csv"`, `"merged_orders.csv"` or `"merged_stock.csv"`.

### 2.3 Readers of the stored names

A second helper in `shopify_tool/session_manager.py`:

```python
def session_input_path(session_path, kind: str) -> Path | None:
    """The session's stored input file for kind ("orders" or "stock"), or None."""
```

It reads `<session>/session_info.json` directly (plain `json.load`, no lock, because it is read-only). It returns
`None` when the file is missing. Behaviour:
- `session_info.json` is missing or unreadable, or has no `{kind}_file` key: fall back to the legacy name
  (`orders_export.csv` / `inventory.csv`). Old sessions keep working.
- The key is present and `null`: return `None`. A memory-mode re-run nulls `stock_file`, so the old stale
  `inventory.csv` is no longer read.
- Otherwise `<session>/input/<recorded name>`, or `None` if that file is missing.

Call sites (all found by grep; there are no others in `shopify_tool/`, `gui/`, `shared/`):

| Site | Today | Change |
|---|---|---|
| `shopify_tool/core.py` `_validate_and_prepare_inputs` (~L519-543) | `shutil.copy2` to fixed names | `store_input(...)` for orders and stock, passing the current recorded names from `session_manager.get_session_info(working_path)`; record the returned names |
| `shopify_tool/core.py` `session_lot_table` (~L998) | `input/inventory.csv` | `session_input_path(session_path, "stock")` |
| `gui/ui_manager.py` (~L680) stock-age mtime | `get_input_dir(...) / "inventory.csv"` | `session_input_path(session_path, "stock")`; `None` gives the same blank age as a missing file |
| `gui/main_window_pyside.py` `_restore_session_inputs` (~L1211) | `info.get("stock_file") or "inventory.csv"` | `session_input_path(session_path, "stock")` (stock only, as today) |
| `gui/file_handler.py` `merge_and_save_files` (~L722-736) | `to_csv` to `input/merged_{type}.csv`, overwriting | in session mode, write the merge to a temp file outside `input/`, then `store_input(tmp, input_dir, f"merged_{file_type}.csv")` and use the returned path. No session: unchanged (system temp dir) |
| `scripts/build_replay_fixtures.py` `_orders_file` (~L70) | `merged_orders.csv` else `orders_export.csv` | `session_input_path(session, "orders")`. Keep the merged-first fallback only for sessions whose `orders_file` key is absent |
| `scripts/render_guide.py` (~L187) | `next((latest / "input").glob("*orders*.csv"))` | `session_input_path(latest, "orders")` |
| `gui/main_window_pyside.py` `_restore_session_inputs` docstring (~L1192) | says "under fixed names" | reword: "under names recorded in session_info.json" |

`undo_manager.py`, `session_lifecycle.py`, `session_state.py` and `gui/actions_handler.py` read no input file by name
(checked), so they need no change.

### 2.4 Known and accepted

- The copy still happens before validation, so a failed re-run now leaves a new `_N` file and repoints
  `session_info` at it. That is no worse than today, which overwrites. Moving the copy after validation is out of scope.
- `session_info` records only the latest name. Earlier copies stay on disk, unreferenced. No history list (YAGNI).

## 3. Part B: warn before creating a session while others are active

**Owner's answer: a confirm dialog on create. Nothing happens on client select.**

- The only GUI path that creates a session is `ActionsHandler.create_new_session` (`gui/actions_handler.py` ~L74).
  `run_analysis` refuses without a session, and selecting a client creates none. The `core` auto-create path is
  reached only from tests and scripts, so it gets no warning.
- At the top of `create_new_session`, after the client check, call
  `self.mw.session_manager.list_client_sessions(client_id, status_filter="active")`. **Active** means stored status
  `active`, the only "open" status there is (`VALID_STATUSES`). If the call raises, log it and go on without
  warning: the warning must never stop a session being created.
- Callers that create a session while one is active must not block on the modal. `scripts/render_guide.py`
  (~L182) patches `ConfirmDialog.ask` to return True before it calls `create_new_session`. So do
  `tests/test_stale_session.py::test_a_failed_new_session_keeps_the_open_one` (~L155) and
  `tests/audit/test_05_sessions_sweep.py::test_a_new_session_starts_without_the_previous_orders` (~L165), via
  `monkeypatch.setattr("shared.components.confirm_dialog.ConfirmDialog.ask", lambda *a, **k: True)`. Both open an
  active session before creating a new one.
- If the list is non-empty, call `ConfirmDialog.ask(self.mw, title=..., body=..., verb=...)` (reused from
  `shared/components/confirm_dialog.py`; Cancel is the default button). If it returns False, return and create
  nothing.
- Text, all via `_()`/`_n()` with Bulgarian in `locales/bg.json`:
  - title: `"Start another session?"`
  - body: `_n("{client} has {count} active session:", "{client} has {count} active sessions:", n, ...)`, then one
    line per session, `• {session_name}`, at most 5, then `_("…and {count} more", count=n - 5)` when there are more.
    End with `_("Finish or close them in Sessions if they are done.")`.
  - verb: `"Create session"`.
- **Bulgarian (implementer's call, check with the catalogue style):** "Да започне ли нова сесия?";
  "{client} има {count} активна сесия:" / "{client} има {count} активни сесии:"; "…и още {count}";
  "Приключете или затворете ги в Сесии, ако са готови."; "Създай сесия".
- The client name shown is `self.mw.current_client_id`. Session names come from `info["session_name"]`, falling back
  to the folder name of `info["session_path"]` when the key is missing.

## 4. Part C: one shipments.csv per session

### 4.1 File

`<session>/shipments.csv` (session root; there is no output folder). UTF-8 with BOM (`utf-8-sig`), comma, header row:

```
order_number,courier,tracking,parcel_count,weight_kg
```

- `order_number`: text as given by the caller (for PostOne, the REF exactly as in the export, e.g. `#123456` or `12345`).
- `courier`: text.
- `tracking`: text, never empty.
- `parcel_count`: integer, default `1`.
- `weight_kg`: decimal with up to 3 places, or empty when not known.

The ADR is `docs/adr/0024-one-shipments-file-per-session.md`.

### 4.2 The one writer

New module `shopify_tool/shipments.py`:

```python
FILE_NAME = "shipments.csv"
COLUMNS = ["order_number", "courier", "tracking", "parcel_count", "weight_kg"]

def upsert_shipments(session_path, rows) -> int:
    """Merge rows into <session>/shipments.csv keyed by (order_number, tracking); return how many rows were given."""
```

- Each input row is a dict with `order_number`, `courier` and `tracking` required, plus optional `parcel_count`
  (default 1) and `weight_kg` (default empty). A row with an empty `order_number` or `tracking` (after `str().strip()`)
  raises `ValueError` before anything is written.
- Under a sidecar lock: `with open(path.with_name(FILE_NAME + ".lock"), "a+") as lock, locked_file(lock):`, the same
  pattern as `session_state.save_state`:
  1. Read the existing file with `csv.DictReader` (`utf-8-sig`) if it exists. Missing file = no rows.
  2. Merge. The key is `(order_number.strip(), tracking.strip())`. A given row replaces the existing row with the same
     key, in place (keeping its position). New keys are appended in the order given. Duplicate keys within one call:
     the last one wins.
  3. Write to a temp file in the session dir (`tempfile.mkstemp(dir=..., prefix=".shipments_tmp_", suffix=".tmp")`),
     using `csv.DictWriter` with `COLUMNS` and `newline=""`, then `replace_with_retry(tmp, path)` from
     `shared/atomic_write.py`. On any exception, unlink the temp file and re-raise.
- Calling it twice with the same rows leaves a byte-identical file (idempotent).
- `rows` empty: return 0 without touching the disk (no lock, no file).
- The session dir missing raises (`FileNotFoundError` from the lock open). The caller handles it.
- `FileLockError` (lock not acquired in 5 s) propagates.
- No `shared/` change. `atomic_write_json` is JSON-only, and `replace_with_retry` + `locked_file` are already public.

### 4.3 Courier paths: the inventory (for the PR description)

A full sweep of `shopify_tool/`, `gui/`, `shared/` found **one** path that has courier tracking numbers:

| Path | Tracking source | Calls the writer |
|---|---|---|
| Reference labels (`gui/reference_tool.py` → `shopify_tool/pdf_processor.process_reference_labels`) | PostOne "Shipments-…" export, column 1, matched to label pages | **yes**, §4.4 |
| Barcode/QR labels (`shopify_tool/barcode_processor.py`) | none (only the Shopify shipping-method text) | no |
| Packing lists, stock exports, volumetric weights | none | no |

There are no DPD, DHL or Speedy API calls and no tracking import. **Owner's answer: the writer is ready, with no new
path.** Future courier tools call `upsert_shipments`. The PR description repeats this table.

### 4.4 Reference labels feeds it

**Owner's answer: stamped REFs only.** Only CSV rows whose REF was stamped on a page in that run.

`shopify_tool/pdf_processor.py`:
- `load_csv_mapping` also builds `'by_ref': {ref: [tracking, ...]}` (non-empty tracking only, CSV order). The
  existing keys are unchanged.
- `process_reference_labels` adds one key to its result: `'shipments': [(ref, tracking), ...]`. That is every
  `(ref, tracking)` from `mapping['by_ref']` whose ref is in `set(stamped_refs)`, sorted by `reference_sort_key(ref)`,
  then CSV order. A REF with several tracking numbers (several parcels) gives several pairs. The function writes no
  shipments itself, so it stays session-agnostic.

`shopify_tool/shipments.py` also gets:

```python
def order_weights(session_path) -> dict[str, float]:
    """Order_Volumetric_Weight per order from the session state; {} when there is none."""
```

It reads `<session>/analysis/current_state.pkl` with `pd.read_pickle`. When the file or the columns
`Order_Number` / `Order_Volumetric_Weight` are missing, or the read fails, it returns `{}` and logs at debug. Keys
are `order_key(order_number)` (public: the reference tool uses it), i.e. `str(x).strip().lstrip("#")`. It takes the first weight per order (the column
is per order, repeated per line). Values that are NaN or `<= 0` are left out. A `0.0` means the weight engine knew
none of the order's SKUs (`fillna(0.0)` in `weight_calculator.py`), not a real weight.

**Owner's answer on weight: volumetric from the analysis.** `weight_kg` = `round(order_weights[order_key(ref)], 3)`,
or empty.

`gui/reference_tool.py`:
- `set_session` also keeps `self._session = session_path` (it already derives the folder from it).
- `start()` passes `self._session` to `_process`.
- `_process(pdf_path, csv_path, folder, report, session)` runs `process_reference_labels` as today. Then, if
  `session` is set and `result["shipments"]` is non-empty, it builds rows
  `{"order_number": ref, "courier": "PostOne", "tracking": t, "parcel_count": 1, "weight_kg": weight-or-""}` and
  calls `upsert_shipments(session, rows)`. All of this is still on the worker thread.
  - A shipments failure must not fail the label run. The PDF is already saved. Catch `Exception`, log it with
    `logger.exception`, and set `result["shipments_error"] = str(e)`.
- `_on_result`: if `result.get("shipments_error")`, emit the toast
  `_("Labels saved, but shipments.csv was not updated. Details are in Logs.")` with the output folder, instead of the
  normal "labels saved" toast. Otherwise behaviour is as today.
- **Unverified matches write rows too (my call).** The `(ref, tracking)` pair comes from PostOne's own export,
  not from the page, so it is right whatever matched the page. Stamping only decides which REFs belong to this
  session. The risk is a wrong name-fallback stamp: it is already rare (exactly one name, carrying exactly one REF)
  and already flagged unverified in the footer.
- `courier` is the constant `"PostOne"` (my call): the export is PostOne's, and the service column
  (`ONE TRACK`, …) is not a courier.
- A run in a changed folder (`change_folder`) still writes to the session's `shipments.csv`: the session is the
  same session.

### 4.5 Old sessions, undo, archive

- Nothing reads `shipments.csv` yet, so a session without one opens exactly as today. The first Reference labels run
  creates it.
- Undo (`undo_manager.py`) does not touch it. A Reference labels run is not an undoable edit today.
- Archive moves the whole client folder (ADR 0020), so the file goes with it. Session deletion, if any, takes the
  session folder.
- `session_index.json` and the session browser ignore files at the session root.

## 5. Packing Tool (report only, no change)

Packing Tool reads `packing_lists/*.json` and the `session_info.json` keys `pc_name` and `started_at`. It writes
`session_info.packing_progress` (under the `.lock` sidecar) and its own `packing/` folder. It never opens `input/` and
has no tracking or shipments code. Renamed input files and a new `<session>/shipments.csv` are both invisible to it.
Its scans treat a new top-level **directory** under `CLIENT_X` as a session. A file inside a session folder is never
treated that way.

## 6. Tests (pinned)

New or changed, all `QT_QPA_PLATFORM=offscreen`:
- `tests/test_session_inputs.py` (new): `store_input` never overwrites (existing file bytes unchanged, `_2` created);
  `_3` after `_2`; a source already inside `input/` is returned without a copy; identical bytes to `current_name`
  reuse it; different bytes create `_N`; a partial copy is removed on failure (monkeypatch `copyfileobj` to raise);
  `session_input_path` covers the legacy fallback, null key → None, recorded name, and missing file → None.
- `tests/test_core_inputs.py`: a second session run with different orders keeps `orders_export.csv` byte-identical,
  writes `orders_export_2.csv`, and `session_info.orders_file == "orders_export_2.csv"`. A re-run with the same files
  adds no file.
- `tests/test_shipments.py` (new): create on a missing file; upsert replaces in place and appends new keys;
  idempotent (two identical calls give a byte-identical file); empty rows write nothing; empty tracking raises
  `ValueError` and leaves the file unchanged; a failing replace (monkeypatch `replace_with_retry` to raise) leaves the
  old file intact and no `.shipments_tmp_*` behind; `order_weights` covers a missing pkl → `{}`, `#` stripping, and
  zero/NaN left out.
- `tests/test_pdf_processor.py` / `tests/test_reference_matching.py`: `by_ref` built; `result["shipments"]` holds only
  stamped refs.
- `tests/test_reference_tool.py`: `_process` with a session writes `shipments.csv`; without a session it writes none;
  a raising `upsert_shipments` gives `shipments_error` and the warning toast.
- `tests/test_actions_handler.py`: with active sessions, `create_new_session` asks (monkeypatch
  `shared.components.confirm_dialog.ConfirmDialog.ask`). Refusing creates nothing; accepting creates. With none
  active, it does not ask. If `list_client_sessions` raises, it creates without asking.
- Restore / lot-table / stock-age tests follow `session_info` (`tests/test_session_restore.py`,
  `tests/test_lot_allocation.py`).
- Unchanged and green: `tests/replay/`, `tests/test_session_manager.py`, `tests/test_i18n_catalogue.py`.

Gate: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` and `ruff check .`.

## 7. Windows-only checks (flag in the PR, not testable on the Linux dev VM)

- `open(dest, "xb")` exclusive create on an SMB share (maps to `CREATE_NEW`). Expected to hold, but confirm by
  creating a second session copy from two PCs.
- `locked_file` on `shipments.csv.lock` uses `msvcrt.locking` on Windows, the same mechanism `session_state` and
  `fulfillment_history` already use over SMB.
- `replace_with_retry` while Excel has `shipments.csv` open. Excel holds a lock, so the replace retries for about 5 s
  and then the run shows the shipments warning toast. The labels are still saved. Note in the PR that the operator
  should close the file in Excel.

## 8. Out of scope

- A DPD/DHL/Speedy tracking path or a generic shipments import.
- Reading `shipments.csv` anywhere (Shopify fulfilment upload, UI view).
- Moving the input copy after validation; an input history in `session_info`.
- Any `shared/` or Packing Tool change.
