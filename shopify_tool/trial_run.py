"""A test session: the analysis on stock numbers set by hand, all in memory.

Nothing here writes anything, on the server or in a session. The loading and the
analysis are the run's own (`core`); only the save is never called (PR F).
"""

from __future__ import annotations

import copy
import logging
import re
from dataclasses import dataclass

import pandas as pd

from shopify_tool import analysis, core, stock_ledger
from shopify_tool.csv_utils import AUTO_DELIMITER, normalize_sku
from shopify_tool.packed_orders import signals_from_entries, union_history_with_packed
from shopify_tool.short_skus import _names

logger = logging.getLogger(__name__)

FILE, MEMORY, NONE = "file", "memory", "none"
_WHOLE = re.compile(r"^[0-9]{1,9}$")


@dataclass
class Inputs:
    """What one orders file and stock file came to, loaded once."""

    orders_df: pd.DataFrame
    stock_df: pd.DataFrame
    config: dict
    history_df: pd.DataFrame
    source: str  # FILE, MEMORY or NONE: where the unchanged stock numbers come from
    baseline: core.AnalysisResult | None = None
    ample: core.AnalysisResult | None = None  # every SKU in plenty


def load(
    orders_path, stock_path, client_id, profile_manager, session_manager, include_shipped=True
) -> Inputs:
    """Read the files, the client's settings and history, and run once unchanged."""
    config = copy.deepcopy(profile_manager.load_shopify_config(client_id) or {})
    config["_client_config"] = profile_manager.load_client_config(client_id)
    config["_include_shipped"] = include_shipped
    settings = config.get("settings") or {}
    memory = config.get("inventory_memory") or {}
    source = FILE
    if stock_path is None:
        config["_inventory_memory"] = memory
        source = MEMORY if memory.get("enabled") and memory.get("skus") else NONE
        if source == NONE:
            config["test_stock_df"] = pd.DataFrame(columns=["SKU", "Product_Name", "Stock"])
            config["_stock_from_memory"] = True  # internal column names
    # No session path: the memory baseline is neither read nor written.
    orders_df, stock_df = core._load_and_validate_files(
        stock_path,
        orders_path,
        settings.get("stock_csv_delimiter", AUTO_DELIMITER),
        settings.get("orders_csv_delimiter", AUTO_DELIMITER),
        config,
        None,
    )
    history, _readable = core._load_history_data(orders_path, client_id, profile_manager, config)
    try:
        # peek, not list: the listing the app uses rewrites the session index.
        packed, live = signals_from_entries(session_manager.peek_client_sessions(client_id))
        history = union_history_with_packed(history, packed, live)
    except Exception:
        logger.exception("Could not read packed orders; repeats use analysis history only")
    inputs = Inputs(orders_df, stock_df, config, history, source)
    inputs.baseline = run(inputs, {})
    # A rule can add a line only once an order is Ready: run again with plenty
    # of everything, so the table has a field for it.
    inputs.ample = run(inputs, {row["sku"]: 10**9 for row in stock_rows(inputs)})
    return inputs


def stock_rows(inputs: Inputs, latest: pd.DataFrame | None = None) -> list[dict]:
    """One row per SKU the analysis checks: ordered, and the unchanged stock.

    `latest` is the last run's frame; a SKU only it has gets a row too.
    `stock` is None for a SKU the stock file (or memory) does not list. Short
    ones come first, the shortest at the top.
    """
    results = [inputs.baseline, inputs.ample]
    frames = [r.final_df for r in results if r is not None]
    if latest is not None:
        frames.append(latest)
    ordered, names = {}, {}
    for df in frames:
        rows = df[stock_ledger.sku_lines(df)]
        quantity = pd.to_numeric(rows["Quantity"], errors="coerce")
        quantity = quantity.where(~stock_ledger.invalid_quantity(quantity), 0)
        for sku, total in quantity.groupby(rows["SKU"]).sum().items():
            ordered[sku] = max(total, ordered.get(sku, 0))
        names = {**_names(rows, rows["SKU"]), **names}
    stock = _opening(inputs)
    out = [
        {
            "sku": str(sku),
            "product": names.get(sku, ""),
            "ordered": _number(total),
            "stock": _number(stock[sku]) if sku in stock else None,
        }
        for sku, total in ordered.items()
    ]

    def short(row):
        return row["ordered"] - row["stock"] if row["stock"] is not None else row["ordered"]

    return sorted(out, key=lambda row: (-max(0, short(row)), row["sku"]))


