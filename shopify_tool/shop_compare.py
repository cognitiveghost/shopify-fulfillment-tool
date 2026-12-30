"""The shop's orders export against a client's sessions. No Qt; writes only
`write_orders`'s file, on this PC.

An export says what the shop thinks of each order, the sessions say what we did
with it. `compare` puts every order of the export in one of five lists, the
first that fits, or counts it as agreeing. "Fulfilled" in an export is not proof
that we sent it: some shops mark orders before they are packed, which is what
`fulfilled_waits` is for.
"""

from __future__ import annotations

import json
import logging
import math
import os
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd

from shared.atomic_write import atomic_write_json
from shopify_tool import session_reports, shipments
from shopify_tool.csv_utils import normalize_sku, order_text, resolve_delimiter
from shopify_tool.session_lifecycle import (
    display_status,
    packed_order_keys,
    parse_created_at,
)
from shopify_tool.session_manager import session_input_path
from shopify_tool.shipments import order_key

logger = logging.getLogger(__name__)

# The five lists, in the order they are asked.
CANCELLED, CHANGED, OPEN, MISSED, SENT = "cancelled", "changed", "open", "missed", "sent"
LISTS = (MISSED, CANCELLED, CHANGED, OPEN, SENT)

UNFULFILLED, PARTLY, FULFILLED = "unfulfilled", "partial", "fulfilled"
_STATUSES = (UNFULFILLED, PARTLY, FULFILLED)

# Where a missed order stopped.
NOWHERE, BLOCKED, EXCLUDED, READY, LOADED = "nowhere", "blocked", "excluded", "ready", "loaded"

# The order numbers a session was made with from Compare. Its orders file is
# only stored when it is analysed, and until then nothing else names them.
TAKEN_FILE = "compare_orders.json"


# --- the export ------------------------------------------------------------------


@dataclass(frozen=True)
class Line:
    sku: str
    name: str
    quantity: float


@dataclass(frozen=True)
class ShopOrder:
    key: str
    number: str
    status: str  # one of _STATUSES, or the file's own word, or "" for a blank
    payment: str
    cancelled: datetime | None
    refunded: bool
    placed: datetime | None
    shop_id: str
    lines: tuple  # of Line
    source: str  # file name

    @property
    def units(self) -> float:
        return sum(line.quantity for line in self.lines)


@dataclass(frozen=True)
class Shop:
    """One or several export files read as one."""

    orders: dict  # key -> ShopOrder, in file order
    has_status: bool  # False: no file says whether an order is open
    rows: dict  # key -> the raw rows of the order (list of {column: text})
    columns: tuple
    conflicts: int = 0  # numbers in two files with different items
    first: date | None = None
    last: date | None = None
    modified: float = 0.0  # of the newest file


def _number(value) -> float:
    try:
        number = float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _moment(text: str) -> datetime | None:
    """Shopify's "2026-12-23 10:00:00 +0200", and plain ISO."""
    text = str(text).strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S %z")
    except ValueError:
        return parse_created_at(text)


def _totals(lines) -> dict:
    """SKU (or the name, without one) -> units."""
    totals: dict = {}
    for line in lines:
        key = line.sku or f"name:{line.name}"
        totals[key] = totals.get(key, 0) + line.quantity
    return {key: units for key, units in totals.items() if units}


def _column_names(columns: dict) -> dict:
    """Internal name -> CSV header, from the client's orders mapping."""
    return {internal: header for header, internal in columns.items()}


def _read_frame(path: Path, columns: dict, setting: str | None) -> pd.DataFrame:
    names = _column_names(columns)
    frame = pd.read_csv(
        path,
        sep=resolve_delimiter(str(path), setting, "orders"),
        dtype=str,
        encoding="utf-8-sig",
        keep_default_na=False,
    )
    for internal in ("Order_Number", "SKU", "Quantity"):
        if names.get(internal) not in frame.columns:
            raise ValueError(f"{path.name} has no {internal} column")
    return frame


