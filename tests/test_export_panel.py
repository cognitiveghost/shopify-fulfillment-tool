"""The export panel: what it counts, what it runs, and what it says after."""

import json
import logging
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
import shiboken6
from PySide6.QtGui import QCloseEvent
from test_stale_session import _open_with_state, main_window  # noqa: F401

from gui import export_state
from gui.export_state import ExportPanel, filter_words, panel_payload, result_rows
from gui.log_handler import QtLogHandler
from shopify_tool import report_jobs
from shopify_tool.report_jobs import ReportOutcome

DHL = {"name": "DHL", "filters": [{"field": "Shipping_Provider", "operator": "equals", "value": "DHL"}]}
DPD = {"name": "DPD", "filters": [{"field": "Shipping_Provider", "operator": "==", "value": "DPD"}]}
ALL = {"name": "ALL", "filters": []}
STOCK = [{"name": "ERP", "filters": []}]


def _df(rows=(("#1", "A", "DHL", True), ("#2", "B", "DPD", True), ("#3", "C", "DHL", False))):
    return pd.DataFrame(
        [
            {"Order_Number": n, "SKU": s, "Quantity": 1, "Shipping_Provider": c,
             "Order_Fulfillment_Status": "Fulfillable" if ready else "Not Fulfillable",
             "Destination_Country": "BG"}
            for n, s, c, ready in rows
        ]
    )


def _panel(lists, stock=STOCK, **kw):
    return ExportPanel("acme", "s", list(lists), list(stock), **kw)


def test_filters_are_worded_and_the_status_is_not_said():
    assert filter_words(DHL["filters"]) == "Courier is DHL"
    assert filter_words(DPD["filters"]) == "Courier is DPD"
    assert filter_words([]) == "All Ready orders"
    status = {"field": "Order_Fulfillment_Status", "operator": "equals", "value": "Fulfillable"}
    assert filter_words([status]) == "All Ready orders"
    assert filter_words([{"field": "Box_Size", "operator": "in list", "value": ["S", "M"]}]) == (
        "Box Size is one of S, M"
    )


def test_every_report_opens_ticked_with_its_order_count():
    data = panel_payload(_panel([DHL, DPD]), _df(), busy=False)
    assert [(r["name"], r["orders"], r["ticked"]) for r in data["lists"]] == [
        ("DHL", "1 order", True), ("DPD", "1 order", True)]
    assert data["stock"][0]["orders"] == "2 orders"
    assert (data["button"], data["enabled"]) == ("Export 3 files", True)
    assert data["coverage"]["text"] == "All 2 Ready orders are on a list"


def test_an_order_on_no_ticked_list_is_named_and_nothing_blocks():
    panel = _panel([DHL, DPD])
    panel.ticked.discard(("packing_lists", 1))
    data = panel_payload(panel, _df(), busy=False)
    assert data["coverage"]["text"] == "1 Ready order is on no ticked list"
    assert data["coverage"]["show"] == ["#2"]
    assert data["enabled"]


def test_partly_listed_and_twice_listed_orders_are_told():
    df = _df((("#1", "A", "DHL", True), ("#1", "B", "DPD", True)))
    partly = panel_payload(_panel([DHL]), df, busy=False)["coverage"]
    assert partly["notes"] == ["1 order is only partly on a list"]
    twice = panel_payload(_panel([DHL, ALL]), df, busy=False)["coverage"]
    assert twice["notes"] == ["1 order is on two or more lists"]


def test_a_lists_own_excluded_skus_are_not_missing():
    df = _df((("#1", "A", "DHL", True), ("#1", "BOX", "DHL", True)))
    coverage = panel_payload(_panel([{**ALL, "exclude_skus": ["BOX"]}]), df, busy=False)["coverage"]
    assert (coverage["complete"], coverage["notes"]) == (True, [])


def test_nothing_ticked_or_a_running_job_disables_export():
    panel = _panel([DHL])
    assert panel_payload(panel, _df(), busy=True)["enabled"] is False
    panel.ticked.clear()
    data = panel_payload(panel, _df(), busy=False)
    assert (data["enabled"], data["coverage"]) == (False, None)


