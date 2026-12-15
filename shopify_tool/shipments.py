"""<session>/shipments.csv: the one writer of courier tracking per parcel (ADR 0024).

Every courier path calls upsert_shipments; nothing else writes the file. Rows
are keyed by (order_number, tracking), so a re-run replaces its rows in place
and several parcels of one order stay several rows.
"""

import csv
import logging
import math
import os
import tempfile
from pathlib import Path

import pandas as pd

from shared.atomic_write import replace_with_retry
from shared.file_lock import locked_file
from shopify_tool import session_state

FILE_NAME = "shipments.csv"
COLUMNS = ["order_number", "courier", "tracking", "parcel_count", "weight_kg"]

logger = logging.getLogger(__name__)


def order_key(order_number) -> str:
    """The order number as the analysis keys it: "#1001" and "1001" are one order."""
    return str(order_number).strip().lstrip("#")


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _normalise(row) -> dict:
    order, tracking = _text(row.get("order_number")), _text(row.get("tracking"))
    if not order or not tracking:
        raise ValueError(f"shipment row needs an order number and a tracking number: {row!r}")
    weight = row.get("weight_kg")
    if weight is None or _text(weight) == "" or (isinstance(weight, float) and math.isnan(weight)):
        weight_kg = ""
    else:
        weight_kg = str(round(float(weight), 3))
    return {
        "order_number": order,
        "courier": _text(row.get("courier")),
        "tracking": tracking,
        "parcel_count": str(int(row.get("parcel_count") or 1)),
        "weight_kg": weight_kg,
    }


def upsert_shipments(session_path, rows) -> int:
    """Merge rows into <session>/shipments.csv keyed by (order_number, tracking); return how many rows were given.

    Raises ValueError, writing nothing, when a row has no order number or tracking.
    """
    rows = [_normalise(row) for row in rows]
    if not rows:
        return 0

    session_path = Path(session_path)
    path = session_path / FILE_NAME
    # ponytail: the whole file is rewritten per call; fine at session scale (hundreds of rows).
    with open(path.with_name(FILE_NAME + ".lock"), "a+") as lock, locked_file(lock):
        merged = {}
        if path.exists():
            with open(path, encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    merged[(row["order_number"].strip(), row["tracking"].strip())] = row
        for row in rows:
            # Assigning to an existing key keeps its position; the last duplicate wins.
            merged[(row["order_number"], row["tracking"])] = row

        fd, tmp = tempfile.mkstemp(dir=session_path, prefix=".shipments_tmp_", suffix=".tmp")
        os.close(fd)
        try:
            with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, COLUMNS, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(merged.values())
            replace_with_retry(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    return len(rows)


def order_weights(session_path) -> dict[str, float]:
    """Order_Volumetric_Weight per order from the session state; {} when there is none.

    Zero and NaN weights are left out: a 0.0 means the weight engine knew none of the
    order's SKUs, not a real weight.
    """
    path = Path(session_path) / "analysis" / session_state.STATE_FILE
    if not path.exists():
        return {}
    try:
        df = pd.read_pickle(path)
        if not {"Order_Number", "Order_Volumetric_Weight"} <= set(df.columns):
            return {}
        weights = {}
        for number, weight in zip(df["Order_Number"], df["Order_Volumetric_Weight"]):
            value = float(weight)
            if value > 0:
                weights.setdefault(order_key(number), value)
        return weights
    except Exception:
        logger.debug("no order weights from %s", path, exc_info=True)
        return {}
