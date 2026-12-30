"""A redraw while Reports is reading must not eat a click that is under way."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from test_reports_page import win  # noqa: F401 - the fixture
from test_results_bridge import _eval as _js
from test_results_bridge import _until_js


def _centre(qtbot, view, selector) -> QPoint:
    found = _js(
        qtbot, view,
        f"(() => {{ const r = document.querySelector('{selector}').getBoundingClientRect();"
        " return `${r.left + r.width / 2},${r.top + r.height / 2}`; })()",
    )
    x, y = (float(v) for v in found.split(","))
    return QPoint(round(x), round(y))


def _mouse(action, view, point):
    action(view.focusProxy(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)


def _progress(qtbot, page, **changes):
    """A push like the ones a running read makes, waited for in the page."""
    state = {**page.bridge.state, **changes}
    page.bridge.set_state(state)
    _until_js(qtbot, page.view, f"page.state.reading === {state['reading']!r}")


def test_progress_leaves_an_open_menu_as_it_is(win, qtbot):  # noqa: F811
    page = win.reports_page
    _until_js(qtbot, page.view, "document.documentElement.dataset.bridge === 'ready'")
    _js(qtbot, page.view, "document.querySelector('[data-menu=\"client\"]').click()")
    _js(qtbot, page.view, "window.item = document.querySelector('#menu-client [data-value=\"B\"]')")
    _progress(qtbot, page, reading="Reading 1 of 2 sessions")
    assert _js(qtbot, page.view, "window.item.isConnected")


@pytest.mark.parametrize("menu, item, check", [
    ("client", "#menu-client [data-value=\"B\"]", lambda q: q.client == "B"),
    ("period", "#menu-period [data-value=\"90\"]", lambda q: q.period == "90"),
])
def test_a_pick_survives_a_redraw_between_press_and_release(win, qtbot, menu, item, check):  # noqa: F811
    page = win.reports_page
    view = page.view
    _until_js(qtbot, view, "document.documentElement.dataset.bridge === 'ready'")
    _js(qtbot, view, f"document.querySelector('[data-menu=\"{menu}\"]').click()")
    point = _centre(qtbot, view, item)
    _mouse(QTest.mousePress, view, point)
    _until_js(qtbot, view, "page.held === true")
    # The menu's own items change too, as when a read turns up a new courier.
    state = page.bridge.state
    _progress(
        qtbot, page, reading="Reading 1 of 2 sessions",
        clients=[*state["clients"], {"key": "Z", "label": "Zed", "on": False}],
        periods=[*state["periods"], {"key": "x", "label": "X", "on": False}],
    )
    _mouse(QTest.mouseRelease, view, point)
    qtbot.waitUntil(lambda: check(page.query), timeout=5000)
    # And what was held back is drawn afterwards.
    _until_js(qtbot, view, "!page.held && !page.stale")
