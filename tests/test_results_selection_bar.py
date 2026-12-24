"""Bundle 14: the bar that exists only while orders are selected.

The bar sits under the table. Its verbs are Mark, Hold, Tag, Export, Remove
SKU, Exclude and Clear; Tag, Export and Remove open their own menus.
"""

import json

import pandas as pd
import pytest
from PySide6.QtWebEngineWidgets import QWebEngineView
from test_results_bridge import _eval, _until_js

from gui.results_bridge import mount_results_page


def selection_bar_orders():
    """Three orders; 10445 is blocked, the other two fulfillable."""
    rows = [
        {
            "Order_Number": "10443",
            "SKU": "TS-4409-B",
            "Product_Name": "Product TS-4409-B",
            "Quantity": 7,
            "Final_Stock": 40,
            "Order_Fulfillment_Status": "Fulfillable",
            "Shipping_Provider": "DPD",
            "Total_Price": 150.00,
            "Internal_Tags": "[]",
            "Customer": "A. Aachen",
        },
        {
            "Order_Number": "10444",
            "SKU": "TS-4409-B",
            "Product_Name": "Product TS-4409-B",
            "Quantity": 5,
            "Final_Stock": 40,
            "Order_Fulfillment_Status": "Fulfillable",
            "Shipping_Provider": "GLS",
            "Total_Price": 184.60,
            "Internal_Tags": "[]",
            "Customer": "B. Berlin",
        },
        {
            "Order_Number": "10445",
            "SKU": "TS-9999-Z",
            "Product_Name": "Product TS-9999-Z",
            "Quantity": 7,
            "Final_Stock": 12,
            "Order_Fulfillment_Status": "Not Fulfillable",
            "Shipping_Provider": "DPD",
            "Total_Price": 99.00,
            "Internal_Tags": "[]",
            "Customer": "C. Cologne",
        },
    ]
    return pd.DataFrame(rows)


@pytest.fixture
def page(qtbot):
    view = QWebEngineView()
    qtbot.addWidget(view)
    bridge = mount_results_page(view)
    view.resize(1366, 768)
    view.show()
    _until_js(qtbot, view, "document.documentElement.dataset.bridge === 'ready'")
    bridge.set_orders(selection_bar_orders())
    _until_js(qtbot, view, "document.querySelectorAll('#rows .row').length === 3")
    return view, bridge


def _text(qtbot, view, selector):
    return _eval(
        qtbot,
        view,
        f"(document.querySelector({selector!r}) || {{textContent: null}}).textContent",
    )


def _select(qtbot, view, order_numbers):
    keys = ", ".join(repr(str(n)) for n in order_numbers)
    _eval(qtbot, view, f"state.selected = new Set([{keys}]); render(); true")


def _json(qtbot, view, expr):
    # A bare array/object result marshals to '' on this Qt build; round-trip
    # through JSON.stringify like the rest of the results-document suite.
    return json.loads(_eval(qtbot, view, f"JSON.stringify({expr})"))


def _menu_labels(qtbot, view, opener_id):
    """Open one of the bar's menus and read its items' text, in order."""
    _eval(qtbot, view, f"document.getElementById('{opener_id}').click(); true")
    return _json(
        qtbot,
        view,
        "[...document.querySelectorAll('#selection-menu .menu-item')]"
        ".map(b => b.firstChild.textContent.trim())",
    )


def test_the_bar_is_absent_with_no_selection(qtbot, page):
    view, _ = page
    assert _eval(qtbot, view, "document.getElementById('selection-bar').hidden") is True


def test_the_bar_counts_the_checked_orders(qtbot, page):
    view, _ = page
    _select(qtbot, view, ["10443", "10444", "10445"])
    assert _text(qtbot, view, "#selection-count") == "3 selected"


def test_mark_counts_and_sends_only_the_blocked_orders(qtbot, page):
    view, bridge = page
    _select(qtbot, view, ["10443", "10444", "10445"])
    assert _text(qtbot, view, "#selection-mark") == "Mark 1 ready"
    assert _eval(qtbot, view, "document.getElementById('selection-mark').disabled") is False
    with qtbot.waitSignal(bridge.bulkStatusRequested, timeout=3000) as blocker:
        _eval(qtbot, view, "document.getElementById('selection-mark').click(); true")
    assert list(blocker.args) == [["10445"], True]


def test_mark_is_disabled_when_every_checked_order_is_fulfillable(qtbot, page):
    view, _ = page
    _select(qtbot, view, ["10443", "10444"])
    assert _text(qtbot, view, "#selection-mark") == "Mark 2 ready"
    assert _eval(qtbot, view, "document.getElementById('selection-mark').disabled") is True


