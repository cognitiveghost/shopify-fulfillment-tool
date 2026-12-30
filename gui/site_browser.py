"""The client's own sites in a window of the app, to compare with an export.

This window only shows: it reads nothing from a page it shows (gui/shop_reader.py
loads its own, ADR 0026), and no page gets a web channel, so a site cannot reach the app. Each client has its own browser profile, stored on
this PC only; passwords are not stored (QtWebEngine has no password manager).

Imported only when the window is first opened, so a failure here leaves the
rest of the app alone.
"""

import logging
import shutil
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

import shiboken6
from PySide6.QtCore import (
    QEvent,
    QLockFile,
    QPoint,
    QSettings,
    QStandardPaths,
    Qt,
    QTimer,
    QUrl,
)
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
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from gui.components.browser_bar import (
    AddressBox,
    DownloadStrip,
    MessageStrip,
    SiteSwitch,
    icon_button,
)
from gui.components.error_banner import show_error
from gui.shop_counts import admin_address
from gui.theme_manager import set_button_role
from shared.components.confirm_dialog import ConfirmDialog
from shared.components.dialog import DialogFrame, field
from shared.components.overflow import OverflowMenu
from shared.i18n import _
from shared.icons import icon
from shared.theme import (
    apply_dialog_button_roles,
    current_tokens,
    font_css,
    on_theme_changed,
    restore_window_geometry,
    save_window_geometry,
)
from shopify_tool import client_sites, shops

logger = logging.getLogger(__name__)

_GEOMETRY_KEY = "site_browser/geometry"
# The site switch turns into a drop-down when it would take more of the bar.
_SWITCH_SHARE = 0.45
# The address keeps this much, enough to read the host; below _NARROW_PX the
# Normal browser button is only its glyph, to leave it that.
_ADDRESS_PX = 300
_NARROW_PX = 1100
# A site's own message is shown on the strip, never longer than this.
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


def _stored_sign_ins(path: Path) -> str:
    """What a profile's cookie file holds, for the log: counts only, never a
    value or a site. Read before the profile opens the file."""
    file = path / "Cookies"
    if not file.is_file():
        return "no cookie file"
    # Chromium counts microseconds from 1601.
    now = int((time.time() + 11_644_473_600) * 1_000_000)
    try:
        uri = f"{file.as_uri()}?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            total, session, expired, wordpress = db.execute(
                "SELECT COUNT(*), TOTAL(is_persistent = 0),"
                " TOTAL(is_persistent = 1 AND expires_utc < ?),"
                " TOTAL(name LIKE 'wordpress_logged_in%') FROM cookies",
                (now,),
            ).fetchone()
    except (sqlite3.Error, ValueError) as e:
        return f"cookie file not readable ({type(e).__name__})"
    return (
        f"{total} cookies on disk ({session:.0f} session, {expired:.0f} expired, "
        f"{wordpress:.0f} WordPress sign-in)"
    )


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
    client = key.rsplit("_", 1)[0]
    others = sorted(
        d.name for d in storage_root().glob(f"{client}_*") if d.name != key
    )
    logger.info(
        "Client sites: opening %s, folder %s: %s; other folders for this client: %s",
        key, current, _stored_sign_ins(path), ", ".join(others) or "none",
    )
    profile = QWebEngineProfile(f"{key}_{current}", QApplication.instance())
    profile.setPersistentStoragePath(str(path))
    profile.setCachePath(str(path / "cache"))
    # Qt's default drops session cookies on quit, which is how a sign-in without
    # "Remember me" is kept. Sign out stops using the folder and deletes it
    # (_remove_old: best effort, retried when the profile is next opened).
    profile.setPersistentCookiesPolicy(
        QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies
    )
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
    if _profiles:
        logger.info("Client sites: closing %s", ", ".join(sorted(_profiles)))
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
    the window's message strip instead; a question is answered No.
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


