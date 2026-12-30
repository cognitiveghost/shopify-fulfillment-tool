"""The one-row bar across the top of every screen.

Left, the path: the client and its open session, or "All clients" on the
screens that cover them all. Middle, "find an order in any session". Right,
New session, Client sites and the "..." menu. While a run is going it names
the step beside a disabled "Running…". The pieces are shared/components/bar.py.

Design: /command-bar (2026-12-30), numbers 1-3, position 1A.
"""

import enum
from typing import NamedTuple

from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSize,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QKeySequence,
    QPainter,
    QPixmap,
    QStandardItem,
    QStandardItemModel,
)
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gui.theme_manager import font_css, get_theme_manager, set_button_role
from shared.components.bar import (
    BAR_HEIGHT,
    ITEM_HEIGHT,
    PathButton,
    Popup,
    SearchField,
    SplitButton,
    draw_dot,
    flat_button,
    mark_keyboard_focus,
    paint_path,
    path_font,
    path_width,
    role_font,
)
from shared.components.overflow import OverflowMenu, round_menu
from shared.i18n import N_, _
from shared.icons import icon
from shared.theme import on_theme_changed

_CLIENT_WIDTH = 240
_CLIENT_WIDTH_NARROW = 140
_ROW_HEIGHT = 32


class BarState(enum.Enum):
    """What the bar knows about: no client, no session, a session, a run.

    It decides what is enabled and whether the step readout shows. Which
    screen is showing is set_screen's, separately.
    """

    NO_CLIENT = "no_client"
    NO_SESSION = "no_session"
    SESSION = "session"
    RUNNING = "running"


class RecentSession(NamedTuple):
    """One row of the session list, already worded."""

    name: str
    path: str
    when: str = ""
    label: str = ""  # the stage
    tone: str = "neutral"


# What a client list row is, at Qt.UserRole. The payload at Qt.UserRole + 1 is
# the client id of a ROW_CLIENT.
ROW_SECTION = "section"
ROW_CLIENT = "client"
# A client row's ID, for the delegate and the filter. The name is the display text.
ROLE_CLIENT_ID = Qt.UserRole + 2
ROLE_COLOUR = Qt.UserRole + 3

_DOT_PX = 10  # matches StatusDot's default diameter
_PINNED_NAME = N_("Pinned")
_ALL_CLIENTS_NAME = N_("All Clients")

# The ladder, widest trigger first. Qt's own elision has no order and would
# take the session ID first because it is the longest string in the row --
# and an elided ID is a wrong ID.
_LADDER = (
    (900, "search"),  # the field becomes an icon, the quiet text goes
    (800, "client"),  # the client name elides
    (700, "step"),  # the step readout drops its name, keeps the count
    (500, "new_session"),  # New session goes icon-only
)


