# Audit 11: fulfilment performance, legacy and dead code report

Started 2026-12-16 from `docs/superpowers/specs/2026-12-16-fulfilment-audit-design.md` (spec sections 1 and 2.5) and
`docs/superpowers/plans/2026-12-16-fulfilment-audit.md`, on base 243a7a8. Branch
`dr/63-audit-fulfilment-performance-legacy-code`. Ids are `AUDIT-11-n`; the commit messages for 1, 2 and the suite
use the same ids. Quoted line numbers are as of base 243a7a8 unless marked otherwise.

## Summary

| Id | Finding | Status | Commit(s) |
|---|---|---|---|
| AUDIT-11-1 | New session flashes a blank progress window | Fixed | dea1ccb, 2e9f06b |
| AUDIT-11-2 | Open session does its I/O on the UI thread | Fixed | 0645ff9 |
| AUDIT-11-3 | Stock allocation runs one groupby per order | Fixed | 5beb1d4 |
| AUDIT-11-4 | 13 unreferenced symbols and one unused module | Removed | bec462c |
| AUDIT-11-5 | Suite takes about 10 minutes serially | Parallel run added | b9d000f |
| AUDIT-11-6 to -10 | Repeated reads and UI-thread work | Reported, issues [#396](https://github.com/cognitiveghost/shopify-fulfillment-tool/issues/396) to [#400](https://github.com/cognitiveghost/shopify-fulfillment-tool/issues/400) | none |
| AUDIT-11-11 to -14 | Report-only findings | Reported | none |
| AUDIT-11-15, -16 | Test flake and teardown error | Reported, not reproduced in a fix | none |

## AUDIT-11-1: the window that flashes on New session

Found: `create_new_session` built a `QProgressDialog` with the main window as parent, showed it, and then ran
`session_manager.create_session` on the UI thread. With no event loop running the dialog was mapped but never painted,
so a small blank window stayed up for as long as the UNC writes took. The dialog was closed and never deleted, so each
new session leaked one hidden dialog into the window.

Fix: the progress dialog is gone. The wait cursor shows while the work runs. `MainWindow.run_session_job` (dea1ccb)
runs the session I/O on a worker. Input is held by a transparent overlay that covers the window only while a job
runs; it is per window, not an app-wide event filter, because the app-wide filter crashed intermittently under
offscreen Qt and was dropped. The overlay grabs the keyboard, but that does not stop `QShortcut`s, so the window's
shortcuts (Ctrl+R, Ctrl+Z, F5…) are switched off for the job too. The result is applied on the UI thread by signal. The window's slots are bound methods,
so a result that arrives after the window is closed is dropped with the window.

Tests: `tests/test_session_jobs.py` (new), `tests/test_new_session_warning.py`, `tests/test_session_restore.py`.

## AUDIT-11-2: the open path reads on the UI thread

Found: `MainWindow.load_existing_session` first reset the session state (waiting up to 10 s for the write queue), then
read `session_info.json`, the analysis state and the stock file for lots, all on the UI thread.

Fix (0645ff9): the write flush, the session info read and the analysis read run as one job on a worker under the
wait cursor. The apply step stays on the UI thread in its current order. A read that fails keeps the previously open
session. A client switch during the read drops the result and logs it. Callers that expected a synchronous open now
wait for the session job.

Tests: `tests/test_session_jobs.py`, `tests/test_session_load_failure.py`, `tests/test_stale_session.py`.

## AUDIT-11-3: stock allocation in one pass

Profiled with `scripts/profile_analysis.py` (added in 5beb1d4). It takes the anonymised ALMA fixture
`tests/replay/fixtures/ALMA/2026-10-05_8` and copies it 16 times: 10,368 rows, 1,600 orders. It never reads
`~/Desktop/production info/`.

| Measure | Before | After |
|---|---|---|
| `core.analyse` | 0.66 s | 0.29 s |
| `_simulate_stock_allocation` (cumulative) | 0.84 s | 0.02 s |
| `read_orders_csv` | 0.02 s | 0.02 s |

Re-run on the final branch: `analyse` 0.31 s, `_simulate_stock_allocation` 0.02 s.

Fix: `analysis._simulate_stock_allocation` makes one grouped sum over `(Order_Number, SKU)` and seeds every order with
an entry, as the per-order groupby did, so an order whose SKUs are all blank is still fulfillable. The value type of
`required_quantities` changes from `pd.Series` to `dict`, and every later use in both branches was checked.
Replay and analysis tests pass unchanged. Tests: `tests/test_analysis_allocation_pass.py` (new).

## AUDIT-11-4: dead code removed

Each symbol had zero references in this repo or in packing-tool, tests included, at the time it was removed (`rg -n -w`
over both repos, re-run before each deletion):

- `gui/components/form_section.py` `FormSection.set_label_width`
- `gui/pandas_model.py` `get_column_index`, `set_column_order_and_visibility`
- `gui/selection_helper.py` `get_checked_count`
- `gui/selection_ring.py` `SelectionRingDelegate` (the rest of the module stays: `status_edge_delegate` imports it)
- `shopify_tool/csv_utils.py` `validate_delimiter`, `suggest_delimiter_fix`
- `shopify_tool/profile_manager.py` `get_clients_root`, `get_stats_path`, `get_logs_path`
- `shopify_tool/rules.py` `reorder_rules`
- `shopify_tool/session_manager.py` `get_barcode_history_file`, `session_exists`
- `gui/wheel_ignore_combobox.py`: the whole module, with its import, `__all__` entry and docstring line in `gui/__init__.py`

Uncertain list: none. Every symbol matched only its own definition.

Test-only code, kept on purpose (owner's call, AUDIT-11-13): `gui/status_edge_delegate.py` and the rest of
`gui/selection_ring.py`; `theme_manager.is_dark_theme` and `toggle_theme`; `elided_label.full_text`;
`report_selection_dialog.set_checked` and `generate_button`; `orders_view.order_lines`; `tag_manager.get_tag_color`
and `get_category_tags`; `profile_manager.add_set`, `delete_set` and `update_last_accessed`;
`session_manager.append_to_session_list`, `get_packing_lists_dir`, `get_stock_exports_dir` and `delete_session`;
`actions_handler._generate_single_report`. `shared/style_lint.py`, `shared/i18n_check.py` and `shared/guide/build.py`
are kept because tests enforce them or they are a live CLI.

## AUDIT-11-5: the suite runs in parallel

Found: the suite took 620 s serially (spec §1.5 measured 607 s on the base). No single test is slow; the time is
breadth and QtWebEngine page setup.

Fix (b9d000f): `pytest-xdist` is added to `requirements-dev.txt`. At the top of `tests/conftest.py`, before any PySide6
import, `XDG_CONFIG_HOME`, `XDG_CACHE_HOME` and `XDG_DATA_HOME` point at a per-worker temp root, so parallel workers
do not share QSettings or QtWebEngine state, and serial runs no longer write the developer's real settings. One test
leaked: `tests/test_server_connection.py` reset the process-global QSettings user path to the real `~/.config`. It is
fixed. CI runs `python -m pytest -n auto --dist loadfile ...` (`.github/workflows/build_release.yml`), and CLAUDE.md
documents the fast form next to the serial one.

Result: `-n auto --dist loadfile` ran three times at 191 s to 196 s, all passing with 4416 tests. The serial run took
620 s before the change.

Coverage: not re-measured in this PR. The CI gate is still `--cov-fail-under=90`.

Smoke: `CI=1 QT_QPA_PLATFORM=offscreen timeout 120 .venv/bin/python run_dev.py` exits 0. It prints only environment
noise: Qt's OpenGL, Vulkan and GBM fallback lines, `VMware: No 3D enabled` and `MESA-EGL: failed to create dri2 screen`.

## AUDIT-11-15: a QtWebEngine crash at report flush (flake, not reproduced)

One segfault in 15 runs of `tests/test_session_jobs.py`, inside a QtWebEngine GPU thread at pytest's report flush.
Uncertain: no cause is established. Recorded as a known flake.

## AUDIT-11-16: a teardown error (not reproduced)

`tests/test_file_handler.py::test_clearing_the_stock_slot_keeps_run_analysis_alive_in_memory_mode` once reported
`Signal source has been deleted` at teardown during a parallel run. It has not reproduced since. Report only.

## AUDIT-11-6 to -10: repeated reads and UI-thread work

This PR moved the open and new-session paths (AUDIT-11-1, -2) off the UI thread. The rest stayed and is listed in
the issues below.

| Id | Item | Spec §1.3 location | Issue |
|---|---|---|---|
| AUDIT-11-6 | Each input is read twice on load: pandas parse, then a second full pass; folder inputs read each part twice and add an `rglob` | `gui/file_handler.py:152`, `:295`, `:479`, `:508`, `:568`; `core.py:430`; `shopify_tool/csv_utils.py:381` | [#396](https://github.com/cognitiveghost/shopify-fulfillment-tool/issues/396) |
| AUDIT-11-7 | Analysis start and finish block the UI thread: a 30 s write-queue wait, a stock re-read, a config re-read, a payload rebuild | `gui/actions_handler.py:220`, `:332`, `:309`; `gui/main_window_pyside.py:566`, `:1337`; `gui/orders_view.py:301` | [#397](https://github.com/cognitiveghost/shopify-fulfillment-tool/issues/397) |
| AUDIT-11-8 | `session_info.json` is read four times per open | `gui/ui_manager.py:659`; `gui/main_window_pyside.py:1287`, `:1218`; `shopify_tool/core.py:997` | [#398](https://github.com/cognitiveghost/shopify-fulfillment-tool/issues/398) |
| AUDIT-11-9 | Two worker bases: `BackgroundWorker` (QThread, one user) and `Worker` (QRunnable) | `gui/background_worker.py`; `gui/worker.py` | [#399](https://github.com/cognitiveghost/shopify-fulfillment-tool/issues/399) |
| AUDIT-11-10 | The history CSV is read twice per analysis | `shopify_tool/core.py:840`; `shopify_tool/fulfillment_history.py:134` | [#400](https://github.com/cognitiveghost/shopify-fulfillment-tool/issues/400) |

Still on the UI thread when a session opens (report only, AUDIT-11-14): the undo-history reload,
`validate_file("stock")`, and `update_session_info_label`.

Not a defect (spec §1.3): the packing dialog's double stale check (`gui/actions_handler.py:644`, `:705`) is deliberate,
because another PC may change the session while the dialog is open. It stays.

## Report-only findings

- **AUDIT-11-11: `rules.apply` parses tags per row.** About 0.35 s in the spec's profile, mostly `tag_manager.parse`
  and `add` called about 55k times. Not changed: no faster tag parsing is in scope.
- **AUDIT-11-12: `recalculate_statistics`.** About 0.23 s over 2 calls in the spec's profile (0.18 s cumulative in the
  re-run). Not changed.
- **AUDIT-11-13: test-only code.** The list in AUDIT-11-4 is kept by the owner's choice.
- **AUDIT-11-14: UI-thread work left on the open path.** See AUDIT-11-6 to -10.

## Tests and coverage (spec §1.5)

- Serial suite: 620 s. Parallel (`-n auto --dist loadfile`), three runs: 191 s to 196 s, 4416 passed.
- The two flakes (AUDIT-11-15, -16) are recorded above. Neither has a fix.

## Issues opened

Created with `gh issue create -R cognitiveghost/shopify-fulfillment-tool`:

- [#396](https://github.com/cognitiveghost/shopify-fulfillment-tool/issues/396) AUDIT-11-6: Read each order and stock input once on load
- [#397](https://github.com/cognitiveghost/shopify-fulfillment-tool/issues/397) AUDIT-11-7: Move analysis start and finish I/O off the UI thread
- [#398](https://github.com/cognitiveghost/shopify-fulfillment-tool/issues/398) AUDIT-11-8: Read session_info.json once per session open
- [#399](https://github.com/cognitiveghost/shopify-fulfillment-tool/issues/399) AUDIT-11-9: Retire BackgroundWorker
- [#400](https://github.com/cognitiveghost/shopify-fulfillment-tool/issues/400) AUDIT-11-10: Read the history CSV once per analysis
