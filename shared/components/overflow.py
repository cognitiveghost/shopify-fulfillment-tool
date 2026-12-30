"""The menu beside an object holding what configures it.

The rail is for destinations, so anything that configures the client or this
PC lands here instead. Two sections: the client's own name, then THIS PC --
the header shows a scope a rail item never could.

No icons: seven items with seven icons is a colour chart. Section headers are
disabled QActions rather than QMenu.addSection(), because addSection hands the
drawing to Qt and the artboard pins the type treatment.

Spec: shopify-fulfillment-tool docs/superpowers/specs/2026-09-04-phase9-bundle4-shell-design.md §4
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QMenu, QToolButton

from shared.theme import current_tokens, on_theme_changed

MENU_WIDTH = 284


def round_menu(menu: QMenu) -> QMenu:
    """Give `menu` round corners. Call before it is first shown.

    The look itself is the app stylesheet's QMenu rules (shared/theme.py).
    """
    menu.setWindowFlags(menu.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
    menu.setAttribute(Qt.WA_TranslucentBackground)
    menu.setProperty("rounded", True)
    return menu


class OverflowMenu(QMenu):
    """Sections of app-level actions, styled to the artboard's rungs."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(MENU_WIDTH)
        self._groups: list[QActionGroup] = []
        round_menu(self)

    def clear(self) -> None:
        """Drop the action groups too -- QMenu.clear() takes only the actions.

        The menu is repopulated on every client change, so a group left
        parented here would accumulate for the life of the process.
        """
        for group in self._groups:
            group.setParent(None)
            group.deleteLater()
        self._groups.clear()
        super().clear()

    def add_section(self, title: str) -> QAction:
        """A scope header. Disabled, so it is skipped by keyboard navigation."""
        header = QAction(title, self)
        header.setEnabled(False)
        self.addAction(header)
        return header

    def add_item(self, text: str, slot) -> QAction:
        item = QAction(text, self)
        item.triggered.connect(lambda _checked=False: slot())
        self.addAction(item)
        return item

    def add_choice_group(self, labels: list[str], current: str, slot) -> QActionGroup:
        """Mutually exclusive checkable items.

        Two items rather than one toggle: "Dark mode: off" is a sentence
        nobody reads correctly the first time.
        """
        group = QActionGroup(self)
        group.setExclusive(True)
        self._groups.append(group)
        for label in labels:
            item = QAction(label, self)
            item.setCheckable(True)
            item.setChecked(label == current)
            item.triggered.connect(lambda _c=False, name=label: slot(name))
            group.addAction(item)
            self.addAction(item)
        return group


def overflow_button(menu: OverflowMenu, parent=None) -> QToolButton:
    """The three-dot button that opens the menu on one press.

    build_stylesheet has a QPushButton rule but no QToolButton one, so the
    global `QWidget { background-color: surface }` would leave this flat with
    no border and no hover.
    """
    button = QToolButton(parent)
    button.setText("⋯")
    button.setPopupMode(QToolButton.InstantPopup)
    button.setMenu(menu)

    def restyle(_tokens=None):
        theme = current_tokens()
        button.setStyleSheet(
            f"QToolButton {{ background-color: {theme.surface_raised};"
            f" border: 1px solid {theme.border};"
            f" border-radius: {theme.radius_sm}px; padding: 2px 6px;"
            f" color: {theme.text}; }}"
            f"QToolButton:hover {{ background-color: {theme.hover}; }}"
            f"QToolButton::menu-indicator {{ image: none; }}"
        )

    on_theme_changed(button, restyle)
    return button
