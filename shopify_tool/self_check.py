"""The run looking at its own result, and naming what it quietly fixed.

Pure: both functions read frames and the config and return plain dicts
{"code", "count", "examples"}. They change nothing and raise nothing a run
has to handle. Wording is not here: gui/results_bridge.py words each code.
"""

from __future__ import annotations

import logging
import re

import pandas as pd

from . import analysis
from .csv_utils import normalize_sku
from .set_decoder import _lists_itself, _normalized_decoders, decode_sets_in_orders
from .shipped_lines import split_shipped
from .stock_ledger import drawing_rows
from .tag_manager import parse_tags

logger = logging.getLogger(__name__)

EXAMPLES = 5

# Failed checks.
LINES_MISMATCH = "lines_mismatch"
NEGATIVE_STOCK_LEFT = "negative_stock_left"
OVER_ALLOCATED = "over_allocated"
UNCOVERED_ORDER = "uncovered_order"
NOT_CHECKED = "not_checked"
# Data the run fixed or ignored without saying so.
BLANK_STOCK = "blank_stock"
NEGATIVE_STOCK = "negative_stock"
DUPLICATE_SET = "duplicate_set"
SET_CYCLE = "set_cycle"
SET_COMPONENT = "set_component"
BAD_REGEX = "bad_regex"

_REGEX_OPERATORS = ("matches regex", "does not match regex")


def _item(code: str, examples) -> dict:
    found = [str(e) for e in examples]
    return {"code": code, "count": len(found), "examples": found[:EXAMPLES]}


def _keys(series: pd.Series) -> pd.Series:
    return series.astype(str).str.strip()


def _lines_mismatch(orders_df, final_df, config) -> list[str]:
    """Orders whose line count in the result is not what the file gives.

    A set counts as its components, expanded by the function the run uses;
    lines a rule added are not the file's and are left out.
    """
    mappings = (config.get("column_mappings") or {}).get("orders") or {}
    orders_df, _shipped = split_shipped(
        orders_df, mappings, include=config.get("_include_shipped", False)
    )
    rename = {csv: name for csv, name in mappings.items() if csv in orders_df.columns}
    lines = orders_df.rename(columns=rename)
    if not {"Order_Number", "SKU", "Quantity"} <= set(lines.columns):
        return []
    lines = lines[["Order_Number", "SKU", "Quantity"]].copy()
    lines["Order_Number"] = (
        lines["Order_Number"].astype(object).ffill().fillna(analysis.NO_ORDER_NUMBER)
    )
    # The run coerces before it expands sets; text here would break the expansion.
    lines["Quantity"] = pd.to_numeric(lines["Quantity"], errors="coerce")
    set_decoders = config.get("set_decoders") or {}
    if set_decoders:
        has_sku = lines["SKU"].notna()
        with_sku = lines[has_sku].assign(SKU=lambda f: f["SKU"].map(normalize_sku))
        lines = pd.concat(
            [decode_sets_in_orders(with_sku, set_decoders), lines[~has_sku]], ignore_index=True
        )
    expected = _keys(lines["Order_Number"]).value_counts()

    kept = final_df
    if "Internal_Tags" in kept.columns:
        added = kept["Internal_Tags"].map(lambda t: "rule_added_product" in parse_tags(t))
        kept = kept[~added.astype(bool)]
    got = _keys(kept["Order_Number"]).value_counts()

    both = pd.concat([expected, got], axis=1, keys=["file", "result"]).fillna(0)
    return sorted(both.index[both["file"] != both["result"]])


