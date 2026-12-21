"""The orders export check: one test per finding, and what it must not do."""

import os
import time

import pandas as pd
import pytest

from shopify_tool import preflight as p
from shopify_tool.core import _load_and_validate_files, analyse

ORDERS = {
    "Name": "Order_Number",
    "Lineitem sku": "SKU",
    "Lineitem quantity": "Quantity",
    "Shipping Method": "Shipping_Method",
}
STOCK = {"Артикул": "SKU", "Наличност": "Stock"}
HEADERS = list(ORDERS)


def frame(rows):
    return pd.DataFrame(rows, columns=HEADERS)


CLEAN = [
    ["#1", "A", 1, "DHL"],
    ["#1", "B", 2, "DHL"],
    ["#2", "A", 3, "DHL"],
]


def run(rows=CLEAN, headers=HEADERS, **kw):
    return p.check_orders(frame(rows), headers, ORDERS, STOCK, **kw)


def codes(findings):
    return [f.code for f in findings]


def test_a_clean_file_has_no_findings():
    assert run() == []


def test_header_only_file_is_an_error():
    (finding,) = run([])
    assert (finding.severity, finding.code) == (p.ERROR, p.EMPTY_FILE)


def test_repeated_header_is_an_error():
    findings = run(headers=[*HEADERS, "Name"])
    assert findings[0].severity == p.ERROR
    assert findings[0].code == p.DUPLICATE_COLUMNS
    assert findings[0].columns == ("Name",)


def test_two_columns_mapped_to_one_field_is_an_error():
    both = {**ORDERS, "Order": "Order_Number"}
    df = frame(CLEAN)
    df["Order"] = "x"
    (finding,) = p.check_orders(df, [*HEADERS, "Order"], both, STOCK)
    assert finding.code == p.DUPLICATE_COLUMNS
    assert set(finding.columns) == {"Name", "Order"}


def test_every_order_number_empty_is_an_error():
    rows = [["", "A", 1, "x"], [None, "B", 1, "x"], ["  ", "C", 1, "x"]]
    (finding,) = run(rows)
    assert (finding.severity, finding.code, finding.count) == (p.ERROR, p.NO_ORDER_NUMBERS, 3)


def test_a_stock_file_given_as_orders_is_an_error():
    df = pd.DataFrame({"Артикул": ["A"], "Наличност": [3]})
    (finding,) = p.check_orders(df, list(df.columns), ORDERS, STOCK)
    assert (finding.severity, finding.code) == (p.ERROR, p.LOOKS_LIKE_STOCK)


def test_an_orders_file_that_merely_has_a_stock_like_column_is_not_a_stock_file():
    df = frame(CLEAN)
    df["Артикул"] = "A"
    assert p.check_orders(df, [*HEADERS, "Артикул", "Наличност"], ORDERS, STOCK) == []


def test_bad_quantity_warns_with_row_numbers():
    rows = [*CLEAN, ["#3", "A", "two", "x"], ["#4", "B", None, "x"]]
    (finding,) = run(rows)
    assert (finding.severity, finding.code, finding.count) == (p.WARNING, p.BAD_QUANTITY, 2)
    assert finding.rows == (5, 6)  # header is row 1


def test_zero_and_negative_quantity_warn():
    rows = [*CLEAN, ["#3", "A", 0, "x"], ["#4", "B", -2, "x"]]
    (finding,) = run(rows)
    assert (finding.code, finding.count, finding.rows) == (p.NON_POSITIVE_QUANTITY, 2, (5, 6))


def test_empty_order_number_warns_with_count_and_first_five_rows():
    rows = [*CLEAN, *[["", f"Z{i}", 1, "x"] for i in range(7)]]
    (finding,) = run(rows)
    assert (finding.severity, finding.code, finding.count) == (p.WARNING, p.EMPTY_ORDER_NUMBER, 7)
    assert finding.rows == (5, 6, 7, 8, 9)


def test_duplicated_line_warns():
    rows = [*CLEAN, ["#1", "A", 1, "DHL"]]
    (finding,) = run(rows)
    assert (finding.code, finding.count, finding.rows) == (p.DUPLICATE_LINES, 1, (5,))


def test_a_file_with_no_usable_line_warns():
    rows = [["#1", "A", 0, "x"], ["#2", "B", "x", "x"]]
    assert p.NO_USABLE_LINES in codes(run(rows))


def test_already_loaded_warns():
    assert codes(run(already_loaded=True)) == [p.ALREADY_LOADED]


def test_old_export_warns_only_past_the_limit():
    assert run(age_hours=23.9) == []
    (finding,) = run(age_hours=30)
    assert (finding.code, finding.count) == (p.STALE_EXPORT, 30)
    assert run(age_hours=30, max_age_hours=48) == []


def test_errors_come_before_warnings():
    rows = [["", "A", "x", "x"]] * 2
    findings = run(rows, headers=[*HEADERS, "Name"])
    severities = [f.severity for f in findings]
    assert severities == sorted(severities, key=lambda s: s != p.ERROR)


def test_100k_rows_check_in_under_a_second():
    n = 100_000
    df = pd.DataFrame(
        {
            "Name": [f"#{i // 3}" for i in range(n)],
            "Lineitem sku": [f"S{i % 500}" for i in range(n)],
            "Lineitem quantity": [1] * n,
            "Shipping Method": ["x"] * n,
        }
    )
    start = time.perf_counter()
    p.check_orders(df, HEADERS, ORDERS, STOCK, age_hours=1)
    assert time.perf_counter() - start < 1


