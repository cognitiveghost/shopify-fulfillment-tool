import json
import logging
import os
import sys
import time
import types
from pathlib import Path

import pandas as pd
import shiboken6
from PySide6.QtCore import QEvent, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QMessageBox,
    QWidget,
)

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from gui.actions_handler import ActionsHandler
from gui.components import ConfirmDialog, ErrorBanner, show_error, toast
from gui.components.commandbar import BarState
from gui.downloaded_exports import DownloadedExports
from gui.file_handler import FileHandler
from gui.log_buffer import ACTIVITY, EXECUTION
from gui.log_entry import LogEntry
from gui.log_handler import QtLogHandler
from gui.manage_clients_dialog import ManageClientsDialog
from gui.order_desk import OrderDesk
from gui.order_finder import FindOrderPanel, OrderFinder
from gui.results_bridge import normalize_column_settings, normalize_views
from gui.selection_helper import SelectionHelper
from gui.session_write_queue import (
    ANALYSIS_STATS,
    HISTORY,
    INVENTORY_MEMORY,
    PACKING_LISTS,
    SESSION_INFO,
    SessionWriteQueue,
    submit_or_run,
)
from gui.trial_session import TrialSession
from gui.ui_manager import UIManager
from gui.web_page import when_painted
from gui.worker import Worker
from shared.atomic_write import atomic_write_json
from shared.i18n import N_, _
from shared.update_flow import UpdateFlow
from shared.updater import AppIdentity
from shopify_tool import (
    APP_NAME,
    __version__,
    core,
    fulfillment_history,
    report_jobs,
    session_state,
    shop_compare,
)
from shopify_tool.analysis import recalculate_statistics
from shopify_tool.csv_utils import numbers_if_lossless
from shopify_tool.groups_manager import GroupsManager
from shopify_tool.profile_manager import (
    ProfileManager,
    ProfileManagerError,
    client_error,
)
from shopify_tool.session_manager import SessionManager, session_input_path
from shopify_tool.shipments import order_key
from shopify_tool.stock_ledger import with_stock_left
from shopify_tool.tag_manager import _normalize_tag_categories
from shopify_tool.undo_manager import UndoManager

logger = logging.getLogger(__name__)


def follow_inventory_memory(profile_manager, client_id: str, session_path: str, df: pd.DataFrame) -> None:
    """Memory follows this session's state only while this session owns it.

    Module-level, not a method, so the save-path tests can call
    MainWindow.save_session_state on a plain namespace. Takes its inputs, not
    the window, because it runs on the write queue's thread (AUDIT-07-H2).
    """
    this = Path(session_path).name
    memory = profile_manager.get_inventory_memory(client_id) or {}
    if memory.get("session") != this:
        logger.info(
            f"Inventory memory belongs to {memory.get('session')!r}; not rewriting it from {this}"
        )
        return
    baseline = core.read_memory_baseline(session_path)
    if baseline is None:
        return
    snapshot = core.build_inventory_snapshot(df, core.baseline_stock_df(baseline))
    profile_manager.save_inventory_memory(
        client_id,
        snapshot,
        names_dict=baseline.get("names") or None,
        session=this,
        only_if_session=this,
    )


def out_of_date_message(withdrawn: list[str], started: list[str]) -> str:
    """The toast after an edit that made packing lists out of date."""
    parts = []
    if withdrawn:
        names = ", ".join(withdrawn)
        if len(withdrawn) == 1:
            parts.append(_("Your change makes packing list {names} out of date. Generate it again; "
                           "until then the Packer can't open it.", names=names))
        else:
            parts.append(_("Your change makes packing lists {names} out of date. Generate them again; "
                           "until then the Packer can't open them.", names=names))
    if started:
        names = ", ".join(started)
        if len(started) == 1:
            parts.append(_("{names} is already being packed and still holds the old contents. "
                           "Check it with the packer.", names=names))
        else:
            parts.append(_("{names} are already being packed and still hold the old contents. "
                           "Check them with the packer.", names=names))
    return " ".join(parts)

def withdraw_failed_message(names: str) -> str:
    """The toast when out-of-date packing lists could not be withdrawn (ADR 0019)."""
    return _("Packing list {names} couldn't be withdrawn, so the Packer can still open its old contents. "
             "Close any program that has it open, then generate it again.", names=names)


class _JobOverlay(QWidget):
    """Covers the window while a session job runs and takes its mouse and key input.

    A child of the window, so it only ever sees input aimed at the window: no
    app-wide event filter. It paints nothing and is see-through, and it accepts the
    events it receives, so they stop here instead of reaching the widgets below.
    """

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.hide()

    def _swallow(self, event):
        event.accept()

    mousePressEvent = mouseReleaseEvent = mouseDoubleClickEvent = _swallow
    wheelEvent = keyPressEvent = keyReleaseEvent = _swallow


