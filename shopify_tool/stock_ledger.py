"""Order status and Stock left, derived from the analysis frame.

The only place two rules live (spec 2026-09-25 bundle 1 §2, ADR 0010):

R1  An order is fulfillable when every one of its SKU lines is Fulfillable.
    An order with no SKU lines follows all of its lines.
R2  Stock left = opening Stock - the SKU lines of fulfillable orders, per
    listed SKU. A SKU whose Final_Stock is null on every row is unlisted
    (missing from the stock file): it stays null and never blocks.
R3  Every SKU line of a fulfillable order owns its lots (ADR 0015), derived
    by analysis.with_lots from the session's opening lots after every change.
    On output, Quantity is the truth and Lot_Details only labels it (ADR 0014):
    each line's own lots are walked with its Quantity, clipping each; what is
    left over has no lot label. lot_parts() is the only reader.

Edit verbs write rows and statuses, then call with_stock_left. They never
adjust Final_Stock themselves.
"""

import pandas as pd

FULFILLABLE = "Fulfillable"
NOT_FULFILLABLE = "Not Fulfillable"

# analysis.py writes both into System_note; gui/orders_view.py parses them.
BLOCKER_PREFIX = "Cannot fulfill: "
NO_SKU_SUFFIX = " [NO_SKU]"


def append_blocker(note, part: str) -> str:
    """Add one reason to a System_note, in the run's own format.

    `Cannot fulfill: <part>; <part>` (analysis.add_fulfillment_reason), after
    any other note, before a trailing ` [NO_SKU]`. A part already there is
    not repeated, so re-applying rules changes nothing.
    """
    text = "" if note is None or pd.isna(note) else str(note)
    # The run writes a bare "[NO_SKU]" when the note was empty.
    suffix = NO_SKU_SUFFIX if text.endswith(NO_SKU_SUFFIX.lstrip()) else ""
    text = text.removesuffix(NO_SKU_SUFFIX.lstrip()).rstrip()
    _, sep, tail = text.partition(BLOCKER_PREFIX)
    if sep:
        if part in tail.split("; "):
            return text + suffix
        return f"{text}; {part}{suffix}"
    joined = f"{text}; " if text else ""
    return f"{joined}{BLOCKER_PREFIX}{part}{suffix}"

_LEDGER_COLUMNS = {"SKU", "Stock", "Final_Stock"}


def _key(value) -> str:
    return str(value).strip()


def _keys(df: pd.DataFrame) -> pd.Series:
    # A null order number stays null under astype(str) in current pandas, and
    # groupby drops null keys: give those rows a key of their own.
    return df["Order_Number"].astype(str).str.strip().fillna("")


def _sku_lines(df: pd.DataFrame) -> pd.Series:
    if "Has_SKU" in df.columns:
        return df["Has_SKU"].fillna(False).astype(bool)
    if "SKU" in df.columns:
        return df["SKU"].notna() & (df["SKU"].astype(str) != "NO_SKU")
    return pd.Series(True, index=df.index)


def _has_ledger(df) -> bool:
    return df is not None and not df.empty and _LEDGER_COLUMNS <= set(df.columns)


def fulfillable_orders(df) -> set:
    """R1: the order numbers (str, stripped) of the fulfillable orders."""
    if df is None or df.empty or "Order_Fulfillment_Status" not in df.columns:
        return set()
    keys = _keys(df)
    sku = _sku_lines(df)
    deciding = sku | ~sku.groupby(keys).transform("any")
    blocked = (deciding & df["Order_Fulfillment_Status"].ne(FULFILLABLE)).groupby(keys).any()
    return set(blocked.index[~blocked])


def in_fulfillable_order(df) -> pd.Series:
    """Row mask: the rows whose order is fulfillable under R1."""
    return _keys(df).isin(fulfillable_orders(df))


def is_fulfillable(df, order_number) -> bool:
    return _key(order_number) in fulfillable_orders(df)


def unlisted_skus(df, order_numbers) -> list[str]:
    """The SKUs on these orders' SKU lines that the stock file doesn't list.

    A SKU is unlisted when no row of it has a Final_Stock (AUDIT-09-O3).
    Sorted; [] when the frame has no ledger columns.
    """
    if not _has_ledger(df):
        return []
    listed = df["Final_Stock"].notna().groupby(df["SKU"]).any()
    wanted = _keys(df).isin({_key(o) for o in order_numbers}) & _sku_lines(df)
    return sorted({str(sku) for sku in df.loc[wanted, "SKU"] if not listed.get(sku, False)})


def drawing_rows(df) -> pd.Series:
    """Row mask: the SKU lines of fulfillable orders, the rows R2 draws from."""
    if df is None or df.empty or "Order_Fulfillment_Status" not in df.columns:
        return pd.Series(False, index=getattr(df, "index", None), dtype=bool)
    return _sku_lines(df) & in_fulfillable_order(df)


