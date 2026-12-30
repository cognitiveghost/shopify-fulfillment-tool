"""A session from an order export sitting in this PC's Downloads folder.

Two doors: the strip of the Client sites window (gui/site_browser.py), for what
was just downloaded there, and the line under the empty orders card on Setup,
for a file saved from anywhere. Either way the file then goes the way a picked
file goes (gui/file_handler.py), and nothing is analysed by itself.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QStandardPaths

from gui.file_handler import _columns
from gui.worker import Worker
from shared.i18n import _, _n
from shopify_tool import downloads

logger = logging.getLogger(__name__)


def downloads_folder() -> Path:
    return Path(
        QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation
        )
    )


class DownloadedExports(QObject):
    """What the main window knows about exports in Downloads."""

    def __init__(self, main_window) -> None:
        super().__init__(main_window)
        self.mw = main_window
        self._workers: set = set()  # keeps their signals alive
        self._cache: dict = {}  # downloads.newest_export's; one worker at a time
        self._newest: tuple[str, list] = ("", [])  # client, its newest export
        self._looking = False
        self._look_again = False
        self._seen = None  # the empty card last looked for
        self._owner: dict[str, str] = {}  # digest -> the client it came down for

    def _mapping(self) -> tuple[dict, str | None] | None:
        """The open client's orders columns and delimiter setting, copied so a
        worker can use them; None while there is no client's config."""
        config = self.mw.active_profile_config
        client = self.mw.current_client_id
        # While a client loads, the config in hand is still the last one's.
        if not client or not config or client != self.mw._loaded_client_id:
            return None
        setting = (config.get("settings") or {}).get("orders_csv_delimiter")
        return dict(_columns(config, "orders")), setting

    def _run(self, job, done, failed=None) -> None:
        worker = Worker(job)
        self._workers.add(worker)
        worker.signals.result.connect(done)
        if failed is not None:
            worker.signals.error.connect(failed)
        worker.signals.finished.connect(lambda w=worker: self._workers.discard(w))
        self.mw.threadpool.start(worker)

    def read(self, path: Path, done) -> None:
        """done(exports) for a file just downloaded, read off the UI thread."""
        mapping = self._mapping()
        if mapping is None:
            done([])
            return
        columns, setting = mapping
        client = self.mw.current_client_id

        def job() -> list:
            try:
                return downloads.read_export(path, columns, setting)
            except OSError:
                time.sleep(1)  # a virus scanner holding a new file lets go
                return downloads.read_export(path, columns, setting)

        def read(found: list) -> None:
            for export in found:
                self._owner[export.digest] = client
            done(found)

        self._run(job, read)

    # --- what can be done now -----------------------------------------------

    def blocked(self) -> str:
        """Why a session can't be started from a file now; "" when it can."""
        mw = self.mw
        if mw.in_test:
            return _("A test is open. Close it first.")
        if mw._analysis_running:
            return _("Wait for the analysis to finish.")
        if not mw.is_connected():
            return _("Server unreachable")
        if mw._session_job is not None:
            return _("The app is busy.")
        if self._mapping() is None:
            return _("The client is still loading.")
        return ""

    def fills_open_session(self) -> bool:
        """The open session has no orders file yet, so a file goes into it."""
        mw = self.mw
        facts = mw.session_facts
        return bool(
            mw.session_path
            and mw.analysis_results_df is None
            and not (facts is not None and facts.analysed)
            and not mw._interrupted_run
            and mw.orders_slot.path is None
        )

    def action_label(self, count: int) -> str:
        if self.fills_open_session():
            return _("Use in {session}", session=Path(self.mw.session_path).name)
        if count == 1:
            return _("New session")
        return _n("New session with {n} file", "New session with {n} files", count)

    def start(self, paths: list[str], used=None, skipped: int = 0) -> None:
        """Load `paths` as the orders input, in the open session or a new one.

        `used` is called once the files are on their way in.
        """
        if not paths or self.blocked():
            return
        client = self.mw.current_client_id

        def load() -> None:
            if self.mw.current_client_id != client:
                return
            self.mw.main_tabs.setCurrentIndex(0)
            self.mw.file_handler.load_export_files([str(p) for p in paths], skipped=skipped)
            if used is not None:
                used()
            self.mw.raise_()
            self.mw.activateWindow()

        if self.fills_open_session():
            load()
        else:
            self.mw.actions_handler.create_new_session(then=load)

    # --- the line on Setup ---------------------------------------------------

    def watch(self) -> None:
        """Called on every Setup refresh: look when the orders card of a session
        has just come into view empty."""
        mw = self.mw
        empty = (
            mw.main_tabs.currentIndex() == 0
            and mw.session_path
            and self.fills_open_session()
            and not mw.in_test
            and self._mapping() is not None
        )
        key = (mw.current_client_id, str(mw.session_path)) if empty else None
        if key != self._seen:
            self._seen = key
            if key is not None:
                self.look()

    def shown(self) -> None:
        """Setup came into view, or the window back to the front: look again."""
        before = self._seen
        self.watch()
        if self._seen == before:
            self.look()

    def look(self) -> None:
        """Find the newest export in Downloads. No watcher: asked when Setup
        opens or the window comes back to the front."""
        mapping = self._mapping()
        if self._seen is None or mapping is None:
            return
        if self._looking:
            self._look_again = True
            return
        self._looking = True
        client = self.mw.current_client_id
        folder = downloads_folder()
        columns, setting = mapping
        self._run(
            lambda: (client, downloads.newest_export(folder, columns, setting, cache=self._cache)),
            self._found,
            self._look_failed,
        )

    def _look_failed(self, _error) -> None:
        self._looking = False

    def _found(self, result: tuple[str, list]) -> None:
        self._looking = False
        changed = result != self._newest
        self._newest = result
        if self._look_again:
            self._look_again = False
            self.look()
        if changed:
            self.mw.ui_manager.refresh_setup()

    def newest(self) -> dict:
        """What the empty orders card offers; {} for nothing."""
        client, found = self._newest
        if self._seen is None or not self._offered(client, found):
            return {}
        orders = sum(export.orders for export in found)
        when = datetime.fromtimestamp(found[0].modified)
        stamp = when.strftime("%H:%M")
        if when.date() != datetime.now().date():
            stamp = when.strftime("%d.%m %H:%M")
        return {
            "title": _("Newest in Downloads · {when}", when=stamp),
            "name": found[0].source.name,
            "orders": _n("{n} order", "{n} orders", orders),
            "use": _("Use"),
            "warning": self.skipped_text(found),
        }

    def _offered(self, client: str, found: list) -> bool:
        """Whether the newest export found may go into the open session."""
        current = self.mw.current_client_id
        return bool(
            found
            and client == current
            and self.fills_open_session()
            # One this app saw come down for another client is that client's.
            and all(self._owner.get(e.digest, current) == current for e in found)
        )

    def skipped_text(self, found: list) -> str:
        """What a zip held that isn't going along; "" for nothing."""
        left = sum({e.source: e.skipped for e in found}.values())
        if not left:
            return ""
        return _n("{n} file in the zip wasn't read", "{n} files in the zip weren't read", left)

    def use_newest(self) -> None:
        """Into the open session: its orders card is empty, which is why the
        line was there."""
        client, found = self._newest
        if not self._offered(client, found) or self.blocked():
            return
        paths = [str(export.path) for export in found]
        if not all(Path(p).is_file() for p in paths):
            self._cache = {}  # a worker may still hold the old one
            self.look()
            return
        self.mw.file_handler.load_export_files(paths, skipped=found[0].skipped)