def _file_orders(frame: pd.DataFrame, columns: dict, source: str) -> tuple[dict, dict, bool]:
    """(orders, raw rows, whether the file says any order's status)."""
    names = _column_names(columns)
    by_lower = {str(c).strip().lower(): c for c in frame.columns}
    number_col, sku_col, qty_col = names["Order_Number"], names["SKU"], names["Quantity"]
    name_col = names.get("Product_Name")
    name_col = name_col if name_col in frame.columns else by_lower.get("lineitem name")
    status_col = by_lower.get("fulfillment status")

    rows: dict = {}
    numbers: dict = {}
    number = ""
    for row in frame.to_dict("records"):
        # A blank number continues the order above it, as the analysis reads it.
        number = order_text(row[number_col]) or number
        key = order_key(number)
        if not key:
            continue
        numbers.setdefault(key, number)
        # Written out again alone, a continuation row needs its number.
        rows.setdefault(key, []).append({**row, number_col: number})

    def first(mine: list, header: str) -> str:
        column = by_lower.get(header)
        if column is None:
            return ""
        return next((str(r[column]).strip() for r in mine if str(r[column]).strip()), "")

    orders = {}
    has_status = False
    for key, mine in rows.items():
        status = first(mine, "fulfillment status").lower() if status_col else ""
        has_status = has_status or bool(status)
        payment = first(mine, "financial status").lower()
        cancelled = first(mine, "cancelled at")
        shop_id = order_text(first(mine, "id"))
        lines = tuple(
            Line(
                normalize_sku(r[sku_col]),
                str(r[name_col]).strip() if name_col else "",
                _number(r[qty_col]),
            )
            for r in mine
            if normalize_sku(r[sku_col]) or (name_col and str(r[name_col]).strip())
        )
        orders[key] = ShopOrder(
            key=key,
            number=numbers[key],
            status=status,
            payment=payment,
            cancelled=(_moment(cancelled) or datetime.min.replace(tzinfo=UTC)) if cancelled else None,
            refunded=payment == "refunded",
            placed=_moment(first(mine, "created at")),
            shop_id=shop_id if shop_id.isascii() and shop_id.isdigit() else "",
            lines=lines,
            source=source,
        )
    return orders, rows, has_status


def read_shop(paths: list, columns: dict, setting: str | None = None) -> Shop:
    """The export files as one; the newest file that lists an order owns it.

    Raises OSError or ValueError when a file is gone or isn't an orders export.
    """
    ranked = sorted(
        (Path(p) for p in paths), key=lambda p: (-os.path.getmtime(p), p.name)
    )
    if not ranked:
        raise ValueError("no files")
    orders: dict = {}
    rows: dict = {}
    header: dict = {}
    has_status = False
    conflicts = 0
    for path in ranked:
        frame = _read_frame(path, columns, setting)
        header.update(dict.fromkeys(frame.columns))
        found, raw, status = _file_orders(frame, columns, path.name)
        has_status = has_status or status
        for key, order in found.items():
            if key not in orders:
                orders[key], rows[key] = order, raw[key]
            elif _totals(order.lines) != _totals(orders[key].lines):
                conflicts += 1
    if not orders:
        raise ValueError("no orders")
    days = [o.placed.astimezone().date() for o in orders.values() if o.placed]
    return Shop(
        orders=orders,
        has_status=has_status,
        rows=rows,
        columns=tuple(header),
        conflicts=conflicts,
        first=min(days, default=None),
        last=max(days, default=None),
        modified=os.path.getmtime(ranked[0]),
    )


def write_orders(shop: Shop, keys: list, folder: Path, delimiter: str = ",") -> Path:
    """The rows of these orders, as the shop wrote them, in a new file."""
    rows = [row for key in keys for row in shop.rows[key]]
    stem = f"orders_missed_{datetime.now():%Y%m%d_%H%M%S}"
    path = Path(folder) / f"{stem}.csv"
    number = 2
    while path.exists():
        path = Path(folder) / f"{stem}_{number}.csv"
        number += 1
    frame = pd.DataFrame(rows, columns=list(shop.columns)).fillna("")
    frame.to_csv(path, index=False, sep=delimiter, encoding="utf-8-sig")
    return path


# --- the sessions ----------------------------------------------------------------


@dataclass(frozen=True)
class SessionData:
    """What one session's files say. A `failed` one is only partly known."""

    results: dict | None = None  # key -> (ready, courier); None: never analysed
    input: dict | None = None  # key -> {sku: units} of its orders file; None: unreadable
    parcels: dict = field(default_factory=dict)  # key -> [{"courier", "tracking"}]
    failed: bool = False
    taken: frozenset = frozenset()  # TAKEN_FILE's order keys


def write_taken(session_path, keys: list) -> None:
    """Raises OSError or ValueError."""
    atomic_write_json(Path(session_path) / TAKEN_FILE, {"orders": list(keys)})


def _read_taken(root: Path) -> frozenset:
    try:
        with open(root / TAKEN_FILE, encoding="utf-8-sig") as f:
            return frozenset(str(k) for k in json.load(f)["orders"])
    except FileNotFoundError:
        return frozenset()


