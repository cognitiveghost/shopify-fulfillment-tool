# Fulfilment audit: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stop the blank window that flashes on New session. Move session create/open I/O off the UI thread, speed up
stock allocation, delete proven-dead code, run the suite in parallel, and write the audit report and its issues.

**Architecture:** One window-level helper, `MainWindow.run_session_job`, runs a session's I/O on the existing
`gui/worker.Worker`. While it runs the app shows a wait cursor and an app-wide event filter drops user input; the window
applies the result on the UI thread. The analysis change is internal to `_simulate_stock_allocation`. Parallel tests use
pytest-xdist, with per-worker XDG directories.

**Tech Stack:** Python 3.11 (CI) / 3.14 (VM), PySide6, pandas, pytest + pytest-qt + pytest-cov, and pytest-xdist (new).

**Spec:** `docs/superpowers/specs/2026-12-16-fulfilment-audit-design.md`. Read it first; its sections 1.x hold the
findings and file:line references this plan cites.

## Global Constraints

- **Worktree.** Work only in `/home/gloopy/Desktop/Projects/shopify-fulfillment-tool/.claude/worktrees/dr-63`, on branch
  `dr/63-audit-fulfilment-performance-legacy-code`. Never touch the packing-tool repo; only read it, in Task 2.
- **Commands.** Run tests with `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest <args>`. A hook blocks any other
  pytest form. Write test files with the Write/Edit tools, not shell heredocs.
- **Gate.** `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` passes, and so does `.venv/bin/ruff check .`
  (or `ruff check .`).
