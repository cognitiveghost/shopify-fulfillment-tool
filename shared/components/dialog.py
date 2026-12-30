"""The frame of a small window: heading, body, and a foot under a line.

Fonts and colours are baked at construction: a modal lives for seconds and
nothing can toggle the theme behind it.
"""

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QVBoxLayout,
    QWidget,
)

from shared.theme import current_tokens, font_css


class DialogFrame(QDialog):
    """Fill `body`; put buttons in `buttons` (the platform orders them)."""

    def __init__(self, parent=None, *, title: str, heading: str | None = None, width: int = 440) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(width)
        tokens = current_tokens()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.body = QVBoxLayout()
        self.body.setContentsMargins(20, 18, 20, 20)
        self.body.setSpacing(14)
        outer.addLayout(self.body, 1)

        self.heading_label = QLabel(title if heading is None else heading, self)
        self.heading_label.setWordWrap(True)
        self.heading_label.setStyleSheet(font_css("heading"))
        self.body.addWidget(self.heading_label)

        line = QFrame(self)
        line.setFixedHeight(1)
        line.setStyleSheet(f"background-color: {tokens.border_subtle};")
        outer.addWidget(line)

        self.foot = QHBoxLayout()
        self.foot.setContentsMargins(20, 12, 20, 12)
        self.foot.setSpacing(8)
        outer.addLayout(self.foot)
        self.foot.addStretch()
        self.buttons = QDialogButtonBox(self)
        self.foot.addWidget(self.buttons)


def field(label: str, control: QWidget | QLayout, hint: str = "") -> QVBoxLayout:
    """A label above its control, with an optional hint under it."""
    column = QVBoxLayout()
    column.setSpacing(5)
    name = QLabel(label)
    name.setStyleSheet("font-weight: bold;")
    column.addWidget(name)
    if isinstance(control, QLayout):
        column.addLayout(control)
    else:
        column.addWidget(control)
        name.setBuddy(control)
    if hint:
        note = QLabel(hint)
        note.setWordWrap(True)
        note.setStyleSheet(f"{font_css('caption')} color: {current_tokens().text_secondary};")
        column.addWidget(note)
    return column
