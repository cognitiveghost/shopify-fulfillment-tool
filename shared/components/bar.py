"""The pieces of the 48px bar across the top of both apps.

A bar is: the path (what you are looking at) on the left, one search or scan
field in the middle, the actions on the right. Each app lays its own out from
these.

Canonical source: shopify-fulfillment-tool/shared/.
"""

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from shared.icons import icon
from shared.theme import current_tokens, font_css, on_theme_changed, type_style

BAR_HEIGHT = 48
ITEM_HEIGHT = 32
_PAD = 10
_DOT = 10
_CHEVRON = 14
_GAP = 8


def role_font(base: QFont, role: str, bold: bool = False) -> QFont:
    """`base` at a size of the type scale, for hand-painted rows."""
    font = QFont(base)
    font.setPointSize(type_style(role).size_pt)
    font.setBold(bold)
    return font


def path_font(base: QFont, mono: bool = False) -> QFont:
    """The bold face of the path: a client's name, or a mono session ID."""
    font = QFont(base)
    font.setPointSize(type_style("body").size_pt)
    font.setBold(True)
    if mono:
        family = current_tokens().font_family_mono.split(",")[0].strip().strip("'\"")
        font.setFamilies([family, "monospace"])
        font.setStyleHint(QFont.Monospace)
    return font


def draw_dot(painter: QPainter, colour: str, x: int, centre_y: int) -> None:
    """A client's colour, with a faint ring: a dark colour vanished on dark."""
    ring = QColor(current_tokens().text)
    ring.setAlphaF(0.25)
    painter.setPen(ring)
    painter.setBrush(QColor(colour))
    painter.drawEllipse(QRectF(x + 0.5, centre_y - _DOT / 2 + 0.5, _DOT - 1, _DOT - 1))


def mark_keyboard_focus(widget: QWidget, event) -> None:
    """A ring only for focus reached by keyboard."""
    widget.setProperty("keyboard", event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason))


def path_width(text: str, font: QFont, dot: bool) -> int:
    return (
        2 * _PAD
        + (_DOT + _GAP if dot else 0)
        + QFontMetrics(font).horizontalAdvance(text)
        + _GAP
        + _CHEVRON
    )


