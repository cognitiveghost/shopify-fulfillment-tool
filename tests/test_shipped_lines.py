"""Lines the export says are already shipped are not packed again."""

import pandas as pd
import pytest

from gui.export_state import _fulfilled_warning
from gui.order_desk import OrderDesk
from gui.orders_view import classify_columns, order_payload
from gui.results_bridge import checks_view
from shopify_tool import core, preflight, stock_ledger
from shopify_tool.shipped_lines import NothingLeft, split_shipped

STATUS = "Lineitem fulfillment status"
MAPPINGS = {
    "Name": "Order_Number", "Lineitem sku": "SKU", "Lineitem quantity": "Quantity",
    "Lineitem name": "Product_Name", "Shipping Method": "Shipping_Method",
    "Shipping Name": "Customer", "Tags": "Tags", "Notes": "Notes",
}
STOCK = pd.DataFrame({"SKU": ["TEE", "CAP", "MUG"], "Stock": [10, 10, 10]})


def orders(*rows) -> pd.DataFrame:
    """(order, sku, quantity, status) rows, order fields on each order's first line."""
    out, seen = [], set()
    for order, sku, qty, status in rows:
        first = order not in seen
        seen.add(order)
        out.append({
            "Name": order, "Lineitem sku": sku, "Lineitem quantity": qty,
            "Lineitem name": f"{sku} thing", STATUS: status,
            "Shipping Method": "Speedy" if first else None,
            "Shipping Name": f"Person {order}" if first else None,
            "Tags": "vip" if first else None,
            "Notes": "ring first" if first else None,
        })
    return pd.DataFrame(out)


def run(frame, stock=STOCK, **config):
    return core.analyse(
        frame, stock.copy(),
        {"column_mappings": {"orders": MAPPINGS, "stock": {}}, **config},
    )


def lines(result) -> list[tuple]:
    df = result.final_df
    return sorted(zip(df["Order_Number"], df["SKU"], df["Quantity"].astype(int)))


def test_a_fulfilled_line_is_left_out_and_draws_no_stock():
    result = run(orders(("#1", "TEE", 2, "fulfilled"), ("#1", "CAP", 1, "pending")))
    assert lines(result) == [("#1", "CAP", 1)]
    assert result.stats["self_check"]["failed"] == []
    assert result.stats["self_check"]["shipped"] == {
        "lines": 1, "partial": [],
        "orders": [{"order": "#1", "items": ["TEE ×2"], "all": False}],
    }
    assert result.stats["total_items_to_write_off"] == 1


def test_the_order_keeps_its_first_line_fields_when_that_line_shipped():
    row = run(orders(("#1", "TEE", 1, "fulfilled"), ("#1", "CAP", 1, "pending"))).final_df.iloc[0]
    assert row["Shipping_Method"] == "Speedy"
    assert row["Customer"] == "Person #1"
    assert row["Tags"] == "vip"
    assert row["Notes"] == "ring first"


def test_an_order_with_nothing_left_is_gone_and_named():
    result = run(orders(("#1", "TEE", 1, "fulfilled"), ("#2", "CAP", 1, "pending")))
    assert lines(result) == [("#2", "CAP", 1)]
    assert result.stats["self_check"]["shipped"]["orders"] == [
        {"order": "#1", "items": ["TEE ×1"], "all": True}
    ]
    assert result.analysis_data["total_orders"] == 1


def test_a_file_with_every_line_shipped_is_refused():
    with pytest.raises(ValueError, match="already shipped"):
        run(orders(("#1", "TEE", 1, "fulfilled")))


def test_a_partial_line_stays_and_flags_its_order():
    result = run(orders(("#1", "TEE", 5, "partial"), ("#2", "CAP", 1, "pending")))
    assert lines(result) == [("#1", "TEE", 5), ("#2", "CAP", 1)]
    assert result.stats["self_check"]["shipped"] == {"lines": 0, "orders": [], "partial": ["#1"]}
    flags = {o["Order_Number"]: o["Part_Shipped"] for o in order_payload(result.final_df)}
    assert flags == {"#1": True, "#2": False}