def test_the_batch_keeps_each_config_and_adds_its_type():
    batch = _panel([DHL, DPD], writeoff="separate").batch()
    assert [(c["name"], c["report_type"], c.get("writeoff_mode")) for c in batch] == [
        ("DHL", "packing_lists", None), ("DPD", "packing_lists", None), ("ERP", "stock_exports", "separate")]


def test_labels_are_made_only_for_lists_that_were_written(tmp_path):
    held = {**DPD, "output_filename": "dpd.xlsx"}
    (tmp_path / "packing_lists" / "dpd.xlsx").mkdir(parents=True)  # can't be written
    outcomes, labels = export_state.export_with_labels(
        [{**DHL, "report_type": "packing_lists"}, {**held, "report_type": "packing_lists"}],
        tmp_path, _df(), {}, "s", None,
    )
    assert [o.failed for o in outcomes] == [False, True]
    assert [Path(k).stem for k in labels] == ["DHL"]
    assert Path(next(iter(labels.values()))["pdf"]).exists()


def test_failing_labels_leave_the_list_written(tmp_path, monkeypatch):
    def held(*a, **k):
        raise PermissionError(13, "open", str(tmp_path / "DHL_barcodes.pdf"))

    monkeypatch.setattr(export_state, "generate_list_labels", held)
    outcomes, labels = export_state.export_with_labels(
        [{**DHL, "report_type": "packing_lists"}], tmp_path, _df(), {}, "s", None
    )
    assert not outcomes[0].failed
    rows = result_rows(outcomes, labels)
    assert [r["ok"] for r in rows] == [True, False]
    assert "write DHL_barcodes.pdf" in rows[1]["text"]


def test_every_file_is_listed_when_one_fails():
    rows = result_rows(
        [
            ReportOutcome("DHL", "packing_lists", output_file="/s/DHL.xlsx"),
            ReportOutcome("DPD", "packing_lists", failed=True, locked_file="DPD.xlsx"),
            ReportOutcome("ERP", "stock_exports", output_file="/s/ERP.xls", packaging_file="/s/P.xls"),
        ],
        {},
    )
    assert [(r["name"], r["ok"]) for r in rows] == [("DHL", True), ("DPD", False), ("ERP", True)]
    assert rows[2]["text"] == "ERP.xls + P.xls"


def test_without_a_panel_one_failing_report_is_still_told(monkeypatch):
    from gui import actions_handler
    from gui.actions_handler import ActionsHandler

    errors = Mock()
    monkeypatch.setattr(actions_handler, "show_error", errors)
    toasts = []
    handler = SimpleNamespace(
        log=logging.getLogger(__name__),
        mw=SimpleNamespace(log_activity=lambda *a: None, session_browser=Mock()),
        _results_toast=lambda text, **k: toasts.append(text),
    )
    ActionsHandler._on_reports_generated(handler, [
        ReportOutcome("DHL", "packing_lists", output_file="/s/packing_lists/DHL.xlsx"),
        ReportOutcome("DPD", "packing_lists", failed=True),
    ])
    assert toasts == ["Report saved: DHL.xlsx"]
    errors.assert_called_once()


# --- in the window ----------------------------------------------------------


@pytest.fixture
def exporting(main_window):  # noqa: F811
    """A window with a session open and two packing lists and a stock export set up."""
    main_window.profile_manager.update_shopify_config(
        "acme",
        lambda c: c.update(packing_list_configs=[DHL, DPD], stock_export_configs=STOCK),
    )
    path = _open_with_state(main_window, _df().assign(Stock=5))
    return main_window, Path(path)


def _shown(window):
    return window.results_bridge.exportPanel


