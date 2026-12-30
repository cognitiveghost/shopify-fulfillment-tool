"""Find an order in any session (Ctrl+K): the reading and the drop-down.

OrderFinder reads off the GUI thread and only reads the server. It is created
when the search is first opened, so nothing is read before that. FindOrderPanel
is the list under the command bar's field: it shows what the finder holds and
reports the hit the operator picks.

The reading threads are daemon threads, so closing the app never waits for a
slow share.
"""

import logging
import os
import threading
import time
from datetime import datetime

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QRegion
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from gui.theme_manager import font_css, get_theme_manager
from gui.today_page import _list_sessions, _reachable
from shared.components.bar import draw_dot, path_font, role_font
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

    def tracking_read(self, hit: Hit) -> bool:
        """Whether the hit's shipments have been looked at yet."""
        return hit.session.path in self._tracking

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


def _day(created_at: str) -> str:
    """"today", "yesterday", or "12-22"."""
    try:
        moment = datetime.fromisoformat(created_at)
    except ValueError:
        return ""
    now = datetime.now(moment.tzinfo)
    days = (now.date() - moment.date()).days
    if days == 0:
        return _("today")
    if days == 1:
        return _("yesterday")
    return f"{moment:%m-%d}" if moment.year == now.year else f"{moment:%Y-%m-%d}"


