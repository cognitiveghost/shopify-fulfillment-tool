"""The parts of the Client sites window's one bar (gui/site_browser.py).

The site switch, the read-only address, and the message strip under the bar.
"""

from urllib.parse import urlsplit, urlunsplit

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QInputMethodEvent, QTextCharFormat
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from gui.theme_manager import set_button_role
from shared.i18n import _, _n
from shared.icons import glyph_url, icon
from shared.theme import current_tokens, font_css, on_theme_changed

_ICON_PX = 18
_LONGEST_NAME_PX = 220


def icon_button(name: str, tip: str, parent=None) -> QPushButton:
    """A square button that is only a glyph, named for tooltips and readers."""
    button = QPushButton(parent)
    button.setAutoDefault(False)
    set_button_role(button, "ghost")
    button.setObjectName("barIcon")
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    button.setIconSize(QSize(_ICON_PX, _ICON_PX))
    button.setFixedSize(32, 32)

    def restyle(_tokens) -> None:
        button.setIcon(icon(name))
        button.setStyleSheet(
            "QPushButton#barIcon { padding: 0; min-height: 0; }"
            # No dashed box round a greyed-out arrow: the faded glyph says it.
            "QPushButton#barIcon:disabled { background: transparent;"
            " border: 1px solid transparent; }"
        )

    on_theme_changed(button, restyle)
    return button


class _Combo(QComboBox):
    """A wheel rolled over the bar must not open one site after another."""

    def wheelEvent(self, event) -> None:
        event.ignore()


class SiteSwitch(QWidget):
    """One entry per site. A row of segments, or a drop-down when they don't fit."""

    chosen = Signal(str)  # a site's key

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.entries: list[tuple[str, str]] = []  # (key, name)
        self.buttons: dict[str, QPushButton] = {}
        self._current = ""
        self._room = 0
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.segments = QFrame(self)
        self.segments.setObjectName("siteSegments")
        self._row = QHBoxLayout(self.segments)
        self._row.setContentsMargins(2, 2, 2, 2)
        self._row.setSpacing(2)
        layout.addWidget(self.segments)

        self.combo = _Combo(self)
        self.combo.setObjectName("siteCombo")
        self.combo.setAccessibleName(_("Site"))
        self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.combo.activated.connect(lambda i: self.chosen.emit(self.combo.itemData(i)))
        layout.addWidget(self.combo)
        self.combo.hide()

        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        on_theme_changed(self, self._apply_theme)

    def _apply_theme(self, t) -> None:
        self.setStyleSheet(
            f"#siteSegments {{ background: {t.surface_sunken}; border: 1px solid {t.border};"
            f" border-radius: 8px; }}"
            f"#siteSegments QPushButton {{ background: transparent; border: 1px solid transparent;"
            f" border-radius: 6px; padding: 0 12px; min-height: 26px; max-height: 26px;"
            f" color: {t.text_secondary}; }}"
            f"#siteSegments QPushButton:hover {{ color: {t.text}; }}"
            f"#siteSegments QPushButton:checked {{ background: {t.surface};"
            f" border: 1px solid {t.border_subtle}; color: {t.text}; font-weight: bold; }}"
            f"#siteSegments QPushButton:focus {{ border: 1px solid {t.selection_border}; }}"
            # The app's own sheet draws no arrow, which makes a list look like a field.
            f"#siteCombo::down-arrow {{ image: {glyph_url('chevron-down', t.text, 14)}; }}"
            f"#siteCombo::drop-down {{ border: none; width: 24px; }}"
        )

    def set_entries(self, entries: list[tuple[str, str]]) -> None:
        if entries == self.entries:
            return
        self.entries = list(entries)
        for button in self.buttons.values():
            self._row.removeWidget(button)
            button.hide()
            button.deleteLater()
        self.buttons = {}
        self.combo.clear()
        for key, name in entries:
            shown = self.fontMetrics().elidedText(
                name, Qt.TextElideMode.ElideRight, _LONGEST_NAME_PX
            )
            button = QPushButton(shown.replace("&", "&&"), self.segments)
            button.setAutoDefault(False)
            button.setCheckable(True)
            if shown != name:
                button.setToolTip(name)
                button.setAccessibleName(name)
            # Room for the bold text of the chosen one, so it doesn't shift.
            font = QFont(button.font())
            font.setBold(True)
            button.ensurePolished()
            button.setMinimumWidth(button.sizeHint().width() + button.fontMetrics().averageCharWidth())
            button.clicked.connect(lambda _on=False, k=key: self._press(k))
            self._row.addWidget(button)
            button.show()
            self.buttons[key] = button
            self.combo.addItem(name, key)
        self.set_current(self._current)
        self.fit(self._room)

    def _press(self, key: str) -> None:
        self.set_current(key)  # a second press must not leave it unchecked
        self.chosen.emit(key)

    def set_current(self, key: str) -> None:
        """Mark `key`; none of them when it isn't listed (a courier's page is)."""
        self._current = key
        for name, button in self.buttons.items():
            button.setChecked(name == key)
        self.combo.setCurrentIndex(self.combo.findData(key))

    def fit(self, room: int) -> None:
        """The segments, unless they are wider than `room` pixels."""
        self._room = room
        self._row.activate()
        narrow = room > 0 and self.segments.sizeHint().width() > room
        self.segments.setVisible(not narrow)
        self.combo.setVisible(narrow)
        self.combo.setMaximumWidth(room if room > 0 else 16777215)
        self.updateGeometry()