def test_the_panel_opens_runs_and_lists_the_files(exporting, qtbot):
    window, path = exporting
    handler = window.actions_handler
    handler.open_export_panel()
    assert [r["name"] for r in _shown(window)["lists"]] == ["DHL", "DPD"]

    handler.set_export_labels(True)
    handler.set_export_writeoff("merged")
    handler.run_export()
    assert _shown(window)["enabled"] is False
    qtbot.waitUntil(lambda: handler._reports_worker is None, timeout=30000)

    names = [r["name"] for r in _shown(window)["results"]]
    assert names == ["DHL", "DHL: barcode labels", "DPD", "DPD: barcode labels", "ERP"]
    assert all(r["ok"] for r in _shown(window)["results"])
    assert json.loads((path / "packing_lists" / "DHL.json").read_text())["total_orders"] == 1
    saved = window.profile_manager.load_shopify_config("acme")
    assert (saved["export_labels"], saved["last_writeoff_mode"]) == (True, "merged")

    handler.close_export()
    handler.open_export_panel()
    assert (_shown(window)["labels"], _shown(window)["writeoff"], _shown(window)["results"]) == (True, "merged", [])


def test_counts_follow_an_edit_and_another_session_closes_the_panel(exporting):
    window, _ = exporting
    window.actions_handler.open_export_panel()
    window.analysis_results_df.loc[0, "Order_Fulfillment_Status"] = "Not Fulfillable"
    window._update_all_views()
    assert _shown(window)["lists"][0]["orders"] == "0 orders"
    window.session_path = "elsewhere"
    window._update_all_views()
    assert _shown(window) == {}


def test_pressing_export_again_closes_the_panel(exporting):
    window, _ = exporting
    window.actions_handler.open_export_panel()
    window.actions_handler.open_export_panel()
    assert _shown(window) == {}


def test_no_reports_set_up_opens_no_panel(main_window, monkeypatch):  # noqa: F811
    from gui import actions_handler

    said = Mock()
    monkeypatch.setattr(actions_handler, "toast", said)
    main_window.profile_manager.update_shopify_config(
        "acme", lambda c: c.update(packing_list_configs=[], stock_export_configs=[])
    )
    _open_with_state(main_window, _df().assign(Stock=5))
    main_window.actions_handler.open_export_panel()
    assert main_window.results_bridge.exportPanel == {}
    assert "No reports are set up" in said.call_args.args[1]


def test_the_report_job_is_looked_up_when_run(exporting, qtbot, monkeypatch):
    window, _ = exporting
    seen = []
    monkeypatch.setattr(report_jobs, "generate_reports", lambda batch, *a: seen.append(batch) or [])
    window.actions_handler.open_export_panel()
    window.actions_handler.run_export()
    qtbot.waitUntil(lambda: bool(seen), timeout=10000)


def test_one_broken_filter_does_not_cost_the_others():
    broken = {"name": "OLD", "filters": [{"field": "SKU", "operator": "in", "value": ["A", "B"]}]}
    data = panel_payload(_panel([broken, DHL]), _df(), busy=False)
    assert [r["words"] for r in data["lists"]] == ["Count unavailable", "Courier is DHL"]
    assert data["enabled"]


def test_an_analysis_run_holds_the_export_back(exporting):
    window, _ = exporting
    handler = window.actions_handler
    handler.open_export_panel()
    window._analysis_running = True
    window.ui_manager.set_ui_busy(True)
    assert _shown(window)["enabled"] is False
    handler.run_export()
    assert handler._reports_worker is None
    window._analysis_running = False


def test_a_hold_made_during_the_export_withdraws_the_list(exporting, qtbot):
    window, path = exporting
    handler = window.actions_handler
    handler.open_export_panel()
    handler.run_export()
    window.analysis_results_df.loc[0, "Order_Fulfillment_Status"] = "Not Fulfillable"
    qtbot.waitUntil(lambda: handler._reports_worker is None, timeout=30000)
    qtbot.waitUntil(lambda: not (path / "packing_lists" / "DHL.json").exists(), timeout=10000)


