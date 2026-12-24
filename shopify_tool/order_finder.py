"""Which sessions of which client have an order.

Reads only what a session already writes: analysis_data.json for its orders,
fulfillment_history.csv for Ready, shipments.csv for tracking. Nothing is
added on the server.

To avoid rereading, the order numbers are kept in a cache on this PC, one file
per server. It holds client, session, file time and order numbers: no names,
no addresses.
"""

import csv
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from shared.atomic_write import atomic_write_json
from shopify_tool import fulfillment_history
from shopify_tool.csv_utils import detect_csv_delimiter
from shopify_tool.shipments import FILE_NAME as SHIPMENTS_FILE
from shopify_tool.shipments import order_key

LIMIT = 50
PREFIX_FROM = 3  # "starts with" from this many characters
_CACHE_VERSION = 2

# read_session's answers when the index keeps what it holds.
UNCHANGED = object()
FAILED = object()  # the file is there and couldn't be read

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Session:
    client_id: str
    client_name: str
    name: str
    path: str
    created_at: str

    @property
    def key(self) -> str:
        return f"{self.client_id}/{self.name}"


@dataclass(frozen=True)
class Hit:
    order: str  # as the session wrote it
    session: Session
    blocked: bool = False  # the run that wrote analysis_data.json blocked it


@dataclass(frozen=True)
class Result:
    hits: list
    more: bool = False


class OrderIndex:
    """Order numbers per session. Only sessions listed this run are searched."""

    def __init__(self, cache_dir, server_path: str):
        digest = hashlib.sha1(str(server_path).encode("utf-8")).hexdigest()[:12]
        self.path = Path(cache_dir) / f"order_index_{digest}.json"
        self._server = str(server_path)
        self._entries: dict = {}  # key -> {"stamp": [mtime_ns, size], "orders": [...], "blocked": [...]}
        self._sessions: dict = {}  # key -> Session
        self._dirty = False
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data["version"] != _CACHE_VERSION or data["server"] != self._server:
                raise ValueError("another version or server")
            entries = data["sessions"]
            if not all(
                isinstance(e[field], list) for e in entries.values() for field in ("stamp", "orders", "blocked")
            ):
                raise ValueError("not a session table")
            self._entries = entries
        except FileNotFoundError:
            pass
        except Exception:
            logger.warning("Find an order: the cache is damaged, rebuilding", exc_info=True)
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Find an order: couldn't delete %s", self.path, exc_info=True)

    def save(self) -> None:
        if not self._dirty:
            return
        data = {"version": _CACHE_VERSION, "server": self._server, "sessions": self._entries}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(self.path, data, indent=None)
            self._dirty = False
        except Exception:
            logger.warning("Find an order: the cache wasn't saved", exc_info=True)

    def stamp(self, session: Session):
        entry = self._entries.get(session.key)
        return entry["stamp"] if entry else None

    def stamps(self) -> dict:
        return {key: entry["stamp"] for key, entry in self._entries.items()}

    def listed(self, sessions: list, client_ids: set) -> None:
        """The sessions the server has now, for the clients that could be listed.

        A cached session of one of them that is not listed is gone.
        """
        now = {s.key: s for s in sessions}
        for key in [k for k in self._entries if k not in now and k.split("/", 1)[0] in client_ids]:
            del self._entries[key]
            self._dirty = True
        for key in [k for k, s in self._sessions.items() if k not in now and s.client_id in client_ids]:
            del self._sessions[key]
        self._sessions.update(now)

    def put(self, session: Session, found) -> None:
        """What read_session returned: (stamp, orders, blocked), or None for no analysis."""
        self._sessions[session.key] = session
        if found is None:
            self._dirty |= self._entries.pop(session.key, None) is not None
            return
        stamp, orders, blocked = found
        self._entries[session.key] = {"stamp": stamp, "orders": orders, "blocked": blocked}
        self._dirty = True

    def search(self, query: str, current_client: str | None = None, limit: int = LIMIT) -> Result:
        """Exact matches, then "starts with"; the current client first; newest first."""
        wanted = order_key(query).casefold()
        if not wanted:
            return Result([])
        found = []
        for key, session in self._sessions.items():
            entry = self._entries.get(key)
            if not entry:
                continue
            blocked = set(entry["blocked"])
            for order in entry["orders"]:
                number = order_key(order).casefold()
                if number == wanted:
                    found.append((0, Hit(order, session, order in blocked)))
                elif len(wanted) >= PREFIX_FROM and number.startswith(wanted):
                    found.append((1, Hit(order, session, order in blocked)))
        # Stable sorts, least important first.
        found.sort(key=lambda f: order_key(f[1].order))
        found.sort(key=lambda f: (f[1].session.created_at, f[1].session.name), reverse=True)
        found.sort(key=lambda f: (f[0], f[1].session.client_id != current_client))
        return Result([hit for _rank, hit in found[:limit]], len(found) > limit)


