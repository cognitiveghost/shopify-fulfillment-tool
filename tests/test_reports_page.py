"""The Reports page in the app: reading, drawing, opening a row and Export."""

import csv
import json
import shutil

import pytest
import shiboken6
from PySide6.QtWidgets import QApplication, QFileDialog
from test_results_bridge import _until_js
from test_today_page import _share, _wait_open

from gui.main_window_pyside import MainWindow
from gui.reports_page import ReportsPage
from gui.today_page import TodayPage
from gui.ui_manager import UIManager

REPORTS = UIManager.REPORTS_PAGE


@pytest.fixture
def win(tmp_path, monkeypatch, qapp):
    _profiles, _sessions, paths = _share(tmp_path)
    for client, path in paths.items():
        analysis = tmp_path.__class__(path) / "analysis"
        analysis.mkdir(exist_ok=True)
        (analysis / "analysis_data.json").write_text(json.dumps([{
            "order_number": f"#{client}1", "courier": "DHL", "status": "Fulfillable",
            "items": [{"sku": "A-1", "product_name": "Candle", "quantity": 3}],
        }]), encoding="utf-8")
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path))
    monkeypatch.setattr(TodayPage, "USE_ASYNC", False)
    monkeypatch.setattr(ReportsPage, "USE_ASYNC", False)
    window = MainWindow()
    window.paths = paths
    window.show()
    window.ui_manager._go_to_destination(REPORTS)
    QApplication.processEvents()
    yield window
    if shiboken6.isValid(window):
        window.close()


def _state(window):
    return window.reports_page.bridge.state


def _column(window, index):
    return [row["cells"][index]["t"] for row in _state(window)["table"]["rows"]]


def test_reports_is_drawn_under_browse_and_lists_every_client(win, qtbot):
    rail = win.nav_rail
    assert rail.current_index() == REPORTS
    layout = rail.layout()
    assert layout.indexOf(rail.button(REPORTS)) == layout.indexOf(rail.button(2)) + 1
    assert _column(win, 0) == ["Client A", "Client B"]
    assert _column(win, 5) == ["3", "3"]
    _until_js(qtbot, win.reports_page.view, "document.querySelectorAll('tr.go').length === 2")


def test_the_page_reports_what_is_picked(win, qtbot):
    view = win.reports_page.view
    _until_js(qtbot, view, "document.documentElement.dataset.bridge === 'ready'")
    view.page().runJavaScript("document.querySelector('[data-value=\"products\"]').click()")
    qtbot.waitUntil(lambda: _state(win)["table"]["id"] == "products", timeout=5000)
    view.page().runJavaScript("document.querySelector('[data-sort=\"0\"]').click()")
    qtbot.waitUntil(lambda: _state(win)["table"]["sort"] == [0, 1], timeout=5000)


def test_a_session_row_opens_under_its_own_client(win, qtbot):
    key = next(r["key"] for r in _state(win)["table"]["rows"] if r["cells"][0]["t"] == "Client B")
    win.reports_page.bridge.openRow(key)
    _wait_open(qtbot, win)
    assert (win.current_client_id, win.session_path) == ("B", win.paths["B"])


def test_a_client_row_shows_that_clients_sessions(win):
    win.reports_page.pick("tab", "clients")
    win.reports_page.bridge.openRow("c|B")
    assert _column(win, 0) == ["Client B"]
    assert _state(win)["client_label"] == "Client B"


def test_a_made_up_row_key_opens_nothing(win):
    seen = []
    win.reports_page.sessionRequested.connect(lambda *a: seen.append(a))
    win.reports_page.bridge.openRow("s|/etc")
    assert seen == []


def test_dates_are_checked(win):
    page = win.reports_page
    page.pick_dates("2026-02-01", "2026-01-01")
    page.pick_dates("nonsense", "2026-01-01")
    assert page.query.period == "30"
    page.pick_dates("2001-01-01", "2001-01-31")
    assert page.query.period == "own" and _state(win)["empty"]


def test_export_saves_the_open_view(win, tmp_path, monkeypatch):
    target = tmp_path / "out.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    win.reports_page.export()
    with open(target, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f, delimiter=";" if ";" in target.read_text("utf-8-sig").splitlines()[0] else ","))
    assert rows[0][:2] == ["Client", "Session"]
    assert len(rows) == 4  # titles, two sessions, total


def test_export_to_a_file_that_is_open_says_so(win, tmp_path, monkeypatch):
    said = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path), ""))
    monkeypatch.setattr("gui.reports_page.show_error", lambda *a: said.append(a))
    win.reports_page.export()
    assert said


def test_a_changed_file_is_read_again(win, tmp_path):
    path = tmp_path.__class__(win.paths["A"]) / "analysis" / "analysis_data.json"
    data = json.loads(path.read_text("utf-8"))
    data[0]["items"][0]["quantity"] = 10
    path.write_text(json.dumps(data), encoding="utf-8")
    win.reports_page.refresh()
    assert _column(win, 5) == ["10", "3"] or _column(win, 5) == ["3", "10"]


def test_a_server_that_is_gone_says_so_and_keeps_the_table(win, monkeypatch):
    monkeypatch.setattr("gui.reports_page._reachable", lambda base: False)
    win.reports_page.refresh()
    assert _state(win)["offline"]
    assert len(_state(win)["table"]["rows"]) == 2


def test_f5_and_close(win, monkeypatch):
    seen = []
    monkeypatch.setattr(win.reports_page, "refresh", lambda: seen.append(1))
    win._refresh_browse()
    assert seen
    win.close()
    assert win.reports_page._read_stop.is_set()


def test_a_read_from_before_a_disconnect_is_ignored(win):
    page = win.reports_page
    old = page._read_run
    page.set_connected(False)
    page.set_connected(True)
    seen = []
    page.serverLost.connect(lambda: seen.append(1))
    page._on_read_done(old, True)
    assert not seen and not _state(win)["offline"]


def test_a_client_that_is_gone_leaves_the_page(win, tmp_path):
    shutil.rmtree(tmp_path / "Clients" / "CLIENT_B")
    win.reports_page.pick("client", "B")
    win.reports_page.refresh()
    assert _column(win, 0) == ["Client A"]
    assert _state(win)["client_label"] == "All clients"


def test_a_year_far_ahead_is_refused(win):
    win.reports_page.pick_dates("2026-01-01", "6026-01-01")
    assert win.reports_page.query.period == "30"
