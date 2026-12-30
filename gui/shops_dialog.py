"""One client's shops: where they are and what to count (ADR 0026).

A window of its own, not a modal dialog, so the sign-in window can be used
beside it. A client change closes it. gui/web/shops.js draws it from
gui/shops_state.py.
"""

import logging

from PySide6.QtCore import Property, Qt, Signal, Slot
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QVBoxLayout, QWidget

from gui.components.error_banner import show_error
from gui.shop_counts import REASONS, admin_address
from gui.shops_state import ShopDraft
from gui.web_page import WEB_DIR, PageBridge, mount_page
from shared.i18n import _
from shopify_tool import client_sites, shops

logger = logging.getLogger(__name__)

PAGE = WEB_DIR / "shops.html"
CHANNEL_NAME = "shops"


class ShopsChanged(Exception):
    """Another PC saved the shops after this window read them."""


class ShopsBridge(PageBridge):
    """What the page is told (state) and what it may ask for."""

    stateChanged = Signal()
    editRequested = Signal(str, list)
    testRequested = Signal()
    signInRequested = Signal()
    saveRequested = Signal()
    closeRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._state: dict = {}

    def _get_state(self) -> dict:
        return self._state

    state = Property("QVariant", _get_state, notify=stateChanged)

    def set_state(self, state: dict) -> None:
        self._state = state
        self.stateChanged.emit()

    @Slot(str, "QVariant")
    def edit(self, action, args) -> None:
        if isinstance(args, list):
            self.editRequested.emit(str(action), args)

    @Slot()
    def testRead(self) -> None:
        self.testRequested.emit()

    @Slot()
    def signIn(self) -> None:
        self.signInRequested.emit()

    @Slot()
    def save(self) -> None:
        self.saveRequested.emit()

    @Slot()
    def closeWindow(self) -> None:
        self.closeRequested.emit()


