"""Pin the stock-allocation results that the one-pass grouping must keep."""

import pandas as pd

from shopify_tool.analysis import _simulate_stock_allocation, stock_reason


def test_reasons_list_skus_in_sorted_order():
    orders = pd.DataFrame({"Order_Number": ["A", "A", "B"], "SKU": ["S2", "S1", None], "Quantity": [9, 9, 1]})
    stock = pd.DataFrame({"SKU": ["S1", "S2"], "Stock": [1, 1]})
    prioritized = pd.DataFrame({"Order_Number": ["A", "B"], "item_count": [2, 1]})

    results, _, _ = _simulate_stock_allocation(orders, stock, prioritized)

    assert results["A"]["fulfillable"] is False
    assert results["A"]["reason"] == "; ".join([stock_reason("S1", 9, 1), stock_reason("S2", 9, 1)])


def test_an_order_whose_skus_are_all_blank_is_still_fulfillable():
    orders = pd.DataFrame({"Order_Number": ["A", "A", "B"], "SKU": ["S2", "S1", None], "Quantity": [9, 9, 1]})
    stock = pd.DataFrame({"SKU": ["S1", "S2"], "Stock": [1, 1]})
    prioritized = pd.DataFrame({"Order_Number": ["A", "B"], "item_count": [2, 1]})

    results, _, _ = _simulate_stock_allocation(orders, stock, prioritized)

    assert results["B"] == {"fulfillable": True, "reason": ""}


def test_stock_is_deducted_for_fulfilled_orders():
    orders = pd.DataFrame({"Order_Number": ["A", "A"], "SKU": ["S1", "S2"], "Quantity": [1, 1]})
    stock = pd.DataFrame({"SKU": ["S1", "S2"], "Stock": [1, 1]})
    prioritized = pd.DataFrame({"Order_Number": ["A"], "item_count": [2]})

    _, _, final_stock = _simulate_stock_allocation(orders, stock, prioritized)

    assert final_stock == {"S1": 0, "S2": 0}
