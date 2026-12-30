"""Ties the open session to the order panel beside the shop page.

It reads the session's ticks, tracking numbers and orders file, opens the client
sites window at an order, and walks the list Results showed when it was opened.
"""

import csv
import logging
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QMenu

from gui.components.error_banner import show_error
from shared import i18n
from shared.components.overflow import round_menu
from shared.file_lock import FileLockError
from shared.i18n import _, _n
from shopify_tool import client_sites, order_compare, order_panel, shipments, shops
from shopify_tool.session_manager import session_input_path
from shopify_tool.shipments import order_key

logger = logging.getLogger(__name__)

_WRITE_ERRORS = (OSError, ValueError, FileLockError)


class OrderDesk(QObject):
    def __init__(self, mw) -> None:
        super().__init__(mw)
        self.mw = mw
        self.panel = None
        self._session = None
        # Orders of an export (Compare), with no session behind them.
        self._listed: list[dict] = []
        self._listed_client = ""
        self._walk: list[str] = []
        self._index = 0
        self._note = ""
        self._picked: dict[str, str] = {}  # source file -> shop, if it couldn't be saved
        # What was last read, for when the share drops or a file is busy.
        self._ticks: dict[str, dict] = {}  # session -> ticks
        self._parcels: dict[str, tuple] = {}  # session -> (file stamp, parcels)
        self._refs_read: tuple = (None, None)  # (file stamp, refs)
        self._configs: dict[str, dict] = {}  # client -> config
        self._stale = False
        # Compare: the order it is for, what to show, and the hidden reader.
        self._reader = None
        self._order_id = ""  # of the order drawn, when the shop can be compared
        self._compare_key: tuple | None = None
        self._compared: dict = {}

    # --- the marks Results shows -----------------------------------------

    def _session_open(self) -> str | None:
        """The session that orders may be opened and ticked in: not a test."""
        if self.mw.in_test or not self.mw.current_client_id:
            return None
        return getattr(self.mw, "session_path", None) or None

    def stamp(self, orders: list) -> None:
        """Write `_open`, `_checked` and `_tracking` onto each Results entry."""
        session = self._session_open()
        saved, parcels = self._read_marks(session) if session else ({}, {})
        language = i18n.language()
        for entry in orders:
            number = str(entry.get("Order_Number", ""))
            entry["_open"] = bool(session)
            entry["_checked"] = order_panel.is_checked(saved, number, entry.get("lines"))
            entry["_tracking"] = [
                {**p, "url": order_panel.tracking_url(p["courier"], p["tracking"], language)}
                for p in parcels.get(order_key(number), [])
            ]

    def _read_marks(self, session: str) -> tuple[dict, dict]:
        """The ticks and parcels, or what was read before when they can't be."""
        self._stale = False
        try:
            self._ticks[session] = order_panel.read_checked(session)
        except (OSError, ValueError):
            logger.warning("Could not read the ticks of %s", session, exc_info=True)
            self._stale = True
        try:
            stamp = _file_stamp(Path(session) / shipments.FILE_NAME)
            if stamp is None or self._parcels.get(session, (None,))[0] != stamp:
                self._parcels[session] = (stamp, shipments.tracking_by_order(session))
        except (OSError, ValueError, csv.Error):
            logger.warning("Could not read the parcels of %s", session, exc_info=True)
            self._stale = True
        return self._ticks.get(session, {}), self._parcels.get(session, (None, {}))[1]

    # --- opening ---------------------------------------------------------

    def open(self, number: str, walk: list, tracking: str = "") -> None:
        """Show `number` beside its shop page, or `tracking`'s courier page."""
        # Not inside the web channel's own call: a menu or window opens here.
        QTimer.singleShot(0, self, lambda: self._open(str(number), [str(n) for n in walk], tracking))

    def open_listed(self, client: str, items: list, index: int) -> None:
        """Orders of an export beside their shop pages, without ticks or tracking."""
        self._listed, self._listed_client, self._index = items, client, index
        self._walk, self._session = [], None
        QTimer.singleShot(0, self, self._show_listed)

    def _show_listed(self, ask: bool = True) -> None:
        if not self._listed or self.mw.in_test:
            return
        item = self._listed[self._index]
        config = self.mw.profile_manager.load_client_config(self._listed_client)
        shop_list = shops.saved_shops(config)
        ref, source = item["ref"], item["ref"].get("source", "")
        by_address = {s["address"]: s for s in shop_list}
        shop = shop_list[0] if len(shop_list) == 1 else by_address.get(self._picked.get(source))
        if shop is None and ask and shop_list:
            shop = self.choose_shop(shop_list)
            if shop is not None:
                self._picked[source] = shop["address"]
        window = self._window(self._listed_client)
        if window is None or not self._listed:
            return
        url, exact = order_panel.order_url(shop, item["number"], ref) if shop else ("", False)
        if config is None:
            note = _("Couldn't read the client's settings. Check the server connection.")
        elif not shop_list:
            note = _("No shop is set up for this client. Add it in ⋯ → Shops….")
        elif shop is None:
            note = _("Choose the shop to open this order.")
        elif not exact:
            note = _("The orders file has no Id for this order: this is the shop's search.")
        else:
            note = ""
        several = len(shop_list) > 1
        self.panel.show_order(
            {
                "listed": True,
                "number": item["number"],
                "meta": _age(item.get("created")),
                "shop": (shop["name"] if shop else _("Choose the shop…")) if several else "",
                "several_shops": several,
                "note": note,
                "lines": [
                    (line["SKU"], line["Product_Name"], _qty(line["Quantity"])) for line in item["lines"]
                ],
                "units": item["units"],
                "position": self._index + 1,
                "total": len(self._listed),
                "checked_count": 0,
            }
        )
        if url:
            window.open_url(shop["address"], url)

    def _open(self, number: str, walk: list[str], tracking: str) -> None:
        self._listed = []
        session = self._session_open()
        if session is None:
            return
        if session != self._session:
            self._picked = {}
        self._session = session
        self._walk = walk if number in walk else [number]
        self._index = self._walk.index(number)
        self.mw.results_bridge.restamp()  # another PC may have ticked or added tracking
        if tracking:
            self._show(ask=False, page=False)
            self.open_courier(tracking)
        else:
            self._show(ask=True)

    def _current(self) -> str:
        return self._walk[self._index]

    def _order(self, number: str) -> dict | None:
        return next(
            (o for o in self.mw.results_bridge.orders if str(o.get("Order_Number")) == number),
            None,
        )

    def _still_open(self) -> bool:
        return bool(self._walk) and self._session == self._session_open()

    def _config(self) -> dict | None:
        """The client's config, read again (another PC may have saved a shop),
        else the last one read; None when it never could be."""
        client = self.mw.current_client_id
        config = self.mw.profile_manager.load_client_config(client)
        if config:
            self._configs[client] = config
        return self._configs.get(client)

    def _refs(self, number: str) -> dict | None:
        """`number`'s ids and source file; None when the orders file can't be read."""
        config = self.mw.active_profile_config or {}
        try:
            path = session_input_path(self._session, "orders")
            stamp = _file_stamp(path) if path else None
        except OSError:
            stamp = None
        if stamp is None or self._refs_read[0] != stamp:
            refs = order_panel.read_order_refs(self._session, config)
            self._refs_read = (stamp if refs is not None else None, refs)
        refs = self._refs_read[1]
        return None if refs is None else refs.get(order_key(number), {})

    def _shop(self, shop_list: list, source: str, ask: bool) -> dict | None:
        """The shop an order of `source` file is from. Ids can exist in several
        shops, so with more than one the answer is asked, never guessed."""
        if len(shop_list) == 1:
            return shop_list[0]
        by_address = {s["address"]: s for s in shop_list}
        saved = order_panel.read_shop_choices(self._session).get(source) if source else None
        found = by_address.get(saved) or by_address.get(self._picked.get(source))
        if found is not None or not ask or not shop_list:
            return found
        picked = self.choose_shop(shop_list)
        if picked is not None and source and self._still_open():
            self._remember(source, picked["address"])
        return picked

    def choose_shop(self, shop_list: list) -> dict | None:
        menu = round_menu(QMenu(self.mw))
        menu.addSection(_("Which shop is this order from?"))
        actions = {menu.addAction(s["name"].replace("&", "&&")): s for s in shop_list}
        chosen = menu.exec(QCursor.pos())
        menu.deleteLater()
        return actions.get(chosen)

    def _remember(self, source: str, address: str) -> None:
        self._picked[source] = address
        try:
            order_panel.save_shop_choice(self._session, source, address)
        except _WRITE_ERRORS:
            logger.exception("Saving the shop of an order file in %s", self._session)

    # --- the window ------------------------------------------------------

    def _window(self, client: str | None = None):
        window = self.mw.ui_manager._show_client_sites(client or self.mw.current_client_id)
        if window is None:
            return None
        if window.order_panel is None:
            from gui.order_panel import OrderPanel

            panel = OrderPanel(window)
            panel.previousRequested.connect(lambda: self.step(-1))
            panel.nextRequested.connect(lambda: self.step(1))
            panel.checkedNextRequested.connect(self.checked_next)
            panel.untickRequested.connect(self.untick)
            panel.courierRequested.connect(self.open_courier)
            panel.shopRequested.connect(self.change_shop)
            panel.compareRequested.connect(self.compare)
            window.set_side_panel(panel)
        self.panel = window.order_panel
        self.panel.show()
        return window

    def _show(self, ask: bool, page: bool = True) -> None:
        """Draw the current order; with `page`, also open it in its shop."""
        number = self._current()
        config = self._config()
        shop_list = shops.saved_shops(config)
        ref = self._refs(number)
        # With the file unread its shop is unknown: don't ask, don't guess.
        shop = None if ref is None and len(shop_list) > 1 else self._shop(
            shop_list, (ref or {}).get("source", ""), ask
        )
        if not self._still_open():  # the menu lets anything happen meanwhile
            return
        window = self._window()
        if window is None:
            return
        url, exact = order_panel.order_url(shop, number, ref) if shop else ("", False)
        # Only Shopify answers with an order's lines, and only by its Id.
        self._order_id = ref["shopify"] if exact and shop["type"] == "shopify" else ""
        if config is None:
            self._note = _("Couldn't read the client's settings. Check the server connection.")
        elif not shop_list:
            self._note = _("No shop is set up for this client. Add it in ⋯ → Shops….")
        elif ref is None:
            self._note = _("Couldn't read the session's orders file.")
        elif shop is None:
            self._note = _("Choose the shop to open this order.")
        elif not exact:
            self._note = _("The orders file has no Id for this order: this is the shop's search.")
        else:
            self._note = ""
        self._draw(shop, len(shop_list) > 1 and ref is not None)
        if page and url:
            window.open_url(shop["address"], url)  # the switch marks that shop

    def _draw(self, shop: dict | None, several: bool) -> None:
        number = self._current()
        order = self._order(number) or {}
        lines = order.get("lines", [])
        meta = [str(order.get(k) or "").strip() for k in ("Customer", "Destination_Country")]
        meta.append(_age(order.get("Created_At")))
        self._shop_shown, self._several = shop, several
        # A result is for one order as it was: anything else drops it.
        if self._compare_key is not None and self._compare_key != self._key():
            self._drop_compare()
        compare = None
        if order and shop and self._order_id:
            compare = self._compared if self._compare_key else {}
        self.panel.show_order(
            {
                "number": number,
                "ready": order.get("Order_Fulfillment_Status") == "Fulfillable",
                "meta": " · ".join(m for m in meta if m),
                "shop": (shop["name"] if shop else _("Choose the shop…")) if several else "",
                "several_shops": several,
                "note": self._note_for(order),
                "lines": [
                    (str(line.get("SKU") or ""), str(line.get("Product_Name") or ""), _qty(line.get("Quantity")))
                    for line in lines
                ],
                "units": order.get("Units", 0),
                "tracking": order.get("_tracking", []),
                "compare": compare,
                "checked": order.get("_checked", False),
                "position": self._index + 1,
                "total": len(self._walk),
                "checked_count": sum(
                    1 for o in self.mw.results_bridge.orders
                    if o.get("_checked") and str(o.get("Order_Number")) in set(self._walk)
                ),
            }
        )
        self.panel.check_button.setEnabled(bool(order))

    def _note_for(self, order: dict) -> str:
        if not order:
            return _("This order is no longer in the session.")
        stale = _("Couldn't read the ticks or tracking just now.") if self._stale else ""
        # Beside the shop page is where the sent units get counted.
        lines = order.get("lines", [])
        left = next((str(line["Shipped_Before"]) for line in lines if line.get("Shipped_Before")), "")
        partial = [
            str(line.get("SKU") or line.get("Product_Name") or "")
            for line in lines if line.get("Part_Shipped") is True
        ]
        shipped = _("Already shipped, left out: {items}", items=left) if left else ""
        check = _(
            "Some units already sent: {items}. Check how many in the shop before packing.",
            items=", ".join(partial),
        ) if partial else ""
        gone = [
            str(line.get("SKU") or line.get("Product_Name") or "")
            for line in lines if line.get("Already_Shipped") is True
        ]
        counted = _(
            "Already shipped in Shopify, check it was not sent before packing: {items}", items=", ".join(gone)
        ) if gone else ""
        return " ".join(n for n in (counted, check, shipped, self._note, stale) if n)

    def _redraw(self) -> None:
        self._draw(self._shop_shown, self._several)

    # --- comparing with the shop ------------------------------------------

    def _key(self) -> tuple:
        """What a comparison is about: this order, in this shop, holding this."""
        number = self._current()
        lines = (self._order(number) or {}).get("lines")
        address = (self._shop_shown or {}).get("address")
        return (self._session, number, address, self._order_id, order_panel.fingerprint(lines))

    def _drop_compare(self) -> None:
        busy = self._compared.get("busy")
        self._compare_key, self._compared = None, {}
        if busy:
            self._reader.cancel()

    def compare(self) -> None:
        """Read the order shown from its shop, once, on this press."""
        if not self._still_open() or not self._order_id or self._compared.get("busy"):
            return
        if self._order(self._current()) is None:
            return
        if self._reader is None:
            from gui.shop_reader import ShopReader

            self._reader = ShopReader(self)
        key = self._compare_key = self._key()
        self._compared = {"busy": True}
        self._redraw()
        self._reader.read_order(
            client_sites.profile_key(self.mw.current_client_id, self._config()),
            self._shop_shown,
            self._order_id,
            self._current(),
            lambda outcome: self._on_order_read(key, outcome),
        )

    def _on_order_read(self, key: tuple, outcome: shops.Outcome) -> None:
        """An answer for another order, or one no longer wanted, is dropped."""
        if key != self._compare_key:
            return
        if outcome.error == shops.CANCELLED:  # signed out meanwhile
            self._compare_key, self._compared = None, {}
            if self.panel is not None and self._still_open():
                self._redraw()
            return
        if self.panel is None or not self._still_open() or key != self._key():
            self._compare_key, self._compared = None, {}
            return
        self._compared = {"error": outcome.error} if outcome.error else self._against(outcome.order)
        self._redraw()

    def _against(self, shop_order: dict) -> dict:
        lines = (self._order(self._current()) or {}).get("lines", [])
        try:
            sets = self.mw.profile_manager.get_set_decoders(self.mw.current_client_id)
            return {"result": order_compare.compare(shop_order, lines, sets)}
        except Exception:
            logger.exception("Comparing %s with the shop", self._current())
            return {"error": order_compare.UNREADABLE}

    # --- what the panel asks for -----------------------------------------

    def step(self, by: int) -> None:
        if self._listed:
            if 0 <= self._index + by < len(self._listed):
                self._index += by
                self._show_listed()
            return
        if not self._still_open():
            return
        i = self._index + by
        while 0 <= i < len(self._walk):
            if self._order(self._walk[i]) is not None:
                self._index = i
                self.mw.results_bridge.restamp()
                self._show(ask=True)
                return
            i += by

    def _tick(self, on: bool) -> bool:
        number = self._current()
        order = self._order(number)
        if order is None:
            return False
        try:
            self._ticks[self._session] = order_panel.set_checked(
                self._session, number, order.get("lines"), on
            )
        except _WRITE_ERRORS as e:
            logger.exception("Saving the tick of %s in %s", number, self._session)
            show_error(
                self.panel,
                _("The tick wasn't saved"),
                _("{file} in the session folder is damaged.", file=order_panel.CHECKED_FILE)
                if isinstance(e, ValueError)
                else _("Check the server connection and try again."),
            )
            return False
        self.mw.results_bridge.restamp()
        return True

    def checked_next(self) -> None:
        """Tick, then open the next order without a tick. On the last one, stay."""
        if not self._still_open() or not self._tick(True):
            return
        for i in range(self._index + 1, len(self._walk)):
            order = self._order(self._walk[i])
            if order is not None and not order.get("_checked"):
                self._index = i
                self._show(ask=True)
                return
        self._redraw()

    def untick(self) -> None:
        if self._still_open() and self._tick(False):
            self._redraw()

    def open_courier(self, tracking: str) -> None:
        if not self._still_open():
            return
        parcels = (self._order(self._current()) or {}).get("_tracking", [])
        parcel = next((p for p in parcels if p["tracking"] == tracking and p["url"]), None)
        if parcel is None:
            return
        window = self._window()
        if window is not None:
            window.open_url(order_panel.courier_site(parcel["courier"]), parcel["url"])

    def change_shop(self) -> None:
        if self._listed:
            config = self.mw.profile_manager.load_client_config(self._listed_client)
            picked = self.choose_shop(shops.saved_shops(config))
            if picked is not None and self._listed:
                self._picked[self._listed[self._index]["ref"].get("source", "")] = picked["address"]
                self._show_listed(ask=False)
            return
        if not self._still_open():
            return
        shop_list = shops.saved_shops(self._config())
        source = (self._refs(self._current()) or {}).get("source", "")
        picked = self.choose_shop(shop_list)
        if picked is None or not source or not self._still_open():
            return
        self._remember(source, picked["address"])
        self._show(ask=False)

    # --- keeping up with the app -----------------------------------------

    def orders_changed(self) -> None:
        """The session's orders changed: redraw the panel, leave the page."""
        if self._listed:
            return  # not the session's orders
        if self.panel is not None and self._still_open():
            self._redraw()
        elif self._walk and not self._still_open():
            self.forget()

    def window_closed(self) -> None:
        """The panel goes with the window that held it."""
        self.panel = None
        self._listed = []
        self._drop_compare()

    def hide_panel(self) -> None:
        if self.panel is not None:
            self.panel.hide()

    def forget(self) -> None:
        """Another session, client or a test: the panel's order is gone."""
        self.hide_panel()
        self.panel = None
        self._drop_compare()
        self._walk = []
        self._listed = []
        self._session = None
        self._picked = {}


def _file_stamp(path: Path) -> tuple | None:
    """(path, mtime, size), or None when there is no file."""
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return (str(path), st.st_mtime_ns, st.st_size)


def _qty(value) -> str:
    try:
        number = float(value)
        return str(int(number)) if number.is_integer() else str(number)
    except (TypeError, ValueError):
        return "?"


def _age(created: str | None) -> str:
    try:
        then = datetime.fromisoformat(str(created))
        if then.tzinfo is None:
            then = then.replace(tzinfo=UTC)
    except ValueError:
        return ""
    days = max(0, (datetime.now(UTC) - then).days)
    return _n("{n} day old", "{n} days old", days)