def test_a_job_that_outlasts_its_session_records_nothing_in_another(exporting, qtbot):
    window, _ = exporting
    handler = window.actions_handler
    handler.open_export_panel()
    handler.run_export()
    window.session_path = "elsewhere"
    window._list_fingerprints = {}
    qtbot.waitUntil(lambda: handler._reports_worker is None, timeout=30000)
    assert window._list_fingerprints == {}


def test_files_already_made_start_unticked_and_are_marked(exporting, qtbot):
    window, _ = exporting
    handler = window.actions_handler
    handler.open_export_panel()
    assert [r["ticked"] for r in _shown(window)["lists"]] == [True, True]
    handler.run_export()
    qtbot.waitUntil(lambda: handler._reports_worker is None, timeout=30000)
    data = _shown(window)
    assert [(r["ticked"], r["mark"]) for r in data["lists"] + data["stock"]] == [(False, "Already made")] * 3
    assert data["enabled"] is False

    handler.close_export()
    handler.open_export_panel()
    data = _shown(window)
    assert [r["ticked"] for r in data["lists"] + data["stock"]] == [False, False, False]

    window.analysis_results_df.loc[0, "Order_Fulfillment_Status"] = "Not Fulfillable"
    window._update_all_views()
    assert [r["mark"] for r in _shown(window)["lists"]] == ["Out of date", "Out of date"]


def test_a_withdrawn_list_is_ticked_again_and_marked(tmp_path):
    lists = tmp_path / "packing_lists" / report_jobs.WITHDRAWN_DIR
    lists.mkdir(parents=True)
    (lists / "DHL.json").write_text("{}", encoding="utf-8")
    made, withdrawn = export_state.files_made(tmp_path, [DHL, DPD], STOCK)
    assert (made, withdrawn) == ({}, {("packing_lists", 0)})
    data = panel_payload(_panel([DHL, DPD], made=made, withdrawn=withdrawn), _df(), busy=False)
    assert (data["lists"][0]["ticked"], data["lists"][0]["mark"]) == (True, "Out of date, withdrawn")


def test_a_failed_file_stays_ticked(exporting, qtbot, monkeypatch):
    window, _ = exporting
    handler = window.actions_handler
    monkeypatch.setattr(report_jobs, "generate_reports", lambda batch, *a: [
        ReportOutcome(c["name"], c["report_type"], failed=c["name"] == "DPD",
                      output_file=f"/x/{c['name']}.xlsx") for c in batch])
    handler.open_export_panel()
    handler.run_export()
    qtbot.waitUntil(lambda: handler._reports_worker is None, timeout=10000)
    assert [r["ticked"] for r in _shown(window)["lists"]] == [False, True]


# --- the page ---------------------------------------------------------------


@pytest.fixture
def page(qtbot):
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from test_results_bridge import _until_js

    from gui.results_bridge import mount_results_page

    view = QWebEngineView()
    qtbot.addWidget(view)
    bridge = mount_results_page(view)
    view.resize(1310, 692)
    view.show()
    _until_js(qtbot, view, "document.documentElement.dataset.bridge === 'ready'")
    panel = _panel([DHL, DPD])
    panel.ticked.discard(("packing_lists", 1))
    bridge.set_orders(_df())
    bridge.set_export_panel(panel_payload(panel, _df(), busy=False))
    _until_js(qtbot, view, "document.getElementById('export-run') !== null")
    return view, bridge


def test_the_panel_takes_the_side_slot_and_its_controls_reach_python(qtbot, page):
    from test_results_bridge import _eval

    view, bridge = page
    assert _eval(qtbot, view, "document.getElementById('pane').hidden") is True
    for selector, signal, args in (
        ("#export-packing_lists-1", bridge.exportTickRequested, ["packing_lists", 1, True]),
        ("#export-writeoff-merged", bridge.exportWriteoffRequested, ["merged"]),
        ("#export-labels", bridge.exportLabelsRequested, [True]),
        ("#export-run", bridge.exportRunRequested, []),
        ("#export-close", bridge.exportCloseRequested, []),
    ):
        with qtbot.waitSignal(signal, timeout=5000) as heard:
            _eval(qtbot, view, f"document.querySelector('{selector}').click()")
        assert heard.args == args


