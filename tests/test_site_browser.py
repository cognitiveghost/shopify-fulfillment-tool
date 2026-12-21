"""The client sites window: separate sign-ins, local storage, safe failure.

Every address is on the reserved .invalid domain, so nothing leaves the PC.
"""

import sys

import pytest
import shiboken6
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication, QWidget

from gui import site_browser
from shared.components.confirm_dialog import ConfirmDialog
from shopify_tool import client_sites

SHOP = "https://shop.invalid/orders"
POST = "https://post.invalid/"


@pytest.fixture(autouse=True)
def browser_env(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(client_sites, "DEFAULT_URLS", {"shopify": SHOP})
    monkeypatch.setattr(site_browser, "storage_root", lambda: tmp_path / "local")
    opened = []
    monkeypatch.setattr(
        site_browser.QDesktopServices,
        "openUrl",
        lambda url: opened.append(url.toString()) or True,
    )
    yield opened
    QApplication.processEvents()
    site_browser.close_profiles()


@pytest.fixture
def pm(profile_manager):
    profile_manager.create_client_profile("M", "M Cosmetics")
    profile_manager.create_client_profile("A", "A Store")
    return profile_manager


@pytest.fixture
def open_window(pm):
    windows = []

    def _open(client_id="M"):
        window = site_browser.SiteBrowserWindow(None, pm, client_id)
        windows.append(window)
        return window

    yield _open
    for window in windows:
        window.release()
        window.close()


def test_each_client_gets_its_own_local_profile(open_window, pm, tmp_path):
    m, a = open_window("M"), open_window("A")
    assert m.profile is not a.profile
    assert m.profile.persistentStoragePath() != a.profile.persistentStoragePath()
    for window in (m, a):
        assert not window.profile.isOffTheRecord()
        path = window.profile.persistentStoragePath()
        assert path.startswith(str(tmp_path / "local"))
        assert window.current_view().page().profile() is window.profile
        assert window.current_view().page().webChannel() is None


def test_reopening_a_client_reuses_the_profile(open_window):
    first = open_window("M")
    profile = first.profile
    first.release()
    first.release()  # a second release does nothing
    assert open_window("M").profile is profile


def test_the_default_storage_is_not_the_server(monkeypatch, pm):
    monkeypatch.undo()
    assert str(pm.base_path) not in str(site_browser.storage_root())
    assert site_browser.storage_root().name == "client_sites"


def test_an_unknown_client_is_refused(pm):
    with pytest.raises(RuntimeError):
        site_browser.SiteBrowserWindow(None, pm, "NOPE")


def test_a_site_without_an_address_says_so(open_window):
    window = open_window()
    window.show_site("dpd")
    assert window.current_view() is None
    assert window.stack.currentWidget() is window.empty_label
    assert "DPD" in window.empty_label.text()
    assert not window.reload_button.isEnabled()
    assert not window.external_button.isEnabled()
    window.reload()  # nothing to reload, nothing raised


def test_open_in_the_normal_browser(open_window, browser_env):
    window = open_window()
    window.open_externally()
    assert browser_env == [SHOP]
    window.current_view().page().setUrl(QUrl("about:blank"))
    window.open_externally()  # a page with no web address falls back
    assert browser_env[-1] == SHOP


def test_a_browser_that_will_not_open_says_so(open_window, monkeypatch):
    monkeypatch.setattr(site_browser.QDesktopServices, "openUrl", lambda url: False)
    window = open_window()
    window.open_externally()
    assert window.status.text()


def test_page_events_only_show_for_the_site_in_front(open_window):
    window = open_window()
    window._on_loaded("shopify", False)
    assert "Reload" in window.status.text()
    window._on_loaded("shopify", True)
    assert window.status.text() == ""
    window._on_crash("shopify")
    assert window.status.text()
    window.reload()
    assert window.status.text() == ""
    window._on_loaded("dpd", False)
    window._on_crash("dpd")
    assert window.status.text() == ""
    window._on_url("dpd", QUrl(POST))
    assert window.address.text() != POST
    window._on_url("shopify", QUrl(POST))
    assert window.address.text() == POST
    window.back_button.click()
    window.forward_button.click()


class _Request:
    def openIn(self, page):
        self.page = page


def test_a_sign_in_popup_shares_the_clients_profile(open_window):
    window = open_window()
    request = _Request()
    window._open_popup(request)
    popup = window._popups[0]
    assert request.page.profile() is window.profile
    popup.close()
    assert window._popups == []
    window._drop_popup(popup)  # already dropped
    window._open_popup(_Request())
    window.release()
    assert window._popups == []


class _Signal:
    def connect(self, slot):
        self.slot = slot


class _Download:
    def __init__(self, state):
        self.isFinishedChanged = _Signal()
        self._state = state
        self.accepted = False

    def accept(self):
        self.accepted = True

    def downloadFileName(self):
        return "orders.csv"

    def downloadDirectory(self):
        return "Downloads"

    def state(self):
        return self._state


def test_a_downloaded_export_is_saved_and_named(open_window):
    states = site_browser.QWebEngineDownloadRequest.DownloadState
    window = open_window()
    download = _Download(states.DownloadCompleted)
    window._on_download(download)
    assert download.accepted
    assert "orders.csv" in window.status.text()
    download.isFinishedChanged.slot()
    assert "Downloads" in window.status.text()

    stopped = _Download(states.DownloadInterrupted)
    window._on_download(stopped)
    stopped.isFinishedChanged.slot()
    assert "Downloads" not in window.status.text()


def _answer(monkeypatch, links):
    def run(dialog):
        for site, url in links.items():
            dialog.fields[site].setText(url)
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(site_browser.AddressDialog, "exec", run)


def test_new_addresses_are_saved_and_opened(open_window, pm, monkeypatch):
    window = open_window()
    shopify = window.current_view()
    window.show_site("postone")
    _answer(monkeypatch, {"postone": "post.invalid/"})
    window.edit_addresses()
    assert pm.load_client_config("M")["site_links"] == {"postone": POST}
    assert window.current_view().url().host() in ("post.invalid", "")
    assert window._views["shopify"] is shopify  # unchanged, left as it was

    _answer(monkeypatch, {"shopify": "https://other.invalid/", "postone": ""})
    window.edit_addresses()
    assert window.current_view() is None
    assert not shiboken6.isValid(shopify)


def test_cancelling_the_addresses_saves_nothing(open_window, pm, monkeypatch):
    monkeypatch.setattr(site_browser.AddressDialog, "exec", lambda dialog: 0)
    open_window().edit_addresses()
    assert "site_links" not in pm.load_client_config("M")


def test_a_bad_address_keeps_the_dialog_open(qapp):
    dialog = site_browser.AddressDialog(None, "M", {"dpd": "file:///x"})
    dialog.accept()
    assert dialog.result() == 0
    assert not dialog.error_label.isHidden()
    assert "DPD" in dialog.error_label.text()


def test_a_failed_save_says_so_and_keeps_the_page(open_window, pm, monkeypatch):
    window = open_window()
    _answer(monkeypatch, {"postone": POST})

    def fail(*_args):
        raise OSError("share gone")

    monkeypatch.setattr(pm, "save_client_config", fail)
    window.edit_addresses()
    assert window.error_banner.headline()
    assert "site_links" not in window.config

    monkeypatch.setattr(pm, "load_client_config", lambda _c: None)
    window.edit_addresses()
    assert "site_links" not in window.config


def test_sign_out_starts_an_empty_folder(open_window, monkeypatch, tmp_path):
    window = open_window()
    old_view, old_profile = window.current_view(), window.profile
    old_folder = window.profile.persistentStoragePath()
    (tmp_path / old_folder / "token").write_text("secret")
    window._open_popup(_Request())
    monkeypatch.setattr(ConfirmDialog, "ask", lambda *a, **k: False)
    window.sign_out()
    assert window.profile is old_profile

    monkeypatch.setattr(ConfirmDialog, "ask", lambda *a, **k: True)
    window.sign_out()
    assert window._popups == []
    assert not shiboken6.isValid(old_view) and not shiboken6.isValid(old_profile)
    # The old folder is never opened again. Whether it is already gone depends
    # on Chromium, which can still be writing to it.
    assert window.profile.persistentStoragePath() != old_folder
    assert not (site_browser.Path(window.profile.persistentStoragePath()) / "token").exists()
    assert window.current_view().page().profile() is window.profile
    assert window.status.text()


def test_the_next_sign_in_survives_a_restart(open_window, monkeypatch, tmp_path):
    monkeypatch.setattr(ConfirmDialog, "ask", lambda *a, **k: True)
    window = open_window()
    window.sign_out()
    folder = tmp_path / window.profile.persistentStoragePath()
    (folder / "token").write_text("new sign-in")
    window.release()
    site_browser.close_profiles()
    open_window()
    assert (folder / "token").exists()


def test_a_folder_left_behind_is_removed_at_the_next_start(
    open_window, pm, tmp_path
):
    # Made by hand: Chromium writes into a folder it has had open for a while
    # after its profile is gone, so only one it never opened stays deleted.
    key = client_sites.profile_key("M", pm.load_client_config("M"))
    old, newer = tmp_path / "local" / key / "1", tmp_path / "local" / key / "7"
    for folder in (old, newer):
        folder.mkdir(parents=True)
        (folder / "token").write_text("sign-in")
    assert open_window().profile.persistentStoragePath() == str(newer)
    assert not old.exists()
    assert (newer / "token").exists()


def test_a_sign_out_that_cannot_happen_says_so(open_window, monkeypatch):
    window = open_window()
    folder = window.profile.persistentStoragePath()
    monkeypatch.setattr(ConfirmDialog, "ask", lambda *a, **k: True)

    def fail(_key):
        raise OSError("read only")

    monkeypatch.setattr(site_browser, "forget_sign_ins", fail)
    window.sign_out()
    assert window.error_banner.headline()
    assert window.profile.persistentStoragePath() == folder
    assert window.current_view() is not None


def test_a_window_released_under_a_dialog_does_nothing_more(open_window, monkeypatch, pm):
    window = open_window()
    monkeypatch.setattr(ConfirmDialog, "ask", lambda *a, **k: window.release() or True)
    profile = window.profile
    window.sign_out()
    assert shiboken6.isValid(profile)

    other = open_window()
    monkeypatch.setattr(
        site_browser.AddressDialog, "exec", lambda d: other.release() or 1
    )
    other.edit_addresses()
    assert "site_links" not in pm.load_client_config("M")


def test_a_download_that_ends_after_release_is_ignored(open_window):
    window = open_window()
    download = _Download(
        site_browser.QWebEngineDownloadRequest.DownloadState.DownloadCompleted
    )
    window._on_download(download)
    window.release()
    window.status.setText("")
    download.isFinishedChanged.slot()
    assert window.status.text() == ""


def test_a_site_cannot_open_a_dialog(open_window):
    window = open_window()
    page = window.current_view().page()
    origin = QUrl(SHOP)
    page.javaScriptAlert(origin, "<b>hi</b>" + "x" * 500)
    assert window.status.text().startswith("<b>hi</b>")
    assert len(window.status.text()) == 300
    assert page.javaScriptConfirm(origin, "Delete?") is False
    assert "Delete?" in window.status.text()
    assert page.javaScriptPrompt(origin, "Name?", "") == (False, "")
    assert page.chooseFiles(page.FileSelectionMode.FileSelectOpen, [], []) == []
    assert "browser" in window.status.text()


def test_a_second_copy_of_the_app_is_refused(open_window, tmp_path, pm):
    key = client_sites.profile_key("M", pm.load_client_config("M"))
    folder = tmp_path / "local" / key
    folder.mkdir(parents=True)
    held = site_browser.QLockFile(str(folder / "in-use.lock"))
    assert held.tryLock(0)
    with pytest.raises(site_browser.ProfileInUseError) as refused:
        open_window()
    assert refused.value.what_to_do
    held.unlock()


# --- the main window -------------------------------------------------------


@pytest.fixture
def main_window(pm, monkeypatch):
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(pm.base_path))
    from gui.main_window_pyside import MainWindow

    win = MainWindow()
    QApplication.processEvents()
    yield win
    win.close()


