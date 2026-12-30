"""Lines a Shopify orders export says are already shipped.

The export has one status per line, "Lineitem fulfillment status". A line
marked "fulfilled" is left out of the run, so it is not packed again. A line
marked "partial" stays, because the export does not say how many of its units
went, and its order is flagged. Every other value, a blank one and a file
without the column change nothing.

A session can count the shipped lines instead (`include=True`): they then run
like any other line and are marked.
"""

from __future__ import annotations

import pandas as pd

from shopify_tool.csv_utils import normalize_sku, order_text

NO_ORDER_NUMBER = "(no order number)"
STATUS_HEADER = "lineitem fulfillment status"
SHIPPED = "fulfilled"
PARTIAL = "partial"

# Columns this adds to the lines of an order that has something shipped.
PART_SHIPPED = "Part_Shipped"  # bool: this line is marked partial
SHIPPED_BEFORE = "Shipped_Before"  # str: the order's lines that were left out
# Added only when shipped lines are counted: this line is marked fulfilled.
ALREADY_SHIPPED = "Already_Shipped"  # bool

_LINE_FIELDS = ("SKU", "Quantity", "Product_Name")


class AllFulfilled(ValueError):
    """Every order in the file is fulfilled and left out: nothing to analyse."""


class NothingLeft(str):
    """A run's failure message that is meant for the person, not only for Logs."""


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


def _statuses(df: pd.DataFrame) -> pd.Series | None:
    """Each line's status in lower case, or None for a file without the column."""
    column = next((c for c in df.columns if str(c).strip().lower() == STATUS_HEADER), None)
    if column is None:
        return None
    return df[column].astype("string").str.strip().str.lower().fillna("")


def shipped_mask(df: pd.DataFrame) -> pd.Series:
    """True for the lines marked fulfilled."""
    status = _statuses(df)
    if status is None:
        return pd.Series(False, index=df.index)
    return status.eq(SHIPPED).astype(bool)


def line_units(orders_df: pd.DataFrame, orders_mappings: dict) -> pd.DataFrame:
    """[Order_Number, SKU, Quantity, Marked] of every line with a SKU; Marked: fulfilled."""
    columns = [_column(orders_df, orders_mappings, f) for f in ("Order_Number", "SKU", "Quantity")]
    empty = pd.DataFrame(columns=["Order_Number", "SKU", "Quantity", "Marked"])
    if None in columns or _statuses(orders_df) is None:
        return empty
    lines = orders_df[columns].set_axis(["Order_Number", "SKU", "Quantity"], axis=1)
    lines["Order_Number"] = lines["Order_Number"].ffill()
    lines["Marked"] = shipped_mask(orders_df)
    lines = lines[lines["SKU"].notna() & lines["Order_Number"].notna()]
    if lines.empty:
        return empty
    return lines.assign(
        Order_Number=lines["Order_Number"].map(lambda n: order_text(str(n))),
        SKU=lines["SKU"].map(normalize_sku),
        Quantity=pd.to_numeric(lines["Quantity"], errors="coerce").fillna(0),
    )


def split_shipped(
    orders_df: pd.DataFrame, orders_mappings: dict, include: bool = False
) -> tuple[pd.DataFrame, dict | None]:
    """(the lines still to ship, what was left out or flagged).

    The second value is None when nothing is shipped or partly shipped, and the
    frame then comes back as it was:
    {"lines": left out line count,
     "orders": [{"order", "items": [label], "all": nothing left of it}],
     "partial": [order numbers with a partial line]}

    With `include` no line is left out: the shipped ones are marked, and the
    report has "counted": True.
    """
    status = _statuses(orders_df)
    order_col = _column(orders_df, orders_mappings, "Order_Number")
    if status is None or order_col is None:
        return orders_df, None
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
    line_columns = {sku_col, name_col, qty_col}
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
    firsts, heirs = [], []  # an order whose first line leaves, and who gets its fields
    for key, rows in keys.groupby(keys, sort=False).groups.items():
        gone = [i for i in rows if shipped[i]]
        kept = [i for i in rows if not shipped[i]]
        if any(partial[i] for i in rows):
            flagged.append(key or NO_ORDER_NUMBER)
        if not gone:
            continue
        items = [_label(df.loc[i], sku_col, name_col, qty_col) for i in gone]
        report.append({"order": key or NO_ORDER_NUMBER, "items": items, "all": not kept})
        if include or not kept:
            continue
        before.loc[kept] = ", ".join(items)
        # Shopify writes an order's own fields on its first line only.
        if shipped[rows[0]]:
            firsts.append(rows[0])
            heirs.append(kept[0])

    # Column by column: cell by cell takes seconds on a large export.
    for column in order_columns if heirs else []:
        have, give = df[column].iloc[heirs], df[column].iloc[firsts]
        take = [
            _blank(h) and not _blank(g) for h, g in zip(have, give, strict=True)
        ]
        if any(take):
            targets = [i for i, t in zip(heirs, take, strict=True) if t]
            df.loc[targets, column] = give[take].to_numpy()

    part.loc[partial] = True
    df[PART_SHIPPED] = part
    df[SHIPPED_BEFORE] = before
    found = {"lines": int(shipped.sum()), "orders": report, "partial": flagged}
    if include:
        df[ALREADY_SHIPPED] = shipped
        return df, {**found, "counted": True}
    return df[~shipped].reset_index(drop=True), found
