"""Lines a Shopify orders export says are already shipped.

The export has one status per line, "Lineitem fulfillment status". A line
marked "fulfilled" is left out of the run, so it is not packed again. A line
marked "partial" stays, because the export does not say how many of its units
went, and its order is flagged. Every other value, a blank one and a file
without the column change nothing.
"""

from __future__ import annotations

import pandas as pd

from shopify_tool.csv_utils import order_text

STATUS_HEADER = "lineitem fulfillment status"
SHIPPED = "fulfilled"
PARTIAL = "partial"

# Columns this adds to the lines of an order that has something shipped.
PART_SHIPPED = "Part_Shipped"  # bool: this line is marked partial
SHIPPED_BEFORE = "Shipped_Before"  # str: the order's lines that were left out

_LINE_FIELDS = ("SKU", "Quantity", "Product_Name")


def _column(df: pd.DataFrame, mappings: dict, internal: str) -> str | None:
    """The frame's header for an internal field, mapped or already renamed."""
    for header, name in mappings.items():
        if name == internal and header in df.columns:
            return header
    return internal if internal in df.columns else None


def _blank(value) -> bool:
    return pd.isna(value) or str(value).strip() == ""


def _label(row, sku_col, name_col, qty_col) -> str:
    what = next(
        (str(row[c]).strip() for c in (sku_col, name_col) if c and not _blank(row[c])), "?"
    )
    if not qty_col or _blank(row[qty_col]):
        return what
    number = pd.to_numeric(row[qty_col], errors="coerce")
    quantity = int(number) if pd.notna(number) and number == int(number) else row[qty_col]
    return f"{what} ×{quantity}"


def split_shipped(orders_df: pd.DataFrame, orders_mappings: dict) -> tuple[pd.DataFrame, dict | None]:
    """(the lines still to ship, what was left out or flagged).

    The second value is None when nothing is shipped or partly shipped, and the
    frame then comes back as it was:
    {"lines": left out line count,
     "orders": [{"order", "items": [label], "all": nothing left of it}],
     "partial": [order numbers with a partial line]}
    """
    status_col = next(
        (c for c in orders_df.columns if str(c).strip().lower() == STATUS_HEADER), None
    )
    order_col = _column(orders_df, orders_mappings, "Order_Number")
    if status_col is None or order_col is None:
        return orders_df, None
    status = orders_df[status_col].astype("string").str.strip().str.lower().fillna("")
    shipped = status.eq(SHIPPED).astype(bool)
    partial = status.eq(PARTIAL).astype(bool)
    if not (shipped.any() or partial.any()):
        return orders_df, None

    df = orders_df.reset_index(drop=True)
    shipped, partial = shipped.reset_index(drop=True), partial.reset_index(drop=True)
    # Filled before lines go: a line without a number belongs to the one above,
    # which may be the one leaving.
    df[order_col] = df[order_col].ffill()

    sku_col, name_col, qty_col = (
        _column(df, orders_mappings, f) for f in ("SKU", "Product_Name", "Quantity")
    )
    line_columns = {sku_col, name_col, qty_col, status_col}
    order_columns = [
        c for c in df.columns
        if c not in line_columns and c not in _LINE_FIELDS
        and not str(c).lower().startswith(("lineitem", "vendor"))
    ]

    keys = df[order_col].map(lambda n: "" if pd.isna(n) else order_text(str(n)))
    part = pd.Series(False, index=df.index)
    before = pd.Series("", index=df.index, dtype=object)
    report: list[dict] = []
    flagged: list[str] = []
    for key, rows in keys.groupby(keys, sort=False).groups.items():
        gone = [i for i in rows if shipped[i]]
        kept = [i for i in rows if not shipped[i]]
        if any(partial[i] for i in rows):
            flagged.append(key)
        if not gone:
            continue
        items = [_label(df.loc[i], sku_col, name_col, qty_col) for i in gone]
        report.append({"order": key, "items": items, "all": not kept})
        if not kept:
            continue
        before.loc[kept] = ", ".join(items)
        # Shopify writes an order's own fields on its first line only.
        first, heir = rows[0], kept[0]
        if shipped[first] and key:
            for column in order_columns:
                if _blank(df.at[heir, column]) and not _blank(df.at[first, column]):
                    df.at[heir, column] = df.at[first, column]

    part.loc[partial] = True
    df[PART_SHIPPED] = part
    df[SHIPPED_BEFORE] = before
    found = {"lines": int(shipped.sum()), "orders": report, "partial": flagged}
    return df[~shipped].reset_index(drop=True), found
