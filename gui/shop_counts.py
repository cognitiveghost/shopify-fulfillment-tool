"""The shops column on Today: what is saved, what to read, what to show.

Shop setups and saved numbers are read off the GUI thread; the pages are read by
gui/shop_reader.py on it. A failed read is remembered on this PC only, so a PC
that isn't signed in never writes over another's number.
"""

import json
import logging
import os
import platform
import threading
from datetime import datetime

from PySide6.QtCore import QObject, Signal

from gui.today_state import clock_text
from shared.i18n import N_, _
from shopify_tool import client_sites, shops

logger = logging.getLogger(__name__)

REASONS = {
    shops.SIGN_IN: N_("Sign in needed."),
    shops.NO_PAGE: N_("The page didn't load."),
    shops.NO_COUNT: N_("The page didn't show a number."),
    shops.BUSY: N_("Another Fulfilment window on this PC has the sign-in."),
    shops.UNSURE: N_("The shop said 0, but a second check didn't agree."),
}


def load_all(base) -> tuple[dict, list]:
    """({client id: its shops and saved numbers}, for the clients that have shops,
    [ids of the clients whose setup couldn't be read]).

    Raises:
        OSError: the client list couldn't be read.
    """
    out: dict = {}
    failed: list = []
    now = datetime.now().astimezone()
    with os.scandir(base / "Clients") as entries:
        folders = sorted(
            (d.name, d.path) for d in entries if d.name.startswith("CLIENT_") and d.is_dir()
        )
    for name, path in folders:
        client_id = name.removeprefix("CLIENT_")
        try:
            # Not load_client_config: it can migrate and save, and this only reads.
            with open(os.path.join(path, "client_config.json"), encoding="utf-8") as handle:
                config = json.load(handle)
            setup = shops.saved_shops(config)
            if not setup:
                continue
        except (OSError, ValueError, AttributeError, TypeError):
            logger.warning("Shops of CLIENT_%s couldn't be read", client_id, exc_info=True)
            failed.append(client_id)
            continue
        try:
            saved = shops.load_counts(path, now)
        except OSError:
            logger.warning("Shop numbers of CLIENT_%s couldn't be read", client_id, exc_info=True)
            saved = {}
        out[client_id] = {
            "name": config.get("client_name") or client_id,
            "profile": client_sites.profile_key(client_id, config),
            "dir": path,
            "shops": setup,
            "saved": saved,
        }
    return out, failed


