"""shopify_tool.shipments: the one writer of <session>/shipments.csv (ADR 0024)."""

import csv

import pandas as pd
import pytest

from shopify_tool import shipments


def _read(session):
    with open(session / shipments.FILE_NAME, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _row(order, tracking, **extra):
    return {"order_number": order, "courier": "PostOne", "tracking": tracking, **extra}


def test_the_first_write_creates_the_file(tmp_path):
    assert shipments.upsert_shipments(tmp_path, [_row("#1001", "T1")]) == 1

    path = tmp_path / shipments.FILE_NAME
    with open(path, encoding="utf-8-sig", newline="") as f:
        header = next(csv.reader(f))
    assert header == shipments.COLUMNS
    [row] = _read(tmp_path)
    assert row["parcel_count"] == "1"
    assert row["weight_kg"] == ""


def test_the_same_key_is_replaced_in_place(tmp_path):
    shipments.upsert_shipments(tmp_path, [_row("#1", "T1"), _row("#2", "T2")])
    shipments.upsert_shipments(tmp_path, [_row("#1", "T1", weight_kg=1.5)])

    rows = _read(tmp_path)
    assert [(r["order_number"], r["tracking"]) for r in rows] == [("#1", "T1"), ("#2", "T2")]
    assert rows[0]["weight_kg"] == "1.5"


def test_new_keys_are_appended(tmp_path):
    shipments.upsert_shipments(tmp_path, [_row("#1", "T1"), _row("#2", "T2")])
    shipments.upsert_shipments(tmp_path, [_row("#3", "T3")])

    assert [r["tracking"] for r in _read(tmp_path)] == ["T1", "T2", "T3"]


def test_two_parcels_of_one_order_are_two_rows(tmp_path):
    shipments.upsert_shipments(tmp_path, [_row("#1", "T1"), _row("#1", "T2")])

    assert [r["tracking"] for r in _read(tmp_path)] == ["T1", "T2"]


def test_writing_twice_is_byte_identical(tmp_path):
    rows = [_row("#1", "T1", weight_kg=2.0), _row("#2", "T2", parcel_count=2)]
    shipments.upsert_shipments(tmp_path, rows)
    first = (tmp_path / shipments.FILE_NAME).read_bytes()

    shipments.upsert_shipments(tmp_path, rows)

    assert (tmp_path / shipments.FILE_NAME).read_bytes() == first


def test_no_rows_touches_nothing(tmp_path):
    assert shipments.upsert_shipments(tmp_path, []) == 0

    assert not (tmp_path / shipments.FILE_NAME).exists()
    assert not (tmp_path / (shipments.FILE_NAME + ".lock")).exists()


def test_an_empty_tracking_raises_and_writes_nothing(tmp_path):
    shipments.upsert_shipments(tmp_path, [_row("#1", "T1")])
    before = (tmp_path / shipments.FILE_NAME).read_bytes()

    with pytest.raises(ValueError):
        shipments.upsert_shipments(tmp_path, [_row("#2", "  ")])

    assert (tmp_path / shipments.FILE_NAME).read_bytes() == before


def test_a_failed_replace_keeps_the_old_file(tmp_path, monkeypatch):
    shipments.upsert_shipments(tmp_path, [_row("#1", "T1")])
    before = (tmp_path / shipments.FILE_NAME).read_bytes()

    def fail(src, dst):
        raise PermissionError(dst)

    monkeypatch.setattr(shipments, "replace_with_retry", fail)
    with pytest.raises(PermissionError):
        shipments.upsert_shipments(tmp_path, [_row("#2", "T2")])

    assert (tmp_path / shipments.FILE_NAME).read_bytes() == before
    assert list(tmp_path.glob(".shipments_tmp_*")) == []


def test_order_weights_without_state_is_empty(tmp_path):
    assert shipments.order_weights(tmp_path) == {}


def test_order_weights_reads_the_state(tmp_path):
    (tmp_path / "analysis").mkdir()
    pd.DataFrame(
        {
            "Order_Number": ["#1", "#1", "#2", "#3"],
            "Order_Volumetric_Weight": [1.234, 1.234, 0.0, float("nan")],
        }
    ).to_pickle(tmp_path / "analysis" / "current_state.pkl")

    assert shipments.order_weights(tmp_path) == {"1": 1.234}


def test_order_weights_without_the_column_is_empty(tmp_path):
    (tmp_path / "analysis").mkdir()
    pd.DataFrame({"Order_Number": ["#1"]}).to_pickle(tmp_path / "analysis" / "current_state.pkl")

    assert shipments.order_weights(tmp_path) == {}


def test_a_semicolon_file_from_excel_is_read_and_rewritten(tmp_path):
    (tmp_path / shipments.FILE_NAME).write_text(
        "order_number;courier;tracking;parcel_count;weight_kg\n#1;PostOne;T1;1;2.5\n",
        encoding="utf-8-sig",
    )
    shipments.upsert_shipments(tmp_path, [_row("#2", "T2")])

    rows = _read(tmp_path)
    assert [(r["order_number"], r["weight_kg"]) for r in rows] == [("#1", "2.5"), ("#2", "")]


def test_a_file_without_the_key_columns_raises_and_is_kept(tmp_path):
    path = tmp_path / shipments.FILE_NAME
    path.write_text("something,else\n1,2\n", encoding="utf-8-sig")

    with pytest.raises(ValueError, match="order_number"):
        shipments.upsert_shipments(tmp_path, [_row("#1", "T1")])
    assert path.read_text(encoding="utf-8-sig") == "something,else\n1,2\n"


def test_a_rerun_without_a_weight_keeps_the_recorded_one(tmp_path):
    shipments.upsert_shipments(tmp_path, [_row("#1", "T1", weight_kg=1.5)])
    shipments.upsert_shipments(tmp_path, [_row("#1", "T1")])

    assert _read(tmp_path)[0]["weight_kg"] == "1.5"


def test_order_weights_tolerates_missing_values(tmp_path):
    (tmp_path / "analysis").mkdir()
    pd.DataFrame(
        {"Order_Number": ["#1", "#2"], "Order_Volumetric_Weight": [None, 2.0]}, dtype=object
    ).to_pickle(tmp_path / "analysis" / "current_state.pkl")

    assert shipments.order_weights(tmp_path) == {"2": 2.0}