class _ClientFilter(QSortFilterProxyModel):
    """Clients whose name or ID holds the text; a caption while it still has
    one."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = ""

    def set_text(self, text: str) -> None:
        self.beginFilterChange()
        self._text = text.strip().casefold()
        self.endFilterChange()

    def _client_matches(self, row: int) -> bool:
        index = self.sourceModel().index(row, 0)
        name = (index.data(Qt.DisplayRole) or "").casefold()
        cid = (index.data(ROLE_CLIENT_ID) or "").casefold()
        return self._text in name or self._text in cid

    def filterAcceptsRow(self, row, parent) -> bool:
        if not self._text:
            return True
        model = self.sourceModel()
        kind = model.index(row, 0).data(Qt.UserRole)
        if kind == ROW_CLIENT:
            return self._client_matches(row)
        if kind == ROW_SECTION and model.index(row, 0).data(Qt.DisplayRole):
            nxt = row + 1
            while nxt < model.rowCount() and model.index(nxt, 0).data(Qt.UserRole) == ROW_CLIENT:
                if self._client_matches(nxt):
                    return True
                nxt += 1
            return False
        return False


class _ClientPopup(Popup):
    """The open client list: a filter field, the rows, and the list's actions."""

    WIDTH = 320
    _MAX_HEIGHT = 460
    _MORE_PX = 32  # the "..." at a row's right end

    def __init__(self, combo, bar):
        super().__init__(combo)
        self.combo = combo
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText(_("Filter clients"))
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.proxy = _ClientFilter(self)
        self.proxy.setSourceModel(combo.model())
        self.list_view = QListView(self)
        self.list_view.setModel(self.proxy)
        self.list_view.setItemDelegate(_ClientRowDelegate(combo, self.list_view))
        self.list_view.setUniformItemSizes(True)
        self.list_view.setFrameShape(QFrame.NoFrame)
        self.list_view.setMouseTracking(True)
        self.list_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list_view.entered.connect(self._point)
        layout.addWidget(self.filter_edit)
        layout.addWidget(self.list_view)

        line = QFrame(self)
        line.setObjectName("PopupLine")
        line.setFixedHeight(1)
        layout.addWidget(line)
        foot = QHBoxLayout()
        foot.setSpacing(4)
        self.new_button = QPushButton(_("New client…"), self)
        self.manage_button = QPushButton(_("Manage clients…"), self)
        self.refresh_button = QPushButton(self)
        self.refresh_button.setToolTip(_("Refresh clients"))
        self.refresh_button.setAccessibleName(_("Refresh clients"))
        for button, signal in (
            (self.new_button, bar.createClientRequested),
            (self.manage_button, bar.manageClientsRequested),
            (self.refresh_button, bar.refreshRequested),
        ):
            button.setAutoDefault(False)
            button.clicked.connect(lambda _c=False, s=signal: (self.close(), s.emit()))
        on_theme_changed(self.new_button, lambda _t, b=self.new_button: b.setIcon(icon("plus")))
        on_theme_changed(self.refresh_button, lambda _t, b=self.refresh_button: b.setIcon(icon("refresh-cw")))
        foot.addWidget(self.new_button)
        foot.addWidget(self.manage_button)
        foot.addStretch()
        foot.addWidget(self.refresh_button)
        layout.addLayout(foot)

        self.filter_edit.textChanged.connect(self._on_text)
        self.filter_edit.installEventFilter(self)
        self.list_view.viewport().installEventFilter(self)
        self.list_view.clicked.connect(self.pick)

    def extra_css(self, theme) -> str:
        return (
            f"_ClientPopup QLineEdit {{ background-color: {theme.surface};"
            f" border: 1px solid {theme.border_subtle}; border-radius: 8px; padding: 6px; }}"
            f"_ClientPopup QLineEdit:focus {{ border: 1px solid {theme.focus_ring}; }}"
            f"_ClientPopup QFrame#PopupLine {{ background-color: {theme.border_subtle}; }}"
        )

    def _pickable(self, index) -> bool:
        return index.isValid() and index.data(Qt.UserRole) == ROW_CLIENT

    def _point(self, index) -> None:
        if self._pickable(index):
            self.list_view.setCurrentIndex(index)

    def _first_client(self):
        for r in range(self.proxy.rowCount()):
            index = self.proxy.index(r, 0)
            if self._pickable(index):
                return index
        return QModelIndex()

    def _on_text(self, text: str) -> None:
        self.proxy.set_text(text)
        self.list_view.setCurrentIndex(self._first_client())

    def _step(self, delta: int) -> None:
        r = self.list_view.currentIndex().row()
        r = -1 if r < 0 and delta > 0 else (self.proxy.rowCount() if r < 0 else r)
        r += delta
        while 0 <= r < self.proxy.rowCount():
            index = self.proxy.index(r, 0)
            if self._pickable(index):
                self.list_view.setCurrentIndex(index)
                return
            r += delta

    def eventFilter(self, obj, event) -> bool:
        if obj is self.filter_edit and event.type() == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Down, Qt.Key_Up):
                self._step(1 if key == Qt.Key_Down else -1)
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                index = self.list_view.currentIndex()
                if not self._pickable(index):
                    index = self._first_client()
                if index.isValid():
                    self.pick(index)
                return True
            if key == Qt.Key_Escape:
                self.close()
                return True
        if (
            obj is self.list_view.viewport()
            and event.type() == QEvent.MouseButtonRelease
            and event.button() == Qt.LeftButton
        ):
            point = event.position().toPoint()
            index = self.list_view.indexAt(point)
            if self._pickable(index) and point.x() >= self.list_view.visualRect(index).right() - self._MORE_PX:
                self.list_view.customContextMenuRequested.emit(point)
                return True
        return super().eventFilter(obj, event)

    def pick(self, index) -> None:
        if not self._pickable(index):
            return
        row = self.proxy.mapToSource(index).row()
        self.close()
        self.combo.setCurrentIndex(row)
        self.combo.activated.emit(row)

    def fit(self) -> None:
        """As tall as its rows, up to the limit."""
        rows = max(self.proxy.rowCount(), 1)
        height = min(rows * _ROW_HEIGHT + 104, self._MAX_HEIGHT)
        self.resize(self.WIDTH, height)

    def open_under_bar(self) -> None:
        combo = self.combo
        self.filter_edit.clear()
        self.fit()
        current = self.proxy.mapFromSource(combo.model().index(combo.currentIndex(), 0))
        self.list_view.setCurrentIndex(current if current.isValid() else QModelIndex())
        self.open_under(combo, self.size())
        self.filter_edit.setFocus()


class _ClientCombo(QComboBox):
    """The client part of the path: a picker the wheel and the arrow keys
    cannot misfire.

    QComboBox emits activated() for a wheel notch and for Up/Down on a closed
    box, not only for a pick from the popup. So an idle scroll over the bar
    switched client, which reloads the config and clears the undo history.
    Disabling the rows does not help: QComboBox navigation only tests
    Qt.ItemIsEnabled.
    """

    popup = None

    def __init__(self, bar):
        super().__init__(bar)
        self.bar = bar
        self.all_clients = False  # the screen covers every client
        self.max_width = _CLIENT_WIDTH
        self.setAttribute(Qt.WA_Hover)
        self.setFixedHeight(ITEM_HEIGHT)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.currentIndexChanged.connect(lambda _i: self.refit())

    def shown_text(self) -> str:
        if self.all_clients:
            return _("All clients")
        return self.currentText() or self.placeholderText()

    def _colour(self) -> str | None:
        return None if self.all_clients else self.currentData(ROLE_COLOUR)

    def refit(self) -> None:
        width = path_width(self.shown_text(), path_font(self.font()), bool(self._colour()))
        self.setFixedWidth(min(width, self.max_width))
        self.update()

    def focusInEvent(self, event) -> None:
        mark_keyboard_focus(self, event)
        super().focusInEvent(event)

    def paintEvent(self, _event) -> None:
        paint_path(self, text=self.shown_text(), font=path_font(self.font()), dot=self._colour())

    def showPopup(self) -> None:
        if self.popup is None:
            self.popup = _ClientPopup(self, self.bar)
            self.bar._wire_context_menu(self.popup.list_view)
        self.popup.open_under_bar()

    def hidePopup(self) -> None:
        if self.popup is not None and self.popup.isVisible():
            self.popup.close()
        super().hidePopup()

    def wheelEvent(self, event) -> None:
        event.ignore()  # a client switch is never a scroll gesture

    def keyPressEvent(self, event) -> None:
        # "All clients" hides which client is chosen: no key may change it unseen.
        if self.all_clients:
            if event.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                self.showPopup()
            else:
                event.ignore()
            return
        if event.key() in (Qt.Key_Up, Qt.Key_Down) and not self.view().isVisible():
            self._step(-1 if event.key() == Qt.Key_Up else 1)
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.showPopup()
            return
        super().keyPressEvent(event)

    def _step(self, delta: int) -> None:
        """Move to the next client row. setCurrentIndex, never activated()."""
        model = self.model()
        i = self.currentIndex() + delta
        while 0 <= i < model.rowCount():
            if model.item(i).data(Qt.UserRole) == ROW_CLIENT:
                self.setCurrentIndex(i)
                return
            i += delta