# --- files -------------------------------------------------------------------


def write(path, text):
    path.write_text(text, encoding="utf-8-sig")
    return path


CSV = "Name,Lineitem sku,Lineitem quantity,Shipping Method\n#1,A,1,DHL\n#2,B,2,DHL\n"


def test_a_file_is_checked_and_never_written(tmp_path):
    path = write(tmp_path / "orders.csv", CSV)
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    assert p.check_orders_file(path, ORDERS, STOCK, delimiter=",") == []
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    assert [f.name for f in tmp_path.iterdir()] == ["orders.csv"]


def test_an_old_file_is_stale_by_file_time(tmp_path):
    path = write(tmp_path / "orders.csv", CSV)
    old = time.time() - 3 * 86400
    os.utime(path, (old, old))
    (finding,) = p.check_orders_file(path, ORDERS, STOCK, delimiter=",")
    assert finding.code == p.STALE_EXPORT


def test_a_file_with_a_known_hash_is_already_loaded(tmp_path):
    path = write(tmp_path / "orders.csv", CSV)
    known = {p.file_sha256(path)}
    assert codes(p.check_orders_file(path, ORDERS, STOCK, delimiter=",", known_hashes=known)) == [
        p.ALREADY_LOADED
    ]
    assert p.check_orders_file(path, ORDERS, STOCK, delimiter=",", known_hashes={"other"}) == []


def test_a_repeated_header_in_the_file_is_seen(tmp_path):
    path = write(tmp_path / "orders.csv", CSV.replace("Shipping Method", "Name"))
    findings = p.check_orders_file(path, ORDERS, STOCK, delimiter=",")
    assert findings[0].code == p.DUPLICATE_COLUMNS


def test_a_file_with_nothing_in_it_is_an_empty_file(tmp_path):
    path = tmp_path / "orders.csv"
    path.write_text("", encoding="utf-8")
    assert codes(p.check_orders_file(path, ORDERS, STOCK, delimiter=",")) == [p.EMPTY_FILE]


def test_the_hash_of_an_unreadable_file_is_none(tmp_path):
    assert p.file_sha256_or_none(tmp_path / "missing.csv") is None


# --- a run -------------------------------------------------------------------


def config():
    return {"column_mappings": {"orders": ORDERS, "stock": STOCK}}


def test_a_run_stops_on_an_export_error(tmp_path):
    orders = write(tmp_path / "o.csv", "Name,Lineitem sku,Lineitem quantity,Shipping Method\n,A,1,x\n")
    stock = write(tmp_path / "s.csv", "Артикул,Наличност\nA,3\n")
    with pytest.raises(ValueError, match="order number"):
        _load_and_validate_files(str(stock), str(orders), ",", ",", config())


def test_a_run_goes_on_with_a_warning(tmp_path):
    orders = write(tmp_path / "o.csv", "Name,Lineitem sku,Lineitem quantity,Shipping Method\n#1,A,0,x\n")
    stock = write(tmp_path / "s.csv", "Артикул,Наличност\nA,3\n")
    orders_df, _ = _load_and_validate_files(str(stock), str(orders), ",", ",", config())
    assert len(orders_df) == 1


# --- what must go on working ----------------------------------------------------


def test_repeated_columns_the_run_does_not_need_are_left_alone():
    headers = [*HEADERS, "Device ID", "Device ID", "", ""]
    assert run(headers=headers) == []


def test_two_columns_on_an_optional_field_are_left_alone():
    mapping = {**ORDERS, "Notes": "Notes", "Memo": "Notes"}
    assert p.check_orders(frame(CLEAN), [*HEADERS, "Notes", "Memo"], mapping, STOCK) == []


def test_a_raw_column_named_like_a_mapped_field_is_an_error():
    (finding,) = run(headers=[*HEADERS, "SKU"])
    assert finding.code == p.DUPLICATE_COLUMNS
    assert set(finding.columns) == {"Lineitem sku", "SKU"}


def test_continuation_lines_without_a_number_are_not_missing_numbers():
    rows = [["#1", "A", 1, "DHL"], ["", "B", 1, ""], [None, "A", 1, None]]
    (finding,) = run(rows)
    assert (finding.code, finding.rows) == (p.DUPLICATE_LINES, (4,))


def test_a_line_above_the_first_order_number_is_missing_one():
    (finding,) = run([["", "A", 1, ""], *CLEAN])
    assert (finding.code, finding.rows) == (p.EMPTY_ORDER_NUMBER, (2,))


def test_numeric_order_numbers_with_a_blank_first_line_still_analyse(tmp_path):
    """"Continue anyway" on this warning used to lead into a crash."""
    orders = write(
        tmp_path / "o.csv",
        "Name,Lineitem sku,Lineitem quantity,Shipping Method\n,A,1,DHL\n1001,A,1,DHL\n",
    )
    stock = write(tmp_path / "s.csv", "Артикул,Наличност\nA,3\n")
    orders_df, stock_df = _load_and_validate_files(str(stock), str(orders), ",", ",", config())
    final = analyse(orders_df, stock_df, config()).final_df
    assert sorted(final["Order_Number"].astype(str)) == ["(no order number)", "1001.0"]
