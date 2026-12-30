"""What the Reports page reads from a session folder. Reads only, writes nothing.

Orders come from analysis/current_state.pkl, which holds the edits made on
Results, and from analysis_data.json when there is no saved state (edits never
rewrite that file). Tracking comes from shipments.csv, packing times from each
list's session_summary.json.
"""

import io
import json
import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from shopify_tool import session_state
from shopify_tool.core import build_packing_orders
from shopify_tool.shipments import FILE_NAME as SHIPMENTS_FILE
from shopify_tool.shipments import order_key, read_tracked_order_keys
from shopify_tool.stock_ledger import NOT_FULFILLABLE

logger = logging.getLogger(__name__)

SUMMARY_FILE = "session_summary.json"
# pandas swaps the process's warning filters while it works, both in read_pickle
# and in ordinary column operations. Two threads at once can leave them swapped:
# every warning off until restart.
_PANDAS = threading.Lock()


@dataclass(frozen=True)
class Order:
    number: str  # as the session wrote it
    key: str
    ready: bool
    courier: str
    items: int
    skus: tuple  # ((sku or "", product name, quantity), ...), one per product


@dataclass(frozen=True)
class Packed:
    """One order of a finished list."""

    key: str
    seconds: float | None
    worker: str
    items: int


@dataclass(frozen=True)
class PackingList:
    seconds: float  # the list's own duration, idle time taken out
    orders: tuple  # of Packed


@dataclass(frozen=True)
class Details:
    orders: tuple = ()
    tracked: frozenset = frozenset()
    lists: tuple = ()  # the finished lists
    unfinished: bool = False  # a list was ended with orders left
    failed: bool = False  # a file is there and couldn't be read


def _count(value) -> int:
    try:
        return max(int(float(value)), 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _order(row: dict) -> Order | None:
    number = str(row.get("order_number") or row.get("Order_Number") or "").strip()
    if not number:
        return None
    skus: dict = {}
    units = 0
    for item in row.get("items") or []:
        quantity = _count(item.get("quantity"))
        units += quantity
        sku = str(item.get("sku") or "").strip()
        if sku.lower() in ("nan", "no_sku"):
            sku = ""  # the placeholder is not a product: unrelated lines share it
        name = str(item.get("product_name") or "").strip()
        key = (sku, "" if sku else name)
        if any(key):
            first, so_far = skus.get(key, (name, 0))
            skus[key] = (first, so_far + quantity)
    return Order(
        number=number,
        key=order_key(number),
        ready=(row.get("order_fulfillment_status") or row.get("status")) != NOT_FULFILLABLE,
        courier=str(row.get("courier") or row.get("shipping_provider") or "").strip(),
        items=units,
        skus=tuple((sku, name, quantity) for (sku, _name), (name, quantity) in skus.items()),
    )


def _read_orders(analysis: Path) -> tuple:
    """The session's orders as Results has them, or as the run wrote them."""
    try:
        # No exists() first: that is one more round trip to the share. The bytes
        # are fetched outside the lock, so the waiting still overlaps.
        saved = (analysis / session_state.STATE_FILE).read_bytes()
        with _PANDAS:
            state = pd.read_pickle(io.BytesIO(saved))
            rows = build_packing_orders(state)
    except FileNotFoundError:
        try:
            with open(analysis / "analysis_data.json", encoding="utf-8-sig") as f:
                data = json.load(f)
        except FileNotFoundError:
            return ()
        rows = data if isinstance(data, list) else data["orders"]
    return tuple(order for row in rows if (order := _order(row)) is not None)


def _summary_paths(session_path: Path) -> list[Path]:
    packing = session_path / "packing"
    try:
        with os.scandir(packing) as entries:
            names = sorted(e.name for e in entries if e.is_dir())
    except FileNotFoundError:
        return []
    return [packing / name / SUMMARY_FILE for name in names]


def _read_list(path: Path) -> tuple[PackingList | None, bool]:
    """(the finished list, whether it was ended unfinished)."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None, False  # still being packed
    rows = data.get("orders") or []
    if _count(data.get("completed_orders")) < _count(data.get("total_orders")):
        return None, True
    ended_by = str(data.get("worker_name") or "")
    orders = []
    for row in rows:
        seconds = row.get("duration_seconds")
        orders.append(Packed(
            key=order_key(row.get("order_number") or ""),
            seconds=float(seconds) if isinstance(seconds, (int, float)) and seconds > 0 else None,
            # As packing-tool's orders_by_worker: no worker of its own, whoever ended the list.
            worker=str(row.get("worker_name") or "") if row.get("worker_id") else ended_by,
            items=_count(row.get("items_count")),
        ))
    seconds = data.get("duration_seconds")
    seconds = float(seconds) if isinstance(seconds, (int, float)) else 0.0
    return PackingList(max(seconds, 0.0), tuple(orders)), False


def _listed(folder) -> dict:
    """{name: entry} of one folder; empty when it can't be listed."""
    try:
        with os.scandir(folder) as entries:
            return {os.path.normcase(e.name): e for e in entries}
    except OSError:
        return {}


def stamp(session_path) -> tuple:
    """Changes when any file read_details reads has changed.

    Sizes and times come from folder listings: on the share a listing costs less
    than one stat, and Windows sends every file's size and time with it.
    """
    root = _listed(session_path)
    analysis = _listed(root["analysis"].path) if "analysis" in root else {}
    lists = _listed(root["packing"].path) if "packing" in root else {}
    entries = [analysis.get(os.path.normcase(name)) for name in (session_state.STATE_FILE, "analysis_data.json")]
    entries.append(root.get(os.path.normcase(SHIPMENTS_FILE)))
    entries += [
        _listed(lists[name].path).get(os.path.normcase(SUMMARY_FILE))
        for name in sorted(lists)
        if lists[name].is_dir()
    ]
    found = []
    for entry in entries:
        if entry is None:
            continue
        try:
            info = entry.stat()
        except OSError:
            continue
        found.append((entry.path, info.st_mtime_ns, info.st_size))
    return tuple(found)


def read_details(session_path) -> Details:
    """Everything the reports need from one session. Never raises."""
    root = Path(session_path)
    failed = unfinished = False
    orders: tuple = ()
    lists = []
    try:
        orders = _read_orders(root / "analysis")
    except Exception:
        logger.warning("Reports: the orders of %s couldn't be read", root, exc_info=True)
        failed = True
    try:
        for path in _summary_paths(root):
            try:
                found, part = _read_list(path)
            except Exception:
                logger.warning("Reports: %s couldn't be read", path, exc_info=True)
                failed = True
                continue
            unfinished = unfinished or part
            if found is not None:
                lists.append(found)
    except OSError:
        logger.warning("Reports: the packing folder of %s couldn't be read", root, exc_info=True)
        failed = True
    tracked: set = set()
    try:
        tracked = read_tracked_order_keys(root)
    except Exception:
        # Not "no tracking": a failed session is read again next time.
        logger.warning("Reports: the tracking of %s couldn't be read", root, exc_info=True)
        failed = True
    return Details(orders, frozenset(tracked), tuple(lists), unfinished, failed)
