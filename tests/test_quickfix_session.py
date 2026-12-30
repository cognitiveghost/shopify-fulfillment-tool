"""Quickfix: the bar announces a client only when it changed (spec §4.1)."""

import pytest
from PySide6.QtWidgets import QApplication

from gui.components.commandbar import CommandBar

FOOTER_BUTTONS = ("new_button", "manage_button", "refresh_button")


def _press_footer(bar, button):
    """What a click on the client list's footer does: the list opens, then the button is pressed."""
    bar.client_selector.showPopup()
    getattr(bar.client_selector.popup, button).click()


@pytest.fixture
def bar(qapp):
    bar = CommandBar()
    bar.set_clients(["A", "B"])
    bar.set_current_client("A")
    return bar


def test_a_footer_button_does_not_re_announce_the_client(bar):
    seen = []
    bar.clientChanged.connect(seen.append)
    for button in FOOTER_BUTTONS:
        _press_footer(bar, button)
    assert seen == []
    assert bar.current_client() == "A"


def test_a_refresh_does_not_re_announce_the_client(bar):
    seen = []
    bar.clientChanged.connect(seen.append)
    bar.set_clients(["A", "B", "C"])
    assert seen == []
    assert bar.current_client() == "A"


def test_a_real_change_still_emits(bar):
    seen = []
    bar.clientChanged.connect(seen.append)
    bar.set_current_client("B")
    bar.set_current_client("B")
    bar.set_current_client("A")
    assert seen == ["B", "A"]


@pytest.fixture
def main_window(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path))
    from gui.main_window_pyside import MainWindow

    win = MainWindow()
    win.show()
    QApplication.processEvents()
    yield win
    win.close()


def test_an_open_session_survives_the_client_menu(main_window, qtbot, monkeypatch):
    win = main_window
    win.profile_manager.create_client_profile("M", "Client M")
    win.command_bar.set_clients(["M"])
    win.command_bar.set_current_client("M")
    qtbot.waitUntil(lambda: win.current_client_id == "M", timeout=5000)
    qtbot.waitUntil(lambda: not win._client_load_workers, timeout=5000)

    win.session_path = "/tmp/session-under-test"
    resets = []
    monkeypatch.setattr(win, "_reset_session_state", lambda: resets.append(1))
    # The dialogs are modal; the bar's behaviour is what is under test.
    monkeypatch.setattr(win.client_directory, "open_create_client_dialog", lambda _p: None)
    monkeypatch.setattr(win, "open_manage_clients", lambda: None)

    for button in FOOTER_BUTTONS:
        _press_footer(win.command_bar, button)
    win.client_directory.loaded.emit(win.client_directory.gather())
    QApplication.processEvents()
    qtbot.wait(200)  # a wrongly-started client load would land in here

    assert resets == []
    assert win.session_path == "/tmp/session-under-test"


def test_a_client_that_failed_to_load_is_retried_by_a_refresh(main_window, qtbot, monkeypatch):
    win = main_window
    monkeypatch.setattr("gui.main_window_pyside.show_error", lambda *a, **k: None)
    loads = []
    monkeypatch.setattr(
        win, "_load_client_data", lambda cid: (loads.append(cid), (None, None, {}))[1]
    )
    win.command_bar.set_clients(["M"])
    win.command_bar.set_current_client("M")
    qtbot.waitUntil(lambda: loads == ["M"] and not win._client_load_workers, timeout=5000)
    QApplication.processEvents()

    win.command_bar.set_clients(["M"])  # "Refresh list"
    qtbot.waitUntil(lambda: loads == ["M", "M"], timeout=5000)


def test_the_sidebar_theme_button_takes_the_synchronised_path(main_window, qtbot):
    from gui.theme_manager import get_theme_manager

    manager = get_theme_manager()
    assert manager.get_current_theme_name() == "light"
    main_window.sidebar.theme_toggle.click()
    # set_theme directly would already be dark: the chrome waits for the page.
    assert manager.get_current_theme_name() == "light"
    qtbot.waitUntil(lambda: manager.get_current_theme_name() == "dark", timeout=2000)
