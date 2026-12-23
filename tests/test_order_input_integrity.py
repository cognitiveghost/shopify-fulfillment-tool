"""Order numbers and quantities as the orders file writes them (overnight R1-1 to R1-3)."""

import pandas as pd
import pytest

from shopify_tool import analysis, core, stock_ledger
from shopify_tool.barcode_processor import packing_list_orders
from shopify_tool.csv_utils import merge_csv_files, order_text

MAPPINGS = {
    "orders": {
        "Name": "Order_Number",
        "Lineitem sku": "SKU",
        "Lineitem quantity": "Quantity",
        "Shipping Method": "Shipping_Method",
    },
    "stock": {"Sku": "SKU", "Qty": "Stock"},
}


def _orders_file(tmp_path, rows, name="orders.csv"):
    path = tmp_path / name
    lines = ["Name,Lineitem sku,Lineitem quantity,Shipping Method"]
    lines += [f"{order},{sku},{qty},DHL" for order, sku, qty in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _run(orders, stock, stock_rows_extra=None):
    frame = pd.DataFrame(stock, columns=["Sku", "Qty"])
    if stock_rows_extra:
        frame = frame.assign(**stock_rows_extra)
    mappings = {**MAPPINGS, "stock": {**MAPPINGS["stock"], "Batch": "Batch"}}
    final, _stats = analysis.run_analysis(frame, orders, pd.DataFrame(), mappings, {})
    return final


def test_leading_zeros_keep_orders_apart(tmp_path):
    path = _orders_file(tmp_path, [("0007101", "LZ", 1), ("7101", "LZ", 2), ("0007102", "LZ", 1)])

    final = _run(core.read_orders_csv(path, MAPPINGS), [("LZ", 10)])

    orders = {o["order_number"]: [i["quantity"] for i in o["items"]] for o in core.build_packing_orders(final)}
    assert orders == {"0007101": [1], "7101": [2], "0007102": [1]}


def test_twenty_digit_order_number_is_kept_as_written(tmp_path):
    number = "12345678901234567890"
    path = _orders_file(tmp_path, [(number, "LZ", 1)])

    final = _run(core.read_orders_csv(path, MAPPINGS), [("LZ", 10)])

    assert final["Order_Number"].tolist() == [number]


def test_plain_order_numbers_are_still_read_as_numbers(tmp_path):
    """A file with nothing to lose reads exactly as before: numbers sort by value."""
    path = _orders_file(tmp_path, [("999", "LZ", 1), ("1000", "LZ", 1)])

    orders = core.read_orders_csv(path, MAPPINGS)

    assert orders["Name"].tolist() == [999, 1000]


def test_a_blank_continuation_line_does_not_add_a_decimal(tmp_path):
    path = _orders_file(tmp_path, [("7101", "A", 1), ("", "B", 1)])

    final = _run(core.read_orders_csv(path, MAPPINGS), [("A", 5), ("B", 5)])

    assert set(final["Order_Number"].astype(str)) == {"7101"}


def test_merging_order_files_keeps_leading_zeros(tmp_path):
    first = _orders_file(tmp_path, [("0007101", "LZ", 1)], "a.csv")
    second = _orders_file(tmp_path, [("7101", "LZ", 2)], "b.csv")

    merged, skipped = merge_csv_files([str(first), str(second)], ",", "orders", owner_key="Name")

    assert skipped == 0
    assert sorted(merged["Name"].astype(str)) == ["0007101", "7101"]


NEGATIVE_ROWS = [("7107", "Q", -5), ("7108", "Q", 5), ("7110", "Q", 1)]


def _statuses(final):
    return dict(zip(final["Order_Number"].astype(str), final["Order_Fulfillment_Status"], strict=True))


def test_a_negative_line_adds_no_stock(tmp_path):
    orders = core.read_orders_csv(_orders_file(tmp_path, NEGATIVE_ROWS), MAPPINGS)

    final = _run(orders, [("Q", 1)])

    assert _statuses(final) == {
        "7107": "Not Fulfillable", "7108": "Not Fulfillable", "7110": "Fulfillable",
    }
    assert set(final["Final_Stock"]) == {0}


def test_a_negative_line_adds_no_stock_with_lot_columns(tmp_path):
    orders = core.read_orders_csv(_orders_file(tmp_path, NEGATIVE_ROWS), MAPPINGS)

    final = _run(orders, [("Q", 1)], {"Batch": ["b1"]})

    assert _statuses(final)["7108"] == "Not Fulfillable"
    assert set(final["Final_Stock"]) == {0}


def test_a_negative_order_cannot_be_forced(tmp_path):
    orders = core.read_orders_csv(_orders_file(tmp_path, NEGATIVE_ROWS), MAPPINGS)
    final = _run(orders, [("Q", 1)])

    ok, _message, after = analysis.toggle_order_fulfillment(final, "7107")

    assert not ok
    assert set(after["Final_Stock"]) == {0}
    assert stock_ledger.claim(final, ["7107"]) == ([], ["7107"])


def test_an_order_netting_to_zero_is_still_blocked(tmp_path):
    orders = core.read_orders_csv(
        _orders_file(tmp_path, [("1", "Q", 5), ("1", "Q", -5)]), MAPPINGS
    )

    final = _run(orders, [("Q", 10)])

    assert set(final["Order_Fulfillment_Status"]) == {"Not Fulfillable"}


@pytest.mark.parametrize("numbers", [["0007101", "7101"], ["7101", "7102"], ["1002.1", "#1003"]])
def test_packing_list_workbook_matches_the_analysis(tmp_path, numbers):
    path = tmp_path / "list.xlsx"
    pd.DataFrame({"Order_Number": numbers}).to_excel(path, index=False)

    assert packing_list_orders(path) == frozenset(numbers)


def test_workbook_from_the_released_version_still_matches(tmp_path):
    """Its frame held 7101.0 beside a blank cell; the workbook holds a number."""
    path = tmp_path / "list.xlsx"
    pd.DataFrame({"Order_Number": [7101.0]}).to_excel(path, index=False)

    assert packing_list_orders(path) == {order_text(7101.0)} == {"7101"}


def test_an_order_packed_under_the_old_spelling_is_still_a_repeat(tmp_path):
    path = _orders_file(tmp_path, [("7101", "A", 1), ("", "B", 1)])
    history = pd.DataFrame(
        {"Order_Number": ["7101.0"], "Execution_Date": ["2026-12-20"], "Session": ["s"], "Source": ["packed"]}
    )
    frame = pd.DataFrame([("A", 5), ("B", 5)], columns=["Sku", "Qty"])

    final, _stats = analysis.run_analysis(
        frame, core.read_orders_csv(path, MAPPINGS), history, MAPPINGS, {}
    )

    assert "Repeat" in set(final["System_note"])


def test_merge_treats_spacing_and_decimals_as_one_order(tmp_path):
    first = _orders_file(tmp_path, [(" 7101", "LZ", 1), ("7102.0", "LZ", 1)], "a.csv")
    second = _orders_file(tmp_path, [("7101", "LZ", 1), ("7102", "LZ", 1)], "b.csv")

    merged, skipped = merge_csv_files([str(first), str(second)], ",", "orders", owner_key="Name")

    assert (len(merged), skipped) == (2, 2)


def test_a_number_excel_would_round_stays_text(tmp_path):
    number = "576461413032123457"
    path = _orders_file(tmp_path, [(number, "LZ", 1)])

    assert core.read_orders_csv(path, MAPPINGS)["Name"].tolist() == [number]
