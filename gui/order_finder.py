"""Find an order in any session (Ctrl+K): the reading and the box.

OrderFinder reads off the GUI thread and only reads the server. It is created
when the box is first opened, so nothing is read before that. FindOrderDialog
shows what it holds and reports the hit the operator picks.

The reading threads are daemon threads, so closing the app never waits for a
slow share.
"""

import logging
import os
import threading
import time
from datetime import datetime

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from gui.theme_manager import font_css, get_theme_manager
from gui.today_page import _list_sessions, _reachable
from shared.i18n import _
from shopify_tool import fulfillment_history
from shopify_tool.order_finder import (
    FAILED,
    UNCHANGED,
    Hit,
    OrderIndex,
    Session,
    read_ready,
    read_session,
    read_tracking,
    state_of,
)
from shopify_tool.utils import get_persistent_data_path

logger = logging.getLogger(__name__)

# Opening the box again reads the server again only after this long.
RESCAN_AFTER_S = 30


class _Reads(QObject):
    """What the reading threads report."""

    listed = Signal(object, object)  # [Session], {client id}
    total = Signal(int)
    read = Signal(object, object)  # Session, read_session's answer
    done = Signal(bool)  # the server was lost
    skipped = Signal()  # a client or a session that couldn't be read
    ready = Signal(str, object)  # client id, read_ready's answer
    tracking = Signal(str, object)  # session path, read_tracking's answer
    details_done = Signal()


def scan(profile_manager, session_manager, stamps: dict, reads, stop: threading.Event) -> None:
    """List every client's sessions, then read the new and changed ones, newest first."""
    started = time.perf_counter()
    lost = False
    count = 0
    try:
        base = profile_manager.base_path
        try:
            with os.scandir(base / "Clients") as entries:
                client_ids = sorted(
                    d.name[len("CLIENT_"):]
                    for d in entries
                    if d.name.startswith("CLIENT_") and d.is_dir()
                )
        except OSError:
            logger.warning("Find an order: the client list couldn't be read", exc_info=True)
            lost = True
            return
        everything = []
        for client_id in client_ids:
            if stop.is_set():
                return
            try:
                config = profile_manager.load_client_config(client_id) or {}
                name = config.get("client_name") or client_id
                listed = _list_sessions(session_manager, client_id)
            except Exception:
                logger.warning("Find an order: CLIENT_%s couldn't be listed", client_id, exc_info=True)
                reads.skipped.emit()
                continue
            # A share that dropped reads as an empty client: check before believing it.
            if not _reachable(base):
                lost = True
                return
            sessions = [
                Session(
                    client_id,
                    name,
                    str(info["session_name"]),
                    info["session_path"],
                    str(info.get("created_at") or ""),
                )
                for info in listed
            ]
            everything += sessions
            reads.listed.emit(sessions, {client_id})
        everything.sort(key=lambda s: (s.created_at, s.name), reverse=True)
        reads.total.emit(len(everything))
        for session in everything:
            if stop.is_set():
                return
            found = read_session(session, stamps.get(session.key))
            # A share that dropped mid-read looks like no analysis, or a bad file.
            if (found is None or found is FAILED) and not _reachable(base):
                lost = True
                return
            reads.read.emit(session, found)
            count += 1
    except Exception:
        logger.exception("Find an order: reading the sessions failed")
        lost = True
    finally:
        logger.info(
            "Find an order: searched %s sessions in %s ms%s",
            count,
            round((time.perf_counter() - started) * 1000),
            " (server lost)" if lost else "",
        )
        if not stop.is_set():
            reads.done.emit(lost)


def read_details(profile_manager, clients: list, paths: list, reads, stop: threading.Event) -> None:
    """Ready/Blocked and tracking, for the sessions of the hits shown only."""
    try:
        for client_id in clients:
            if stop.is_set():
                return
            try:
                ready = read_ready(fulfillment_history.history_path(profile_manager, client_id))
            except Exception:
                logger.warning("Find an order: no history for CLIENT_%s", client_id, exc_info=True)
                ready = None
            reads.ready.emit(client_id, ready)
        for path in paths:
            if stop.is_set():
                return
            reads.tracking.emit(path, read_tracking(path))
    finally:
        if not stop.is_set():
            reads.details_done.emit()


