# Fulfilment audit: flash, UI-thread I/O, allocation speed, dead code, parallel tests

Task: dev-runner 63 (Todoist 6j9QQGqqx75CF4jv). Branch `dr/63-audit-fulfilment-performance-legacy-code`, base `origin/main` 243a7a8
(F1-F3, PRs #393-#395, are merged). Size: bounded, so it ships as one draft PR plus GitHub issues.

The deliverable is an audit report at `docs/audit/11-fulfilment-audit.md` and the fixes below, in one PR. Larger refactors
become GitHub issues. Production data stays read-only and is never committed. No behaviour changes without a test.
The gate is `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` plus `ruff check .`.

## 1. What the audit found (measured 2026-12-16 on base 243a7a8)

### 1.1 The window that flashes on New session (root cause)
`gui/actions_handler.py:129-140` `create_new_session` builds a `QProgressDialog(..., self.mw)`, calls `show()`, and then
runs `session_manager.create_session` synchronously on the UI thread. A dialog with a parent is still its own native
window, and with no event loop running it is mapped but never painted. The result is a small blank window that stays
up for as long as the UNC writes take. The dialog is only `close()`d, never deleted, so each new session also leaks
one hidden dialog into `self.mw`.

Two things on the same path also block the UI thread:
- `_confirm_despite_active` (`actions_handler.py:74-84`) lists the client's sessions, statting every session folder over
  SMB (`session_manager.py:256-257`).
- The open path, `MainWindow.load_existing_session` (`main_window_pyside.py:1259`), first calls `_reset_session_state()`,
  which waits up to 10 s on the write queue (`:1240-1243`). It then reads `session_info.json`, `current_state.pkl` (or
  the xlsx), `analysis_stats.json` and the stock file for lots (`core.session_lot_table`), all on the UI thread.

### 1.2 Analysis speed
Profiled with `scripts/profile_analysis.py` (added by this PR). It takes the anonymised replay fixture
`tests/replay/fixtures/ALMA/2026-10-05_8` and copies it 16 times: 10,368 lines, 1,600 orders.
- `read_orders_csv` takes 0.02 s and `core.analyse` takes 2.06 s.
- `analysis._simulate_stock_allocation` costs 1.09 s of that, because it runs one pandas `groupby("SKU").sum()` per order
  (`analysis.py:682-685`).
- `rules.apply` costs 0.35 s, mostly `tag_manager.parse`/`add` called once per row (55k calls). This is report-only.
- `recalculate_statistics` costs 0.23 s (2 calls). This is report-only.

### 1.3 Repeated reads and UI-thread work (report and issues, not this PR)
- **Load:** stock and orders get a pandas parse and then a second full pass (`gui/file_handler.py:152`→`:295`→`core.py:430`,
  and `file_handler.py:479`). A folder input reads each part twice (`csv_utils.py:381`, `file_handler.py:568`) and adds an
  `rglob` (`file_handler.py:508`).
- **Open:** `session_info.json` is read 4 times (`ui_manager.py:659`, `main_window_pyside.py:1287`, `:1218`, `core.py:997`).
- **Analysis start/finish on the UI thread:**
  - a wait of up to 30 s on the write queue (`actions_handler.py:220`);
  - a stock re-read (`:332`);
  - a session_info read (`:307`);
  - a config re-read after the worker's write (`:309`, `main_window_pyside.py:566`);
  - a payload rebuild (`main_window_pyside.py:1337`, `orders_view.py:301`).
- **Worker side:** the history CSV is read twice (`core.py:840`, `fulfillment_history.py:134`).
- **Legacy:** there are two worker bases, `gui/background_worker.py` `BackgroundWorker` (QThread, one user:
  `session_browser_widget.SessionLoaderWorker`) and `gui/worker.py` `Worker` (QRunnable, used everywhere else). The
  mtime cache is inlined twice (`profile_manager.py:655`, `:728`) rather than shared.
- **Not a defect:** the packing dialog checks for a stale state twice (`actions_handler.py:644`, `:705`). This is
  deliberate: another PC may change the session while the dialog is open.
- **Already fine:** config reloads are mtime-cached, and `time.sleep` appears only in the atomic-write retries.

### 1.4 Dead code
Each symbol below has zero references in this repo or in packing-tool, tests included (`rg -n -w NAME` over both
repos finds only the definition):
- `gui/components/form_section.py` `set_label_width`
- `gui/pandas_model.py` `get_column_index`, `set_column_order_and_visibility`
- `gui/selection_helper.py` `get_checked_count`
- `gui/selection_ring.py` `SelectionRingDelegate`
- `shopify_tool/csv_utils.py` `validate_delimiter`, `suggest_delimiter_fix`
- `shopify_tool/profile_manager.py` `get_clients_root`, `get_stats_path`, `get_logs_path`
- `shopify_tool/rules.py` `reorder_rules`
- `shopify_tool/session_manager.py` `get_barcode_history_file`, `session_exists`
- `gui/wheel_ignore_combobox.py` (whole module; only `gui/__init__.py` re-exports it)

Code that only tests use goes in the report and stays in the code (owner's call):
- `gui/status_edge_delegate.py` and the rest of `gui/selection_ring.py`
- `theme_manager.is_dark_theme` and `toggle_theme`
- `elided_label.full_text`
- `report_selection_dialog.set_checked` and `generate_button`
- `orders_view.order_lines`
- `tag_manager.get_tag_color` and `get_category_tags`
- `profile_manager.add_set`, `delete_set` and `update_last_accessed`
- `session_manager.append_to_session_list`, `get_packing_lists_dir`, `get_stock_exports_dir` and `delete_session`
- `actions_handler._generate_single_report`

These are kept on purpose:
- `shared/style_lint.py` and `shared/i18n_check.py` are guards that tests enforce.
- `shared/guide/build.py` is a live CLI.

### 1.5 Tests and coverage
- **Suite:** 4,400 tests pass in 607 s. No single test is slow: the slowest takes 4.1 s
  (`test_results_toast.py::test_it_dismisses_itself`, which waits for the real JS toast timeout), and the top 40 add up
  to about 40 s. The time comes from breadth plus about 0.65 s of QWebEngine page setup in each `test_results_*` test.
- **Coverage:** 91% overall.
  - Areas the task names: `shipments.py` 96%, `speedy_labels.py` 95%, `reference_tool.py` 99%, `session_manager.py` 85%.
  - Under 80%: `actions_handler.py` 79% (the create error branches `:173-182` are untested), `file_handler.py` 79%,
    `background_worker.py` 33%, `client_directory.py` 68% and `wheel_ignore_combobox.py` 45% (dead).
- **Smoke:** headless `CI=1 run_dev.py` exits 0. It prints only environment noise (Mesa EGL, and a GC note at shutdown).

## 2. What this PR changes (owner's choices, 2026-12-16)

### 2.1 New session: no dialog, a wait cursor, I/O on workers
Owner: "Wait cursor, no window" and "also move create/open I/O to workers".

**One helper.** Add `MainWindow.run_session_job(fn, on_result, on_error) -> bool` to `gui/main_window_pyside.py`.
Only one session job runs at a time, and the window holds it in `self._session_job`, which is set to `None` in
`__init__` next to `_client_load_workers`.
- **Refusal.** While `self._session_job` is not None, the helper returns False and logs at info level. A user cannot
  click during a job (see input below), so only code can hit this.
- **Start.** Otherwise it does four things:
  1. calls `QApplication.setOverrideCursor(Qt.WaitCursor)`;
  2. installs the input blocker;
  3. builds `Worker(fn)` and stores `self._session_job = (worker, on_result, on_error)`; the tuple is also the strong
     reference;
  4. connects `worker.signals.result` to `self._on_session_job_result` and `worker.signals.error` to
     `self._on_session_job_error` (bound methods of the window, never closures), then starts the worker on
     `self.threadpool` and returns True.
- **Finish.** Each slot first ends the job, then calls back:
  1. takes the tuple and sets `self._session_job = None`;
  2. removes the input blocker;
  3. calls `QApplication.restoreOverrideCursor()`;
  4. calls `on_result(payload)` or `on_error(error)`.
- **Why the job ends first.** `Worker.run` emits `result` before `finished`, so ending the job on `finished` would make
  create's chained job B be refused. Do not use `finished` at all. A worker emits exactly one of `result` and `error`.
- **Input blocker.** It is a small `QObject` whose `eventFilter` returns True for `MouseButtonPress`,
  `MouseButtonRelease`, `MouseButtonDblClick`, `KeyPress`, `KeyRelease` and `Wheel`, and False for everything else. It
  is installed with `QApplication.instance().installEventFilter` and removed the same way.
  - Why (my call): today the UI thread is blocked for the whole create/open, so no input arrives. With the I/O on a
    worker, a click could otherwise start an analysis or an edit on the outgoing session, and its result would then land
    on the incoming one.
  - Window close and paint events still pass, and nothing is greyed out.
  - Test: while a job runs, a `QTest.mouseClick` on a command-bar button does nothing.

**Create** (`ActionsHandler.create_new_session`):
1. With no client, it warns and returns as today. It then captures `client = self.mw.current_client_id` and runs job A:
   `session_manager.list_client_sessions(client, status_filter="active")`.
2. A's result, on the UI thread:
   - If the current client has changed, log and stop.
   - If there are active sessions, ask the existing `ConfirmDialog`, building the text from the list. On cancel, stop.
   - Otherwise run job B: first `self.mw.write_queue.flush(timeout=10)`, logging a warning on timeout as
     `_reset_session_state` does today, then `session_manager.create_session(client)`.
   - Job A has already ended by then (see Finish above), so job B is accepted.
3. A's error: log it and carry on to job B, as today ("the warning must never stop a session being created").
4. B's result, on the UI thread:
   - If the client has changed, log it. The folder already exists, so do not switch to it.
   - Otherwise run the old success block unchanged, except that it calls `self.mw._reset_session_state(wait=False)`,
     because the flush already happened in B.
5. B's error: `error` is `(exctype, value, tb)`.
   - `SessionManagerError` → `show_error(self.mw, _("The session wasn't created"), _("Details are in Logs."))`.
   - `OSError` → the existing file-system message. Anything else → the existing generic branch.
   - Each branch logs the traceback text with `self.log.error`.
6. Delete the `QProgressDialog` block. `_confirm_despite_active` becomes a function that takes the active list and asks.
   `tests/test_actions_handler_bulk.py:203` checks that `ConfirmDialog.ask` lives inside `def _confirm_despite_active`,
   so keep that name for the asking part.

**Open** (`MainWindow.load_existing_session`):
1. Capture `client`, `config = dict(self.active_profile_config or {})` and the path. Run a job that:
   1. calls `self.write_queue.flush(timeout=10)` with the same warning as before;
   2. reads `info = session_manager.get_session_info(path)`;
   3. if there is `info`, calls the existing `MainWindow._load_session_analysis(scratch, path)` on
      `scratch = types.SimpleNamespace(analysis_results_df=None, analysis_stats=None, _state_stamp=None)`. Tests already
      call it unbound this way; keep its signature and body unchanged;
   4. if that loaded, computes `lot_table = core.session_lot_table(path, config)`;
   5. returns `(path, client, info, loaded, scratch, lot_table)`.
2. On the result: if `client != self.current_client_id`, log and stop. Otherwise run today's body in today's order, with
   these changes:
   - `_reset_session_state(wait=False)` replaces `_reset_session_state()`.
   - `session_info` comes from the result.
   - `_load_session_analysis(...)` is replaced by copying `scratch`'s three attributes onto `self` when `loaded` is true.
   - `self.lot_table = lot_table`.
   - Everything else stays as it is, including the undo reload, the labels, `_restore_session_inputs` and the toasts.
3. On error: log the traceback and `show_error(self, _("The session wasn't loaded"), _("Details are in Logs."))`.
4. **Behaviour change (my call):** a session that fails to read now leaves the previous session open instead of a
   half-reset window. This matches create ("a failed create keeps the open session as it was"). A test covers it.

**Callers and tests.** Every caller that expected synchronous behaviour now waits:
- **Shared test helper.** Add `wait_session_jobs(qtbot, win, timeout=10_000)` to `tests/session_queue_support.py`:
  `qtbot.waitUntil(lambda: win._session_job is None, timeout=timeout)`. Tests import it with
  `from session_queue_support import wait_session_jobs`, the same way they already import `gated`.
- **Test call sites.** After each `create_new_session()` / `load_existing_session()` call in a test, add
  `wait_session_jobs(qtbot, win)`, adding the `qtbot` fixture where it is missing. Today that is
  `tests/test_new_session_warning.py`, `tests/test_stale_session.py`, `tests/test_session_restore.py`,
  `tests/test_results_screen.py`, `tests/test_shell.py`, `tests/test_session_setup_layout.py`,
  `tests/test_session_load_failure.py`, `tests/test_save_session_queue.py`, `tests/audit/test_05_sessions_sweep.py` and
  `tests/audit/test_10_coverage_snapshot.py` (`rg -n "load_existing_session\(|create_new_session\(" tests`).
- **Unbound or SimpleNamespace callers.** A test that calls either method unbound on a `SimpleNamespace` needs the
  namespace to gain `run_session_job`. Either give it one that runs `fn` inline and calls the callbacks, or convert the
  test to a real window.
- **The confirm step.** Between job A and job B the window is idle while `ConfirmDialog` is open, so in tests
  `wait_session_jobs` returns after A. The tests patch `ConfirmDialog.ask` to answer synchronously, so job B starts
  within the same handler and the wait still covers it.
- **`scripts/render_guide.py:184,194`.** Pump `QApplication.processEvents()` until `window._session_job is None`.

**Regression tests** go in `tests/test_new_session_warning.py`:
- Right after `create_new_session()` returns, and before waiting: `[w for w in QApplication.topLevelWidgets() if
  w.isVisible() and w is not win]` is empty, and `QApplication.overrideCursor()` is not None.
- After `wait_session_jobs`: `QApplication.overrideCursor() is None`, `win.findChildren(QProgressDialog) == []`, and
  `win.session_path` is the new session.
- A create whose `create_session` raises `SessionManagerError` shows the error and keeps `session_path` unchanged.
- Calling create twice quickly creates one session.
- In `tests/test_session_restore.py` (or `test_session_load_failure.py`): opening a session whose pickle and report are
  both unreadable keeps the previous `session_path` and shows the error.

### 2.2 Stock allocation in one pass
In `analysis._simulate_stock_allocation` (`analysis.py:682-685`), replace the per-order groupby with one grouped sum:

```python
# Every order gets an entry, as the per-order groupby gave one (an empty Series
# when all its SKUs were NaN): a missing key would skip the order instead.
order_required_quantities: dict[str, dict] = {
    order_num: {} for order_num in orders_for_simulation["Order_Number"].dropna().unique()
}
grouped = orders_for_simulation.groupby(["Order_Number", "SKU"])["Quantity"].sum()
for (order_num, sku), qty in grouped.items():
    order_required_quantities.setdefault(order_num, {})[sku] = qty
```

The default `sort=True` keeps each order's SKUs in the same sorted order as before, so the reason strings do not change.
`dropna` drops NaN keys as before, and `sum` skips NaN quantities as before. The value type changes from `pd.Series`
to `dict`, so check every later use of `required_quantities` in both branches (the `.items()` loops, and anything that
calls Series-only methods) and keep them working. With the seeding above, every order keeps an entry, so this is meant
to change no output: the analysis and replay suites
(`tests/replay/test_replay.py`, `tests/test_analysis*.py`) must pass unchanged. The goal is for
`scripts/profile_analysis.py 16` to show allocation well under 0.2 s. Record the before and after numbers in the report.

`scripts/profile_analysis.py` holds the profiling code used for 1.2. It:
- takes `COPIES` (default 16) and an output directory (default: a `tempfile` dir);
- writes the scaled CSV only to that temp directory;
- prints the row/order counts, the `read_orders_csv` and `analyse` seconds, and the top 25 `shopify_tool` cumulative
  entries.

The fixture is already anonymised and committed. The script must never read `~/Desktop/production info/`.

### 2.3 Remove proven-dead code
Delete exactly the symbols in 1.4's first list. Before each deletion, re-run `rg -n -w <name>` over this repo and
`/home/gloopy/Desktop/Projects/packing-tool/.claude/worktrees/dr-63`. If anything other than the definition matches,
keep the symbol and add it to the report's uncertain list.
- For `gui/wheel_ignore_combobox.py`: delete the module, its import, its `__all__` entry and the docstring line in
  `gui/__init__.py`.
- For `gui/selection_ring.py`: only `SelectionRingDelegate` goes. `status_edge_delegate` still imports the rest.
- Drop imports that the deletions leave unused, so `ruff check .` passes.

### 2.4 Parallel tests with pytest-xdist
Owner: "Add pytest-xdist now".
- Add `pytest-xdist>=3.8.0  # Parallel test runs (-n auto)` to `requirements-dev.txt` and install it into `.venv`.
- `QSettings` and QtWebEngine write under the real home directory (`tests/conftest.py:325`), which parallel workers
  would share. At the very top of `tests/conftest.py`, before any PySide6 import, point `XDG_CONFIG_HOME`,
  `XDG_CACHE_HOME` and `XDG_DATA_HOME` at a fresh `tempfile.mkdtemp(prefix=f"sft-tests-{os.environ.get('PYTEST_XDIST_WORKER', 'main')}-")`.
  This also stops serial runs touching the developer's real settings.
- **CI.** In `.github/workflows/build_release.yml:58` the run becomes
  `python -m pytest -n auto --dist loadfile --cov=shopify_tool --cov=gui --cov=shared --cov-report=term --cov-fail-under=90`.
- **Docs.** In CLAUDE.md "Run & Test Commands", document `-n auto --dist loadfile` as the fast local form and keep the
  serial form.
- **Proof.** Run the full suite three times with `-n auto --dist loadfile`, and once serially. All four runs must pass.
  - A test that fails only in parallel has shared state. Fix the sharing (a fixed path, a process-global singleton) or
    mark it `@pytest.mark.xdist_group("serial")`. That mark only works with `--dist loadgroup`, so prefer a fix and
    record each one in the report.
  - Record the parallel wall time in the report next to the serial 607 s.

### 2.5 Report and issues
`docs/audit/11-fulfilment-audit.md` follows the style of `docs/audit/10-coverage-and-snapshot.md`. Each finding gets an
id `AUDIT-11-<n>`, and the report has these sections:
- the flash (1.1) and its fix;
- the profile before and after (1.2);
- repeated reads and UI-thread work (1.3), with what this PR moved and what stayed (the undo-history reload,
  `validate_file("stock")`, and `update_session_info_label` still read on the UI thread when a session opens);
- dead code removed, and the test-only list (1.4);
- tests and coverage (1.5), with the xdist result;
- the smoke result;
- the issues opened.

Open these GitHub issues with `gh issue create` on `cognitiveghost/shopify-fulfillment-tool`. Each body cites the
report's ids and its file:line references.
1. **Read each order/stock input once on load:** the CSV double pass, the folder double read and the rglob (1.3 Load).
2. **Move analysis start/finish I/O off the UI thread:** the 30 s flush wait, the stock re-read, the config re-read and
   the payload rebuild.
3. **Read session_info.json once per session open:** pass `info` through (`session_input_path` already takes an unused
   `info` argument, `session_manager.py:73`).
4. **Retire BackgroundWorker:** port `SessionLoaderWorker` onto `gui/worker.Worker`, then delete
   `gui/background_worker.py`.
5. **Read the history CSV once per analysis** (`core.py:840`, `fulfillment_history.py:134`).

## 3. Non-goals
- No changes to packing-tool. `shared/` stays untouched, so nothing needs syncing.
- No faster tag parsing in `rules.apply` and no `recalculate_statistics` changes. Both go in the report only.
- Code that only tests use is not removed.
- The double stale check in packing stays.
- Test bodies are not rewritten to make them faster beyond what xdist gives.

## 4. Left to the builder
- Log wording.
- Whether `run_session_job` takes `*args` or closures for `fn`. Closures must not capture widgets.
- Splitting `_confirm_despite_active`, as long as the name constraint above holds.
- The order of xdist fixes.