@pytest.mark.parametrize("status", ["pending", "", None, "restocked", "unfulfilled", "shipped?"])
def test_any_other_status_changes_nothing(status):
    result = run(orders(("#1", "TEE", 1, status)))
    assert lines(result) == [("#1", "TEE", 1)]
    assert "shipped" not in result.stats["self_check"]
    assert "Part_Shipped" not in result.final_df.columns


def test_spacing_and_case_of_the_status_do_not_matter():
    frame = orders(("#1", "TEE", 1, " Fulfilled "), ("#1", "CAP", 1, "PARTIAL"))
    frame = frame.rename(columns={STATUS: "Lineitem Fulfillment Status "})
    assert lines(run(frame)) == [("#1", "CAP", 1)]


def test_a_file_without_the_column_is_untouched():
    frame = orders(("#1", "TEE", 1, "fulfilled")).drop(columns=STATUS)
    same, found = split_shipped(frame, MAPPINGS)
    assert same is frame
    assert found is None


def test_only_the_shipped_one_of_two_lines_with_the_same_sku_goes():
    result = run(orders(("#1", "TEE", 2, "fulfilled"), ("#1", "TEE", 3, "pending")))
    assert lines(result) == [("#1", "TEE", 3)]
    assert result.stats["self_check"]["failed"] == []


def test_a_line_without_a_number_stays_with_its_order_when_the_line_above_goes():
    frame = orders(
        ("#1", "MUG", 1, "pending"), ("#2", "TEE", 1, "fulfilled"), ("#2", "CAP", 1, "pending")
    )
    frame.loc[2, "Name"] = None
    result = run(frame)
    assert lines(result) == [("#1", "MUG", 1), ("#2", "CAP", 1)]


def test_a_shipped_line_without_sku_no_longer_holds_the_order():
    result = run(orders(("#1", None, 1, "fulfilled"), ("#1", "CAP", 1, "pending")))
    assert set(result.final_df["Order_Fulfillment_Status"]) == {"Fulfillable"}
    assert result.stats["self_check"]["shipped"]["orders"][0]["items"] == ["None thing ×1"]


def test_a_shipped_set_is_left_out_whole():
    result = run(
        orders(("#1", "KIT", 1, "fulfilled"), ("#1", "MUG", 1, "pending")),
        set_decoders={"KIT": [{"sku": "TEE", "quantity": 1}, {"sku": "CAP", "quantity": 1}]},
    )
    assert lines(result) == [("#1", "MUG", 1)]
    assert result.stats["self_check"]["failed"] == []


def test_a_partial_set_keeps_its_flag_on_the_components():
    result = run(
        orders(("#1", "KIT", 1, "partial")),
        set_decoders={"KIT": [{"sku": "TEE", "quantity": 1}, {"sku": "CAP", "quantity": 1}]},
    )
    assert list(result.final_df["Part_Shipped"]) == [True, True]


def test_the_new_columns_are_line_level_even_on_one_line_orders():
    result = run(orders(("#1", "TEE", 1, "fulfilled"), ("#1", "CAP", 1, "pending")))
    _order_level, line_level = classify_columns(result.final_df)
    assert {"Part_Shipped", "Shipped_Before"} <= set(line_level)


def test_the_results_banner_names_every_left_out_order():
    rows = [(f"#{n}", "TEE", 1, "fulfilled") for n in range(8)]
    rows.append(("#9", "CAP", 1, "partial"))
    view = checks_view(run(orders(*rows)).stats["self_check"])
    assert "already shipped, left out: 8" in view["title"]
    assert "partly shipped orders: 1" in view["title"]
    assert len(view["notes"]) == 10  # and the count of fulfilled orders


