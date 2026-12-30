"""One order in the shop's own answer against our lines. All data is made up."""

import json

import pytest

from shopify_tool import order_compare, shops

SHOP = {"name": "Test", "type": "shopify", "address": "https://admin.shopify.com/store/test"}
URL = "https://admin.shopify.com/store/test/orders/601.json"


def _item(sku, quantity, **more):
    return {"sku": sku, "title": f"T {sku}", "quantity": quantity, "current_quantity": quantity,
            "fulfillable_quantity": quantity, **more}


def _order(*items, **more):
    return {"id": 601, "name": "#1001", "fulfillment_status": None, "cancelled_at": None,
            "line_items": list(items), **more}


def _read(order, wrap=True, url=URL, number="#1001"):
    text = json.dumps({"order": order} if wrap else order)
    return order_compare.read_order(URL, url, text, "601", number)


def _ours(*lines, **extra):
    return [{"SKU": sku, "Quantity": q, "Has_SKU": True, **extra} for sku, q in lines]


def _compare(order, ours, sets=None):
    outcome = _read(order)
    assert outcome.error is None, outcome.error
    return order_compare.compare(outcome.order, ours, sets or {})


def test_the_address_is_the_orders_json():
    assert order_compare.order_json_url(SHOP, "601") == URL


@pytest.mark.parametrize("wrap", [True, False])
def test_reads_only_what_the_comparison_needs(wrap):
    order = _order(_item("A", 2), customer={"first_name": "Made"}, shipping_address={"city": "Up"},
                   email="a@example.invalid")
    kept = _read(order, wrap=wrap).order
    assert set(kept) == {"status", "cancelled", "lines"}
    assert set(kept["lines"][0]) == {"sku", "name", "current", "left"}


def test_a_sign_in_page_and_another_address():
    assert _read(_order(_item("A", 1)), url="https://accounts.shopify.com/x").error == shops.SIGN_IN
    assert _read(_order(_item("A", 1)), url="https://admin.shopify.com/store/test/orders") is None
    assert order_compare.read_order(URL, URL, "<html>", "601", "#1001") is None


@pytest.mark.parametrize(
    "order",
    [
        _order(_item("A", 1), id=999),
        _order(_item("A", 1), name="#1002"),
        _order(),
        _order({"sku": "A", "quantity": 1}),
        _order(_item("A", 1), fulfillment_status="restocked"),
        _order(_item("A", 1, current_quantity=None)),
        _order(_item("A", 1, current_quantity=1.5)),
        _order("nonsense"),
        {"errors": "Not Found"},
    ],
)
def test_anything_incomplete_is_unreadable(order):
    assert _read(order).error == order_compare.UNREADABLE


def test_the_same_items_whatever_the_order_of_the_lines():
    found = _compare(_order(_item("B", 1), _item("A", 2), _item("A", 1)), _ours(("A", 3), ("B", 1.0)))
    assert (found.state, found.rows, found.notes) == (order_compare.SAME, [], [])


def test_each_kind_of_difference():
    found = _compare(_order(_item("A", 4), _item("B", 1)), _ours(("A", 3), ("C", 2)))
    assert found.state == order_compare.DIFFERS
    assert found.rows == [("A", 4, 3), ("B", 1, 0), ("C", 0, 2)]


def test_a_removed_or_refunded_unit_is_not_counted():
    found = _compare(
        _order(_item("A", 2, current_quantity=1), _item("B", 1, current_quantity=0)), _ours(("A", 1))
    )
    assert found.state == order_compare.SAME


def test_a_partly_fulfilled_order_compares_what_is_left():
    order = _order(_item("A", 3, fulfillable_quantity=1), _item("B", 1, fulfillable_quantity=0),
                   fulfillment_status="partial")
    found = _compare(order, _ours(("A", 1)))
    assert found.state == order_compare.SAME
    assert found.notes == [order_compare.PARTLY]
    assert _compare(order, _ours(("A", 3))).rows == [("A", 1, 3)]


def test_counted_shipped_lines_compare_every_unit():
    order = _order(_item("A", 1), _item("B", 1, fulfillable_quantity=0), fulfillment_status="partial")
    ours = _ours(("A", 1)) + _ours(("B", 1), Already_Shipped=True)
    assert _compare(order, ours).state == order_compare.SAME


def test_fulfilled_and_cancelled_are_said():
    fulfilled = _order(_item("A", 1, fulfillable_quantity=0), fulfillment_status="fulfilled")
    found = _compare(fulfilled, _ours(("A", 1)))
    assert (found.state, found.notes) == (order_compare.UNSURE, [order_compare.FULFILLED])
    cancelled = _order(_item("A", 1), cancelled_at="2026-01-01T00:00:00Z")
    found = _compare(cancelled, _ours(("A", 1)))
    assert (found.state, found.notes) == (order_compare.UNSURE, [order_compare.CANCELLED])


@pytest.mark.parametrize("side", ["shop", "ours"])
def test_a_line_without_a_sku_is_never_a_match(side):
    shop, ours = [_item("A", 1)], _ours(("A", 1))
    if side == "shop":
        shop.append(_item(None, 1))
    else:
        ours.append({"SKU": "NO_SKU", "Has_SKU": False, "Quantity": 1, "Product_Name": "Manual"})
    found = _compare(_order(*shop), ours)
    assert found.state == order_compare.UNSURE
    assert found.no_sku


def test_a_quantity_of_ours_that_is_no_number_is_never_a_match():
    found = _compare(_order(_item("A", 1)), _ours(("A", 1), ("B", "x")))
    assert found.state == order_compare.UNSURE


def test_no_lines_of_ours_is_a_difference():
    assert _compare(_order(_item("A", 1)), []).rows == [("A", 1, 0)]


def test_sets_are_split_as_the_session_splits_them():
    sets = {"SET-1": [{"sku": "A", "quantity": 2}, {"sku": "B", "quantity": 1}]}
    found = _compare(_order(_item(" SET-1 ", 2), _item("A", 1)), _ours(("A", 5), ("B", 2)), sets)
    assert found.state == order_compare.SAME


def test_skus_are_read_as_the_analysis_reads_them():
    found = _compare(_order(_item(" 5170 ", 1), _item("07", 1)), _ours(("5170", 1), ("07", 1)))
    assert found.state == order_compare.SAME


def test_units_the_shop_no_longer_waits_to_send_are_a_doubt():
    found = _compare(_order(_item("A", 2, fulfillable_quantity=1)), _ours(("A", 2)))
    assert (found.state, found.notes) == (order_compare.UNSURE, [order_compare.NOT_WAITING])


def test_a_line_sent_after_the_export_is_a_doubt_even_when_shipped_lines_count():
    order = _order(_item("A", 1, fulfillable_quantity=0), _item("B", 1, fulfillable_quantity=0),
                   fulfillment_status="partial")
    found = _compare(order, _ours(("A", 1)) + _ours(("B", 1), Already_Shipped=True))
    assert (found.state, found.notes) == (order_compare.UNSURE, [order_compare.NOT_WAITING])