class AddressDialog(DialogFrame):
    """The addresses of one client. A client with shops set up has no Shopify
    field: the shops' own addresses are used, and the saved one is left alone."""

    def __init__(self, parent, client_name: str, links: dict, sites=client_sites.SITES) -> None:
        super().__init__(
            parent,
            title=_("Site addresses"),
            heading=_("{client}, site addresses", client=client_name),
            width=520,
        )
        self.fields: dict[str, QLineEdit] = {}
        self._sites = sites
        for site, label in sites:
            edit = QLineEdit(str(links.get(site) or ""), self)
            edit.setPlaceholderText(client_sites.DEFAULT_URLS.get(site, "https://"))
            self.fields[site] = edit
            self.body.addLayout(field(label, edit))
        hint = QLabel(
            _(
                "Every PC sees these addresses. Don't paste a link that holds "
                "a password or a sign-in code."
            ),
            self,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(f"{font_css('caption')} color: {current_tokens().text_secondary};")
        self.body.addWidget(hint)

        self.error_label = QLabel(self)
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet(f"color: {current_tokens().status_danger};")
        self.error_label.hide()
        self.body.addWidget(self.error_label)

        for button in (QDialogButtonBox.StandardButton.Save, QDialogButtonBox.StandardButton.Cancel):
            self.buttons.addButton(button)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText(_("Save"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(_("Cancel"))
        apply_dialog_button_roles(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

    def links(self) -> dict[str, str]:
        return {
            site: client_sites.normalize_url(field.text())
            for site, field in self.fields.items()
        }

    def accept(self) -> None:
        for site, label in self._sites:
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
        self._shops: dict[str, dict] = {}  # address -> shop
        self._site = client_sites.SITES[0][0]
        self._released = False
        self.order_panel: QWidget | None = None  # gui/order_desk.py adds it
        self.exports = None  # gui/downloaded_exports.py, set by ui_manager
        self.downloaded: list = []  # downloads.Export, the strip's files

        self.setWindowTitle(_("Client sites — {client}", client=self.client_name))
        self.setMinimumSize(900, 600)
        self._build()
        self.profile.downloadRequested.connect(self._on_download)

        self._settings = QSettings("ShopifyFulfillmentTool", "FulfillmentApp")
        if not restore_window_geometry(self, self._settings, _GEOMETRY_KEY):
            self.resize(1200, 800)
        self._list_sites()
        self.show_site(self.switch.entries[0][0])
        # Typing goes to the page, not to the first button of the bar.
        self.stack.currentWidget().setFocus()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.bar = QHBoxLayout()
        self.bar.setContentsMargins(12, 8, 12, 8)
        self.bar.setSpacing(8)
        nav = QHBoxLayout()
        nav.setSpacing(2)
        self.back_button = self._nav("arrow-left", _("Back"), lambda: self._act("back"))
        self.forward_button = self._nav(
            "arrow-right", _("Forward"), lambda: self._act("forward")
        )
        self.reload_button = self._nav("refresh-cw", _("Reload"), self.reload)
        for button in (self.back_button, self.forward_button, self.reload_button):
            nav.addWidget(button)
        self.bar.addLayout(nav)

        self.switch = SiteSwitch(self)
        self.switch.chosen.connect(self.show_site)
        self.bar.addWidget(self.switch)
        # Read only: it says where you are, so a sign-in form can be trusted.
        self.address = AddressBox(self)
        self.bar.addWidget(self.address, 1)

        self.external_button = QPushButton(_("Normal browser"), self)
        self.external_button.setAutoDefault(False)
        self.external_button.setToolTip(_("Open in normal browser"))
        self.external_button.setAccessibleName(_("Open in normal browser"))
        self.external_button.clicked.connect(lambda _c=False: self.open_externally())
        on_theme_changed(
            self.external_button,
            lambda _t: self.external_button.setIcon(icon("external-link")),
        )
        self.bar.addWidget(self.external_button)

        self.menu = OverflowMenu(self)
        self.menu.setMinimumWidth(180)
        self.addresses_action = self.menu.add_item(_("Addresses…"), self.edit_addresses)
        self.sign_out_action = self.menu.add_item(_("Sign out…"), self.sign_out)
        self.more_button = icon_button("ellipsis", _("More"), self)
        self.more_button.clicked.connect(
            lambda _c=False: self.menu.popup(
                self.more_button.mapToGlobal(
                    self.more_button.rect().bottomRight()
                    - QPoint(self.menu.sizeHint().width(), 0)
                )
            )
        )
        self.bar.addWidget(self.more_button)

        # There only while the order panel is folded away.
        self.panel_button = icon_button("panel-right-open", _("Show the order"), self)
        self.panel_button.clicked.connect(
            lambda _c=False: self.order_panel.set_folded(False)
        )
        self.panel_button.hide()
        self.bar.addWidget(self.panel_button)
        layout.addLayout(self.bar)

        self.status = MessageStrip(self)
        layout.addWidget(self.status)
        self.download_strip = DownloadStrip(self)
        self.download_strip.acted.connect(self._use_downloads)
        self.download_strip.compared.connect(self._compare_downloads)
        self.download_strip.removed.connect(self._leave_out)
        self.download_strip.closed.connect(self.drop_downloads)
        layout.addWidget(self.download_strip)

        self.stack = QStackedWidget(self)
        self.empty_page = QWidget(self)
        empty = QVBoxLayout(self.empty_page)
        empty.setSpacing(12)
        empty.addStretch(1)
        self.empty_label = QLabel(self.empty_page)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setWordWrap(True)
        empty.addWidget(self.empty_label)
        self.add_address_button = QPushButton(_("Add address"), self.empty_page)
        self.add_address_button.setAutoDefault(False)
        self.add_address_button.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        set_button_role(self.add_address_button, "primary")
        self.add_address_button.clicked.connect(lambda _c=False: self.edit_addresses())
        empty.addWidget(self.add_address_button, 0, Qt.AlignmentFlag.AlignHCenter)
        empty.addStretch(1)
        self.stack.addWidget(self.empty_page)
        self.body = QHBoxLayout()
        self.body.setSpacing(0)
        self.body.addWidget(self.stack, 1)
        layout.addLayout(self.body, 1)

    def _nav(self, glyph: str, tip: str, slot) -> QPushButton:
        button = icon_button(glyph, tip, self)
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def _list_sites(self) -> None:
        """The switch: each saved shop by name, then PostOne and DPD; plain
        Shopify while no shop is saved."""
        saved = shops.saved_shops(self.config)
        self._shops = {shop["address"]: shop for shop in saved}
        fixed = [s for s in client_sites.SITES if not (saved and s[0] == "shopify")]
        self.switch.set_entries(
            [(address, shop["name"]) for address, shop in self._shops.items()] + fixed
        )
        self.switch.set_current(self._site)

    def refresh_sites(self) -> None:
        """The shops were saved, here or on another PC: list them again."""
        fresh = self.profile_manager.load_client_config(self.client_id)
        if self._released or not fresh:
            return
        # Only the shops: a changed address is handled by the Addresses dialog.
        self.config = {**self.config, shops.CONFIG_KEY: fresh.get(shops.CONFIG_KEY)}
        before = set(self._shops)
        self._list_sites()
        self._fit_bar()
        gone = before - set(self._shops)  # removed, or given a new address
        for key in gone & set(self._views):
            self._destroy_view(self._views.pop(key))
        # Plain Shopify leaves the switch with the first shop: move off its
        # empty page, but never off a page someone may be signing in on.
        if self._site in gone or (
            self._site == "shopify" and self._shops and self.current_view() is None
        ):
            self.show_site(self.switch.entries[0][0])

    def _home(self, site: str) -> str | None:
        """Where `site` of the switch starts."""
        shop = self._shops.get(site)
        if shop is None:
            return client_sites.site_url(self.config, site)
        if shop["type"] == "shopify":
            return shop["address"]
        return shops.orders_urls(shop)[0]

    def _name(self, site: str) -> str:
        return dict(self.switch.entries).get(site, site)

    def _set_address(self, url: str) -> None:
        self.address.set_url(url)
        self.status.set_note(
            _(
                "Proton Pass passkeys don't work in this window. Sign in with your "
                "password. Sign-ins stay on this PC."
            )
            if url and shops.is_sign_in_url(url)
            else ""
        )

    def _enable(self, on: bool) -> None:
        for button in (
            self.back_button,
            self.forward_button,
            self.reload_button,
            self.external_button,
        ):
            button.setEnabled(on)

    def _fit_bar(self) -> None:
        width = self.width()
        self.external_button.setText(
            "" if width < _NARROW_PX else _("Normal browser")
        )
        others = [self.back_button] * 3 + [self.external_button, self.more_button]
        if not self.panel_button.isHidden():
            others.append(self.panel_button)
        taken = sum(w.sizeHint().width() for w in others)
        taken += 6 * self.bar.spacing() + 24  # the bar's gaps and side margins
        self.switch.fit(
            max(120, min(int(width * _SWITCH_SHARE), width - taken - _ADDRESS_PX))
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_bar()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._fit_bar()  # fonts are only final once shown

    def current_view(self) -> QWebEngineView | None:
        return self._views.get(self._site)

    def set_side_panel(self, panel: QWidget) -> None:
        """The order panel, on the right of the page."""
        self.order_panel = panel
        self.body.addWidget(panel)
        panel.foldedChanged.connect(lambda _folded: self._offer_panel())
        panel.installEventFilter(self)
        self._offer_panel()

    def _offer_panel(self) -> None:
        panel = self.order_panel
        self.panel_button.setVisible(panel.folded and not panel.isHidden())
        self._fit_bar()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.order_panel and event.type() in (
            QEvent.Type.ShowToParent,
            QEvent.Type.HideToParent,
        ):
            self._offer_panel()
        return super().eventFilter(watched, event)

    def show_address(self, url: str) -> None:
        """A shop's admin page, to sign in to it (ADR 0026)."""
        if client_sites.is_valid_url(url):
            # Mark the shop when only one signs in there.
            at = [a for a, shop in self._shops.items() if admin_address(shop) == url]
            self.open_url(at[0] if len(at) == 1 else url, url)

    def open_url(self, key: str, url: str) -> None:
        """`url` in the view called `key`: a site's own, or one kept for it."""
        if self._released or not client_sites.is_valid_url(url):
            return
        self._site = key
        self.switch.set_current(key)
        self.status.clear()
        view = self._views.get(key)
        if view is None:
            view = self._make_view(key, url)
        else:
            view.setProperty("recovered", False)
            view.load(QUrl(url))  # afresh, not wherever it was left
        self.stack.setCurrentWidget(view)
        self._set_address(url)
        self._enable(True)

    def show_site(self, site: str) -> None:
        self._site = site
        self.switch.set_current(site)
        self.status.clear()
        view = self._views.get(site)
        url = self._home(site)
        if view is None and url:
            view = self._make_view(site, url)
        if view is None:
            self.empty_label.setText(
                _("No address for {site} yet.", site=self._name(site))
            )
            self.stack.setCurrentWidget(self.empty_page)
            self._set_address("")
        else:
            self.stack.setCurrentWidget(view)
            self._set_address(view.url().toString() or url or "")
        self._enable(view is not None)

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
            self._set_address(url.toString())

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
            view = self._views.get(site)
            if view is not None and shops.is_sign_in_url(view.url().toString()):
                logger.info("Client sites: %s shows a sign-in page", self._key)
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
                self._home(self._site)
                if self._site in dict(self.switch.entries)
                else self._site
            )
            url = QUrl(fallback or "")
        if url.scheme() in ("http", "https") and not QDesktopServices.openUrl(url):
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
            saved = _("Saved to {path}", path=str(path))
            self.status.setText(saved)
            if self.exports is not None:
                self.exports.read(path, lambda found, m=saved: self._offer(found, m))
        else:
            self.status.setText(_("The download didn't finish."))

    def set_exports(self, exports) -> None:
        self.exports = exports

    def _offer(self, found: list, saved: str) -> None:
        """An orders export came down: put it on the strip."""
        if self._released or not shiboken6.isValid(self) or not found:
            return
        have = {export.digest for export in self.downloaded}
        for export in found:
            if export.digest not in have:
                have.add(export.digest)
                self.downloaded.append(export)
        if self.status.text() == saved:
            self.status.clear()  # the strip says it now
        self.refresh_downloads()

    def refresh_downloads(self) -> None:
        if self._released or self.exports is None:
            return
        files = [(e.digest, e.name, e.orders) for e in self.downloaded]
        action = self.exports.action_label(len(files)) if files else ""
        reason = self.exports.blocked() if files else ""
        warning = self.exports.skipped_text(self.downloaded)
        self.download_strip.show_files(files, action, reason or warning, bool(reason))

    def _use_downloads(self) -> None:
        if self.exports is None or self.exports.blocked():
            self.refresh_downloads()
            return
        taken = [e.digest for e in self.downloaded]

        def used() -> None:
            self.downloaded = [e for e in self.downloaded if e.digest not in taken]
            if not self._released:
                self.refresh_downloads()
                # An owned window stays over its owner: out of Setup's way.
                self.hide()

        skipped = sum({e.source: e.skipped for e in self.downloaded}.values())
        self.exports.start([str(e.path) for e in self.downloaded], used, skipped)

    def _compare_downloads(self) -> None:
        if self.exports is None or not self.downloaded:
            return
        paths = list(dict.fromkeys(str(e.path) for e in self.downloaded))
        self.hide()  # an owned window stays over its owner
        self.exports.mw.compare_with_shop(self.client_id, paths)

    def _leave_out(self, digest: str) -> None:
        self.downloaded = [e for e in self.downloaded if e.digest != digest]
        self.refresh_downloads()

    def drop_downloads(self) -> None:
        self.downloaded = []
        self.refresh_downloads()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.refresh_downloads()

    def edit_addresses(self) -> None:
        # Read again: another PC may have saved since this window opened.
        fresh = self.profile_manager.load_client_config(self.client_id) or self.config
        sites = tuple(
            s for s in client_sites.SITES if not (self._shops and s[0] == "shopify")
        )
        dialog = AddressDialog(
            self, self.client_name, client_sites.saved_links(fresh), sites
        )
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
        self._list_sites()
        self._fit_bar()
        for site, url in old.items():
            if client_sites.site_url(self.config, site) != url:
                self._destroy_view(self._views.pop(site))
        self._show_again()

    def _show_again(self) -> None:
        if self._site in dict(self.switch.entries):
            self.show_site(self._site)
        elif client_sites.is_valid_url(self._site):
            self.show_address(self._site)
        else:  # gone from the switch: a shop or plain Shopify, since replaced
            self.show_site(self.switch.entries[0][0])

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
        self.drop_downloads()  # the files stay in Downloads
        save_window_geometry(self, self._settings, _GEOMETRY_KEY)
        super().closeEvent(event)