class ShopsWindow(QWidget):
    saved = Signal()
    signInRequested = Signal(str, str)  # client id, address

    def __init__(self, parent, profile_manager, client_id: str, reader) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.profile_manager = profile_manager
        self.client_id = client_id
        self.reader = reader
        config = profile_manager.load_client_config(client_id)
        if config is None:
            raise RuntimeError(f"No client config for CLIENT_{client_id}")
        self.profile_key = client_sites.profile_key(client_id, config)
        self._read_as = config.get(shops.CONFIG_KEY)  # to notice another PC's save
        self.setWindowTitle(_("Shops: {client}", client=config.get("client_name") or client_id))
        self.resize(1040, 640)

        self.drafts = [ShopDraft(shop) for shop in shops.saved_shops(config)] or [ShopDraft({})]
        self.current = 0
        self.error = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.view = QWebEngineView(self)
        layout.addWidget(self.view)
        self.view.setFocus()  # Esc works before anything is clicked
        self.bridge = ShopsBridge(self.view)
        mount_page(self.view, self.bridge, PAGE, CHANNEL_NAME)
        self.bridge.editRequested.connect(self.apply)
        self.bridge.testRequested.connect(self.test_read)
        self.bridge.signInRequested.connect(self.sign_in)
        self.bridge.saveRequested.connect(self.save)
        self.bridge.closeRequested.connect(self.close)
        self._push()

    def draft(self) -> ShopDraft | None:
        return self.drafts[self.current] if 0 <= self.current < len(self.drafts) else None

    def state(self) -> dict:
        draft = self.draft()
        return {
            "shops": [
                {"name": d.name or _("New shop"), "kind": dict(shops.TYPES)[d.kind]}
                for d in self.drafts
            ],
            "current": self.current,
            "shop": draft.view() if draft else None,
            "error": self.error,
        }

    def _push(self) -> None:
        self.bridge.set_state(self.state())

    def apply(self, action: str, args: list) -> None:
        """One thing the person did on the page. Anything unknown is ignored."""
        draft = self.draft()
        # Typed text is already on the page: no redraw unless something else changes.
        redraw = True
        match action, args:
            case "select", [index] if 0 <= int(index) < len(self.drafts):
                self.current = int(index)
            case "add_shop", []:
                self.drafts.append(ShopDraft({}))
                self.current = len(self.drafts) - 1
            case "remove_shop", [] if draft:  # takes effect on Save
                draft.forget_test()
                self.drafts.remove(draft)
                self.current = min(self.current, len(self.drafts) - 1)
            # Typed fields name their shop: the page may still be showing the last one.
            case "set_name", [shop_id, value]:
                if target := next((d for d in self.drafts if d.id == int(shop_id)), None):
                    target.name = str(value)
                redraw = False
            case "set_address", [shop_id, value]:
                target = next((d for d in self.drafts if d.id == int(shop_id)), None)
                if target is None or str(value) == target.address:
                    return
                target.address = str(value)
                target.forget_test()
            case "set_type", [value] if draft:
                draft.set_type(str(value))
            case "add_count", [] if draft:
                draft.add_count()
            case "remove_count", [count_id] if draft:
                draft.remove_count(int(count_id))
            case "set_count_name", [count_id, value]:
                for target in self.drafts:
                    if count := target.count_of(int(count_id)):
                        count["name"] = str(value)
                redraw = False
            case "set_filter", [count_id, key, value] if draft:
                draft.set_filter(int(count_id), str(key), str(value))
            case "toggle_status", [count_id, slug] if draft:
                draft.toggle_status(int(count_id), str(slug))
            case _:
                return
        self.error = ""
        if redraw:
            self._push()

    def sign_in(self) -> None:
        draft = self.draft()
        if draft is None:
            return
        shop = draft.shop()
        if shops.shop_address(shop["type"], shop["address"]):
            self.signInRequested.emit(self.client_id, admin_address(shop))

    def test_read(self) -> None:
        draft = self.draft()
        if draft is None or draft.tested.get("reading"):
            return
        shop = draft.shop()
        if not shops.shop_address(shop["type"], shop["address"]):
            draft.tested = {"error": draft.problem() or _("Type the shop's address first.")}
            self._push()
            return
        counts = shop["counts"]
        if shop["type"] == "shopify" and not counts:
            draft.tested = {"error": _("Add a count first.")}
            self._push()
            return
        draft.run += 1
        draft.tested = {"reading": True, "note": _("Reading…")}
        self._push()
        got: dict = {}
        ids = [c["id"] for c in draft.counts]
        # WooCommerce shows every status on one page, ticked or not.
        asked = [c["filters"] for c in counts] if shop["type"] == "shopify" else [None]
        for i, filters in enumerate(asked):
            self.reader.read(
                self.profile_key,
                shop,
                filters,
                lambda outcome, run=draft.run, i=i: self._on_tested(
                    draft, run, shop, ids, got, len(asked), i, outcome
                ),
                first=True,
            )

    def _on_tested(self, draft, run, shop, ids, got, wanted, i, outcome) -> None:
        if run != draft.run:
            return
        if outcome.error == shops.CANCELLED:
            draft.forget_test()
            self._push()
            return
        got[i] = outcome
        if len(got) < wanted:
            return
        failed = next((o for o in got.values() if o.error), None)
        if failed:
            draft.tested = {
                "error": _("Couldn't read. {reason}", reason=_(REASONS[failed.error])),
                "sign_in": failed.error == shops.SIGN_IN,
            }
        else:
            if shop["type"] == "shopify":
                numbers = {count_id: str(got[n].count) for n, count_id in enumerate(ids)}
            else:
                # A status with no orders isn't listed; it stays a choice.
                draft.statuses = {
                    **dict(shops.WOO_STATUSES),
                    **draft.statuses,
                    **{slug: label for slug, (label, _n) in outcome.statuses.items()},
                }
                numbers = {}
                for count_id, count in zip(ids, shop["counts"], strict=True):
                    if count["filters"]["statuses"]:
                        total = shops.woo_total(outcome, count["filters"])
                        numbers[count_id] = "?" if total is None else str(total)
            draft.tested = {"numbers": numbers, "note": _("read just now")}
        self._push()

    def _fail(self, text: str) -> None:
        self.error = text
        self._push()

    def save(self) -> None:
        # A shop nobody typed anything into is not a shop.
        drafts = [d for d in self.drafts if d.name.strip() or d.address.strip()]
        for draft in drafts:
            problem = draft.problem()
            if problem:
                self.current = self.drafts.index(draft)
                self._fail(problem)
                return
        entries = [draft.shop() for draft in drafts]
        names = [e["name"].casefold() for e in entries]
        if len(set(names)) != len(names):
            self._fail(_("Two shops have the same name."))
            return

        def apply(config):
            if config.get(shops.CONFIG_KEY) != self._read_as:
                raise ShopsChanged
            return shops.with_shops(config, entries)

        try:
            saved = self.profile_manager.modify_client_config(self.client_id, apply)
        except ShopsChanged:
            self._fail(_("Another PC changed these shops. Close this window and open it again."))
            return
        except Exception:
            logger.exception("Saving shops for CLIENT_%s", self.client_id)
            show_error(
                self,
                _("The shops weren't saved"),
                _("Check the server connection and try again."),
            )
            return
        self._read_as = saved.get(shops.CONFIG_KEY)
        self.error = ""
        self._push()
        self.bridge.raise_toast(_("Shops saved."))
        self.saved.emit()

    def closeEvent(self, event) -> None:
        self.release()
        super().closeEvent(event)

    def release(self) -> None:
        """A closed window wants no more answers."""
        for draft in self.drafts:
            draft.run += 1
