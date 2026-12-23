"""The Short SKUs tab of the results page, in a real Chromium. Never mark skip."""

import json

import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtWebEngineWidgets import QWebEngineView
from test_results_bridge import _eval, _until_js
from test_short_skus import run

from gui.results_bridge import mount_results_page

ORDERS = [("#1", "A", 2), ("#2", "A", 1), ("#2", "B", 3), ("#3", "B", 1), ("#4", "C", 1)]
STOCK = {"A": 0, "B": 0, "C": 5}


@pytest.fixture
def doc(qtbot):
    view = QWebEngineView()
    qtbot.addWidget(view)
    bridge = mount_results_page(view)
    view.resize(1310, 692)
    view.show()
    _until_js(qtbot, view, "document.documentElement.dataset.bridge === 'ready'")
    bridge.set_orders(run(ORDERS, STOCK))
    _until_js(qtbot, view, "document.querySelectorAll('#rows .row').length > 0")
    return view, bridge


def _js(qtbot, view, expr):
    return _eval(qtbot, view, expr)


def _list(qtbot, view, expr):
    return json.loads(_eval(qtbot, view, f"JSON.stringify({expr})"))


def _click(qtbot, view, selector):
    _js(qtbot, view, f"document.querySelector({selector!r}).click()")


def _open_tab(qtbot, view):
    _click(qtbot, view, '[data-status="skus"]')


def _skus(qtbot, view):
    return _list(qtbot, view, "[...document.querySelectorAll('#sku-table .sku-row[data-sku]')].map(r => r.dataset.sku)")


def _rows(qtbot, view):
    return _list(qtbot, view, "[...document.querySelectorAll('#rows .row')].map(r => r.dataset.order)")


def _text(qtbot, view, selector):
    return _js(qtbot, view, f"document.querySelector({selector!r}).textContent")


def test_the_tab_counts_and_lists_the_skus(qtbot, doc):
    view, _ = doc
    assert "Short SKUs 2" in _text(qtbot, view, '[data-status="skus"]')
    _open_tab(qtbot, view)
    assert _skus(qtbot, view) == ["A", "B"]
    assert _js(qtbot, view, "document.getElementById('table').hidden") is True
    assert _js(qtbot, view, "document.getElementById('filters-anchor').hidden") is True
    pane = _text(qtbot, view, "#pane")
    assert "Only this is missing in 1 order." in pane and "1 more order has another problem too." in pane
    assert "Short 3" in pane


def test_show_in_orders_filters_to_the_blocked_orders(qtbot, doc):
    view, _ = doc
    _open_tab(qtbot, view)
    _click(qtbot, view, '.sku-row[data-sku="B"]')
    _click(qtbot, view, "#show-in-orders")
    assert _rows(qtbot, view) == ["#2", "#3"]
    assert "Short SKU" in _text(qtbot, view, "#chips")
    assert _js(qtbot, view, "document.getElementById('save-view').hidden") is True
    _click(qtbot, view, "#chips .chip-remove")
    assert _rows(qtbot, view) == ["#1", "#2", "#3", "#4"]


def test_the_search_field_filters_the_tab_and_order_filters_do_not(qtbot, doc):
    view, _ = doc
    _js(qtbot, view, "state.chips = [{kind: 'courier', value: 'DPD'}]; render()")
    _open_tab(qtbot, view)
    assert _skus(qtbot, view) == ["A", "B"]
    assert _js(qtbot, view, "document.getElementById('sku-note').hidden") is False
    _js(qtbot, view, "els.search.value = 'b'; els.search.dispatchEvent(new Event('input'))")
    assert _skus(qtbot, view) == ["B"]
    _js(qtbot, view, "els.search.value = 'zzz'; els.search.dispatchEvent(new Event('input'))")
    assert _js(qtbot, view, "document.getElementById('results-no-match').hidden") is False
    _click(qtbot, view, '[data-status=""]')
    assert _js(qtbot, view, "document.getElementById('table').hidden && document.getElementById('sku-table').hidden") is True


def test_the_client_list_is_tabbed_plain_text(qtbot, doc):
    view, _ = doc
    _open_tab(qtbot, view)
    _click(qtbot, view, "#copy-skus")
    qtbot.waitUntil(lambda: QGuiApplication.clipboard().text() == "A\tName A\t3\nB\tName B\t4")


def test_opening_the_tab_unchecks_the_orders(qtbot, doc):
    view, bridge = doc
    _js(qtbot, view, "selectAll(true)")
    qtbot.waitUntil(lambda: len(bridge.selection()) == 4)
    _open_tab(qtbot, view)
    qtbot.waitUntil(lambda: bridge.selection() == [])
    assert _js(qtbot, view, "document.getElementById('selection-bar').hidden") is True


def test_the_tab_updates_with_the_orders(qtbot, doc):
    view, bridge = doc
    _open_tab(qtbot, view)
    bridge.set_orders(run([("#1", "A", 1)], {"A": 5}))
    _until_js(qtbot, view, "document.getElementById('empty-title').textContent === 'No SKU is blocking an order'")
    assert "Short SKUs 0" in _text(qtbot, view, '[data-status="skus"]')
    assert _js(qtbot, view, "document.getElementById('copy-skus').disabled") is True


def test_no_stock_numbers_no_tab(qtbot, doc):
    view, bridge = doc
    _open_tab(qtbot, view)
    df = run(ORDERS, STOCK)
    df["Final_Stock"] = None
    bridge.set_orders(df)
    _until_js(qtbot, view, "document.querySelector('[data-status=\"skus\"]') === null")
    assert _js(qtbot, view, "document.getElementById('table').hidden") is False


def test_orders_blocked_by_unlisted_skus_are_told_on_the_tab(qtbot, doc):
    view, bridge = doc
    bridge.set_orders(run([("#1", "A", 2), ("#2", "Z", 1)], {"A": 0}))
    _open_tab(qtbot, view)
    assert "1 order is blocked by SKUs that aren't in the stock file: Z." in _text(qtbot, view, ".sku-unlisted")
    bridge.set_orders(run([("#2", "Z", 1), ("#3", "A", 1)], {"A": 5}))
    _until_js(qtbot, view, "document.getElementById('empty-text').textContent.includes(': Z.')")
