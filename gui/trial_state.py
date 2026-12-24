"""What a test session draws (PR F): the sentences and the two page payloads. No Qt."""

from __future__ import annotations

from math import ceil

from shared.i18n import _
from shopify_tool import trial_run

_DASH = "—"


def column_title(source: str) -> str:
    return _("Stock memory") if source == trial_run.MEMORY else _("Stock file")


def field_text(row: dict, typed: dict) -> str:
    """What a row's field shows: the typed text, else the unchanged number."""
    if row["sku"] in typed:
        return typed[row["sku"]]
    return "" if row["stock"] is None else str(row["stock"])


def enough_for_all(rows: list, typed: dict) -> dict:
    """`typed` with every short SKU raised to what is ordered."""
    numbers, _bad = trial_run.read_numbers(rows, typed, trial_run.FILE)
    out = dict(typed)
    for row in rows:
        have = numbers.get(row["sku"], row["stock"])
        if have is None or have < row["ordered"]:
            out[row["sku"]] = str(ceil(row["ordered"]))
    return out


def run_reason(rows: list, typed: dict, source: str) -> str:
    """Why Run test can't run, naming the SKU; "" when it can."""
    _numbers, bad = trial_run.read_numbers(rows, typed, source)
    if not bad:
        return ""
    if len(bad) == 1:
        return _("{sku} needs a whole number from 0.", sku=bad[0])
    return _(
        "{sku} and {count} more SKUs need a whole number from 0.", sku=bad[0], count=len(bad) - 1
    )


def hand_line(rows: list, typed: dict, source: str) -> str:
    numbers, _bad = trial_run.read_numbers(rows, typed, source)
    return _("Numbers set by hand: {count}", count=len(numbers))


def rows_payload(rows: list, typed: dict, source: str) -> list:
    numbers, bad = trial_run.read_numbers(rows, typed, source)
    out = []
    for row in rows:
        sku, stock = row["sku"], row["stock"]
        caption = [row["product"]] if row["product"] else []
        caption.append(_("{count} ordered", count=row["ordered"]))
        if sku in numbers and stock is not None:
            caption.append(
                _("memory says {stock}", stock=stock)
                if source == trial_run.MEMORY
                else _("file says {stock}", stock=stock)
            )
        out.append(
            {
                "sku": sku,
                "product": row["product"],
                "ordered": str(row["ordered"]),
                "file": _DASH if stock is None else str(stock),
                "low": stock is not None and stock < row["ordered"],
                "value": field_text(row, typed),
                "bad": sku in bad and sku in typed,
                "caption": ", ".join(caption),
            }
        )
    return out


def unlisted_note(rows: list, source: str) -> str:
    """Said above the table when some ordered SKU has no stock number at all."""
    if source == trial_run.NONE or all(row["stock"] is not None for row in rows):
        return ""
    return _(
        "A SKU with a dash is not in the stock. Left empty, it blocks its orders, "
        "as in a real run."
    )


def banner_counts(ready: int, baseline_ready: int, changes: dict) -> tuple[str, str]:
    """("49 Ready, was 39", "12 orders became Ready, 2 became Blocked")."""
    became = sum(changes.values())
    return (
        _("{ready} Ready, was {before}", ready=ready, before=baseline_ready),
        _(
            "Orders that became Ready: {ready}, Blocked: {blocked}",
            ready=became,
            blocked=len(changes) - became,
        ),
    )
