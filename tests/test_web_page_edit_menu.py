"""A right click in a web page's text field offers cut, copy and paste, in the app's language."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMenu

from shared import i18n
from shared.theme import LIGHT_THEME
from shared.web_page import PageBridge, mount_page

PAGE = """<!doctype html><style>/* theme-vars */ body{margin:0}
input{position:absolute;left:0;top:0;width:200px;height:40px}
p{position:absolute;left:0;top:100px;margin:0}</style>
<input id="f"><p>plain</p>"""


def _mount(qtbot, tmp_path):
    page = tmp_path / "page.html"
    page.write_text(PAGE, encoding="utf-8")
    view = QWebEngineView()
    qtbot.addWidget(view)
    bridge = PageBridge()
    with qtbot.waitSignal(view.loadFinished, timeout=10000):
        mount_page(view, bridge, page, "bridge", tokens=lambda: LIGHT_THEME)
    view.resize(400, 300)
    view.show()
    qtbot.wait(300)
    return view, bridge


def _menu(view):
    return next((m for m in view.findChildren(QMenu) if m.isVisible()), None)


def test_a_text_field_offers_paste_in_bulgarian_and_it_pastes(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "_language", "bg")
    monkeypatch.setattr(i18n, "_catalogue", {"Cut": "Изрежи", "Copy": "Копирай", "Paste": "Постави"})
    view, _bridge = _mount(qtbot, tmp_path)
    QApplication.clipboard().setText("3800123456789")

    qtbot.mouseClick(view.focusProxy(), Qt.MouseButton.RightButton, pos=QPoint(20, 20))
    qtbot.waitUntil(lambda: _menu(view) is not None, timeout=5000)
    actions = {a.text(): a for a in _menu(view).actions()}

    assert list(actions) == ["Изрежи", "Копирай", "Постави"]
    actions["Постави"].trigger()

    def pasted():
        got = []
        view.page().runJavaScript("document.getElementById('f').value", got.append)
        qtbot.waitUntil(lambda: bool(got), timeout=2000)
        assert got[0] == "3800123456789"

    qtbot.waitUntil(pasted, timeout=5000)
    _menu(view).close()


def test_a_right_click_on_plain_page_shows_no_menu(qtbot, tmp_path):
    view, _bridge = _mount(qtbot, tmp_path)

    qtbot.mouseClick(view.focusProxy(), Qt.MouseButton.RightButton, pos=QPoint(300, 250))
    qtbot.wait(800)

    assert _menu(view) is None
