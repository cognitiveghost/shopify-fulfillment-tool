"""The one confirm: for acts that destroy data Undo cannot reach.

The accept button is the verb, so the consequence is written on the thing you
press. Cancel is the default, so a reflexive Enter destroys nothing. An
undoable act never confirms; its toast carries Undo instead.

Spec: shopify-fulfillment-tool docs/superpowers/specs/2026-09-10-phase9-bundle9-message-boxes-design.md §4.2
"""

from PySide6.QtWidgets import (
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QPushButton,
)

from shared.components.dialog import DialogFrame
from shared.i18n import _
from shared.theme import apply_dialog_button_roles, font_css, set_button_role

_VERBS_THAT_NAME_NO_ACT = {"ok", "yes", "confirm", "continue"}


class ConfirmDialog(DialogFrame):
    """Title asks the question, body states count and consequence, verb acts.

    `destructive` fills the verb red: for deleting only.
    """

    def __init__(
        self, parent, *, title: str, body: str, verb: str, require_text: str | None = None,
        destructive: bool = False,
    ) -> None:
        if verb.strip().lower() in _VERBS_THAT_NAME_NO_ACT:
            raise ValueError(f"A confirm names its act; {verb!r} does not")
        # Narrower than 400, and Windows cuts the title in the title bar.
        super().__init__(parent, title=title, width=420)

        self.body_label = QLabel(body, self)
        self.body_label.setWordWrap(True)
        self.body_label.setStyleSheet(font_css("body"))
        self.body.addWidget(self.body_label)

        self.confirm_input = None
        if require_text is not None:
            self.confirm_input = QLineEdit(self)
            self.confirm_input.setPlaceholderText(
                _("Type {require_text} to confirm", require_text=require_text)
            )
            self.body.addWidget(self.confirm_input)

        self.cancel_button = self.buttons.addButton(
            QDialogButtonBox.StandardButton.Cancel
        )
        # Qt's own button texts stay English: no Qt translator is installed.
        self.cancel_button.setText(_("Cancel"))
        self.verb_button = QPushButton(verb, self)
        self.buttons.addButton(self.verb_button, QDialogButtonBox.ButtonRole.AcceptRole)
        apply_dialog_button_roles(self.buttons)
        if destructive:
            set_button_role(self.verb_button, "critical")
        self.verb_button.setAutoDefault(False)
        self.cancel_button.setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        if self.confirm_input is not None:
            self.verb_button.setEnabled(False)
            self.confirm_input.textChanged.connect(
                lambda text: self.verb_button.setEnabled(text.strip() == require_text)
            )

    @classmethod
    def ask(
        cls, parent, *, title: str, body: str, verb: str, require_text: str | None = None,
        destructive: bool = False,
    ) -> bool:
        """Show the confirm and return True only if the verb was pressed."""
        dialog = cls(parent, title=title, body=body, verb=verb, require_text=require_text,
                     destructive=destructive)
        return bool(dialog.exec())
