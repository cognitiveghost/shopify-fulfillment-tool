"""The order panel beside the shop page: addresses, courier links, ticks. No Qt.

An order's address is built from the Id the shop's own export carries, read from
the session's orders file. Which shop a file came from and which orders someone
ticked as checked are saved in the session, so every PC sees them.
"""

import json
import logging
import math
import os
import platform
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode

import pandas as pd

from shared.atomic_write import atomic_write_json
from shared.file_lock import locked_file
from shopify_tool.csv_utils import order_text, resolve_delimiter
from shopify_tool.session_manager import session_input_path
from shopify_tool.shipments import order_key

CHECKED_FILE = "checked_orders.json"
SHOPS_FILE = "order_shops.json"

# Which column of an export holds the shop's own id of an order.
ID_COLUMNS = {"shopify": "id", "woocommerce": "order id"}
SOURCE_COLUMN = "_source_file"  # set by csv_utils.merge_csv_files

logger = logging.getLogger(__name__)


# --- the orders file -----------------------------------------------------


def read_order_refs(session_path, config: dict | None) -> dict[str, dict] | None:
    """{order key: {"shopify": id, "woocommerce": id, "source": file name}}.

    From the session's orders file. An id that isn't all digits (Excel turns a
    long one into 6.0041E+12) is left out, so the order is searched for instead.
    "source" is the merged file's own name, else the stored input's.
    None when the file is gone or can't be read.
    """
    mappings = (config or {}).get("column_mappings", {}).get("orders", {})
    number_names = {csv for csv, name in mappings.items() if name == "Order_Number"} or {"Name"}
    setting = (config or {}).get("settings", {}).get("orders_csv_delimiter")
    try:
        path = session_input_path(session_path, "orders")
        if path is None:
            return None
        frame = pd.read_csv(
            path,
            sep=resolve_delimiter(str(path), setting, "orders"),
            dtype=str,
            encoding="utf-8-sig",
            keep_default_na=False,
        )
    except Exception:
        logger.warning("Could not read the orders file of %s", session_path, exc_info=True)
        return None

    by_lower = {str(c).strip().lower(): c for c in frame.columns}
    number_column = next((c for c in frame.columns if c in number_names), None)
    if number_column is None:
        return None
    ids = {kind: by_lower.get(name) for kind, name in ID_COLUMNS.items()}
    source = by_lower.get(SOURCE_COLUMN)

    refs: dict[str, dict] = {}
    number = ""
    for row in frame.to_dict("records"):
        # A blank number continues the order above it, as the analysis reads it.
        number = str(row[number_column]).strip() or number
        if not number:
            continue
        ref = refs.setdefault(
            order_key(order_text(number)), {"shopify": "", "woocommerce": "", "source": ""}
        )
        for kind, column in ids.items():
            value = order_text(row[column]) if column else ""
            if not ref[kind] and value.isascii() and value.isdigit():
                ref[kind] = value
        if not ref["source"]:
            # One file, no column: its stored name, so a later file asks again.
            ref["source"] = (str(row[source]).strip() if source else "") or path.name
    return refs


def order_url(shop: dict, number: str, ref: dict | None) -> tuple[str, bool]:
    """(address of `number` in `shop`, True when it is the order's own page).

    Without an id the address is the shop's order search, which only searches.
    `shop` is an entry of shops.saved_shops().
    """
    kind, address = shop["type"], shop["address"]
    order_id = (ref or {}).get(kind, "")
    number = str(number).strip()
    if kind == "shopify":
        if order_id:
            return f"{address}/orders/{order_id}", True
        return f"{address}/orders?{urlencode({'query': number})}", False
    page = f"{address}/wp-admin/admin.php?"
    if order_id:
        return page + urlencode({"page": "wc-orders", "action": "edit", "id": order_id}), True
    return page + urlencode({"page": "wc-orders", "s": number.lstrip("#")}), False


# --- courier links -------------------------------------------------------


def courier_site(courier: str) -> str:
    """"postone", "dpd" (Speedy is DPD) or "" for a courier with no link."""
    name = str(courier).strip().lower()
    if "postone" in name:
        return "postone"
    if "speedy" in name or "dpd" in name:
        return "dpd"
    return ""


def tracking_url(courier: str, tracking: str, language: str) -> str:
    """The courier's public tracking page, or "" when there is none to give."""
    site = courier_site(courier)
    number = str(tracking).strip()
    language = "bg" if language == "bg" else "en"
    if not site or not number:
        return ""
    if site == "postone":
        # PostOne's own R… numbers have no tracking page (tried once, went home).
        if number.upper().startswith("R"):
            return ""
        return f"https://postone.eu/{language}/track?{urlencode({'code': number})}"
    query = urlencode({"shipmentNumber": number})
    return f"https://www.speedy.bg/{language}/track-shipment?{query}"


# --- the session's own small files ---------------------------------------


def _read(path: Path) -> dict:
    """The file's object; {} when there is none.

    Raises OSError or ValueError when it is there and can't be read, so that a
    write never replaces what it couldn't see.
    """
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} does not hold an object")  # noqa: TRY004 (as bad JSON)
    return data


def _read_quietly(path: Path) -> dict:
    try:
        return _read(path)
    except (OSError, ValueError):
        logger.warning("Could not read %s", path, exc_info=True)
        return {}


@contextmanager
def _editing(path: Path):
    """The file's object, locked against other PCs; saved on a clean exit."""
    # Not mkdir: a session folder that is gone must fail, not come back.
    with open(path.with_name(path.name + ".lock"), "a+") as lock, locked_file(lock):
        data = _read(path)
        yield data
        atomic_write_json(path, data)


def fingerprint(lines) -> str:
    """SKU and quantity of an order, whatever the order of its lines."""
    totals: dict[str, float] = {}
    for line in lines or []:
        sku = str(line.get("SKU") or "").strip()
        try:
            quantity = float(line.get("Quantity") or 0)
        except (TypeError, ValueError):
            quantity = 0.0
        if math.isnan(quantity):
            quantity = 0.0
        totals[sku] = totals.get(sku, 0.0) + quantity
    return json.dumps(sorted(totals.items()), ensure_ascii=False)


def read_checked(session_path) -> dict:
    """{order key: {"at", "pc", "lines"}}; {} when there is none.

    Raises OSError or ValueError, so "unreadable" is never taken for "none".
    """
    return _read(Path(session_path) / CHECKED_FILE)


def is_checked(saved: dict, number: str, lines) -> bool:
    """Ticked, and the order still holds what it held then."""
    entry = saved.get(order_key(number))
    return isinstance(entry, dict) and entry.get("lines") == fingerprint(lines)


def set_checked(session_path, number: str, lines, on: bool) -> dict:
    """Tick or untick one order; return the ticks as written. Raises OSError, ValueError or FileLockError."""
    with _editing(Path(session_path) / CHECKED_FILE) as data:
        if on:
            data[order_key(number)] = {
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
                "pc": os.environ.get("COMPUTERNAME") or platform.node(),
                "lines": fingerprint(lines),
            }
        else:
            data.pop(order_key(number), None)
    return data


def read_shop_choices(session_path) -> dict:
    """{source file name: shop address}."""
    return _read_quietly(Path(session_path) / SHOPS_FILE)


def save_shop_choice(session_path, source: str, address: str) -> None:
    """Raises OSError, ValueError or FileLockError."""
    with _editing(Path(session_path) / SHOPS_FILE) as data:
        data[source] = address
