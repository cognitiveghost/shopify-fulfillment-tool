"""The Today page's bridge.

Python pushes one `state` map, built by gui/today_state.py; the page draws it
and reports what the operator asks for through the slots below. The page names
a row by its key. Nothing it sends is used as a path.
"""

from PySide6.QtCore import Property, Signal, Slot
from PySide6.QtWebEngineWidgets import QWebEngineView

from gui.web_page import WEB_DIR, PageBridge, mount_page

PAGE = WEB_DIR / "today.html"
CHANNEL_NAME = "today"


class TodayBridge(PageBridge):
    """The Today page's one channel object."""

    stateChanged = Signal()
    refreshRequested = Signal()
    actionRequested = Signal(str)
    newSessionRequested = Signal(str)
    browseRequested = Signal(str)
    shopsReadRequested = Signal()
    shopSignInRequested = Signal(str)
    closeRequested = Signal(str)
    undoRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._state: dict = {}

    def _get_state(self) -> dict:
        return self._state

    state = Property("QVariantMap", _get_state, notify=stateChanged)

    def set_state(self, state: dict) -> None:
        if state == self._state:
            return
        self._state = state
        self.stateChanged.emit()

    @Slot()
    def refresh(self) -> None:
        self.refreshRequested.emit()

    @Slot(str)
    def act(self, key) -> None:
        if isinstance(key, str) and key:
            self.actionRequested.emit(key)

    @Slot(str)
    def closeSession(self, key) -> None:
        if isinstance(key, str) and key:
            self.closeRequested.emit(key)

    @Slot()
    def undo(self) -> None:
        self.undoRequested.emit()

    @Slot(str)
    def newSession(self, client_id) -> None:
        if isinstance(client_id, str) and client_id:
            self.newSessionRequested.emit(client_id)

    @Slot(str)
    def browse(self, client_id) -> None:
        if isinstance(client_id, str) and client_id:
            self.browseRequested.emit(client_id)

    @Slot()
    def readShops(self) -> None:
        self.shopsReadRequested.emit()

    @Slot(str)
    def signInShop(self, key) -> None:
        if isinstance(key, str) and key:
            self.shopSignInRequested.emit(key)


def mount_today_page(view: QWebEngineView) -> TodayBridge:
    """Load the Today page into `view` and return the bridge it talks to."""
    bridge = TodayBridge(view)
    mount_page(view, bridge, PAGE, CHANNEL_NAME)
    return bridge
