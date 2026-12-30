"""A session from a downloaded export: the strip and the line on Setup."""

import pytest
from PySide6.QtWidgets import QApplication

from gui import site_browser
from shopify_tool import downloads

HEADER = "Name,Lineitem sku,Lineitem quantity,Shipping Method\n"


@pytest.fixture(scope="module", autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def main_window(tmp_path, monkeypatch):
    (tmp_path / "server").mkdir()
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path / "server"))
    monkeypatch.setattr(site_browser, "storage_root", lambda: tmp_path / "local")
    from gui.main_window_pyside import MainWindow

    win = MainWindow()
    win.show()
    QApplication.processEvents()
    win.profile_manager.create_client_profile("acme", "Client Acme")
    win.current_client_id = "acme"
    win.load_client_config("acme")
    win.update_ui_state()
    yield win
    win.ui_manager.shutdown_site_browser()
    win.close()


@pytest.fixture
def export(empty_downloads):
    def _export(name, *orders):
        path = empty_downloads / name
        path.write_text(
            HEADER + "".join(f"{n},A1,1,Standard\n" for n in orders), encoding="utf-8"
        )
        return path

    return _export


def _open_session(win):
    win.session_path = win.session_manager.create_session("acme")
    win.main_tabs.setCurrentIndex(0)
    win.update_ui_state()


def _strip_window(win, *paths):
    window = win.ui_manager._show_client_sites("acme")
    for path in paths:
        [found] = downloads.read_export(path, win.downloaded_exports._mapping()[0])
        window._offer([found], "")
    return window


def test_one_file_is_named_and_offers_a_new_session(main_window, export):
    window = _strip_window(main_window, export("orders_export.csv", "#1", "#2"))
    strip = window.download_strip
    assert not strip.isHidden()
    assert strip.names == ["orders_export.csv"]
    assert strip.button.text() == "New session"
    assert strip.button.isEnabled()


def test_the_same_content_twice_is_one_file_and_each_can_be_left_out(main_window, export):
    one = export("a.csv", "#1")
    copy = export("a (1).csv", "#1")
    two = export("b.csv", "#2")
    window = _strip_window(main_window, one, copy, two)
    strip = window.download_strip
    assert strip.names == ["a.csv", "b.csv"]
    assert strip.button.text() == "New session with 2 files"
    strip.remove_buttons[window.downloaded[0].digest].click()
    assert strip.names == ["b.csv"]
    assert one.exists()
    strip.close_button.click()
    assert strip.isHidden()


def test_closing_the_window_drops_the_strip(main_window, export):
    window = _strip_window(main_window, export("a.csv", "#1"))
    window.close()
    assert window.downloaded == []


def test_an_open_session_without_orders_is_filled(main_window, export):
    _open_session(main_window)
    session = main_window.session_path
    window = _strip_window(main_window, export("a.csv", "#1", "#2"))
    assert window.download_strip.button.text().startswith("Use in ")
    main_window.main_tabs.setCurrentIndex(1)
    window.download_strip.button.click()
    assert main_window.session_path == session
    assert main_window.orders_slot.is_valid
    assert main_window.orders_slot.keys == 2
    assert main_window.main_tabs.currentIndex() == 0
    assert window.download_strip.isHidden() and window.isHidden()
    assert main_window.analysis_results_df is None


def test_a_new_session_gets_several_files_merged(main_window, export, qtbot):
    window = _strip_window(main_window, export("a.csv", "#1"), export("b.csv", "#2"))
    window.download_strip.button.click()
    qtbot.waitUntil(lambda: main_window.orders_slot.is_valid, timeout=5000)
    assert main_window.session_path
    assert main_window.orders_slot.keys == 2
    assert "Downloads" in main_window.orders_slot.name
    assert window.downloaded == []


@pytest.mark.parametrize(
    ("attribute", "reason"),
    [("_analysis_running", "Wait for the analysis to finish.")],
)
def test_it_says_why_it_cannot(main_window, export, attribute, reason):
    window = _strip_window(main_window, export("a.csv", "#1"))
    setattr(main_window, attribute, True)
    window.refresh_downloads()
    assert not window.download_strip.button.isEnabled()
    assert window.download_strip.reason.text() == reason
    main_window.downloaded_exports.start([window.downloaded[0].path])
    assert main_window.session_path is None
    setattr(main_window, attribute, False)


def test_setup_offers_the_newest_download_and_use_loads_it(main_window, export, qtbot):
    export("orders_export.csv", "#1", "#2", "#3")
    _open_session(main_window)
    cards = lambda: main_window.setup_bridge.state["files"]["orders"]
    qtbot.waitUntil(lambda: bool(cards().get("newest")), timeout=5000)
    newest = cards()["newest"]
    assert (newest["name"], newest["orders"]) == ("orders_export.csv", "3 orders")
    main_window.setup_bridge.useNewest()
    assert main_window.orders_slot.keys == 3
    assert not cards().get("newest")


def test_setup_offers_nothing_without_a_fresh_export(main_window, qtbot):
    _open_session(main_window)
    qtbot.waitUntil(lambda: not main_window.downloaded_exports._looking, timeout=5000)
    assert main_window.setup_bridge.state["files"]["orders"]["newest"] == {}


def test_an_analysed_session_is_offered_nothing(main_window, export, qtbot):
    export("a.csv", "#1")
    _open_session(main_window)
    cards = lambda: main_window.setup_bridge.state["files"]["orders"]
    qtbot.waitUntil(lambda: bool(cards().get("newest")), timeout=5000)
    main_window._interrupted_run = str(main_window.session_path)
    main_window.setup_bridge.useNewest()
    assert main_window.orders_slot.path is None
    main_window.update_ui_state()
    assert cards()["newest"] == {}


def test_another_clients_download_is_not_offered(main_window, export, qtbot):
    path = export("a.csv", "#1")
    main_window.downloaded_exports.read(path, lambda _found: None)
    qtbot.waitUntil(lambda: bool(main_window.downloaded_exports._owner), timeout=5000)
    main_window.downloaded_exports._owner = dict.fromkeys(
        main_window.downloaded_exports._owner, "other"
    )
    _open_session(main_window)
    qtbot.waitUntil(lambda: not main_window.downloaded_exports._looking, timeout=5000)
    assert main_window.setup_bridge.state["files"]["orders"]["newest"] == {}


def test_nothing_starts_while_a_client_or_a_session_is_loading(main_window):
    exports = main_window.downloaded_exports
    main_window._session_job = object()
    assert exports.blocked() == "The app is busy."
    main_window._session_job = None
    main_window._loaded_client_id = "someone-else"
    assert exports.blocked() == "The client is still loading."
