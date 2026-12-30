"""The panel beside the shop page: our items, status and tracking of one order.

App UI, not part of the page: it only draws what it is given and says what was
pressed (gui/order_desk.py answers). Nothing here reads a site.
"""

import time

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from gui.components.elided_label import ElidedLabel
from gui.theme_manager import set_button_role
from shared.i18n import _, _n
from shared.icons import icon
from shared.theme import StatusChip, current_tokens, font_css, on_theme_changed

PANEL_PX = 340
_STEP_PX = 40
# A click this soon after another order appears was meant for the one before.
_ARM_S = 0.4


def _label(text: str, parent=None, name: str = "") -> QLabel:
    label = QLabel(parent)
    # Everything here can come out of a CSV: never read it as rich text.
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    if name:
        label.setObjectName(name)
    return label


def _button(text: str, role: str, parent=None, name: str = "", tip: str = "") -> QPushButton:
    button = QPushButton(text, parent)
    button.setAutoDefault(False)
    set_button_role(button, role)
    if name:
        button.setObjectName(name)
    if tip:
        button.setToolTip(tip)
        button.setAccessibleName(tip)
    return button


def _rule() -> QFrame:
    line = QFrame()
    line.setObjectName("rule")
    line.setFixedHeight(1)
    return line


class OrderPanel(QFrame):
    """One order, its place in the list, and the buttons under it."""

    previousRequested = Signal()
    nextRequested = Signal()
    checkedNextRequested = Signal()
    untickRequested = Signal()
    courierRequested = Signal(str)  # a tracking number
    shopRequested = Signal()
    foldedChanged = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("orderPanel")
        self._data: dict = {}
        self.folded = False
        self._shown_at = 0.0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 0, 0, 0)
        outer.setSpacing(0)

        self.body = QWidget(self)
        outer.addWidget(self.body, 1)
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        head = QVBoxLayout()
        head.setContentsMargins(14, 12, 14, 10)
        top = QHBoxLayout()
        self.number_label = _label("", name="panelNumber")
        self.copy_number = self._copy_button(_("Copy order number"), lambda: self._copy(self._data.get("number")))
        self.hide_button = _button("›", "ghost", name="panelHide", tip=_("Hide the order"))
        self.hide_button.clicked.connect(lambda: self.set_folded(True))
        self.chip = StatusChip("status_success", "", current_tokens())
        top.addWidget(self.number_label)
        top.addWidget(self.copy_number)
        top.addWidget(self.chip)
        top.addStretch(1)
        top.addWidget(self.hide_button)
        head.addLayout(top)
        self.meta_label = _label("", name="muted")
        self.meta_label.setWordWrap(True)
        head.addWidget(self.meta_label)
        self.shop_button = _button("", "ghost", name="panelShop", tip=_("Which shop is this order from?"))
        self.shop_button.clicked.connect(self.shopRequested)
        head.addWidget(self.shop_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.note_label = _label("", name="panelNote")
        self.note_label.setWordWrap(True)
        head.addWidget(self.note_label)
        body.addLayout(head)
        body.addWidget(_rule())

        self.scroll = QScrollArea(self.body)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body.addWidget(self.scroll, 1)

        counts = QHBoxLayout()
        counts.setContentsMargins(14, 4, 14, 8)
        self.position_label = _label("", name="muted")
        self.checked_label = _label("", name="muted")
        counts.addWidget(self.position_label)
        counts.addStretch(1)
        counts.addWidget(self.checked_label)
        body.addLayout(counts)
        body.addWidget(_rule())

        foot = QHBoxLayout()
        foot.setContentsMargins(14, 10, 14, 10)
        self.previous_button = _button("‹", "secondary", name="panelPrevious", tip=_("Previous order"))
        self.next_button = _button("›", "secondary", name="panelNext", tip=_("Next order"))
        self.check_button = _button("", "primary", name="panelCheck")
        self.previous_button.clicked.connect(self.previousRequested)
        self.next_button.clicked.connect(self.nextRequested)
        self.check_button.clicked.connect(self._on_check)
        for button in (self.previous_button, self.next_button):
            button.setMinimumWidth(_STEP_PX)
        foot.addWidget(self.previous_button)
        foot.addWidget(self.next_button)
        foot.addWidget(self.check_button, 1)
        body.addLayout(foot)

        on_theme_changed(self, self._apply_theme)
        self.set_folded(False)

    def _apply_theme(self, tokens) -> None:
        self.setStyleSheet(
            f"#orderPanel {{ border-left: 1px solid {tokens.border}; }}"
            f"#rule {{ background: {tokens.border_subtle}; }}"
            f"#panelNumber {{ font-family: {tokens.font_family_mono}; {font_css('heading')} }}"
            f"#muted {{ color: {tokens.text_secondary}; }}"
            f"#panelNote {{ color: {tokens.status_warning}; }}"
            f"#heading {{ color: {tokens.text_secondary}; font-weight: 600; }}"
            f"#mono {{ font-family: {tokens.font_family_mono}; font-weight: 700; }}"
            f"#qty {{ font-family: {tokens.font_family_mono}; {font_css('label')} }}"
            f"QPushButton#link {{ color: {tokens.selection_border}; text-decoration: underline;"
            f" font-family: {tokens.font_family_mono}; border: none; padding: 2px 4px; text-align: left; }}"
        )
        if self._data:
            self.show_order(self._data)

    def set_folded(self, folded: bool) -> None:
        """Folded, it takes no room: the window's bar has the button back."""
        self.folded = folded
        self.body.setVisible(not folded)
        self.setFixedWidth(0 if folded else PANEL_PX)
        self.foldedChanged.emit(folded)

    def _copy_button(self, tip: str, slot) -> QPushButton:
        button = _button("", "ghost", name="copy", tip=tip)
        button.setIcon(icon("copy"))
        button.setIconSize(QSize(15, 15))
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def _copy(self, text) -> None:
        if text:
            QGuiApplication.clipboard().setText(str(text))

    def copy_all(self) -> None:
        """SKU, TAB, quantity per line: pastes into two spreadsheet columns."""
        self._copy("\n".join(f"{sku}\t{qty}" for sku, _name, qty in self._data.get("lines", [])))

    def _on_check(self) -> None:
        # Clicks queue while a slow share is read: never tick an order unseen.
        if time.monotonic() - self._shown_at < _ARM_S:
            return
        if self._data.get("checked"):
            self.untickRequested.emit()
        else:
            self.checkedNextRequested.emit()

    def show_order(self, data: dict) -> None:
        """`data` is gui/order_desk.py's payload of one order."""
        before = (self._data.get("number"), self._data.get("checked"))
        if before != (data.get("number"), data.get("checked")):
            self._shown_at = time.monotonic()
        self._data = data
        tokens = current_tokens()
        self.number_label.setText(str(data["number"]))
        # An export's order (Compare) has no session: no state, tick or tracking.
        listed = bool(data.get("listed"))
        for widget in (self.chip, self.check_button, self.checked_label):
            widget.setVisible(not listed)
        ready = data.get("ready")
        self.chip.set_status(
            "status_success" if ready else "status_danger",
            _("Ready") if ready else _("Blocked"),
            tokens,
        )
        self.meta_label.setText(data.get("meta", ""))
        self.meta_label.setVisible(bool(data.get("meta")))
        self.shop_button.setText(data.get("shop", ""))
        self.shop_button.setVisible(bool(data.get("shop")))
        self.shop_button.setEnabled(bool(data.get("several_shops")))
        self.note_label.setText(data.get("note", ""))
        self.note_label.setVisible(bool(data.get("note")))
        self.scroll.setWidget(self._content(data))
        self.position_label.setText(
            _("{shown} of {total}", shown=data["position"], total=data["total"])
        )
        self.checked_label.setText(_("{n} checked", n=data["checked_count"]))
        self.previous_button.setEnabled(data["position"] > 1)
        self.next_button.setEnabled(data["position"] < data["total"])
        checked = bool(data.get("checked"))
        set_button_role(self.check_button, "secondary" if checked else "primary")
        self.check_button.setIcon(icon("check", tokens.text if checked else tokens.on_accent))
        self.check_button.setText(_("Checked. Untick") if checked else _("Checked, next"))

    def _content(self, data: dict) -> QWidget:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(6)

        head = QHBoxLayout()
        units = data.get("units", 0)
        head.addWidget(
            _label(
                _("Items") + " · " + _n("{n} unit", "{n} units", units),
                name="heading",
            )
        )
        head.addStretch(1)
        self.copy_all_button = _button(_("Copy all"), "ghost", name="copyAll")
        self.copy_all_button.clicked.connect(lambda _checked=False: self.copy_all())
        head.addWidget(self.copy_all_button)
        layout.addLayout(head)

        for sku, name, qty in data.get("lines", []):
            row = QHBoxLayout()
            quantity = _label(f"{qty}×", name="qty")
            quantity.setMinimumWidth(36)
            quantity.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(quantity)
            words = QVBoxLayout()
            words.setSpacing(0)
            code = ElidedLabel()
            code.setObjectName("mono")
            code.setText(sku or "—")
            product = ElidedLabel()
            product.setObjectName("muted")
            product.setText(name)
            words.addWidget(code)
            words.addWidget(product)
            row.addLayout(words, 1)
            copy = self._copy_button(_("Copy SKU"), lambda s=sku: self._copy(s))
            copy.setEnabled(bool(sku))
            row.addWidget(copy)
            layout.addLayout(row)
            layout.addWidget(_rule())

        if data.get("listed"):
            layout.addStretch(1)
            return content
        layout.addSpacing(8)
        layout.addWidget(_label(_("Tracking"), name="heading"))
        if not data.get("tracking"):
            layout.addWidget(_label(_("No tracking number yet"), name="muted"))
        for parcel in data.get("tracking", []):
            row = QHBoxLayout()
            courier = _label(parcel["courier"])
            courier.setMinimumWidth(62)
            row.addWidget(courier)
            number = parcel["tracking"]
            if parcel.get("url"):
                link = _button(number, "ghost", name="link", tip=_("Open the courier's tracking page"))
                link.clicked.connect(lambda _c=False, n=number: self.courierRequested.emit(n))
                row.addWidget(link)
            else:
                row.addWidget(_label(number, name="mono"))
                row.addWidget(_label(_("No link"), name="muted"))
            row.addStretch(1)
            row.addWidget(self._copy_button(_("Copy tracking number"), lambda n=number: self._copy(n)))
            layout.addLayout(row)
        layout.addStretch(1)
        return content
