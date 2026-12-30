"""The Reports screen: ready questions about every client's sessions.

A widget that hosts one web view. It lists the sessions and reads their files
off the GUI thread, only for the dates the open view needs, and keeps what it
read until a file changes. It writes nothing to the server.

The reading threads are plain daemon threads, so closing the app never waits
for a slow share.
"""

import csv
import logging
import queue
import threading
import time
from dataclasses import replace
from datetime import date, datetime

from PySide6.QtCore import QLocale, QObject, Signal
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QFileDialog, QVBoxLayout, QWidget

from gui.compare_view import CompareView
from gui.components import show_error
from gui.reports_bridge import mount_reports_page
from gui.reports_state import (
    TABS,
    Query,
    export_rows,
    needed,
    reports_state,
    session_of,
    with_sort,
)
from gui.today_page import _list_sessions, _reachable
from gui.web_page import is_current_page
from shared.i18n import _
from shopify_tool import session_reports
from shopify_tool.order_finder import Hit
from shopify_tool.order_finder import Session as FoundSession

logger = logging.getLogger(__name__)

# Showing the page again reads again only after this long. F5 always does.
REFRESH_AFTER_S = 30
# How often a running read hands over what it has. By time, not by count: a
# redraw costs more the more there is, and a quick disk would ask for hundreds.
FLUSH_S = 0.5
# Sessions read at once. A slow share costs a round trip per file, so the
# waiting overlaps; more would only crowd the share the other PCs work on.
WORKERS = 8
# A stopped run's workers can't be pulled out of a file call, so on a stuck share
# they stay. Past this many, a new run gets one.
MAX_WORKERS = 3 * WORKERS
_WORKER_NAME = "reports-read-worker"


class _Reads(QObject):
    """What the reading threads report. `run` is the run it belongs to."""

    listed = Signal(int, int, int, str, str, object)  # run, n, of, client id, name, sessions or None
    list_done = Signal(int, bool)  # run, the server was lost
    read = Signal(int, object)  # run, {path: (stamp, Details)}
    read_done = Signal(int, bool)


def list_all(profile_manager, session_manager, reads, run: int, stop: threading.Event) -> None:
    """Every client's session list, one signal per client. Runs off the GUI thread."""
    started = time.perf_counter()
    lost = True
    try:
        base = profile_manager.base_path
        client_ids = sorted(
            d.name[len("CLIENT_"):]
            for d in (base / "Clients").iterdir()
            if d.name.startswith("CLIENT_") and d.is_dir()
        )
        for number, client_id in enumerate(client_ids, start=1):
            if stop.is_set():
                return
            name = client_id
            try:
                config = profile_manager.load_client_config(client_id) or {}
                name = config.get("client_name") or client_id
                sessions = _list_sessions(session_manager, client_id)
            except Exception:
                logger.warning("Reports: CLIENT_%s couldn't be read", client_id, exc_info=True)
                sessions = None
            # A share that dropped reads as an empty client: check before believing it.
            if not _reachable(base):
                return
            reads.listed.emit(run, number, len(client_ids), client_id, name, sessions)
        lost = not _reachable(base)
    except Exception:
        logger.warning("Reports: the sessions couldn't be listed", exc_info=True)
    finally:
        logger.info("Reports: listed the sessions in %s ms", round((time.perf_counter() - started) * 1000))
        if not stop.is_set():
            reads.list_done.emit(run, lost)


def _read_one(path: str, have: tuple | None) -> tuple[tuple, bool]:
    """((stamp, Details), whether the files had to be read)."""
    stamp = session_reports.stamp(path)
    if have is not None and have[0] == stamp and not have[1].failed:
        return have, False
    return (stamp, session_reports.read_details(path)), True


