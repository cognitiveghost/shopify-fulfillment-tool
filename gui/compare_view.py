"""Compare with shop: reading the export and the sessions, and what is picked.

Owned by the Reports page. Files and sessions are read off the GUI thread and
nothing is written to the server. A new session takes only the ticked orders'
rows, written to this PC's temp space, and only after reading everything again:
another PC may have taken them meanwhile.
"""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtWidgets import QFileDialog

from gui import compare_state
from gui.downloaded_exports import downloads_folder
from gui.file_handler import _columns
from gui.today_page import _list_sessions, _reachable
from shared.i18n import _, _n
from shopify_tool import downloads, shop_compare
from shopify_tool.order_finder import Hit
from shopify_tool.order_finder import Session as FoundSession

logger = logging.getLogger(__name__)

_RECENT = 3
_KINDS = (".csv", ".zip")


def _settings() -> QSettings:
    return QSettings("ShopifyFulfillmentTool", "FulfillmentApp")


def _strings(value) -> list[str]:
    """QSettings hands a list of one back as a string."""
    if isinstance(value, str):
        return [value] if value else []
    return [str(v) for v in value or []]


def _mapping(config: dict) -> tuple[dict, str | None]:
    return dict(_columns(config, "orders")), (config.get("settings") or {}).get("orders_csv_delimiter")


def _expand(paths: list, columns: dict, setting: str | None) -> list[Path]:
    """The CSVs to read: a zip gives what it holds. Raises OSError, ValueError."""
    out: list[Path] = []
    for path in map(Path, paths):
        if not path.is_file():
            raise FileNotFoundError(path)
        if path.suffix.lower() == ".zip":
            found = downloads.read_export(path, columns, setting)
            if not found:
                raise ValueError(f"{path.name} holds no orders export")
            out += [export.path for export in found]
        else:
            out.append(path)
    return out


def load(
    profile_manager, session_manager, client_id: str, paths: list, cache: dict,
    folder: Path, progress, stop: threading.Event,
) -> dict | None:
    """Everything Compare draws from, off the GUI thread. None when stopped.

    `cache` is session path -> (stamp, SessionData), kept between reads.
    """
    base = profile_manager.base_path
    out: dict = {
        "shop": None, "error": "", "gone": False, "sessions": [], "newest": [],
        "lost": False, "config": {}, "unlisted": 0,
    }
    if not _reachable(base):
        return {**out, "lost": True}
    config = profile_manager.load_shopify_config(client_id)
    if not config:
        return {**out, "error": _("Couldn't read the client's settings. Check the server connection.")}
    out["config"] = config
    columns, setting = _mapping(config)

    if paths:
        try:
            out["shop"] = shop_compare.read_shop(_expand(paths, columns, setting), columns, setting)
        except FileNotFoundError:
            out["gone"] = True
        except (OSError, ValueError):
            logger.warning("Compare: the export couldn't be read", exc_info=True)
            out["error"] = _(
                "The file couldn't be read as an orders export. Close it if it is open, "
                "or choose another."
            )
    if out["shop"] is None:
        out["newest"] = downloads.newest_export(folder, columns, setting)
        return out

    entries = _list_sessions(session_manager, client_id)
    now = datetime.now().astimezone()
    for number, entry in enumerate(entries, start=1):
        if stop.is_set():
            return None
        path = str(entry.get("session_path") or "")
        if not path:
            continue
        key = shop_compare.stamp(path)
        have = cache.get(path)
        if have is None or have[0] != key or have[1].failed:
            have = cache[path] = (key, shop_compare.read_session(path, config))
        session = shop_compare.session(entry, have[1], now)
        if session is not None:
            out["sessions"].append(session)
        if number % 10 == 0:
            progress(number, len(entries))
    out["unlisted"] = _unlisted(session_manager, client_id, out["sessions"])
    # A share that dropped reads as empty sessions: don't believe those.
    if not _reachable(base):
        out["lost"] = True
        cache.clear()
    return out


def _unlisted(session_manager, client_id: str, sessions: list) -> int:
    """Session folders the listing left out: damaged or locked, so their orders
    are unknown. A folder without session_info.json is not a session."""
    root = Path(session_manager.sessions_root) / f"CLIENT_{client_id.upper()}"
    known = {Path(s.path).name for s in sessions}
    try:
        return sum(
            d.name not in known and (d / "session_info.json").is_file()
            for d in root.iterdir()
            if d.is_dir()
        )
    except FileNotFoundError:
        return 0
    except OSError:
        logger.warning("Compare: the sessions folder couldn't be listed", exc_info=True)
        return 1


class _Reads(QObject):
    progress = Signal(int, int, int)  # run, n, of
    done = Signal(int, object)  # run, load()'s map or None for a failure