def _input_totals(session_path, config: dict) -> dict | None:
    """The session's own orders file as key -> totals, or {} when it has none."""
    path = session_input_path(session_path, "orders")
    if path is None:
        return {}
    mappings = (config.get("column_mappings") or {}).get("orders") or {}
    setting = (config.get("settings") or {}).get("orders_csv_delimiter")
    frame = _read_frame(path, mappings, setting)
    orders, _rows, _status = _file_orders(frame, mappings, path.name)
    return {key: _totals(order.lines) for key, order in orders.items()}


def stamp(session_path) -> tuple:
    """Changes when any file read_session reads has changed."""
    try:
        path = session_input_path(session_path, "orders")
        info = os.stat(path) if path else None
    except OSError:
        info = None
    extra = () if info is None else ((str(path), info.st_mtime_ns, info.st_size),)
    try:
        info = os.stat(Path(session_path) / TAKEN_FILE)
        extra += ((TAKEN_FILE, info.st_mtime_ns, info.st_size),)
    except OSError:
        pass
    return session_reports.stamp(session_path) + extra


def read_session(session_path, config: dict) -> SessionData:
    """Never raises."""
    root = Path(session_path)
    failed = False
    results = None
    analysis = root / "analysis"
    try:
        orders = session_reports._read_orders(analysis)
        if orders or (analysis / "analysis_data.json").exists():
            results = {o.key: (o.ready, o.courier) for o in orders}
    except Exception:
        logger.warning("Compare: the orders of %s couldn't be read", root, exc_info=True)
        failed = True
    wanted = None
    try:
        wanted = _input_totals(root, config)
    except Exception:
        logger.warning("Compare: the orders file of %s couldn't be read", root, exc_info=True)
        # A session with results is still known by them.
        failed = failed or results is None
    parcels: dict = {}
    try:
        parcels = shipments.tracking_by_order(root)
    except Exception:
        logger.warning("Compare: the tracking of %s couldn't be read", root, exc_info=True)
        failed = True
    taken: frozenset = frozenset()
    try:
        taken = _read_taken(root)
    except Exception:
        logger.warning("Compare: %s of %s couldn't be read", TAKEN_FILE, root, exc_info=True)
        failed = True
    return SessionData(results, wanted, parcels, failed, taken)


@dataclass(frozen=True)
class Session:
    name: str
    path: str
    created: datetime
    status: str  # display_status
    opened: bool  # somebody started packing it in Packer
    packed: dict  # key -> the day its list was started, or None
    all_packed: bool  # a finished list didn't record which orders
    data: SessionData


def _packed_days(entry: dict) -> dict:
    progress = entry.get("packing_progress")
    if not isinstance(progress, dict):
        return {}
    days: dict = {}
    for block in progress.values():
        if not isinstance(block, dict) or not isinstance(block.get("completed_orders"), list):
            continue
        when = parse_created_at(block.get("started_at")) or parse_created_at(block.get("updated_at"))
        day = when.date() if when else None
        for number in block["completed_orders"]:
            if isinstance(number, str) and number:
                key = order_key(number)
                have = days.get(key)
                days[key] = min(have, day) if have and day else have or day
    return days


def session(entry: dict, data: SessionData, now: datetime) -> Session | None:
    """An index entry and its files, or None when it has no date or folder."""
    created = parse_created_at(entry.get("created_at"))
    path, name = entry.get("session_path"), entry.get("session_name")
    if created is None or not path or not name:
        return None
    progress = entry.get("packing_progress")
    opened = isinstance(progress, dict) and any(isinstance(v, dict) for v in progress.values())
    return Session(
        name=name,
        path=str(path),
        created=created,
        status=display_status(entry, now),
        opened=opened,
        packed=_packed_days(entry),
        all_packed=packed_order_keys(entry) is None,
        data=data,
    )


# --- comparing -------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    order: ShopOrder
    session: Session | None = None  # the one a click opens
    packed: bool = False
    packed_on: date | None = None
    courier: str = ""
    tracking: str = ""
    where: str = ""  # MISSED only
    changes: tuple = ()  # CHANGED only: (name, shop units, our units)


@dataclass(frozen=True)
class Comparison:
    lists: dict  # list name -> [Row]
    total: int = 0
    agree: int = 0
    came_after: int = 0
    packed_today: int = 0
    unknown: int = 0  # a status the app doesn't know
    fulfilled_nowhere: int = 0  # among `agree`
    matched: int = 0  # orders any session knows
    unreadable: int = 0  # sessions


def _changes(order: ShopOrder, ours: dict) -> tuple:
    theirs = _totals(order.lines)
    if theirs == ours:
        return ()
    names = {line.sku: line.name for line in order.lines if line.sku and line.name}
    out = []
    for key in sorted(theirs.keys() | ours.keys()):
        a, b = theirs.get(key, 0), ours.get(key, 0)
        if a != b:
            label = key[5:] if key.startswith("name:") else names.get(key) or key
            out.append((label, a, b))
    return tuple(out)


