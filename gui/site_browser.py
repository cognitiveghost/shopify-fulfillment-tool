"""The client's own sites in a window of the app, to compare with an export.

This window only shows: it reads nothing from a page (gui/shop_reader.py does,
ADR 0026), and no page gets a web channel, so a site cannot reach the app. Each client has its own browser profile, stored on
this PC only; passwords are not stored (QtWebEngine has no password manager).

Imported only when the window is first opened, so a failure here leaves the
rest of the app alone.
"""

import logging
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit

import shiboken6
from PySide6.QtCore import QLockFile, QSettings, QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWebEngineCore import (
    QWebEngineDownloadRequest,
    QWebEngineLoadingInfo,
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineWebAuthUxRequest,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from gui.components.error_banner import show_error
from gui.theme_manager import set_button_role
from shared.components.confirm_dialog import ConfirmDialog
from shared.i18n import _
from shared.theme import (
    apply_dialog_button_roles,
    restore_window_geometry,
    save_window_geometry,
)
from shopify_tool import client_sites

logger = logging.getLogger(__name__)

_GEOMETRY_KEY = "site_browser/geometry"
_SITE_BUTTON_PX = 88
# A site's own message is shown on one status line, never longer than this.
_SITE_MESSAGE_CHARS = 300
_SHOPIFY_HOSTS = ("accounts.shopify.com", "admin.shopify.com")

# One profile per client for the life of the app: a second profile over the same
# folder, while the first is still shutting down, corrupts it.
_profiles: dict[str, QWebEngineProfile] = {}
_locks: dict[str, QLockFile] = {}
# Told before a profile is destroyed, so its pages can go first (gui/shop_reader.py).
_page_owners: list = []


def before_profile_goes(release) -> None:
    """Call `release(key)` before `key`'s profile is destroyed, or release(None)
    before all of them are."""
    _page_owners.append(release)


def _release_pages(key: str | None) -> None:
    for release in list(_page_owners):
        try:
            release(key)
        except RuntimeError:  # its owner is already gone
            _page_owners.remove(release)


class ProfileInUseError(RuntimeError):
    """Another running copy of the app has this client's sites open."""

    def __init__(self) -> None:
        super().__init__("client sites are open in another copy of the app")
        self.what_to_do = _(
            "This client's sites are open in another Fulfilment window on this PC. "
            "Close it there first."
        )


def storage_root() -> Path:
    """This PC's folder for sign-ins. Never the shared server."""
    base = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.GenericDataLocation
    )
    return Path(base) / "ShopifyFulfillmentTool" / "client_sites"


def _generations(folder: Path) -> list[int]:
    """The numbered sign-in folders of a client, oldest first. Sign out starts
    a new one, so what it left behind is never opened again."""
    return sorted(
        int(d.name) for d in folder.glob("*") if d.is_dir() and d.name.isdigit()
    )


def _remove_old(folder: Path, current: int) -> None:
    """Best effort. Chromium can still be writing a folder whose profile has just
    gone, and put files back; a later start removes them."""
    for number in _generations(folder):
        if number != current:
            shutil.rmtree(folder / str(number), ignore_errors=True)


def profile_for(key: str) -> QWebEngineProfile:
    """The persistent profile called `key`, made on first use.

    Raises:
        ProfileInUseError: another process on this PC holds it.
    """
    if key in _profiles:
        return _profiles[key]
    folder = storage_root() / key
    folder.mkdir(parents=True, exist_ok=True)
    if key not in _locks:
        lock = QLockFile(str(folder / "in-use.lock"))
        lock.setStaleLockTime(0)  # only a dead process's lock is stale
        if not lock.tryLock(0):
            raise ProfileInUseError()
        _locks[key] = lock
    current = max(_generations(folder), default=1)
    _remove_old(folder, current)
    path = folder / str(current)
    path.mkdir(exist_ok=True)
    profile = QWebEngineProfile(f"{key}_{current}", QApplication.instance())
    profile.setPersistentStoragePath(str(path))
    profile.setCachePath(str(path / "cache"))
    _profiles[key] = profile
    return profile