def test_the_excel_report_has_its_own_sheet(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    orders_file, stock_file = tmp_path / "orders.csv", tmp_path / "stock.csv"
    orders(("#1", "TEE", 1, "fulfilled"), ("#2", "CAP", 1, "partial")).to_csv(orders_file, index=False)
    STOCK.to_csv(stock_file, index=False)
    ok, path, _df, _stats = core.run_full_analysis(
        str(stock_file), str(orders_file), str(tmp_path / "out"), ",", ",",
        {"column_mappings": {"orders": MAPPINGS, "stock": {"SKU": "SKU", "Stock": "Stock"}}},
    )
    assert ok, path
    sheet = openpyxl.load_workbook(path)["Already shipped"]
    assert [row[0] for row in sheet.iter_rows(values_only=True)] == ["Order", "#1", "#2"]


def test_a_line_added_by_a_rule_is_not_marked_partly_sent():
    rule = {
        "name": "gift", "enabled": True, "level": "article",
        "conditions": [{"field": "SKU", "operator": "equals", "value": "TEE"}],
        "actions": [{"type": "ADD_PRODUCT", "sku": "CAP", "quantity": 1}],
    }
    df = run(orders(("#1", "TEE", 1, "partial")), rules=[rule]).final_df
    assert dict(zip(df["SKU"], df["Part_Shipped"].astype(bool))) == {"TEE": True, "CAP": False}


def test_shipped_lines_above_the_first_number_are_named():
    frame = orders(("#1", "TEE", 1, "fulfilled"), ("#1", "CAP", 1, "pending"), ("#2", "MUG", 1, "pending"))
    frame.loc[[0, 1], "Name"] = None
    result = run(frame)
    assert result.stats["self_check"]["shipped"]["orders"][0]["order"] == "(no order number)"
    orphan = result.final_df[result.final_df["SKU"] == "CAP"].iloc[0]
    assert orphan["Shipping_Method"] == "Speedy"


def test_a_shipped_line_is_not_a_repeated_line_for_the_file_check():
    frame = orders(("#1", "TEE", 1, "fulfilled"), ("#1", "TEE", 1, "pending"))
    headers = list(frame.columns)
    codes = [f.code for f in preflight.check_orders(frame, headers, MAPPINGS)]
    assert preflight.DUPLICATE_LINES not in codes


def test_a_rerun_from_stock_memory_does_not_give_shipped_units_back(tmp_path):
    session = tmp_path / "session"
    (session / "analysis").mkdir(parents=True)
    config = {"column_mappings": {"orders": MAPPINGS, "stock": {}}}
    core.write_memory_baseline(session, {"TEE": 10, "CAP": 10}, {})
    baseline = core.baseline_stock_df(core.read_memory_baseline(session))
    pending = orders(("#1", "TEE", 2, "pending"), ("#1", "CAP", 1, "pending"))
    run(pending, stock=baseline).final_df.to_pickle(session / "analysis" / "current_state.pkl")

    shipped = orders(("#1", "TEE", 2, "fulfilled"), ("#1", "CAP", 1, "pending"))
    stock = core._draw_shipped_from_baseline(shipped, config, session)
    result = run(shipped, stock=stock)
    left = core.build_inventory_snapshot(result.final_df, stock)
    assert left == {"TEE": 8, "CAP": 9}

    # Saved, the run after that takes nothing more off.
    core.write_memory_baseline(session, **config["_memory_baseline_new"])
    result.final_df.to_pickle(session / "analysis" / "current_state.pkl")
    again = core._draw_shipped_from_baseline(shipped, dict(config), session)
    assert core.build_inventory_snapshot(run(shipped, stock=again).final_df, again) == left


def test_the_panel_beside_the_shop_says_what_already_went():
    result = run(orders(("#1", "TEE", 1, "fulfilled"), ("#1", "CAP", 2, "partial")))
    desk = OrderDesk.__new__(OrderDesk)
    desk._note, desk._stale = "", False
    note = desk._note_for(order_payload(result.final_df)[0])
    assert "TEE ×1" in note
    assert "Some units already sent: CAP" in note


# --- counting shipped lines (the Setup switch) --------------------------------


def test_counted_lines_run_like_any_other_and_are_marked():
    result = run(
        orders(("#1", "TEE", 2, "fulfilled"), ("#1", "CAP", 1, "pending")),
        _include_shipped=True,
    )
    assert lines(result) == [("#1", "CAP", 1), ("#1", "TEE", 2)]
    assert result.stats["self_check"]["failed"] == []
    assert result.stats["self_check"]["include_shipped"] is True
    assert result.stats["self_check"]["shipped"] == {
        "lines": 1, "partial": [], "counted": True,
        "orders": [{"order": "#1", "items": ["TEE ×2"], "all": False}],
    }
    assert core.counts_shipped(result.final_df)
    order = order_payload(result.final_df)[0]
    assert order["Already_Shipped"] is True and order["Part_Shipped"] is False
    assert "Already_Shipped" in classify_columns(result.final_df)[1]
    view = checks_view(result.stats["self_check"])
    assert "counted: 1" in view["title"]
    assert view["notes"][1:] == ["#1: already shipped, counted (TEE ×2)"]


def test_a_file_with_every_line_shipped_runs_when_counted():
    result = run(orders(("#1", "TEE", 1, "fulfilled")), _include_shipped=True)
    assert lines(result) == [("#1", "TEE", 1)]


def test_a_file_without_shipped_lines_is_unchanged_by_the_switch():
    frame = orders(("#1", "TEE", 1, "pending"))
    result = run(frame, _include_shipped=True)
    assert not core.counts_shipped(result.final_df)
    assert "shipped" not in result.stats["self_check"]
    assert result.stats["self_check"]["include_shipped"] is True


def _memory_session(tmp_path, stock):
    """run_full_analysis from inventory memory alone, with memory that keeps state."""
    from unittest.mock import Mock

    memory = {"enabled": True, "skus": dict(stock), "session": "earlier"}
    profiles = Mock()
    profiles.get_inventory_memory.side_effect = lambda *_: dict(memory)
    profiles.load_shopify_config.side_effect = lambda *_: {"inventory_memory": dict(memory)}
    profiles.load_client_config.return_value = {}
    profiles.base_path = tmp_path
    profiles.get_client_directory.return_value = tmp_path

    def save(_client, skus, names_dict=None, session=None, only_if_session=None):
        memory.update(skus=skus, session=session)

    profiles.save_inventory_memory.side_effect = save
    session = tmp_path / "2026-01-01_1"
    for part in ("input", "analysis"):
        (session / part).mkdir(parents=True)

    sessions = Mock()
    sessions.get_input_dir.return_value = session / "input"
    sessions.get_analysis_dir.return_value = session / "analysis"
    sessions.get_session_info.return_value = {}

    def go(frame, counted):
        orders_file = tmp_path / "orders.csv"
        frame.to_csv(orders_file, index=False)
        ok, message, _df, _stats = core.run_full_analysis(
            None, str(orders_file), None, ",", ",",
            {"column_mappings": {"orders": MAPPINGS, "stock": {}}, "_include_shipped": counted},
            client_id="TEST", profile_manager=profiles, session_manager=sessions,
            session_path=str(session),
        )
        assert ok, message
        return memory["skus"]["TEE"]

    go.session, go.profiles, go.memory = session, profiles, memory
    return go


def test_switching_back_and_forth_counts_the_shipped_units_the_same_each_time(tmp_path):
    go = _memory_session(tmp_path, {"TEE": 10})
    frame = orders(("#1", "TEE", 3, "fulfilled"), ("#2", "TEE", 2, "pending"))
    assert [go(frame, c) for c in (False, True, False, True, False)] == [8, 5, 8, 5, 8]


def test_a_line_that_shipped_since_it_was_drawn_stays_drawn_once(tmp_path):
    go = _memory_session(tmp_path, {"TEE": 10})
    assert go(orders(("#1", "TEE", 3, "pending"), ("#2", "TEE", 2, "pending")), False) == 5
    frame = orders(("#1", "TEE", 3, "fulfilled"), ("#2", "TEE", 2, "pending"))
    assert [go(frame, c) for c in (False, True, False, True)] == [5, 5, 5, 5]


def test_one_sku_both_shipped_and_pending_in_an_order_stays_put_on_reruns(tmp_path):
    go = _memory_session(tmp_path, {"TEE": 10})
    frame = orders(("#1", "TEE", 2, "fulfilled"), ("#1", "TEE", 1, "pending"))
    assert [go(frame, False) for _ in range(4)] == [9, 9, 9, 9]


def test_a_line_back_to_pending_is_not_taken_twice(tmp_path):
    go = _memory_session(tmp_path, {"TEE": 10})
    waiting = orders(("#1", "TEE", 2, "pending"), ("#2", "TEE", 1, "pending"))
    sent = orders(("#1", "TEE", 2, "fulfilled"), ("#2", "TEE", 1, "pending"))
    assert [go(f, False) for f in (waiting, sent, waiting, sent, waiting)] == [7] * 5


def test_counting_does_not_return_units_of_an_order_the_export_no_longer_lists(tmp_path):
    go = _memory_session(tmp_path, {"TEE": 10})
    go(orders(("#1", "TEE", 2, "pending"), ("#2", "TEE", 1, "pending")), False)
    go(orders(("#1", "TEE", 2, "fulfilled"), ("#2", "TEE", 1, "pending")), False)
    later = orders(("#2", "TEE", 1, "pending"))
    assert [go(later, c) for c in (False, True, False)] == [7, 7, 7]


def test_removing_a_counted_line_gives_its_units_back_to_memory(tmp_path):
    from gui.main_window_pyside import follow_inventory_memory

    go = _memory_session(tmp_path, {"TEE": 10})
    frame = orders(("#1", "TEE", 3, "fulfilled"), ("#2", "TEE", 2, "pending"))
    assert go(frame, True) == 5
    df = pd.read_pickle(go.session / "analysis" / "current_state.pkl")
    left = stock_ledger.with_stock_left(df[df["Order_Number"] != "#1"])  # as removing it does
    follow_inventory_memory(go.profiles, "TEST", str(go.session), left)
    assert go.memory["skus"]["TEE"] == 8


def test_fulfilled_orders_left_out_are_counted_in_a_warning():
    view = checks_view(run(orders(
        ("#1", "TEE", 1, "fulfilled"), ("#2", "CAP", 1, "fulfilled"), ("#3", "MUG", 1, "pending"),
    )).stats["self_check"])
    assert view["notes"][0].startswith("Fulfilled orders left out: 2.")


def test_a_file_of_only_fulfilled_orders_says_how_many_and_how_to_bring_them_in(tmp_path):
    orders_file, stock_file = tmp_path / "orders.csv", tmp_path / "stock.csv"
    orders(("#1", "TEE", 1, "fulfilled"), ("#2", "CAP", 1, "fulfilled")).to_csv(orders_file, index=False)
    STOCK.to_csv(stock_file, index=False)
    ok, message, _df, _stats = core.run_full_analysis(
        str(stock_file), str(orders_file), str(tmp_path / "out"), ",", ",",
        {"column_mappings": {"orders": MAPPINGS, "stock": {"SKU": "SKU", "Stock": "Stock"}}},
    )
    assert not ok and isinstance(message, NothingLeft)
    assert "left out: 2." in message and "Count already shipped items" in message


def test_the_export_panel_warns_about_fulfilled_orders_without_holding_them_back():
    df = run(orders(("#1", "TEE", 1, "fulfilled"), ("#2", "CAP", 1, "pending")), _include_shipped=True).final_df
    assert "Shopify: 1." in _fulfilled_warning(df)
    assert _fulfilled_warning(run(orders(("#2", "CAP", 1, "pending"))).final_df) == ""
