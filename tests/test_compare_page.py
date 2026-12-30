"""Compare with shop in the app: a file, its lists, a tick and a new session."""

import csv
from pathlib import Path

import pytest
import shiboken6
from PySide6.QtWidgets import QApplication
from test_results_bridge import _until_js
from test_today_page import _share, _wait_open

from gui.main_window_pyside import MainWindow
from gui.reports_page import ReportsPage
from gui.today_page import TodayPage
from gui.ui_manager import UIManager

HEADER = (
    "Name,Id,Created at,Financial Status,Fulfillment Status,Cancelled at,"
    "Lineitem sku,Lineitem quantity,Lineitem name,Shipping Method"
)


def _export(tmp_path, *numbers):
    path = tmp_path / "orders_export.csv"
    lines = [f"#{n},70{n},2026-01-02 10:00:00 +0200,paid,unfulfilled,,A-1,2,Candle,Speedy" for n in numbers]
    path.write_text("\n".join([HEADER, *lines]) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def win(tmp_path, monkeypatch, qapp):
    _profiles, _sessions, paths = _share(tmp_path)
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path))
    monkeypatch.setattr(TodayPage, "USE_ASYNC", False)
    monkeypatch.setattr(ReportsPage, "USE_ASYNC", False)
    window = MainWindow()
    window.paths = paths
    window.export = _export(tmp_path, 1, 2)
    # B has an open session: the warning about it is a dialog.
    monkeypatch.setattr(window.actions_handler, "_confirm_despite_active", lambda *a: True)
    window.show()
    QApplication.processEvents()
    yield window
    if shiboken6.isValid(window):
        window.close()


def _state(window):
    return window.reports_page.bridge.state


def _compare(window):
    window.compare_with_shop("B", [str(window.export)])
    return window.reports_page.compare


def test_the_missed_orders_are_drawn_and_a_box_unticks_one(win, qtbot):
    _compare(win)
    assert win.main_tabs.currentIndex() == UIManager.REPORTS_PAGE
    assert [r["key"] for r in _state(win)["table"]["rows"]] == ["cmp|1", "cmp|2"]
    assert _state(win)["compare"]["action"] == "New session with 2 orders"
    view = win.reports_page.view
    _until_js(qtbot, view, "document.querySelectorAll('input[data-check]').length === 2")
    view.page().runJavaScript("document.querySelector('[data-check=\"2\"]').click()")
    qtbot.waitUntil(lambda: _state(win)["compare"]["action"] == "New session with 1 order", timeout=5000)


def test_another_view_keeps_its_own_client(win):
    _compare(win)
    win.reports_page.pick("tab", "sessions")
    assert _state(win)["compare"] is None
    assert _state(win)["client_label"] == "All clients"


def test_the_file_is_remembered_and_a_gone_one_shows_the_start_screen(win):
    compare = _compare(win)
    compare.client = ""  # as after a restart
    win.reports_page.pick("tab", "sessions")
    win.reports_page.pick("tab", "compare")
    assert compare.paths == [str(win.export)]
    win.export.unlink()
    compare.refresh()
    assert _state(win)["compare"]["start"] is not None


def test_a_new_session_takes_the_ticked_orders_to_their_client(win, qtbot):
    compare = _compare(win)
    compare.act("tick", "2", win)
    compare.act("new_session", "", win)
    qtbot.waitUntil(
        lambda: win.current_client_id == "B" and win.session_path not in (None, win.paths["B"])
        and win.orders_slot.path is not None,
        timeout=15000,
    )
    _wait_open(qtbot, win)
    with open(win.orders_file_path, encoding="utf-8-sig", newline="") as f:
        assert [row["Name"] for row in csv.DictReader(f)] == ["#1"]
    # Before anything is analysed, Compare already knows the order is taken.
    win.compare_with_shop("B", [str(win.export)])
    assert [r["key"] for r in _state(win)["table"]["rows"]] == ["cmp|2"]


def test_an_order_taken_meanwhile_stops_the_new_session(win):
    compare = _compare(win)
    said = []
    compare.toastRaised.connect(said.append)
    compare.sessionWanted.connect(lambda *a: said.append("created"))
    analysis = Path(win.paths["B"]) / "analysis"
    analysis.mkdir(exist_ok=True)
    # Another PC made a session with #1 after the list was drawn.
    (analysis / "analysis_data.json").write_text(
        '[{"order_number": "#1", "status": "Fulfillable", "items": []}]', encoding="utf-8"
    )
    compare.act("new_session", "", win)
    assert said == ["1 order was taken meanwhile. Check the list and press again."]


def test_export_leaves_the_box_and_the_arrow_out(win):
    from gui.reports_state import export_rows

    _compare(win)
    rows = export_rows(_state(win))
    assert rows[0][0] == "Order"
    assert len(rows[0]) == 5
    assert rows[1][0] == "#1"


def test_the_arrow_walks_the_list_beside_the_shop(win, qtbot, monkeypatch):
    from gui.order_panel import OrderPanel

    panel = OrderPanel()
    asked = []

    class Window:
        def open_url(self, key, url):
            asked.append(url)

    def window(client=None):
        win.order_desk.panel = panel
        asked.append(client)
        return Window()

    monkeypatch.setattr(win.order_desk, "_window", window)
    config = win.profile_manager.load_client_config("B")
    config["shops"] = [{"type": "shopify", "address": "https://admin.shopify.com/store/alma", "name": "Alma"}]
    assert win.profile_manager.save_client_config("B", config)
    _compare(win).act("open_shop", "1", win)
    qtbot.waitUntil(lambda: len(asked) == 2)
    assert asked == ["B", "https://admin.shopify.com/store/alma/orders/701"]
    assert panel.number_label.text() == "#1"
    assert panel.check_button.isHidden()
    win.order_desk.step(1)
    assert asked[-1].endswith("/orders/702")


def test_a_damaged_session_is_said_and_nothing_is_ticked(win):
    (Path(win.paths["B"]) / "session_info.json").write_text("{", encoding="utf-8")
    (Path(win.paths["B"]).parent / "session_index.json").unlink(missing_ok=True)
    _compare(win)
    assert _state(win)["unreadable"]
    assert _state(win)["compare"]["action"] == "New session with 0 orders"
