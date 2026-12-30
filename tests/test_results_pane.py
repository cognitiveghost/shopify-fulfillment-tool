"""The order detail pane (Bundle 13 spec §6.2-6.7), through Chromium. Never mark skip."""

import json

import pandas as pd
import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtWebEngineWidgets import QWebEngineView
from test_results_bridge import _eval, _until_js

from gui.results_bridge import mount_results_page

SHORT = "Cannot fulfill: TS-4409-B: Insufficient stock (need 6, have 4)"


def pane_lines():
    """Ready, short, review by the run (no SKU), review set by a person."""
    base = {
        "Shipping_Provider": "DPD",
        "Customer": "B. Fischer",
        "Destination_Country": "AT",
        "Total_Price": 204.3,
        "Created_At": "2026-09-11 06:00:00 +0000",
        "Internal_Tags": "[]",
        "Has_SKU": True,
        "Stock_Alert": "",
    }
    rows = []

    def add(order, status, sku, qty, left, note="", **extra):
        rows.append(
            {
                **base,
                "Order_Number": order,
                "Order_Fulfillment_Status": status,
                "SKU": sku,
                "Product_Name": f"Product {sku}",
                "Quantity": qty,
                "Final_Stock": left,
                "System_note": note,
                **extra,
            }
        )

    add("#10443", "Fulfillable", "TS-4410-B", 4, 96)
    add("#10443", "Fulfillable", "TS-9001-C", 2, 41)
    for sku, qty, left in (
        ("TS-4409-B", 6, 4),
        ("TS-9002-C", 2, 18),
        ("BX-3311-A", 1, 7),
    ):
        add("#10445", "Not Fulfillable", sku, qty, left, SHORT)
    add("#10447", "Not Fulfillable", None, 1, None, "[NO_SKU]", Has_SKU=False)
    add("#10447", "Not Fulfillable", "TS-6640-D", 1, 33)
    add(
        "#10449",
        "Fulfillable",
        "BX-7742-D",
        1,
        0,
        "Cannot fulfill: BX-7742-D: Out of stock",
        Internal_Tags='["vip"]',
    )
    return pd.DataFrame(rows)


@pytest.fixture
def doc(qtbot):
    view = QWebEngineView()
    qtbot.addWidget(view)
    bridge = mount_results_page(view)
    view.resize(1310, 692)
    view.show()
    _until_js(qtbot, view, "document.documentElement.dataset.bridge === 'ready'")
    bridge.set_tag_categories({"prio": {"label": "Priority", "tags": ["rush", "vip"]}})
    bridge.set_orders(pane_lines())
    _until_js(qtbot, view, "document.querySelectorAll('#rows .row').length === 4")
    return view, bridge


def _js(qtbot, view, statement):
    _eval(qtbot, view, f"{statement}; true")


def _text(qtbot, view, selector):
    return _eval(
        qtbot,
        view,
        f"(document.querySelector({selector!r}) || {{textContent: null}}).textContent",
    )


def _select(qtbot, view, order):
    _js(
        qtbot,
        view,
        f"document.querySelector('#rows .row[data-order=\"{order}\"]').click()",
    )
    _until_js(
        qtbot,
        view,
        f"(document.querySelector('.pane-order') || {{}}).textContent === {order!r}",
    )


def _menu_item(menu, label):
    """A menu item by its visible name (the menu's own text, before any count)."""
    return f"[...document.querySelectorAll('#{menu} .menu-item')].find(b => b.firstChild.textContent === {label!r}).click()"


def test_nothing_selected_says_how_to_move(qtbot, doc):
    view, _ = doc
    assert _text(qtbot, view, "#pane-empty .state-title") == "No order selected"
    assert "moves through the 4 shown." in _text(qtbot, view, "#pane-empty .state-text")