def compare(
    shop: Shop, sessions: list, today: date, fulfilled_waits: bool = False, unlisted: int = 0
) -> Comparison:
    """Each order of `shop` in one list, or in one of the counts.

    Without a status in the file every order is taken as still open. With
    `fulfilled_waits` a fulfilled order is treated as one we still have to send.
    `unlisted` counts session folders that couldn't be read at all.
    """
    every = sorted(sessions, key=lambda s: (s.created, s.name), reverse=True)
    live = [s for s in every if s.status != "abandoned"]
    newest = live[0] if live else None
    lists: dict = {name: [] for name in LISTS}
    counts = dict.fromkeys(
        ("agree", "came_after", "packed_today", "unknown", "fulfilled_nowhere", "matched"), 0
    )
    for key, order in shop.orders.items():
        ready = [s for s in live if (s.data.results or {}).get(key, (False,))[0]]
        blocked = [s for s in live if s.data.results and key in s.data.results and s not in ready]
        listed = [s for s in live if key in (s.data.input or {}) or key in s.data.taken]
        excluded = [s for s in listed if s.data.results is not None and key not in s.data.results]
        loaded = [s for s in listed if s.data.results is None]
        # What was packed or sent stays so when its session is abandoned.
        packed_in = [
            s for s in every
            if key in s.packed or (s.all_packed and (s.data.results or {}).get(key, (False,))[0])
        ]
        parcel = next(((s, s.data.parcels[key][0]) for s in every if s.data.parcels.get(key)), None)
        counts["matched"] += bool(ready or blocked or listed or packed_in or parcel)

        days = [s.packed[key] for s in packed_in if s.packed.get(key)]
        holder = next(iter(ready or packed_in), None) or (parcel[0] if parcel else None)
        row = Row(
            order=order,
            session=holder or next(iter(blocked or excluded or listed), None),
            packed=bool(packed_in),
            packed_on=min(days, default=None),
            courier=(parcel[1]["courier"] if parcel else "")
            or next((s.data.results[key][1] for s in ready if s.data.results[key][1]), ""),
            tracking=parcel[1]["tracking"] if parcel else "",
        )
        status = order.status if shop.has_status else UNFULFILLED
        if fulfilled_waits and status == FULFILLED:
            status = UNFULFILLED
        done = bool(packed_in or parcel)

        if order.cancelled or order.refunded:
            if status != FULFILLED and (ready or packed_in):
                lists[CANCELLED].append(row)
            else:
                counts["agree"] += 1
            continue
        if status not in _STATUSES:
            counts["unknown"] += 1
            continue
        if status != FULFILLED:
            mine = next(iter(ready or packed_in), None)
            ours = (mine.data.input or {}).get(key) if mine else None
            changes = _changes(order, ours) if ours is not None else ()
            if changes:
                lists[CHANGED].append(replace(row, session=mine, changes=changes))
                continue

        if status == FULFILLED:
            if not done and any(s.opened for s in ready):
                lists[SENT].append(replace(row, session=next(s for s in ready if s.opened)))
            else:
                counts["agree"] += 1
                counts["fulfilled_nowhere"] += not (done or ready or blocked or listed)
            continue
        if done:
            if row.packed_on == today:
                counts["packed_today"] += 1
            else:
                lists[OPEN].append(row)
            continue

        # Neither packed nor tracked: was it missed?
        known = ready + blocked + listed
        if (
            any(s.data.failed for s in listed)  # it may well be handled there
            or any(s.created.astimezone().date() == today or s.status == "packing" for s in known)
            or (newest is not None and newest in blocked)
        ):
            counts["agree"] += 1
        elif not known and newest is not None and order.placed and order.placed > newest.created:
            counts["came_after"] += 1
        else:
            where = (
                READY if ready else BLOCKED if blocked else EXCLUDED if excluded
                else LOADED if loaded else NOWHERE
            )
            found = next(iter(ready or blocked or excluded or loaded), None)
            lists[MISSED].append(replace(row, where=where, session=found))

    return Comparison(
        lists=lists,
        total=len(shop.orders),
        unreadable=sum(s.data.failed for s in live) + unlisted,
        **counts,
    )


def ticked_by_default(row: Row, result: Comparison) -> bool:
    """Excluded was somebody's choice, and with a session unread "In no session" may be wrong."""
    if row.where in (READY, EXCLUDED, LOADED):
        return False
    return not result.unreadable


def can_tick(row: Row) -> bool:
    """A Ready order is packed from its own session, or it ships twice."""
    return row.where != READY
