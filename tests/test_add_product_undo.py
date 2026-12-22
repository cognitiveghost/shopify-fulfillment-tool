"""Undo of a hand-added line, and how typed tags are spelled."""

import json
from types import SimpleNamespace

import pandas as pd
import pytest

from shopify_tool.undo_manager import UndoManager


def frame():
    return pd.DataFrame(
        {
            "Order_Number": ["#1", "#1", "#2"],
            "SKU": ["A", "B", "A"],
            "Quantity": [1, 1, 1],
            "Stock": [5, 5, 5],
            "Final_Stock": [3, 4, 3],
            "Order_Fulfillment_Status": ["Fulfillable"] * 3,
        }
    )


def added(df, sku="C"):
    """The frame after Add product put a line on #1 that blocked it."""
    out = df.copy()
    out.loc[out["Order_Number"] == "#1", "Order_Fulfillment_Status"] = "Not Fulfillable"
    row = {
        "Order_Number": "#1", "SKU": sku, "Quantity": 9, "Stock": 0, "Final_Stock": 0,
        "Order_Fulfillment_Status": "Not Fulfillable", "Source": "Manual",
    }
    return pd.concat([out, pd.DataFrame([row])], ignore_index=True)


@pytest.fixture
def session(tmp_path):
    before = frame()
    window = SimpleNamespace(
        session_path=tmp_path, current_client_id="M", analysis_stats=None,
        analysis_results_df=added(before),
    )
    (tmp_path / "manual_additions.json").write_text(
        json.dumps([{"sku": "X", "timestamp": "t0"}, {"sku": "C", "timestamp": "t1"}]),
        encoding="utf-8",
    )
    manager = UndoManager(window)
    manager.record_operation(
        "add_product",
        "Added 9x C to order #1",
        {"order_number": "#1", "sku": "C", "position": 3, "added_at": "t1",
         "status_after": "Not Fulfillable"},
        before[before["Order_Number"] == "#1"],
    )
    return window, tmp_path


def test_undo_removes_the_line_and_releases_the_order_after_reopening(session):
    window, path = session
    ok, message = UndoManager(window).undo()  # a fresh manager: the history file
    assert ok, message
    df = window.analysis_results_df
    assert list(df["SKU"]) == ["A", "B", "A"]
    assert set(df["Order_Fulfillment_Status"]) == {"Fulfillable"}
    left = json.loads((path / "manual_additions.json").read_text(encoding="utf-8"))
    assert [e["timestamp"] for e in left] == ["t0"]


def test_undo_never_removes_a_line_it_did_not_add(session):
    window, _ = session
    window.analysis_results_df = frame()  # the added line is already gone
    ok, _message = UndoManager(window).undo()
    assert not ok
    assert len(window.analysis_results_df) == 3


@pytest.mark.parametrize(
    "typed, stored",
    [("gift box", "GIFT BOX"), ("urgent", "Urgent"), ("VIP", "vip"), (" x ", "X")],
)
def test_a_typed_tag_is_capitals_unless_the_name_exists(typed, stored):
    from gui.actions_handler import ActionsHandler

    handler = SimpleNamespace(
        mw=SimpleNamespace(
            active_profile_config={"tag_categories": {"p": {"tags": ["Urgent"]}}},
            analysis_results_df=pd.DataFrame({"Internal_Tags": ['["vip"]']}),
        )
    )
    assert ActionsHandler._tag_name(handler, typed) == stored


def test_undo_keeps_a_status_changed_after_the_add(session):
    window, _ = session
    df = window.analysis_results_df
    df.loc[df["Order_Number"] == "#1", "Order_Fulfillment_Status"] = "Fulfillable"
    manager = UndoManager(window)
    ok, message = manager.undo()
    assert ok, message
    assert set(window.analysis_results_df["Order_Fulfillment_Status"]) == {"Fulfillable"}


def test_undo_never_oversells_stock_taken_since_the_add(session):
    window, _ = session
    df = window.analysis_results_df
    df.loc[df["SKU"] == "A", "Stock"] = 1  # only #2's line can be covered now
    manager = UndoManager(window)
    ok, message = manager.undo()
    assert ok, message
    rows = window.analysis_results_df
    assert set(rows.loc[rows["Order_Number"] == "#1", "Order_Fulfillment_Status"]) == {
        "Not Fulfillable"
    }


def test_a_column_save_on_an_unreadable_config_writes_nothing(tmp_path):
    from shopify_tool.profile_manager import ProfileManager, ProfileManagerError

    manager = ProfileManager(base_path=str(tmp_path))
    manager.create_client_profile("M", "M Cosmetics")
    path = manager.clients_dir / "CLIENT_M" / "client_config.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ProfileManagerError):
        manager.modify_client_config("M", lambda config: None)
    assert path.read_text(encoding="utf-8") == "{not json"