def _shown_url(url: str) -> str:
    """The address as it may be trusted: no user name in front of the host
    (it can spell another site), and look-alike letters as xn--."""
    if "://" not in url:
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    bare = parts._replace(netloc=parts.netloc.rpartition("@")[2])
    return QUrl(urlunsplit(bare)).toString(QUrl.ComponentFormattingOption.EncodeUnicode)


class AddressBox(QFrame):
    """Where the page is. Read only and selectable, the host in bold."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("browserAddress")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 8, 0)
        layout.setSpacing(8)
        self.lock = QLabel(self)
        layout.addWidget(self.lock)
        self.edit = QLineEdit(self)
        self.edit.setReadOnly(True)
        self.edit.setFrame(False)
        self.edit.setAccessibleName(_("Address"))
        layout.addWidget(self.edit, 1)
        self.setFixedHeight(32)
        self.setMinimumWidth(120)
        on_theme_changed(self, self._apply_theme)

    def _apply_theme(self, t) -> None:
        self.setStyleSheet(
            f"#browserAddress {{ background: {t.surface_sunken}; border: 1px solid {t.border};"
            f" border-radius: 8px; }}"
            f"#browserAddress QLineEdit {{ background: transparent; border: none; padding: 0;"
            f" min-height: 0; color: {t.text_secondary};"
            f" font-family: {t.font_family_mono}; }}"
        )
        self.lock.setPixmap(icon("lock", t.text_secondary).pixmap(14, 14))
        self.set_url(self.text())

    def text(self) -> str:
        return self.edit.text()

    def set_url(self, url: str) -> None:
        url = _shown_url(url)
        self.edit.setText(url)
        self.edit.setToolTip(url)
        self.edit.setCursorPosition(0)
        self.lock.setVisible(url.startswith("https://"))
        self._bold_host(url)

    def clear(self) -> None:
        self.set_url("")

    def _bold_host(self, url: str) -> None:
        """QLineEdit has no rich text; an input method's formats are the one
        way in, and it takes them only while writable."""
        try:
            host = urlsplit(url).hostname or ""
        except ValueError:
            host = ""
        # After "://", so a short host can't match inside "https".
        at = url.lower().find(host, url.find("://") + 3) if host else -1
        formats = []
        if at >= 0:
            bold = QTextCharFormat()
            bold.setFontWeight(QFont.Weight.Bold)
            bold.setForeground(QColor(current_tokens().text))
            formats.append(
                QInputMethodEvent.Attribute(
                    QInputMethodEvent.AttributeType.TextFormat,
                    at,
                    len(host),
                    bold,
                )
            )
        self.edit.setReadOnly(False)
        QApplication.sendEvent(self.edit, QInputMethodEvent("", formats))
        self.edit.setReadOnly(True)


class MessageStrip(QFrame):
    """A line under the bar, there only when there is something to say.

    A message is about something that happened; the note is about the page in
    front (a sign-in page). A message covers the note.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("siteStrip")
        self._message = ""
        self._note = ""
        self._note_closed = False
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 4, 8, 4)
        self.label = QLabel(self)
        self.label.setWordWrap(True)
        # A site's own words end up here: never read them as rich text.
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.label, 1)
        self.close_button = icon_button("x", _("Close"), self)
        self.close_button.clicked.connect(lambda _checked=False: self.dismiss())
        layout.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)
        on_theme_changed(self, self._apply_theme)
        self._show()

    def _apply_theme(self, t) -> None:
        self.setStyleSheet(
            f"#siteStrip {{ background: {t.status_info_bg}; }}"
            f"#siteStrip QLabel {{ {font_css('body')} color: {t.status_info};"
            f" background: transparent; }}"
        )
        self.close_button.setIcon(icon("x", t.status_info))

    def text(self) -> str:
        """The message, not the note."""
        return self._message

    def setText(self, text: str) -> None:
        self._message = text
        self._show()

    def clear(self) -> None:
        self.setText("")

    def set_note(self, note: str) -> None:
        if not note:
            self._note_closed = False  # say it again at the next sign-in page
        self._note = note
        self._show()

    def dismiss(self) -> None:
        self._message = ""
        self._note_closed = bool(self._note)
        self._show()

    def shown_text(self) -> str:
        return self._message or ("" if self._note_closed else self._note)

    def _show(self) -> None:
        text = self.shown_text()
        self.label.setText(text)
        self.setVisible(bool(text))


