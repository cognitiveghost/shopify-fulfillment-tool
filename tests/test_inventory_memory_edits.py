"""Inventory memory follows the Results screen's edits (ADR 0012).

A real run in memory mode (or from a stock file), then the window's own verbs
on the frame it produced. Memory is what the next session starts from, so
every expected number here is stock on the shelf after the session's ready
orders are packed.
"""

from pathlib import Path

import pandas as pd
import pytest
from test_memory_baseline import MAPPINGS, MemoryProfile

from shopify_tool import core, fulfillment_history, report_jobs

ORDERS = [("#1", "A", 2), ("#2", "A", 3), ("#2", "B", 1)]
OPENING = {"A": 10.0, "B": 5.0, "C": 3.0}
AFTER_RUN = {"A": 5.0, "B": 4.0, "C": 3.0}


@pytest.fixture
def shop(tmp_path, monkeypatch, qapp):
    """shop() runs a session and returns the window holding its results."""
    from gui.main_window_pyside import MainWindow

    monkeypatch.setattr(fulfillment_history, "get_persistent_data_path", lambda _n: tmp_path / "h.csv")
    monkeypatch.setattr(
        core,
        "load_session_signals",
        lambda _pm, _cid: (pd.DataFrame(columns=["Order_Number", "Execution_Date", "Session"]), None),
    )
    windows = []

    def go(*, stock_file=False):
        pm = MemoryProfile(tmp_path, OPENING)
        pm.base_path = tmp_path
        session = tmp_path / "CLIENT_C" / "S1"
        (session / "analysis").mkdir(parents=True)
        orders = tmp_path / "orders.csv"
        pd.DataFrame(
            [{"Name": o, "Lineitem sku": s, "Lineitem quantity": q, "Shipping Method": "DHL"}
             for o, s, q in ORDERS]
        ).to_csv(orders, index=False)
        stock = None
        if stock_file:
            stock = tmp_path / "stock.csv"
            pd.DataFrame(
                [{"Артикул": s, "Име": f"{s} name", "Наличност": q} for s, q in OPENING.items()]
            ).to_csv(stock, index=False)
        ok, message, df, stats = core.run_full_analysis(
            str(stock) if stock else None, str(orders), str(tmp_path / "out"), ",", ",",
            {"column_mappings": MAPPINGS}, client_id="C", profile_manager=pm,
            session_path=str(session),
        )
        assert ok, message
        assert pm.memory["skus"] == AFTER_RUN

        window = MainWindow()
        windows.append(window)
        window.profile_manager = pm
        window.write_queue = None  # write on this thread
        window.current_client_id = "C"
        window.session_path = str(session)
        window.session_manager = None
        window.active_profile_config = {
            "column_mappings": MAPPINGS, "settings": {}, "inventory_memory": {"enabled": True},
        }
        window.stock_file_path = str(stock) if stock else None
        window.analysis_results_df = df
        window.analysis_stats = stats
        return window

    yield go
    for window in windows:
        window.close()


def left(window) -> dict:
    return window.profile_manager.memory["skus"]


def line(window, order, sku) -> int:
    """The line's index inside its order, as the side panel counts it."""
    df = window.analysis_results_df
    return list(df[df["Order_Number"] == order]["SKU"]).index(sku)


EDITS = {
    "add a product that fits": (
        lambda w: w.actions_handler.add_product("#1", "C", 2), {"A": 5, "B": 4, "C": 1}),
    "add a product that blocks the order": (
        lambda w: w.actions_handler.add_product("#1", "C", 9), {"A": 7, "B": 4, "C": 3}),
    "hold an order": (
        lambda w: w.actions_handler.set_order_fulfillable("#1", False), {"A": 7, "B": 4, "C": 3}),
    "exclude an order": (
        lambda w: w.actions_handler.remove_entire_order("#2"), {"A": 8, "B": 5, "C": 3}),
    "exclude checked orders": (
        lambda w: w.actions_handler.bulk_delete_orders(["#2"]), {"A": 8, "B": 5, "C": 3}),
    "hold checked orders": (
        lambda w: w.actions_handler.bulk_change_status(["#1", "#2"], False), {"A": 10, "B": 5, "C": 3}),
    "raise a quantity": (
        lambda w: w.actions_handler.change_line_quantity("#1", line(w, "#1", "A"), "A", 4),
        {"A": 3, "B": 4, "C": 3}),
    "remove a line": (
        lambda w: w.actions_handler.remove_line("#2", line(w, "#2", "B"), "B"), {"A": 5, "B": 5, "C": 3}),
}