class CompareView(QObject):
    """The Compare tab's state. `changed` asks the page to draw again."""

    changed = Signal()
    toastRaised = Signal(str)
    serverLost = Signal()
    sessionWanted = Signal(str, str, object)  # client id, the CSV to start it with, order keys
    orderRequested = Signal(object)  # order_finder.Hit
    shopRequested = Signal(str, object, int)  # client id, [items], index
    sitesRequested = Signal(str)  # client id

    def __init__(self, profile_manager, session_manager, parent) -> None:
        super().__init__(parent)
        self.profile_manager = profile_manager
        self.session_manager = session_manager
        self.use_async = True
        # Set by the main window: why a session can't be started now, or "".
        self.blocked = lambda: ""
        self._reads = _Reads(self)
        self._reads.progress.connect(self._on_progress)
        self._reads.done.connect(self._on_done)
        self._run = 0
        self._stop = threading.Event()
        self._cache: dict = {}
        self.client = ""
        self.client_name = ""
        self._base = ""
        self._reset("")

    def _reset(self, client: str) -> None:
        self.stop()
        self._run += 1
        self.client = client
        self.paths: list[str] = []
        self.which = shop_compare.MISSED
        self.ticks: dict[str, bool] = {}
        self.fulfilled_waits = False
        self.sort: dict = {}
        self._data: dict = {}
        self._result = None
        self._reading = ""
        self._answered = None  # (paths, modified) the question was answered for
        self._verify: list | None = None

    def stop(self) -> None:
        self._stop.set()

    # --- what is remembered on this PC -------------------------------------

    def _key(self, name: str) -> str:
        return f"compare/{self.client}/{name}"

    def _recent(self) -> list[list[str]]:
        saved = _strings(_settings().value(self._key("recent")))
        return [item.split("\n") for item in saved if item]

    def _remember(self, paths: list[str]) -> None:
        recent = [paths, *(p for p in self._recent() if p != paths)][:_RECENT]
        _settings().setValue(self._key("recent"), ["\n".join(p) for p in recent])

    @staticmethod
    def last_client() -> str:
        return str(_settings().value("compare/client") or "")

    # --- reading -------------------------------------------------------------

    def open(self, client: str, name: str) -> None:
        """Show `client`; reads everything again."""
        base = str(self.profile_manager.base_path)
        if client != self.client or base != self._base:
            if base != self._base:
                self._cache = {}
            self._base = base
            self._reset(client)
            if client:
                recent = self._recent()
                self.paths = recent[0] if recent else []
                self.fulfilled_waits = str(_settings().value(self._key("fulfilled_waits"))) == "true"
        self.client_name = name or client
        if client:
            _settings().setValue("compare/client", client)
        self.refresh()

    def choose(self, paths: list[str]) -> None:
        """Compare these files."""
        paths = [str(p) for p in paths if str(p).lower().endswith(_KINDS)]
        if not paths or not self.client:
            return
        self.paths = paths
        self._verify = None
        self.ticks = {}
        self._data = {}
        self._result = None
        self._answered = None
        self.which = shop_compare.MISSED
        self._remember(paths)
        self.refresh()

    def refresh(self) -> None:
        if not self.client:
            self.changed.emit()
            return
        self.stop()
        self._stop = threading.Event()
        self._run += 1
        self._reading = _("Reading…")
        self.changed.emit()
        args = (self._run, self.client, list(self.paths), self._stop)
        if not self.use_async:
            self._job(*args)
            return
        threading.Thread(target=self._job, args=args, daemon=True, name="compare").start()

    def _job(self, run: int, client: str, paths: list, stop: threading.Event) -> None:
        found = None
        try:
            found = load(
                self.profile_manager, self.session_manager, client, paths, self._cache,
                downloads_folder(), lambda n, of: self._reads.progress.emit(run, n, of), stop,
            )
        except Exception:
            logger.exception("Compare: reading failed")
        if not stop.is_set():
            self._reads.done.emit(run, found)

    def _on_progress(self, run: int, number: int, total: int) -> None:
        if run == self._run:
            self._reading = _("Reading {n} of {total} sessions", n=number, total=total)
            self.changed.emit()

    def _on_done(self, run: int, found) -> None:
        if run != self._run:
            return
        self._reading = ""
        verify, self._verify = self._verify, None
        if found is None or found["lost"]:
            self._data = {}
            self._result = None
            self.changed.emit()
            if found is None:
                self.toastRaised.emit(_("The sessions couldn't be read. Details are in Logs."))
            else:
                self.serverLost.emit()
            return
        if found["gone"]:
            self.paths = []
        self._data = found
        self._compare()
        self.changed.emit()
        if verify is not None:
            self._create(verify)

    def _compare(self) -> None:
        shop = self._data.get("shop")
        self._result = None
        if shop is not None:
            self._result = shop_compare.compare(
                shop, self._data["sessions"], date.today(), self.fulfilled_waits,
                self._data.get("unlisted", 0),
            )

    def _asking(self) -> bool:
        shop = self._data.get("shop")
        return bool(
            shop and not shop.has_status and self._answered != (tuple(self.paths), shop.modified)
        )

    # --- what is drawn -------------------------------------------------------

    def state(self, sort: dict) -> dict:
        self.sort = sort
        today = date.today()
        shop = self._data.get("shop")
        recent = []
        for files in self._recent() if self.client else []:
            try:
                recent.append((files, max(Path(f).stat().st_mtime for f in files)))
            except OSError:
                continue
        return compare_state.state(
            client_name=self.client_name,
            paths=self.paths,
            recent=recent,
            shop=shop,
            result=self._result,
            which=self.which,
            ticks=self.ticks,
            sort=sort,
            today=today,
            reading=self._reading,
            error=self._data.get("error", ""),
            newest=compare_state.newest_line(self._data.get("newest", []), today),
            ask=self._asking(),
            fulfilled_waits=self.fulfilled_waits,
            blocked=self.blocked(),
        )

    # --- what the page reports -----------------------------------------------

    def act(self, what: str, value: str, widget) -> None:
        if what == "choose":
            paths, _filter = QFileDialog.getOpenFileNames(
                widget, _("Choose file…"), str(downloads_folder()), "CSV, ZIP (*.csv *.zip)"
            )
            self.choose(paths)
        elif what == "file" and value.isdigit():
            recent = [p for p in self._recent() if all(Path(f).is_file() for f in p)]
            if int(value) < len(recent):
                self.choose(recent[int(value)])
        elif what == "use":
            found = self._data.get("newest") or []
            if found:
                self.choose(list(dict.fromkeys(str(e.source) for e in found)))
        elif what == "shop" and self.client:
            self.sitesRequested.emit(self.client)
        elif what == "yes":
            shop = self._data.get("shop")
            if shop is not None:
                self._answered = (tuple(self.paths), shop.modified)
                self.changed.emit()
        elif what == "segment" and value in shop_compare.LISTS:
            self.which = value
            self.changed.emit()
        elif what == "waits":
            self._verify = None  # what was asked for is no longer what is shown
            self.fulfilled_waits = not self.fulfilled_waits
            self.ticks = {}
            _settings().setValue(self._key("fulfilled_waits"), "true" if self.fulfilled_waits else "false")
            self._compare()
            self.changed.emit()
        elif what == "tick":
            self._verify = None
            self._toggle(value)
        elif what == "open_shop":
            self._open_in_shop(value)
        elif what == "new_session":
            self._new_session()

    def _toggle(self, key: str) -> None:
        if self._result is None:
            return
        for row in self._result.lists[shop_compare.MISSED]:
            if row.order.key == key and shop_compare.can_tick(row):
                on = self.ticks.get(key, shop_compare.ticked_by_default(row, self._result))
                self.ticks[key] = not on
                self.changed.emit()

    def _find(self, key: str):
        if self._result is None:
            return None
        return next((r for r in self._result.lists[self.which] if r.order.key == key), None)

    def open_row(self, key: str) -> None:
        """A row: its order in its session, else in the shop."""
        row = self._find(key)
        if row is None:
            return
        if row.session is None:
            self._open_in_shop(key)
            return
        session = row.session
        found = FoundSession(
            self.client, self.client_name, session.name, session.path, session.created.isoformat()
        )
        self.orderRequested.emit(Hit(row.order.number, found))

    def _open_in_shop(self, key: str) -> None:
        """The order beside its shop page; previous and next walk the drawn list."""
        table = self.state(self.sort).get("table")
        if self._result is None or not table:
            return
        by_key = {r.order.key: r for r in self._result.lists[self.which]}
        keys = [r["key"].partition("|")[2] for r in table["rows"]]
        if key not in keys:
            return
        items = []
        shop = self._data["shop"]
        for k in keys:
            order = by_key[k].order
            items.append({
                "number": order.number,
                "created": order.placed.isoformat() if order.placed else "",
                "lines": [
                    {"SKU": line.sku, "Product_Name": line.name, "Quantity": line.quantity}
                    for line in order.lines
                ],
                "units": compare_state.units(order.units),
                # "source" only remembers which shop was picked: per file, not per name.
                "ref": {
                    "shopify": order.shop_id, "woocommerce": order.shop_id,
                    "source": f"{self.client}/{order.source}/{shop.modified}",
                },
            })
        self.shopRequested.emit(self.client, items, keys.index(key))

    def _new_session(self) -> None:
        if self._result is None or self._reading or self.blocked():
            return
        keys = compare_state.ticked(self._result, self.ticks)
        if keys:
            self._verify = keys
            self.refresh()

    def _create(self, keys: list) -> None:
        shop, result = self._data.get("shop"), self._result
        if shop is None or result is None or self.blocked() or self._asking():
            return
        still = {r.order.key for r in result.lists[shop_compare.MISSED] if shop_compare.can_tick(r)}
        taken = [k for k in keys if k not in still]
        if taken:
            self.toastRaised.emit(_n(
                "{n} order was taken meanwhile. Check the list and press again.",
                "{n} orders were taken meanwhile. Check the list and press again.",
                len(taken),
            ))
            return
        _unused, setting = _mapping(self._data["config"])
        delimiter = setting if setting and setting != "auto" else ","
        try:
            path = shop_compare.write_orders(shop, keys, downloads.unpack_folder(), delimiter)
        except (OSError, ValueError):
            logger.exception("Compare: the orders couldn't be written")
            self.toastRaised.emit(_("The session wasn't created. Details are in Logs."))
            return
        self.sessionWanted.emit(self.client, str(path), keys)
