"""The run's self-check and data warnings: each on a frame broken on purpose."""

import pandas as pd
import pytest

from shopify_tool import self_check as sc
from shopify_tool import stock_ledger
from shopify_tool.core import analyse

ORDERS = {
    "Name": "Order_Number",
    "Lineitem sku": "SKU",
    "Lineitem quantity": "Quantity",
    "Shipping Method": "Shipping_Method",
}
STOCK = {"Артикул": "SKU", "Наличност": "Stock"}


def config(**extra):
    return {"column_mappings": {"orders": ORDERS, "stock": STOCK}, **extra}


def orders(*rows):
    rows = rows or (("#1", "A", 1), ("#1", "B", 2), ("#2", "A", 1))
    return pd.DataFrame([[*r, "DHL"] for r in rows], columns=list(ORDERS))


def stock(**levels):
    levels = levels or {"A": 10, "B": 10}
    return pd.DataFrame({"Артикул": list(levels), "Наличност": list(levels.values())})


def run(orders_df=None, stock_df=None, **extra):
    orders_df = orders() if orders_df is None else orders_df
    stock_df = stock() if stock_df is None else stock_df
    return analyse(orders_df, stock_df, config(**extra))


def codes(items):
    return [i["code"] for i in items]


def test_a_clean_run_passes_and_warns_of_nothing():
    result = run()
    assert result.checks == [] and result.warnings == []
    assert result.stats["self_check"] == {"failed": [], "warnings": []}


def test_sets_blank_skus_and_bonus_lines_do_not_fail_the_line_count():
    result = run(
        orders(("#1", "SET", 2), ("#1", None, 1), (None, "B", 1)),
        set_decoders={"SET": [{"sku": "A", "quantity": 1}, {"sku": "B", "quantity": 2}]},
        rules=[
            {
                "name": "gift",
                "level": "order",
                "conditions": [{"field": "item_count", "operator": "is greater than", "value": 0}],
                "actions": [{"type": "ADD_PRODUCT", "sku": "A", "quantity": 1}],
            }
        ],
    )
    assert result.checks == []


@pytest.fixture
def finished():
    """A clean result to break, with the frames that made it."""
    return orders(), run().final_df.copy()


def test_a_lost_line_fails(finished):
    orders_df, final = finished
    (failed,) = sc.check_result(orders_df, final.iloc[1:], config())
    assert failed["code"] == sc.LINES_MISMATCH and failed["examples"]


def test_stock_drawn_below_zero_fails(finished):
    orders_df, final = finished
    final.loc[final["SKU"] == "A", "Final_Stock"] = -1
    assert codes(sc.check_result(orders_df, final, config())) == [sc.NEGATIVE_STOCK_LEFT]


def test_a_negative_stock_cell_is_a_warning_not_a_failure():
    result = run(stock_df=stock(A=-2, B=10))
    assert result.checks == []
    assert codes(result.warnings) == [sc.NEGATIVE_STOCK]


def test_more_units_than_opening_stock_fails(finished):
    orders_df, final = finished
    final.loc[final["SKU"] == "A", "Stock"] = 1
    assert sc.OVER_ALLOCATED in codes(sc.check_result(orders_df, final, config()))


def test_a_fulfillable_order_with_an_uncovered_line_fails(finished):
    orders_df, final = finished
    final.loc[final["SKU"] == "B", "Final_Stock"] = None
    (failed,) = sc.check_result(orders_df, final, config())
    assert (failed["code"], failed["examples"]) == (sc.UNCOVERED_ORDER, ["#1"])


def test_a_check_that_breaks_is_reported_and_the_run_still_finishes(monkeypatch):
    monkeypatch.setattr(sc, "check_result", lambda *a: 1 / 0)
    result = run()
    assert codes(result.checks) == [sc.NOT_CHECKED]
    assert not result.final_df.empty


def test_a_blank_stock_cell_warns():
    result = run(stock_df=stock(A="", B=10))
    assert codes(result.warnings) == [sc.BLANK_STOCK]
    assert result.warnings[0]["examples"] == ["A"]