- **Git.** Use `/usr/bin/git`, one plain git command per Bash call, with no `&&`/`;` chains. Commit with
  `/usr/bin/git commit -F <absolute path to a message file>`, and end every commit message with:
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_0149XnVoFLFDTcm8FG3WqqY7
  ```
- **UI code rules.**
  - Never touch a widget from a worker thread; signals only.
  - Wrap every new user-facing string in `_()` from `shared.i18n` and add the Bulgarian to the catalogue
    (`tests/test_i18n_catalogue.py` enforces it). Reuse the existing strings named in the spec, which already have
    Bulgarian.
  - No hardcoded colours.
  - No `pyproject.toml`.
- **Data.** Never read or commit `~/Desktop/production info/`.
- **`shared/`.** Do not edit it. This PR does not need to.

## Review Focus

1. **Client switch mid-job:** the user switches client while a create/open job runs. The result must be dropped and
   logged, not applied to the new client. Tests are in Tasks 4 and 5.
2. **Worker raises:** create or open raises on the worker. The wait cursor is restored, input is unblocked, and
   `_session_job` is None afterwards. Tests are in Tasks 3, 4 and 5.
3. **Window closed during a job:** a late result must not crash on deleted widgets. The slots are bound methods of the
   window, so Qt drops them with it. The test is in Task 3.
4. **Order whose SKU cells are all blank, with no `Has_SKU` column:** it is still marked fulfillable, as before. The test
   is in Task 1.
5. **Parallel run touches real settings:** a test under xdist must not write the developer's `~/.config`. Task 6 checks
   that the XDG redirect is in place before any PySide6 import.

---

### Task 1: One-pass stock allocation and the profiling script

**Files:**
- Modify: `shopify_tool/analysis.py:682-685`, in `_simulate_stock_allocation`
- Create: `scripts/profile_analysis.py`
- Test: `tests/test_analysis_allocation_pass.py` (new)

**Interfaces:**
- Consumes:
  `analysis._simulate_stock_allocation(orders_df, stock_df, prioritized_orders, fifo_lots=None) -> (results, lot_allocations, final_stock)`
  and `analysis.stock_reason(sku, need, have)`.
- Produces: nothing new. The signature and outputs stay the same.

- [ ] **Step 1: Write the pinning tests** in `tests/test_analysis_allocation_pass.py`. Call `_simulate_stock_allocation`
  directly with small frames and no `Has_SKU` column:
  - `orders = pd.DataFrame({"Order_Number": ["A", "A", "B"], "SKU": ["S2", "S1", None], "Quantity": [9, 9, 1]})`
  - `stock = pd.DataFrame({"SKU": ["S1", "S2"], "Stock": [1, 1]})`
  - `prioritized = pd.DataFrame({"Order_Number": ["A", "B"], "item_count": [2, 1]})`

  The tests:
  - `test_reasons_list_skus_in_sorted_order`: `results["A"]["fulfillable"] is False` and
    `results["A"]["reason"] == "; ".join([stock_reason("S1", 9, 1), stock_reason("S2", 9, 1)])`.
  - `test_an_order_whose_skus_are_all_blank_is_still_fulfillable`: `results["B"] == {"fulfillable": True, "reason": ""}`.
  - `test_stock_is_deducted_for_fulfilled_orders`: build a second frame where order A needs S1×1 and S2×1, with stock 1
    each. Then `final_stock == {"S1": 0, "S2": 0}`.
- [ ] **Step 2: Run them on the unchanged code.** They must PASS, because they pin today's behaviour:
  `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/test_analysis_allocation_pass.py -q`.
  If one fails, the test is wrong: fix it to match today's output, and never change the code to fit the test.
- [ ] **Step 3: Replace the per-order groupby** with the seeded one-pass grouped sum given in spec §2.2. Change the
  annotation to `dict[str, dict]`. The later uses at `:720-737` and `:763-783` only call `.get` and `.items()`, so they
  need no change. Confirm that with `rg -n "required_quantities" shopify_tool/analysis.py`.
- [ ] **Step 4: Run the guards.**
  `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/test_analysis_allocation_pass.py tests/replay tests/test_analysis.py tests/test_analysis_results_1b.py tests/audit -q`
  Expected: all pass.
- [ ] **Step 5: Write `scripts/profile_analysis.py`.**
  - Arguments: `[COPIES=16] [OUT_DIR=<tempfile.mkdtemp()>]`.
  - It reads `tests/replay/fixtures/ALMA/2026-10-05_8` (`meta.json`, `../<meta["config"]>`, `orders.csv`,
    `memory_baseline.json`).
  - It concatenates `COPIES` copies of `orders.csv`, suffixing `Name` with `-{i}`, and writes `big_orders.csv` to
    `OUT_DIR`.
  - It times `core.read_orders_csv(path, config.get("column_mappings", {}))`, then cProfiles
    `core.analyse(orders, core.baseline_stock_df(baseline), config, history_df=None, current_session="profile")`.
  - It prints the row/order counts, both times, and `pstats` sorted by cumulative time, restricted to `shopify_tool`,
    top 25.
  - It needs a module docstring with the run command, and it inserts the repo root into `sys.path` the way
    `scripts/stress_ui.py` does if it needs to.
- [ ] **Step 6: Run** `.venv/bin/python scripts/profile_analysis.py 16 | head -40`. Write the `analyse` seconds and the
  `_simulate_stock_allocation` cumulative seconds into your report to the controller. The baseline was 2.06 s and
  1.09 s, and allocation is expected to be well under 0.2 s now.
- [ ] **Step 7: Run `ruff check .`, then commit** `shopify_tool/analysis.py`, `scripts/profile_analysis.py` and the test,
  with the message "Allocate stock in one grouped pass; add analysis profiler".

### Task 2: Delete the proven-dead code

**Files:**
- Modify: `gui/components/form_section.py`, `gui/pandas_model.py`, `gui/selection_helper.py`, `gui/selection_ring.py`,
  `shopify_tool/csv_utils.py`, `shopify_tool/profile_manager.py`, `shopify_tool/rules.py`,
  `shopify_tool/session_manager.py` and `gui/__init__.py`
- Delete: `gui/wheel_ignore_combobox.py`

**Interfaces:** none. This task only removes code.

- [ ] **Step 1: Prove each symbol is unused.** For each symbol in spec §1.4's first list, run
  `rg -n -w <name> /home/gloopy/Desktop/Projects/shopify-fulfillment-tool/.claude/worktrees/dr-63 /home/gloopy/Desktop/Projects/packing-tool/.claude/worktrees/dr-63`.
  Keep a list of the commands and their match counts for your report.
  - If the only match is the definition, delete it.
  - If anything else matches, docs included, keep the symbol and list it as "uncertain" in your report.
- [ ] **Step 2: Delete** each proven symbol, together with its docstring and any decorator.
  - In `gui/selection_ring.py`, delete only `SelectionRingDelegate`.
  - For `gui/wheel_ignore_combobox.py`, delete the file, and in `gui/__init__.py` its import, its `__all__` entry and the
    docstring line that names it.
  - Remove any import the deletions leave unused.
- [ ] **Step 3: Check.** `ruff check .` must be clean, then run
  `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q -x`. Expected: all pass.
- [ ] **Step 4: Commit** with the message "Remove code nothing references (audit 11)".

### Task 3: `MainWindow.run_session_job` and the input blocker

**Files:**
- Modify: `gui/main_window_pyside.py`. Set `self._session_job = None` next to `self._client_load_workers` (about
  `:175`). Add the helper, its two slots, and a module-level input-blocker class.
- Modify: `tests/session_queue_support.py`, to add `wait_session_jobs`.
- Test: `tests/test_session_jobs.py` (new)

**Interfaces:**
- Produces, for Tasks 4 and 5:
  - `MainWindow.run_session_job(fn: Callable[[], object], on_result: Callable[[object], None], on_error: Callable[[tuple], None]) -> bool`
  - `MainWindow._session_job: tuple[Worker, Callable, Callable] | None`
  - `wait_session_jobs(qtbot, win, timeout=10_000) -> None` in `tests/session_queue_support.py`, imported as
    `from session_queue_support import wait_session_jobs`.
  - `on_error` receives the `Worker` error tuple `(exctype, value, traceback_text)`.

- [ ] **Step 1: Write the failing tests** in `tests/test_session_jobs.py`. Use a real `MainWindow` with
  `FULFILLMENT_SERVER_PATH` set to `tmp_path`, as the fixture in `tests/test_new_session_warning.py:12-23` does. The
  tests:
  - `test_a_job_runs_and_delivers_its_result`: `fn` returns 42. After `wait_session_jobs`, `on_result` was called with
    42, `win._session_job is None`, and `QApplication.overrideCursor() is None`.
  - `test_a_failing_job_delivers_the_error_and_restores_the_cursor`: `fn` raises `OSError("x")`. Then `on_error` got a
    tuple whose `[0] is OSError`, `QApplication.overrideCursor() is None`, and `win._session_job is None`.
  - `test_a_second_job_is_refused_while_one_runs`:
    1. Start job 1 with `fn` blocking on a `threading.Event`.
    2. `run_session_job(...)` for job 2 returns False.
    3. Set the event and wait; job 1's result arrives and job 2's callbacks never run.
  - `test_a_job_started_from_a_result_callback_is_accepted`: job 1's `on_result` calls `run_session_job` for job 2. That
    returns True, and both results arrive.
  - `test_input_is_dropped_while_a_job_runs`:
    1. While a blocked job runs, `QTest.mouseClick(win.command_bar.<any enabled QPushButton>, Qt.LeftButton)` does not
       emit its `clicked` signal; connect a counter to prove it.
    2. After the job ends, the same click emits.
    Find a button with `win.command_bar.findChildren(QPushButton)` and pick one that `isEnabled()`.
  - `test_closing_the_window_mid_job_does_not_crash`: start a blocked job, `win.close()` and `win.deleteLater()`,
    release the event, then `qtbot.wait(200)`. No exception is raised, and `QApplication.overrideCursor() is None`.
- [ ] **Step 2: Run them.** `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/test_session_jobs.py -q`.
  Expected: they fail with AttributeError `run_session_job`.
- [ ] **Step 3: Implement** the helper exactly as spec §2.1 "One helper" describes.
  - The two slots are `_on_session_job_result(self, payload)` and `_on_session_job_error(self, error)`.
  - The blocker is a `QObject` subclass `_InputBlocker` with `eventFilter(self, obj, event) -> bool`, which returns True
    for `QEvent.Type.MouseButtonPress`, `MouseButtonRelease`, `MouseButtonDblClick`, `KeyPress`, `KeyRelease` and
    `Wheel`.
  - Create one blocker in `__init__`, parented to the window, and install and remove it on `QApplication.instance()`.
  - Do not connect `finished`.
  - Add a small `_end_session_job(self) -> tuple | None`. It takes the tuple, clears `_session_job`, removes the
    blocker and restores the cursor, or returns None when no job is running. Both slots call it
    first and return early on None, so a result landing after a close does nothing.
  - `MainWindow.closeEvent` (`:1425`) also calls it when a job is running, so a closed window never leaves the cursor
    overridden or input blocked app-wide. Add that to the close test: after `win.close()`,
    `QApplication.overrideCursor() is None`.
- [ ] **Step 4: Add `wait_session_jobs`** to `tests/session_queue_support.py` and run the tests again. Expected: PASS.
- [ ] **Step 5: Run `ruff check .`, then commit** with the message "Add run_session_job: session I/O on a worker,
  wait cursor, input held".

### Task 4: New session on workers, with no progress dialog

**Files:**
- Modify: `gui/actions_handler.py:74-185`, covering `_confirm_despite_active` and `create_new_session`
- Modify: the tests that call `create_new_session(`. Find them with `rg -n "create_new_session\(" tests`: today that
  is `tests/test_new_session_warning.py`, `tests/test_stale_session.py` and `tests/audit/test_05_sessions_sweep.py`.
- Modify: `scripts/render_guide.py:184`, to pump `QApplication.processEvents()` until `window._session_job is None`.
- Test: `tests/test_new_session_warning.py`

**Interfaces:**
- Consumes: `MainWindow.run_session_job` and `wait_session_jobs` (Task 3).
- Produces: `ActionsHandler.create_new_session()` now returns before the session exists. Callers wait with
  `wait_session_jobs`.

- [ ] **Step 1: Write the new regression tests** in `tests/test_new_session_warning.py`. They reuse its `main_window`
  and `asked` fixtures and add `qtbot`:
  - `test_creating_shows_no_extra_window_and_a_wait_cursor`:
    1. Call `create_new_session()`, then immediately assert
       `[w for w in QApplication.topLevelWidgets() if w.isVisible() and w is not main_window] == []` and
       `QApplication.overrideCursor() is not None`.
    2. Then `wait_session_jobs(qtbot, main_window)`, and assert `QApplication.overrideCursor() is None`,
       `main_window.findChildren(QProgressDialog) == []` and `_session_count(main_window) == 1`.
  - `test_a_failed_create_shows_the_error_and_keeps_the_session`:
    1. Open a session `first` (create it with `session_manager.create_session`, then `load_existing_session(first)` and
       wait).
    2. Monkeypatch `main_window.session_manager.create_session` to raise `SessionManagerError("boom")`, imported from
       `shopify_tool.session_manager`.
    3. Monkeypatch `gui.actions_handler.show_error` to record its calls.
    4. Create and wait. Then `main_window.session_path == first` and the recorded title is "The session wasn't created".
  - `test_two_quick_creates_make_one_session`: call `create_new_session()` twice with no wait between, then wait. Then
    `_session_count(main_window) == 1`.
  - `test_a_client_switch_during_create_keeps_the_window_on_the_new_client`:
    1. Monkeypatch `create_session` to set `main_window.current_client_id = "other"` before returning the real
       `create_session("acme")`.
    2. Wait. Then `main_window.session_path` is not the created path.
- [ ] **Step 2: Run** `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/test_new_session_warning.py -q`.
  Expected: the new tests FAIL, because the progress dialog is still there and create runs synchronously.
- [ ] **Step 3: Rewrite `create_new_session`** to spec §2.1 "Create", steps 1–6.
  - **Bound methods.** Use bound methods of `ActionsHandler` for `on_result`/`on_error`: `_on_active_listed`,
    `_on_active_list_failed`, `_on_session_created` and `_on_session_create_failed`.
  - **Remember the client** on `self` (`self._creating_for`) instead of in a closure.
  - **Error mapping.** Take `exctype` from `error[0]`, use `issubclass(exctype, SessionManagerError)` and then
    `issubclass(exctype, OSError)`, and reuse the existing `show_error` texts in each branch unchanged.
  - **Remove** the `QProgressDialog` import and block.
  - **Keep the name** `_confirm_despite_active` for the method that calls `ConfirmDialog.ask`. It now takes the active
    list: `_confirm_despite_active(self, active: list[dict]) -> bool`.
- [ ] **Step 4: Update the existing create call sites.** Add `wait_session_jobs(qtbot, <window>)` after every
  `create_new_session()` in the files listed above, adding `qtbot` to test signatures. Do the same in
  `scripts/render_guide.py`.
- [ ] **Step 5: Run.**
  `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/test_new_session_warning.py tests/test_stale_session.py tests/audit/test_05_sessions_sweep.py tests/test_actions_handler_bulk.py tests/test_session_jobs.py -q`
  Expected: all pass.
- [ ] **Step 6: Run the full suite, `-x -q`, then commit** with the message "New session: create on a worker, no
  progress window (AUDIT-11-1)".

### Task 5: Open session on a worker

**Files:**
- Modify: `gui/main_window_pyside.py:1259-1335`, in `load_existing_session`, and add the result/error methods.
- Modify: every test that calls `load_existing_session(`. Find them with `rg -n "load_existing_session\(" tests`:
  - `tests/test_session_restore.py`, `tests/test_results_screen.py` and `tests/test_shell.py`;
  - `tests/test_session_setup_layout.py`, `tests/test_session_load_failure.py` and `tests/test_save_session_queue.py`;
  - `tests/test_stale_session.py` and `tests/test_new_session_warning.py`;
  - `tests/audit/test_05_sessions_sweep.py` and `tests/audit/test_10_coverage_snapshot.py`.
- Modify: `scripts/render_guide.py:194`.
- Test: `tests/test_session_restore.py`

**Interfaces:**
- Consumes: `run_session_job` and `wait_session_jobs` (Task 3).
- Consumes unchanged: `MainWindow._load_session_analysis(self_like, session_path) -> bool`. Keep its body and its
  unbound use in `tests/test_session_load_failure.py` and `tests/audit/test_05_sessions_sweep.py`.
- Produces: `load_existing_session(path)` returns before the session is applied. Callers wait.

- [ ] **Step 1: Write the new tests** in `tests/test_session_restore.py`, reusing its window fixture or the one from
  `tests/test_new_session_warning.py`:
  - `test_opening_runs_off_the_ui_thread_and_applies_the_session`:
    1. Create a session and call `load_existing_session(path)`.
    2. Immediately assert `main_window._session_job is not None` and `QApplication.overrideCursor() is not None`.
    3. Wait, then assert `main_window.session_path == path` and `QApplication.overrideCursor() is None`.
  - `test_a_session_that_cannot_be_read_keeps_the_previous_one`:
    1. Open session `first`.
    2. Make session `second` with `analysis/current_state.pkl` containing `b"not a pickle"` and no report.
    3. Monkeypatch `gui.main_window_pyside.show_error` to record calls.
    4. Open `second` and wait. Then `main_window.session_path == first` and one error was shown, titled
       "The session wasn't loaded".

    A corrupt pickle with no `analysis_data.json` makes `_load_session_analysis` re-raise the pickle error, which is
    what this test needs. Check `:1166-1170`.
  - `test_a_client_switch_during_open_drops_the_result`: monkeypatch `main_window.session_manager.get_session_info` to
    set `main_window.current_client_id = "other"` and then return the real info. Wait. Then `main_window.session_path`
    is not the opened path.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Rewrite `load_existing_session`** to spec §2.1 "Open", steps 1–3.
  - The worker function is a method, `_read_session_for_open(self, path, config) -> tuple`. It may read
    `self.write_queue` and `self.session_manager`, which are thread-safe, and nothing else from `self`.
  - The callbacks are bound methods: `_on_session_read(self, payload)` and `_on_session_read_failed(self, error)`.
  - Store the client and the path in `self._opening` as `(client_id, path)`.
  - The apply step keeps today's order and statements, with the substitutions the spec lists.
  - Keep the `try/except Exception` around the apply step, with the same `show_error`.
- [ ] **Step 4: Update every caller** in the files above to wait with `wait_session_jobs(qtbot, win)`.
  - A test that calls `load_existing_session` on a `SimpleNamespace` or unbound needs a `run_session_job` that runs
    `fn` inline and calls `on_result`/`on_error`.
  - Also update `scripts/render_guide.py:194`, and check `rg -n "load_existing_session" scripts gui` for any other
    caller. `on_session_selected` (`:950`) needs no change.
- [ ] **Step 5: Run** the files above together with `tests/test_session_jobs.py`, then the full suite with `-x -q`.
  Expected: all pass.
- [ ] **Step 6: Run `ruff check .`, then commit** with the message "Open session: read on a worker, apply on the UI
  thread (AUDIT-11-2)".

### Task 6: Parallel test runs (pytest-xdist)

**Files:**
- Modify: `requirements-dev.txt`, `tests/conftest.py` (top of the file),
  `.github/workflows/build_release.yml:58` and `CLAUDE.md` ("Run & Test Commands")

**Interfaces:** none.

- [ ] **Step 1: Add the dependency.** Add `pytest-xdist>=3.8.0       # Parallel test runs (-n auto --dist loadfile)` to
  `requirements-dev.txt` after `pytest-cov`, then run `.venv/bin/python -m pip install "pytest-xdist>=3.8.0"`.
- [ ] **Step 2: Redirect the XDG directories.** At the very top of `tests/conftest.py`, before any PySide6 import, add
  the redirect from spec §2.4: `XDG_CONFIG_HOME`, `XDG_CACHE_HOME` and `XDG_DATA_HOME`, each a subdirectory of one
  `tempfile.mkdtemp(prefix=f"sft-tests-{os.environ.get('PYTEST_XDIST_WORKER', 'main')}-")`. Put a one-line comment on
  why: QSettings and QtWebEngine write under them, and parallel workers must not share them.
- [ ] **Step 3: Run serially.** `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` must pass. Then check that
  `~/.config/ShopifyFulfillmentTool/` did not change during the run: compare its mtime before and after, if it exists.
- [ ] **Step 4: Run in parallel three times.**
  `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q -n auto --dist loadfile -p no:cacheprovider`
  Note each wall time.
  - A test that fails only in parallel: find the shared state (a fixed path, an env var, a singleton) and fix the
    test's isolation.
  - If you cannot fix it in about 3 attempts, stop and report BLOCKED, listing the failing test ids.
- [ ] **Step 5: Change CI** at `.github/workflows/build_release.yml:58` to
  `python -m pytest -n auto --dist loadfile --cov=shopify_tool --cov=gui --cov=shared --cov-report=term --cov-fail-under=90`.
- [ ] **Step 6: Update `CLAUDE.md`.** Under "Run test suite", add the fast form
  `QT_QPA_PLATFORM=offscreen python -m pytest -n auto --dist loadfile` beside the serial one, with one line saying it is
  the fast local form.
- [ ] **Step 7: Commit** with the message "Run the suite in parallel with pytest-xdist (AUDIT-11)", and report the
  serial and parallel wall times.

### Task 7: Audit report and GitHub issues

**Files:**
- Create: `docs/audit/11-fulfilment-audit.md`

**Interfaces:**
- Consumes: the numbers reported by Tasks 1, 2 and 6, which the controller passes in.

- [ ] **Step 1: Read `docs/audit/10-coverage-and-snapshot.md`** for the style, then write
  `docs/audit/11-fulfilment-audit.md` with the sections spec §2.5 lists. Use ids `AUDIT-11-1` and up:
  - 1 is the flash and 2 is the open path, matching the commit messages;
  - the allocation change, each issue item and each report-only finding get their own id.

  Fill in the measured numbers:
  - the profile before/after, from Task 1;
  - the dead code removed, plus the uncertain list from Task 2;
  - the serial and parallel suite times, from Task 6;
  - the smoke result, by running `CI=1 QT_QPA_PLATFORM=offscreen timeout 120 .venv/bin/python run_dev.py; echo $?`
    and recording the exit code and any warning lines.

  Quote no production data.
- [ ] **Step 2: Open the five issues** in spec §2.5 with
  `gh issue create -R cognitiveghost/shopify-fulfillment-tool --title "<title>" --body-file <file>`, one per Bash call.
  Each body cites its `AUDIT-11-n` id and the file:line references from spec §1.3. Then add each issue's number next to
  its finding in the report.
- [ ] **Step 3: Commit** `docs/audit/11-fulfilment-audit.md` with the message "Audit 11: fulfilment performance,
  legacy and dead code report".
