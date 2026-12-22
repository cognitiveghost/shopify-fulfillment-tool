"""The screen says "Ready"; what is stored and filtered on stays "Fulfillable"."""

from pathlib import Path

import pandas as pd

from shopify_tool import stock_ledger
from shopify_tool.report_filters import apply_report_filters

ROOT = Path(__file__).resolve().parents[1]


def test_the_stored_values_did_not_move():
    assert stock_ledger.FULFILLABLE == "Fulfillable"
    assert stock_ledger.NOT_FULFILLABLE == "Not Fulfillable"


def test_a_saved_report_filter_on_fulfillable_still_matches():
    df = pd.DataFrame(
        {"Order_Number": ["1", "2"], "Order_Fulfillment_Status": ["Fulfillable", "Not Fulfillable"]}
    )
    kept = apply_report_filters(
        df, [{"field": "Order_Fulfillment_Status", "operator": "==", "value": "Fulfillable"}]
    )
    assert list(kept["Order_Number"]) == ["1"]


def test_no_code_compares_a_stored_status_with_the_screen_word():
    for path in [*ROOT.glob("gui/**/*.py"), *ROOT.glob("gui/web/*.js"), *ROOT.glob("shopify_tool/**/*.py")]:
        text = path.read_text(encoding="utf-8")
        assert 'FULFILLABLE = "Ready"' not in text, path
        assert 'Order_Fulfillment_Status"] == "Ready"' not in text, path


def test_the_server_line_follows_the_share(tmp_path):
    from gui.ui_manager import _reachable

    assert not _reachable(tmp_path)
    (tmp_path / "Clients").mkdir()
    assert _reachable(tmp_path)