def _text(painter, rect: QRect, text: str, colour: str, font: QFont, align=Qt.AlignLeft) -> int:
    """Draw `text` on one line, elided to `rect`. The width it took."""
    metrics = QFontMetrics(font)
    shown = metrics.elidedText(text, Qt.ElideRight, max(rect.width(), 0))
    painter.setFont(font)
    painter.setPen(QColor(colour))
    painter.drawText(rect, int(Qt.AlignVCenter | align), shown)
    return metrics.horizontalAdvance(shown)


def _fill(painter, rect: QRect, colour: str) -> None:
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(colour))
    painter.drawRoundedRect(rect, 6, 6)


def _row_fill(theme) -> str:
    """The pointed row: a tint that shows on the drop-down's own surface."""
    colour = QColor(theme.text)
    return f"#17{colour.red():02x}{colour.green():02x}{colour.blue():02x}"


class _ClientRowDelegate(QStyledItemDelegate):
    """A group caption, or a client: dot, name, ID at the right, a tick on the
    one that is open and "..." on the pointed one."""

    def __init__(self, combo, parent=None):
        super().__init__(parent)
        self.combo = combo

    def sizeHint(self, option, index) -> QSize:
        return QSize(100, _ROW_HEIGHT)

    def paint(self, painter, option, index):
        theme = get_theme_manager().get_current_theme()
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        font = QFont(option.font)
        small = role_font(option.font, "caption")
        if index.data(Qt.UserRole) == ROW_SECTION:
            small.setBold(True)
            _text(painter, rect.adjusted(8, 0, -8, 0), index.data(Qt.DisplayRole) or "",
                  theme.text_secondary, small)
            painter.restore()
            return
        if option.state & QStyle.State_Selected:
            _fill(painter, rect, _row_fill(theme))
        source = index.model().mapToSource(index) if isinstance(index.model(), QSortFilterProxyModel) else index
        current = source.row() == self.combo.currentIndex()
        colour = index.data(ROLE_COLOUR)
        if colour:
            draw_dot(painter, colour, rect.left() + 10, rect.center().y() + 1)
        name = index.data(Qt.DisplayRole) or ""
        cid = index.data(ROLE_CLIENT_ID) or ""
        end = rect.right() - 32
        id_width = QFontMetrics(small).horizontalAdvance(cid) if cid != name else 0
        if id_width:
            _text(painter, QRect(end - id_width - 2, rect.top(), id_width + 2, rect.height()), cid,
                  theme.text_secondary, small, Qt.AlignRight)
        font.setBold(current)
        _text(painter, QRect(rect.left() + 28, rect.top(), end - id_width - rect.left() - 38, rect.height()),
              name, theme.text, font)
        mark = "ellipsis" if option.state & QStyle.State_MouseOver else ("check" if current else "")
        if mark:
            icon(mark, color=theme.text_secondary).paint(
                painter, QRect(rect.right() - 24, rect.center().y() - 7, 16, 16)
            )
        painter.restore()


class _SessionDelegate(QStyledItemDelegate):
    """A session: its ID, when it was started, and its stage."""

    def __init__(self, current, parent=None):
        super().__init__(parent)
        self._current = current  # () -> the open session's name

    def sizeHint(self, option, index) -> QSize:
        return QSize(100, _ROW_HEIGHT + 4)

    def paint(self, painter, option, index):
        theme = get_theme_manager().get_current_theme()
        session = RecentSession(*index.data(Qt.UserRole))
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if option.state & (QStyle.State_Selected | QStyle.State_MouseOver):
            _fill(painter, rect, _row_fill(theme))
        current = session.name == self._current()
        mono = path_font(option.font, mono=True)
        mono.setBold(current)
        small = role_font(option.font, "caption")
        x = rect.left() + 10
        x += _text(painter, QRect(x, rect.top(), 180, rect.height()), session.name, theme.text, mono) + 10
        right = rect.right() - 30
        if session.label:
            bold = QFont(small)
            bold.setBold(True)
            width = QFontMetrics(bold).horizontalAdvance(session.label) + 20
            pill = QRect(right - width, rect.center().y() - 10, width, 22)
            if session.tone == "neutral":
                painter.setPen(QColor(theme.border_subtle))
                painter.setBrush(QColor(theme.surface_raised))
                ink = theme.text_secondary
            else:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(getattr(theme, f"status_{session.tone}_bg")))
                ink = getattr(theme, f"status_{session.tone}")
            painter.drawRoundedRect(QRectF(pill), 11, 11)
            _text(painter, pill, session.label, ink, bold, Qt.AlignHCenter)
            right = pill.left() - 8
        _text(painter, QRect(x, rect.top(), right - x, rect.height()), session.when,
              theme.text_secondary, small)
        if current:
            icon("check", color=theme.text_secondary).paint(
                painter, QRect(rect.right() - 22, rect.center().y() - 7, 16, 16)
            )
        painter.restore()


