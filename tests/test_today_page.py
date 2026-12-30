"""The Today page: reading every client, and opening a row under the right client."""

import shutil
import threading

import pytest
import shiboken6
from PySide6.QtWidgets import QApplication
from session_queue_support import wait_session_jobs
from test_results_bridge import _eval, _until_js

from gui.main_window_pyside import MainWindow
from gui.today_page import TodayPage
from gui.ui_manager import UIManager
from shopify_tool.profile_manager import ProfileManager
from shopify_tool.session_manager import SessionManager

TODAY = UIManager.TODAY_PAGE


def _share(tmp_path, clients=("A", "B")):
    """A server with one not yet analysed session per client, all on one name."""
    ProfileManager._config_cache.clear()
    profiles = ProfileManager(base_path=str(tmp_path))
    sessions = SessionManager(profiles)
    paths = {}
    for client in clients:
        profiles.create_client_profile(client, f"Client {client}")
        paths[client] = sessions.create_session(client)
    return profiles, sessions, paths


@pytest.fixture
def win(tmp_path, monkeypatch, qapp):
    _profiles, _sessions, paths = _share(tmp_path)
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path))
    monkeypatch.setattr(TodayPage, "USE_ASYNC", False)
    window = MainWindow()
    window.paths = paths
    window.show()
    QApplication.processEvents()
    yield window
    if shiboken6.isValid(window):
        window.close()


def _rows(window):
    return window.today_page.bridge.state["rows"]


def _click(window, client):
    window.today_page.bridge.act(next(r["key"] for r in _rows(window) if r["key"].startswith(client + "/")))


def _wait_open(qtbot, window):
    qtbot.waitUntil(lambda: window._pending_open is None and not window._client_load_workers, timeout=10000)
    wait_session_jobs(qtbot, window)


def test_the_app_opens_on_today_with_every_client(win):
    assert win.main_tabs.currentIndex() == TODAY
    assert win.nav_rail.current_index() == TODAY
    assert [r["client"] for r in _rows(win)] == ["Client A", "Client B"]
    assert not win.current_client_id


def test_run_analysis_opens_the_session_under_its_own_client(win, qtbot):
    _click(win, "B")
    _wait_open(qtbot, win)

    assert win.current_client_id == "B"
    assert win.command_bar.current_client() in ("B", "")
    assert win.session_path == win.paths["B"]
    assert win.main_tabs.currentIndex() == 0


def test_a_row_of_the_loaded_client_opens_at_once(win, qtbot):
    _click(win, "A")
    _wait_open(qtbot, win)
    win.main_tabs.setCurrentIndex(TODAY)

    _click(win, "A")
    wait_session_jobs(qtbot, win)

    assert (win.current_client_id, win.session_path) == ("A", win.paths["A"])
    assert win.main_tabs.currentIndex() == 0


def test_another_client_picked_meanwhile_opens_nothing(win, qtbot, monkeypatch):
    gate = threading.Event()
    real = win._load_client_data

    def slow(client_id):
        if client_id == "B":
            gate.wait(10)
        return real(client_id)

    monkeypatch.setattr(win, "_load_client_data", slow)
    _click(win, "B")
    win.on_client_changed("A")
    gate.set()
    _wait_open(qtbot, win)

    assert win.current_client_id == "A"
    assert win.session_path is None


def test_a_client_that_does_not_load_opens_nothing(win, qtbot, monkeypatch):
    monkeypatch.setattr(win, "_load_client_data", lambda client_id: (None, {}, {}))
    _click(win, "B")
    _wait_open(qtbot, win)

    assert win.session_path is None
    assert win._pending_open is None


def test_a_folder_that_is_gone_opens_nothing(win, qtbot):
    shutil.rmtree(win.paths["B"])
    _click(win, "B")
    _wait_open(qtbot, win)

    assert win.session_path is None
    assert win.error_banner.headline() == "The session wasn't opened"


def test_unsaved_work_then_cancel_changes_nothing(win, qtbot, monkeypatch):
    _click(win, "A")
    _wait_open(qtbot, win)
    asked = []
    monkeypatch.setattr(win, "confirm_leaving_unsaved", lambda: asked.append(1) and False)

    _click(win, "B")
    _wait_open(qtbot, win)

    assert asked == [1]
    assert (win.current_client_id, win.session_path) == ("A", win.paths["A"])


def test_unsaved_work_is_asked_about_once(win, qtbot, monkeypatch):
    _click(win, "A")
    _wait_open(qtbot, win)
    asked = []
    monkeypatch.setattr(win, "confirm_leaving_unsaved", lambda: asked.append(1) or True)

    _click(win, "B")
    _wait_open(qtbot, win)

    assert asked == [1]
    assert win.session_path == win.paths["B"]


def test_new_session_on_a_row_loads_that_client_first(win, qtbot, monkeypatch):
    created = []
    monkeypatch.setattr(
        win.actions_handler, "create_new_session", lambda then=None: created.append(win.current_client_id)
    )

    win.today_page.bridge.newSession("B")
    _wait_open(qtbot, win)

    assert created == ["B"]


