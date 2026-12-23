"""The one confirm: for acts that destroy data Undo cannot reach.

The accept button is the verb, so the consequence is written on the thing you
press. Cancel is the default, so a reflexive Enter destroys nothing. An
undoable act never confirms; its toast carries Undo instead.

Spec: shopify-fulfillment-tool docs/superpowers/specs/2026-09-10-phase9-bundle9-message-boxes-design.md §4.2
"""

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from shared.i18n import _
from shared.theme import apply_dialog_button_roles, font_css

_VERBS_THAT_NAME_NO_ACT = {"ok", "yes", "confirm", "continue"}


class ConfirmDialog(QDialog):
    """Title asks the question, body states count and consequence, verb acts."""

    def __init__(
        self, parent, *, title: str, body: str, verb: str, require_text: str | None = None
    ) -> None:
        if verb.strip().lower() in _VERBS_THAT_NAME_NO_ACT:
            raise ValueError(f"A confirm names its act; {verb!r} does not")
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        # Narrower, and Windows cuts the title in the title bar.
        self.setMinimumWidth(400)

        layout = QVBoxLayout(self)
        # Fonts are baked here rather than re-run on a theme change: a modal
        # lives for seconds and nothing can toggle the theme behind it.
        heading = QLabel(title, self)
        heading.setWordWrap(True)
        heading.setStyleSheet(font_css("heading"))
        layout.addWidget(heading)

        self.body_label = QLabel(body, self)
        self.body_label.setWordWrap(True)
        self.body_label.setStyleSheet(font_css("body"))
        layout.addWidget(self.body_label)

        self.confirm_input = None
        if require_text is not None:
            self.confirm_input = QLineEdit(self)
            self.confirm_input.setPlaceholderText(
                _("Type {require_text} to confirm", require_text=require_text)
            )
            layout.addWidget(self.confirm_input)

        self.buttons = QDialogButtonBox(self)
        self.cancel_button = self.buttons.addButton(
            QDialogButtonBox.StandardButton.Cancel
        )
        # Qt's own button texts stay English: no Qt translator is installed.
        self.cancel_button.setText(_("Cancel"))
        self.verb_button = QPushButton(verb, self)
        self.buttons.addButton(self.verb_button, QDialogButtonBox.ButtonRole.AcceptRole)
        apply_dialog_button_roles(self.buttons)
        self.verb_button.setAutoDefault(False)
        self.cancel_button.setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        if self.confirm_input is not None:
            self.verb_button.setEnabled(False)
            self.confirm_input.textChanged.connect(
                lambda text: self.verb_button.setEnabled(text.strip() == require_text)
            )

    @classmethod
    def ask(
        cls, parent, *, title: str, body: str, verb: str, require_text: str | None = None
    ) -> bool:
        """Show the confirm and return True only if the verb was pressed."""
        dialog = cls(parent, title=title, body=body, verb=verb, require_text=require_text)
        return bool(dialog.exec())
