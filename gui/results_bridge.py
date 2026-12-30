"""The bridge: the one object the web tier talks to (ADR 0001, roadmap 9.12).

Every message is its own named member, never a generic send(kind, data).
State Python owns crosses as a notify Property, so a page that connects late
still reads the current value with no handshake; what JS reports crosses as a
Slot. Channel members are camelCase because JS calls them.

The full catalogue, and which bundle adds each member, is section 5.2 of
docs/superpowers/specs/2026-09-11-phase9-bundle11-seam-design.md, as amended
by Bundle 12 (docs/superpowers/specs/2026-09-11-phase9-bundle12-results-doc-design.md
section 5) and Bundle 13
(docs/superpowers/specs/2026-09-11-phase9-bundle13-pane-columns-design.md
section 4). Add a member there before adding it here. Phase 2 added
`openColumnMapping` (docs/superpowers/specs/2026-10-01-ui-refresh-phase2-results-kit-design.md section 6.3).
The theme and the toast are PageBridge's (gui/web_page.py), shared with every other page's bridge.
"""

import logging

from PySide6.QtCore import Property, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWebEngineWidgets import QWebEngineView

from gui.orders_view import (
    ORDER_KEY,
    ORDER_LEVEL_COLUMNS,
    classify_columns,
    order_payload,
    results_summary,
)
from gui.web_page import THEME_MARKER, WEB_DIR, PageBridge, mount_page  # noqa: F401
from shared.i18n import _
from shopify_tool import self_check as sc
from shopify_tool.short_skus import short_skus, unlisted_blockers

# THEME_MARKER and WEB_DIR are re-exported: tests and tools import them here.
logger = logging.getLogger(__name__)

PAGE = WEB_DIR / "results.html"
CHANNEL_NAME = "results"


def normalize_column_settings(raw) -> dict:
    """A stored column layout, made safe to hand to the page (Bundle 13 §3.2).

    Python stores names only: titles, groups, defaults and pinning are the
    page's (columns.js). None means "use the page's default".
    """
    raw = raw if isinstance(raw, dict) else {}

    def names(value):
        if not isinstance(value, list):
            return None
        return list(dict.fromkeys(v for v in value if isinstance(v, str)))

    return {
        "order": names(raw.get("order")),
        "visible": names(raw.get("visible")),
        "auto_hide_empty": bool(raw.get("auto_hide_empty", False)),
    }


def normalize_views(raw) -> list[dict]:
    """A client's stored filter views, made safe to hand to the page."""
    views = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not str(item.get("name") or "").strip():
            continue
        status = item.get("status")
        view = {
            "name": str(item["name"]).strip(),
            "status": status if status in ("fulfillable", "blocked") else "",
        }
        for key in ("courier", "tag", "flag"):
            value = item.get(key)
            view[key] = [str(v) for v in value] if isinstance(value, list) else []
        views.append(view)
    return views


def checks_view(self_check: dict) -> dict:
    """The Results page's one line about the last run's self-check, and its details."""
    words = {
        sc.LINES_MISMATCH: _("Lines in the result do not match the orders file, by order"),
        sc.NEGATIVE_STOCK_LEFT: _("Stock left is below zero, by SKU"),
        sc.OVER_ALLOCATED: _("More units given out than the stock file has, by SKU"),
        sc.UNCOVERED_ORDER: _("Marked Ready without stock for every line, by order"),
        sc.NOT_CHECKED: _("The self-check could not run. Send the log to support."),
        sc.BLANK_STOCK: _("Stock cell blank or not a number, read as 0, by SKU"),
        sc.NEGATIVE_STOCK: _("Stock below zero in the stock file, by SKU"),
        sc.DUPLICATE_SET: _("Set defined twice, the last one used"),
        sc.SET_CYCLE: _("Set that contains itself through another set, not expanded there"),
        sc.SET_COMPONENT: _("Set with a component that has no SKU or quantity, component skipped"),
        sc.BAD_REGEX: _("Rule with an invalid pattern, it matches nothing"),
    }

    def line(item: dict) -> str:
        text = words.get(item.get("code"), item.get("code", ""))
        if not item.get("count"):
            return text
        shown = ", ".join(item.get("examples") or [])
        if item["count"] > len(item.get("examples") or []):
            shown += ", …"
        return f"{text}: {item['count']} ({shown})"

    failed = self_check.get("failed") or []
    warnings = self_check.get("warnings") or []
    if failed:
        title = _("Checks failed: {count}", count=len(failed))
    else:
        title = _("Checks passed")
    if warnings:
        title = _("{checks} · data warnings: {count}", checks=title, count=len(warnings))
    extra = {}
    shipped = self_check.get("shipped")
    if shipped:
        if shipped["lines"] and shipped.get("counted"):
            title = _("{checks} · already shipped, counted: {count}", checks=title, count=shipped["lines"])
        elif shipped["lines"]:
            title = _("{checks} · already shipped, left out: {count}", checks=title, count=shipped["lines"])
        if shipped["partial"]:
            title = _("{checks} · partly shipped orders: {count}", checks=title, count=len(shipped["partial"]))
        extra["notes"] = _shipped_notes(shipped)
    return {
        "tone": "danger" if failed else "success",
        "title": title,
        "failed": [line(item) for item in failed],
        "warnings": [line(item) for item in warnings],
        **extra,
    }