class _HitDelegate(QStyledItemDelegate):
    """Two lines: the order with what was typed lit, the client over its
    session, then tracking and Ready or Blocked."""

    HEIGHT = 52

    def sizeHint(self, option, index) -> QSize:
        return QSize(100, self.HEIGHT)

    def paint(self, painter, option, index):
        theme = get_theme_manager().get_current_theme()
        hit = index.data(Qt.UserRole)
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if option.state & QStyle.State_Selected:
            tint = QColor(theme.text)
            tint.setAlphaF(0.09)
            painter.setPen(Qt.NoPen)
            painter.setBrush(tint)
            painter.drawRoundedRect(rect, 8, 8)

        def text(box: QRect, value: str, colour: str, font: QFont, align=Qt.AlignLeft) -> int:
            metrics = QFontMetrics(font)
            shown = metrics.elidedText(value, Qt.ElideRight, max(box.width(), 0))
            painter.setFont(font)
            painter.setPen(QColor(colour))
            painter.drawText(box, int(Qt.AlignVCenter | align), shown)
            return metrics.horizontalAdvance(shown)

        small = role_font(option.font, "caption")
        mono = path_font(option.font, mono=True)
        small_mono = role_font(mono, "caption")

        # The order number, the typed part in the info colour.
        order, typed = hit["order"].lstrip("#"), hit["typed"].strip().lstrip("#")
        start = order.casefold().find(typed.casefold()) if typed else -1
        x = rect.left() + 12
        pieces = [(order, False)]
        if start >= 0:
            end = start + len(typed)
            pieces = [(order[:start], False), (order[start:end], True), (order[end:], False)]
        for piece, lit in pieces:
            if piece:
                x += text(QRect(x, rect.top(), rect.left() + 112 - x, rect.height()), piece,
                          theme.status_info if lit else theme.text, mono)

        right = rect.right() - 12
        if hit["state"]:
            bold = QFont(small)
            bold.setBold(True)
            width = QFontMetrics(bold).horizontalAdvance(hit["state"]) + 20
            pill = QRect(right - width, rect.center().y() - 10, width, 22)
            tone = "success" if hit["ready"] else "danger"
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(getattr(theme, f"status_{tone}_bg")))
            painter.drawRoundedRect(QRectF(pill), 11, 11)
            text(pill, hit["state"], getattr(theme, f"status_{tone}"), bold, Qt.AlignHCenter)
            right = pill.left() - 10

        left = rect.left() + 120
        tracking = hit["tracking"] or (_("no tracking yet") if hit["no_tracking"] else "")
        if tracking:
            width = min(QFontMetrics(small).horizontalAdvance(tracking) + 2, (right - left) // 2)
            text(QRect(right - width, rect.top(), width, rect.height()), tracking,
                 theme.text_secondary, small, Qt.AlignRight)
            right -= width + 10

        half = rect.height() // 2
        if hit["colour"]:
            draw_dot(painter, hit["colour"], left, rect.top() + half // 2 + 5)
        text(QRect(left + 18, rect.top() + 6, right - left - 18, half - 4), hit["client"],
             theme.text, option.font)
        under = " · ".join(t for t in (hit["session"], hit["day"]) if t)
        text(QRect(left, rect.top() + half, right - left, half - 6), under,
             theme.text_secondary, small_mono)
        painter.restore()


class _Catcher(QWidget):
    """Under the panel, over everything but the field: a click there closes
    the search. An application-wide event filter did the same and crashed:
    it wraps every object in the app, half-built ones too."""

    clicked = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.setStyleSheet("background: transparent;")

    def cover(self, field) -> None:
        self.setGeometry(self.parentWidget().rect())
        hole = QRect(field.mapTo(self.parentWidget(), QPoint(0, 0)), field.size())
        self.setMask(QRegion(self.rect()) - QRegion(hole))

    def mousePressEvent(self, event) -> None:
        self.clicked.emit()


class FindOrderPanel(QFrame):
    """The drop-down under the search field: type a number, Enter or a click
    opens the session. The field is the command bar's; the panel is a child of
    the window, so the keys stay with the field."""

    picked = Signal(object)  # Hit
    finished = Signal()

    WIDTH = 620
    _ROWS_SHOWN = 6

    def __init__(self, finder: OrderFinder, current_client: str | None, field, window, colour_of):
        super().__init__(window)
        self.setObjectName("findOrder")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.finder = finder
        self.current_client = current_client
        self.field = field
        self._window = window
        self._colour_of = colour_of  # client id -> hex, or None
        self.hits: list = []
        self._more = False
        self._moved = False  # the operator chose a row with the arrows
        self._enter_waits = False  # Enter came while sessions were still being read
        self._closed = False
        self.catcher = _Catcher(window)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.rows = QListWidget(self)
        self.rows.setFrameShape(QFrame.NoFrame)
        self.rows.setSelectionMode(QAbstractItemView.SingleSelection)
        self.rows.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.rows.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.rows.setFocusPolicy(Qt.NoFocus)  # the keys stay with the field
        self.rows.setItemDelegate(_HitDelegate(self.rows))
        layout.addWidget(self.rows)

        foot = QHBoxLayout()
        foot.setContentsMargins(8, 0, 8, 0)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.count = QLabel(self)
        foot.addWidget(self.status, 1)
        foot.addWidget(self.count, 0, Qt.AlignRight)
        layout.addLayout(foot)

        theme = get_theme_manager().get_current_theme()
        self.setStyleSheet(
            f"QFrame#findOrder {{ background-color: {theme.surface_overlay};"
            f" border: 1px solid {theme.border_subtle}; border-radius: 12px; }}"
            f"#findOrder QWidget {{ background-color: transparent; }}"
            f"#findOrder QScrollBar:vertical {{ background: transparent; width: 6px; }}"
            f"#findOrder QScrollBar::handle:vertical {{ background: {theme.border};"
            f" border-radius: 3px; min-height: 24px; }}"
        )
        quiet = f"{font_css('caption')} color: {theme.text_secondary};"
        self.status.setStyleSheet(quiet)
        self.count.setStyleSheet(quiet)

        self.rows.itemClicked.connect(lambda item: self._pick(self.rows.row(item)))

    # --- open and close ----------------------------------------------------

    def open(self) -> None:
        self.field.textChanged.connect(self._on_text)
        self.field.installEventFilter(self)
        self._window.installEventFilter(self)
        self.catcher.clicked.connect(self.reject)
        self.catcher.show()
        self.catcher.raise_()
        QApplication.instance().focusChanged.connect(self._on_focus)
        self.finder.changed.connect(self.redraw)
        # Not ShortcutFocusReason: that selects all, and typing is what opens it.
        self.field.setFocus(Qt.OtherFocusReason)
        self.redraw()
        self.show()
        self.raise_()
        self._place()

    def reject(self) -> None:
        """Close: the field is emptied and nothing opens."""
        if self._closed:
            return
        self._closed = True
        self._enter_waits = False
        self.finder.changed.disconnect(self.redraw)
        QApplication.instance().focusChanged.disconnect(self._on_focus)
        self.catcher.hide()
        self.catcher.deleteLater()
        self._window.removeEventFilter(self)
        self.field.removeEventFilter(self)
        self.field.textChanged.disconnect(self._on_text)
        self.field.clear()
        self.hide()
        self.finished.emit()
        self.deleteLater()

    def _mine(self, widget) -> bool:
        return widget is self.field or widget is self or self.isAncestorOf(widget)

    def _on_focus(self, _old, new) -> None:
        # None is the app losing focus: it comes back to the field.
        if new is not None and not self._mine(new):
            self.reject()

    def _place(self) -> None:
        window = self._window
        width = min(self.WIDTH, window.width() - 40)
        self.setFixedWidth(width)
        self.layout().activate()
        self.resize(width, self.sizeHint().height())
        under = self.field.mapTo(window, QPoint(self.field.width() // 2, self.field.height() + 6))
        x = max(20, min(under.x() - width // 2, window.width() - width - 20))
        self.move(x, under.y())
        self.catcher.cover(self.field)

    # --- what it shows -----------------------------------------------------

    def _on_text(self, _text: str) -> None:
        self._moved = self._enter_waits = False
        self.rows.setCurrentRow(-1)
        self.redraw()

    def _row(self, hit) -> dict:
        ready, tracking = self.finder.details(hit)
        return {
            "order": hit.order,
            "typed": self.field.text(),
            "client": hit.session.client_name,
            "colour": self._colour_of(hit.session.client_id),
            "session": hit.session.name,
            "day": _day(hit.session.created_at),
            "ready": ready,
            "state": "" if ready is None else (_("Ready") if ready else _("Blocked")),
            "tracking": tracking,
            "no_tracking": not tracking and self.finder.tracking_read(hit),
        }

    def redraw(self) -> None:
        row = self.rows.currentRow()
        chosen = self.hits[row] if self._moved and 0 <= row < len(self.hits) else None
        result = self.finder.index.search(self.field.text(), self.current_client)
        self.hits, self._more = result.hits, result.more
        self.finder.want_details(self.hits)
        self.rows.clear()
        for hit in self.hits:
            data = self._row(hit)
            item = QListWidgetItem()
            item.setData(Qt.UserRole, data)
            item.setData(
                Qt.AccessibleTextRole,
                " ".join(filter(None, (data["order"], data["client"], data["session"],
                                       data["state"], data["tracking"]))),
            )
            self.rows.addItem(item)
        if self.hits:
            self.rows.setCurrentRow(self.hits.index(chosen) if chosen in self.hits else 0)
        self.rows.setVisible(bool(self.hits))
        self.rows.setFixedHeight(min(len(self.hits), self._ROWS_SHOWN) * _HitDelegate.HEIGHT + 2)
        self._show_status()
        if not self._closed:
            self._place()
        if self._enter_waits and not self.finder.scanning:
            self._enter_waits = False
            # Not after a lost server: not every session was looked at.
            if not self.finder.lost and self.hits and self._exact(0):
                self._pick(0)

    def _show_status(self) -> None:
        finder = self.finder
        self.status.setText(self._status_text(self._more))
        done = not finder.scanning and not finder.lost and finder.total is not None
        self.count.setText(_("Sessions searched: {count}", count=finder.total) if done else "")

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
        elif self.hits and (self._moved or self._exact(max(self.rows.currentRow(), 0))):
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
        row = self.rows.currentRow()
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
            self.reject()
            self.picked.emit(hit)

    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if obj is self.field and kind == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Down, Qt.Key_Up) and self.hits:
                step = 1 if key == Qt.Key_Down else -1
                row = max(0, min(len(self.hits) - 1, self.rows.currentRow() + step))
                self._moved, self._enter_waits = True, False
                self.rows.setCurrentRow(row)
                self._show_status()
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._on_enter()
                return True
            if key == Qt.Key_Escape:
                self.reject()
                return True
        # Esc is also a shortcut elsewhere: here it closes the search.
        if obj is self.field and kind == QEvent.ShortcutOverride and event.key() == Qt.Key_Escape:
            event.accept()
            return True
        if obj is self._window and kind == QEvent.Resize:
            self._place()
        return False