class _SessionPopup(Popup):
    """The client's newest sessions, and the ways to the rest."""

    WIDTH = 390

    def __init__(self, bar):
        super().__init__(bar)
        self.bar = bar
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 10, 8, 8)
        layout.setSpacing(6)
        self.caption = QLabel(self)
        self.caption.setObjectName("PopupCaption")
        layout.addWidget(self.caption)
        self.empty = QLabel(_("No sessions yet"), self)
        self.empty.setObjectName("PopupCaption")
        layout.addWidget(self.empty)
        self.list = QListWidget(self)
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setMouseTracking(True)
        self.list.setItemDelegate(_SessionDelegate(bar.open_session_name, self.list))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(self._choose)
        self.list.installEventFilter(self)
        layout.addWidget(self.list)
        line = QFrame(self)
        line.setObjectName("PopupLine")
        line.setFixedHeight(1)
        layout.addWidget(line)
        foot = QHBoxLayout()
        self.browse_button = QPushButton(_("Browse all sessions") + "   Ctrl+3", self)
        self.folder_button = QPushButton(_("Open folder"), self)
        for button, signal in (
            (self.browse_button, bar.browseAllRequested),
            (self.folder_button, bar.openFolderRequested),
        ):
            button.setAutoDefault(False)
            button.clicked.connect(lambda _c=False, s=signal: (self.close(), s.emit()))
        on_theme_changed(self.folder_button, lambda _t, b=self.folder_button: b.setIcon(icon("folder")))
        foot.addWidget(self.browse_button)
        foot.addStretch()
        foot.addWidget(self.folder_button)
        layout.addLayout(foot)

    def extra_css(self, theme) -> str:
        return (
            f"_SessionPopup QLabel#PopupCaption {{ color: {theme.text_secondary};"
            f" {font_css('caption', bold=True)} padding: 0 8px; }}"
            f"_SessionPopup QFrame#PopupLine {{ background-color: {theme.border_subtle}; }}"
        )

    def fill(self, client: str, sessions: list, has_session: bool) -> None:
        item = self.list.currentItem()
        keep = item.data(Qt.UserRole)[1] if item else None
        self.caption.setText(_("{client}, recent sessions", client=client))
        self.list.clear()
        for session in sessions:
            row = QListWidgetItem()
            row.setData(Qt.UserRole, list(session))
            row.setData(Qt.AccessibleTextRole, f"{session.name} {session.when} {session.label}")
            self.list.addItem(row)
            if session.path == keep:
                self.list.setCurrentItem(row)
        if self.list.currentRow() < 0 and sessions:
            self.list.setCurrentRow(0)
        self.empty.setVisible(not sessions)
        self.list.setVisible(bool(sessions))
        self.list.setFixedHeight(len(sessions) * (_ROW_HEIGHT + 4) + 2)
        self.folder_button.setEnabled(has_session)
        self.adjustSize()
        self.resize(self.WIDTH, self.sizeHint().height())

    def _choose(self, item) -> None:
        path = item.data(Qt.UserRole)[1]
        self.close()
        self.bar.sessionChosen.emit(path)

    def eventFilter(self, obj, event) -> bool:
        if (
            obj is self.list
            and event.type() == QEvent.KeyPress
            and event.key() in (Qt.Key_Return, Qt.Key_Enter)
            and self.list.currentItem()
        ):
            self._choose(self.list.currentItem())
            return True
        return super().eventFilter(obj, event)


class _SessionButton(PathButton):
    """The session part of the path. showMenu() opens the list, whoever asks."""

    def __init__(self, bar):
        super().__init__(bar, mono=False)
        self.bar = bar
        self.clicked.connect(lambda: self.showMenu())

    def showMenu(self) -> None:
        self.bar.open_sessions()