@pytest.mark.parametrize("stock_file", [False, True], ids=["memory-run", "stock-file-run"])
@pytest.mark.parametrize("name", EDITS)
def test_memory_follows_an_edit_and_its_undo(shop, name, stock_file):
    edit, expected = EDITS[name]
    window = shop(stock_file=stock_file)

    edit(window)
    assert left(window) == expected

    window.undo_last_operation()
    assert left(window) == AFTER_RUN


def test_mark_ready_after_hold_draws_again(shop):
    window = shop()
    window.actions_handler.set_order_fulfillable("#1", False)
    window.actions_handler.set_order_fulfillable("#1", True)
    assert left(window) == AFTER_RUN


def test_several_edits_undone_one_by_one_return_to_the_run(shop):
    window = shop()
    window.actions_handler.add_product("#1", "C", 1)
    window.actions_handler.set_order_fulfillable("#2", False)
    window.actions_handler.remove_entire_order("#1")
    assert left(window) == OPENING

    for expected in ({"A": 8, "B": 5, "C": 2}, {"A": 5, "B": 4, "C": 2}, AFTER_RUN):
        window.undo_last_operation()
        assert left(window) == expected


def test_a_sku_the_stock_file_lacks_is_remembered_at_zero_until_undone(shop):
    window = shop(stock_file=True)
    window.actions_handler.add_product("#1", "NEW", 1)  # blocks #1: none in stock
    assert left(window) == {"A": 7, "B": 4, "C": 3, "NEW": 0}
    window.undo_last_operation()
    assert left(window) == AFTER_RUN


# --- excluding the last order (the saved result is empty) --------------------

EXCLUDE_ALL = {
    "checked orders": lambda w: w.actions_handler.bulk_delete_orders(["#1", "#2"]),
    "one by one": lambda w: [w.actions_handler.remove_entire_order(o) for o in ("#1", "#2")],
}


def saved(window) -> pd.DataFrame:
    return pd.read_pickle(Path(window.session_path) / "analysis" / "current_state.pkl")


def history(window) -> list:
    pm = window.profile_manager
    return fulfillment_history.load(fulfillment_history.history_path(pm, "C"))["Order_Number"].tolist()


@pytest.mark.parametrize("name", EXCLUDE_ALL)
def test_excluding_every_order_saves_that_and_gives_the_stock_back(shop, name):
    window = shop()

    EXCLUDE_ALL[name](window)

    assert saved(window).empty
    assert left(window) == OPENING
    assert history(window) == []


def test_an_emptied_session_reopens_empty_and_undo_brings_the_orders_back(shop):
    window = shop()
    window.actions_handler.bulk_delete_orders(["#1", "#2"])

    window._reset_session_state()
    assert window._load_session_analysis(window.session_path)
    assert window.analysis_results_df.empty
    window._update_all_views()
    window.undo_manager.reload_session_history()

    window.undo_last_operation()

    assert sorted(set(saved(window)["Order_Number"])) == ["#1", "#2"]
    assert left(window) == AFTER_RUN
    assert sorted(set(history(window))) == ["#1", "#2"]


def test_excluding_every_order_withdraws_the_packing_list(shop):
    window = shop()
    listed = Path(window.session_path) / "packing_lists" / "Morning.json"
    listed.parent.mkdir()
    listed.write_text("{}")
    window._list_fingerprints = {"Morning": report_jobs.packing_fingerprint(window.analysis_results_df)}

    window.actions_handler.bulk_delete_orders(["#1", "#2"])

    assert not listed.exists()