def forget_sign_ins(key: str) -> None:
    """Drop everything `key` was signed in to. Its pages must be gone first.

    Raises:
        OSError: the new folder couldn't be made; nothing has changed.
    """
    folder = storage_root() / key
    current = max(_generations(folder), default=1) + 1
    (folder / str(current)).mkdir(parents=True)
    _release_pages(key)
    profile = _profiles.pop(key, None)
    if profile is not None:
        shiboken6.delete(profile)
    _remove_old(folder, current)


def close_profiles() -> None:
    """Destroy every profile, which writes its cookies to disk. Every page
    using one must be gone first."""
    _release_pages(None)
    while _profiles:
        _key, profile = _profiles.popitem()
        shiboken6.delete(profile)
    while _locks:
        _key, lock = _locks.popitem()
        lock.unlock()


class SitePage(QWebEnginePage):
    """A page that never opens a dialog of its own.

    A dialog runs its own event loop inside the page, and destroying the page
    then (client switch, quit) aborts the whole app. What the site says goes to
    the window's status line instead; a question is answered No.
    """

    def __init__(self, profile, parent, say) -> None:
        super().__init__(profile, parent)
        self._say = say
        self.webAuthUxRequested.connect(self._decline_passkey)

    def _decline_passkey(self, request) -> None:
        """Passkeys from a password manager's extension can't work here. Windows'
        own passkeys and security keys can: Windows draws that box itself, so on
        Windows the request is left to it. Anything that would need a screen of
        ours is cancelled, or the site's button spins for ever."""
        states = QWebEngineWebAuthUxRequest.WebAuthUxState
        # Cancelling raises the signal again, state Cancelled: without this
        # check the two call each other until the app hangs.
        if request.state() == states.Cancelled:
            return
        if sys.platform != "win32":
            request.cancel()
            self._say(_("Passkeys don't work in this window. Sign in with your password."))
            return
        self._say(
            _(
                "Proton Pass passkeys don't work here. Use your password, "
                "a Windows passkey or a security key."
            )
        )
        needs_us = (states.SelectAccount, states.CollectPin, states.RequestFailed)

        def on_state(state) -> None:
            if state in needs_us:
                request.cancel()

        request.stateChanged.connect(on_state)
        on_state(request.state())

    def _decline(self, question: str) -> None:
        self._say(
            _(
                "The site asked “{question}” and got No. "
                "Use Open in normal browser to answer it.",
                question=question[:_SITE_MESSAGE_CHARS],
            )
        )

    def javaScriptAlert(self, _origin, message: str) -> None:
        self._say(message[:_SITE_MESSAGE_CHARS])

    def javaScriptConfirm(self, _origin, message: str) -> bool:
        self._decline(message)
        return False

    def javaScriptPrompt(self, _origin, message: str, _default: str):
        self._decline(message)
        return False, ""

    def chooseFiles(self, _mode, _old_files, _accepted_types) -> list[str]:
        self._say(_("To send a file to the site, use Open in normal browser."))
        return []


