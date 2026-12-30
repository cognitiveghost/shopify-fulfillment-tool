"""One order as the shop has it, against our lines of it. No Qt.

The shop's answer is the order's JSON as its signed-in admin serves it
(ADR 0026). It also holds the customer's details: `read_order` keeps the SKU,
name and units of each line and two order flags, and nothing else leaves it.

A match is only reported when every line on both sides could be counted.
"""

import json
import math
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import pandas as pd

from shopify_tool import shops
from shopify_tool.csv_utils import normalize_sku
from shopify_tool.set_decoder import decode_sets_in_orders
from shopify_tool.shipments import order_key

# Why there is no answer, beside shops.SIGN_IN and its kind.
UNREADABLE = "unreadable"
NOT_FOUND = "not_found"

SAME, DIFFERS, UNSURE = "same", "differs", "unsure"

# Notes on a result. All but PARTLY keep it from being SAME.
FULFILLED, PARTLY, CANCELLED, NOT_WAITING = "fulfilled", "partly", "cancelled", "not_waiting"
_DOUBTS = {FULFILLED, CANCELLED, NOT_WAITING}


def order_json_url(shop: dict, order_id: str) -> str:
    return f"{shop['address']}/orders/{order_id}.json"


def read_order(expected: str, url: str, text: str, order_id: str, number: str) -> shops.Outcome | None:
    """What the loaded page says, or None while it says nothing yet."""
    if shops.is_sign_in_url(url):
        return shops.Outcome(error=shops.SIGN_IN)
    parts, want = urlsplit(url), urlsplit(expected)
    if (parts.hostname, parts.path) != (want.hostname, want.path):
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    order = _kept(data, order_id, number)
    return shops.Outcome(order=order) if order else shops.Outcome(error=UNREADABLE)


def _units(value) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _kept(data, order_id: str, number: str) -> dict | None:
    """{"status", "cancelled", "lines"} of exactly this order, else None."""
    if isinstance(data, dict) and isinstance(data.get("order"), dict):
        data = data["order"]
    if not isinstance(data, dict):
        return None
    if str(data.get("id")) != str(order_id):
        return None
    if order_key(str(data.get("name") or "")) != order_key(number):
        return None
    status = data.get("fulfillment_status")
    items = data.get("line_items")
    if status not in (None, "partial", "fulfilled") or not isinstance(items, list) or not items:
        return None
    lines = []
    for item in items:
        if not isinstance(item, dict):
            return None
        current = _units(item.get("current_quantity"))
        left = _units(item.get("fulfillable_quantity"))
        if current is None or left is None:
            return None
        lines.append(
            {
                "sku": normalize_sku(item.get("sku")),
                "name": str(item.get("title") or item.get("name") or ""),
                "current": current,
                "left": left,
            }
        )
    return {"status": status, "cancelled": bool(data.get("cancelled_at")), "lines": lines}


@dataclass(frozen=True)
class Comparison:
    state: str  # SAME, DIFFERS or UNSURE
    rows: list = field(default_factory=list)  # (sku, shop units, our units)
    notes: list = field(default_factory=list)  # FULFILLED, PARTLY, CANCELLED, NOT_WAITING
    no_sku: list = field(default_factory=list)  # names of lines that couldn't be counted


def compare(order: dict, ours: list, set_decoders: dict) -> Comparison:
    """`order` is read_order's; `ours` are the Results lines of the order.

    The units on the order are compared. A partly fulfilled order is compared
    by what is left to send, unless the session counts shipped lines. Units the
    shop no longer waits to send, and that we didn't know went, are a doubt.
    """
    shipped = [line for line in ours if line.get("Already_Shipped") is True]
    partly = order["status"] == "partial" and not shipped
    notes = []
    if order["status"] == "fulfilled":
        notes.append(FULFILLED)
    elif partly:
        notes.append(PARTLY)
    elif _sent_unknown(order, shipped, set_decoders):
        notes.append(NOT_WAITING)
    if order["cancelled"]:
        notes.append(CANCELLED)

    uncounted: list[str] = []
    shop_lines = []
    for line in order["lines"]:
        units = line["left" if partly else "current"]
        if not units:
            continue
        if line["sku"]:
            shop_lines.append((line["sku"], units))
        else:
            uncounted.append(line["name"] or "?")
    theirs = _totals(_split_sets(shop_lines, set_decoders))

    mine_lines = []
    for line in ours:
        sku = normalize_sku(line.get("SKU"))
        try:
            units = float(line.get("Quantity"))
        except (TypeError, ValueError):
            units = math.nan
        if not sku or line.get("Has_SKU") is False or not math.isfinite(units):
            uncounted.append(str(line.get("Product_Name") or sku or "?"))
        else:
            mine_lines.append((sku, units))
    mine = _totals(mine_lines)

    rows = [
        (sku, _number(theirs.get(sku, 0)), _number(mine.get(sku, 0)))
        for sku in sorted(theirs.keys() | mine.keys())
        if theirs.get(sku, 0) != mine.get(sku, 0)
    ]
    if rows:
        state = DIFFERS
    elif uncounted or _DOUBTS.intersection(notes):
        state = UNSURE
    else:
        state = SAME
    return Comparison(state, rows, notes, uncounted)


def _sent_unknown(order: dict, shipped: list, set_decoders: dict) -> bool:
    """The shop waits to send fewer units than are on the order, by more than
    our lines marked already shipped account for."""
    gone = [
        (line["sku"], line["current"] - line["left"])
        for line in order["lines"] if line["left"] < line["current"]
    ]
    if not gone:
        return False
    known = _totals(
        (normalize_sku(line.get("SKU")), line.get("Quantity") or 0) for line in shipped
    )
    return any(
        units > known.get(sku, 0)
        for sku, units in _totals(_split_sets(gone, set_decoders)).items()
    )


def _split_sets(lines: list, set_decoders: dict) -> list:
    """The shop sells sets; our lines hold their parts."""
    if not lines or not set_decoders:
        return lines
    frame = decode_sets_in_orders(pd.DataFrame(lines, columns=["SKU", "Quantity"]), set_decoders)
    return list(zip(frame["SKU"], frame["Quantity"], strict=True))


def _totals(lines) -> dict:
    totals: dict[str, float] = {}
    for sku, units in lines:
        if units:
            totals[sku] = totals.get(sku, 0) + float(units)
    return totals


def _number(value):
    return int(value) if float(value).is_integer() else value
