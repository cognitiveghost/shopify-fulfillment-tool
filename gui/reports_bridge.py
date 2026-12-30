"""The Reports page's bridge.

Python pushes one `state` map, built by gui/reports_state.py; the page draws it
and reports what the operator picks through the slots below. A row is named by
a key from the state, which is only looked up there, never used as a path.
"""

from PySide6.QtCore import Property, Signal, Slot
from PySide6.QtWebEngineWidgets import QWebEngineView

from gui.web_page import WEB_DIR, PageBridge, mount_page

PAGE = WEB_DIR / "reports.html"
CHANNEL_NAME = "reports"


class ReportsBridge(PageBridge):
    """The Reports page's one channel object."""

    stateChanged = Signal()
    picked = Signal(str, str)  # what, value
    datesPicked = Signal(str, str)
    sortRequested = Signal(int)
    rowRequested = Signal(str)
    exportRequested = Signal()
    compareRequested = Signal(str, str)  # what, value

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

    @Slot(str, str)
    def pick(self, what, value) -> None:
        self.picked.emit(str(what), str(value))

    @Slot(str, str)
    def dates(self, start, end) -> None:
        self.datesPicked.emit(str(start), str(end))

    @Slot(int)
    def sortBy(self, column) -> None:
        self.sortRequested.emit(int(column))

    @Slot(str)
    def openRow(self, key) -> None:
        if isinstance(key, str) and key:
            self.rowRequested.emit(key)

    @Slot(str, str)
    def compare(self, what, value) -> None:
        self.compareRequested.emit(str(what), str(value))

    @Slot()
    def exportView(self) -> None:
        self.exportRequested.emit()


def mount_reports_page(view: QWebEngineView) -> ReportsBridge:
    """Load the Reports page into `view` and return the bridge it talks to."""
    bridge = ReportsBridge(view)
    mount_page(view, bridge, PAGE, CHANNEL_NAME)
    return bridge