def test_hold_names_this_one_or_these_n_and_sends_them_all(qtbot, page):
    view, bridge = page
    _select(qtbot, view, ["10443"])
    assert _text(qtbot, view, "#selection-hold") == "Hold this"
    _select(qtbot, view, ["10443", "10444", "10445"])
    assert _text(qtbot, view, "#selection-hold") == "Hold these 3"
    with qtbot.waitSignal(bridge.bulkStatusRequested, timeout=3000) as blocker:
        _eval(qtbot, view, "document.getElementById('selection-hold').click(); true")
    assert list(blocker.args) == [["10443", "10444", "10445"], False]


def test_export_stays_the_screens_primary_while_the_bar_is_up(qtbot, page):
    view, _ = page
    _select(qtbot, view, ["10443"])
    assert "primary" in _eval(qtbot, view, "document.getElementById('export').className")


def test_the_header_box_clears_the_checked_orders_and_hides_the_bar(qtbot, page):
    view, _ = page
    _select(qtbot, view, ["10443"])
    _eval(qtbot, view, "document.querySelector('#header .col-select input').click(); true")
    assert _eval(qtbot, view, "document.getElementById('selection-bar').hidden") is True
    assert _eval(qtbot, view, "state.selected.size") == 0


def test_the_table_does_not_move_when_the_bar_appears(qtbot, page):
    """The bar sits under the table: the rows stay where they were."""
    view, _ = page
    top = _eval(qtbot, view, "document.getElementById('rows').getBoundingClientRect().top")
    _select(qtbot, view, ["10443"])
    assert _eval(qtbot, view, "document.getElementById('rows').getBoundingClientRect().top") == top


def test_mounting_the_bar_does_not_move_focus(qtbot, page):
    view, _ = page
    _eval(qtbot, view, "document.getElementById('search').focus(); true")
    _select(qtbot, view, ["10443"])
    assert _eval(qtbot, view, "document.activeElement.id") == "search"


def test_the_tag_menu_lists_add_then_remove(qtbot, page):
    view, _ = page
    _select(qtbot, view, ["10443", "10444", "10445"])
    assert _menu_labels(qtbot, view, "selection-tag") == [
        "Add a tag to 3 orders",
        "Remove a tag from 3 orders",
    ]


def test_the_export_menu_lists_two_formats_then_copy_after_a_separator(qtbot, page):
    view, _ = page
    _select(qtbot, view, ["10443", "10444", "10445"])
    assert _menu_labels(qtbot, view, "selection-export") == [
        "Export these 3 orders to Excel",
        "Export these 3 orders to CSV",
        "Copy 3 order numbers",
    ]
    assert (
        _eval(qtbot, view, "document.querySelectorAll('#selection-menu .menu-separator').length")
        == 1
    )


def test_the_remove_menu_lists_the_two_sku_verbs_as_danger(qtbot, page):
    view, _ = page
    _select(qtbot, view, ["10443", "10444", "10445"])
    assert _menu_labels(qtbot, view, "selection-remove") == [
        "Remove a SKU from these 3 orders",
        "Remove whole orders containing a SKU",
    ]
    assert (
        _eval(qtbot, view, "document.querySelectorAll('#selection-menu .menu-item.danger').length")
        == 2
    )


def test_remove_a_tag_is_disabled_when_nothing_carries_one(qtbot, page):
    view, _ = page
    _select(qtbot, view, ["10445"])  # no order in this fixture carries a tag
    _eval(qtbot, view, "document.getElementById('selection-tag').click(); true")
    assert (
        _eval(qtbot, view, "document.getElementById('more-remove-tag').disabled")
        is True
    )
    assert _text(qtbot, view, "#more-remove-tag") == "Remove a tag from 1 order"
    assert (
        _eval(qtbot, view, "document.getElementById('more-remove-tag').title")
        == "This order doesn't carry a tag"
    )


def test_copy_sends_the_order_numbers_one_per_line(qtbot, page):
    from PySide6.QtGui import QGuiApplication

    view, _ = page
    _select(qtbot, view, ["10443", "10444"])
    _eval(qtbot, view, "document.getElementById('selection-export').click(); true")
    _eval(qtbot, view, "document.getElementById('more-copy').click(); true")
    assert QGuiApplication.clipboard().text() == "10443\n10444"


def test_ctrl_c_copies_without_opening_the_menu(qtbot, page):
    from PySide6.QtGui import QGuiApplication

    view, _ = page
    _select(qtbot, view, ["10443"])
    _eval(
        qtbot,
        view,
        "document.dispatchEvent(new KeyboardEvent('keydown', "
        "{key: 'c', ctrlKey: true, bubbles: true})); true",
    )
    assert QGuiApplication.clipboard().text() == "10443"
    assert (
        _eval(qtbot, view, "document.getElementById('selection-menu').hidden") is True
    )


