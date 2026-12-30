"""The Today screen: every client's open sessions and the next step for each.

A widget that hosts one web view. It reads a few clients at once off the
GUI thread. Its one write is a row's Close button (and that Undo); Browse stays
the one place that syncs statuses.

The reading thread is a plain daemon thread, so closing the app never waits
for a slow share.
"""

import logging
import os
import threading
import time
from datetime import datetime

from PySide6.QtCore import QObject, Signal
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QVBoxLayout, QWidget

from gui.components import show_error
from gui.parallel import in_order
from gui.session_browser_widget import _STATUS_KEYS, _read_tracking
from gui.shop_counts import ShopCounts
from gui.today_bridge import mount_today_page
from gui.today_state import CLOSABLE, action_for, row_key, today_state
from gui.web_page import is_current_page
from shared.i18n import _
from shopify_tool.session_lifecycle import display_status

logger = logging.getLogger(__name__)

# Showing the page again reads again only after this long. F5 and Refresh always do.
REFRESH_AFTER_S = 30


class _Reads(QObject):
    """What a reading thread reports. `run` is the run it belongs to."""

    listed = Signal(int, str, object)  # run, server path, [client ids]
    client = Signal(int, str, str, str, object)  # run, client id, name, colour, sessions or None
    done = Signal(int, bool)  # run, the server was lost


# Clients read at once. The cards still fill in the clients' order.
CLIENTS_AT_ONCE = 4


def _stamp_tracking(sessions) -> None:
    """When tracking was added: shipments.csv writes don't touch session_info.json."""
    for entry in sessions:
        if entry.get("tracked_orders"):
            try:
                changed = os.stat(os.path.join(entry["session_path"], "shipments.csv")).st_mtime
            except OSError:
                continue
            entry["tracked_at"] = datetime.fromtimestamp(changed).astimezone().isoformat()


def _reachable(base) -> bool:
    try:
        return (base / "Clients").is_dir()
    except OSError:
        return False


def _list_sessions(session_manager, client_id: str) -> list[dict]:
    """list_client_sessions, but raising where it would answer [] to a failed read."""
    sessions = session_manager.list_client_sessions(client_id)
    if not sessions:
        try:
            os.stat(session_manager.sessions_root / f"CLIENT_{client_id}")
        except FileNotFoundError:
            pass  # no session was ever made for this client
    return sessions


def read_all(profile_manager, session_manager, reads, run: int, stop: threading.Event) -> None:
    """Read every client's sessions, one signal per client. Runs off the GUI thread."""
    started = time.perf_counter()
    lost = False
    count = 0
    try:
        base = profile_manager.base_path
        # Not list_clients(): it answers [] when the share can't be read.
        # scandir, so a share that drops raises instead of reading as "not a folder".
        try:
            with os.scandir(base / "Clients") as entries:
                client_ids = sorted(
                    d.name[len("CLIENT_"):]
                    for d in entries
                    if d.name.startswith("CLIENT_") and d.is_dir()
                )
        except OSError:
            logger.warning("Today: the client list couldn't be read", exc_info=True)
            lost = True
            return
        if not _reachable(base):
            lost = True
            return
        reads.listed.emit(run, str(base), client_ids)

        def read(client_id: str) -> tuple:
            name, colour = client_id, ""
            try:
                config = profile_manager.load_client_config(client_id) or {}
                name = config.get("client_name") or client_id
                ui = config.get("ui_settings")
                colour = str(ui.get("custom_color") or "") if isinstance(ui, dict) else ""
                sessions = _list_sessions(session_manager, client_id)
                _read_tracking(sessions, stop=stop.is_set)
                _stamp_tracking(sessions)
            except Exception:
                logger.warning("Today: CLIENT_%s couldn't be read", client_id, exc_info=True)
                sessions = None
            # A share that dropped reads as an empty client: check before believing it.
            return client_id, name, colour, sessions, _reachable(base)

        for client_id, name, colour, sessions, reachable in in_order(read, client_ids, CLIENTS_AT_ONCE, stop.is_set):
            if not reachable:
                lost = True
                return
            reads.client.emit(run, client_id, name, colour, sessions)
            count += 1
    except Exception:
        logger.exception("Today: reading the sessions failed")
        lost = True
    finally:
        logger.info(
            "Today: read %s clients in %s ms%s",
            count,
            round((time.perf_counter() - started) * 1000),
            " (server lost)" if lost else "",
        )
        if not stop.is_set():
            reads.done.emit(run, lost)