def paint_path(widget: QWidget, *, text: str, font: QFont, dot: str | None = None) -> None:
    """One flat path part: dot, text, chevron, a fill under the pointer."""
    theme = current_tokens()
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.Antialiasing)
    rect = widget.rect()
    enabled = widget.isEnabled()
    if enabled and (widget.underMouse() or widget.property("open")):
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.hover))
        painter.drawRoundedRect(rect, 6, 6)
    if widget.hasFocus() and widget.property("keyboard"):
        painter.setPen(QColor(theme.focus_ring))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
    x = _PAD
    centre = rect.center().y() + 1
    if dot:
        draw_dot(painter, dot, x, centre)
        x += _DOT + _GAP
    room = rect.width() - x - _GAP - _CHEVRON - _PAD
    metrics = QFontMetrics(font)
    painter.setFont(font)
    painter.setPen(QColor(theme.text if enabled else theme.text_disabled))
    shown = metrics.elidedText(text, Qt.ElideRight, max(room, 0) + 1)
    painter.drawText(QRect(x, 0, max(room, 0) + 1, rect.height()), Qt.AlignVCenter | Qt.AlignLeft, shown)
    x += min(room, metrics.horizontalAdvance(shown)) + _GAP
    chevron = icon("chevron-down", color=theme.text_secondary if enabled else theme.text_disabled)
    chevron.paint(painter, QRect(x, centre - _CHEVRON // 2, _CHEVRON, _CHEVRON))
    painter.end()


class PathButton(QAbstractButton):
    """A part of the path that opens something. `max_width` elides; without
    it the text is never cut: an elided ID is a wrong ID."""

    def __init__(self, parent=None, *, mono: bool = False, max_width: int | None = None) -> None:
        super().__init__(parent)
        self._mono = mono
        self._max_width = max_width
        self._dot: str | None = None
        self.setAttribute(Qt.WA_Hover)
        self.setFocusPolicy(Qt.TabFocus)
        self.setFixedHeight(ITEM_HEIGHT)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def set_mono(self, mono: bool) -> None:
        self._mono = mono
        self.updateGeometry()
        self.update()

    def setText(self, text: str) -> None:
        super().setText(text)
        self.updateGeometry()
        self.update()

    def set_dot(self, colour: str | None) -> None:
        self._dot = colour
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:
        width = path_width(self.text(), path_font(self.font(), self._mono), bool(self._dot))
        if self._max_width:
            width = min(width, self._max_width)
        return QSize(width, ITEM_HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def focusInEvent(self, event) -> None:
        mark_keyboard_focus(self, event)
        super().focusInEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:
        paint_path(self, text=self.text(), font=path_font(self.font(), self._mono), dot=self._dot)


class Popup(QFrame):
    """A rounded drop-down under a bar item. Gives the focus back on close."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self._focus_back: QWidget | None = None
        self._anchor: QWidget | None = None
        on_theme_changed(self, self._apply_popup_theme)

    def extra_css(self, theme) -> str:
        return ""

    def _apply_popup_theme(self, theme) -> None:
        self.update()
        self.setStyleSheet(
            # The app sheet paints every QWidget `surface`.
            f"{type(self).__name__} QWidget {{ background-color: transparent; }}"
            f"{type(self).__name__} QScrollBar:vertical {{ background: transparent; width: 6px; }}"
            f"{type(self).__name__} QScrollBar::handle:vertical {{ background: {theme.border};"
            f" border-radius: 3px; min-height: 24px; }}"
            f"{type(self).__name__} QPushButton {{ border: none; border-radius: 6px;"
            f" padding: 5px 10px; background-color: transparent; color: {theme.text}; }}"
            f"{type(self).__name__} QPushButton:hover, {type(self).__name__} QPushButton:focus"
            f" {{ background-color: {theme.hover}; }}"
            + self.extra_css(theme)
        )

    def paintEvent(self, _event) -> None:
        # By hand: a translucent window shows no stylesheet background everywhere.
        theme = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QColor(theme.border_subtle))
        painter.setBrush(QColor(theme.surface_overlay))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)

    def open_under(self, anchor: QWidget, size: QSize, *, align_right: bool = False) -> None:
        """Show below `anchor`, kept on the screen it is on."""
        self._focus_back = QApplication.focusWidget()
        self._anchor = anchor
        corner = anchor.rect().bottomRight() if align_right else anchor.rect().bottomLeft()
        at = anchor.mapToGlobal(corner) + QPoint(-size.width() + 1 if align_right else 0, 6)
        screen = QGuiApplication.screenAt(at) or anchor.screen()
        area = screen.availableGeometry()
        at.setX(max(area.left(), min(at.x(), area.right() - size.width() + 1)))
        self.setGeometry(QRect(at, size))
        anchor.setProperty("open", True)
        anchor.update()
        self.show()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        anchor, back = self._anchor, self._focus_back
        self._anchor = self._focus_back = None
        try:
            if anchor is not None:
                anchor.setProperty("open", False)
                anchor.update()
            # Only when nothing else took it: a dialog opened from the popup.
            if back is not None and QApplication.activeModalWidget() is None:
                back.setFocus()
        except RuntimeError:
            pass  # the widget went with its window


def flat_button(name: str, tip: str, parent=None) -> QToolButton:
    """An icon-only action on the bar."""
    button = QToolButton(parent)
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    button.setFixedSize(ITEM_HEIGHT, ITEM_HEIGHT)

    def restyle(theme) -> None:
        button.setIcon(icon(name))
        button.setStyleSheet(
            "QToolButton { background: transparent; border: 1px solid transparent;"
            " border-radius: 6px; padding: 0; }"
            f"QToolButton:hover {{ background-color: {theme.hover}; }}"
            f"QToolButton:focus {{ border: 1px solid {theme.focus_ring}; }}"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
        )

    on_theme_changed(button, restyle)
    return button


class SplitButton(QWidget):
    """A button joined to an arrow. Outlined unless set_primary(True)."""

    def __init__(self, text: str, arrow_tip: str, glyph: str = "plus", parent=None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.main = QPushButton(text, self)
        self.arrow = QPushButton(self)
        self.arrow.setToolTip(arrow_tip)
        self.arrow.setAccessibleName(arrow_tip)
        self.arrow.setFixedWidth(28)
        self.main.setFixedHeight(ITEM_HEIGHT)
        self.arrow.setFixedHeight(ITEM_HEIGHT)
        row.addWidget(self.main)
        row.addWidget(self.arrow)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._glyph = glyph
        self._primary = False
        on_theme_changed(self, self._apply_theme)

    def set_primary(self, primary: bool) -> None:
        if primary != self._primary:
            self._primary = primary
            self._apply_theme(current_tokens())

    def _apply_theme(self, theme) -> None:
        role = "primary" if self._primary else "secondary"
        ink = theme.on_accent if self._primary else theme.text
        for button, name, side in ((self.main, self._glyph, "right"), (self.arrow, "chevron-down", "left")):
            button.setProperty("role", role)
            other = "left" if side == "right" else "right"
            padding = "0 12px" if button is self.main else "0"
            edge = ""
            if button is self.arrow:
                line = theme.border_subtle if self._primary else theme.border
                edge = f" border-left: 1px solid {line};"
            button.setStyleSheet(
                f"QPushButton {{ {font_css('body', bold=True)} padding: {padding};"
                f" border-top-{side}-radius: 0; border-bottom-{side}-radius: 0;"
                f" border-top-{other}-radius: 8px; border-bottom-{other}-radius: 8px;{edge} }}"
            )
            button.style().unpolish(button)
            button.style().polish(button)
            button.setIcon(icon(name, color=ink))


class SearchField(QLineEdit):
    """The middle of the bar: a looking glass, and the key that reaches it."""

    MAX_WIDTH = 400

    def __init__(self, placeholder: str, hint: str, parent=None) -> None:
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setAccessibleName(placeholder)
        self.setFixedHeight(ITEM_HEIGHT)
        self.setMaximumWidth(self.MAX_WIDTH)
        # Never the widget a window starts on, and never reached by accident.
        self.setFocusPolicy(Qt.ClickFocus)
        self._glass = self.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.hint = QLabel(hint, self)
        self.hint.setAttribute(Qt.WA_TransparentForMouseEvents)
        on_theme_changed(self, self._apply_theme)

    def set_hint(self, hint: str) -> None:
        self.hint.setText(hint)
        self._place_hint()

    def _apply_theme(self, theme) -> None:
        self._glass.setIcon(icon("search", color=theme.text_secondary))
        self.setStyleSheet(
            f"QLineEdit {{ background-color: {theme.surface}; color: {theme.text};"
            f" border: 1px solid {theme.border_subtle}; border-radius: 8px; padding: 0 4px; }}"
            f"QLineEdit:focus {{ border: 1px solid {theme.focus_ring}; }}"
            f"QLineEdit:disabled {{ color: {theme.text_disabled}; }}"
        )
        self.hint.setStyleSheet(
            f"background-color: {theme.surface_raised}; color: {theme.text_secondary};"
            f" border: 1px solid {theme.border_subtle}; border-radius: 4px;"
            f" padding: 0 5px; {font_css('caption')}"
        )
        self._place_hint()

    def _place_hint(self) -> None:
        self.hint.adjustSize()
        self.hint.move(self.width() - self.hint.width() - 6, (self.height() - self.hint.height()) // 2)
        self.setTextMargins(0, 0, self.hint.width() + 8, 0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_hint()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.FontChange:
            self._place_hint()
