"""Manage clients: the groups, and the archived clients with a Restore each."""

import logging
from collections.abc import Callable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from gui.components import (
    ConfirmDialog,
    DialogFrame,
    ElidedLabel,
    ErrorBanner,
    show_error,
    toast,
)
from gui.components.swatches import ColorSwatches
from shared.components.overflow import round_menu
from shared.i18n import _
from shared.icons import icon
from shared.theme import CLIENT_SWATCHES, current_tokens, set_button_role
from shopify_tool.groups_manager import GroupsManager, GroupsManagerError

logger = logging.getLogger(__name__)


class _Dot(QAbstractButton):
    """A group's colour; a press offers the ready colours."""

    picked = Signal(str)

    def __init__(self, color: str, parent=None) -> None:
        super().__init__(parent)
        self.color = color
        self.setFixedSize(20, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(_("Change colour"))
        self.setAccessibleName(_("Change colour"))
        self.clicked.connect(lambda _c=False: self.popup())

    def set_color(self, color: str) -> None:
        self.color = color
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QColor(current_tokens().focus_ring) if self.hasFocus() else Qt.NoPen)
        painter.setBrush(QColor(self.color))
        painter.drawEllipse(self.rect().center(), 6, 6)

    def popup(self) -> None:
        menu = round_menu(QMenu(self))
        swatches = ColorSwatches(self.color, menu)
        swatches.setContentsMargins(4, 2, 4, 2)
        action = QWidgetAction(menu)
        action.setDefaultWidget(swatches)
        menu.addAction(action)
        chosen: list[str] = []
        swatches.picked.connect(lambda color: (chosen.append(color), menu.close()))
        menu.exec(self.mapToGlobal(self.rect().bottomLeft()))
        menu.deleteLater()
        # After the menu has gone: picking may rebuild the row that owns this dot.
        if chosen:
            self.picked.emit(chosen[-1])


class _NameEdit(QLineEdit):
    """Enter or leaving the field saves; Esc gives up without closing the dialog."""

    cancelled = Signal()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()
            return
        super().keyPressEvent(event)


def _small(text: str, parent=None) -> QPushButton:
    button = QPushButton(text, parent)
    button.setAutoDefault(False)
    return button


def _icon_button(name: str, tip: str) -> QPushButton:
    button = _small("")
    button.setIcon(icon(name))
    button.setIconSize(QSize(16, 16))
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    set_button_role(button, "ghost")
    return button


def _name_column(text: str, width: int) -> ElidedLabel:
    """A bold name in a column of its own, cut in the middle when it is long."""
    label = ElidedLabel(text)
    label.setStyleSheet("font-weight: bold;")
    # ElidedLabel asks for no width, so the column's is set as a policy.
    label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
    label.setFixedWidth(width)
    return label


def _secondary(text: str) -> QLabel:
    label = ElidedLabel(text)
    label.setStyleSheet(f"color: {current_tokens().text_secondary};")
    return label