class DownloadStrip(QFrame):
    """The order exports just downloaded, and the button that starts a session
    with them. One file is named in a line; several are a chip each."""

    acted = Signal()
    compared = Signal()
    removed = Signal(str)  # a file's key
    closed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("downloadStrip")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 6, 8, 6)
        layout.setSpacing(10)
        self.glyph = QLabel(self)
        layout.addWidget(self.glyph)
        self._files = QHBoxLayout()
        self._files.setSpacing(10)
        layout.addLayout(self._files)
        layout.addStretch(1)
        self.reason = QLabel(self)
        self.reason.setObjectName("downloadNote")
        layout.addWidget(self.reason)
        self.compare_button = QPushButton(_("Compare"), self)
        self.compare_button.setAutoDefault(False)
        set_button_role(self.compare_button, "secondary")
        self.compare_button.clicked.connect(lambda _c=False: self.compared.emit())
        layout.addWidget(self.compare_button)
        self.button = QPushButton(self)
        self.button.setAutoDefault(False)
        set_button_role(self.button, "primary")
        self.button.clicked.connect(lambda _c=False: self.acted.emit())
        layout.addWidget(self.button)
        self.close_button = icon_button("x", _("Close"), self)
        self.close_button.clicked.connect(lambda _c=False: self.closed.emit())
        layout.addWidget(self.close_button)
        self._shown: list = []
        self.remove_buttons: dict[str, QPushButton] = {}
        self.names: list[str] = []
        on_theme_changed(self, self._apply_theme)
        self.hide()

    def _apply_theme(self, t) -> None:
        self.setStyleSheet(
            f"#downloadStrip {{ background: {t.surface}; border-bottom: 1px solid {t.border}; }}"
            f"#downloadStrip QLabel {{ {font_css('body')} color: {t.text}; background: transparent; }}"
            f"#downloadStrip QLabel#downloadName {{ font-family: {t.font_family_mono};"
            f" font-weight: bold; }}"
            f"#downloadStrip QLabel#downloadNote {{ color: {t.text_secondary}; }}"
            f"#downloadChip {{ background: {t.surface_sunken}; border: 1px solid {t.border_subtle};"
            f" border-radius: 8px; }}"
        )
        self.glyph.setPixmap(icon("download", t.text_secondary).pixmap(16, 16))

    def show_files(self, files: list, action: str, note: str, blocked: bool) -> None:
        """`files` as (key, name, orders); hidden when there are none. `note`
        stands beside the button: why it is off, or what was left out."""
        self.button.setText(action.replace("&", "&&"))
        self.button.setEnabled(not blocked)
        self.button.setToolTip(note)
        self.reason.setText(note)
        self.reason.setVisible(bool(note))
        if files != self._shown:
            self._shown = list(files)
            self._list(files)
        self.setVisible(bool(files))

    def _label(self, text: str, name: str, parent) -> QLabel:
        label = QLabel(text, parent)
        label.setTextFormat(Qt.TextFormat.PlainText)  # a file's name, as it is
        label.setObjectName(name)
        return label

    def _list(self, files: list) -> None:
        while self._files.count():
            widget = self._files.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.remove_buttons = {}
        self.names = [name for _key, name, _orders in files]
        one = len(files) == 1
        for key, name, orders in files:
            box = QFrame(self)
            box.setObjectName("" if one else "downloadChip")
            row = QHBoxLayout(box)
            row.setContentsMargins(0 if one else 10, 0, 0 if one else 2, 0)
            row.setSpacing(8)
            title = self._label(name, "downloadName", box)
            title.ensurePolished()  # measured in the font it is drawn in
            title.setText(
                title.fontMetrics().elidedText(
                    name, Qt.TextElideMode.ElideMiddle, _LONGEST_NAME_PX if one else 130
                )
            )
            title.setToolTip(name)
            row.addWidget(title)
            count = _n("{n} order", "{n} orders", orders) if one else str(orders)
            row.addWidget(self._label(count, "", box))
            if one:
                row.addWidget(self._label(_("saved in Downloads"), "downloadNote", box))
            else:
                button = icon_button("x", _("Leave out {name}", name=name), box)
                button.setFixedSize(26, 26)
                button.clicked.connect(lambda _c=False, k=key: self.removed.emit(k))
                row.addWidget(button)
                self.remove_buttons[key] = button
            self._files.addWidget(box)
            box.show()