def test_a_second_press_on_new_session_loads_the_client_once(win, qtbot, monkeypatch):
    switched, created = [], []
    real = win._switch_client
    monkeypatch.setattr(win, "_switch_client", lambda c: switched.append(c) or real(c))
    monkeypatch.setattr(win.actions_handler, "create_new_session", lambda then=None: created.append(1))

    win.today_page.bridge.newSession("B")
    win.today_page.bridge.newSession("B")
    _wait_open(qtbot, win)

    assert (switched, created) == (["B"], [1])


def test_new_session_and_older_links_wait_for_an_analysis(win):
    win._analysis_running = True

    win.today_page.bridge.newSession("B")
    win.today_page.bridge.browse("B")

    assert not win.current_client_id and win._pending_open is None
    win._analysis_running = False


def test_an_older_sessions_link_opens_browse_on_that_client(win, qtbot):
    win.today_page.bridge.browse("B")
    _wait_open(qtbot, win)

    assert (win.current_client_id, win.main_tabs.currentIndex()) == ("B", 2)


def test_a_client_the_page_does_not_show_is_ignored(win):
    win.today_page.bridge.browse("../x")
    win.today_page.bridge.newSession("nobody")

    assert not win.current_client_id and win.main_tabs.currentIndex() == TODAY


def test_one_unreadable_client_leaves_the_others(win, monkeypatch):
    real = win.session_manager.list_client_sessions

    def listing(client_id, status_filter=None):
        if client_id == "A":
            raise PermissionError("denied")
        return real(client_id, status_filter)

    monkeypatch.setattr(win.session_manager, "list_client_sessions", listing)
    win.today_page.refresh()

    state = win.today_page.bridge.state
    assert [c["error"] for c in state["clients"] if c["error"]] == ["CLIENT_A could not be read"]
    assert [r["client"] for r in state["rows"]] == ["Client B"]


def test_a_lost_server_keeps_the_rows_and_turns_the_buttons_off(win, qtbot, tmp_path):
    (tmp_path / "Clients").rename(tmp_path / "Gone")
    win.today_page.refresh()

    state = win.today_page.bridge.state
    assert state["offline"] and len(state["rows"]) == 2
    _click(win, "A")
    assert win._pending_open is None and win.session_path is None
    assert win.sidebar.connection_label.text() == "Server unreachable"


def test_the_page_draws_the_rows_and_reports_the_button(win, qtbot):
    view = win.today_page.view
    _until_js(qtbot, view, "document.querySelectorAll('.row button').length === 2")
    assert _eval(qtbot, view, "document.querySelectorAll('.cl').length") == 2
    assert _eval(qtbot, view, "document.querySelector('.row button').textContent") == "Run analysis"

    _eval(qtbot, view, "document.querySelector('.row button').click(); 1")
    qtbot.waitUntil(lambda: win.session_path == win.paths["A"], timeout=10000)


def test_showing_again_soon_does_not_read_again(win, monkeypatch):
    reads = []
    monkeypatch.setattr(win.session_manager, "list_client_sessions", lambda *a, **k: reads.append(1) or [])

    win.today_page.page_shown()
    assert reads == []
    win.today_page.refresh()
    assert len(reads) == 2


def test_closing_does_not_wait_for_a_slow_read(tmp_path, monkeypatch, qapp, qtbot):
    _share(tmp_path)
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path))
    gate = threading.Event()
    monkeypatch.setattr(
        SessionManager, "list_client_sessions", lambda *a, **k: gate.wait(10) and []
    )
    window = MainWindow()
    window.show()
    QApplication.processEvents()
    thread = window.today_page._thread

    window.close()

    assert thread.is_alive()
    gate.set()
    thread.join(10)


def test_an_empty_server_says_so(tmp_path, monkeypatch, qapp):
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path))
    monkeypatch.setattr(TodayPage, "USE_ASYNC", False)
    window = MainWindow()

    assert window.today_page.bridge.state["view"] == "no_clients"
    window.close()


def test_the_rail_shows_how_many_need_you(win):
    from PySide6.QtWidgets import QLabel

    assert win.nav_rail.button(TODAY).findChild(QLabel).text() == "2"


def test_a_row_does_nothing_while_an_analysis_runs(win, qtbot):
    _click(win, "A")
    _wait_open(qtbot, win)
    win._analysis_running = True

    _click(win, "B")

    assert (win.current_client_id, win.session_path) == ("A", win.paths["A"])
    win._analysis_running = False


def test_a_run_that_ends_after_its_session_was_left_is_dropped(win, qtbot):
    _click(win, "B")
    _wait_open(qtbot, win)
    win.actions_handler._run_session = win.paths["A"]

    win.actions_handler.on_analysis_complete((True, "report", object(), {}))

    assert win.analysis_results_df is None