def test_export_items_send_their_format(qtbot, page):
    view, bridge = page
    _select(qtbot, view, ["10443"])
    _eval(qtbot, view, "document.getElementById('selection-export').click(); true")
    with qtbot.waitSignal(bridge.bulkExportRequested, timeout=3000) as blocker:
        _eval(qtbot, view, "document.getElementById('more-export-csv').click(); true")
    assert list(blocker.args) == [["10443"], "csv"]


def _escape(qtbot, view):
    _eval(
        qtbot,
        view,
        "document.dispatchEvent(new KeyboardEvent('keydown', "
        "{key: 'Escape', bubbles: true})); true",
    )


def test_escape_closes_the_menu_and_keeps_the_selection(qtbot, page):
    """Spec section 10: Escape closes the innermost thing -- popover, then
    menu, then the selection. With the menu open it is the menu's turn."""
    view, _ = page
    _select(qtbot, view, ["10443"])
    _eval(qtbot, view, "document.getElementById('selection-tag').click(); true")
    assert (
        _eval(qtbot, view, "document.getElementById('selection-menu').hidden") is False
    )

    _escape(qtbot, view)

    assert (
        _eval(qtbot, view, "document.getElementById('selection-menu').hidden") is True
    )
    assert _eval(qtbot, view, "state.selected.size") == 1
    assert _eval(qtbot, view, "document.activeElement.id") == "selection-tag"


def test_escape_with_nothing_open_still_clears_the_selection(qtbot, page):
    """The fall-through: once the menu and the popover are shut, Escape goes
    back to meaning what it meant before this bundle. Dispatched on the table,
    which is where results.js binds the handler that clears the selection.
    """
    view, _ = page
    _select(qtbot, view, ["10443"])
    _eval(
        qtbot,
        view,
        "document.getElementById('table').dispatchEvent(new KeyboardEvent("
        "'keydown', {key: 'Escape', bubbles: true})); true",
    )
    assert _eval(qtbot, view, "state.selected.size") == 0


def test_escape_closes_the_menu_before_it_clears_the_selection(qtbot, page):
    """Innermost first: the same key on the same element must shut the menu
    and leave the selection alone, then clear it on a second press."""
    view, _ = page
    _select(qtbot, view, ["10443"])
    _eval(qtbot, view, "document.getElementById('selection-tag').click(); true")

    def escape_on_table():
        _eval(
            qtbot,
            view,
            "document.getElementById('table').dispatchEvent(new KeyboardEvent("
            "'keydown', {key: 'Escape', bubbles: true})); true",
        )

    escape_on_table()
    assert (
        _eval(qtbot, view, "document.getElementById('selection-menu').hidden") is True
    )
    assert _eval(qtbot, view, "state.selected.size") == 1

    escape_on_table()
    assert _eval(qtbot, view, "state.selected.size") == 0


def test_opening_a_bar_menu_closes_the_filter_menu(qtbot, page):
    """A filter menu and a bar menu are separate; a click on the bar's Tag
    button must not leave the filter menu open behind it."""
    view, _ = page
    _select(qtbot, view, ["10443"])
    _eval(qtbot, view, "document.getElementById('filters-button').click(); true")
    assert _eval(qtbot, view, "document.getElementById('filter-menu').hidden") is False

    _eval(
        qtbot,
        view,
        "document.getElementById('selection-tag').dispatchEvent("
        "new MouseEvent('mousedown', {bubbles: true}));"
        "document.getElementById('selection-tag').click(); true",
    )

    assert _eval(qtbot, view, "document.getElementById('filter-menu').hidden") is True
    assert (
        _eval(qtbot, view, "document.getElementById('selection-menu').hidden") is False
    )


def test_ctrl_c_with_nothing_checked_copies_the_cursors_order(qtbot, page):
    from PySide6.QtGui import QGuiApplication

    view, _ = page
    _eval(qtbot, view, "state.cursorKey = '10444'; render(); true")
    _eval(
        qtbot,
        view,
        "document.dispatchEvent(new KeyboardEvent('keydown', "
        "{key: 'c', ctrlKey: true, bubbles: true})); true",
    )
    assert QGuiApplication.clipboard().text() == "10444"


def test_the_bar_exclude_button_opens_the_exclude_popover_directly(qtbot, page):
    view, _ = page
    _select(qtbot, view, ["10443"])
    _eval(qtbot, view, "document.getElementById('selection-exclude').click(); true")
    assert _eval(qtbot, view, "document.getElementById('bulk-popover') !== null") is True
    assert _text(qtbot, view, "#bulk-title") == "Exclude this order from the run"
    assert _eval(qtbot, view, "document.getElementById('more-exclude')") in (None, "")