def test_show_filters_the_table_to_the_orders_off_the_lists(qtbot, page):
    from test_results_bridge import _eval

    view, bridge = page
    _eval(qtbot, view, "document.getElementById('export-show').click()")
    shown = "[...document.querySelectorAll('#rows .row')].map(r => r.dataset.order).join()"
    assert _eval(qtbot, view, shown) == "#2"
    bridge.set_export_panel({})
    qtbot.waitUntil(lambda: _eval(qtbot, view, "document.getElementById('export-panel').hidden") is True)
    assert _eval(qtbot, view, shown) == "#2"  # the chip stays until it is removed


def test_a_stock_export_reads_out_of_date_after_orders_change(exporting, qtbot):
    window, _ = exporting
    handler = window.actions_handler
    handler.open_export_panel()
    handler.run_export()
    qtbot.waitUntil(lambda: handler._reports_worker is None, timeout=30000)
    handler.close_export()
    window.analysis_results_df.loc[0, "Order_Fulfillment_Status"] = "Not Fulfillable"
    handler.open_export_panel()
    assert [r["mark"] for r in _shown(window)["stock"]] == ["Out of date"]


def test_closing_during_an_export_waits_for_it(exporting, qtbot, monkeypatch):
    window, session = exporting
    handler = window.actions_handler
    release = threading.Event()
    real = report_jobs.generate_reports

    def slow(*args):
        release.wait(10)
        return real(*args)

    monkeypatch.setattr(report_jobs, "generate_reports", slow)
    closed = []
    monkeypatch.setattr(window, "close", lambda: closed.append(True))
    handler.open_export_panel()
    handler.run_export()
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted() and not closed
    release.set()
    qtbot.waitUntil(lambda: bool(closed), timeout=30000)
    assert (session / "packing_lists" / "DPD.json").exists()


def test_a_folder_without_access_names_the_file_not_a_temp_file(tmp_path, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError(13, "Access is denied", str(tmp_path / ".DHL_tmp_x1.tmp"))

    monkeypatch.setattr(report_jobs.packing_lists, "create_packing_list", denied)
    outcome = report_jobs.generate_report({**DHL, "report_type": "packing_lists"}, tmp_path, _df(), {}, "s")
    assert outcome.locked_file == "DHL.xlsx"


def test_a_log_line_after_the_window_is_gone_does_not_fail_the_work():
    handler = QtLogHandler()
    shiboken6.delete(handler)
    handler.emit(logging.LogRecord("x", logging.INFO, "f", 1, "late", None, None))


def test_todays_export_button_opens_the_session_with_the_panel(exporting, qtbot):
    window, session = exporting
    window.main_tabs.setCurrentIndex(0)
    window.open_from_today("acme", str(session), "export")
    qtbot.waitUntil(lambda: window.actions_handler._export is not None, timeout=10000)
    assert window.main_tabs.currentIndex() == 1
    # Pressed again on the open session, it stays open.
    window.open_from_today("acme", str(session), "export")
    qtbot.wait(300)
    qtbot.waitUntil(lambda: window._session_job is None, timeout=10000)
    assert window.actions_handler._export is not None


def test_a_held_label_pdf_is_named_not_its_temp_file(tmp_path, monkeypatch):
    def held(*a, **k):  # what os.replace raises: the temp source, then the target
        raise PermissionError(
            13, "in use", str(tmp_path / "DHL_barcodes.pdf.1dbf4ae1.tmp"), None,
            str(tmp_path / "DHL_barcodes.pdf"),
        )

    monkeypatch.setattr(export_state, "generate_list_labels", held)
    _outcomes, labels = export_state.export_with_labels(
        [{**DHL, "report_type": "packing_lists"}], tmp_path, _df(), {}, "s", None
    )
    assert next(iter(labels.values())) == {"error": "DHL_barcodes.pdf"}