def test_the_pane_is_339_wide_and_as_tall_as_its_slot(qtbot, doc):
    """The slot is 340; its left edge, the one rule between table and pane,
    takes 1. The pane fills the slot's height."""
    view, _ = doc
    size = json.loads(_eval(
        qtbot,
        view,
        "JSON.stringify((p => [Math.round(p.width), Math.round(p.height), Math.round(document.getElementById('slot').getBoundingClientRect().height)])"
        "(document.getElementById('pane').getBoundingClientRect()))",
    ))
    assert size[0] == 339
    assert size[1] == size[2]


def test_a_short_order_says_how_many_are_missing(qtbot, doc):
    view, _ = doc
    _select(qtbot, view, "#10445")
    assert _text(qtbot, view, ".verdict-title") == "Short 2 of TS-4409-B"
    assert _eval(qtbot, view, "document.querySelector('.verdict-text')") in (None, "")
    assert (
        _eval(qtbot, view, "document.querySelectorAll('#pane .line.short').length") == 1
    )
    assert _text(qtbot, view, ".pane-position") == "2 of 4"
    assert _text(qtbot, view, "#pane-status-verb") == "Mark ready"


def test_a_ready_order_has_no_source_line_and_offers_hold(qtbot, doc):
    view, _ = doc
    _select(qtbot, view, "#10443")
    assert _text(qtbot, view, ".verdict-title") == "Ships complete"
    # runJavaScript on this VM's Qt build turns a JS null/undefined result into
    # "" rather than None (no element matched .verdict-source); confirmed via
    # document.querySelectorAll('.verdict-source').length === 0.
    assert _text(qtbot, view, ".verdict-source") == ""
    assert _text(qtbot, view, "#pane-status-verb") == "Hold"


@pytest.mark.parametrize(
    ("order", "title", "source", "by_hand"),
    [
        (
            "#10447",
            "Fix the data before this ships",
            "Detected by the run, not set by a person.",
            "false",
        ),
        (
            "#10449",
            "Marked ready by hand",
            "Set by a person, not detected by the run.",
            "true",
        ),
    ],
)
def test_the_review_state_says_which_cause(qtbot, doc, order, title, source, by_hand):
    view, _ = doc
    _select(qtbot, view, order)
    assert _text(qtbot, view, ".verdict-title") == title
    assert _text(qtbot, view, ".verdict-source") == source
    assert (
        _eval(qtbot, view, "document.querySelector('.verdict').dataset.byHand")
        == by_hand
    )
    assert _eval(
        qtbot, view, "document.querySelector('.verdict .mark.solid') !== null"
    ) is (by_hand == "true")


@pytest.mark.parametrize(
    ("order", "click", "signal", "args"),
    [
        (
            "#10443",
            "document.getElementById('pane-status-verb').click()",
            "holdRequested",
            ["#10443"],
        ),
        (
            "#10445",
            "document.getElementById('pane-status-verb').click()",
            "fulfillRequested",
            ["#10445"],
        ),
        (
            "#10443",
            "document.getElementById('pane-exclude').click()",
            "excludeRequested",
            ["#10443"],
        ),
        (
            "#10449",
            "document.querySelector('.tag-chip[data-tag=\"vip\"]').click()",
            "tagRemovalRequested",
            ["#10449", "vip"],
        ),
    ],
)
def test_each_action_reaches_python(qtbot, doc, order, click, signal, args):
    view, bridge = doc
    _select(qtbot, view, order)
    with qtbot.waitSignal(getattr(bridge, signal), timeout=3000) as blocker:
        _js(qtbot, view, click)
    assert list(blocker.args) == args


def test_remove_this_line_sends_the_index_and_its_sku(qtbot, doc):
    view, bridge = doc
    _select(qtbot, view, "#10445")
    _js(
        qtbot,
        view,
        "document.querySelector('#pane .line[data-index=\"1\"] .line-menu-button').click()",
    )
    with qtbot.waitSignal(bridge.lineRemovalRequested, timeout=3000) as blocker:
        _js(qtbot, view, _menu_item("line-menu", "Remove this line"))
    assert list(blocker.args) == ["#10445", 1, "TS-9002-C"]


