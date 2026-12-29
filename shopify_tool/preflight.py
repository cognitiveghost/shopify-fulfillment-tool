"""A look at the orders export before analysis reads it.

Pure: check_orders() takes a frame and plain facts and returns findings, it
never writes anything. check_orders_file() is the thin reader around it.
Wording is not here: the GUI words each code (gui/setup_state.py).

Row numbers count like a spreadsheet: the header is row 1, the first order
line is row 2.
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from .shipped_lines import shipped_mask

ERROR = "error"
WARNING = "warning"

MAX_AGE_HOURS = 24.0
REQUIRED_FIELDS = ("Order_Number", "SKU", "Quantity", "Shipping_Method")
EXAMPLE_ROWS = 5  # how many row numbers a finding carries; count has the rest

# Codes. Errors stop the run, warnings need "Continue anyway".
EMPTY_FILE = "empty_file"
DUPLICATE_COLUMNS = "duplicate_columns"
NO_ORDER_NUMBERS = "no_order_numbers"
LOOKS_LIKE_STOCK = "looks_like_stock"
BAD_QUANTITY = "bad_quantity"
NON_POSITIVE_QUANTITY = "non_positive_quantity"
FRACTIONAL_QUANTITY = "fractional_quantity"
EMPTY_ORDER_NUMBER = "empty_order_number"
ALREADY_LOADED = "already_loaded"
STALE_EXPORT = "stale_export"
NO_USABLE_LINES = "no_usable_lines"
DUPLICATE_LINES = "duplicate_lines"


@dataclass(frozen=True)
class Finding:
    severity: str  # ERROR | WARNING
    code: str
    count: int = 0  # rows (or columns, or hours) the finding is about
    rows: tuple[int, ...] = ()  # the first few row numbers
    columns: tuple[str, ...] = ()  # column names, as the file spells them


def _csv_columns(columns: dict, internal: str) -> list[str]:
    return [csv for csv, name in columns.items() if name == internal]


def _rows(mask: pd.Series) -> tuple[int, ...]:
    positions = mask.to_numpy().nonzero()[0][:EXAMPLE_ROWS]
    return tuple(int(p) + 2 for p in positions)


def _blank(series: pd.Series) -> pd.Series:
    return series.isna() | (series.astype("string").str.strip() == "")


def looks_like_stock(headers, orders_columns: dict, stock_columns: dict | None) -> bool:
    """The file has the stock export's columns and none of the order number's."""
    if not stock_columns:
        return False
    have = set(headers)
    stock_needed = _csv_columns(stock_columns, "SKU") + _csv_columns(stock_columns, "Stock")
    order_cols = _csv_columns(orders_columns, "Order_Number")
    if not stock_needed or not order_cols:
        return False
    return all(c in have for c in stock_needed) and not any(c in have for c in order_cols)


def check_orders(
    df: pd.DataFrame,
    headers: list[str],
    orders_columns: dict,
    stock_columns: dict | None = None,
    *,
    age_hours: float | None = None,
    already_loaded: bool = False,
    max_age_hours: float = MAX_AGE_HOURS,
) -> list[Finding]:
    """Everything wrong or doubtful about an orders export, errors first.

    df is the file as read_orders_csv reads it. headers are its column names
    as the file spells them (pandas renames a repeated header, so the raw
    list is the only place a repeat shows). orders_columns maps CSV column to
    internal name; the columns the mapping does not name are not looked at.
    """
    findings: list[Finding] = []

    if looks_like_stock(headers, orders_columns, stock_columns):
        return [Finding(ERROR, LOOKS_LIKE_STOCK)]

    # Only the fields analysis needs: a repeat among optional or unmapped
    # columns has always run, and must go on running.
    renamed = [orders_columns.get(name, name) for name in headers]
    repeated: list[str] = []
    for internal in REQUIRED_FIELDS:
        if renamed.count(internal) > 1:
            for name, field in zip(headers, renamed, strict=True):
                if field == internal and name not in repeated:
                    repeated.append(name)
    if repeated:
        findings.append(Finding(ERROR, DUPLICATE_COLUMNS, len(repeated), columns=tuple(repeated)))

    if len(df) == 0:
        return [*findings, Finding(ERROR, EMPTY_FILE)]

    order_cols = [c for c in _csv_columns(orders_columns, "Order_Number") if c in df.columns]
    qty_cols = [c for c in _csv_columns(orders_columns, "Quantity") if c in df.columns]
    sku_cols = [c for c in _csv_columns(orders_columns, "SKU") if c in df.columns]
    ship_cols = [c for c in _csv_columns(orders_columns, "Shipping_Method") if c in df.columns]
    order = df[order_cols[0]] if order_cols else None
    order_blank = _blank(order) if order is not None else None

    if order_blank is not None:
        # Analysis fills a blank order number from the line above. A line with
        # nothing order-level on it is a continuation line; one that has its own
        # shipping method, or nothing above it, is a number that went missing.
        filled = order.where(~order_blank).ffill()
        missing = order_blank
        if ship_cols:
            missing = order_blank & (filled.isna() | ~_blank(df[ship_cols[0]]))
        if order_blank.all():
            findings.append(Finding(ERROR, NO_ORDER_NUMBERS, len(df)))
        elif missing.any():
            findings.append(
                Finding(WARNING, EMPTY_ORDER_NUMBER, int(missing.sum()), _rows(missing))
            )

    usable = pd.Series(True, index=df.index)
    if order_blank is not None:
        usable &= filled.notna()
    if qty_cols:
        raw = df[qty_cols[0]]
        number = pd.to_numeric(raw, errors="coerce")
        bad = number.isna()
        if bad.any():
            findings.append(Finding(WARNING, BAD_QUANTITY, int(bad.sum()), _rows(bad)))
        low = number <= 0
        if low.any():
            findings.append(Finding(WARNING, NON_POSITIVE_QUANTITY, int(low.sum()), _rows(low)))
        part = (number > 0) & (number % 1 > 0)
        if part.any():
            findings.append(Finding(WARNING, FRACTIONAL_QUANTITY, int(part.sum()), _rows(part)))
        usable &= ~bad & ~low & ~part
    if not usable.any() and not any(f.severity == ERROR for f in findings):
        findings.append(Finding(WARNING, NO_USABLE_LINES))

    if order is not None and sku_cols:
        sku = df[sku_cols[0]]
        lines = pd.DataFrame({"order": filled, "sku": sku})
        # A shipped line is left out of the run, so it repeats nothing.
        keyed = filled.notna() & ~_blank(sku) & ~shipped_mask(df)
        lines = lines[keyed]
        again = pd.Series(False, index=df.index)
        again.loc[lines.index] = lines.duplicated(keep="first")
        if again.any():
            findings.append(Finding(WARNING, DUPLICATE_LINES, int(again.sum()), _rows(again)))

    if already_loaded:
        findings.append(Finding(WARNING, ALREADY_LOADED))
    if age_hours is not None and age_hours > max_age_hours:
        findings.append(Finding(WARNING, STALE_EXPORT, int(age_hours)))

    return sorted(findings, key=lambda f: f.severity != ERROR)


def file_sha256(path) -> str:
    """The content hash a session records for its orders file."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_sha256_or_none(path) -> str | None:
    """file_sha256, or None when the file cannot be read (the hash is a courtesy)."""
    try:
        return file_sha256(path)
    except (OSError, TypeError):
        return None


def raw_headers(path, delimiter: str) -> list[str]:
    """The header row as written. pandas renames a repeated column, this does not."""
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return next(csv.reader(handle, delimiter=delimiter), [])


def check_orders_file(
    path,
    orders_columns: dict,
    stock_columns: dict | None = None,
    *,
    delimiter: str,
    known_hashes=(),
    now: datetime | None = None,
    max_age_hours: float = MAX_AGE_HOURS,
) -> list[Finding]:
    """check_orders on a file. Reads it, never writes it.

    known_hashes are the orders hashes this client's earlier sessions recorded.
    """
    # Imported here: core imports this module for the run-time guard.
    from shopify_tool.core import read_orders_csv

    headers = raw_headers(path, delimiter)
    try:
        df = read_orders_csv(path, {"orders": orders_columns}, delimiter)
    except pd.errors.EmptyDataError:
        df = pd.DataFrame()
    stamp = (now or datetime.now().astimezone()).timestamp()
    age = (stamp - Path(path).stat().st_mtime) / 3600
    return check_orders(
        df,
        headers,
        orders_columns,
        stock_columns,
        age_hours=age,
        already_loaded=bool(known_hashes) and file_sha256(path) in set(known_hashes),
        max_age_hours=max_age_hours,
    )