class MainWindow(QMainWindow):
    """The main window for the Shopify Fulfillment Tool application.

    This class encapsulates the main user interface and orchestrates the
    interactions between the UI elements, the data processing backend, and
    various handlers for files, actions, and UI management.

    Attributes:
        session_path (str): The directory path for the current work session.
        config (dict): The application's configuration settings.
        config_path (str): The path to the user's config.json file.
        orders_file_path (str): The path to the loaded orders CSV file.
        stock_file_path (str): The path to the loaded stock CSV file.
        analysis_results_df (pd.DataFrame): The main DataFrame holding the
            results of the fulfillment analysis.
        analysis_stats (dict): A dictionary of statistics derived from the
            analysis results.
        threadpool (QThreadPool): A thread pool for running background tasks.
        ui_manager (UIManager): Handles the creation and state of UI widgets.
        file_handler (FileHandler): Manages file selection and loading logic.
        actions_handler (ActionsHandler): Handles user actions like running
            analysis or generating reports.
    """

    # One boolean, one signal, and every control that would touch the share is
    # driven from it. See CONTEXT.md, "Connection state".
    connectionChanged = Signal(bool)

    def __init__(self):
        """Initializes the MainWindow, sets up UI, and connects signals."""
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")

        from PySide6.QtCore import QSettings

        from shared.theme import restore_window_geometry

        self._geometry_settings = QSettings(
            "ShopifyFulfillmentTool", "MainWindowGeometry"
        )
        if not restore_window_geometry(self, self._geometry_settings):
            # Fits a 1366x768 app-shell frame: the first run must not open off-screen.
            _geo = self.screen().availableGeometry()
            self.resize(min(1100, _geo.width() - 40), min(900, _geo.height() - 100))

        # Core application attributes
        self.session_path = None
        self.current_client_id = None
        self.active_profile_config = {}

        self.orders_file_path = None
        self.stock_file_path = None
        self.analysis_results_df = None
        self.analysis_stats = None
        self.lot_table = None
        # current_state.pkl as this PC last loaded or saved it (ADR 0011).
        self._state_stamp = None
        # The session whose last edit, or whose whole run, didn't reach the server.
        self._unsaved_change: str | None = None
        self._unsaved_run: str | None = None
        # name -> packing fingerprint of each packing list written, for the open session (AUDIT-10-4).
        self._list_fingerprints: dict[str, str] = {}
        self.threadpool = QThreadPool()
        # Every file derived from a save is written here, off the click (AUDIT-07-H2).
        self.write_queue = SessionWriteQueue(self)
        self.write_queue.failed.connect(self._on_session_write_failed)
        # The client whose settings are loaded, and what Today asked to open
        # once a client's load ends: (client id, session path, then).
        self._loaded_client_id: str | None = None
        self._pending_open: tuple | None = None
        self._order_finder = None  # made when the box is first opened
        self._find_dialog = None
        self._client_load_workers = set()  # keeps in-flight Workers (client switch, session jobs) alive
        # The one session job running, as (Worker, on_result, on_error); see run_session_job.
        self._session_job = None
        # Shortcuts switched off for the running job; grabbing the keyboard does not stop them.
        self._held_shortcuts = []
        self._job_overlay = _JobOverlay(self)
        # Timing of the client switch under way, for its one log line (spec B3).
        self._switch_started: tuple[str, float] | None = None
        self._switch_timings: dict | None = None
        self._switch_apply_end: float | None = None
        self._analysis_running = False  # Guard against duplicate analysis runs
        self._analysis_step = 0  # index into core.ANALYSIS_STEPS while a run is going
        self._analysis_cancelling = False
        self._include_shipped: bool | None = None  # see include_shipped
        # The open session's name and times, read by update_session_chips.
        self.session_facts = None

        # Initialize new architecture managers
        self._init_managers()
        self.trial = TrialSession(self)

        # Initialize undo manager
        self.undo_manager = UndoManager(self)

        # Initialize selection helper for bulk operations
        self.selection_helper = SelectionHelper(main_window=self)
        self.order_desk = OrderDesk(self)

        # Initialize handlers
        self.ui_manager = UIManager(self)
        self.file_handler = FileHandler(self)
        self.actions_handler = ActionsHandler(self)
        self.downloaded_exports = DownloadedExports(self)

        # Setup UI and connect signals
        self.ui_manager.create_widgets()
        self.update_flow = UpdateFlow(
            self, self.sidebar.update_button, lambda text: toast(self, text),
            AppIdentity("cognitiveghost/shopify-fulfillment-tool", "FulfilmentTool", "FulfilmentTool.exe"),
            __version__,
        )
        self.update_flow.start()
        self.connect_signals()
        self.setup_logging()

        # Emitted once the widgets exist, so every slot has something to
        # disable. Re-emitted by the Server Connection dialog on success.
        self.connectionChanged.emit(self.is_connected())
        # Today is where the app opens. With no server, Setup says why and
        # how to fix it.
        if self.is_connected():
            self.main_tabs.setCurrentIndex(UIManager.TODAY_PAGE)

    def is_connected(self) -> bool:
        return bool(getattr(self.profile_manager, "is_network_available", False))

    def web_toast(self, text: str) -> bool:
        """Draw a toast in the web page that is showing, if one is.

        gui.components.toast asks this first: a Qt toast would land behind
        the view (ADR 0007). False means "not a web page, use the Qt toast".
        """
        index = self.main_tabs.currentIndex()
        if index == UIManager.TODAY_PAGE:
            bridge = self.today_page.bridge
        elif index == UIManager.REPORTS_PAGE:
            bridge = self.reports_page.bridge
        elif index == 2:
            bridge = getattr(getattr(self, "session_browser", None), "bridge", None)
        elif index == 3:
            bridge = getattr(getattr(self, "logs_widget", None), "bridge", None)
        elif index == 4:
            bridge = getattr(getattr(self, "tools_widget", None), "bridge", None)
        else:
            bridge = getattr(
                self, {0: "setup_bridge", 1: "results_bridge"}.get(index, ""), None
            )
        if bridge is None:
            return False
        bridge.raise_toast(text)
        return True

    def recheck_connection(self) -> None:
        """The one way back from a degraded launch, in-session.

        GroupsManager captured base_path as a string, so a path that moved
        leaves it pointed at the old server and it has to be rebuilt.
        SessionManager holds the ProfileManager itself and follows it. ADR 0004.
        """
        if self.profile_manager.recheck_connection():
            self.groups_manager = GroupsManager(
                base_path=str(self.profile_manager.base_path)
            )
        self.connectionChanged.emit(self.is_connected())

    def _init_managers(self):
        """Initialize ProfileManager, SessionManager, and GroupsManager for the new architecture."""
        # ProfileManager now auto-detects environment:
        # 1. First checks FULFILLMENT_SERVER_PATH environment variable (dev mode)
        # 2. Then a path saved via the Server Connection UI
        # 3. Falls back to default production path
        # This allows seamless switching between dev and production without code changes

        # An unreachable share no longer quits the app -- the window opens
        # degraded and connectionChanged(False) drives the disabled controls.
        # The recovery prompt is still reachable: it is what "Server
        # connection..." in the overflow opens. ADR 0004.
        try:
            self.profile_manager = ProfileManager(require_connection=False)
        except Exception as e:
            QMessageBox.critical(
                self,
                _("Initialization Error"),
                _("Failed to initialize profile managers:\n{detail}", detail=str(e)),
            )
            QApplication.quit()
            return

        try:
            self.session_manager = SessionManager(self.profile_manager)

            # Initialize GroupsManager
            self.groups_manager = GroupsManager(
                base_path=str(self.profile_manager.base_path)
            )

            logger.info(
                "ProfileManager, SessionManager, and GroupsManager initialized successfully"
            )
        except Exception as e:
            QMessageBox.critical(
                self,
                _("Initialization Error"),
                _("Failed to initialize profile managers:\n{detail}", detail=str(e)),
            )
            QApplication.quit()
            return

    def load_client_config(self, client_id: str, reset: bool = True):
        """Load configuration for the selected client.

        Args:
            client_id: Client ID to load configuration for
        """
        if not client_id:
            return

        try:
            # Load shopify config for this client
            config = self.profile_manager.load_shopify_config(client_id)

            if config:
                self.active_profile_config = config
                self.push_tag_categories()
                self.current_client_id = client_id
                self._loaded_client_id = client_id
                logger.info(f"Loaded configuration for CLIENT_{client_id}")

                # Reset analysis data when switching clients
                if reset:
                    self._reset_session_state()
                self.session_path = None
                self.command_bar.set_state(BarState.NO_SESSION)
                self.ui_manager.refresh_setup()

                # Disable report buttons until new analysis
                if hasattr(self, "results_bridge"):
                    self.ui_manager.set_export_enabled(False)
                    self.actions_handler.close_export()

                self.log_activity("Client", f"Switched to CLIENT_{client_id}")
            else:
                logger.warning(f"Could not load configuration for CLIENT_{client_id}")
                show_error(
                    self,
                    _("CLIENT_{client_id}'s configuration couldn't be loaded", client_id=client_id),
                    _("Details are in Logs."),
                )
        except Exception:
            logger.exception("Failed to load client config")
            show_error(
                self,
                _("CLIENT_{client_id}'s configuration couldn't be loaded", client_id=client_id),
                _("Details are in Logs."),
            )

    def setup_logging(self):
        """Sets up the Qt-based logging handler.

        Initializes a `QtLogHandler` that emits a `LogEntry` for every record
        the root logger dispatches, routed to the Logs destination's
        Execution stream.
        """
        self.log_handler = QtLogHandler()
        # Root logger level is owned by shared.logger.setup_logging
        # (called from ProfileManager, before this runs) - don't
        # override it back to INFO here, or FULFILLMENT_LOG_LEVEL=DEBUG
        # would silently have no effect.
        logging.getLogger().addHandler(self.log_handler)
        self.log_handler.entry_received.connect(self._on_log_entry)

    def _on_log_entry(self, entry):
        """A record from the root logger reaches the Execution stream."""
        self.logs_widget.append(entry, EXECUTION)

    @property
    def in_test(self) -> bool:
        """A test session is open: nothing may be written (gui/trial_session.py)."""
        trial = getattr(self, "trial", None)
        return trial is not None and trial.active

    @property
    def include_shipped(self) -> bool:
        """Whether this session counts items the export marks shipped.

        The switch if it was touched; else on in a test session, and in a
        session whatever its last run did.
        """
        if self._include_shipped is not None:
            return self._include_shipped
        if self.in_test:
            return True
        self_check = (self.analysis_stats or {}).get("self_check") or {}
        df = self.analysis_results_df
        # The frame too: a session opened from its report has no saved choice.
        return bool(self_check.get("include_shipped")) or (
            df is not None and core.counts_shipped(df)
        )

    def _on_include_shipped_toggled(self, on: bool) -> None:
        if self._analysis_running:
            return
        self._include_shipped = bool(on)
        self.ui_manager.refresh_setup()

    def connect_signals(self):
        """Connects all UI widget signals to their corresponding slots.

        This method centralizes all signal-slot connections for the main
        window, including button clicks, text changes, and custom signals
        from handler classes. This makes the UI event flow easier to trace.
        """
        # Client selection
        from gui.client_directory import ClientDirectory

        self.client_directory = ClientDirectory(
            self.profile_manager, self.groups_manager, parent=self
        )
        self.client_directory.loaded.connect(self.command_bar.set_clients_from)
        self.client_directory.clientCreated.connect(self.on_client_changed)
        self.client_directory.editClientRequested.connect(
            lambda cid: self.actions_handler.open_settings_window(
                page="Profile", client_id=cid
            )
        )
        self.command_bar.clientChanged.connect(self.on_client_changed)
        self.command_bar.clientChanged.connect(
            lambda _c: self.ui_manager._populate_overflow(self.command_bar)
        )
        self.command_bar.clientMenuRequested.connect(self._on_client_menu_requested)
        self.command_bar.createClientRequested.connect(
            lambda: self.client_directory.open_create_client_dialog(self)
        )
        self.command_bar.manageClientsRequested.connect(self.open_manage_clients)
        # The sidebar's refresh button is now a dropdown row: on the shared
        # file server a client added from another PC has no other way in
        # short of restarting the app.
        self.command_bar.refreshRequested.connect(self.on_sidebar_refresh)
        self.client_directory.refresh()

        # Session setup card
        self.command_bar.sessionChosen.connect(self.on_session_selected)
        self.command_bar.sessionsWanted.connect(
            lambda: self.ui_manager.refresh_recent_sessions(self.current_client_id, keep=True)
        )
        self.command_bar.newSessionForRequested.connect(self.new_session_for)
        self.command_bar.clientPicked.connect(self._on_client_picked)
        self.command_bar.clientSitesRequested.connect(self.ui_manager._open_client_sites)
        self.command_bar.openFolderRequested.connect(self.ui_manager._open_session_folder)
        self.main_tabs.currentChanged.connect(lambda _i: self.close_find_order())
        self.command_bar.findOrderRequested.connect(self.open_find_order)
        self.command_bar.browseAllRequested.connect(
            lambda: self.main_tabs.setCurrentIndex(2)
        )
        # The Setup page's requests. Lambdas, so each handler is looked up when
        # the request arrives.
        setup = self.setup_bridge
        setup.fileRequested.connect(
            lambda kind: getattr(self.file_handler, f"select_{kind}_file")()
        )
        setup.folderRequested.connect(lambda kind: self.file_handler.select_folder(kind))
        setup.clearRequested.connect(lambda kind: self.file_handler.clear_file(kind))
        setup.fixRequested.connect(self._fix_file_problem)
        setup.warningsAccepted.connect(lambda kind: getattr(self, f"{kind}_slot").acknowledge())
        setup.memoryToggled.connect(self._on_inventory_memory_toggled)
        setup.includeShippedToggled.connect(self._on_include_shipped_toggled)
        setup.strategyChosen.connect(self._on_analysis_mode_changed)
        setup.newestRequested.connect(lambda: self.downloaded_exports.use_newest())
        self.main_tabs.currentChanged.connect(self._on_setup_shown)
        setup.runRequested.connect(lambda: self.run_analysis_button.click())
        setup.cancelRequested.connect(lambda: self.actions_handler.cancel_analysis())
        setup.newSessionRequested.connect(
            lambda: self.actions_handler.create_new_session()
        )
        setup.recentRequested.connect(
            lambda: self.command_bar.session_button.showMenu()
        )
        setup.connectionRequested.connect(
            lambda: self.ui_manager._open_connection_settings()
        )
        self.command_bar.testSessionRequested.connect(self.trial.start)
        for source in (setup, self.results_bridge):
            source.testStockTyped.connect(self.trial.set_stock)
            source.testBackRequested.connect(self.trial.back)
            source.testRunRequested.connect(self.trial.run)
        setup.testEnoughRequested.connect(self.trial.enough)
        self.setup_view.pathDropped.connect(
            lambda kind, path: self.file_handler.accept_dropped_path(kind, path)
        )

        # Session browser (new architecture)
        self.session_browser.session_selected.connect(self.on_session_selected)
        self.session_browser.multi_export_requested.connect(
            self.actions_handler.handle_multi_session_stock_export
        )
        self.session_browser.new_session_requested.connect(
            self.actions_handler.create_new_session
        )

        # The Tools page's no-session banner
        self.tools_widget.new_session_requested.connect(
            lambda: self.actions_handler.create_new_session()
        )
        self.tools_widget.recent_requested.connect(
            lambda: self.command_bar.session_button.showMenu()
        )

        # Main actions
        self.run_analysis_button.clicked.connect(self.actions_handler.run_analysis)

        # Custom signals
        self.actions_handler.data_changed.connect(self._update_all_views)

        # Add Ctrl+R shortcut for Run Analysis
        from PySide6.QtGui import QKeySequence

        QShortcut(
            QKeySequence("Ctrl+R"),
            self,
            lambda: (
                self.run_analysis_button.click()
                if self.run_analysis_button.isEnabled()
                else None
            ),
        )

        # Add Ctrl+F shortcut for Filter
        QShortcut(QKeySequence("Ctrl+F"), self, self._focus_results_search)

        # Not inside a dialog: a window shortcut never fires from one.
        QShortcut(QKeySequence("Ctrl+K"), self, self.open_find_order)

        # Add Ctrl+Z shortcut for Undo
        QShortcut(QKeySequence("Ctrl+Z"), self, self.undo_last_operation)

        # F5 reloads Today or the session list, on those pages only
        QShortcut(QKeySequence("F5"), self, self._refresh_browse)

    def open_find_order(self) -> None:
        """Ctrl+K: which sessions of which client have an order."""
        if not self.is_connected() or self._find_dialog is not None:
            return
        finder = self._order_finder
        if finder is None or finder.base_path != str(self.profile_manager.base_path):
            if finder is not None:
                finder.stop()
            finder = self._order_finder = OrderFinder(
                self.profile_manager, self.session_manager, self
            )
        finder.refresh()
        search = self.command_bar.search
        focused = QApplication.focusWidget()
        if focused is search:
            focused = None
        self.command_bar.set_search_open(True)
        panel = self._find_dialog = FindOrderPanel(
            finder, self.current_client_id, search, self, self.command_bar.client_colour
        )
        panel.picked.connect(self.open_found_order)

        def closed():
            self._find_dialog = None
            # Unless the click that closed it went somewhere else.
            now = QApplication.focusWidget()
            back = now is None or now is search
            # Always: a field left as the window's focus widget would take the
            # next scan with no search open.
            if self.focusWidget() is search:
                search.clearFocus()
            if back and focused is not None and shiboken6.isValid(focused):
                focused.setFocus()
            # Last: hiding a narrow bar's field moves the focus by itself.
            self.command_bar.set_search_open(False)

        panel.finished.connect(closed)
        panel.open()

    def close_find_order(self) -> None:
        if self._find_dialog is not None:
            self._find_dialog.reject()

    def open_found_order(self, hit) -> None:
        """Open the hit's session and put the cursor on its order in Results."""
        path = hit.session.path

        def show():
            if str(self.session_path) != path:
                return
            df = self.analysis_results_df
            wanted = order_key(hit.order)
            number = None
            if df is not None and not df.empty:
                number = next(
                    (str(n) for n in df["Order_Number"].unique() if order_key(n) == wanted), None
                )
            if number is None:
                self.main_tabs.setCurrentIndex(1 if df is not None and not df.empty else 0)
                toast(
                    self,
                    _("Order {number} was removed from this session", number=hit.order),
                    role="info",
                )
                return
            self.results_bridge.focus_order(number)
            self.show_results_when_painted()

        self.open_client_session(hit.session.client_id, path, then=show)

    def _refresh_browse(self):
        """F5: reload the sessions, when Today, Browse or Reports is showing."""
        if self.main_tabs.currentIndex() == UIManager.TODAY_PAGE:
            self.today_page.refresh()
        elif self.main_tabs.currentIndex() == UIManager.REPORTS_PAGE:
            self.reports_page.refresh()
        elif self.main_tabs.currentIndex() == 2:
            self.session_browser.refresh_sessions()

    def show_results_when_painted(self):
        """Switch to Results once its page has painted what it was just sent.

        Opening a session pushes the orders and switches in one step, and the
        page draws them a few frames later: switching at once shows the last
        session until then. A page that does not answer costs 150 ms.
        """
        when_painted(self.results_bridge, lambda: self.main_tabs.setCurrentIndex(1))

    def _focus_results_search(self):
        """Ctrl+F: the search field lives in the results document now."""
        if not self.nav_rail.button(1).isEnabled():
            return  # Results is not offered until an analysis exists (phase 1 §5.4)
        self.main_tabs.setCurrentIndex(1)
        self.results_view.setFocus()
        self.results_bridge.focusSearchRequested.emit()

    def _fix_file_problem(self, kind: str) -> None:
        """The link under a file card's problem: open the page that fixes it."""
        page = (getattr(self, f"{kind}_slot").problem or {}).get("fix_page")
        if page:
            self.actions_handler.open_settings_window(page=page)

    def undo_last_operation(self):
        """Undo the last DataFrame modification."""
        if self.in_test or not self.undo_manager.can_undo():
            return

        success, message = self.undo_manager.undo()

        if success:
            # Reload current state from undo manager's restored DataFrame
            self._update_all_views()
            self.log_activity("Undo", message)
            self.save_session_state()

            # The button and the page's undoAvailable are both downstream of
            # can_undo(), and this is the one place that recomputes them.
            if hasattr(self, "actions_handler"):
                self.actions_handler._update_undo_button()

            # gui.components.toast sends it to the web page when one is showing.
            toast(self, message)
        else:
            logger.error(f"Undo failed: {message}")
            show_error(self, _("Undo didn't complete"), _("Details are in Logs."))

    def _on_setup_shown(self, index: int) -> None:
        if index == 0:
            self.downloaded_exports.shown()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() != QEvent.Type.ActivationChange or not self.isActiveWindow():
            return
        exports = getattr(self, "downloaded_exports", None)
        if exports is not None and self.main_tabs.currentIndex() == 0:
            exports.shown()  # a file may have been saved from another program

    def update_session_info_label(self):
        """Update global header session info label."""
        if not self.session_path:
            self.session_info_label.setText(_("No session"))
            return

        session_name = os.path.basename(self.session_path)
        self.session_info_label.setText(session_name)

    def update_ui_state(self):
        """Update button states based on application state.

        Called after state changes (client selected, files loaded, analysis run).
        """
        has_session = bool(self.session_path)
        has_analysis = (
            hasattr(self, "analysis_results_df")
            and self.analysis_results_df is not None
        )

        # Session management and Settings both live in the command bar now --
        # New Session is state-owned (BarState.NO_SESSION) and Settings is in
        # the overflow, gated in _populate_overflow.

        # Reports and actions
        reports_enabled = has_session and has_analysis

        if hasattr(self, "results_bridge"):
            self.ui_manager.set_export_enabled(reports_enabled)
        has_analysis = has_analysis and not self.in_test
        if hasattr(self, "add_product_button_tab2"):
            # Not gated on a stock file: a session that ran on inventory
            # memory has none, and the dialog says so when neither is there.
            self.add_product_button_tab2.setEnabled(has_analysis)

        self.ui_manager._refresh_nav()
        self.ui_manager.refresh_setup()

    def sync_inventory_memory(self) -> None:
        """Take inventory memory from disk into active_profile_config.

        A run and every edit write memory through a freshly loaded config,
        past this copy. Without this the Setup page states the memory of the
        last client load.
        """
        try:
            config = self.profile_manager.load_shopify_config(self.current_client_id)
        except Exception:
            logger.exception("Could not re-read inventory memory")
            return
        if config and "inventory_memory" in config:
            self.active_profile_config["inventory_memory"] = config["inventory_memory"]

    def _on_inventory_memory_toggled(self, enabled: bool):
        """Persist the inventory memory switch when the Setup page flips it."""
        if not self.current_client_id or not self.active_profile_config:
            return
        try:
            enabled = bool(enabled)

            def set_enabled(config):
                config.setdefault("inventory_memory", {})["enabled"] = enabled

            # Over the file as it is now, not this PC's copy (AUDIT-07-H1).
            self.active_profile_config = self.profile_manager.update_shopify_config(
                self.current_client_id, set_enabled
            )
            logger.info(
                f"Inventory memory {'enabled' if enabled else 'disabled'} for CLIENT_{self.current_client_id}"
            )
            # Re-evaluate run button (memory mode may unlock it)
            if hasattr(self, "update_ui_state"):
                self.update_ui_state()
        except Exception:
            logger.exception("Failed to save inventory memory toggle")
            toast(
                self,
                _("Inventory memory wasn't saved. Details are in Logs."),
                role="error",
            )
            self.ui_manager.refresh_setup()

    # --- Client and Session Management (New Architecture) ---
    def _load_client_data(self, client_id: str):
        """Worker-thread IO for a client switch: drain the last session's
        writes, then read this client's configs (spec B2).

        Returns (shopify_config, column_settings, timings): the results table's
        saved column layout, normalized (Bundle 13 spec §7.3), and the flush and
        read times in ms for the switch's timing line (spec B3).
        """
        t0 = time.perf_counter()
        queue = getattr(self, "write_queue", None)
        if queue is not None and not queue.flush(timeout=10):
            logger.warning(f"Background writes still pending while switching clients: {queue.pending()}")
        t1 = time.perf_counter()
        shopify_config = self.profile_manager.load_shopify_config(client_id)
        client_config = self.profile_manager.load_client_config(client_id) or {}
        ui = client_config.get("ui_settings") or {}
        column_settings = normalize_column_settings(ui.get("results_columns"))
        # By client: a slow read for the last one must not show under this one.
        self._client_views = {**getattr(self, "_client_views", {}), client_id: normalize_views(ui.get("results_views"))}
        t2 = time.perf_counter()
        timings = {"flush_ms": round((t1 - t0) * 1000), "read_ms": round((t2 - t1) * 1000)}
        return shopify_config, column_settings, timings

    def _on_client_menu_requested(self, client_id: str, position):
        """The bar has no ProfileManager, so it asks for the menu here."""
        self.client_directory.menu_for(client_id, self).exec(position)

    def _start_tracked(self, worker: Worker) -> None:
        """Start a Worker and hold it until it finishes (see on_client_changed)."""
        self._client_load_workers.add(worker)
        worker.signals.finished.connect(
            lambda: self._client_load_workers.discard(worker)
        )
        self.threadpool.start(worker)

    def run_session_job(self, fn, on_result, on_error) -> bool:
        """Run `fn` on a worker with a wait cursor, holding input until it ends.

        Only one session job runs at a time: while one runs this returns False and
        logs, so a second start is refused rather than queued. The job ends in the
        result or error slot, before its callback runs, so a callback may start the
        next job. `on_error` receives the Worker error tuple.
        """
        if self._session_job is not None:
            logger.info("Session job refused: another session job is running")
            return False
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._job_overlay.setGeometry(self.rect())
        self._job_overlay.raise_()
        self._job_overlay.show()
        self._job_overlay.grabKeyboard()
        self._held_shortcuts = [s for s in self.findChildren(QShortcut) if s.isEnabled()]
        for shortcut in self._held_shortcuts:
            shortcut.setEnabled(False)
        worker = Worker(fn)
        self._session_job = (worker, on_result, on_error)
        worker.signals.result.connect(self._on_session_job_result)
        worker.signals.error.connect(self._on_session_job_error)
        # Held until `finished` (see _start_tracked): the job ends at result, and
        # dropping the worker there would free its signals before finished is emitted.
        self._start_tracked(worker)
        self.ui_manager.refresh_download_offer()
        return True

    def _on_session_job_result(self, payload) -> None:
        job = self._end_session_job()
        if job is not None:
            job[1](payload)

    def _on_session_job_error(self, error) -> None:
        job = self._end_session_job()
        if job is not None:
            job[2](error)

    def _end_session_job(self) -> tuple | None:
        """Clear the running job, unblock input and restore the cursor; None if none ran."""
        job = self._session_job
        if job is None:
            return None
        self._session_job = None
        self.ui_manager.refresh_download_offer()
        self._job_overlay.releaseKeyboard()
        self._job_overlay.hide()
        for shortcut in self._held_shortcuts:
            shortcut.setEnabled(True)
        self._held_shortcuts = []
        QApplication.restoreOverrideCursor()
        return job

    def remove_client(self, client_id: str, kind: str) -> None:
        """Archive or delete a client (spec A6). The folder move runs in a
        worker after this PC's pending writes, so nothing here holds a file in it."""
        if client_id == self.current_client_id:
            if not self.confirm_leaving_unsaved():
                return
            self.ui_manager.close_site_browser()
            self.ui_manager.close_shops()
            self._pending_open = None
            self._reset_session_state(wait=False)
            self.session_path = None
            self.current_client_id = None
            self._loaded_client_id = None
            self.command_bar.set_current_client("")
            self.command_bar.set_state(BarState.NO_CLIENT)
            self.command_bar.set_client_loading(False)
            self.command_bar.set_recent_sessions([])
            self.update_session_info_label()
            self.update_ui_state()
        act = (
            self.profile_manager.archive_client
            if kind == "archived"
            else self.profile_manager.delete_client
        )

        def run():
            if not self.write_queue.flush(timeout=10):
                raise client_error(
                    N_("This PC is still saving to the server. Try again in a moment.")
                )
            act(client_id)
            return client_id, kind

        worker = Worker(run)
        worker.signals.result.connect(self._on_client_removed)
        worker.signals.error.connect(
            lambda error, cid=client_id, k=kind: self._on_client_remove_error(
                cid, k, error
            )
        )
        self._start_tracked(worker)

    def _on_client_removed(self, result) -> None:
        client_id, kind = result
        if kind == "archived":
            text = _("CLIENT_{client_id} archived.", client_id=client_id)
        else:
            text = _("CLIENT_{client_id} deleted.", client_id=client_id)
        toast(self, text)
        self.client_directory.refresh()

    def _on_client_remove_error(self, client_id, kind, error) -> None:
        _exctype, value, _tb = error
        verb = "archived" if kind == "archived" else "deleted"
        if kind == "archived":
            shown = _("CLIENT_{client_id} wasn't archived", client_id=client_id)
        else:
            shown = _("CLIENT_{client_id} wasn't deleted", client_id=client_id)
        self._report_client_error(f"CLIENT_{client_id} wasn't {verb}", value, shown)
        self.client_directory.refresh()

    def _report_client_error(self, headline: str, value, shown: str) -> None:
        """headline is the English log line; shown is the same sentence, translated."""
        if isinstance(value, ProfileManagerError):
            logger.warning(f"{headline}: {value}")
            show_error(self, shown, getattr(value, "shown", "") or str(value))
        else:
            logger.error(headline, exc_info=value)
            show_error(self, shown, _("Details are in Logs."))

    def open_manage_clients(self) -> None:
        """The archived list is read off the GUI thread before the window opens."""
        worker = Worker(self.profile_manager.list_archived_clients)
        worker.signals.result.connect(self._show_manage_clients)
        worker.signals.error.connect(self._on_archived_list_error)
        self._start_tracked(worker)

    def _show_manage_clients(self, archived) -> None:
        self._manage_dialog = ManageClientsDialog(
            self.groups_manager,
            self.profile_manager,
            archived,
            restore=self._restore_client_from_dialog,
            parent=self,
        )
        self._manage_dialog.exec()
        self.client_directory.refresh()

    def _on_archived_list_error(self, error) -> None:
        _exctype, value, _tb = error
        logger.error("Archived clients couldn't be listed", exc_info=value)
        show_error(self, _("Archived clients couldn't be listed"), _("Details are in Logs."))

    def _restore_client_from_dialog(self, client_id: str) -> None:
        worker = Worker(self.profile_manager.restore_client, client_id)
        worker.signals.result.connect(
            lambda _result, cid=client_id: self._on_client_restored(cid)
        )
        worker.signals.error.connect(
            lambda error, cid=client_id: self._on_client_restore_error(cid, error)
        )
        self._start_tracked(worker)

    def _on_client_restored(self, client_id: str) -> None:
        self._manage_dialog.remove_archived(client_id)
        toast(self, _("CLIENT_{client_id} restored.", client_id=client_id))
        self.client_directory.refresh()

    def _on_client_restore_error(self, client_id: str, error) -> None:
        _exctype, value, _tb = error
        self._report_client_error(
            f"CLIENT_{client_id} wasn't restored",
            value,
            _("CLIENT_{client_id} wasn't restored", client_id=client_id),
        )

    def on_client_changed(self, client_id: str):
        """Handle client selection change.

        Args:
            client_id: Newly selected client ID
        """
        if not self.confirm_leaving_unsaved():
            self.command_bar.revert_to(self.current_client_id)
            return
        if self._pending_open and self._pending_open[0] != client_id:
            self._pending_open = None
            toast(self, _("The session wasn't opened: you picked another client."), role="info")
        self._switch_client(client_id)

    def _switch_client(self, client_id: str) -> None:
        """Load `client_id`. The caller has dealt with unsaved work."""
        logger.info(f"Client changed to: {client_id}")
        self.ui_manager.close_site_browser()
        self.ui_manager.close_shops()

        if hasattr(self, "command_bar") and (
            self.command_bar.current_client() != client_id
        ):
            self.command_bar.set_current_client(client_id)
        if hasattr(self, "command_bar"):
            # The picker must not offer the last client's sessions under this
            # client's name, whether or not this load succeeds.
            self.command_bar.set_recent_sessions([])
            self.command_bar.set_client_loading(
                True, self.command_bar.client_selector.currentText() or client_id
            )

        self.current_client_id = client_id
        self._loaded_client_id = None
        # Browse drops the last client's rows now, not when the load ends.
        self.session_browser.set_client(client_id, auto_refresh=False)
        self._switch_started = (client_id, time.perf_counter())
        self._switch_timings = None
        # The flush happens in the load worker below, not on the GUI thread (spec B2).
        self._reset_session_state(wait=False)
        self.session_path = None
        self.update_session_info_label()

        worker = Worker(self._load_client_data, client_id)
        worker.signals.result.connect(
            lambda result, cid=client_id: self._on_client_data_loaded(cid, result)
        )
        worker.signals.error.connect(
            lambda error, cid=client_id: self._on_client_data_load_error(cid, error)
        )
        # Keep a strong reference until the worker finishes: a bare local var
        # gets garbage-collected the instant this method returns, which -- in
        # this PySide6 build -- destroys the QRunnable's unparented
        # WorkerSignals object before its already-queued cross-thread result
        # signal is dispatched to the main thread, silently dropping the
        # client switch. Verified via a minimal repro; a bare
        # `worker = Worker(...)` anywhere else in this codebase has the same
        # latent exposure (the Tools page's tools hold theirs for this reason).
        # Tracked in a set, not a single slot: a second switch before this one
        # finishes must not drop the first worker's reference out from under it.
        self._client_load_workers.add(worker)
        worker.signals.finished.connect(
            lambda: self._client_load_workers.discard(worker)
        )
        self.threadpool.start(worker)

    def _on_client_data_loaded(self, client_id: str, result):
        """Apply client-switch IO results to the UI (main thread only)."""
        apply_start = time.perf_counter()
        shopify_config, column_settings, timings = result

        if client_id != self.current_client_id:
            # User switched again before this load finished -- discard stale result.
            logger.debug(f"Discarding stale client-load result for {client_id}")
            return

        if not shopify_config:
            logger.warning(f"Failed to load configuration for client {client_id}")
            show_error(
                self,
                _("CLIENT_{client_id}'s configuration couldn't be loaded", client_id=client_id),
                _("Details are in Logs."),
            )
            self.command_bar.set_client_loading(False)
            self.command_bar.forget_announced()
            self._pending_open = None  # never under another client
            return

        try:
            # load_client_config() re-reads shopify_config via profile_manager --
            # now a cache hit, since _load_client_data() already warmed the mtime
            # cache above -- and applies every widget-facing side effect this
            # class depends on (active_profile_config, the Setup page's state,
            # per-client button enable/disable, _update_all_views()). Dropping it (as a naive port of this method
            # might) would leave active_profile_config stale after every client
            # switch -- it's read throughout actions_handler.py/file_handler.py
            # for delimiters, column mappings, and tag categories.
            # No reset here: on_client_changed already reset the session state.
            self.load_client_config(client_id, reset=False)
            self.results_bridge.set_column_settings(column_settings)
            self.results_bridge.set_views(getattr(self, "_client_views", {}).get(client_id, []))

            # Update session browser to show this client's sessions
            self.session_browser.set_client(client_id, auto_refresh=False)

            # Update the Recent Sessions quick-pick in the right panel (Tab 1)
            self.ui_manager.refresh_recent_sessions(client_id)

            self.update_ui_state()

            logger.info(f"Client {client_id} loaded successfully")

            self.command_bar.set_client_loading(False)
            self._switch_apply_end = time.perf_counter()
            self._switch_timings = dict(
                timings, apply_ms=round((self._switch_apply_end - apply_start) * 1000)
            )
            self._run_pending_open(client_id)

        except Exception:
            logger.exception("Error applying loaded client data")
            self._pending_open = None
            show_error(self, _("The client couldn't be switched"), _("Details are in Logs."))
            self.command_bar.set_client_loading(False)
            self.command_bar.forget_announced()

    def show_recent_sessions(self, listed):
        """Fill the bar's picker from a listing ui_manager.refresh_recent_sessions asked for."""
        client_id, sessions = listed
        if client_id != self.current_client_id:
            return
        started = self._switch_started
        timings = self._switch_timings
        if started and timings and started[0] == client_id:
            now = time.perf_counter()
            logger.info(
                f"Client switch to CLIENT_{client_id}: flush {timings['flush_ms']} ms, "
                f"read {timings['read_ms']} ms, apply {timings['apply_ms']} ms, "
                f"sessions {round((now - self._switch_apply_end) * 1000)} ms, "
                f"total {round((now - started[1]) * 1000)} ms"
            )
            self._switch_started = None
        self.command_bar.set_recent_sessions(sessions)

    def _on_client_data_load_error(self, client_id: str, error):
        _exctype, value, _tb = error
        logger.error("Error loading client data", exc_info=value)
        show_error(self, _("The client couldn't be switched"), _("Details are in Logs."))
        # A stale failure must not make the bar re-announce -- and so reset the
        # session of -- the client that did load.
        if client_id == self.current_client_id:
            self._pending_open = None
            self.command_bar.set_client_loading(False)
            self.command_bar.forget_announced()

    def schedule_results_columns_save(self, settings: dict):
        """Debounced: a drag sends a burst of layouts, the share gets one write."""
        if self.in_test:
            return  # the layout shows; a test writes nothing
        self._pending_columns = (self.current_client_id, dict(settings))
        if not hasattr(self, "_columns_save_timer"):
            self._columns_save_timer = QTimer(self)
            self._columns_save_timer.setSingleShot(True)
            self._columns_save_timer.setInterval(500)
            self._columns_save_timer.timeout.connect(self._flush_results_columns)
        self._columns_save_timer.start()

    def _flush_results_columns(self):
        client_id, settings = self._pending_columns
        if not client_id:
            return
        # save_client_config locks the share and writes a backup on every call,
        # so a layout that came back to what is already stored writes nothing.
        if (client_id, settings) == getattr(self, "_written_columns", None):
            return
        self._written_columns = (client_id, dict(settings))
        worker = Worker(self._write_results_columns, client_id, settings)

        # A layout preference: a failed write is logged, and the next change retries.
        def failed(error):
            self._written_columns = None  # so the same layout can be retried
            logger.warning(f"The column layout wasn't saved: {error[1]}")

        worker.signals.error.connect(failed)
        self._columns_save_worker = worker  # see _client_load_worker for why
        QThreadPool.globalInstance().start(worker)

    def _write_results_columns(self, client_id: str, settings: dict):
        def apply(config):
            config.setdefault("ui_settings", {})["results_columns"] = settings

        # Raises on an unreadable file rather than saving an empty one over it.
        self.profile_manager.modify_client_config(client_id, apply)

    def change_results_view(self, name: str, view: dict | None):
        """Save or delete one of the client's filter views, off the UI thread."""
        client_id = self.current_client_id
        if not client_id:
            return
        if self.in_test:
            self.results_bridge.raise_toast(_("Saved views can't be changed in a test"), undoable=False)
            return
        worker = Worker(
            lambda: (client_id, self.profile_manager.update_results_view(client_id, name, view))
        )
        worker.signals.result.connect(self._show_saved_views)

        def failed(error):
            logger.warning(f"The view wasn't saved: {error[1]}")
            self.results_bridge.raise_toast(
                _("The view wasn't saved. Check the connection to the server and try again."),
                undoable=False,
            )

        worker.signals.error.connect(failed)
        self._views_save_worker = worker  # see _client_load_worker for why
        QThreadPool.globalInstance().start(worker)

    def _show_saved_views(self, result):
        client_id, views = result
        if client_id == self.current_client_id:
            self.results_bridge.set_views(views)

    def push_tag_categories(self):
        """The profile's tag vocabulary, for the pane's "+ Tag" menu."""
        if hasattr(self, "results_bridge"):
            self.results_bridge.set_tag_categories(
                _normalize_tag_categories(
                    (self.active_profile_config or {}).get("tag_categories", {})
                )
            )

    def on_sidebar_refresh(self):
        """Handle manual client list refresh request."""
        try:
            self.client_directory.refresh()
            self.log_activity("UI", "Client list refreshed")
        except Exception:
            logger.exception("Client list refresh failed")
            show_error(
                self, _("The client list didn't refresh"), _("Details are in Logs.")
            )

    def on_session_selected(self, session_path: str):
        """Handle session selection from session browser.

        Args:
            session_path: Path to the selected session
        """
        logger.info(f"Session selected: {session_path}")
        client = self.current_client_id
        if client and client != self._loaded_client_id and self._pending_load():
            # Opened once the client's settings are in, never with the last one's.
            self._pending_open = (client, session_path, None)
            return
        self.load_existing_session(session_path)

    def _pending_load(self) -> bool:
        """A client's settings are still being read."""
        return bool(self._client_load_workers) and self.command_bar.is_loading()

    def save_session_state(self):
        """Save the current analysis state to the session directory.

        Only `current_state.pkl` is written before this returns. The files
        derived from it -- fulfilment history, inventory memory,
        `analysis_stats.json` and the session's order counts -- go to the
        write queue, from a snapshot taken here (AUDIT-07-H2). Without a
        queue (a plain namespace in a test) they are written now.

        This method is called after every DataFrame modification to ensure
        state persistence across session reloads. A save another PC has made
        stale is refused, and a failed one is reported (ADR 0011).
        """
        if getattr(self, "in_test", False) is True:
            logger.error("A save was asked for in a test session; nothing was written")
            return

        # Check prerequisites
        if not self.session_path:
            logger.debug("No active session - skipping save_session_state")
            return

        # No rows is a result too: every order excluded (memory, history and the
        # packing lists follow it). No columns is no analysis at all.
        df = self.analysis_results_df
        if df is None or "Order_Number" not in df.columns:
            logger.debug("No analysis data to save - skipping save_session_state")
            return

        try:
            self._state_stamp = session_state.save_state(
                self.session_path,
                self.analysis_results_df,
                getattr(self, "_state_stamp", None),
            )
        except session_state.StaleSessionError:
            logger.warning(f"Refused a stale save to {self.session_path}")
            show_error(
                self,
                _("Another PC changed this session"),
                _("Your change wasn't saved. Reopen the session from Browse to "
                  "load their changes, then make it again."),
            )
            return
        except Exception:
            logger.exception("Failed to save session state")
            self._unsaved_change = str(self.session_path)
            show_error(
                self,
                _("Your last change wasn't saved"),
                _("Check the connection to the server. Your next change saves "
                  "everything on screen. Details are in Logs."),
            )
            return

        # The whole frame is on disk now, so it holds the change that failed.
        if getattr(self, "_unsaved_change", None) == str(self.session_path):
            self._unsaved_change = None
            banner = ErrorBanner.for_window(self)
            if banner is not None and banner.headline() == _("Your last change wasn't saved"):
                banner.dismiss()
        # A run whose only failure was the state file is whole again now.
        if getattr(self, "_unsaved_run", None) is None:
            banner = ErrorBanner.for_window(self)
            if banner is not None and banner.what_to_do() == _(core.STATE_WARNING):
                banner.dismiss()

        # One snapshot for every job: they run later, on the queue's thread,
        # and never read the window.
        queue = getattr(self, "write_queue", None)
        session_path = str(self.session_path)
        df = self.analysis_results_df.copy()
        profile_manager = getattr(self, "profile_manager", None)
        client_id = getattr(self, "current_client_id", None)

        # History follows the saved state, not the run (ADR 0012). A failure
        # heals on the next save, which rewrites this session's rows whole.
        if profile_manager is not None and client_id:
            history_path = fulfillment_history.history_path(profile_manager, client_id)
            session_name = Path(session_path).name
            submit_or_run(
                queue, session_path, HISTORY,
                lambda: fulfillment_history.record_session(history_path, session_name, df),
            )
        else:
            logger.warning("No client to record fulfillment history for; not recorded")

        profile = getattr(self, "active_profile_config", None) or {}
        inv = profile.get("inventory_memory") or {}
        if inv.get("enabled"):
            submit_or_run(
                queue, session_path, INVENTORY_MEMORY,
                lambda: follow_inventory_memory(profile_manager, client_id, session_path, df),
            )

        # current_state.pkl above is the state; this only mirrors it.
        if self.analysis_stats:
            stats = dict(self.analysis_stats)
            stats_path = Path(session_path) / "analysis" / "analysis_stats.json"
            submit_or_run(queue, session_path, ANALYSIS_STATS, lambda: atomic_write_json(stats_path, stats))

        # The browser's Blocked column reads these counts (AUDIT-05-6).
        session_manager = getattr(self, "session_manager", None)
        if session_manager is not None:
            # The state is on disk now, so a mark the run couldn't clear goes too.
            # Not for a session opened as interrupted, or a run Packer never got:
            # an edit doesn't write analysis_data.json.
            whole = session_path not in (
                getattr(self, "_unsaved_run", None), getattr(self, "_interrupted_run", None),
            )
            mark = {"analysis_saving": False} if whole else {}
            submit_or_run(
                queue, session_path, SESSION_INFO,
                lambda: session_manager.update_session_info(
                    session_path, {**session_state.order_counts(df), **mark}
                ),
            )

        # getattr: tests call this unbound on a plain namespace (see the queue note above).
        withdraw = getattr(self, "_withdraw_out_of_date_lists", None)
        if withdraw is not None:
            withdraw()

    def _withdraw_out_of_date_lists(self) -> None:
        """Withdraw the packing lists the frame on screen has made out of date (AUDIT-10-4, ADR 0019).

        A list records the packing fingerprint it was written from. When the frame's own
        fingerprint differs, the list no longer says what to pack: an unstarted one leaves the
        Packer's reach on the write queue, a started one is named so the operator checks it.
        Each list is reported once; generating it again records it afresh.
        """
        recorded = getattr(self, "_list_fingerprints", None)
        df = self.analysis_results_df
        if not recorded or not self.session_path or df is None:
            return
        current = report_jobs.packing_fingerprint(df)
        out_of_date = sorted(name for name, fp in recorded.items() if fp != current)
        if not out_of_date:
            return
        for name in out_of_date:
            del recorded[name]
        session_path = str(self.session_path)
        # A list already gone (withdrawn by a failed regeneration, or removed) has nothing to say.
        lists_dir = Path(session_path) / "packing_lists"
        out_of_date = [n for n in out_of_date if (lists_dir / f"{n}.json").exists()]
        if not out_of_date:
            return
        started = [n for n in out_of_date if (Path(session_path) / "packing" / n).exists()]
        unstarted = [n for n in out_of_date if n not in started]
        if unstarted:
            session_manager = getattr(self, "session_manager", None)

            def withdraw():
                report_jobs.withdraw_lists(session_path, unstarted)
                if session_manager is not None:
                    report_jobs.update_packing_list_statistics(session_manager, session_path)
                # False makes the queue report it: a list left in place is still the Packer's.
                return not any((lists_dir / f"{n}.json").exists() for n in unstarted)

            # The names are in the key: a pending withdrawal of other lists must not be replaced.
            kind = f"{PACKING_LISTS}:{', '.join(unstarted)}"
            submit_or_run(getattr(self, "write_queue", None), session_path, kind, withdraw)
            if hasattr(self, "session_browser"):
                self.session_browser.mark_dirty()
        if started:
            self._warn_lists_being_packed(started)
        if unstarted:
            # Beside the edit's own notice, which keeps its Undo.
            self.results_bridge.attach_note(
                out_of_date_message(unstarted, []), lambda text: toast(self, text, role="info")
            )

    def _warn_lists_being_packed(self, names: list[str]) -> None:
        """Stays until dismissed: someone is packing the old contents now."""
        banner = ErrorBanner.for_window(self)
        headline = _("Check with the packer")
        if banner is None or banner.isHidden() or banner.headline() != headline:
            self._lists_being_packed = set()
        self._lists_being_packed |= set(names)
        show_error(self, headline, out_of_date_message([], sorted(self._lists_being_packed)))

    def _on_session_write_failed(self, session_path: str, kind: str) -> None:
        """A background write failed (logged by the queue). On the GUI thread."""
        texts = {
            HISTORY: _("Fulfilment history wasn't saved. It's saved again with your next change."),
            INVENTORY_MEMORY: _("Inventory memory wasn't updated. It's updated again with your next change."),
        }
        if kind in texts:
            toast(self, texts[kind], role="info")
        elif kind.startswith(f"{PACKING_LISTS}:"):
            toast(self, withdraw_failed_message(kind.partition(":")[2]), role="info")

    def _load_session_analysis(self, session_path):
        """Load analysis data from session directory.

        Priority order:
        1. current_state.pkl (reflects the latest modifications)
        2. fulfillment_analysis.xlsx, then the legacy analysis_report.xlsx:
           the run's report, without later edits. Gated on analysis_data.json.
           current_state.xlsx is never read (AUDIT-07-H2).

        Args:
            session_path: Path to session directory (can be str or Path)

        Returns:
            True if loaded. False when there is no analysis to load: no
            current_state.pkl and no analysis_data.json, or an analysis_data.json
            with no report beside it.

        Raises:
            Exception: the analysis exists but can't be read: a corrupt pickle
                with no readable report to fall back on, or an unreadable
                report. load_existing_session shows the error; the session
                is not opened as empty.
        """
        session_path = Path(session_path)
        analysis_dir = session_path / "analysis"

        # Before the read: a write landing between the two makes the next
        # save refuse needlessly, never overwrite (ADR 0011).
        self._state_stamp = session_state.state_stamp(session_path)
        self._unsaved_change = None

        # Priority 1: Try loading from current_state.pkl
        pickle_error = None
        pkl_path = analysis_dir / "current_state.pkl"
        if pkl_path.exists():
            try:
                logger.info(f"Loading session state from pickle: {pkl_path}")
                self.analysis_results_df = pd.read_pickle(pkl_path)

                # Load statistics from JSON if available
                stats_path = analysis_dir / "analysis_stats.json"
                if stats_path.exists():
                    logger.info(f"Loading statistics from: {stats_path}")
                    with open(stats_path, "r", encoding="utf-8") as f:
                        self.analysis_stats = json.load(f)
                else:
                    # Recalculate if stats file missing
                    logger.info("Statistics file not found - recalculating")
                    self.analysis_stats = recalculate_statistics(
                        self.analysis_results_df
                    )

                logger.info(
                    f"Loaded {len(self.analysis_results_df)} rows from current_state.pkl"
                )
                return True

            except Exception as e:
                logger.warning(f"Failed to load pickle, trying the run's report: {e}")
                pickle_error = e
                # Not half-loaded: a raise below must leave no analysis behind.
                self.analysis_results_df = None

        # Priority 2: the run's report, fulfillment_analysis.xlsx (or the
        # legacy analysis_report.xlsx): the run's results, without later
        # edits. Not current_state.xlsx: it is no longer written, and an
        # old one can be older than the session's latest run (AUDIT-07-H2).
        # Check for analysis_data.json first (indicates analysis was completed)
        analysis_data_file = analysis_dir / "analysis_data.json"

        if not analysis_data_file.exists():
            logger.warning(f"Analysis data not found: {analysis_data_file}")
            if pickle_error is not None:
                raise pickle_error
            return False

        logger.info(f"Found analysis data: {analysis_data_file}")

        # Load the actual Excel report to get DataFrame
        report_file = analysis_dir / "fulfillment_analysis.xlsx"

        if not report_file.exists():
            # Try alternative name
            report_file = analysis_dir / "analysis_report.xlsx"

        if not report_file.exists():
            logger.warning(f"Analysis report not found: {report_file}")
            if pickle_error is not None:
                raise pickle_error
            return False

        logger.info(f"Loading analysis from original report: {report_file}")

        # Load DataFrame from Excel. A failure propagates: the analysis exists
        # but can't be read, and the caller says so.
        df = pd.read_excel(report_file, dtype={"Order_Number": str})
        if "Order_Number" in df.columns:
            df["Order_Number"] = numbers_if_lossless(df["Order_Number"])

        # Recalculate statistics (no saved stats for original report)
        self.analysis_stats = recalculate_statistics(df)
        self.analysis_results_df = df

        logger.info(f"Loaded {len(self.analysis_results_df)} rows from session")
        return True

    def _restore_session_inputs(self, session_path: str) -> None:
        """Point the stock path and slot at the file this session ran on.

        run_full_analysis stores both inputs in <session>/input/ under the
        names recorded in session_info.json. Without this, a resumed
        session had results but no stock_file_path, which left Add Product to
        Order greyed out with nothing on screen saying why. Only the stock
        file is restored -- see below for why the orders file is not.
        """
        # Stock only, deliberately. Restoring orders_file_path as well would
        # satisfy update_ui_state's has_orders and re-enable Run Analysis in a
        # resumed session -- and run_analysis reuses the open session_path, so
        # one click would overwrite that session's analysis state, discarding
        # the Add Product additions this very method exists to make reachable.
        # There is no confirm on that path. Owner's call, 2026-09-20.
        path = session_input_path(session_path, "stock")
        if path is not None:
            self.stock_file_path = str(path)
            # validate_file drives the slot into its loaded or invalid face and
            # is the same call the file pickers make.
            self.file_handler.validate_file("stock")
        self.file_handler.check_files_ready()

    def confirm_leaving_unsaved(self) -> bool:
        """True when leaving the open session loses nothing, or the loss is accepted (R2-2, R2-6).

        An unsaved change is saved again first: the server may be back.
        """
        if getattr(self, "in_test", False) is True:
            return self.trial.confirm_close()
        if not self.session_path:
            return True
        session = str(self.session_path)
        if self._unsaved_change == session:
            self.save_session_state()
        if self._unsaved_run == session:
            body = _(
                "This analysis wasn't saved completely. If you leave now, reopening the "
                "session may show the previous run, and Packer can't see this one."
            )
        elif self._unsaved_change == session:
            body = _("Your last change still can't be saved. If you leave now, it's lost.")
        else:
            return True
        return ConfirmDialog.ask(
            self, title=_("Leave without saving?"), body=body, verb=_("Leave without saving")
        )

    def _dismiss_unsaved_warnings(self) -> None:
        """Take down the banners that speak of work this window no longer holds."""
        banner = ErrorBanner.for_window(self)
        if banner is not None and banner.headline() in (
            _("Your last change wasn't saved"),
            _("This analysis wasn't saved"),
            _("The analysis finished with a problem"),
            _("The analysis didn't finish"),
        ):
            banner.dismiss()

    def _reset_session_state(self, wait: bool = True):
        """Forget the open session's orders, inputs, undo history and stamp.

        Every way into a session calls this first (AUDIT-05-2); without it the
        previous session's orders stayed loaded and exportable, and the next
        edit saved them into the new session. Leaves session_path to the
        caller.

        Waits up to 10 s for the background writes first, so the session
        being left has its history and memory on disk before another opens
        (AUDIT-07-H2). On timeout it carries on: the jobs still land, each on
        its own session. Tells the results page to forget its view state too.
        A client switch passes wait=False and flushes in its load worker instead (spec B2).
        """
        if wait:
            queue = getattr(self, "write_queue", None)
            if queue is not None and not queue.flush(timeout=10):
                logger.warning(f"Background writes still pending while switching sessions: {queue.pending()}")
        if getattr(self, "in_test", False) is True:
            self.trial.end()
        self.analysis_results_df = None
        self.analysis_stats = None
        self._include_shipped = None
        self.lot_table = None
        self._state_stamp = None
        self._unsaved_change = None
        self._unsaved_run = None
        self._interrupted_run = None
        self._dismiss_unsaved_warnings()
        self._list_fingerprints = {}
        self.orders_file_path = None
        self.stock_file_path = None
        self.orders_slot.clear()
        self.stock_slot.clear()
        if hasattr(self, "undo_manager"):
            self.undo_manager.reset_for_session()
        if hasattr(self, "results_bridge"):
            self.results_bridge.forget_view()
        self.order_desk.forget()
        if hasattr(self, "actions_handler"):
            self.actions_handler.close_export()
        self._update_all_views()

    def load_existing_session(self, session_path: str):
        """Open a past session: read it on a worker, then apply it on the UI thread.

        Returns before the session is applied (see run_session_job); callers wait.
        """
        if not self.confirm_leaving_unsaved():
            return
        self._open_session(session_path)

    def _open_session(self, session_path: str, then=None, must_exist: bool = False) -> bool:
        """load_existing_session without the question about unsaved work."""
        config = dict(self.active_profile_config or {})
        client = self.current_client_id
        extra = {"then": then, "must_exist": True} if must_exist else {}
        return self.run_session_job(
            lambda: self._read_session_for_open(session_path, config),
            lambda payload: self._on_session_read(client, session_path, payload, **extra),
            self._on_session_read_failed,
        )

    def open_client_session(self, client_id: str, session_path: str, then=None) -> None:
        """Open a session of any client: switch client if needed, then the session.

        Asks about unsaved work once. `then`, when given, runs after the session
        is applied and decides which page is shown. A client that doesn't load,
        another client picked meanwhile, or a session folder that is gone stops
        it: a session is never opened under the wrong client.
        """
        if self._analysis_running:
            toast(self, _("Wait for the analysis to finish, or cancel it on Setup."), role="info")
            return
        if self._pending_open and self._pending_open[0] == client_id == self.current_client_id:
            # Its load is already under way: only what to open changes.
            self._pending_open = (client_id, session_path, then)
            return
        if not self.confirm_leaving_unsaved():
            return
        self._pending_open = None
        if client_id == self.current_client_id and client_id == self._loaded_client_id:
            if not self._open_session(session_path, then, must_exist=True):
                toast(self, _("The session wasn't opened: the app was busy. Try again."), role="info")
            return
        self._pending_open = (client_id, session_path, then)
        # Announces nothing: announcing would ask about unsaved work again.
        self.command_bar.revert_to(client_id)
        self._switch_client(client_id)
        self.ui_manager._populate_overflow(self.command_bar)

    def _run_pending_open(self, client_id: str) -> None:
        pending, self._pending_open = self._pending_open, None
        if not (pending and pending[0] == client_id == self._loaded_client_id):
            return
        if pending[1] is None:  # a client only, then something to do with it
            pending[2]()
            return
        if not self._open_session(pending[1], pending[2], must_exist=True):
            toast(self, _("The session wasn't opened: the app was busy. Try again."), role="info")

    def open_from_today(self, client_id: str, session_path: str, action: str) -> None:
        """A Today row's button. Run analysis opens Setup and starts nothing."""
        page = {"run": 0, "tracking": 4}.get(action)
        then = None if page is None else (lambda: self.main_tabs.setCurrentIndex(page))
        if action == "export":
            then = self._open_export_from_today
        self.open_client_session(client_id, session_path, then)

    def _open_export_from_today(self) -> None:
        self.main_tabs.setCurrentIndex(1)
        self.actions_handler.close_export()  # opening an open panel would shut it
        self.actions_handler.open_export_panel()

    def open_from_reports(self, client_id: str, session_path: str) -> None:
        """A Reports row: open that session."""
        self.open_client_session(client_id, session_path)

    def compare_blocked(self) -> str:
        """Why Compare can't start a session now; "" when it can."""
        if self.in_test:
            return _("A test is open. Close it first.")
        if self._analysis_running:
            return _("Wait for the analysis to finish.")
        if not self.is_connected():
            return _("Server unreachable")
        if self._session_job is not None:
            return _("The app is busy.")
        return ""

    def new_session_from_compare(self, client_id: str, path: str, keys: list) -> None:
        """A new session of `client_id` with the missed orders as its orders file."""
        if self.compare_blocked():
            return

        def load() -> None:
            self.main_tabs.setCurrentIndex(0)
            # So Compare doesn't offer them again before this is analysed.
            try:
                shop_compare.write_taken(self.session_path, keys)
            except (OSError, ValueError):
                logger.exception("Noting the orders of %s", self.session_path)
            self.file_handler.load_export_files([path])

        def create() -> None:
            self.actions_handler.create_new_session(then=load)

        if client_id == self.current_client_id and client_id == self._loaded_client_id:
            create()
            return
        if not self.confirm_leaving_unsaved():
            return
        self._pending_open = (client_id, None, create)
        self.command_bar.revert_to(client_id)
        self._switch_client(client_id)
        self.ui_manager._populate_overflow(self.command_bar)

    def compare_with_shop(self, client_id: str, paths: list) -> None:
        """Reports, comparing `client_id` with these exports."""
        self.ui_manager._go_to_destination(UIManager.REPORTS_PAGE)
        if self.main_tabs.currentIndex() != UIManager.REPORTS_PAGE:
            return
        self.reports_page.show_compare(client_id, paths)
        self.raise_()
        self.activateWindow()

    def _on_client_picked(self, _client_id: str) -> None:
        """A client chosen on a screen that covers them all opens its sessions."""
        if self.main_tabs.currentIndex() in (UIManager.TODAY_PAGE, UIManager.REPORTS_PAGE):
            self.main_tabs.setCurrentIndex(2)

    def new_session_for(self, client_id: str) -> None:
        """A new session of the client named beside New session."""
        self._with_client(client_id, self.actions_handler.create_new_session)

    def open_client_sessions(self, client_id: str) -> None:
        """Browse, on this client's sessions."""
        self._with_client(client_id, lambda: self.main_tabs.setCurrentIndex(2))

    def _with_client(self, client_id: str, then) -> None:
        """Do `then` with `client_id` loaded, switching to it first if need be."""
        if self._analysis_running:
            toast(self, _("Wait for the analysis to finish, or cancel it on Setup."), role="info")
            return
        if self._pending_open and self._pending_open[0] == client_id == self.current_client_id:
            # Its load is already under way: a second one would drop what the
            # first one opens or creates.
            self._pending_open = (client_id, None, then)
            return
        if client_id == self.current_client_id and client_id == self._loaded_client_id:
            then()
            return
        if self.in_test:
            toast(self, _("That is off in a test. Close the test first."), role="info")
            return
        if not self.confirm_leaving_unsaved():
            return
        self._pending_open = (client_id, None, then)
        self.command_bar.revert_to(client_id)
        self._switch_client(client_id)
        self.ui_manager._populate_overflow(self.command_bar)

    def _read_session_for_open(self, session_path: str, config: dict) -> tuple:
        """Runs on a worker: land the pending writes, then read the session.

        Reads nothing from self but write_queue and session_manager. The analysis
        goes into a scratch namespace, which _on_session_read copies across.
        """
        queue = getattr(self, "write_queue", None)
        if queue is not None and not queue.flush(timeout=10):
            logger.warning(f"Background writes still pending while switching sessions: {queue.pending()}")
        session_info = self.session_manager.get_session_info(session_path)
        scratch = types.SimpleNamespace(analysis_results_df=None, analysis_stats=None, _state_stamp=None)
        loaded = False
        lot_table = None
        if session_info:
            loaded = MainWindow._load_session_analysis(scratch, session_path)
            if loaded:
                lot_table = core.session_lot_table(session_path, config)
        return session_info, loaded, scratch, lot_table

    def _on_session_read(
        self, client: str, session_path: str, payload: tuple, then=None, must_exist=False
    ):
        """UI thread: apply an opened session, unless the client changed while it was read."""
        if client != self.current_client_id:
            logger.info(f"Session open dropped: the client changed while reading {session_path}")
            return
        session_info, loaded, scratch, lot_table = payload
        if must_exist and not session_info:
            show_error(
                self,
                _("The session wasn't opened"),
                _("Its folder is gone or can't be read. Refresh the list."),
            )
            return

        try:
            # The read flushed the pending writes already, so do not wait again.
            self._reset_session_state(wait=False)
            # Set as current session
            self.session_path = session_path
            session_name = os.path.basename(session_path)
            # Resuming a past session is the second way into SESSION; the
            # first is creating one. Both have to say so, or the bar shows
            # New Session while a session is open. Spec §3.1.
            self.command_bar.set_state(BarState.SESSION)
            # Before the analysis loads: a session without one must not keep
            # the previous session's chips.
            self.ui_manager.update_session_chips()

            # Reload undo history for this session
            if hasattr(self, "undo_manager"):
                self.undo_manager.reload_session_history()

            # Update session info labels
            self.update_session_info_label()

            self._list_fingerprints = report_jobs.recorded_fingerprints(session_info)

            if session_info:
                self._restore_session_inputs(session_path)
                self._state_stamp = scratch._state_stamp
                self._unsaved_change = None

                if loaded:
                    self.analysis_results_df = scratch.analysis_results_df
                    self.analysis_stats = scratch.analysis_stats
                    self.lot_table = lot_table
                    # Analysis loaded successfully; a session saved by an older
                    # build may hold a drifted Final_Stock (ADR 0010).
                    self.analysis_results_df = with_stock_left(self.analysis_results_df)
                    self._update_all_views()

                    # Auto-switch to Analysis Results, once it has painted them
                    if then is None:
                        self.show_results_when_painted()

                    self.log_activity("Session", f"Loaded session: {session_name}")
                    # On Results itself: the switch above may not have happened
                    # yet, and the router would draw it on the page being left.
                    self.results_bridge.raise_toast(
                        _(
                            "Session {session_name} opened · {count} orders",
                            session_name=session_name,
                            count=self.analysis_results_df["Order_Number"].nunique(),
                        )
                    )
                else:
                    # Session exists but no analysis yet: Setup is where its
                    # files and Run analysis are (phase 4 spec section 7).
                    if then is None:
                        self.main_tabs.setCurrentIndex(0)
                    self.log_activity(
                        "Session", f"Opened session (no analysis): {session_name}"
                    )
                    toast(
                        self,
                        _(
                            "Session {session_name} opened. Run an analysis to see results.",
                            session_name=session_name,
                        ),
                        role="info",
                    )

                if then is not None:
                    then()

                # An edit writes memory past this window's copy: without this
                # Setup names the session of the last client load.
                self.sync_inventory_memory()
                # Update UI state
                self.update_ui_state()

                if session_info.get("analysis_saving"):
                    self._interrupted_run = str(session_path)
                    show_error(
                        self,
                        _("This analysis wasn't saved"),
                        _("The last run of this session didn't finish saving. If another "
                          "PC is running it now, wait and reopen. If not, run the analysis again."),
                    )

        except Exception:
            logger.exception("Failed to load session")
            show_error(self, _("The session wasn't loaded"), _("Details are in Logs."))

    def _on_session_read_failed(self, error):
        """The read raised on the worker: keep the session that was open."""
        logger.error("Failed to load session:\n%s", error[2])
        show_error(self, _("The session wasn't loaded"), _("Details are in Logs."))

    def _update_all_views(self):
        """Central slot to refresh every view after `analysis_results_df` changes.

        Statistics are recalculated here; the results document folds the line
        frame to orders and KPI numbers itself (gui/orders_view.py), so one
        push is the whole refresh. Lots and order-level columns are re-derived
        first (core.with_order_fields, ADR 0015).
        """
        if self.analysis_results_df is not None and not self.analysis_results_df.empty:
            # Lots and order-level columns follow every edit, undo and open
            # (ADR 0015). A failure must not stop the refresh.
            try:
                self.analysis_results_df = core.with_order_fields(
                    self.analysis_results_df,
                    self.active_profile_config,
                    getattr(self, "lot_table", None),
                )
            except Exception:
                logger.exception("Failed to re-derive order fields")
            # The run's self-check is not derivable from the frame: carry it.
            self_check = (self.analysis_stats or {}).get("self_check")
            try:
                self.analysis_stats = recalculate_statistics(self.analysis_results_df)
                if self_check is not None:
                    self.analysis_stats["self_check"] = self_check
            except Exception:
                logger.exception("Failed to recalculate statistics")
                self.analysis_stats = None
        else:
            self.analysis_stats = None

        try:
            self.results_bridge.set_orders(
                self.analysis_results_df,
                checks=(self.analysis_stats or {}).get("self_check"),
            )
        except Exception:
            logger.exception("Failed to refresh the results document")
        try:
            self.order_desk.orders_changed()
        except Exception:
            logger.exception("Failed to refresh the order panel")
        try:
            if hasattr(self, "actions_handler"):
                self.actions_handler.refresh_export()
        except Exception:
            logger.exception("Failed to refresh the export panel")
        finally:
            # Never skipped: a failed push must not leave the window stuck busy.
            self.ui_manager.set_ui_busy(False)

    def _on_analysis_mode_changed(self, name: str):
        """Save the allocation strategy when the Setup page's radio cards change it."""
        if not self.current_client_id:
            return
        mode = "fifo" if name == "fifo" else "multi_first"
        try:
            # Over the file as it is now, not this PC's copy (AUDIT-07-H1).
            self.active_profile_config = self.profile_manager.update_shopify_config(
                self.current_client_id, lambda config: config.update(analysis_mode=mode)
            )
            logger.debug(
                f"Saved analysis_mode={mode!r} for CLIENT_{self.current_client_id}"
            )
        except Exception:
            logger.exception("Failed to save analysis_mode")
            toast(
                self,
                _("The analysis mode wasn't saved. Details are in Logs."),
                role="error",
            )
        self.ui_manager.refresh_setup()

    def log_activity(self, op_type, desc):
        """Records an operator action in the Logs destination.

        Signature is unchanged on purpose: actions_handler calls this from
        ten places and none of them should have to know the widget changed.

        Args:
            op_type (str): The type of operation (e.g., "Session", "Analysis").
            desc (str): A description of the activity.
        """
        self.logs_widget.append(LogEntry.activity(op_type, desc), ACTIVITY)

    def _flush_writes_before_close(self) -> None:
        """Wait for the background writes; ask if the server is slow (AUDIT-07-H2)."""
        queue = getattr(self, "write_queue", None)
        if queue is None:
            return
        while not queue.flush(timeout=10):
            confirm = ConfirmDialog(
                self,
                title=_("Still saving this session"),
                body=_("History and stock memory are still being written to the server. If you "
                       "close now, they're written the next time this session is saved."),
                verb=_("Close anyway"),
            )
            # Cancel waits: say so on the button.
            confirm.cancel_button.setText(_("Keep waiting"))
            if confirm.exec():
                logger.error(f"Closed with background writes pending: {queue.pending()}")
                return

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._job_overlay.setGeometry(self.rect())

    def closeEvent(self, event):
        """Handles the application window being closed.

        Saves the current analysis DataFrame and visible columns to a session
        pickle file, allowing the user to restore their work later.

        Args:
            event: The close event.
        """
        from shared.theme import save_window_geometry

        # Closing mid-export would lose the files not written yet, the barcode
        # labels above all: finish first, then close.
        if self.actions_handler.reports_running():
            self.actions_handler.close_when_written()
            event.ignore()
            return

        if not self.confirm_leaving_unsaved():
            event.ignore()
            return

        try:
            save_window_geometry(self, self._geometry_settings)
        except Exception as e:
            logger.warning(f"Failed to save window geometry: {e}")
        # A closed window must not leave the cursor overridden or input blocked app-wide.
        self._end_session_job()
        self.today_page.stop()
        self.reports_page.stop()
        if self._order_finder is not None:
            self._order_finder.stop()
        self.ui_manager.shutdown_site_browser()
        # Session data is now managed by SessionManager on the server
        # No need to save local session files
        self._flush_writes_before_close()
        # Give background workers (e.g. stats recording) a bounded window to
        # finish their network I/O so closing right after an analysis run
        # doesn't kill a write mid-flight -- bounded so a hung write can't
        # hang shutdown.
        self.threadpool.waitForDone(2000)
        # waitForDone only waits for the worker threads themselves to return;
        # it doesn't pump the event loop, so a result signal a worker already
        # queued (e.g. on_client_changed's client-load) is still sitting
        # undelivered. Deliver it now, while self and its children are still
        # alive, instead of leaving it to fire later against a torn-down
        # window (surfaced as "libshiboken: ... already deleted" in tests
        # that switch clients and close in the same run).
        QApplication.processEvents()
        event.accept()


if __name__ == "__main__":
    if "pytest" in sys.modules or os.environ.get("CI"):
        QApplication.setPlatform("offscreen")
    app = QApplication(sys.argv)
    window = MainWindow()
    if QApplication.platformName() != "offscreen":
        window.show()
        sys.exit(app.exec())
    else:
        print("Running in offscreen mode for verification.")
