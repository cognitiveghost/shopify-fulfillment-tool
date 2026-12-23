"""The smaller bugs left over from the 2026-12-23 overnight run and recheck."""

import json

import openpyxl
import pandas as pd
import pytest
from pypdf import PdfReader

from shared import atomic_write
from shopify_tool import analysis, core, pdf_processor, preflight, stock_ledger
from shopify_tool.profile_manager import ProfileManager
from shopify_tool.rules import RuleEngine
from shopify_tool.session_manager import SessionManager


def _orders(quantity):
    return pd.DataFrame(
        {
            "Order_Number": ["1", "2"],
            "SKU": ["A", "A"],
            "Quantity": [quantity, 1],
            "Order_Fulfillment_Status": ["Not Fulfillable", "Fulfillable"],
            "Stock": [10, 10],
            "Final_Stock": [9, 9],
        }
    )


@pytest.mark.parametrize("quantity", [-5, 1.5])
def test_an_impossible_quantity_is_named_as_such_not_as_missing_stock(quantity):
    ok, message, _ = analysis.toggle_order_fulfillment(_orders(quantity), "1")

    assert not ok
    assert "invalid quantity" in message
    assert stock_ledger.bad_quantity_skus(_orders(quantity), "1") == ["A"]


def test_a_fractional_quantity_is_warned_about_before_the_run():
    df = pd.DataFrame({"Name": ["1"], "Lineitem sku": ["A"], "Lineitem quantity": [1.5]})
    columns = {"Name": "Order_Number", "Lineitem sku": "SKU", "Lineitem quantity": "Quantity"}

    codes = [f.code for f in preflight.check_orders(df, list(df.columns), columns)]

    assert preflight.FRACTIONAL_QUANTITY in codes


def test_a_rule_cannot_make_a_line_ship_less_than_nothing():
    df = pd.DataFrame({"Quantity": [1.0, 5.0], "Two": [2.0, 2.0]})
    rule = {
        "name": "r",
        "steps": [
            {
                "conditions": [{"field": "Two", "operator": "equals", "value": "2"}],
                "match": "ALL",
                "actions": [
                    {
                        "type": "CALCULATE",
                        "operation": "subtract",
                        "field1": "Quantity",
                        "field2": "Two",
                        "target": "Quantity",
                    }
                ],
            }
        ],
    }

    assert RuleEngine([rule]).apply(df)["Quantity"].tolist() == [1.0, 3.0]


def test_a_file_held_open_is_named_not_its_temp_file(tmp_path, monkeypatch):
    def locked(src, dst):
        raise PermissionError(13, "locked", str(src))

    monkeypatch.setattr(atomic_write, "replace_with_retry", locked)

    with pytest.raises(PermissionError) as caught:
        atomic_write.atomic_write_json(tmp_path / "DHL.json", {}, retry_delay=0)

    assert caught.value.filename == str(tmp_path / "DHL.json")


def test_a_name_starting_with_equals_stays_text_in_the_packing_list(tmp_path):
    from shopify_tool import packing_lists

    df = pd.DataFrame(
        {
            "Order_Number": ["1"],
            "SKU": ["=1+1"],
            "Product_Name": ["=HYPERLINK()"],
            "Warehouse_Name": ["=HYPERLINK()"],
            "Quantity": [1],
            "Shipping_Provider": ["DHL"],
            "Order_Fulfillment_Status": ["Fulfillable"],
            "Destination_Country": ["BG"],
        }
    )
    out = tmp_path / "DHL.xlsx"

    packing_lists.create_packing_list(df, str(out), report_name="DHL")

    cells = [c for row in openpyxl.load_workbook(out).active.iter_rows() for c in row]
    assert [c for c in cells if c.data_type == "f"] == []
    assert "=1+1" in [c.value for c in cells]


def test_a_cp1251_file_is_told_apart_from_a_broken_one(tmp_path):
    bulgarian = tmp_path / "cp1251.csv"
    bulgarian.write_bytes("SKU,Име\nA,Крем\n".encode("cp1251"))
    good = tmp_path / "utf8.csv"
    good.write_text("SKU,Име\nA,Крем\n", encoding="utf-8-sig")

    assert not core.is_utf8_text(bulgarian)
    assert core.is_utf8_text(good)
    assert core.is_utf8_text(tmp_path / "missing.csv")


def test_a_cyrillic_reference_prints_as_text_with_no_barcode():
    overlay = pdf_processor.create_reference_overlay("Подарък", 288, 432)

    assert "Подарък" in PdfReader(overlay).pages[0].extract_text()


def test_the_session_fallback_counts_the_orders_in_analysis_data(tmp_path):
    (tmp_path / "analysis").mkdir()
    data = {"orders": [{"order_number": "1", "items": [{}, {}]}, {"order_number": "2", "items": [{}]}]}
    (tmp_path / "analysis" / "analysis_data.json").write_text(json.dumps(data))

    statistics = SessionManager.calculate_session_statistics(
        SessionManager.__new__(SessionManager), str(tmp_path)
    )

    assert (statistics["total_orders"], statistics["total_items"]) == (2, 3)


def test_a_reserved_client_id_is_refused():
    assert ProfileManager.validate_client_id("CON") == (False, "'CON' is a reserved system name")


def test_float_noise_does_not_stop_a_quantity_rule():
    df = pd.DataFrame({"Quantity": [1.0], "Total": [69.3], "Price": [9.9]})
    rule = {
        "name": "r",
        "steps": [
            {
                "conditions": [{"field": "Price", "operator": "equals", "value": "9.9"}],
                "match": "ALL",
                "actions": [
                    {"type": "CALCULATE", "operation": "divide", "field1": "Total",
                     "field2": "Price", "target": "Quantity"}
                ],
            }
        ],
    }

    assert RuleEngine([rule]).apply(df)["Quantity"].tolist() == [7.0]


def test_the_dropdown_paints_its_own_selected_row_in_both_themes(qapp):
    from gui.components.commandbar import CommandBar
    from gui.theme_manager import get_theme_manager

    bar = CommandBar()
    bar.set_clients(["M"])
    bar.client_selector.showPopup()
    popup = bar.client_selector.popup
    theme = get_theme_manager().get_current_theme()

    assert f"item:selected {{ background-color: {theme.accent_fill}; color: {theme.on_accent}; }}" in (
        popup.styleSheet()
    )
    bar.client_selector.hidePopup()
