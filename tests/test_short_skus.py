"""The Short SKUs rows, over frames a real run produced."""

import random

import pandas as pd
import pytest

from gui.orders_view import order_payload
from shopify_tool.analysis import run_analysis, toggle_order_fulfillment
from shopify_tool.short_skus import short_skus, unlisted_blockers
from shopify_tool.stock_ledger import shortfall, with_stock_left

MAPPINGS = {
    "orders": {"Name": "Order_Number", "Lineitem sku": "SKU", "Lineitem quantity": "Quantity",
               "Shipping Method": "Shipping_Method"},
    "stock": {"Артикул": "SKU", "Име": "Product_Name", "Наличност": "Stock"},
}


def run(orders, stock):
    """orders: [(number, sku, quantity)], stock: {sku: units}."""
    orders_df = pd.DataFrame(
        {"Name": [o[0] for o in orders], "Lineitem sku": [o[1] for o in orders],
         "Lineitem quantity": [o[2] for o in orders], "Shipping Method": ["DHL"] * len(orders),
         "Shipping Country": ["BG"] * len(orders)}
    )
    stock_df = pd.DataFrame(
        {"Артикул": list(stock), "Име": [f"Name {s}" for s in stock], "Наличност": list(stock.values())}
    )
    history = pd.DataFrame(columns=["Order_Number", "Execution_Date"])
    return run_analysis(stock_df, orders_df, history, column_mappings=MAPPINGS)[0]


def rows_of(df):
    return short_skus(df, order_payload(df))


def by_sku(df):
    return {r["sku"]: r for r in rows_of(df)}


def numbers(row):
    return {o["number"] for o in row["orders"]}


def test_one_short_sku():
    df = run([("#1", "A", 2), ("#2", "A", 3)], {"A": 3})
    (row,) = rows_of(df)
    assert (row["sku"], row["product"]) == ("A", "Name A")
    assert (row["ordered"], row["stock"], row["short"], row["blocked"], row["only"]) == (5, 3, 2, 1, 1)


def test_nothing_blocked_gives_no_rows():
    assert rows_of(run([("#1", "A", 1)], {"A": 5})) == []


def test_two_short_skus_are_not_only_this_missing():
    df = run([("#1", "A", 2), ("#1", "B", 2), ("#2", "B", 1)], {"A": 0, "B": 0})
    rows = by_sku(df)
    assert (rows["A"]["blocked"], rows["A"]["only"]) == (1, 0)
    assert (rows["B"]["blocked"], rows["B"]["only"]) == (2, 1)
    assert [r["sku"] for r in rows_of(df)] == ["B", "A"]


def test_the_same_sku_on_two_lines_counts_the_order_once():
    df = run([("#1", "A", 2), ("#1", "A", 2)], {"A": 1})
    (row,) = rows_of(df)
    assert (row["ordered"], row["blocked"], row["only"]) == (4, 1, 1)
    assert row["orders"][0]["quantity"] == 4


def test_short_is_zero_when_an_order_needs_more_than_what_is_left():
    df = run([("#1", "A", 2), ("#1", "B", 1), ("#2", "A", 2)], {"A": 4, "B": 0})
    assert "A" not in by_sku(df)  # held for B, it takes no A
    df = run([("#1", "A", 2), ("#1", "C", 1), ("#2", "A", 3)], {"A": 4, "C": 1})
    row = by_sku(df)["A"]
    assert (row["short"], row["blocked"]) == (1, 1)


def test_a_held_order_is_counted_in_ordered_only():
    df = run([("#1", "A", 2), ("#2", "A", 9)], {"A": 3})
    ok, _, df = toggle_order_fulfillment(df, "#1")
    assert ok
    (row,) = rows_of(df)
    assert (row["ordered"], row["blocked"]) == (11, 1)
    assert numbers(row) == {"#2"}


def test_marking_ready_removes_the_order():
    df = run([("#1", "A", 1), ("#1", "B", 1)], {"A": 0, "B": 5})
    df.loc[df["SKU"] == "A", "Stock"] = 1
    df.loc[df["SKU"] == "A", "Final_Stock"] = 1
    ok, _, df = toggle_order_fulfillment(df, "#1")
    assert ok
    assert rows_of(df) == []


def test_removed_line_and_removed_order():
    df = run([("#1", "A", 2), ("#1", "B", 1), ("#2", "A", 1)], {"A": 0, "B": 0})
    assert rows_of(df.iloc[0:0]) is None
    no_b = df[df["SKU"] != "B"]
    assert by_sku(no_b)["A"]["only"] == 2 and "B" not in by_sku(no_b)
    assert by_sku(df[df["Order_Number"] != "#1"])["A"]["ordered"] == 1


def edited(df, number, sku, quantity):
    """What "Change quantity" does to the frame: the line, then the status."""
    df.loc[(df["Order_Number"] == number) & (df["SKU"] == sku), "Quantity"] = quantity
    if shortfall(df, number):
        df.loc[df["Order_Number"] == number, "Order_Fulfillment_Status"] = "Not Fulfillable"
    return with_stock_left(df)


