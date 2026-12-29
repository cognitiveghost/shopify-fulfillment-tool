"""Keyboard shortcuts, from the command-bar overflow (phase 1 spec section 5.7).

SHORTCUTS is hand-kept; tests/test_shortcuts_dialog.py fails when a row names a
key the main window no longer binds.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QVBoxLayout,
)

from shared.i18n import N_, _
from shared.theme import current_tokens

# The key combo stays as typed; the action is translated at display.
SHORTCUTS = (
    ("Ctrl+0", N_("Go to Today")),
    ("Ctrl+1 … Ctrl+5", N_("Go to Setup, Results, Browse, Logs, Tools")),
    ("Ctrl+6", N_("Go to Reports")),
    ("Ctrl+R", N_("Run analysis")),
    ("Ctrl+F", N_("Search results")),
    ("Ctrl+K", N_("Find an order in any session")),
    ("Ctrl+Z", N_("Undo the last change")),
    ("F5", N_("Refresh Today, or the session list on Browse")),
    ("F1", N_("User guide")),
)


class ShortcutsDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Keyboard shortcuts"))
        # Opened from the overflow menu each time; don't keep one per open.
        self.setAttribute(Qt.WA_DeleteOnClose)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        mono = current_tokens().font_family_mono
        for combo, action in SHORTCUTS:
            keys = QLabel(combo)
            keys.setStyleSheet(f"font-family: {mono};")
            form.addRow(keys, QLabel(_(action)))
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