def _open_qty_entry(qtbot, view):
    _select(qtbot, view, "#10445")
    _js(
        qtbot,
        view,
        "document.querySelector('#pane .line[data-index=\"1\"] .line-menu-button').click()",
    )
    _js(qtbot, view, _menu_item("line-menu", "Change quantity…"))


def _enter_qty(value):
    return (
        f"(i => {{ i.value = {value!r}; i.dispatchEvent(new KeyboardEvent('keydown', "
        "{key: 'Enter', bubbles: true})); })(document.getElementById('line-qty'))"
    )


def test_change_quantity_offers_the_lines_own_number(qtbot, doc):
    view, _ = doc
    _open_qty_entry(qtbot, view)
    assert _eval(qtbot, view, "document.getElementById('line-qty').value") == "2"
    assert _eval(qtbot, view, "document.activeElement.id") == "line-qty"


def test_change_quantity_sends_the_new_number(qtbot, doc):
    view, bridge = doc
    _open_qty_entry(qtbot, view)
    with qtbot.waitSignal(bridge.lineQuantityChangeRequested, timeout=3000) as blocker:
        _js(qtbot, view, _enter_qty("7"))
    assert list(blocker.args) == ["#10445", 1, "TS-9002-C", 7]
    assert _eval(qtbot, view, "document.querySelectorAll('.pane-menu').length") == 0


@pytest.mark.parametrize("value", ["2", "0", "-3", "2.5", ""])
def test_change_quantity_sends_nothing_for_a_non_change(qtbot, doc, value):
    view, bridge = doc
    _open_qty_entry(qtbot, view)
    with qtbot.assertNotEmitted(bridge.lineQuantityChangeRequested, wait=300):
        _js(qtbot, view, _enter_qty(value))
    assert _eval(qtbot, view, "document.querySelectorAll('.pane-menu').length") == 0


def test_the_tag_menu_lists_every_category_and_adds_a_tag_the_order_lacks(qtbot, doc):
    """One tag picker for pane and bulk: all categories are listed, and a tag
    the order does not carry is added on a click."""
    view, bridge = doc
    _select(qtbot, view, "#10449")
    _js(qtbot, view, "document.getElementById('pane-add-tag').click()")
    tags = _eval(
        qtbot,
        view,
        "[...document.querySelectorAll('#tag-menu .bulk-row')].map(b => b.dataset.tag).join('|')",
    )
    assert tags == "rush|vip"
    with qtbot.waitSignal(bridge.tagAddRequested, timeout=3000) as blocker:
        _js(qtbot, view, "document.querySelector('#tag-menu [data-tag=\"rush\"]').click()")
    assert list(blocker.args) == ["#10449", "rush"]


def test_choosing_a_tag_returns_focus_to_add_tag(qtbot, doc):
    """Spec §6.5: a choice closes the menu and focus returns to "+ Tag"."""
    view, bridge = doc
    _select(qtbot, view, "#10449")
    _js(qtbot, view, "document.getElementById('pane-add-tag').click()")
    with qtbot.waitSignal(bridge.tagAddRequested, timeout=3000):
        _js(qtbot, view, "document.querySelector('#tag-menu [data-tag=\"rush\"]').click()")
    assert _eval(qtbot, view, "document.querySelectorAll('.pane-menu').length") == 0
    assert _eval(qtbot, view, "document.activeElement.id") == "pane-add-tag"


def test_a_new_tag_is_typed_and_entered(qtbot, doc):
    view, bridge = doc
    _select(qtbot, view, "#10443")
    _js(qtbot, view, "document.getElementById('pane-add-tag').click()")
    with qtbot.waitSignal(bridge.tagAddRequested, timeout=3000) as blocker:
        _js(
            qtbot,
            view,
            "(i => { i.value = ' gift '; i.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true})); })(document.getElementById('new-tag'))",
        )
    assert list(blocker.args) == ["#10443", "gift"]


def _table_width(qtbot, view):
    return _eval(
        qtbot,
        view,
        "Math.round(document.querySelector('.table-wrap').getBoundingClientRect().width)",
    )