def test_a_quantity_lowered_to_what_is_left_stops_blocking():
    df = run([("#1", "A", 5)], {"A": 2})
    assert rows_of(edited(df, "#1", "A", 2)) == []


def test_a_quantity_raised_past_the_stock_blocks():
    df = run([("#1", "A", 1)], {"A": 3})
    row = by_sku(edited(df, "#1", "A", 10))["A"]
    assert (row["ordered"], row["short"], row["blocked"], row["only"]) == (10, 7, 1, 1)


def test_a_lowered_quantity_someone_else_has_taken_still_blocks():
    df = run([("#1", "A", 5), ("#2", "A", 2)], {"A": 2})
    row = by_sku(edited(df, "#1", "A", 2))["A"]
    assert (row["ordered"], row["short"], numbers(row)) == (4, 2, {"#1"})


def test_a_fixed_bad_quantity_shows_the_shortage_behind_it():
    df = run([("#1", "A", 2), ("#1", "B", -1)], {"A": 0, "B": 5})
    row = by_sku(edited(df, "#1", "B", 1))["A"]
    assert (row["blocked"], row["only"]) == (1, 1)


def test_stock_freed_by_a_removed_order_stops_blocking():
    df = run([("#1", "A", 2), ("#1", "B", 1), ("#2", "A", 2)], {"A": 2, "B": 1})
    taker = df[df["Order_Fulfillment_Status"] == "Fulfillable"]["Order_Number"].iloc[0]
    assert rows_of(with_stock_left(df[df["Order_Number"] != taker].copy())) == []


def test_a_bad_quantity_is_not_counted_as_ordered():
    df = run([("#1", "A", -3), ("#2", "A", 5)], {"A": 2})
    row = by_sku(df)["A"]
    assert (row["ordered"], row["short"]) == (5, 3)


def test_set_components_are_named_from_the_stock_file():
    df = run([("#1", "A", 2)], {"A": 0})
    df["Product_Name"] = "Gift box"
    df["Is_Set_Component"] = True
    assert by_sku(df)["A"]["product"] == "Name A"


def test_an_unlisted_sku_never_appears():
    df = run([("#1", "Z", 2), ("#1", "A", 2)], {"A": 0})
    assert [r["sku"] for r in rows_of(df)] == ["A"]


def test_bad_quantity_is_not_a_shortage_and_spoils_only_this():
    df = run([("#1", "A", 2), ("#1", "B", -1)], {"A": 0, "B": 5})
    rows = rows_of(df)
    assert [r["sku"] for r in rows] in ([], ["A"])
    assert all(r["only"] == 0 for r in rows)


def test_a_line_without_a_sku_spoils_only_this():
    df = run([("#1", "A", 2), ("#1", None, 1)], {"A": 0})
    (row,) = rows_of(df)
    assert (row["sku"], row["blocked"], row["only"]) == ("A", 1, 0)


def test_no_stock_numbers_means_no_tab():
    df = run([("#1", "A", 1)], {"A": 0})
    df["Final_Stock"] = None
    assert rows_of(df) is None
    assert short_skus(None, []) is None


@pytest.mark.parametrize("seed", range(40))
def test_against_a_brute_force_count(seed):
    rng = random.Random(seed)
    skus = [f"S{i}" for i in range(5)]
    orders = [
        (f"#{n}", sku, rng.randint(1, 4))
        for n in range(12)
        for sku in rng.sample(skus, rng.randint(1, 3))
    ]
    stock = {s: rng.randint(0, 9) for s in skus}
    df = run(orders, stock)
    ready = set(df[df["Order_Fulfillment_Status"] == "Fulfillable"]["Order_Number"])
    left = {s: stock[s] - sum(q for n, sku, q in orders if sku == s and n in ready) for s in skus}
    rows = by_sku(df)
    for row in rows.values():
        sku = row["sku"]
        ordered = sum(q for _, s, q in orders if s == sku)
        assert (row["ordered"], row["stock"]) == (ordered, stock[sku])
        assert row["short"] == max(0, ordered - stock[sku])
        assert not numbers(row) & ready
    # Every blocked order is under at least one SKU, and whatever stock is
    # left at the end could not have covered what it is listed for.
    listed = {n for row in rows.values() for n in numbers(row)}
    assert listed == {n for n, _, _ in orders} - ready
    for row in rows.values():
        for o in row["orders"]:
            assert o["quantity"] > left[row["sku"]]
            if o["only"]:
                others = [(s, q) for n, s, q in orders if n == o["number"] and s != row["sku"]]
                assert all(n != o["number"] for r in rows.values() if r is not row for n in numbers(r))
                assert all(q <= stock[s] for s, q in others)


def test_orders_held_over_unlisted_skus_are_counted_beside_the_rows():
    df = run([("#1", "Z", 2), ("#2", "A", 1), ("#3", "A", 1), ("#3", "Y", 1)], {"A": 5})
    assert unlisted_blockers(df, order_payload(df)) == {"orders": 2, "skus": ["Y", "Z"]}
    assert rows_of(df) == []
    clean = run([("#1", "A", 9)], {"A": 5})
    assert unlisted_blockers(clean, order_payload(clean)) is None
