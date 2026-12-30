"""Ten ready colours and "Other…", for a client's or a group's colour."""

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QColorDialog,
    QHBoxLayout,
    QPushButton,
    QWidget,
)

from shared.i18n import _
from shared.theme import CLIENT_SWATCHES, current_tokens, set_button_role

_SIZE = 30  # a 24px disc and its selection ring


class Swatch(QAbstractButton):
    def __init__(self, color: str, parent=None) -> None:
        super().__init__(parent)
        self.color = color
        self.setCheckable(True)
        self.setFixedSize(_SIZE, _SIZE)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(color)
        self.setToolTip(color)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self.color))
        painter.drawEllipse(QRectF(3, 3, _SIZE - 6, _SIZE - 6))
        tokens = current_tokens()
        if self.isChecked() or self.hasFocus():
            ring = tokens.text if self.isChecked() else tokens.focus_ring
            painter.setPen(QPen(QColor(ring), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QRectF(1, 1, _SIZE - 2, _SIZE - 2))


class ColorSwatches(QWidget):
    """The ten colours in a row. A colour outside them gets a swatch of its own."""

    picked = Signal(str)

    def __init__(self, current: str, parent=None) -> None:
        super().__init__(parent)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(4)
        self.swatches: list[Swatch] = []
        for color in CLIENT_SWATCHES:
            self._add(color)
        self.other_button = QPushButton(_("Other…"), self)
        self.other_button.setAutoDefault(False)
        set_button_role(self.other_button, "ghost")
        self.other_button.clicked.connect(lambda _c=False: self.choose_other())
        self._row.addWidget(self.other_button)
        self._row.addStretch()
        self.current = ""
        self.set_current(current)

    def _add(self, color: str) -> Swatch:
        swatch = Swatch(color, self)
        swatch.clicked.connect(lambda _c=False, s=swatch: self._pick(s.color))
        self._row.insertWidget(len(self.swatches), swatch)
        self.swatches.append(swatch)
        return swatch

    def set_current(self, color: str) -> None:
        self.current = color
        match = next((s for s in self.swatches if s.color.lower() == color.lower()), None)
        if match is None:
            if len(self.swatches) > len(CLIENT_SWATCHES):
                match = self.swatches[-1]
                match.color = color
            else:
                match = self._add(color)
        for swatch in self.swatches:
            swatch.setChecked(swatch is match)
            swatch.update()

    def _pick(self, color: str) -> None:
        self.set_current(color)
        self.picked.emit(color)

    def choose_other(self) -> None:
        color = QColorDialog.getColor(QColor(self.current), self, _("Choose a colour"))
        if color.isValid():
            self._pick(color.name())