def test_hiding_leaves_a_rail_and_showing_restores_the_table(qtbot, doc):
    view, _ = doc
    _js(qtbot, view, "document.getElementById('pane-hide').click()")
    _until_js(
        qtbot, view, "document.getElementById('table-area').dataset.slot === 'rail'"
    )
    assert _text(qtbot, view, "#pane-show").strip() == "Order detail"
    assert _table_width(qtbot, view) == 1236
    _js(qtbot, view, "document.getElementById('pane-show').click()")
    _until_js(
        qtbot, view, "document.getElementById('table-area').dataset.slot === 'pane'"
    )
    assert _table_width(qtbot, view) == 936


def test_a_narrow_page_collapses_the_pane_until_asked(qtbot, doc):
    view, _ = doc
    view.resize(1100, 692)
    _until_js(
        qtbot, view, "document.getElementById('table-area').dataset.slot === 'rail'"
    )
    _js(qtbot, view, "document.getElementById('pane-show').click()")
    _until_js(
        qtbot, view, "document.getElementById('table-area').dataset.slot === 'pane'"
    )
    _until_js(
        qtbot,
        view,
        "(s => s.scrollWidth > s.clientWidth)(document.getElementById('scroller'))",
    )


def test_clicking_a_row_brings_a_hidden_pane_back(qtbot, doc):
    view, _ = doc
    _js(qtbot, view, "document.getElementById('pane-hide').click()")
    _until_js(
        qtbot, view, "document.getElementById('table-area').dataset.slot === 'rail'"
    )
    _js(qtbot, view, "document.querySelector('#rows .row[data-order=\"#10445\"]').click()")
    _until_js(
        qtbot, view, "document.getElementById('table-area').dataset.slot === 'pane'"
    )


def test_the_header_names_the_order_and_wears_its_status(qtbot, doc):
    view, _ = doc
    assert _text(qtbot, view, "#pane .pane-title") == "Order detail"
    _select(qtbot, view, "#10445")
    assert _text(qtbot, view, "#pane .pane-title") == "Order #10445"
    assert _text(qtbot, view, "#pane .pane-head .badge") == "Blocked"
    assert (
        _eval(qtbot, view, "document.getElementById('pane-hide').title") == "Hide detail"
    )


def test_a_hand_hold_and_a_rule_hold_name_themselves(qtbot, doc):
    view, bridge = doc
    row = pane_lines().iloc[0].to_dict()
    held = {"Order_Fulfillment_Status": "Not Fulfillable"}
    bridge.set_orders(
        pd.DataFrame(
            [
                {**row, **held, "Order_Number": "H1", "System_note": ""},
                {
                    **row,
                    **held,
                    "Order_Number": "R1",
                    "System_note": "Cannot fulfill: Held by rule: Fragile first",
                },
            ]
        )
    )
    _until_js(qtbot, view, "document.querySelectorAll('#rows .row').length === 2")
    _select(qtbot, view, "H1")
    assert _text(qtbot, view, ".verdict-title") == "On hold"
    _select(qtbot, view, "R1")
    assert _text(qtbot, view, ".verdict-title") == "Held by a rule"


def test_the_meta_line_gathers_who_where_how_old_and_how_much(qtbot, doc):
    view, _ = doc
    _select(qtbot, view, "#10443")
    meta = _text(qtbot, view, "#pane .pane-who")
    assert meta.startswith("B. Fischer · AT · DPD · ")
    assert meta.endswith(" old · 204.30")
    assert _text(qtbot, view, "#pane .pane-numbers") == "2 lines · 6 units"