def test_bent_set_definitions_warn():
    found = sc.data_warnings(
        stock(),
        config(
            set_decoders={
                "S1": [{"sku": "S2", "quantity": 1}],
                "S2": [{"sku": "S1", "quantity": 1}],
                "S3": [{"sku": "", "quantity": 1}],
                "S4": [{"sku": "A", "quantity": 1}],
                "S4 ": [{"sku": "B", "quantity": 1}],
            }
        ),
    )
    assert codes(found) == [sc.DUPLICATE_SET, sc.SET_CYCLE, sc.SET_COMPONENT]


def test_a_product_sold_with_extras_is_not_a_cycle():
    decoders = {"N": [{"sku": "N", "quantity": 1}, {"sku": "A", "quantity": 1}]}
    assert sc.data_warnings(stock(), config(set_decoders=decoders)) == []


def test_an_invalid_rule_pattern_warns():
    rules = [
        {"name": "bad", "conditions": [{"operator": "matches regex", "value": "("}]},
        {"steps": [{"conditions": [{"operator": "does not match regex", "value": "["}]}]},
        {"name": "fine", "conditions": [{"operator": "matches regex", "value": "^A"}]},
    ]
    (found,) = sc.data_warnings(stock(), config(rules=rules))
    assert (found["code"], found["examples"]) == (sc.BAD_REGEX, ["bad", "#2"])


def test_a_line_with_no_number_for_quantity_is_never_claimed():
    frame = pd.DataFrame(
        {
            "Order_Number": ["#1", "#2"],
            "SKU": ["A", "C"],
            "Quantity": [None, None],
            "Stock": [5, None],
            "Final_Stock": [5, None],
            "Order_Fulfillment_Status": ["Not Fulfillable"] * 2,
        }
    )
    assert stock_ledger.claim(frame, ["#1", "#2"]) == ([], ["#1", "#2"])
    assert stock_ledger.shortfall(frame, "#1") == ["A"]
    assert stock_ledger.stock_left(frame) == {"A": 5.0}


def test_the_results_line_and_its_details():
    from gui.results_bridge import checks_view

    assert checks_view({"failed": [], "warnings": []}) == {
        "tone": "success", "title": "Checks passed", "failed": [], "warnings": [],
    }
    view = checks_view(
        {
            "failed": [{"code": sc.OVER_ALLOCATED, "count": 7, "examples": list("ABCDE")}],
            "warnings": [{"code": sc.BLANK_STOCK, "count": 1, "examples": ["X"]}],
        }
    )
    assert view["tone"] == "danger"
    assert view["title"] == "Checks failed: 1 · data warnings: 1"
    assert view["failed"] == ["More units given out than the stock file has, by SKU: 7 (A, B, C, D, E, …)"]


def test_results_without_a_self_check_show_no_line():
    from gui.results_bridge import ResultsBridge

    bridge = ResultsBridge()
    frame = run().final_df
    bridge.set_orders(frame)
    assert "checks" not in bridge.summary
    bridge.set_orders(frame, checks={"failed": [], "warnings": []})
    assert bridge.summary["checks"]["title"] == "Checks passed"
    bridge.set_orders(None, checks={"failed": []})
    assert bridge.summary == {}


def test_a_switched_off_rule_and_unused_root_conditions_are_not_read():
    bad = [{"operator": "matches regex", "value": "("}]
    rules = [
        {"name": "off", "enabled": False, "conditions": bad},
        {"name": "stepped", "conditions": bad, "steps": []},
    ]
    assert sc.data_warnings(stock(), config(rules=rules)) == []


def test_one_unreadable_group_does_not_hide_the_others():
    found = sc.data_warnings(stock(A="", B=1), config(rules=["not a rule"]))
    assert codes(found) == [sc.BLANK_STOCK, sc.NOT_CHECKED]


def test_a_text_set_quantity_is_a_broken_component():
    decoders = {"S": [{"sku": "A", "quantity": "2"}]}
    assert codes(sc.data_warnings(stock(), config(set_decoders=decoders))) == [sc.SET_COMPONENT]
