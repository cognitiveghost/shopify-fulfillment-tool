"""Which SKUs keep orders blocked, and how many units would free them.

A read-only view over the analysis frame and the orders' verdicts, for the
Results page's "Short SKUs" tab. Nothing here is stored or written back.
"""

import pandas as pd

from shopify_tool import stock_ledger

# The note's stock reasons. What an order is short of is read off Stock left
# instead, so the tab follows every edit; the note only says what else is wrong.
_STOCK_CODES = ("short", "out_of_stock")


def _number(value):
    """A quantity as int where it is whole: 3, not 3.0."""
    value = float(value)
    return int(value) if value.is_integer() else value


def _text(value) -> str:
    return "" if value is None or pd.isna(value) else str(value).strip()


def _names(rows, sku) -> dict:
    """{SKU: product name}. The stock file's name first: a set's component
    lines carry the set's name as their Product_Name."""
    component = (
        rows["Is_Set_Component"].fillna(False).astype(bool)
        if "Is_Set_Component" in rows.columns
        else pd.Series(False, index=rows.index)
    )
    names: dict = {}
    for column, usable in (
        ("Warehouse_Name", None),
        ("Product_Name", ~component),
        ("Product_Name", None),
    ):
        if column not in rows.columns:
            continue
        for i, (key, value) in enumerate(zip(sku, rows[column])):
            if usable is not None and not usable.iat[i]:
                continue
            if _text(value) not in ("", "N/A"):
                names.setdefault(key, _text(value))
    return names


def short_skus(df, orders) -> list | None:
    """One row per SKU that keeps at least one order blocked, worst first.

    `df` is the analysis frame; `orders` the order payload, one dict per order
    with Order_Number, Order_Fulfillment_Status, Customer and Verdict. None
    means the session has no stock numbers, so there is nothing to show.

    An order is short of a SKU when it needs more than is left now, which is
    what "Mark ready" checks. Ordered counts every line of the SKU, in stock is
    the opening stock, and short is what the two differ by.
    """
    needed = {"Order_Number", "SKU", "Quantity", "Stock", "Final_Stock"}
    if df is None or df.empty or not needed <= set(df.columns):
        return None
    rows = df[stock_ledger.sku_lines(df)]
    left = stock_ledger.stock_left(df)  # listed SKUs only
    if not left:
        return None

    sku = rows["SKU"]
    quantity = pd.to_numeric(rows["Quantity"], errors="coerce")
    quantity = quantity.where(~stock_ledger.invalid_quantity(quantity), 0)
    ordered = quantity.groupby(sku).sum()
    opening = pd.to_numeric(rows.groupby(sku)["Stock"].first(), errors="coerce").fillna(0)
    names = _names(rows, sku)
    needs = stock_ledger.needs_by_order(df)

    blocked: dict = {}
    for order in orders:
        if order.get("Order_Fulfillment_Status") == stock_ledger.FULFILLABLE:
            continue
        wanted = needs.get(str(order.get("Order_Number")).strip(), {})
        missing, other = [], 0
        for name, need in wanted.items():
            if pd.isna(need):  # a quantity no run could ship
                other += 1
            elif name in left and need > 0 and need > left[name]:
                missing.append(name)
        for problem in (order.get("Verdict") or {}).get("problems") or []:
            code = problem["code"]
            if code in _STOCK_CODES:
                # Not in the stock file: the run held the order over it, though
                # it is no shortage this list can ask the client for.
                other += problem["sku"] in wanted and problem["sku"] not in left
            elif code != "invalid_quantity":  # counted above, off the line itself
                other += 1
        for name in missing:
            blocked.setdefault(name, []).append(
                {
                    "number": order.get("Order_Number"),
                    "customer": _text(order.get("Customer")),
                    "quantity": _number(wanted[name]),
                    "only": len(missing) == 1 and not other,
                }
            )

    out = [
        {
            "sku": str(name),
            "product": names.get(name, ""),
            "ordered": _number(ordered[name]),
            "stock": _number(opening[name]),
            "short": _number(max(0.0, float(ordered[name] - opening[name]))),
            "blocked": len(found),
            "only": sum(o["only"] for o in found),
            "orders": found,
        }
        for name, found in blocked.items()
    ]
    return sorted(out, key=lambda row: (-row["only"], -row["blocked"], row["sku"]))


def unlisted_blockers(df, orders) -> dict | None:
    """The blocked orders a run held over SKUs the stock file doesn't list.

    No list can ask the client for those, so they are no rows; the tab says so
    beside them. {"orders": count, "skus": [...]}, or None when there are none.
    """
    if df is None or df.empty or not {"SKU", "Stock", "Final_Stock"} <= set(df.columns):
        return None
    left = stock_ledger.stock_left(df)
    needs = stock_ledger.needs_by_order(df)
    held, skus = 0, set()
    for order in orders:
        if order.get("Order_Fulfillment_Status") == stock_ledger.FULFILLABLE:
            continue
        wanted = needs.get(str(order.get("Order_Number")).strip(), {})
        names = {
            str(p["sku"])
            for p in (order.get("Verdict") or {}).get("problems") or []
            if p["code"] in _STOCK_CODES and p["sku"] in wanted and p["sku"] not in left
        }
        held += bool(names)
        skus |= names
    return {"orders": held, "skus": sorted(skus)} if held else None