def stock_left(df, excluding=None) -> dict:
    """R2 per listed SKU. `excluding`: an order whose own draw is released."""
    if not _has_ledger(df):
        return {}
    rows = df[_sku_lines(df)]
    by_sku = rows["SKU"]
    listed = rows["Final_Stock"].notna().groupby(by_sku).any()
    opening = pd.to_numeric(rows.groupby("SKU")["Stock"].first(), errors="coerce").fillna(0)
    drawing = _keys(rows).isin(fulfillable_orders(df))
    if excluding is not None:
        drawing &= _keys(rows) != _key(excluding)
    # sum() skips a quantity that is not a number: such a line draws nothing
    # (its order is never claimed, see _needs_by_order).
    qty = pd.to_numeric(rows["Quantity"], errors="coerce").where(drawing, 0)
    left = (opening - qty.groupby(by_sku).sum())[listed]
    return {sku: float(v) for sku, v in left.items()}


def _invalid_quantity(qty):
    return qty.isna() | (qty < 0) | (qty % 1 > 0)


def bad_quantity_skus(df, order_number) -> list:
    """SKUs of this order whose quantity no run could ship."""
    rows = df[_sku_lines(df)]
    rows = rows[_keys(rows) == _key(order_number)]
    qty = pd.to_numeric(rows["Quantity"], errors="coerce")
    return list(dict.fromkeys(rows["SKU"][_invalid_quantity(qty)]))


def _needs_by_order(df) -> dict:
    """{order key: {SKU: quantity}} for the SKU lines, in one pass."""
    rows = df[_sku_lines(df)]
    qty = pd.to_numeric(rows["Quantity"], errors="coerce")
    groups = [_keys(rows), rows["SKU"]]
    # A quantity that is not a whole number, or is negative, is no quantity: the
    # need stays NaN, and _short never lets such a line be covered.
    invalid = _invalid_quantity(qty).groupby(groups, sort=False).any()
    needs = {}
    for (order, sku), q in qty.groupby(groups, sort=False).sum().items():
        needs.setdefault(order, {})[sku] = float("nan") if invalid[(order, sku)] else q
    return needs


def _short(needs: dict, left: dict) -> list:
    return [
        sku
        for sku, need in needs.items()
        if pd.isna(need) or (sku in left and need > 0 and need > left[sku])
    ]


def shortfall(df, order_number) -> list:
    """SKUs Stock left can't cover for this order, its own draw released."""
    if not _has_ledger(df):
        return []
    needs = _needs_by_order(df).get(_key(order_number), {})
    return _short(needs, stock_left(df, excluding=order_number))


def claim_detail(df, order_numbers) -> tuple:
    """claim(), plus what each skipped order lacked at its turn.

    Returns (covered, lacking): lacking maps an order number, as passed, to
    [(sku, need, have)], have being Stock left when its turn came (>= 0).
    """
    already = fulfillable_orders(df)
    left = stock_left(df)
    by_order = _needs_by_order(df) if _has_ledger(df) else {}
    covered, lacking = [], {}
    for number in order_numbers:
        if _key(number) in already:
            continue
        needs = by_order.get(_key(number), {})
        short = _short(needs, left)
        if short:
            lacking[number] = [
                (sku, float(needs[sku]), max(0.0, float(left.get(sku, 0.0)))) for sku in short
            ]
            continue
        for sku, need in needs.items():
            if sku in left:
                left[sku] -= need
        covered.append(number)
    return covered, lacking


def claim(df, order_numbers) -> tuple:
    """Which of these orders Stock left covers, taken in the order given.

    Each covered order draws before the next is checked. Orders that are
    already fulfillable are in neither list. Returns (covered, skipped) with
    the order numbers as the caller passed them.
    """
    covered, lacking = claim_detail(df, order_numbers)
    return covered, list(lacking)


def with_stock_left(df):
    """Rewrite Final_Stock on every row of a listed SKU. Returns df."""
    left = stock_left(df)
    if left:
        derived = df["SKU"].map(left)
        df["Final_Stock"] = derived.where(derived.notna(), df["Final_Stock"])
    return df


def _lot_list(cell) -> list:
    return cell if isinstance(cell, list) and cell else []


def _lot_label(value) -> str:
    # The run writes "1" (and None for batch) when the stock file has no lot.
    text = value or ""
    return "" if text == "1" else text


def lot_parts(rows) -> list:
    """R3: [(row label, quantity, expiry, batch)] for writing these rows out.

    A line with lots gives one part per lot it still needs, then one unlabelled
    part for any quantity its lots don't cover. A line without lots gives
    itself as it is. Parts come out in row order.
    """
    if rows is None or rows.empty:
        return []
    qty = pd.to_numeric(rows["Quantity"], errors="coerce").fillna(0)
    lotted = "Lot_Details" in rows.columns
    parts = []
    for label in rows.index:
        lots = _lot_list(rows.at[label, "Lot_Details"]) if lotted else []
        if not lots:
            parts.append((label, rows.at[label, "Quantity"], "", ""))
            continue
        need = qty[label]
        for lot in lots:
            if need <= 0:
                break
            take = min(lot.get("qty_allocated", 0) or 0, need)
            if take > 0:
                parts.append((label, take, _lot_label(lot.get("expiry")), _lot_label(lot.get("batch"))))
                need -= take
        if need > 0:
            parts.append((label, need, "", ""))
    return parts