def _menu_item(win):
    win.ui_manager._refresh_overflow()
    return win.ui_manager._client_sites_item


def test_the_menu_item_needs_a_client(main_window):
    main_window.current_client_id = None
    assert not _menu_item(main_window).isEnabled()
    main_window.ui_manager._open_client_sites()
    assert main_window.ui_manager._site_browser is None
    main_window.current_client_id = "M"
    assert _menu_item(main_window).isEnabled()


def test_the_window_opens_once_and_closes_on_client_change(main_window):
    ui = main_window.ui_manager
    main_window.current_client_id = "M"
    ui._open_client_sites()
    window = ui._site_browser
    assert window.isVisible() and window.client_id == "M"
    ui._open_client_sites()
    assert ui._site_browser is window

    main_window.current_client_id = "A"
    ui._open_client_sites()
    assert ui._site_browser.client_id == "A"
    assert window._released

    other = ui._site_browser
    main_window.on_client_changed("M")
    assert other._released and ui._site_browser is None
    main_window.threadpool.waitForDone()
    QApplication.processEvents()


def test_a_lost_connection_closes_it(main_window):
    main_window.current_client_id = "M"
    main_window.ui_manager._open_client_sites()
    main_window.ui_manager._on_connection_changed(False)
    assert main_window.ui_manager._site_browser is None


def test_closing_the_app_destroys_the_pages_and_profiles(main_window):
    main_window.current_client_id = "M"
    main_window.ui_manager._open_client_sites()
    profile = main_window.ui_manager._site_browser.profile
    main_window.close()
    assert not shiboken6.isValid(profile)


def test_a_broken_browser_leaves_the_app_running(main_window, monkeypatch):
    main_window.current_client_id = "M"
    monkeypatch.setitem(sys.modules, "gui.site_browser", None)
    main_window.ui_manager._open_client_sites()
    assert main_window.ui_manager._site_browser is None
    assert main_window.error_banner.headline()
    main_window.ui_manager.shutdown_site_browser()


def test_a_failure_while_closing_is_only_logged(main_window, monkeypatch, caplog):
    class Broken(QWidget):
        def release(self):
            raise RuntimeError("boom")

    main_window.ui_manager._site_browser = Broken()
    main_window.ui_manager.close_site_browser()
    assert "Closing client sites failed" in caplog.text

    def fail():
        raise RuntimeError("boom")

    monkeypatch.setattr(site_browser, "close_profiles", fail)
    main_window.ui_manager.shutdown_site_browser()
    assert "Closing browser profiles failed" in caplog.text
    monkeypatch.undo()