def check_result(orders_df: pd.DataFrame, final_df: pd.DataFrame, config: dict) -> list[dict]:
    """The checks a finished result failed; an empty list is a pass."""
    failed = []
    mismatched = _lines_mismatch(orders_df, final_df, config)
    if mismatched:
        failed.append(_item(LINES_MISMATCH, mismatched))

    if not {"SKU", "Stock", "Final_Stock", "Quantity", "Order_Fulfillment_Status"} <= set(
        final_df.columns
    ):
        return failed

    left = pd.to_numeric(final_df["Final_Stock"], errors="coerce")
    opening = pd.to_numeric(final_df["Stock"], errors="coerce").fillna(0)
    # Below zero because the run drew it there; a negative stock cell is the
    # file's doing and is a data warning instead.
    below = (left < 0) & (left < opening)
    if below.any():
        failed.append(_item(NEGATIVE_STOCK_LEFT, final_df.loc[below, "SKU"].unique()))

    drawing = drawing_rows(final_df)
    quantity = pd.to_numeric(final_df["Quantity"], errors="coerce")
    listed = drawing & left.notna()
    used = quantity[listed].groupby(final_df.loc[listed, "SKU"]).sum()
    start = opening[listed].groupby(final_df.loc[listed, "SKU"]).first()
    over = used[used > start.clip(lower=0)]
    if len(over):
        failed.append(_item(OVER_ALLOCATED, over.index))

    uncovered = drawing & (left.isna() | quantity.isna())
    if uncovered.any():
        failed.append(_item(UNCOVERED_ORDER, final_df.loc[uncovered, "Order_Number"].unique()))
    return failed


def _stock_warnings(stock_df: pd.DataFrame, config: dict) -> list[dict]:
    stock = analysis.stock_with_internal_columns(stock_df, config.get("column_mappings", {}))
    if not {"SKU", "Stock"} <= set(stock.columns):
        return []
    stock = stock[stock["SKU"].notna()]
    number = pd.to_numeric(stock["Stock"], errors="coerce")
    found = []
    for code, mask in ((BLANK_STOCK, number.isna()), (NEGATIVE_STOCK, number < 0)):
        if mask.any():
            found.append(_item(code, stock.loc[mask, "SKU"].map(normalize_sku).unique()))
    return found


def _set_warnings(config: dict) -> list[dict]:
    """Set definitions the expansion bends: the same reading set_decoder does."""
    raw = config.get("set_decoders") or {}
    if not raw:
        return []
    seen, twice = set(), []
    for name in raw:
        key = normalize_sku(name)
        if key in seen:
            twice.append(key)
        seen.add(key)

    decoders = _normalized_decoders(raw)
    def usable(part) -> bool:
        quantity = part.get("quantity")
        return bool(part.get("sku")) and isinstance(quantity, (int, float)) and quantity > 0

    broken = sorted(
        name for name, parts in decoders.items() if not all(usable(p) for p in parts)
    )

    def loops(sku, path) -> bool:
        for part in decoders.get(sku) or []:
            child = part.get("sku")
            if child == sku:
                continue  # a product sold with extras lists itself on purpose
            if child in path:
                return True
            if child in decoders and not _lists_itself(child, decoders) and loops(child, path | {child}):
                return True
        return False

    cycles = sorted(name for name in decoders if loops(name, {name}))
    return [
        _item(code, names)
        for code, names in ((DUPLICATE_SET, twice), (SET_CYCLE, cycles), (SET_COMPONENT, broken))
        if names
    ]


def _regex_warnings(config: dict) -> list[dict]:
    bad = []
    for index, rule in enumerate(config.get("rules") or []):
        # As the engine reads them: a switched-off rule does not run, and a
        # rule with steps ignores its own root conditions.
        if not rule.get("enabled", True):
            continue
        if "steps" in rule:
            conditions = [c for step in rule["steps"] or [] for c in step.get("conditions") or []]
        else:
            conditions = rule.get("conditions") or []
        for condition in conditions:
            if condition.get("operator") not in _REGEX_OPERATORS:
                continue
            pattern = condition.get("value")
            if not pattern:
                continue
            try:
                re.compile(str(pattern))
            except re.error:
                name = rule.get("name") or f"#{index + 1}"
                if name not in bad:
                    bad.append(name)
    return [_item(BAD_REGEX, bad)] if bad else []


def data_warnings(stock_df: pd.DataFrame, config: dict) -> list[dict]:
    """What the run reads differently from how it was written.

    Each group is read on its own: one that cannot be read hides only itself,
    and says so.
    """
    found: list[dict] = []
    for read in (
        lambda: _stock_warnings(stock_df, config),
        lambda: _set_warnings(config),
        lambda: _regex_warnings(config),
    ):
        try:
            found += read()
        except Exception:
            logger.exception("Some data warnings could not be collected")
            found.append({"code": NOT_CHECKED, "count": 0, "examples": []})
    return found
