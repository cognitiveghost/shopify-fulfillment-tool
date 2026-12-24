"""The yellow bar over every page while a test session is open."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton

from gui.theme_manager import font_css, get_theme_manager, set_button_role
from shared.i18n import _
from shared.theme import on_theme_changed


class TrialBanner(QFrame):
    closeRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("TrialBanner")
        self.setAttribute(Qt.WA_StyledBackground, True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 6, 16, 6)
        layout.setSpacing(12)
        self.title = QLabel(_("Test session"), self)
        self.text = QLabel(
            _("Only on this PC. Nothing goes to history, stock memory, statistics or Packer."), self
        )
        self.text.setWordWrap(True)
        self.counts = QLabel("", self)
        self.detail = QLabel("", self)
        self.detail.setWordWrap(True)
        self.close_button = QPushButton(_("Close test"), self)
        set_button_role(self.close_button, "secondary")
        self.close_button.clicked.connect(self.closeRequested.emit)
        layout.addWidget(self.title)
        layout.addWidget(self.text, 1)
        layout.addWidget(self.counts)
        layout.addWidget(self.detail)
        layout.addWidget(self.close_button)
        on_theme_changed(self, self._apply_theme)
        self.hide()

    def _apply_theme(self, theme=None) -> None:
        theme = theme or get_theme_manager().get_current_theme()
        self.setStyleSheet(
            f"#TrialBanner {{ background-color: {theme.status_warning_bg};"
            f" border-bottom: 1px solid {theme.status_warning}; }}"
        )
        words = f"color: {theme.status_warning}; background: transparent;"
        for label, bold in (
            (self.title, True), (self.text, False), (self.counts, True), (self.detail, False)
        ):
            label.setStyleSheet(f"{font_css('body', bold=bold)} {words}")

    def show_state(self, on: bool, counts: str = "", detail: str = "") -> None:
        for label, value in ((self.counts, counts), (self.detail, detail)):
            label.setText(value)
            label.setVisible(bool(value))
        self.setVisible(on)