class OrderFinder(QObject):
    """The index for one server, and what has been read about the hits."""

    changed = Signal()

    # Class variable for testing - set to False to read in line, with no thread.
    USE_ASYNC = True

    def __init__(self, profile_manager, session_manager, parent=None):
        super().__init__(parent)
        self.profile_manager = profile_manager
        self.session_manager = session_manager
        self.base_path = str(profile_manager.base_path)
        self.index = OrderIndex(get_persistent_data_path("order_finder"), self.base_path)
        self.scanning = False
        self.lost = False
        self.searched = 0
        self.skipped = 0  # clients and sessions that couldn't be read
        self.total: int | None = None
        self._finished_at: float | None = None
        self._ready: dict = {}  # client id -> read_ready
        self._tracking: dict = {}  # session path -> read_tracking
        self._details_busy = False
        self._wanted: list = []
        self._stop = threading.Event()
        self._reads = _Reads()
        self._reads.listed.connect(self._on_listed)
        self._reads.total.connect(self._on_total)
        self._reads.read.connect(self._on_read)
        self._reads.done.connect(self._on_done)
        self._reads.skipped.connect(self._on_skipped)
        self._reads.ready.connect(self._on_ready)
        self._reads.tracking.connect(self._on_tracking)
        self._reads.details_done.connect(self._on_details_done)

    def _run(self, target, *args) -> None:
        if self.USE_ASYNC:
            threading.Thread(target=target, args=args, daemon=True).start()
        else:
            target(*args)

    def stop(self) -> None:
        self._stop.set()

    def expire(self) -> None:
        """A run just wrote a session: the next opening reads again."""
        self._finished_at = None

    def _on_skipped(self) -> None:
        self.skipped += 1

    def refresh(self) -> None:
        """Look for new and changed sessions, unless that just happened."""
        if self.scanning:
            return
        if self._finished_at is not None and time.monotonic() - self._finished_at < RESCAN_AFTER_S:
            return
        self.scanning, self.lost, self.searched, self.total = True, False, 0, None
        self.skipped = 0
        # Ready and tracking change with no new analysis: read them again.
        self._ready.clear()
        self._tracking.clear()
        self.changed.emit()
        self._run(
            scan, self.profile_manager, self.session_manager, self.index.stamps(), self._reads, self._stop
        )

    def _on_listed(self, sessions, client_ids) -> None:
        self.index.listed(sessions, client_ids)
        self.changed.emit()

    def _on_total(self, total: int) -> None:
        self.total = total
        self.changed.emit()

    def _on_read(self, session, found) -> None:
        if found is FAILED:
            self.skipped += 1
        elif found is not UNCHANGED:
            self.index.put(session, found)
        self.searched += 1
        # Redrawing for every unchanged session would flicker on a long list.
        if found is not UNCHANGED or self.searched % 10 == 0 or self.searched == self.total:
            self.changed.emit()

    def _on_done(self, lost: bool) -> None:
        self.scanning = False
        self.lost = lost
        self._finished_at = None if lost else time.monotonic()
        self.index.save()
        self.changed.emit()

    def details(self, hit: Hit) -> tuple:
        """(True Ready / False Blocked / None unknown, tracking or "")."""
        session = hit.session
        ready = state_of(self._ready.get(session.client_id), session.name, hit.order, hit.blocked)
        tracking = self._tracking.get(session.path, {}).get(hit.order.strip().lstrip("#"), "")
        return ready, tracking

    def want_details(self, hits: list) -> None:
        self._wanted = hits
        if self._details_busy:
            return
        clients = list(dict.fromkeys(
            h.session.client_id for h in hits if h.session.client_id not in self._ready
        ))
        paths = list(dict.fromkeys(
            h.session.path for h in hits if h.session.path not in self._tracking
        ))
        if not clients and not paths:
            return
        self._details_busy = True
        self._run(read_details, self.profile_manager, clients, paths, self._reads, self._stop)

    def _on_ready(self, client_id: str, ready) -> None:
        self._ready[client_id] = ready

    def _on_tracking(self, path: str, tracking) -> None:
        self._tracking[path] = tracking

    def _on_details_done(self) -> None:
        self._details_busy = False
        self.changed.emit()  # the box asks again for what it now shows


def _date(created_at: str) -> str:
    try:
        return datetime.fromisoformat(created_at).strftime("%d.%m.%Y")
    except ValueError:
        return ""


