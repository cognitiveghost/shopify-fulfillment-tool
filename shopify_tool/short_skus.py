"""Which SKUs keep orders blocked, and how many units would free them.

A read-only view over the analysis frame and the orders' verdicts, for the
Results page's "Short SKUs" tab. Nothing here is stored or written back.
"""

import pandas as pd

from shopify_tool import stock_ledger

_STOCK_CODES = ("short", "out_of_stock")


def _number(value):
    """A quantity as int where it is whole: 3, not 3.0."""
    value = float(value)
    return int(value) if value.is_integer() else value


def _text(value) -> str:
    return "" if value is None or pd.isna(value) else str(value).strip()


def short_skus(df, orders) -> list | None:
    """One row per SKU that keeps at least one order blocked, worst first.

    `df` is the analysis frame; `orders` the order payload, one dict per order
    with Order_Number, Order_Fulfillment_Status, Customer and Verdict. None
    means the session has no stock numbers, so there is nothing to show.

    Ordered counts every line of the SKU, in stock is the opening stock, and
    short is what the two differ by: an order's own "have" is only what was
    left at its turn, so it is never shown as stock.
    """
    needed = {"Order_Number", "SKU", "Quantity", "Stock", "Final_Stock"}
    if df is None or df.empty or not needed <= set(df.columns):
        return None
    rows = df[stock_ledger.sku_lines(df)]
    listed = rows["Final_Stock"].notna().groupby(rows["SKU"].astype(str)).any()
    if not listed.any():
        return None

    sku = rows["SKU"].astype(str)
    quantity = pd.to_numeric(rows["Quantity"], errors="coerce").fillna(0)
    ordered = quantity.groupby(sku).sum()
    order_key = rows["Order_Number"].astype(str).str.strip()
    wanted = quantity.groupby([order_key, sku]).sum().to_dict()
    opening = pd.to_numeric(rows.groupby(sku)["Stock"].first(), errors="coerce").fillna(0)
    names = {}
    for column in ("Product_Name", "Warehouse_Name"):
        if column in rows.columns:
            for key, name in zip(sku, rows[column]):
                if _text(name):
                    names.setdefault(key, _text(name))

    blocked: dict[str, list] = {}
    for order in orders:
        if order.get("Order_Fulfillment_Status") == stock_ledger.FULFILLABLE:
            continue
        key = str(order.get("Order_Number")).strip()
        live, missing = 0, []
        for problem in (order.get("Verdict") or {}).get("problems") or []:
            if problem["code"] not in _STOCK_CODES:
                live += 1
                continue
            name = str(problem["sku"])
            # Edited since the run: it no longer asks for more than it had.
            if wanted.get((key, name), 0) <= problem.get("have", 0):
                continue
            live += 1
            if listed.get(name, False):
                missing.append(name)
        for name in dict.fromkeys(missing):
            blocked.setdefault(name, []).append(
                {
                    "number": order.get("Order_Number"),
                    "customer": _text(order.get("Customer")),
                    "quantity": _number(wanted[(key, name)]),
                    "only": live == 1,
                }
            )

    out = [
        {
            "sku": name,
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