class ShopCounts(QObject):
    changed = Signal()
    nothing_due = Signal()  # "Read now" found every number only minutes old
    _loaded = Signal(int, object)

    # Class variable for testing - set to False to read and save in line.
    USE_ASYNC = True

    def __init__(self, profile_manager, parent=None):
        super().__init__(parent)
        self.profile_manager = profile_manager
        self.reader = None  # made on the first read
        self._clients: dict = {}
        self._base = None
        self._run = 0
        self._failed: dict = {}  # (client id, fingerprint) -> (reason, when tried)
        self._pending: set = set()  # (client id, fingerprint) queued or being read
        self._unread: list = []  # clients whose setup couldn't be read, and isn't held
        self._read_wanted = False  # a button press waiting for the saved numbers
        self._loaded.connect(self._on_loaded)

    def get_reader(self):
        if self.reader is None:
            from gui.shop_reader import ShopReader

            # No Qt parent: Qt destroying a reader along with its owner, pages
            # and all, crashes. Python holding it destroys it cleanly.
            self.reader = ShopReader()
        return self.reader

    def read_now(self) -> None:
        """A person asked. The saved numbers come first: another PC may have just read."""
        self.reload(read=True)

    def reload(self, read: bool = False) -> None:
        """Load the setups and saved numbers. No shop is asked unless read."""
        base = self.profile_manager.base_path
        if str(base) != self._base:
            self.stop()
            self._base, self._clients, self._failed, self._unread = str(base), {}, {}, []
        # Kept until a load lands: a later reload may overtake this one.
        self._read_wanted = self._read_wanted or read
        self._run += 1
        run = self._run

        def work():
            try:
                found = load_all(base)
            except OSError:
                logger.warning("The shop setups couldn't be read", exc_info=True)
                found = None
            try:
                self._loaded.emit(run, found)
            except RuntimeError:  # the app closed meanwhile
                pass

        if self.USE_ASYNC:
            threading.Thread(target=work, daemon=True, name="shops-load").start()
        else:
            work()

    def _on_loaded(self, run: int, result: tuple) -> None:
        if run != self._run:
            return
        wanted, self._read_wanted = self._read_wanted, False
        if result is None:  # the server didn't answer; the press is dropped
            return
        found, failed = result
        # A locked file or a blip must not make a client vanish from the card.
        found.update({c: self._clients[c] for c in failed if c in self._clients})
        self._unread = [c for c in failed if c not in found]
        # A number just read here may not be in the file yet.
        for client_id, client in found.items():
            old = self._clients.get(client_id, {}).get("saved", {})
            for key, entry in old.items():
                client["saved"][key] = shops.newer(entry, client["saved"].get(key))
        self._clients = found
        self.changed.emit()
        if wanted:
            self._read_due()

    def stop(self) -> None:
        """Drop every read in hand: the server went away or the app is closing."""
        self._run += 1
        self._read_wanted = False
        self._pending.clear()
        if self.reader is not None:
            self.reader.cancel()

    def _saved(self, client_id: str, key: str, filters: dict, now: datetime) -> dict | None:
        """The number saved for this question, unless it was for another day or month."""
        entry = self._clients[client_id]["saved"].get(key)
        if entry and shops.is_current(filters, shops.parse_time(entry["at"]), now):
            return entry
        return None

    def _due(self, client_id: str, key: str, filters: dict, now: datetime) -> bool:
        entry = self._saved(client_id, key, filters, now)
        if entry is None:
            return True
        at = shops.parse_time(entry["at"])
        failed = self._failed.get((client_id, key))
        if failed and not at > failed[1]:  # the card shows the failure: try again
            return True
        # abs(): a PC whose clock runs ahead must not freeze a number for hours.
        return abs(now - at) >= shops.FRESH_FOR

    def _read_due(self) -> None:
        """Ask the shops for the numbers that are missing, failed or not fresh."""
        now = datetime.now().astimezone()
        queued = False
        for client_id, client in self._clients.items():
            for shop in client["shops"]:
                asked = [
                    (count["filters"], shops.fingerprint(shop, count["filters"]))
                    for count in shop["counts"]
                ]
                due = [
                    (filters, key)
                    for filters, key in asked
                    if (client_id, key) not in self._pending and self._due(client_id, key, filters, now)
                ]
                if not due:
                    continue
                queued = True
                self._pending.update((client_id, key) for _f, key in due)
                # WooCommerce shows every status on one page; Shopify is asked per count.
                groups = [[one] for one in due] if shop["type"] == "shopify" else [due]
                for group in groups:
                    self.get_reader().read(
                        client["profile"],
                        shop,
                        group[0][0] if shop["type"] == "shopify" else None,
                        lambda outcome, c=client_id, g=group, r=self._base: self._on_read(r, c, g, outcome),
                    )
        if queued:
            self.changed.emit()
        elif not self._pending and any(s["counts"] for c in self._clients.values() for s in c["shops"]):
            self.nothing_due.emit()

    def _on_read(self, base: str, client_id: str, group: list, outcome) -> None:
        if outcome.error == shops.CANCELLED:
            waiting = [(client_id, k) for _f, k in group if (client_id, k) in self._pending]
            self._pending.difference_update(waiting)
            if waiting:
                self.changed.emit()
            return
        for _filters, key in group:
            self._pending.discard((client_id, key))
        client = self._clients.get(client_id)
        if base != self._base or client is None:
            return
        now = datetime.now().astimezone()
        entries = {}
        for filters, key in group:
            error, value = outcome.error, outcome.count
            if not error and outcome.statuses is not None:
                value = shops.woo_total(outcome, filters)
                error = shops.UNSURE if value is None else None
            if error:
                self._failed[(client_id, key)] = (error, now)
                continue
            self._failed.pop((client_id, key), None)
            # Stamped when asked: a "today" count answered after midnight is yesterday's.
            at = (outcome.asked or now).isoformat(timespec="seconds")
            entries[key] = {"value": value, "at": at, "pc": platform.node()}
        if entries:
            client["saved"].update(entries)
            self._save(client["dir"], entries, now)
        self.changed.emit()

    def _save(self, client_dir, entries: dict, now: datetime) -> None:
        def work():
            try:
                shops.save_counts(client_dir, entries, now)
            except (OSError, shops.FileLockError):
                # This PC still shows them; the others read for themselves.
                logger.warning("Shop numbers weren't saved to %s", client_dir, exc_info=True)

        if self.USE_ASYNC:
            threading.Thread(target=work, daemon=True, name="shops-save").start()
        else:
            work()

    def address_of(self, row_key: str) -> tuple[str, str] | None:
        """(client id, the shop's admin address) of a row on the card."""
        for client_id, client in self._clients.items():
            for i, shop in enumerate(client["shops"]):
                if row_key == f"{client_id}/{i}":
                    return client_id, admin_address(shop)
        return None

    def view(self, now: datetime) -> dict:
        """The column's map for the page; {} when no shop has a count."""
        if not any(s["counts"] for c in self._clients.values() for s in c["shops"]):
            return {}

        asked = [
            (client_id, shops.fingerprint(shop, c["filters"]), c["filters"])
            for client_id, client in self._clients.items()
            for shop in client["shops"]
            for c in shop["counts"]
        ]
        shown = [
            entry
            for client_id, key, filters in asked
            if (client_id, key) not in self._failed
            and (entry := self._saved(client_id, key, filters, now))
        ]
        oldest = min(shown, key=lambda e: shops.parse_time(e["at"]), default=None)
        header = ""
        if oldest:
            header = _(
                "read {time} on {pc}",
                time=clock_text(shops.parse_time(oldest["at"]).astimezone(), now),
                pc=oldest.get("pc") or "?",
            )

        rows = []
        for client_id, client in self._clients.items():
            for i, shop in enumerate(client["shops"]):
                counts = [
                    {"name": c["name"], **self._cell(client_id, shop, c["filters"], now)}
                    for c in shop["counts"]
                ]
                rows.append({
                    "key": f"{client_id}/{i}",
                    "client": client_id,
                    "name": "" if shop["name"].casefold() == client["name"].casefold() else shop["name"],
                    "counts": counts,
                    "sign_in": any(c.get("sign_in") for c in counts),
                })
        # When every number is old the header's time says it once; otherwise
        # each shop with an old number says its own.
        ages = [c["stale"] for row in rows for c in row["counts"] if "value" in c]
        all_old = bool(ages) and all(ages)
        for row in rows:
            old = [c for c in row["counts"] if c.get("stale")]
            row["when"] = "" if all_old or not old else min(old, key=lambda c: c["at"])["when"]
        return {
            "header": header,
            "busy": bool(self._pending),
            "rows": rows,
            "unread": self._unread,
        }

    def _cell(self, client_id: str, shop: dict, filters: dict, now: datetime) -> dict:
        key = shops.fingerprint(shop, filters)
        entry = self._saved(client_id, key, filters, now)
        failed = self._failed.get((client_id, key))
        at = shops.parse_time(entry["at"]).astimezone() if entry else None
        # Another PC's read after this one's failure says more than the failure.
        if failed and not (at and at > failed[1]):
            return {
                "error": _(REASONS[failed[0]]),
                "sign_in": failed[0] == shops.SIGN_IN,
                "last": _("Last read: {value}, {time}", value=entry["value"], time=clock_text(at, now))
                if entry else "",
            }
        if (client_id, key) in self._pending and (entry is None or now - at >= shops.STALE_AFTER):
            return {"reading": _("Reading…")}
        if entry is None:
            return {"reading": _("Not read yet")}
        return {
            "value": entry["value"],
            "stale": now - at >= shops.STALE_AFTER,
            "at": at.timestamp(),
            "when": clock_text(at, now),
        }


def admin_address(shop: dict) -> str:
    """Where a person signs in to this shop."""
    # Shopify: the admin's front door. A store's own address can answer "page
    # could not be found" to someone not fully signed in, and one sign-in
    # serves every store.
    if shop["type"] == "shopify":
        return client_sites.DEFAULT_URLS["shopify"]
    return shops.orders_urls(shop)[0]