class TodayPage(QWidget):
    """Signals: what the operator asked for, and how many sessions need them."""

    openRequested = Signal(str, str, str)  # client id, session path, action
    newSessionRequested = Signal(str)  # client id
    browseRequested = Signal(str)  # client id
    needChanged = Signal(int)
    shopSignInRequested = Signal(str, str)  # client id, the shop's address
    serverLost = Signal()
    statusChanged = Signal()  # Browse has to read again

    # Class variable for testing - set to False to read in line, with no thread.
    USE_ASYNC = True

    def __init__(self, profile_manager, session_manager, parent=None):
        super().__init__(parent)
        self.profile_manager = profile_manager
        self.session_manager = session_manager
        self._clients: dict = {}  # client id -> sessions, or None when unreadable
        self._names: dict = {}
        self._colours: dict = {}
        self._base = None  # the server the rows came from
        self._updated: datetime | None = None
        self._lost = False
        self._connected = True
        self._run = 0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._started_at: float | None = None
        self._reading: tuple[int, int] | None = None
        self._undo: tuple[str, str, dict] | None = None  # client id, path, fields
        self._reads = _Reads()
        self._reads.listed.connect(self._on_listed)
        self._reads.client.connect(self._on_client)
        self._reads.done.connect(self._on_done)
        self.shop_counts = ShopCounts(profile_manager, self)
        self.shop_counts.USE_ASYNC = self.USE_ASYNC
        self.shop_counts.changed.connect(self._push)
        self.shop_counts.nothing_due.connect(
            lambda: self.bridge.raise_toast(_("The numbers are only a few minutes old."))
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.view = QWebEngineView(self)
        self.bridge = mount_today_page(self.view)
        layout.addWidget(self.view, 1)
        self.bridge.refreshRequested.connect(self.refresh)
        self.bridge.newSessionRequested.connect(
            lambda client_id: self._of_client(client_id, self.newSessionRequested))
        self.bridge.browseRequested.connect(
            lambda client_id: self._of_client(client_id, self.browseRequested))
        self.bridge.actionRequested.connect(self._act)
        self.bridge.shopsReadRequested.connect(self._read_shops)
        self.bridge.shopSignInRequested.connect(self._sign_in_shop)
        self.bridge.closeRequested.connect(self._close_session)
        self.bridge.undoRequested.connect(self._undo_close)
        self._push()

    def has_rows(self) -> bool:
        return bool(self._clients)

    def _push(self) -> None:
        state = today_state(
            clients=self._clients,
            names=self._names,
            colours=self._colours,
            now=datetime.now().astimezone(),
            reading=self._reading,
            updated=self._updated,
            lost=self._lost or not self._connected,
        )
        state["shops"] = self.shop_counts.view(datetime.now().astimezone())
        self.bridge.set_state(state)
        self.needChanged.emit(state["need"])

    def set_connected(self, connected: bool) -> None:
        was, self._connected = self._connected, connected
        if connected and not was:
            self._lost = False
            self._started_at = None
        if not connected:
            self.shop_counts.stop()
        self._push()
        if connected and not was and is_current_page(self):
            self.refresh()

    def page_shown(self) -> None:
        if self._started_at is None or time.monotonic() - self._started_at >= REFRESH_AFTER_S:
            self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        if is_current_page(self):
            self.page_shown()

    def refresh(self) -> None:
        """Read every client again. One run at a time; the old rows stay meanwhile."""
        if not self._connected:
            return
        self.shop_counts.reload()
        base = str(self.profile_manager.base_path)
        if base == self._base and self._thread is not None and self._thread.is_alive():
            return
        if base != self._base:
            self._stop.set()  # a read of the old server has nothing left to say
            # Another server: none of these rows belong to it.
            self._base, self._clients, self._updated = base, {}, None
            self._names, self._colours = {}, {}
        self._run += 1
        self._started_at = time.monotonic()
        self._reading = (0, len(self._clients))
        self._stop = threading.Event()
        args = (self.profile_manager, self.session_manager, self._reads, self._run, self._stop)
        self._push()
        if not self.USE_ASYNC:
            read_all(*args)
            return
        self._thread = threading.Thread(target=read_all, args=args, daemon=True, name="today-read")
        self._thread.start()

    def _on_listed(self, run: int, _base: str, client_ids: list) -> None:
        if run != self._run:
            return
        self._lost = False
        # A client archived or deleted since the last run leaves with its rows.
        self._clients = {c: s for c, s in self._clients.items() if c in client_ids}
        self._reading = (0, len(client_ids))
        self._push()

    def _on_client(self, run: int, client_id: str, name: str, colour: str, sessions) -> None:
        if run != self._run:
            return
        self._clients[client_id] = sessions
        self._names[client_id] = name
        self._colours[client_id] = colour
        if self._reading:
            self._reading = (self._reading[0] + 1, self._reading[1])
        self._push()

    def _on_done(self, run: int, lost: bool) -> None:
        if run != self._run:
            return
        self._reading = None
        self._lost = lost
        if lost:
            self._started_at = None  # the next show tries again
        else:
            self._updated = datetime.now().astimezone()
        self._push()
        if lost:
            self.serverLost.emit()

    def _of_client(self, client_id: str, signal) -> None:
        """Pass on a press for a client the page is showing."""
        if client_id in self._clients and not self._lost and self._connected:
            signal.emit(client_id)

    def _entry(self, key: str):
        """(client id, entry) for a row's key, or None when it can't be acted on."""
        if self._lost or not self._connected:
            return None
        for client_id, sessions in self._clients.items():
            for entry in sessions or []:
                if row_key(client_id, entry.get("session_name", "")) == key:
                    return (client_id, entry) if entry.get("session_path") else None
        return None

    def _act(self, key: str) -> None:
        found = self._entry(key)
        if found is None:
            return
        client_id, entry = found
        action = action_for(entry, datetime.now().astimezone())
        if action:
            self.openRequested.emit(client_id, entry["session_path"], action)

    def _refused_in_test(self) -> bool:
        if self.session_manager.read_only is not True:
            return False
        self.bridge.raise_toast(_("That is off in a test. Close the test first."))
        return True

    def _close_session(self, key: str) -> None:
        """Set a row's session to Closed, as Browse's Status menu does."""
        found = self._entry(key)
        if found is None or self._refused_in_test():
            return
        client_id, entry = found
        path = entry["session_path"]
        # A second press that waited behind a slow write: the row is done.
        if display_status(entry, datetime.now().astimezone()) not in CLOSABLE:
            return
        try:
            # The row is as old as the last read: another PC may have started
            # packing it, or closed it, since.
            stored = self.session_manager.get_session_info(path)
            if not stored:
                raise OSError(f"session_info.json couldn't be read: {path}")
            current = {**stored, "session_path": path}
            _read_tracking([current])
            if display_status(current, datetime.now().astimezone()) not in CLOSABLE:
                self.bridge.raise_toast(
                    _("{session} changed on another PC, so it was not closed.", session=entry["session_name"])
                )
                self._read_again()
                return
            self.session_manager.update_session_status(path, "completed", manual=True)
        except Exception:
            logger.exception("Today: couldn't close %s", path)
            show_error(self, _("The status wasn't updated"), _("Details are in Logs."))
            return
        self._undo = (client_id, path, {k: stored.get(k) for k in _STATUS_KEYS})
        self._set_fields(
            client_id,
            path,
            {"status": "completed", "status_manually_set": True, "status_updated_at": datetime.now().astimezone().isoformat()},
        )
        self.bridge.raise_toast(
            _("Set {what} to {status}", what=entry["session_name"], status=_("Closed")), True
        )

    def _undo_close(self) -> None:
        if self._undo is None or self._refused_in_test():
            return
        (client_id, path, fields), self._undo = self._undo, None
        try:
            self.session_manager.restore_session_fields(path, fields)
        except Exception:
            logger.exception("Today: couldn't restore %s", path)
            show_error(self, _("The change wasn't undone"), _("Details are in Logs."))
            return
        self._set_fields(client_id, path, fields)

    def _set_fields(self, client_id: str, path: str, fields: dict) -> None:
        """Show a status just written, without waiting for the next read."""
        for entry in self._clients.get(client_id) or []:
            if entry.get("session_path") == path:
                for name, value in fields.items():
                    if value is None:
                        entry.pop(name, None)
                    else:
                        entry[name] = value
        self._push()
        self.statusChanged.emit()
        # A read already under way may hold what was there before the write.
        # _reading, not the thread: a finished thread's signals may still be queued.
        if self._reading is not None:
            self._read_again()

    def _read_again(self) -> None:
        self._stop.set()
        self._thread = None
        self.refresh()

    def _read_shops(self) -> None:
        if not self._lost and self._connected:
            self.shop_counts.read_now()

    def _sign_in_shop(self, key: str) -> None:
        found = self.shop_counts.address_of(key)
        if found and not self._lost and self._connected:
            self.shopSignInRequested.emit(*found)

    def stop(self) -> None:
        """The app is closing: tell a running read to stop, and don't wait."""
        self._stop.set()
        self.shop_counts.stop()

    def closeEvent(self, event):
        self.stop()
        super().closeEvent(event)
