"""Enter in the Add product box, with real key presses. Never mark skip."""

from PySide6.QtCore import Qt
from test_results_bridge import _until_js
from test_results_pane import _js, doc  # noqa: F401


def _enter(qtbot, view):
    qtbot.keyClick(view.focusProxy(), Qt.Key_Return)
    qtbot.wait(150)


def test_one_enter_picks_and_only_the_next_adds(qtbot, doc):  # noqa: F811
    view, bridge = doc
    added = []
    bridge.productAddRequested.connect(lambda *a: added.append(a))
    bridge.set_catalog([{"sku": "SHIRT-RED", "name": "Shirt", "left": 5}])
    _js(qtbot, view, "document.querySelector('#rows .row .col-order').click()")
    _js(qtbot, view, "document.getElementById('pane-add-product').click()")
    _js(qtbot, view, "var i = document.getElementById('add-search'); i.focus(); i.value = 'shirt';"
                     " i.dispatchEvent(new Event('input'))")
    view.setFocus()
    _enter(qtbot, view)
    assert added == []
    _enter(qtbot, view)
    _until_js(qtbot, view, "document.getElementById('add-box') === null")
    assert [a[1:] for a in added] == [("SHIRT-RED", 1)]