class FindOrderDialog(QDialog):
    """A box over the window: type a number, Enter or a click opens the session."""

    picked = Signal(object)  # Hit

    def __init__(self, finder: OrderFinder, current_client: str | None, parent=None):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setModal(True)
        self.setObjectName("findOrder")
        self.finder = finder
        self.current_client = current_client
        self.hits: list = []
        self._more = False
        self._moved = False  # the operator chose a row with the arrows
        self._enter_waits = False  # Enter came while sessions were still being read

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)
        self.field = QLineEdit(self)
        self.field.setPlaceholderText(_("Order number"))
        self.field.setAccessibleName(_("Find an order"))
        layout.addWidget(self.field)

        self.table = QTableWidget(0, 6, self)
        self.table.setHorizontalHeaderLabels(
            [_("Order"), _("Client"), _("Session"), _("Date"), _("Status"), _("Tracking")]
        )
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setShowGrid(False)
        self.table.setFocusPolicy(Qt.NoFocus)  # the keys stay with the field
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setStretchLastSection(True)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        layout.addWidget(self.table, 1)

        self.status = QLabel(self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        theme = get_theme_manager().get_current_theme()
        self.setStyleSheet(
            f"QDialog#findOrder {{ background-color: {theme.surface};"
            f" border: 1px solid {theme.border}; }}"
            f" QTableWidget {{ border: none; background-color: {theme.surface}; }}"
            f" QTableWidget::item {{ border: none; padding: 0px 8px; }}"
            f" QTableWidget::item:selected {{ background-color: {theme.selection_bg};"
            f" color: {theme.text}; }}"
            f" QHeaderView::section {{ background-color: {theme.surface_sunken};"
            f" color: {theme.text_secondary}; border: none; padding: 6px 8px; }}"
        )
        self.status.setStyleSheet(f"{font_css('caption')} color: {theme.text_secondary};")
        width = min(820, parent.width() - 80) if parent else 820
        self.resize(width, 420)
        if parent:
            top = parent.mapToGlobal(parent.rect().topLeft())
            self.move(top.x() + (parent.width() - width) // 2, top.y() + 90)

        self.field.textChanged.connect(self._on_text)
        self.field.installEventFilter(self)
        self.table.cellClicked.connect(lambda row, _col: self._pick(row))
        finder.changed.connect(self.redraw)
        self.redraw()
        self.field.setFocus()

    def _on_text(self, _text: str) -> None:
        self._moved = self._enter_waits = False
        self.table.setCurrentCell(-1, -1)
        self.redraw()

    def redraw(self) -> None:
        row = self.table.currentRow()
        chosen = self.hits[row] if self._moved and 0 <= row < len(self.hits) else None
        result = self.finder.index.search(self.field.text(), self.current_client)
        self.hits, self._more = result.hits, result.more
        self.finder.want_details(self.hits)
        self.table.setRowCount(len(self.hits))
        theme = get_theme_manager().get_current_theme()
        for i, hit in enumerate(self.hits):
            ready, tracking = self.finder.details(hit)
            state = "" if ready is None else (_("Ready") if ready else _("Blocked"))
            cells = (
                hit.order,
                hit.session.client_name,
                hit.session.name,
                _date(hit.session.created_at),
                state,
                tracking,
            )
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if column == 4 and ready is not None:
                    item.setForeground(QColor(theme.status_success if ready else theme.status_danger))
                self.table.setItem(i, column, item)
        if self.hits:
            self.table.selectRow(self.hits.index(chosen) if chosen in self.hits else 0)
        self.table.setVisible(bool(self.hits))
        self.status.setText(self._status_text(result.more))
        if self._enter_waits and not self.finder.scanning:
            self._enter_waits = False
            # Not after a lost server: not every session was looked at.
            if not self.finder.lost and self.hits and self._exact(0):
                self._pick(0)

    def _status_text(self, more: bool) -> str:
        finder = self.finder
        parts = []
        typed = bool(self.field.text().strip())
        if more:
            parts.append(_("Showing the first {count}: type more", count=len(self.hits)))
        elif typed and not self.hits and not finder.scanning:
            parts.append(_("No order found"))
        if self._enter_waits:
            parts.append(_("Opens when the search finishes"))
        elif self.hits and (self._moved or self._exact(max(self.table.currentRow(), 0))):
            parts.append(_("Enter opens the session at this order"))
        elif self.hits:
            parts.append(_("Click a row, or pick one with the arrow keys"))
        if finder.skipped:
            parts.append(_("Couldn't read {count} clients or sessions", count=finder.skipped))
        if finder.lost:
            parts.append(_("The server can't be reached: not every session was searched"))
        elif finder.scanning and finder.total is None:
            parts.append(_("Listing sessions…"))
        elif finder.scanning:
            parts.append(
                _("Searched {done} of {total} sessions", done=finder.searched, total=finder.total)
            )
        return " · ".join(parts)

    def _exact(self, row: int) -> bool:
        return (
            self.hits[row].order.strip().lstrip("#").casefold()
            == self.field.text().strip().lstrip("#").casefold()
        )

    def _on_enter(self) -> None:
        row = self.table.currentRow()
        chosen = self._moved and 0 <= row < len(self.hits)
        # A scanner sends Enter at once. A number that only starts like the
        # scanned one never opens by itself, and while sessions are still being
        # read the right one (this client's, the newest) may not be in yet.
        if chosen:
            self._pick(row)
        elif self.finder.scanning:
            self._enter_waits = bool(self.field.text().strip())
            self.redraw()
        elif 0 <= row < len(self.hits) and self._exact(row):
            self._pick(row)

    def _pick(self, row: int) -> None:
        if 0 <= row < len(self.hits):
            hit = self.hits[row]
            self.accept()
            self.picked.emit(hit)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.field and event.type() == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Down, Qt.Key_Up) and self.hits:
                step = 1 if key == Qt.Key_Down else -1
                row = max(0, min(len(self.hits) - 1, self.table.currentRow() + step))
                self._moved, self._enter_waits = True, False
                self.table.selectRow(row)
                self.status.setText(self._status_text(self._more))
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._on_enter()
                return True
        return super().eventFilter(obj, event)

    def done(self, result: int) -> None:
        self._enter_waits = False
        self.finder.changed.disconnect(self.redraw)
        super().done(result)