class _List(QScrollArea):
    """Rows in a bordered box that scrolls when there are many."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setObjectName("manageList")
        self.setStyleSheet(
            f"#manageList {{ border: 1px solid {current_tokens().border_subtle};"
            f" border-radius: 10px; }}"
        )
        host = QWidget()
        self.rows = QVBoxLayout(host)
        self.rows.setContentsMargins(4, 0, 4, 0)
        self.rows.setSpacing(0)
        self.rows.addStretch()
        self.setWidget(host)

    def add(self, row: QWidget) -> None:
        if self.rows.count() > 1:
            line = QFrame()
            line.setFixedHeight(1)
            line.setStyleSheet(f"background-color: {current_tokens().border_subtle};")
            self.rows.insertWidget(self.rows.count() - 1, line)
        row.setMinimumHeight(44)
        self.rows.insertWidget(self.rows.count() - 1, row)

    def clear(self) -> None:
        while self.rows.count() > 1:
            widget = self.rows.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()


class GroupRow(QWidget):
    def __init__(self, group: dict, members: list[str], parent=None) -> None:
        super().__init__(parent)
        self.group_id = group.get("id")
        self.name = group.get("name", "")
        self.color = group.get("color") or current_tokens().accent_fill

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 2, 4)
        layout.setSpacing(10)
        self.dot = _Dot(self.color, self)
        layout.addWidget(self.dot)
        self.name_label = _name_column(self.name, 130)
        layout.addWidget(self.name_label)
        self.name_edit = _NameEdit(self)
        self.name_edit.setMaximumWidth(200)
        self.name_edit.hide()
        layout.addWidget(self.name_edit)
        self.members_label = _secondary(", ".join(members))
        self.members_label.setToolTip(", ".join(members))
        layout.addWidget(self.members_label, 1)
        self.rename_button = _icon_button("pencil", _("Rename"))
        self.delete_button = _icon_button("trash-2", _("Delete"))
        layout.addWidget(self.rename_button)
        layout.addWidget(self.delete_button)


class ArchivedRow(QWidget):
    def __init__(self, client: dict, parent=None) -> None:
        super().__init__(parent)
        self.client = client
        self.client_id = client["client_id"]
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 2, 4)
        layout.setSpacing(10)
        self.name_label = _name_column(client.get("client_name") or self.client_id, 180)
        layout.addWidget(self.name_label)
        detail = self.client_id
        day = (client.get("archived_at") or "")[:10].split("-")
        if len(day) == 3:
            detail = _("{client_id} · archived {date}", client_id=self.client_id,
                       date=".".join(reversed(day)))
        self.detail_label = _secondary(detail)
        layout.addWidget(self.detail_label, 1)
        self.restore_button = _small(_("Restore"))
        layout.addWidget(self.restore_button)


class ManageClientsDialog(DialogFrame):
    """Groups are edited here. A restore is the caller's to run: it calls
    remove_archived() when it has worked."""

    def __init__(
        self,
        groups_manager: GroupsManager,
        profile_manager,
        archived: list[dict],
        restore: Callable[[str], None],
        parent=None,
    ) -> None:
        super().__init__(parent, title=_("Manage clients"), width=560)
        self.groups_manager = groups_manager
        self.profile_manager = profile_manager
        self._restore = restore
        self._renaming: GroupRow | None = None
        self.group_rows: list[GroupRow] = []
        self.archived_rows: list[ArchivedRow] = []

        tokens = current_tokens()
        segments = QFrame(self)
        segments.setObjectName("manageTabs")
        segments.setStyleSheet(
            f"#manageTabs {{ background: {tokens.surface_sunken}; border: 1px solid {tokens.border};"
            f" border-radius: 8px; }}"
            f"#manageTabs QPushButton {{ background: transparent; border: 1px solid transparent;"
            f" border-radius: 6px; padding: 0 12px; min-height: 26px; color: {tokens.text_secondary}; }}"
            f"#manageTabs QPushButton:checked {{ background: {tokens.surface};"
            f" border-color: {tokens.border_subtle}; color: {tokens.text}; font-weight: bold; }}"
            f"#manageTabs QPushButton:focus {{ border-color: {tokens.focus_ring}; }}"
        )
        tabs = QHBoxLayout(segments)
        tabs.setContentsMargins(2, 2, 2, 2)
        tabs.setSpacing(2)
        self.tabs = QButtonGroup(self)
        self.pages = QStackedWidget(self)
        for index, button in enumerate((_small(""), _small(""))):
            button.setCheckable(True)
            self.tabs.addButton(button, index)
            tabs.addWidget(button)
        self.tabs.idClicked.connect(self.pages.setCurrentIndex)
        self.body.addWidget(segments, 0, Qt.AlignLeft)

        groups_page = QWidget()
        column = QVBoxLayout(groups_page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.group_list = _List()
        column.addWidget(self.group_list, 1)
        add = QHBoxLayout()
        add.setContentsMargins(13, 0, 0, 0)
        add.setSpacing(10)
        self.new_dot = _Dot(CLIENT_SWATCHES[0])
        self.new_dot.picked.connect(self.new_dot.set_color)
        add.addWidget(self.new_dot)
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText(_("New group"))
        add.addWidget(self.new_name, 1)
        self.add_button = _small(_("Add"))
        self.add_button.setEnabled(False)
        add.addWidget(self.add_button)
        column.addLayout(add)
        self.new_name.textChanged.connect(lambda text: self.add_button.setEnabled(bool(text.strip())))
        self.new_name.returnPressed.connect(self._create_group)
        self.add_button.clicked.connect(lambda _c=False: self._create_group())
        self.pages.addWidget(groups_page)

        archived_page = QWidget()
        column = QVBoxLayout(archived_page)
        column.setContentsMargins(0, 0, 0, 0)
        self.archived_list = _List()
        column.addWidget(self.archived_list)
        self.empty_label = QLabel(_("No archived clients"))
        self.empty_label.setStyleSheet(f"color: {current_tokens().text_secondary};")
        column.addWidget(self.empty_label)
        column.addStretch()
        self.pages.addWidget(archived_page)
        self.pages.setMinimumHeight(280)
        self.body.addWidget(self.pages, 1)

        for client in archived:
            self._add_archived(client)

        close = self.buttons.addButton(QDialogButtonBox.StandardButton.Close)
        close.setText(_("Close"))
        close.setAutoDefault(False)
        self.buttons.rejected.connect(self.reject)

        self._load_groups()
        self._count_archived()
        self.tabs.button(0).setChecked(True)
        self.new_name.setFocus()

    def _count_archived(self) -> None:
        count = len(self.archived_rows)
        self.tabs.button(1).setText(_("Archived {count}", count=count))
        self.archived_list.setVisible(count > 0)
        self.empty_label.setVisible(count == 0)

    def _add_archived(self, client: dict) -> None:
        row = ArchivedRow(client)
        row.restore_button.clicked.connect(lambda _c=False, cid=row.client_id: self._restore(cid))
        self.archived_list.add(row)
        self.archived_rows.append(row)

    def remove_archived(self, client_id: str) -> None:
        """Drop a restored client's row; its group has a member again."""
        left = [r.client for r in self.archived_rows if r.client_id != client_id]
        self.archived_rows = []
        self.archived_list.clear()
        for client in left:
            self._add_archived(client)
        self._count_archived()
        self._load_groups()

    def _load_groups(self) -> None:
        self._renaming = None
        self.group_list.clear()
        self.group_rows = []
        try:
            members = self._members()
            for group in self.groups_manager.list_groups():
                row = GroupRow(group, members.get(group.get("id"), []))
                row.rename_button.clicked.connect(lambda _c=False, r=row: self._start_rename(r))
                row.delete_button.clicked.connect(lambda _c=False, r=row: self._delete_group(r.group_id))
                row.dot.picked.connect(lambda color, r=row: self._recolor(r, color))
                row.name_edit.editingFinished.connect(lambda r=row: self._finish_rename(r))
                row.name_edit.cancelled.connect(lambda r=row: self._cancel_rename(r))
                self.group_list.add(row)
                self.group_rows.append(row)
        except Exception:
            logger.exception("Failed to load groups")
            show_error(self, _("Groups didn't load"), _("Details are in Logs."))
        self.tabs.button(0).setText(_("Groups {count}", count=len(self.group_rows)))
        self._offer_colour()

    def _members(self) -> dict[str, list[str]]:
        """Client names by group ID. Each client's config is read once, not once a group."""
        members: dict[str, list[str]] = {}
        for client_id in self.profile_manager.list_clients():
            config = self.profile_manager.load_client_config(client_id) or {}
            group_id = config.get("ui_settings", {}).get("group_id")
            if group_id:
                members.setdefault(group_id, []).append(config.get("client_name") or client_id)
        return members

    def _offer_colour(self) -> None:
        """The next new group gets a colour no group has yet."""
        used = {row.color.lower() for row in self.group_rows}
        self.new_dot.set_color(
            next((c for c in CLIENT_SWATCHES if c not in used), CLIENT_SWATCHES[0])
        )

    def _done(self, message: str) -> None:
        banner = ErrorBanner.for_window(self)
        if banner is not None:
            banner.dismiss()
        toast(self, message)

    def _create_group(self) -> None:
        name = self.new_name.text().strip()
        if not name:
            return
        try:
            self.groups_manager.create_group(name, self.new_dot.color)
        except Exception:
            logger.exception("Failed to create group")
            show_error(self, _("The group wasn't created"), _("Details are in Logs."))
            return
        self.new_name.clear()
        self._done(_("Group {name} created.", name=name))
        self._load_groups()

    def _still_there(self, group_id: str) -> dict | None:
        group = self.groups_manager.get_group(group_id)
        if not group:
            logger.warning(f"Group {group_id} not found")
            show_error(
                self,
                _("The group wasn't found"),
                _("It may have been deleted on another PC. The list is reloaded."),
            )
            self._load_groups()
        return group

    def _start_rename(self, row: GroupRow) -> None:
        self._renaming = row
        row.name_label.hide()
        row.name_edit.setText(row.name)
        row.name_edit.show()
        row.name_edit.setFocus()
        row.name_edit.selectAll()

    def _cancel_rename(self, row: GroupRow) -> None:
        self._renaming = None
        row.name_edit.hide()
        row.name_label.show()

    def _finish_rename(self, row: GroupRow) -> None:
        # Fires again when the hidden field loses focus: only the first counts.
        if self._renaming is not row:
            return
        name = row.name_edit.text().strip()
        self._cancel_rename(row)
        if name and name != row.name and self._update_group(row.group_id, name, name=name):
            row.name = name
            row.name_label.setText(name)

    def _recolor(self, row: GroupRow, color: str) -> None:
        # A stored "#FF0000" is the same colour as "#ff0000" (AUDIT-10-10).
        if color.lower() == row.color.lower():
            return
        if self._update_group(row.group_id, row.name, color=color):
            row.color = color
            row.dot.set_color(color)
            self._offer_colour()

    def _update_group(self, group_id: str, shown: str, **changes) -> bool:
        """The row is updated in place: rebuilding the rows would delete the
        button being pressed."""
        if not self._still_there(group_id):
            return False
        try:
            self.groups_manager.update_group(group_id, **changes)
        except Exception:
            logger.exception("Failed to update group")
            show_error(self, _("The group wasn't updated"), _("Details are in Logs."))
            return False
        self._done(_("Group {name} updated.", name=shown))
        return True

    def _delete_group(self, group_id: str) -> None:
        group = self._still_there(group_id)
        if not group:
            return
        name = group.get("name", "")
        count = len(self.groups_manager.get_clients_in_group(group_id, self.profile_manager))
        if not ConfirmDialog.ask(
            self,
            title=_("Delete the group {name}?", name=name),
            body=_("{client_count} client(s) lose their group. The clients stay.", client_count=count),
            verb=_("Delete group"),
            destructive=True,
        ):
            return
        try:
            self.groups_manager.delete_group(group_id, self.profile_manager)
        except GroupsManagerError:
            logger.exception("Failed to delete group")
            show_error(self, _("The group wasn't deleted"), _("Details are in Logs."))
            return
        except Exception:
            logger.exception("Unexpected error deleting group")
            show_error(self, _("The group wasn't deleted"), _("Details are in Logs."))
            return
        self._done(_("Group {name} deleted.", name=name))
        self._load_groups()