class CommandBar(QWidget):
    """Emits selections and the action; owns no application state."""

    clientChanged = Signal(str)
    clientPicked = Signal(str)  # chosen in the list, the same one included
    clientMenuRequested = Signal(str, QPoint)
    createClientRequested = Signal()
    manageClientsRequested = Signal()
    refreshRequested = Signal()
    newSessionRequested = Signal()
    newSessionForRequested = Signal(str)  # from a screen that covers every client
    testSessionRequested = Signal()
    sessionChosen = Signal(str)
    sessionsWanted = Signal()  # the list is opening: read it again
    browseAllRequested = Signal()
    openFolderRequested = Signal()
    findOrderRequested = Signal()
    clientSitesRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        # A QWidget subclass paints no QSS background without this.
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._apply_theme()
        # A widget sheet outranks the app's, so baking the colours in once
        # would leave a light bar over dark pages after a theme toggle.
        get_theme_manager().theme_changed.connect(self._apply_theme)

        self._repopulating = False
        self._client_loading = False
        self._restore_client = ""
        self._announced = ""  # the last client clientChanged carried
        self._all_clients = False
        self._quiet_session = False
        self._show_meta = False
        self._analysed_text = ""
        self._stock_text = ""
        self._recent: list[RecentSession] = []
        self._session_text = ""
        self._test: str | None = None
        self._state = BarState.NO_CLIENT
        self._connected = True
        self._search_open = False
        self._step = (0, 0, "")
        self._session_popup = None
        self.client_pick_menu = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(4)
        # The ladder shrinks this bar below its content's natural width when
        # the window narrows. SetDefaultConstraint would instead push that
        # width onto the widget as a hard minimum, so resize() below it (and
        # therefore the ladder's own resizeEvent) would never fire.
        layout.setSizeConstraint(QLayout.SetNoConstraint)

        self.client_selector = _ClientCombo(self)
        self.client_selector.setModel(QStandardItemModel(self.client_selector))
        self.client_selector.setPlaceholderText(_("Choose a client"))
        self.client_selector.currentIndexChanged.connect(self._on_client_changed)
        self.client_selector.activated.connect(self._on_row_activated)
        layout.addWidget(self.client_selector)

        self.setFixedHeight(BAR_HEIGHT)

        self.path_separator = QLabel("/", self)
        layout.addWidget(self.path_separator)
        self.session_button = _SessionButton(self)
        layout.addWidget(self.session_button)

        # Shown while a client's settings load; see set_client_loading.
        self.loading_label = QLabel("", self)
        self.loading_label.hide()
        layout.addWidget(self.loading_label)

        # Results only: "analysed 14:06 · stock file 19 h old".
        self.meta_label = QLabel("", self)
        self.meta_label.hide()
        layout.addWidget(self.meta_label)

        # A test session is no session: its own badge.
        self.test_badge = QLabel(_("Test"), self)
        self.test_badge.hide()
        layout.addWidget(self.test_badge)
        self.test_name = QLabel("", self)
        self.test_name.hide()
        layout.addWidget(self.test_name)

        layout.addStretch(1)
        # Any client's sessions, so it needs no client chosen.
        keys = QKeySequence("Ctrl+K").toString(QKeySequence.NativeText).replace("+", " ")
        self.search_keys = keys
        self.search = SearchField(_("Find an order in any session"), keys, self)
        layout.addWidget(self.search, 4)
        layout.addStretch(1)

        # While a run is going: "Step 2 of 4", the step's name, and a button
        # that only says so. Cancel is on the Setup page.
        self.step_count_label = QLabel("", self)
        self.step_count_label.hide()
        layout.addWidget(self.step_count_label)
        self.step_name_label = QLabel("", self)
        self.step_name_label.hide()
        layout.addWidget(self.step_name_label)
        self.running_button = QPushButton(_("Running…"), self)
        set_button_role(self.running_button, "primary")
        self.running_button.setEnabled(False)
        self.running_button.hide()
        layout.addWidget(self.running_button)

        # The search on a narrow bar.
        self.find_button = flat_button("search", _("Find an order"), self)
        self.find_button.clicked.connect(self.findOrderRequested.emit)
        layout.addWidget(self.find_button)

        self.new_split = SplitButton(_("New session"), _("Other ways to start"), parent=self)
        self.new_session_button = self.new_split.main
        self.new_menu_button = self.new_split.arrow
        self.new_session_button.clicked.connect(self._on_new_session)
        self.new_menu = round_menu(QMenu(self))
        self.new_menu.setMinimumWidth(290)
        self.new_action = self.new_menu.addAction(_("New session"))
        self.new_action.triggered.connect(self._on_new_session)
        self.test_action = self.new_menu.addAction(_("Test session"))
        self.test_action.triggered.connect(self.testSessionRequested.emit)
        self.new_menu_button.clicked.connect(self._open_new_menu)
        layout.addSpacing(4)
        layout.addWidget(self.new_split)

        self.sites_button = flat_button("globe", _("Client sites"), self)
        self.sites_button.clicked.connect(self.clientSitesRequested.emit)
        layout.addWidget(self.sites_button)

        self.overflow = OverflowMenu(self)
        self.overflow_button = flat_button("ellipsis", _("More"), self)
        self.overflow_button.setPopupMode(QToolButton.InstantPopup)
        self.overflow_button.setMenu(self.overflow)
        layout.addWidget(self.overflow_button)

        self.search.installEventFilter(self)
        self.search.textEdited.connect(lambda _t: self.findOrderRequested.emit())

        on_theme_changed(self.meta_label, self._style_labels)
        self._refresh()

    def _apply_theme(self) -> None:
        theme = get_theme_manager().get_current_theme()
        # Type-scoped, not bare: a selector-less sheet is wrapped into `* {}`
        # and a parent's sheet outranks the app's, so `background-color` here
        # would repaint every child -- flattening the button roles the app
        # stylesheet sets. Same reason for the scoping in the other containers.
        self.setStyleSheet(
            f"CommandBar {{ background-color: {theme.surface_sunken};"
            f" border-bottom: 1px solid {theme.border_subtle}; }}"
        )

    def _style_labels(self, theme=None) -> None:
        """The quiet text, the step readout and the badge.

        Their own sheets rather than the app's: a widget sheet has to be
        re-applied on a theme change.
        """
        theme = theme or get_theme_manager().get_current_theme()
        clear = "background: transparent;"
        quiet = f"{font_css('caption')} color: {theme.text_secondary}; {clear}"
        self.path_separator.setStyleSheet(f"color: {theme.text_disabled}; {clear}")
        self.meta_label.setStyleSheet(f"{quiet} padding-left: 8px;")
        self.loading_label.setStyleSheet(f"{quiet} padding-left: 8px;")
        self.step_count_label.setStyleSheet(f"{quiet} font-family: {theme.font_family_mono};")
        self.step_name_label.setStyleSheet(f"{font_css('caption', bold=True)} {clear}")
        self.test_name.setStyleSheet(quiet)
        self.test_badge.setStyleSheet(
            f"QLabel {{ {font_css('caption', bold=True)} color: {theme.status_warning};"
            f" background-color: {theme.status_warning_bg};"
            f" border-radius: {theme.radius_md}px; padding: 2px 8px; margin-left: 8px; }}"
        )

    # --- which screen -----------------------------------------------------

    def set_screen(
        self, *, all_clients: bool = False, quiet_session: bool = False,
        primary: bool = False, meta: bool = False,
    ) -> None:
        """Which screen is showing.

        all_clients: it covers every client, so the path says so and has no
        session. quiet_session: its page head names the session. primary: it
        has no filled button of its own. meta: the analysis age (Results).
        """
        self._all_clients = bool(all_clients)
        self._quiet_session = bool(quiet_session)
        self._show_meta = bool(meta)
        self.client_selector.all_clients = self._all_clients
        self.new_split.set_primary(primary)
        self._refresh()

    def set_test(self, name: str | None) -> None:
        """The Test badge and the orders file's name; None outside a test."""
        self._test = name
        self.test_name.setText(name or "")
        self._refresh()

    def set_search_open(self, is_open: bool) -> None:
        """A narrow bar makes room for the field while the search is open."""
        self._search_open = bool(is_open)
        self.search.set_hint("Esc" if is_open else self.search_keys)
        self._refresh()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.search:
            kind = event.type()
            if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self.findOrderRequested.emit()
            elif kind == QEvent.FocusIn and event.reason() not in (
                Qt.ActiveWindowFocusReason,
                Qt.PopupFocusReason,
            ):
                # After the event: opening moves focus and adds filters of its own.
                QTimer.singleShot(0, self, self._search_focused)
        return super().eventFilter(obj, event)

    def _search_focused(self) -> None:
        if self.search.hasFocus():
            self.findOrderRequested.emit()

    def _refresh_meta(self) -> None:
        """`analysed 14:06 · stock file 19 h old`."""
        parts = [t for t in (self._analysed_text, self._stock_text) if t]
        self.meta_label.setText(" · ".join(t[0].lower() + t[1:] for t in parts))
        has_session = self._state in (BarState.SESSION, BarState.RUNNING)
        self.meta_label.setVisible(
            self._show_meta and has_session and bool(parts) and self.width() >= _LADDER[0][0]
        )

    # --- clients ------------------------------------------------------------

    def set_clients(self, names: list[str]) -> None:
        """The flat case: no pins, no groups, just a list."""
        self.set_clients_from(
            {
                "special_groups": {},
                "custom_groups": [],
                "all_clients": list(names),
                "pinned_client_ids": set(),
                "group_members": {},
                "card_data": {},
            }
        )

    def set_clients_from(self, data: dict) -> None:
        """Rebuild the list from ClientDirectory.gather()'s dict.

        Pinned, then each non-empty group, then everyone not yet listed. A
        client is listed once: under Pinned if pinned, else under the first
        group that holds it, else under All Clients.
        """
        # _restore_client, not current_client(): refresh() is async, so a
        # set_current_client() for a client the model does not hold yet must
        # still win when its row finally arrives.
        keep = self._restore_client
        self._repopulating = True
        try:
            model = self.client_selector.model()
            model.clear()
            special = data.get("special_groups", {})
            listed: set[str] = set()

            pinned = [c for c in data["all_clients"] if c in data["pinned_client_ids"]]
            if pinned:
                self._add_section(_(special.get("pinned", {}).get("name", _PINNED_NAME)))
                for client_id in pinned:
                    self._add_client(client_id, data)
                listed.update(pinned)

            for group in data.get("custom_groups", []):
                members = [
                    c
                    for c in data["group_members"].get(group.get("id"), [])
                    if c in data["all_clients"] and c not in listed
                ]
                if not members:
                    continue
                self._add_section(group["name"] if "name" in group else _("Unknown"))
                for client_id in members:
                    self._add_client(client_id, data)
                listed.update(members)

            rest = [c for c in data["all_clients"] if c not in listed]
            if rest:
                self._add_section(_(special.get("all", {}).get("name", _ALL_CLIENTS_NAME)))
                for client_id in rest:
                    self._add_client(client_id, data)

            # The first appendRow drags currentIndex to row 0, which is always
            # a section caption -- the bar would show "All Clients" as though
            # the user had chosen it.
            self.client_selector.setCurrentIndex(-1)
        finally:
            self._repopulating = False

        if keep:
            self.set_current_client(keep)
        if self._popup_is_open():
            self.client_selector.popup.fit()
        self._refresh()

    def _add_section(self, title: str) -> None:
        item = QStandardItem(title)
        item.setData(ROW_SECTION, Qt.UserRole)
        item.setFlags(Qt.NoItemFlags)  # a caption, never a choice
        self.client_selector.model().appendRow(item)

    def _add_client(self, client_id: str, data: dict) -> None:
        card = data["card_data"].get(client_id, {})
        settings = card.get("ui_settings", {})
        name = (card.get("client_name") or "").strip() or client_id
        item = QStandardItem(name)
        item.setData(ROW_CLIENT, Qt.UserRole)
        item.setData(client_id, Qt.UserRole + 1)
        item.setData(client_id, ROLE_CLIENT_ID)
        # The hex is the client's own custom_color, read from disk -- user
        # data, not a literal, so style_lint has nothing to object to.
        colour = settings.get("custom_color")
        if colour:
            item.setIcon(self._dot(colour))
            item.setData(colour, ROLE_COLOUR)
        self.client_selector.model().appendRow(item)

    @staticmethod
    def _dot(colour: str) -> QIcon:
        pixmap = QPixmap(_DOT_PX, _DOT_PX)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(colour))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(0, 0, _DOT_PX, _DOT_PX)
        painter.end()
        return QIcon(pixmap)

    def _popup_is_open(self) -> bool:
        popup = self.client_selector.popup
        return popup is not None and popup.isVisible()

    def _client_items(self) -> list:
        model = self.client_selector.model()
        items = [model.item(i) for i in range(model.rowCount())]
        return [i for i in items if i.data(Qt.UserRole) == ROW_CLIENT]

    def client_colour(self, client_id: str) -> str | None:
        for item in self._client_items():
            if item.data(Qt.UserRole + 1) == client_id:
                return item.data(ROLE_COLOUR)
        return None

    def _row_kind(self, index: int) -> str | None:
        item = self.client_selector.model().item(index)
        return None if item is None else item.data(Qt.UserRole)

    def _on_client_changed(self, _index: int) -> None:
        # Repopulating fires currentTextChanged per removal/insert; a consumer
        # reloading a client per signal would thrash the network file server.
        # A caption landing in the box is not a change either.
        # The id comes from the row's payload, never from the display text.
        if self._repopulating:
            return
        client_id = self.current_client()
        if not client_id:
            return
        self._restore_client = client_id
        # Putting the box back on the client it already showed -- after a
        # refresh rebuilt the rows -- is not a change. The window resets the
        # open session on every clientChanged.
        if client_id == self._announced:
            return
        self._announced = client_id
        self.clientChanged.emit(client_id)

    def revert_to(self, client_id: str | None) -> None:
        """Put the picker back on the client the window stayed with, announcing nothing."""
        self._announced = client_id or ""
        self.set_current_client(client_id or "")

    def forget_announced(self) -> None:
        """The announced client did not load: the next refresh announces it
        again, which is the retry."""
        self._announced = ""

    def _on_row_activated(self, index: int) -> None:
        """activated() is user-initiated only: _ClientCombo keeps the wheel
        and the arrow keys from reaching it."""
        if self._row_kind(index) != ROW_CLIENT:
            return
        client_id = self.client_selector.model().item(index).data(Qt.UserRole + 1)
        # Unsaved work kept the old client: nothing was picked.
        if self.current_client() == client_id:
            self.clientPicked.emit(client_id)

    def _wire_context_menu(self, view) -> None:
        view.setContextMenuPolicy(Qt.CustomContextMenu)
        view.customContextMenuRequested.connect(
            lambda pos, v=view: self._on_row_context_menu(pos, v)
        )

    def _on_row_context_menu(self, position: QPoint, view) -> None:
        index = view.indexAt(position)
        if not index.isValid():
            return
        row = (
            view.model().mapToSource(index).row()
            if isinstance(view.model(), QSortFilterProxyModel)
            else index.row()
        )
        item = self.client_selector.model().item(row)
        if item.data(Qt.UserRole) != ROW_CLIENT:
            return
        self.clientMenuRequested.emit(
            item.data(Qt.UserRole + 1), view.viewport().mapToGlobal(position)
        )

    def current_client(self) -> str:
        """The selected client id, or "" when the box is on a non-client row."""
        index = self.client_selector.currentIndex()
        if self._row_kind(index) != ROW_CLIENT:
            return ""
        return self.client_selector.model().item(index).data(Qt.UserRole + 1)

    def is_loading(self) -> bool:
        return self._client_loading

    def set_client_loading(self, loading: bool, name: str = "") -> None:
        """While a client's settings load: no session can be started or opened."""
        self._client_loading = loading
        # A very long client name widened the window past the screen.
        short = name if len(name) <= 40 else name[:39] + "…"
        self.loading_label.setText(_("Loading {name}…", name=short) if loading else "")
        self._refresh()

    def set_current_client(self, client_id: str) -> None:
        """Select the first row for this client. Unknown ids are ignored."""
        if not client_id:
            self._restore_client = ""
            self._announced = ""
            self.client_selector.setCurrentIndex(-1)
            return
        # Recorded before the search: an id the model does not hold yet is
        # honoured by the next set_clients_from(), not silently dropped.
        self._restore_client = client_id
        model = self.client_selector.model()
        for i in range(model.rowCount()):
            item = model.item(i)
            if (
                item.data(Qt.UserRole) == ROW_CLIENT
                and item.data(Qt.UserRole + 1) == client_id
            ):
                self.client_selector.setCurrentIndex(i)
                return

    # --- sessions -----------------------------------------------------------

    def set_recent_sessions(self, items: list) -> None:
        """Fill the session list: RecentSession rows (or their fields), newest
        first -- the caller caps the list, because how many sessions are
        "recent" is the screen's decision, not the bar's."""
        self._recent = [RecentSession(*item) for item in items]
        if self._session_popup is not None and self._session_popup.isVisible():
            self._fill_sessions()

    def recent_sessions(self) -> list:
        return list(self._recent)

    def open_session_name(self) -> str:
        return self._session_text if self._state in (BarState.SESSION, BarState.RUNNING) else ""

    def _fill_sessions(self) -> None:
        self._session_popup.fill(
            self.client_selector.currentText(), self._recent, bool(self.open_session_name())
        )

    def open_sessions(self) -> None:
        """The session list, under the session part of the path."""
        if not self.session_button.isEnabled() or self._all_clients:
            return
        if self._session_popup is None:
            self._session_popup = _SessionPopup(self)
        self._fill_sessions()
        anchor = self.session_button if self.session_button.isVisible() else self.client_selector
        self._session_popup.open_under(anchor, self._session_popup.size())
        self._session_popup.list.setFocus()
        self.sessionsWanted.emit()

    def set_session_text(self, text: str) -> None:
        self._session_text = text
        self._refresh()

    def set_status(self, role: str, text: str) -> None:
        """When the open session was analysed. `role` is kept for the callers
        that pass one; the text is drawn in one quiet colour."""
        self._analysed_text = text
        self._refresh_meta()

    def set_stock_age(self, text: str) -> None:
        self._stock_text = text
        self._refresh_meta()

    # --- new session --------------------------------------------------------

    def _on_new_session(self) -> None:
        if not self._all_clients:
            self.newSessionRequested.emit()
            return
        # A session belongs to a client: ask which.
        menu = self.client_pick_menu = round_menu(QMenu(self))
        menu.setMinimumWidth(240)
        menu.addAction(_("New session for")).setEnabled(False)
        for item in sorted(self._client_items(), key=lambda i: i.text().casefold()):
            action = menu.addAction(item.icon(), item.text())
            cid = item.data(Qt.UserRole + 1)
            action.triggered.connect(lambda _c=False, c=cid: self.newSessionForRequested.emit(c))
        menu.setAttribute(Qt.WA_DeleteOnClose, False)
        self._pop_under(menu, self.new_split)

    def _open_new_menu(self) -> None:
        client = "" if self._all_clients else self.client_selector.currentText()
        self.new_action.setText(_("New session") + (f"\t{client}" if client else ""))
        self.new_action.setIcon(icon("plus"))
        self.test_action.setText(_("Test session") + "\t" + _("stays on this PC"))
        self.test_action.setIcon(icon("flask-conical"))
        self._pop_under(self.new_menu, self.new_split)

    @staticmethod
    def _pop_under(menu: QMenu, anchor: QWidget) -> None:
        at = anchor.mapToGlobal(anchor.rect().bottomRight())
        menu.popup(at + QPoint(-menu.sizeHint().width() + 1, 6))

    # --- state --------------------------------------------------------------

    def set_connected(self, connected: bool) -> None:
        """Find an order and Client sites read the server."""
        self._connected = bool(connected)
        self._refresh()

    def set_state(self, state: BarState) -> None:
        """Which of the four situations the bar is in. See BarState."""
        self._state = state
        self._refresh()

    def set_step(self, index: int, total: int, name: str) -> None:
        """The run's current step: its index in the run's steps, how many
        there are, and its name."""
        self._step = (int(index), int(total), str(name))
        self._refresh()

    def _refresh(self) -> None:
        """Resolve state and screen into what is actually visible.

        One method rather than setters that each hide things: ui_manager
        calls them from a connection change and a screen change that do not
        know about each other.
        """
        width = self.width()
        fired = {name for trigger, name in _LADDER if width < trigger}
        state = self._state
        running = state is BarState.RUNNING
        narrow = "search" in fired
        searching = narrow and self._search_open
        usable = state in (BarState.NO_SESSION, BarState.SESSION) and not self._client_loading

        combo = self.client_selector
        combo.max_width = _CLIENT_WIDTH_NARROW if "client" in fired else _CLIENT_WIDTH
        combo.refit()

        session = self.open_session_name()
        if not session:
            text = _("Open a session")
        elif self._quiet_session:
            text = _("Other sessions")
        else:
            text = session
        self.session_button.set_mono(bool(session) and text == session)
        self.session_button.setText(text)
        self.session_button.setEnabled(usable)
        # No client (the open one was archived or deleted): there is no session to name.
        has_client = state is not BarState.NO_CLIENT or bool(self.current_client())
        show_session = has_client and not self._all_clients and not searching
        self.path_separator.setVisible(show_session)
        self.session_button.setVisible(show_session)

        if self._all_clients:
            new_usable = self._connected and bool(self._client_items()) and not running and not self._client_loading
        else:
            new_usable = usable
        self.new_session_button.setEnabled(new_usable)
        self.new_menu_button.setEnabled(new_usable)
        self.test_action.setEnabled(usable)
        self.new_session_button.setText("" if "new_session" in fired else _("New session"))
        self.new_split.setVisible(not running and not searching)

        self.sites_button.setEnabled(
            self._connected and bool(self.current_client()) and not self._all_clients
        )
        self.sites_button.setVisible(not searching)

        self.search.setEnabled(self._connected)
        self.find_button.setEnabled(self._connected)
        self.search.setVisible(not narrow or self._search_open)
        self.find_button.setVisible(narrow and not self._search_open)

        self.test_badge.setVisible(self._test is not None and not searching)
        self.test_name.setVisible(bool(self._test) and not narrow)
        self.loading_label.setVisible(self._client_loading and not searching)

        index, total, name = self._step
        self.step_count_label.setText(
            _("Step {index} of {total}", index=index + 1, total=total) if total else ""
        )
        self.step_name_label.setText(name)
        self.step_count_label.setVisible(running and not searching)
        self.running_button.setVisible(running and not searching)
        self.step_name_label.setVisible(running and "step" not in fired and bool(name) and not searching)
        self._refresh_meta()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh()