def _read_worker(todo: queue.SimpleQueue, done: queue.SimpleQueue, known: dict, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            path = todo.get_nowait()
        except queue.Empty:
            return
        try:
            done.put((path, _read_one(path, known.get(path))))
        except Exception as error:
            done.put((path, error))


def read_sessions(base, wanted: list, known: dict, reads, run: int, stop: threading.Event) -> None:
    """Read the sessions whose files changed. `known` is path -> (stamp, Details).

    WORKERS threads read, in the order of `wanted`; this one hands the results
    on in batches.
    """
    started = time.perf_counter()
    batch: dict = {}
    count = 0
    lost = False
    todo: queue.SimpleQueue = queue.SimpleQueue()
    done: queue.SimpleQueue = queue.SimpleQueue()
    quit_workers = threading.Event()
    try:
        for path in wanted:
            todo.put(path)
        running = sum(t.name == _WORKER_NAME for t in threading.enumerate())
        for _number in range(min(WORKERS, len(wanted), max(MAX_WORKERS - running, 1))):
            threading.Thread(
                target=_read_worker, args=(todo, done, known, quit_workers),
                daemon=True, name=_WORKER_NAME,
            ).start()
        left = len(wanted)
        flushed = time.monotonic()
        while left:
            if stop.is_set():
                return
            try:
                path, found = done.get(timeout=0.1)
            except queue.Empty:
                pass
            else:
                left -= 1
                if isinstance(found, Exception):
                    raise found
                batch[path], was_read = found
                count += was_read
            if batch and (not left or time.monotonic() - flushed >= FLUSH_S):
                # A share that dropped reads as empty sessions: don't keep those.
                if not _reachable(base):
                    lost = True
                    return
                reads.read.emit(run, batch)
                batch = {}
                flushed = time.monotonic()
    except Exception:
        logger.exception("Reports: reading the sessions failed")
        lost = True
    finally:
        quit_workers.set()
        logger.info(
            "Reports: read %s of %s sessions in %s ms%s", count, len(wanted),
            round((time.perf_counter() - started) * 1000),
            " (stopped)" if stop.is_set() else "",
        )
        if not stop.is_set():
            reads.read_done.emit(run, lost)


class _ReportsView(QWebEngineView):
    """Takes a dropped export: a web view would open the file instead."""

    filesDropped = Signal(object)  # [local path]

    def dragEnterEvent(self, event) -> None:
        super().dragEnterEvent(event)
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        super().dragMoveEvent(event)
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        # Never the base class: that is the navigation.
        paths = [url.toLocalFile() for url in event.mimeData().urls()]
        event.acceptProposedAction()
        self.filesDropped.emit([p for p in paths if p])


class ReportsPage(QWidget):
    """Signals: what the operator asked to open, and that the server is gone."""

    sessionRequested = Signal(str, str)  # client id, session path
    orderRequested = Signal(object)  # order_finder.Hit
    serverLost = Signal()

    # Class variable for testing - set to False to read in line, with no thread.
    USE_ASYNC = True

    def __init__(self, profile_manager, session_manager, parent=None):
        super().__init__(parent)
        self.main_client = lambda: ""  # set by the main window
        self.profile_manager = profile_manager
        self.session_manager = session_manager
        self.query = Query()
        self._connected = True
        self._reset(None)
        self._reads = _Reads()
        self._reads.listed.connect(self._on_listed)
        self._reads.list_done.connect(self._on_list_done)
        self._reads.read.connect(self._on_read)
        self._reads.read_done.connect(self._on_read_done)

        self.compare = CompareView(profile_manager, session_manager, self)
        self.compare.use_async = self.USE_ASYNC
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.view = _ReportsView(self)
        self.bridge = mount_reports_page(self.view)
        layout.addWidget(self.view, 1)
        self.bridge.picked.connect(self.pick)
        self.bridge.datesPicked.connect(self.pick_dates)
        self.bridge.sortRequested.connect(self._sort)
        self.bridge.rowRequested.connect(self._open_row)
        self.bridge.exportRequested.connect(self.export)
        self.bridge.compareRequested.connect(self._compare_act)
        self.view.filesDropped.connect(self._dropped)
        self.compare.changed.connect(self._push)
        self.compare.toastRaised.connect(self.bridge.raise_toast)
        self.compare.serverLost.connect(self.serverLost)
        self.compare.orderRequested.connect(self.orderRequested)
        self._push()

    def _reset(self, base: str | None) -> None:
        self._base = base
        self._sessions: dict = {}  # client id -> [reports_state.Session] or None
        self._names: dict = {}
        self._cache: dict = {}  # path -> (stamp, Details)
        self._checked: set = set()  # paths compared with the disk since the last listing
        self._lost = False
        self._listing: tuple | None = None
        self._list_run = getattr(self, "_list_run", 0) + 1
        self._read_run = getattr(self, "_read_run", 0) + 1
        self._list_stop = threading.Event()
        self._read_stop = threading.Event()
        self._pending: set = set()  # paths not yet compared by the running read
        self._seen: set = set()  # clients met by the running listing
        self._started_at: float | None = None

    def _all(self) -> list:
        return [s for sessions in self._sessions.values() for s in sessions or []]

    def _push(self) -> None:
        state = reports_state(
            q=self.query,
            sessions=self._all(),
            clients=self._names,
            details={path: found[1] for path, found in self._cache.items()},
            now=datetime.now().astimezone(),
            listing=self._listing,
            lost=self._lost or not self._connected,
            unreadable_clients=sum(s is None for s in self._sessions.values()),
            pending=frozenset(self._pending),
            compare=self.compare.state(self.query.sort) if self.query.tab == "compare" else None,
        )
        self.bridge.set_state(state)

    def set_connected(self, connected: bool) -> None:
        was, self._connected = self._connected, connected
        if was and not connected:
            self._cancel()  # a read stuck on the share must not report after a reconnect
        if connected and not was:
            self._lost = False
            self._started_at = None
        self._push()
        if connected and not was and is_current_page(self):
            self.refresh()

    def _cancel(self) -> None:
        """Stop the running reads; whatever they still report is ignored."""
        self.stop()
        self._list_run += 1
        self._read_run += 1
        self._listing = None
        self._pending = set()
        self._started_at = None

    def page_shown(self) -> None:
        if self._started_at is None or time.monotonic() - self._started_at >= REFRESH_AFTER_S:
            self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        if is_current_page(self):
            self.page_shown()

    def _run(self, name: str, target, *args) -> None:
        if not self.USE_ASYNC:
            target(*args)
            return
        threading.Thread(target=target, args=args, daemon=True, name=name).start()

    def refresh(self) -> None:
        """List every client's sessions again, then read what the view needs."""
        if not self._connected:
            return
        if self.query.tab == "compare" and self.compare.client:
            self.compare.refresh()
        base = str(self.profile_manager.base_path)
        if base != self._base:
            self.stop()  # a read of the old server has nothing left to say
            self._reset(base)
        elif self._listing is not None:
            return
        self._read_stop.set()
        self._read_run += 1
        self._pending = set()
        self._seen = set()
        self._started_at = time.monotonic()
        self._list_run += 1
        self._list_stop = threading.Event()
        self._listing = (0, len(self._sessions))
        self._push()
        self._run(
            "reports-list", list_all,
            self.profile_manager, self.session_manager, self._reads, self._list_run, self._list_stop,
        )

    def _on_listed(self, run: int, number: int, total: int, client_id: str, name: str, sessions) -> None:
        if run != self._list_run:
            return
        self._seen.add(client_id)
        self._names[client_id] = name
        self._sessions[client_id] = None if sessions is None else [
            s for entry in sessions if (s := session_of(client_id, name, entry)) is not None
        ]
        self._listing = (number, total)
        self._push()

    def _on_list_done(self, run: int, lost: bool) -> None:
        if run != self._list_run:
            return
        self._listing = None
        self._lost = lost
        if lost:
            self._started_at = None  # the next show tries again
            self._push()
            self.serverLost.emit()
            return
        for gone in set(self._sessions) - self._seen:
            del self._sessions[gone], self._names[gone]
        if self.query.client and self.query.client not in self._names:
            self.query = replace(self.query, client="")
        self._checked = set()
        if self.query.tab == "compare" and not self.compare.client:
            self._open_compare()
        self._read()

    def _read(self) -> None:
        """Read what the open view needs and has not been compared with the disk."""
        if self._listing is not None or self._lost or not self._connected or self.query.tab == "compare":
            self._push()
            return
        wanted = [s.path for s in needed(self.query, self._all(), date.today()) if s.path not in self._checked]
        if wanted and set(wanted) == self._pending:
            self._push()  # the running read is already on exactly these
            return
        self._read_stop.set()
        self._read_run += 1
        self._pending = set(wanted)
        self._push()
        if not wanted:
            return
        self._read_stop = threading.Event()
        self._run(
            "reports-read", read_sessions,
            self.profile_manager.base_path, wanted, dict(self._cache), self._reads, self._read_run, self._read_stop,
        )

    def _on_read(self, run: int, batch: dict) -> None:
        if run != self._read_run:
            return
        self._cache.update(batch)
        self._checked.update(batch)
        self._pending.difference_update(batch)
        self._push()

    def _on_read_done(self, run: int, lost: bool) -> None:
        if run != self._read_run:
            return
        self._pending = set()
        if lost:
            self._lost = True
            self._started_at = None
        self._push()
        if lost:
            self.serverLost.emit()

    # --- what the operator picks ------------------------------------------

    def pick(self, what: str, value: str) -> None:
        q = self.query
        if what == "tab" and value in dict(TABS):
            q = replace(q, tab=value, only_never=False)
        elif what == "segment" and q.tab == "compare":
            self.compare.act("segment", value, self)
            return
        elif what == "client" and q.tab == "compare":
            # Compare's own client: the other views keep theirs.
            if value in self._names:
                self.compare.open(value, self._names[value])
            return
        elif what == "client":
            q = replace(q, client=value)
        elif what == "period" and value in ("month", "last", "30", "90"):
            q = replace(q, period=value, start=None, end=None)
        elif what == "status":
            q = replace(q, status=value)
        elif what == "courier":
            q = replace(q, courier=value)
        elif what == "segment" and q.tab == "check":
            q = replace(q, check=value)
        elif what == "segment" and q.tab == "packing":
            q = replace(q, pack=value)
        elif what == "show_never":
            q = replace(q, tab="sessions", status="", only_never=True)
        elif what == "all_packed":
            q = replace(q, only_never=False)
        else:
            return
        entered = q.tab == "compare" and self.query.tab != "compare"
        self.query = q
        if entered:
            self._open_compare()
        self._read()

    def _open_compare(self) -> None:
        """One client: the chosen one, else the last compared, else the main window's."""
        for client in (self.query.client, self.compare.client or self.compare.last_client(), self.main_client()):
            if client in self._names:
                self.compare.open(client, self._names[client])
                return

    def show_compare(self, client: str, paths: list) -> None:
        """Compare `client` with these files (the Client sites strip)."""
        if client not in self._names:
            config = self.profile_manager.load_client_config(client) or {}
            self._names[client] = config.get("client_name") or client
        self.query = replace(self.query, tab="compare", only_never=False)
        self.compare.open(client, self._names[client])
        self.compare.choose(paths)

    def _compare_act(self, what: str, value: str) -> None:
        if self.query.tab == "compare" and self._connected:
            self.compare.act(what, value, self)

    def _dropped(self, paths: list) -> None:
        if self.query.tab == "compare":
            self.compare.choose(paths)

    def pick_dates(self, start: str, end: str) -> None:
        try:
            first, last = date.fromisoformat(start), date.fromisoformat(end)
        except ValueError:
            return
        if first > last or first.year < 2000 or last.year > date.today().year + 1:
            return
        self.query = replace(self.query, period="own", start=first, end=last)
        self._read()

    def _sort(self, column: int) -> None:
        table = self.bridge.state.get("table")
        if table and 0 <= column < len(table["columns"]):
            # Seeded with what is drawn, so a click on the default column turns it round.
            drawn = {table["id"]: tuple(table["sort"])}
            self.query = with_sort(replace(self.query, sort=drawn | self.query.sort), table["id"], column)
            self._push()

    def _open_row(self, key: str) -> None:
        table = self.bridge.state.get("table")
        if self._lost or not self._connected or not table or all(row["key"] != key for row in table["rows"]):
            return
        kind, _sep, rest = key.partition("|")
        if kind == "cmp":
            self.compare.open_row(rest)
            return
        if kind == "c":
            self.query = replace(self.query, client=rest, tab="sessions", only_never=False)
            self._read()
            return
        path, _sep, number = rest.partition("|")
        session = next((s for s in self._all() if s.path == path), None)
        if session is None:
            return
        if kind == "s":
            self.sessionRequested.emit(session.client_id, session.path)
        elif kind == "o":
            found = FoundSession(
                session.client_id, session.client, session.name, session.path,
                session.entry.get("created_at") or "",
            )
            self.orderRequested.emit(Hit(number, found))

    def export(self) -> None:
        """Save the open view as CSV, the way the PC's spreadsheet reads it."""
        decimal = QLocale().decimalPoint()
        rows = export_rows(self.bridge.state, decimal)
        if not rows:
            self.bridge.raise_toast(_("There is nothing to export."))
            return
        state = self.bridge.state
        if self.query.tab == "compare":
            name = f"compare_{self.compare.client}_{self.compare.which}_{date.today()}.csv"
        else:
            name = f"reports_{self.query.tab}_{state['from']}_{state['to']}.csv"
        path, _filter = QFileDialog.getSaveFileName(self, _("Export to CSV"), name, "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                csv.writer(f, delimiter=";" if decimal == "," else ",").writerows(rows)
        except OSError:
            logger.exception("Reports: couldn't write %s", path)
            show_error(self, _("The file wasn't saved"), _("Close it if it is open in Excel, then try again."))
            return
        self.bridge.raise_toast(_("Saved {name}", name=path))

    def stop(self) -> None:
        """The app is closing: tell the running reads to stop, and don't wait."""
        self._list_stop.set()
        self._read_stop.set()
        self.compare.stop()

    def closeEvent(self, event):
        self.stop()
        super().closeEvent(event)