def _order_numbers(data) -> tuple:
    """analysis_data.json's orders, and which of them the run blocked.

    Old sessions wrote a plain list.
    """
    rows = data if isinstance(data, list) else data["orders"]
    numbers, blocked = {}, {}
    for row in rows:
        number = row.get("order_number") or row.get("Order_Number")
        if number is None or not str(number).strip():
            continue
        number = str(number).strip()
        numbers[number] = None
        status = row.get("order_fulfillment_status") or row.get("Order_Fulfillment_Status")
        if status and status != "Fulfillable":
            blocked[number] = None
    return list(numbers), list(blocked)


def read_session(session: Session, stamp):
    """(stamp, orders, blocked) when the file changed, None when there is no
    analysis, UNCHANGED when it is the same, FAILED when it can't be read.
    """
    path = Path(session.path) / "analysis" / "analysis_data.json"
    try:
        info = os.stat(path)
        now = [info.st_mtime_ns, info.st_size]
        if now == stamp:
            return UNCHANGED
        with open(path, encoding="utf-8-sig") as f:
            return now, *_order_numbers(json.load(f))
    except FileNotFoundError:
        return None
    except Exception:
        logger.warning("Find an order: %s couldn't be read", path, exc_info=True)
        return FAILED


def read_ready(history_path) -> dict | None:
    """Session name -> keys of the orders it ships. None when there is no answer."""
    path = Path(history_path)
    try:
        if not path.exists():
            return None
        history = fulfillment_history.load(path)
    except (fulfillment_history.HistoryUnreadable, OSError):
        logger.warning("Find an order: history unreadable: %s", path, exc_info=True)
        return None
    ready: dict = {}
    for session, order in zip(history["Session"], history["Order_Number"]):
        ready.setdefault(session, set()).add(order_key(order))
    return ready


def state_of(ready: dict | None, session_name: str, order: str, blocked: bool) -> bool | None:
    """True Ready, False Blocked, None unknown.

    Ready is what the history has now. Blocked is not a guess to make: the run
    must have blocked it too, or a held or removed order would read as Blocked.
    A session the history has no row for stays unknown: it may never have been
    recorded.
    """
    if not ready or session_name not in ready:
        return None
    if order_key(order) in ready[session_name]:
        return True
    return False if blocked else None


def read_tracking(session_path) -> dict:
    """Order key -> "courier number", with "+N" for further parcels. {} on any trouble."""
    path = Path(session_path) / SHIPMENTS_FILE
    parcels: dict = {}
    try:
        if not path.exists():
            return {}
        delimiter, _method = detect_csv_delimiter(str(path))
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f, delimiter=delimiter):
                tracking = (row.get("tracking") or "").strip()
                if tracking:
                    text = f"{(row.get('courier') or '').strip()} {tracking}".strip()
                    parcels.setdefault(order_key(row.get("order_number") or ""), []).append(text)
    except Exception:
        logger.warning("Find an order: %s couldn't be read", path, exc_info=True)
        return {}
    return {
        key: found[0] + (f" +{len(found) - 1}" if len(found) > 1 else "")
        for key, found in parcels.items()
    }
