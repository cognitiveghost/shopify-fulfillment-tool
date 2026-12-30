"""Client creation. Editing a client's profile is the Client settings window's
Profile page (gui/settings/window.py)."""

import logging
import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
)

from gui.components import DialogFrame, InlineMessage, field, show_error, toast
from gui.components.swatches import ColorSwatches
from gui.theme_manager import apply_dialog_button_roles
from shared.i18n import _
from shared.theme import CLIENT_SWATCHES
from shopify_tool.groups_manager import GroupsManager
from shopify_tool.profile_manager import (
    ProfileManager,
    ProfileManagerError,
    ValidationError,
)

logger = logging.getLogger(__name__)

_DEFAULT_COLOR = CLIENT_SWATCHES[3]  # green


def _suggest_id(name: str, taken: set[str]) -> str:
    """The first word of the name, else all of them. Nothing for a name the ID's
    letters can't spell: the ID can't be changed, so a part of a word is worse
    than none."""
    words = [w for w in (re.sub(r"\W", "", part) for part in name.split()) if w]
    if not words or not all(word.isascii() for word in words):
        return ""
    for candidate in (words[0], "_".join(words)):
        candidate = candidate.upper()[:20]
        if candidate not in taken and ProfileManager.validate_client_id(candidate)[0]:
            return candidate
    return words[0].upper()[:20]  # the field says what is wrong with it


class _EnterGoesOn(QLineEdit):
    """Enter moves on instead of pressing Create, so the suggested ID is seen."""

    entered = Signal()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.entered.emit()
            return
        super().keyPressEvent(event)


class ClientCreationDialog(DialogFrame):
    """Dialog for creating a new client profile."""

    def __init__(
        self,
        profile_manager: ProfileManager,
        groups_manager: GroupsManager | None = None,
        parent=None,
        clients: list[tuple[str, str]] | None = None,
        archived_ids: list[str] | None = None,
    ):
        super().__init__(parent, title=_("New client"), width=500)
        self.profile_manager = profile_manager
        self.groups_manager = groups_manager
        self._live = {cid.upper() for cid, _name in clients or []}
        self._archived = {cid.upper() for cid in archived_ids or []}
        self.client_name_input = _EnterGoesOn()
        self.client_name_input.setPlaceholderText(_("e.g., M Cosmetics"))
        self.body.addLayout(field(_("Name"), self.client_name_input))
        self.client_name_error = InlineMessage(self)
        self.body.addWidget(self.client_name_error)

        self.client_id_input = QLineEdit()
        self.client_id_input.setPlaceholderText(_("e.g., M, A, B"))
        self.body.addLayout(field(
            _("ID"),
            self.client_id_input,
            _("Names the folder on the server. Letters, numbers and _, up to 20. "
              "It can't be changed later."),
        ))
        self.client_id_error = InlineMessage(self)
        self.body.addWidget(self.client_id_error)
        # The ID follows the name until it is typed by hand.
        self._suggested = ""
        self.client_name_input.entered.connect(self.client_id_input.setFocus)
        self.client_id_input.textChanged.connect(self._check_id)
        self.client_name_input.textChanged.connect(self._on_name)

        row = QHBoxLayout()
        row.setSpacing(12)
        self.group_combo = QComboBox()
        self.group_combo.addItem(_("(No group)"), None)
        row.addLayout(field(_("Group"), self.group_combo), 1)

        # Copy settings from: Defaults, then every live client
        self.copy_combo = QComboBox()
        self.copy_combo.addItem(_("Defaults"), None)
        for cid, name in clients or []:
            label = f"{name}  ({cid})" if name and name != cid else cid
            self.copy_combo.addItem(label, cid)
        self.copy_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.copy_combo.setMinimumContentsLength(14)
        row.addLayout(field(_("Copy settings from"), self.copy_combo), 1)
        self.body.addLayout(row)

        self.swatches = ColorSwatches(_DEFAULT_COLOR)
        self.body.addLayout(field(_("Colour"), self.swatches))

        self.pin_checkbox = QCheckBox(_("Pin to the top of the client list"))
        self.body.addWidget(self.pin_checkbox)

        # Load groups (will disable combo if manager not provided)
        self._load_groups()

        self.create_button = QPushButton(_("Create client"))
        self.buttons.addButton(self.create_button, QDialogButtonBox.AcceptRole)
        cancel = self.buttons.addButton(QDialogButtonBox.Cancel)
        cancel.setText(_("Cancel"))
        apply_dialog_button_roles(self.buttons)
        self.create_button.setDefault(True)
        self.buttons.accepted.connect(self.validate_and_accept)
        self.buttons.rejected.connect(self.reject)
        self._check_id("")  # Create starts disabled

    @property
    def current_color(self) -> str:
        return self.swatches.current

    def _on_name(self, name: str) -> None:
        self.client_name_error.clear()
        if self.client_id_input.text() not in ("", self._suggested):
            return
        self._suggested = _suggest_id(name, self._live | self._archived)
        self.client_id_input.setText(self._suggested)

    def _check_id(self, text: str) -> None:
        """Show the first problem with the ID as you type; Create waits for none."""
        cid = text.strip().upper()
        problem = ""
        if cid:
            ok, message = ProfileManager.validate_client_id(cid)
            if not ok:
                problem = message
            elif cid in self._live:
                problem = _("CLIENT_{cid} already exists.", cid=cid)
            elif cid in self._archived:
                problem = _(
                    "CLIENT_{cid} is archived. Restore it from Manage clients.", cid=cid
                )
        if problem:
            self.client_id_error.show_message(problem)
        else:
            self.client_id_error.clear()
        self.create_button.setEnabled(bool(cid) and not problem)

    def _load_groups(self):
        """Load available groups into dropdown."""
        if not self.groups_manager:
            self.group_combo.setEnabled(False)
            return

        groups = self.groups_manager.list_groups()
        for group in groups:
            self.group_combo.addItem(group.get("name", "Unknown"), group.get("id"))

    def validate_and_accept(self):
        """Validate inputs and create client profile."""
        client_id = self.client_id_input.text().strip()
        client_name = self.client_name_input.text().strip()

        # Validate inputs
        if not client_id:
            self.client_id_error.show_message(_("Enter a client ID."))
            return

        if not client_name:
            self.client_name_error.show_message(_("Enter a client name."))
            return

        # Validate client ID format
        is_valid, error_msg = ProfileManager.validate_client_id(client_id)
        if not is_valid:
            self.client_id_error.show_message(error_msg)
            return

        # Try to create client profile
        try:
            success = self.profile_manager.create_client_profile(
                client_id,
                client_name,
                ui_settings={
                    "is_pinned": self.pin_checkbox.isChecked(),
                    "group_id": self.group_combo.currentData(),
                    "custom_color": self.current_color,
                },
                copy_from=self.copy_combo.currentData(),
            )
            if success:
                self.accept()
                if self.parent() is not None:
                    toast(
                        self.parent(),
                        _("Client CLIENT_{cid} created.", cid=client_id.upper()),
                    )
            else:
                self.client_id_error.show_message(
                    _(
                        "CLIENT_{cid} already exists or is archived.",
                        cid=client_id.upper(),
                    )
                )
        except (ValidationError, ProfileManagerError):
            logger.exception("Failed to create client profile")
            show_error(
                self,
                _("The client profile wasn't created"),
                _("Details are in Logs."),
            )
        except Exception:
            logger.exception("Unexpected error creating client")
            show_error(
                self,
                _("The client profile wasn't created"),
                _("Details are in Logs."),
            )