def _shipped_notes(shipped: dict) -> list[str]:
    """Every order named: a left out line must never hide behind an ellipsis."""
    notes = [
        _("{order}: check how many to send, a line is partly shipped", order=order)
        for order in shipped["partial"]
    ]
    whole = sum(1 for entry in shipped["orders"] if entry["all"])
    if shipped.get("counted") and shipped["lines"]:
        notes.insert(0, _("Items already fulfilled in Shopify are included. "
                          "Check they were not sent before packing."))
    elif whole:
        notes.insert(0, _("Fulfilled orders left out: {count}. Turn on Count already shipped "
                          "items on Setup to bring them in.", count=whole))
    for entry in shipped["orders"]:
        items = ", ".join(entry["items"])
        if shipped.get("counted"):
            notes.append(_("{order}: already shipped, counted ({items})", order=entry["order"], items=items))
        elif entry["all"]:
            notes.append(_("{order}: not in the results, all of it is shipped ({items})",
                           order=entry["order"], items=items))
        else:
            notes.append(_("{order}: left out, already shipped: {items}", order=entry["order"], items=items))
    return notes


class ResultsBridge(PageBridge):
    """The results document's one channel object (Bundles 11 and 12)."""

    ordersChanged = Signal()
    analysedChanged = Signal()
    summaryChanged = Signal()
    exportEnabledChanged = Signal()
    columnsChanged = Signal()
    tagCategoriesChanged = Signal()
    sessionEpochChanged = Signal()
    focusOrderChanged = Signal()
    # JS-facing: Ctrl+F in the Qt window focuses the page's search field.
    focusSearchRequested = Signal()
    # Python-facing. JS reports through the slots below and never connects to
    # these, so nothing it sends can echo back into the page.
    selectionChanged = Signal(list)
    exportRequested = Signal()
    screenMenuRequested = Signal()
    # Python-facing (Bundle 13): the pane's verbs and the column layout.
    holdRequested = Signal(str)
    fulfillRequested = Signal(str)
    excludeRequested = Signal(str)
    lineRemovalRequested = Signal(str, int, str)
    lineQuantityChangeRequested = Signal(str, int, str, int)
    tagAddRequested = Signal(str, str)
    tagRemovalRequested = Signal(str, str)
    columnSettingsChanged = Signal(dict)
    undoAvailableChanged = Signal()
    viewsChanged = Signal()
    catalogChanged = Signal()
    skusChanged = Signal()
    exportPanelChanged = Signal()
    trialChanged = Signal()
    # Python-facing: the test session's stock panel.
    testStockTyped = Signal(str, str)
    testRunRequested = Signal()
    testBackRequested = Signal()
    # Python-facing: the export panel's controls.
    exportCloseRequested = Signal()
    exportTickRequested = Signal(str, int, bool)
    exportWriteoffRequested = Signal(str)
    exportLabelsRequested = Signal(bool)
    exportRunRequested = Signal()
    # Python-facing: the side panel's Add product box and the saved views.
    catalogRequested = Signal()
    productAddRequested = Signal(str, str, int)
    viewSaveRequested = Signal(dict)
    viewDeleteRequested = Signal(str)
    # Python-facing: the order panel beside the shop page (gui/order_desk.py).
    openShopRequested = Signal(str, list)
    openTrackingRequested = Signal(str, str, list)
    # Python-facing (Bundle 14): the selection bar's verbs. Named bulk* so
    # nothing collides with Bundle 13's singular pane signals.
    bulkStatusRequested = Signal(list, bool)
    bulkTagAddRequested = Signal(list, str)
    bulkTagRemovalRequested = Signal(list, str)
    bulkExcludeRequested = Signal(list)
    bulkSkuRemovalRequested = Signal(list, str)
    bulkOrderRemovalRequested = Signal(list, str)
    bulkExportRequested = Signal(list, str)
    undoRequested = Signal()
    # Python-facing (phase 2): the KPI hint's link to the column mappings.
    columnMappingRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._orders: list = []
        self._summary: dict = {}
        self._export_enabled = False
        self._analysed = False
        self._selection: list[str] = []
        self._columns: dict = {**normalize_column_settings(None), "extras": []}
        self._tag_categories: dict = {}
        self._undo_available = False
        self._session_epoch = 0
        self._focus_order: dict = {}
        self._views: list = []
        self._catalog: list = []
        self._skus: dict = {}
        self._export_panel: dict = {}
        self._trial: dict = {}
        self._note = ""
        self._marker = None

    def set_marker(self, marker) -> None:
        """`marker(orders)` writes the ticks and tracking onto each entry."""
        self._marker = marker

    def _mark(self) -> None:
        if self._marker is None:
            return
        try:
            self._marker(self._orders)
        except Exception:
            logger.exception("Reading the ticks and tracking failed")

    def restamp(self) -> None:
        """Read the marks again; redraw only when they changed."""
        if self._marker is None:
            return
        before = [dict(o) for o in self._orders]
        self._mark()
        if self._orders != before:
            self.ordersChanged.emit()

    def attach_note(self, note: str, show) -> None:
        """Add `note` to the next notice raised before control returns to Qt.

        The page shows one notice at a time, and an edit raises its own after
        saving: a warning from the save would be replaced at once. With no
        notice to join, `show` gets the note on its own.
        """
        self._note = f"{self._note} {note}".strip()

        def alone():
            note, self._note = self._note, ""
            if note:
                show(note)

        QTimer.singleShot(0, self, alone)

    def raise_toast(self, message: str, undoable: bool = False) -> None:
        note, self._note = self._note, ""
        super().raise_toast(f"{message} {note}".strip(), undoable)

    # --- out: Python -> JS -------------------------------------------------

    def _get_orders(self) -> list:
        return self._orders

    orders = Property("QVariantList", _get_orders, notify=ordersChanged)

    def _get_analysed(self) -> bool:
        return self._analysed

    # True with no orders too: a run emptied by removals is not one that never ran.
    analysed = Property(bool, _get_analysed, notify=analysedChanged)

    def _get_summary(self) -> dict:
        return self._summary

    summary = Property("QVariantMap", _get_summary, notify=summaryChanged)

    def _get_export_enabled(self) -> bool:
        return self._export_enabled

    exportEnabled = Property(bool, _get_export_enabled, notify=exportEnabledChanged)

    def _get_columns(self) -> dict:
        return self._columns

    columns = Property("QVariantMap", _get_columns, notify=columnsChanged)

    def _get_tag_categories(self) -> dict:
        return self._tag_categories

    tagCategories = Property(
        "QVariantMap", _get_tag_categories, notify=tagCategoriesChanged
    )

    def _get_undo_available(self) -> bool:
        return self._undo_available

    undoAvailable = Property(bool, _get_undo_available, notify=undoAvailableChanged)

    def _get_session_epoch(self) -> int:
        return self._session_epoch

    # Goes up when a different session opens: the page forgets its view state.
    sessionEpoch = Property(int, _get_session_epoch, notify=sessionEpochChanged)

    def _get_focus_order(self) -> dict:
        return self._focus_order

    focusOrder = Property("QVariantMap", _get_focus_order, notify=focusOrderChanged)

    def focus_order(self, order_number: str) -> None:
        """Put the cursor on an order. A property, so it arrives with the orders
        it names; `seq` makes asking for the same one again a change.
        """
        self._focus_order = {"number": order_number, "seq": self._focus_order.get("seq", 0) + 1}
        self.focusOrderChanged.emit()

    def _get_views(self) -> list:
        return self._views

    views = Property("QVariantList", _get_views, notify=viewsChanged)

    def _get_catalog(self) -> list:
        return self._catalog

    # The stock file's products, read when the Add product box opens.
    catalog = Property("QVariantList", _get_catalog, notify=catalogChanged)

    def _get_skus(self) -> dict:
        return self._skus

    # {"rows": [...]} for the Short SKUs tab; {} without stock numbers, no tab.
    skus = Property("QVariantMap", _get_skus, notify=skusChanged)

    def _get_export_panel(self) -> dict:
        return self._export_panel

    # gui/export_state.panel_payload, or {} while the panel is closed.
    exportPanel = Property("QVariantMap", _get_export_panel, notify=exportPanelChanged)

    def _get_trial(self) -> dict:
        return self._trial

    # gui/trial_session's payload, or {} outside a test session.
    trial = Property("QVariantMap", _get_trial, notify=trialChanged)

    # --- in: JS -> Python --------------------------------------------------

    @Slot()
    def requestCatalog(self) -> None:
        self.catalogRequested.emit()

    @Slot(str, str, int)
    def addProduct(self, order_number, sku, quantity) -> None:
        self.productAddRequested.emit(str(order_number), str(sku), int(quantity))

    @Slot("QVariantMap")
    def saveView(self, view) -> None:
        clean = normalize_views([dict(view or {})])
        if clean:
            self.viewSaveRequested.emit(clean[0])

    @Slot(str)
    def deleteView(self, name) -> None:
        self.viewDeleteRequested.emit(str(name))

    @Slot("QVariantList")
    def setSelection(self, order_numbers) -> None:
        selection = [str(n) for n in order_numbers]
        if selection == self._selection:
            return
        self._selection = selection
        self.selectionChanged.emit(selection)

    @Slot(str, str)
    def setTestStock(self, sku, text) -> None:
        self.testStockTyped.emit(str(sku), str(text))

    @Slot()
    def runTest(self) -> None:
        self.testRunRequested.emit()

    @Slot()
    def resetTestStock(self) -> None:
        self.testBackRequested.emit()

    @Slot(str, "QVariantList")
    def openInShop(self, order_number, walk) -> None:
        self.openShopRequested.emit(str(order_number), _orders(walk))

    @Slot(str, str, "QVariantList")
    def openTracking(self, order_number, tracking, walk) -> None:
        self.openTrackingRequested.emit(str(order_number), str(tracking), _orders(walk))

    @Slot()
    def openExport(self) -> None:
        self.exportRequested.emit()

    @Slot()
    def closeExport(self) -> None:
        self.exportCloseRequested.emit()

    @Slot(str, int, bool)
    def setExportTick(self, kind, index, on) -> None:
        self.exportTickRequested.emit(str(kind), int(index), bool(on))

    @Slot(str)
    def setExportWriteoff(self, mode) -> None:
        self.exportWriteoffRequested.emit(str(mode))

    @Slot(bool)
    def setExportLabels(self, on) -> None:
        self.exportLabelsRequested.emit(bool(on))

    @Slot()
    def runExport(self) -> None:
        self.exportRunRequested.emit()

    @Slot()
    def openScreenMenu(self) -> None:
        self.screenMenuRequested.emit()

    @Slot()
    def openColumnMapping(self) -> None:
        self.columnMappingRequested.emit()

    @Slot(str)
    def holdOrder(self, order_number) -> None:
        self.holdRequested.emit(str(order_number))

    @Slot(str)
    def fulfillOrder(self, order_number) -> None:
        self.fulfillRequested.emit(str(order_number))

    @Slot(str)
    def excludeOrder(self, order_number) -> None:
        self.excludeRequested.emit(str(order_number))

    @Slot(str, int, str)
    def removeLine(self, order_number, line_index, sku) -> None:
        self.lineRemovalRequested.emit(str(order_number), int(line_index), str(sku))

    @Slot(str, int, str, int)
    def changeLineQuantity(self, order_number, line_index, sku, quantity) -> None:
        self.lineQuantityChangeRequested.emit(
            str(order_number), int(line_index), str(sku), int(quantity)
        )

    @Slot(str, str)
    def addOrderTag(self, order_number, tag) -> None:
        self.tagAddRequested.emit(str(order_number), str(tag))

    @Slot(str, str)
    def removeOrderTag(self, order_number, tag) -> None:
        self.tagRemovalRequested.emit(str(order_number), str(tag))

    @Slot(str)
    def copyText(self, text) -> None:
        # navigator.clipboard is not dependable under the page's file:// base.
        QGuiApplication.clipboard().setText(str(text))

    @Slot("QVariantList")
    def setColumnOrder(self, names) -> None:
        self._store_columns(order=names)

    @Slot("QVariantList")
    def setVisibleColumns(self, names) -> None:
        self._store_columns(visible=names)

    @Slot()
    def resetColumns(self) -> None:
        self._store_columns(order=None, visible=None)

    @Slot(bool)
    def setAutoHideEmpty(self, on) -> None:
        self._store_columns(auto_hide_empty=bool(on))

    EXPORT_FORMATS = ("xlsx", "csv")

    @Slot("QVariantList", bool)
    def setStatus(self, order_numbers, fulfillable) -> None:
        self.bulkStatusRequested.emit(_orders(order_numbers), bool(fulfillable))

    @Slot("QVariantList", str)
    def addTag(self, order_numbers, tag) -> None:
        self.bulkTagAddRequested.emit(_orders(order_numbers), str(tag))

    @Slot("QVariantList", str)
    def removeTag(self, order_numbers, tag) -> None:
        self.bulkTagRemovalRequested.emit(_orders(order_numbers), str(tag))

    @Slot("QVariantList")
    def excludeOrders(self, order_numbers) -> None:
        self.bulkExcludeRequested.emit(_orders(order_numbers))

    @Slot("QVariantList", str)
    def removeSkuFromOrders(self, order_numbers, sku) -> None:
        self.bulkSkuRemovalRequested.emit(_orders(order_numbers), str(sku))

    @Slot("QVariantList", str)
    def removeOrdersWithSku(self, order_numbers, sku) -> None:
        self.bulkOrderRemovalRequested.emit(_orders(order_numbers), str(sku))

    @Slot("QVariantList", str)
    def exportSelection(self, order_numbers, fmt) -> None:
        # A format, not a verb: §5.1's ban is on a string that selects
        # behaviour, and an unknown one is dropped rather than guessed.
        if str(fmt) not in self.EXPORT_FORMATS:
            return
        self.bulkExportRequested.emit(_orders(order_numbers), str(fmt))

    @Slot()
    def undo(self) -> None:
        self.undoRequested.emit()

    def _store_columns(self, **changes) -> None:
        stored = normalize_column_settings({**self._columns, **changes})
        self._columns = {**stored, "extras": self._columns["extras"]}
        self.columnsChanged.emit()
        self.columnSettingsChanged.emit(stored)

    # --- Python-facing API -------------------------------------------------

    def selection(self) -> list[str]:
        return list(self._selection)

    def forget_view(self) -> None:
        """Tell the page a different session is opening.

        The page owns its search, filters, sort and selection (ADR 0005), so
        only it can drop them; left alone they carry into the next session,
        which can then open on "no orders match".
        """
        self._session_epoch += 1
        self.sessionEpochChanged.emit()

    def set_orders(self, df, checks=None) -> None:
        """Push the session: the order payload and the KPI numbers, together.

        `checks` is the run's stats["self_check"], absent for sessions analysed
        before there was one.
        """
        self._orders = order_payload(df)
        self._mark()
        self._summary = results_summary(df)
        rows = short_skus(df, self._orders)
        self._skus = {} if rows is None else {"rows": rows, "unlisted": unlisted_blockers(df, self._orders)}
        if self._summary and checks is not None:
            self._summary["checks"] = checks_view(checks)
        extras = []
        if df is not None and not df.empty and ORDER_KEY in df.columns:
            order_level, _ = classify_columns(df)
            extras = [c for c in order_level if c not in ORDER_LEVEL_COLUMNS]
        if extras != self._columns["extras"]:
            self._columns = {**self._columns, "extras": extras}
            self.columnsChanged.emit()
        self._analysed = df is not None and "Order_Number" in df.columns
        self.analysedChanged.emit()
        self.summaryChanged.emit()
        # Before the orders: the page draws once, on ordersChanged.
        self.skusChanged.emit()
        self.ordersChanged.emit()

    def set_trial(self, payload: dict) -> None:
        if payload == self._trial:
            return
        self._trial = payload
        self.trialChanged.emit()

    def set_export_panel(self, payload: dict) -> None:
        self._export_panel = payload
        self.exportPanelChanged.emit()

    def set_export_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._export_enabled:
            return
        self._export_enabled = enabled
        self.exportEnabledChanged.emit()

    def set_column_settings(self, raw) -> None:
        self._columns = {
            **normalize_column_settings(raw),
            "extras": self._columns["extras"],
        }
        self.columnsChanged.emit()

    def set_views(self, views) -> None:
        self._views = normalize_views(views)
        self.viewsChanged.emit()

    def set_catalog(self, catalog: list) -> None:
        self._catalog = list(catalog)
        self.catalogChanged.emit()

    def set_tag_categories(self, categories: dict) -> None:
        self._tag_categories = dict(categories or {})
        self.tagCategoriesChanged.emit()

    def set_undo_available(self, available: bool) -> None:
        available = bool(available)
        if available == self._undo_available:
            return
        self._undo_available = available
        self.undoAvailableChanged.emit()


def _orders(raw) -> list[str]:
    """Order numbers as JS sent them, made str and deduplicated in order."""
    return list(dict.fromkeys(str(n) for n in (raw or [])))


def mount_results_page(view: QWebEngineView) -> ResultsBridge:
    """Load the results page into `view` and return the bridge it talks to."""
    bridge = ResultsBridge(view)
    mount_page(view, bridge, PAGE, CHANNEL_NAME)
    return bridge