def test_a_second_press_while_the_client_loads_keeps_one_load(win, qtbot, monkeypatch):
    switched = []
    real = win._switch_client
    monkeypatch.setattr(win, "_switch_client", lambda c: switched.append(c) or real(c))

    _click(win, "B")
    _click(win, "B")
    _wait_open(qtbot, win)

    assert switched == ["B"]
    assert win.session_path == win.paths["B"]


def test_rows_follow_a_changed_server_path(win, tmp_path_factory, monkeypatch):
    other = tmp_path_factory.mktemp("other")
    _share(other, clients=("Z",))
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(other))

    win.recheck_connection()
    win.today_page.refresh()

    assert [r["client"] for r in _rows(win)] == ["Client Z"]
    assert str(other) in str(win.session_manager.sessions_root)


def test_a_share_that_drops_while_listing_clients_keeps_the_rows(win, monkeypatch):
    monkeypatch.setattr("gui.today_page._reachable", lambda base: False)

    win.today_page.refresh()

    state = win.today_page.bridge.state
    assert state["offline"] and len(state["rows"]) == 2


def test_a_client_with_nothing_open_offers_a_new_session(win, qtbot, monkeypatch):
    pressed = []
    monkeypatch.setattr(win, "_with_client", lambda client, then: pressed.append(client))
    win.today_page.session_manager.update_session_status(win.paths["B"], "completed", manual=True)
    win.today_page.refresh()
    view = win.today_page.view
    _until_js(qtbot, view, "document.querySelector('button[data-new]') !== null")

    assert "No open session" in _eval(qtbot, view, "document.getElementById('rows').textContent")
    _eval(qtbot, view, "document.querySelector('button[data-new]').click(); 1")
    qtbot.waitUntil(lambda: pressed == ["B"])


def test_a_very_narrow_page_keeps_the_row_buttons_on_screen(win, qtbot):
    _analyse(win, "A")
    view = win.today_page.view
    win.today_page.setFixedWidth(560)
    _until_js(qtbot, view, "window.innerWidth <= 560 && !!document.querySelector('button[data-close]')")

    assert _eval(qtbot, view, "document.getElementById('today').scrollWidth <= window.innerWidth")
    assert _eval(qtbot, view, """[...document.querySelectorAll('.row button')]
        .every((b) => b.getBoundingClientRect().right <= window.innerWidth)""")


def _analyse(win, client):
    win.today_page.session_manager.update_session_info(win.paths[client], {"analysis_completed": True})
    win.today_page.refresh()
    return next(r for r in _rows(win) if r["key"].startswith(client + "/"))


def _info(win, client):
    return win.today_page.session_manager.get_session_info(win.paths[client])


def test_close_takes_the_row_off_and_undo_puts_it_back(win, qtbot):
    row = _analyse(win, "A")
    before = _info(win, "A")
    view = win.today_page.view
    _until_js(qtbot, view, "document.querySelector('button[data-close]') !== null")

    _eval(qtbot, view, "document.querySelector('button[data-close]').click()")
    qtbot.waitUntil(lambda: row["key"] not in [r["key"] for r in _rows(win)])

    assert _info(win, "A")["status"] == "completed"
    assert _info(win, "A")["status_manually_set"] is True
    assert [f["label"] for f in win.today_page.bridge.state["finished"]] == ["Closed"]

    _until_js(qtbot, view, "!document.getElementById('toast-undo').hidden")
    _eval(qtbot, view, "document.getElementById('toast-undo').click()")
    qtbot.waitUntil(lambda: row["key"] in [r["key"] for r in _rows(win)])

    assert _info(win, "A")["status"] == before["status"]
    assert "status_manually_set" not in _info(win, "A")


def test_close_refuses_a_session_another_pc_changed(win):
    row = _analyse(win, "A")
    win.today_page.session_manager.update_session_status(win.paths["A"], "abandoned", manual=True)

    win.today_page.bridge.closeSession(row["key"])

    assert _info(win, "A")["status"] == "abandoned"


def test_close_is_off_in_a_test_and_for_a_session_not_analysed(win):
    assert [r["closable"] for r in _rows(win)] == [False, False]
    row = _analyse(win, "A")
    win.today_page.session_manager.read_only = True

    win.today_page.bridge.closeSession(row["key"])
    win.today_page.session_manager.read_only = False

    assert _info(win, "A")["status"] == "active"


def test_a_second_press_on_close_keeps_the_undo(win):
    row = _analyse(win, "A")
    said = []
    win.today_page.bridge.toastRaised.connect(lambda text, undoable: said.append(undoable))

    win.today_page.bridge.closeSession(row["key"])
    win.today_page.bridge.closeSession(row["key"])

    assert said == [True]


def test_an_unreadable_session_is_not_blamed_on_another_pc(win, monkeypatch):
    row = _analyse(win, "A")
    errors = []
    monkeypatch.setattr("gui.today_page.show_error", lambda _host, title, _text: errors.append(title))
    monkeypatch.setattr(win.today_page.session_manager, "get_session_info", lambda _path: None)

    win.today_page.bridge.closeSession(row["key"])

    assert errors == ["The status wasn't updated"]
