"""Ctrl+K: the box, and opening the session at the order it picked."""

import json
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from gui import order_finder as gui_finder
from shopify_tool.order_finder import Hit, Session


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path / "server"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(gui_finder.OrderFinder, "USE_ASYNC", False)
    return tmp_path / "server"


@pytest.fixture
def main_window(server, qapp):
    from gui.main_window_pyside import MainWindow

    server.mkdir(parents=True, exist_ok=True)
    win = MainWindow()
    win.resize(1366, 768)
    win.show()
    for client in ("A", "B"):
        win.profile_manager.create_client_profile(client, f"Client {client}")
    QApplication.processEvents()
    yield win
    win.close()


def _make(win, client, orders, ready=()):
    path = Path(win.session_manager.create_session(client))
    (path / "analysis").mkdir(exist_ok=True)
    (path / "analysis" / "analysis_data.json").write_text(
        json.dumps({"orders": [
            {"order_number": o, "order_fulfillment_status": "Fulfillable" if o.lstrip("#") in ready else "Not Fulfillable"}
            for o in orders
        ]}), encoding="utf-8"
    )
    history = win.profile_manager.get_client_directory(client) / "fulfillment_history.csv"
    rows = "".join(f"{o},2026-12-01,{path.name}\n" for o in ready)
    history.write_text("Order_Number,Execution_Date,Session\n" + rows, encoding="utf-8")
    return path


def _box(win, text):
    win.open_find_order()
    dialog = win._find_dialog
    dialog.field.setText(text)
    return dialog


def _row(dialog, row):
    d = dialog.rows.item(row).data(Qt.UserRole)
    return [d["order"], d["client"], d["session"], d["day"], d["state"], d["tracking"]]


def test_nothing_is_read_before_the_box_is_opened(main_window):
    assert main_window._order_finder is None


def test_rows_show_client_session_state_and_tracking(main_window):
    path = _make(main_window, "A", ["#1042", "#1043"], ready=["1042"])
    (path / "shipments.csv").write_text(
        "order_number,courier,tracking\n1042,Speedy,6123\n", encoding="utf-8"
    )
    dialog = _box(main_window, "1042")
    row = _row(dialog, 0)
    assert row[:3] == ["#1042", "Client A", path.name]
    assert row[4:] == ["Ready", "Speedy 6123"]
    dialog.field.setText("1043")
    assert _row(dialog, 0)[4] == "Blocked"
    dialog.field.setText("999")
    assert dialog.rows.count() == 0
    assert dialog.status.text() == "No order found"
    dialog.reject()
    assert main_window._find_dialog is None


def test_the_current_client_comes_first(main_window):
    _make(main_window, "A", ["7"])
    _make(main_window, "B", ["7"])
    main_window.current_client_id = "B"
    dialog = _box(main_window, "7")
    assert [_row(dialog, i)[1] for i in range(2)] == ["Client B", "Client A"]
    dialog.reject()
    main_window.current_client_id = None


def test_enter_opens_the_session_under_its_own_client(main_window, monkeypatch):
    path = _make(main_window, "A", ["55"])
    asked = []
    monkeypatch.setattr(
        main_window, "open_client_session", lambda c, p, then=None: asked.append((c, p))
    )
    dialog = _box(main_window, "55")
    QTest.keyClick(dialog.field, Qt.Key_Return)
    assert asked == [("A", str(path))]
    assert main_window._find_dialog is None


def test_enter_never_opens_a_number_that_only_starts_like_it(main_window, monkeypatch):
    _make(main_window, "A", ["10421"])
    asked = []
    monkeypatch.setattr(main_window, "open_client_session", lambda *a, **k: asked.append(a))
    dialog = _box(main_window, "1042")
    assert "arrow keys" in dialog.status.text()
    QTest.keyClick(dialog.field, Qt.Key_Return)
    assert asked == [] and main_window._find_dialog is dialog
    QTest.keyClick(dialog.field, Qt.Key_Down)
    QTest.keyClick(dialog.field, Qt.Key_Return)
    assert len(asked) == 1


def test_enter_while_reading_waits_for_the_end(main_window, monkeypatch):
    _make(main_window, "A", ["7"])
    asked = []
    monkeypatch.setattr(main_window, "open_client_session", lambda c, p, then=None: asked.append(c))
    dialog = _box(main_window, "7")
    dialog.finder.scanning = True
    QTest.keyClick(dialog.field, Qt.Key_Return)
    assert asked == [] and "search finishes" in dialog.status.text()
    dialog.finder.scanning = False
    dialog.finder.changed.emit()
    assert asked == ["A"] and main_window._find_dialog is None


def test_a_session_that_cannot_be_read_is_counted(main_window):
    path = _make(main_window, "A", ["7"])
    (path / "analysis" / "analysis_data.json").write_text("{half", encoding="utf-8")
    dialog = _box(main_window, "7")
    assert "Couldn't read 1 " in dialog.status.text()
    dialog.reject()