def test_a_line_says_what_stock_it_has(qtbot, doc):
    view, _ = doc
    _select(qtbot, view, "#10445")
    short = "#pane .line[data-index=\"0\"] .line-stock"
    assert _text(qtbot, view, short) == "4 in stock"
    assert (
        _eval(qtbot, view, f"document.querySelector('{short}').classList.contains('short')")
        is True
    )
    assert _text(qtbot, view, "#pane .line[data-index=\"1\"] .line-stock") == "covered"
    assert _text(qtbot, view, "#pane .line[data-index=\"0\"] .line-sku") == "TS-4409-B"
    assert _text(qtbot, view, "#pane .line[data-index=\"0\"] .line-qty") == "× 6"
    _select(qtbot, view, "#10449")
    assert _text(qtbot, view, "#pane .line[data-index=\"0\"] .line-stock") == "None in stock"
    # The SKU's short problem is found behind another problem on the same SKU.
    behind = (
        "stockSentence({Verdict: {problems: ["
        "{sku: 'A', code: 'invalid_quantity'},"
        "{sku: 'A', code: 'short', have: 4, need: 6}]}},"
        " {SKU: 'A', Short: true}).text"
    )
    assert _eval(qtbot, view, behind) == "4 of 6 in stock, short 2"


def test_a_line_names_its_lot(qtbot, doc):
    view, bridge = doc
    lot = {
        "batch": "B7",
        "expiry": "261230",
        "expiry_dt": pd.Timestamp("2026-12-30").date(),
        "qty_allocated": 4,
    }
    lines = pane_lines()
    lines["Lot_Details"] = [[lot] if i == 0 else None for i in range(len(lines))]
    bridge.set_orders(lines)
    _until_js(qtbot, view, "document.querySelectorAll('#rows .row').length === 4")
    _select(qtbot, view, "#10443")
    # The click can land before the new payload does; wait for the lot itself.
    _until_js(qtbot, view, "!!document.querySelector('#pane .line-lot')")
    assert _text(qtbot, view, "#pane .line[data-index=\"0\"] .line-lot") == "Lot B7 · exp 261230"
    assert _eval(qtbot, view, "document.querySelectorAll('#pane .line-lot').length") == 1


def test_the_last_line_cannot_be_removed(qtbot, doc):
    view, _ = doc
    _select(qtbot, view, "#10449")  # one line
    _js(qtbot, view, "document.querySelector('#pane .line .line-menu-button').click()")
    item = (
        "[...document.querySelectorAll('#line-menu .menu-item')]"
        ".find(b => b.textContent === 'Remove this line')"
    )
    assert _eval(qtbot, view, f"{item}.disabled") is True
    assert _eval(qtbot, view, f"{item}.title") == "Last line: exclude the order instead"


def test_the_footer_holds_the_verb_and_exclude_and_the_meta_line_the_position(qtbot, doc):
    view, _ = doc
    _select(qtbot, view, "#10443")
    assert _text(qtbot, view, "#pane-exclude") == "Exclude order"
    assert _text(qtbot, view, "#pane .pane-position") == "1 of 4"
    assert _eval(qtbot, view, "document.getElementById('pane-more')") in (None, "")
    fits = _eval(
        qtbot,
        view,
        "(function () { var f = document.querySelector('#pane .pane-actions');"
        " return f.scrollWidth <= f.clientWidth; })()",
    )
    assert fits is True


def _add_box_open(qtbot, view, bridge, order):
    """Select `order`, set the stock catalog and open "+ Add product"."""
    bridge.set_catalog(
        [
            {"sku": "TS-4410-B", "name": "Mug", "left": 96},
            {"sku": "TS-9001-C", "name": "Plate", "left": 0},
        ]
    )
    _select(qtbot, view, order)
    _js(qtbot, view, "document.getElementById('pane-add-product').click()")
    _until_js(qtbot, view, "!!document.getElementById('add-box')")


def _type_query(qtbot, view, text):
    _js(
        qtbot,
        view,
        f"(i => {{ i.value = {text!r}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})"
        "(document.getElementById('add-search'))",
    )