class AddressDialog(QDialog):
    """The three addresses of one client."""

    def __init__(self, parent, client_name: str, links: dict) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Site addresses — {client}", client=client_name))
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        hint = QLabel(
            _(
                "Every PC sees these addresses. Don't paste a link that holds "
                "a password or a sign-in code."
            ),
            self,
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        form = QFormLayout()
        self.fields: dict[str, QLineEdit] = {}
        for site, label in client_sites.SITES:
            field = QLineEdit(str(links.get(site) or ""), self)
            field.setPlaceholderText(client_sites.DEFAULT_URLS.get(site, "https://"))
            self.fields[site] = field
            form.addRow(label, field)
        layout.addLayout(form)

        self.error_label = QLabel(self)
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        apply_dialog_button_roles(buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def links(self) -> dict[str, str]:
        return {
            site: client_sites.normalize_url(field.text())
            for site, field in self.fields.items()
        }

    def accept(self) -> None:
        for site, label in client_sites.SITES:
            url = self.links()[site]
            if url and not client_sites.is_valid_url(url):
                self.error_label.setText(
                    _("The {site} address must be an https:// web address.", site=label)
                )
                self.error_label.show()
                self.fields[site].setFocus()
                return
        super().accept()


class SiteBrowserWindow(QWidget):
    """One client's sites. A client change closes it; it never switches."""

    def __init__(self, parent, profile_manager, client_id: str) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.profile_manager = profile_manager
        self.client_id = client_id
        self.config = profile_manager.load_client_config(client_id)
        if self.config is None:
            raise RuntimeError(f"No client config for CLIENT_{client_id}")
        self.client_name = self.config.get("client_name") or client_id
        self._key = client_sites.profile_key(client_id, self.config)
        self.profile = profile_for(self._key)
        self._views: dict[str, QWebEngineView] = {}
        self._popups: list[QDialog] = []
        self._site = client_sites.SITES[0][0]
        self._released = False
        self.order_panel: QWidget | None = None  # gui/order_desk.py adds it

        self.setWindowTitle(_("Client sites — {client}", client=self.client_name))
        self.setMinimumSize(900, 600)
        self._build()
        self.profile.downloadRequested.connect(self._on_download)

        self._settings = QSettings("ShopifyFulfillmentTool", "FulfillmentApp")
        if not restore_window_geometry(self, self._settings, _GEOMETRY_KEY):
            self.resize(1200, 800)
        self.show_site(self._site)

    def _build(self) -> None:
        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        self.site_buttons: dict[str, QPushButton] = {}
        for site, label in client_sites.SITES:
            button = QPushButton(label, self)
            button.setAutoDefault(False)
            # Room for the focus ring and the bold primary text.
            button.setMinimumWidth(_SITE_BUTTON_PX)
            button.clicked.connect(lambda _checked=False, s=site: self.show_site(s))
            self.site_buttons[site] = button
            top.addWidget(button)
        top.addStretch(1)
        top.addWidget(QLabel(_("Sign-ins are saved on this PC only. Proton Pass passkeys don't work here."), self))
        self.addresses_button = self._button(_("Addresses…"), self.edit_addresses)
        self.sign_out_button = self._button(_("Sign out"), self.sign_out)
        top.addWidget(self.addresses_button)
        top.addWidget(self.sign_out_button)
        layout.addLayout(top)

        bar = QHBoxLayout()
        self.back_button = self._button(_("Back"), lambda: self._act("back"))
        self.forward_button = self._button(_("Forward"), lambda: self._act("forward"))
        self.reload_button = self._button(_("Reload"), self.reload)
        for button in (self.back_button, self.forward_button, self.reload_button):
            bar.addWidget(button)
        # Read only: it says where you are, so a sign-in form can be trusted.
        self.address = QLineEdit(self)
        self.address.setReadOnly(True)
        bar.addWidget(self.address, 1)
        self.external_button = self._button(
            _("Open in normal browser"), self.open_externally
        )
        bar.addWidget(self.external_button)
        layout.addLayout(bar)

        self.stack = QStackedWidget(self)
        self.empty_label = QLabel(self)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setWordWrap(True)
        self.stack.addWidget(self.empty_label)
        self.body = QHBoxLayout()
        self.body.setSpacing(0)
        self.body.addWidget(self.stack, 1)
        layout.addLayout(self.body, 1)

        self.status = QLabel(self)
        self.status.setWordWrap(True)
        # A site's own words end up here: never read them as rich text.
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)

    def _button(self, text: str, slot) -> QPushButton:
        button = QPushButton(text, self)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def current_view(self) -> QWebEngineView | None:
        return self._views.get(self._site)

    def set_side_panel(self, panel: QWidget) -> None:
        """The order panel, on the right of the page."""
        self.order_panel = panel
        self.body.addWidget(panel)

    def show_address(self, url: str) -> None:
        """A shop's admin page, to sign in to it (ADR 0026)."""
        if client_sites.is_valid_url(url):
            self.open_url(url, url)

    def open_url(self, key: str, url: str) -> None:
        """`url` in the view called `key`: a site's own, or one kept for it."""
        if self._released or not client_sites.is_valid_url(url):
            return
        self._site = key
        for name, button in self.site_buttons.items():
            set_button_role(button, "primary" if name == key else "secondary")
        self.status.clear()
        view = self._views.get(key)
        if view is None:
            view = self._make_view(key, url)
        else:
            view.setProperty("recovered", False)
            view.load(QUrl(url))  # afresh, not wherever it was left
        self.stack.setCurrentWidget(view)
        self.address.setText(url)
        self.address.setCursorPosition(0)
        for button in (
            self.back_button,
            self.forward_button,
            self.reload_button,
            self.external_button,
        ):
            button.setEnabled(True)

    def show_site(self, site: str) -> None:
        self._site = site
        for key, button in self.site_buttons.items():
            set_button_role(button, "primary" if key == site else "secondary")
        self.status.clear()
        view = self._views.get(site)
        url = client_sites.site_url(self.config, site)
        if view is None and url:
            view = self._make_view(site, url)
        if view is None:
            self.empty_label.setText(
                _(
                    "No address for {site} yet. Click Addresses… to add it.",
                    site=dict(client_sites.SITES)[site],
                )
            )
            self.stack.setCurrentWidget(self.empty_label)
            self.address.clear()
        else:
            self.stack.setCurrentWidget(view)
            self.address.setText(view.url().toString() or url or "")
        for button in (
            self.back_button,
            self.forward_button,
            self.reload_button,
            self.external_button,
        ):
            button.setEnabled(view is not None)

    def _make_page(self, view: QWebEngineView) -> QWebEnginePage:
        page = SitePage(self.profile, view, self.status.setText)
        page.newWindowRequested.connect(self._open_popup)
        view.setPage(page)
        return page

    def _make_view(self, site: str, url: str) -> QWebEngineView:
        view = QWebEngineView(self)
        self._make_page(view)
        view.urlChanged.connect(lambda to, s=site: self._on_url(s, to))
        view.page().loadingChanged.connect(lambda info, v=view: self._on_loading(v, info))
        view.loadFinished.connect(lambda ok, s=site: self._on_loaded(s, ok))
        view.renderProcessTerminated.connect(lambda *_a, s=site: self._on_crash(s))
        self._views[site] = view
        self.stack.addWidget(view)
        view.load(QUrl(url))
        return view

    def _on_url(self, site: str, url: QUrl) -> None:
        if site == self._site:
            self.address.setText(url.toString())
            self.address.setCursorPosition(0)

    def _on_loading(self, view: QWebEngineView, info) -> None:
        """Shopify's sign-in can end on "page could not be found", with an
        address that Reload only asks for again. Go to its front page, once."""
        if info.status() == QWebEngineLoadingInfo.LoadStatus.LoadStartedStatus:
            return
        address = urlsplit(info.url().toString())
        if address.hostname not in _SHOPIFY_HOSTS:
            return
        if "/orders" in address.path:
            return  # an order that isn't there: say so, don't jump elsewhere
        missing = (
            info.errorDomain() == QWebEngineLoadingInfo.ErrorDomain.HttpStatusCodeDomain
            and info.errorCode() == 404
        ) or "not found" in view.title().lower()
        if missing and not view.property("recovered"):
            view.setProperty("recovered", True)
            front = QUrl(client_sites.DEFAULT_URLS["shopify"])
            QTimer.singleShot(0, view, lambda: view.load(front))

    def _on_loaded(self, site: str, ok: bool) -> None:
        if site != self._site:
            return
        if ok:
            self.status.clear()
        else:
            self.status.setText(_("The page didn't load. Try Reload."))

    def _on_crash(self, site: str) -> None:
        if site == self._site:
            self.status.setText(_("The page stopped working. Press Reload."))

    def _act(self, action: str) -> None:
        view = self.current_view()
        if view is not None:
            getattr(view, action)()

    def reload(self) -> None:
        self.status.clear()
        self._act("reload")

    def open_externally(self) -> None:
        view = self.current_view()
        url = view.url() if view is not None else QUrl()
        if url.scheme() not in ("http", "https"):
            fallback = (
                client_sites.site_url(self.config, self._site)
                if self._site in dict(client_sites.SITES)
                else self._site
            )
            url = QUrl(fallback or "")
        if url.isValid() and not QDesktopServices.openUrl(url):
            self.status.setText(_("The normal browser didn't open."))

    def _open_popup(self, request) -> None:
        """A sign-in window the site opens, in the same client's profile."""
        popup = QDialog(self)
        popup.resize(640, 720)
        layout = QVBoxLayout(popup)
        layout.setContentsMargins(0, 0, 0, 0)
        view = QWebEngineView(popup)
        page = self._make_page(view)
        view.urlChanged.connect(lambda url: popup.setWindowTitle(url.host()))
        page.windowCloseRequested.connect(popup.close)
        layout.addWidget(view)
        popup.finished.connect(lambda _r, p=popup: self._drop_popup(p))
        self._popups.append(popup)
        request.openIn(page)
        popup.show()

    def _drop_popup(self, popup: QDialog) -> None:
        if popup in self._popups:
            self._popups.remove(popup)
            popup.deleteLater()

    def _on_download(self, download: QWebEngineDownloadRequest) -> None:
        """An export downloaded from the site goes to the Downloads folder."""
        download.isFinishedChanged.connect(lambda d=download: self._on_downloaded(d))
        download.accept()
        self.status.setText(_("Downloading {name}…", name=download.downloadFileName()))

    def _on_downloaded(self, download: QWebEngineDownloadRequest) -> None:
        if self._released:
            return
        done = QWebEngineDownloadRequest.DownloadState.DownloadCompleted
        if download.state() == done:
            path = Path(download.downloadDirectory()) / download.downloadFileName()
            self.status.setText(_("Saved to {path}", path=str(path)))
        else:
            self.status.setText(_("The download didn't finish."))

    def edit_addresses(self) -> None:
        # Read again: another PC may have saved since this window opened.
        fresh = self.profile_manager.load_client_config(self.client_id) or self.config
        dialog = AddressDialog(self, self.client_name, client_sites.saved_links(fresh))
        # The window can be released while a dialog is open (lost connection).
        if not dialog.exec() or self._released:
            return
        try:
            links = dialog.links()
            updated = self.profile_manager.modify_client_config(
                self.client_id, lambda config: client_sites.with_site_links(config, links)
            )
        except Exception:
            logger.exception("Saving site addresses for CLIENT_%s", self.client_id)
            show_error(
                self,
                _("The addresses weren't saved"),
                _("Check the server connection and try again."),
            )
            return
        fixed = dict(client_sites.SITES)
        old = {s: client_sites.site_url(self.config, s) for s in self._views if s in fixed}
        self.config = updated
        for site, url in old.items():
            if client_sites.site_url(self.config, site) != url:
                self._destroy_view(self._views.pop(site))
        self._show_again()

    def _show_again(self) -> None:
        if self._site in dict(client_sites.SITES):
            self.show_site(self._site)
        elif client_sites.is_valid_url(self._site):
            self.show_address(self._site)
        else:  # an order's own view, gone with the sign-ins
            self.show_site(client_sites.SITES[0][0])

    def sign_out(self) -> None:
        confirmed = ConfirmDialog.ask(
            self,
            title=_("Sign out of {client}'s sites?", client=self.client_name),
            body=_(
                "You will have to sign in again on this PC. "
                "Other clients stay signed in."
            ),
            verb=_("Sign out"),
        )
        if not confirmed or self._released:
            return
        # Pages first: a live one can write its cookie back.
        self._destroy_pages()
        self.profile.downloadRequested.disconnect(self._on_download)
        failed = False
        try:
            forget_sign_ins(self._key)
        except OSError:
            logger.exception("Signing out of CLIENT_%s", self.client_id)
            failed = True
        self.profile = profile_for(self._key)
        self.profile.downloadRequested.connect(self._on_download)
        self._show_again()
        if failed:
            show_error(
                self,
                _("Sign out didn't finish"),
                _("You are still signed in on this PC. Restart the app and try again."),
            )
        else:
            self.status.setText(_("Signed out."))

    def _destroy_pages(self) -> None:
        for popup in list(self._popups):
            self._popups.remove(popup)
            shiboken6.delete(popup)
        for site in list(self._views):
            self._destroy_view(self._views.pop(site))

    def _destroy_view(self, view: QWebEngineView) -> None:
        self.stack.removeWidget(view)
        shiboken6.delete(view)  # takes its page with it, before any profile goes

    def release(self) -> None:
        """Destroy every page. The window is unusable afterwards."""
        if self._released:
            return
        self._released = True
        save_window_geometry(self, self._settings, _GEOMETRY_KEY)
        self.profile.downloadRequested.disconnect(self._on_download)
        self._destroy_pages()

    def closeEvent(self, event) -> None:
        save_window_geometry(self, self._settings, _GEOMETRY_KEY)
        super().closeEvent(event)