def _opening(inputs: Inputs) -> dict:
    """{SKU: total} of the unchanged stock; a SKU it does not list is not here."""
    if inputs.source == NONE:
        return {}
    stock = analysis.stock_with_internal_columns(
        inputs.stock_df, inputs.config.get("column_mappings", {})
    )
    stock = stock[stock["SKU"].notna()]
    totals = pd.to_numeric(stock["Stock"], errors="coerce").fillna(0)
    return totals.groupby(stock["SKU"].map(normalize_sku)).sum().to_dict()


def _number(value):
    value = float(value)
    return int(value) if value.is_integer() else value


def read_numbers(rows: list[dict], typed: dict, source: str) -> tuple[dict, list]:
    """The typed fields as ({sku: number} that differ from the file, bad SKUs).

    A field nobody touched is not in `typed`. An empty one is bad, except for a
    SKU the file does not list, which then stays unlisted as in a real run.
    """
    numbers, bad = {}, []
    for row in rows:
        sku, stock = row["sku"], row["stock"]
        text = typed.get(sku)
        if text is None:
            if source == NONE:
                bad.append(sku)
            continue
        text = text.strip()
        if not text:
            if stock is not None or source == NONE:
                bad.append(sku)
        elif not _WHOLE.match(text):
            bad.append(sku)
        elif stock is None or int(text) != stock:
            numbers[sku] = int(text)
    return numbers, bad


def stock_with(inputs: Inputs, numbers: dict) -> pd.DataFrame:
    """The stock frame with each typed SKU as one line without a lot."""
    if not numbers:
        return inputs.stock_df.copy()
    mappings = inputs.config.get("column_mappings", {})
    stock = analysis.stock_with_internal_columns(inputs.stock_df, mappings).copy()
    skus = stock["SKU"].map(lambda s: normalize_sku(s) if pd.notna(s) else s)
    replaced = skus.isin(list(numbers))
    names = {}
    if "Product_Name" in stock.columns:
        for sku, name in zip(skus[replaced], stock.loc[replaced, "Product_Name"]):
            names.setdefault(sku, name)
    typed = pd.DataFrame(
        [{"SKU": s, "Stock": n, "Product_Name": names.get(s)} for s, n in numbers.items()]
    )
    if "Product_Name" not in stock.columns:
        typed = typed.drop(columns="Product_Name")
    kept = stock[~replaced]
    return typed if kept.empty else pd.concat([kept, typed], ignore_index=True)


def run(inputs: Inputs, numbers: dict) -> core.AnalysisResult:
    """The analysis on these stock numbers. Saves nothing."""
    return core.analyse(
        inputs.orders_df.copy(),
        stock_with(inputs, numbers),
        copy.deepcopy(inputs.config),
        history_df=inputs.history_df.copy(),
    )


def lots(inputs: Inputs, numbers: dict):
    mappings = inputs.config.get("column_mappings", {})
    return analysis.lot_table(
        analysis.stock_with_internal_columns(stock_with(inputs, numbers), mappings)
    )


def changed_orders(before: pd.DataFrame, after: pd.DataFrame) -> dict:
    """{order number: True if it is Ready now, False if it is Blocked now}."""
    was = stock_ledger.fulfillable_orders(before)
    now = stock_ledger.fulfillable_orders(after)
    return {number: number in now for number in sorted(was ^ now)}