def test_the_add_box_sends_the_chosen_product_and_quantity(qtbot, doc):
    view, bridge = doc
    _add_box_open(qtbot, view, bridge, "#10443")
    _type_query(qtbot, view, "TS-4410")
    _js(qtbot, view, "document.querySelector('#add-hits .add-hit[data-sku=\"TS-4410-B\"]').click()")
    _js(qtbot, view, "document.getElementById('add-more').click()")
    with qtbot.waitSignal(bridge.productAddRequested, timeout=3000) as blocker:
        _js(qtbot, view, "document.getElementById('add-go').click()")
    assert list(blocker.args) == ["#10443", "TS-4410-B", 2]


def test_an_sku_missing_from_the_stock_file_needs_a_second_press(qtbot, doc):
    view, bridge = doc
    _add_box_open(qtbot, view, bridge, "#10443")
    _type_query(qtbot, view, "NOPE-1")
    _js(qtbot, view, "document.querySelector('#add-hits .add-hit[data-sku=\"NOPE-1\"]').click()")
    with qtbot.assertNotEmitted(bridge.productAddRequested, wait=300):
        _js(qtbot, view, "document.getElementById('add-go').click()")
    assert _text(qtbot, view, "#add-go") == "Add anyway"
    with qtbot.waitSignal(bridge.productAddRequested, timeout=3000) as blocker:
        _js(qtbot, view, "document.getElementById('add-go').click()")
    assert list(blocker.args) == ["#10443", "NOPE-1", 1]


def test_an_order_short_of_two_skus_has_a_line_for_each(qtbot, doc):
    view, bridge = doc
    frame = pane_lines()
    frame.loc[frame["Order_Number"] == "#10445", "System_note"] = (
        "Cannot fulfill: TS-4409-B: Insufficient stock (need 6, have 4); TS-9002-C: Out of stock"
    )
    bridge.set_orders(frame)
    _select(qtbot, view, "#10445")
    # The pane can show the order before the new notes reach the page.
    _until_js(qtbot, view, "document.querySelector('.verdict-title').textContent.includes('TS-9002-C')")
    assert _text(qtbot, view, ".verdict-title") == "Short 2 of TS-4409-B\nShort 2 of TS-9002-C"
    assert _text(qtbot, view, '#pane .line[data-index="1"] .line-stock') == "0 in stock"
    assert _text(qtbot, view, '#pane .line[data-index="2"] .line-stock') == "covered"


def test_the_pane_copies_the_order_number_as_shown(qtbot, doc):
    view, _ = doc
    _select(qtbot, view, "#10445")
    QGuiApplication.clipboard().setText("")
    _js(qtbot, view, "document.getElementById('pane-copy-order').click()")
    qtbot.waitUntil(lambda: QGuiApplication.clipboard().text() == "#10445", timeout=3000)


def test_a_line_added_after_the_run_is_not_called_covered(qtbot, doc):
    view, bridge = doc
    frame = pane_lines()
    added = frame[frame["Order_Number"] == "#10445"].iloc[[1]].assign(
        SKU="NEW-1", Quantity=5, Final_Stock=0
    )
    bridge.set_orders(pd.concat([frame, added], ignore_index=True))
    _select(qtbot, view, "#10445")
    # The pane may still show the old lines: the new ones arrive on their own time.
    _until_js(
        qtbot, view,
        "(document.querySelector('#pane .line[data-index=\\\"3\\\"] .line-stock') || {}).textContent"
        " === '0 left in stock'",
    )
    assert _eval(
        qtbot, view,
        "document.querySelector('#pane .line[data-index=\\\"3\\\"] .line-stock').classList.contains('short')",
    ) is True


def test_a_quantity_cut_since_the_run_is_no_longer_short(qtbot, doc):
    view, bridge = doc
    frame = pane_lines()
    frame.loc[(frame["Order_Number"] == "#10445") & (frame["SKU"] == "TS-4409-B"), "Quantity"] = 2
    bridge.set_orders(frame)
    _select(qtbot, view, "#10445")
    _until_js(
        qtbot, view,
        "(document.querySelector('#pane .line[data-index=\\\"0\\\"] .line-stock') || {}).textContent"
        " === 'covered'",
    )
    assert _text(qtbot, view, ".verdict-title") == "On hold"