def test_a_lost_server_says_so(main_window, monkeypatch):
    main_window.open_find_order()
    dialog = main_window._find_dialog
    dialog.finder.lost = True
    dialog.redraw()
    assert "can't be reached" in dialog.status.text()
    dialog.reject()


def _open(win, monkeypatch, order, df):
    """Run open_found_order's after-load step against `df`."""
    session = Session("A", "Client A", "S", "/x/S", "")

    def opened(client, path, then=None):
        win.session_path = path
        win.analysis_results_df = df
        then()

    monkeypatch.setattr(win, "open_client_session", opened)
    win.open_found_order(Hit(order, session))


def test_the_cursor_is_asked_for_the_order(main_window, monkeypatch):
    import pandas as pd

    _open(main_window, monkeypatch, "1042", pd.DataFrame({"Order_Number": ["#1042", "#9"]}))
    assert main_window.results_bridge.focusOrder == {"number": "#1042", "seq": 1}
    main_window.session_path = None
    main_window.analysis_results_df = None


def test_a_removed_order_is_said(main_window, monkeypatch):
    import pandas as pd

    import gui.main_window_pyside as mw

    said = []
    monkeypatch.setattr(mw, "toast", lambda _w, text, **k: said.append(text))
    _open(main_window, monkeypatch, "1042", pd.DataFrame({"Order_Number": ["#9"]}))
    assert said == ["Order 1042 was removed from this session"]
    assert main_window.results_bridge.focusOrder == {}
    main_window.session_path = None
    main_window.analysis_results_df = None


def test_ctrl_k_is_bound_and_disconnected_does_nothing(main_window, monkeypatch):
    from PySide6.QtGui import QShortcut

    assert "Ctrl+K" in {s.key().toString() for s in main_window.findChildren(QShortcut)}
    monkeypatch.setattr(main_window, "is_connected", lambda: False)
    main_window.open_find_order()
    assert main_window._find_dialog is None


def test_the_page_puts_the_cursor_on_the_order_through_a_filter(qtbot):
    import pandas as pd
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from test_results_bridge import _eval, _until_js

    from gui.results_bridge import mount_results_page

    view = QWebEngineView()
    qtbot.addWidget(view)
    bridge = mount_results_page(view)
    view.resize(1366, 768)
    view.show()
    _until_js(qtbot, view, "document.documentElement.dataset.bridge === 'ready'")
    df = pd.DataFrame(
        {
            "Order_Number": [f"#{n}" for n in range(1000, 1200)],
            "SKU": "X",
            "Quantity": 1,
            "Order_Fulfillment_Status": "Fulfillable",
        }
    )
    _eval(qtbot, view, "document.getElementById('search').value = 'zzz';"
          "document.getElementById('search').dispatchEvent(new Event('input')); true")
    # The order of a session opening: the view is reset, then the rows, then the ask.
    bridge.forget_view()
    bridge.set_orders(df)
    bridge.focus_order("#1150")
    _until_js(qtbot, view, "(document.querySelector('.row.cursor') || {}).dataset?.order === '#1150'")
    assert _eval(qtbot, view, "document.getElementById('search').value") == ""


def test_escape_empties_the_field_and_closes(main_window):
    dialog = _box(main_window, "1")
    search = main_window.command_bar.search
    QTest.keyClick(search, Qt.Key_Escape)
    assert main_window._find_dialog is None and search.text() == ""
    assert not dialog.isVisible()


def test_a_click_outside_closes_the_search(main_window):
    dialog = _box(main_window, "1")
    QTest.mouseClick(dialog.catcher, Qt.LeftButton, pos=dialog.catcher.rect().bottomRight())
    assert main_window._find_dialog is None


def test_typing_in_the_bar_opens_the_search(main_window):
    QTest.keyClicks(main_window.command_bar.search, "7")
    assert main_window._find_dialog is not None
    assert main_window.command_bar.search.text() == "7"
    main_window.close_find_order()


def test_a_closed_search_never_keeps_the_keys(main_window):
    # Another window takes the focus: the panel closes, and the field must not
    # stay the window's focus widget, or the next scan goes into it.
    other = QWidget()
    other.show()
    _box(main_window, "1")
    other.activateWindow()
    other.setFocus()
    main_window.close_find_order()
    assert main_window.focusWidget() is not main_window.command_bar.search
    other.close()


def test_a_scan_into_the_field_keeps_every_digit(main_window):
    QTest.keyClicks(main_window.command_bar.search, "10421")
    assert main_window.command_bar.search.text() == "10421"
    main_window.close_find_order()


def test_keys_never_change_the_client_under_all_clients(main_window):
    bar = main_window.command_bar
    bar.set_clients(["A", "B"])
    bar.set_current_client("A")
    bar.set_screen(all_clients=True, primary=True)
    QTest.keyClick(bar.client_selector, Qt.Key_Down)
    assert bar.current_client() == "A"
    bar.client_selector.hidePopup()
