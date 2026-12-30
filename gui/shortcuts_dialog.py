"""Keyboard shortcuts, from the command-bar overflow (phase 1 spec section 5.7).

SHORTCUTS is hand-kept; tests/test_shortcuts_dialog.py fails when a row names a
key the main window no longer binds.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel

from gui.components import DialogFrame
from shared.i18n import N_, _
from shared.theme import current_tokens, font_css

# The key combo stays as typed; the action is translated at display.
GO_TO = (
    ("Ctrl+0", N_("Today")),
    ("Ctrl+1", N_("Setup")),
    ("Ctrl+2", N_("Results")),
    ("Ctrl+3", N_("Browse")),
    ("Ctrl+4", N_("Logs")),
    ("Ctrl+5", N_("Tools")),
    ("Ctrl+6", N_("Reports")),
)
DO = (
    ("Ctrl+K", N_("Find an order")),
    ("Ctrl+R", N_("Run analysis")),
    ("Ctrl+F", N_("Search results")),
    ("Ctrl+Z", N_("Undo")),
    ("F5", N_("Refresh the list")),
    ("F1", N_("User guide")),
)
SHORTCUTS = GO_TO + DO


class ShortcutsDialog(DialogFrame):
    def __init__(self, parent=None) -> None:
        super().__init__(parent, title=_("Keyboard shortcuts"), width=560)
        # Opened from the overflow menu each time; don't keep one per open.
        self.setAttribute(Qt.WA_DeleteOnClose)
        tokens = current_tokens()
        cap = (
            f"font-family: {tokens.font_family_mono}; color: {tokens.text_secondary};"
            f" background-color: {tokens.surface_raised};"
            f" border: 1px solid {tokens.border_subtle}; border-radius: 4px; padding: 2px 7px;"
        )
        columns = QHBoxLayout()
        columns.setSpacing(36)
        for title, rows in ((_("Go to"), GO_TO), (_("Do"), DO)):
            grid = QGridLayout()
            grid.setHorizontalSpacing(6)
            grid.setVerticalSpacing(9)
            head = QLabel(title)
            head.setStyleSheet(
                f"{font_css('caption')} font-weight: bold; color: {tokens.text_secondary};"
            )
            grid.addWidget(head, 0, 0, 1, 4)
            for line, (combo, action) in enumerate(rows, start=1):
                keys = QHBoxLayout()
                keys.setSpacing(6)
                for key in combo.split("+"):
                    label = QLabel(key)
                    label.setStyleSheet(cap)
                    keys.addWidget(label)
                keys.addStretch()
                grid.addLayout(keys, line, 0)
                grid.addWidget(QLabel(_(action)), line, 1)
            grid.setColumnMinimumWidth(0, 76)
            grid.setRowStretch(len(rows) + 1, 1)
            grid.setColumnStretch(1, 1)
            columns.addLayout(grid, 1)
        self.body.addLayout(columns)
        close = self.buttons.addButton(QDialogButtonBox.Close)
        close.setText(_("Close"))
        self.buttons.rejected.connect(self.reject)
