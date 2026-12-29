"""What the Shops window edits, and how it words it (ADR 0026). No Qt.

gui/web/shops.js only draws view() and reports what was pressed.
"""

from itertools import count as counter

from shared.i18n import N_, _
from shopify_tool import shops

_FULFILLMENT = dict(zip(shops.FULFILLMENT, (
    N_("All"), N_("Unfulfilled"), N_("Nothing fulfilled yet"), N_("Partly fulfilled"),
    N_("Fulfilled")), strict=True))
_PAYMENT = dict(zip(shops.PAYMENT, (
    N_("All"), N_("Paid"), N_("Partly paid"), N_("Payment pending"), N_("Authorized"),
    N_("Refunded"), N_("Partly refunded"), N_("Voided")), strict=True))
_ORDER_STATUS = dict(zip(shops.ORDER_STATUS, (
    N_("Open only"), N_("Archived"), N_("With archived")), strict=True))
# The dates offered by name; any other number of days is typed.
_DAYS = {
    "today": N_("Today only"), 7: N_("Last 7 days"), 30: N_("Last 30 days"),
    90: N_("Last 90 days"), "month": N_("This month"), 0: N_("Any date"),
}
# The number of fulfilled orders only grows, so a new one starts with a date.
_FULFILLED_DAYS = 7
# One sequence for shops and counts: an id never names two things in a window.
_ids = counter(1)


def _words(table: dict, value) -> str:
    return _(table[value])


def _chip(key: str, label: str, shown: str, options, chosen) -> dict:
    """One filter as the page draws it: its button and its menu."""
    return {
        "key": key,
        "label": label,
        "value": shown,
        "options": [
            {"value": str(value), "label": text, "checked": value in chosen}
            for value, text in options
        ],
    }


class ShopDraft:
    """One shop as typed, not yet saved."""

    def __init__(self, shop: dict) -> None:
        self.id = next(_ids)
        self.name = shop.get("name", "")
        self.kind = shop.get("type", "shopify")
        self.address = shop.get("address", "")
        self.statuses = dict(shop.get("statuses") or {})
        self.counts: list[dict] = []
        self.run = 0  # an answer for an older run is dropped
        self.tested: dict = {}
        for count in shop.get("counts") or []:
            self.add_count(count)
        if not self.counts:
            self.add_count()

    def _blank(self) -> dict:
        if self.kind == "shopify":
            return {"fulfillment": "unfulfilled", "payment": "any", "days": 30}
        return {"statuses": []}

    def add_count(self, count: dict | None = None) -> None:
        count = count or {}
        self.counts.append({
            "id": next(_ids),
            "name": str(count.get("name") or ""),
            "filters": {**self._blank(), **(count.get("filters") or {})},
        })
        self.forget_test()

    def count_of(self, count_id: int) -> dict | None:
        return next((c for c in self.counts if c["id"] == count_id), None)

    def remove_count(self, count_id: int) -> None:
        self.counts = [c for c in self.counts if c["id"] != count_id]
        self.forget_test()

    def forget_test(self) -> None:
        """What was tested is no longer what is typed: drop the answer."""
        self.run += 1
        self.tested = {}

    def set_type(self, kind: str) -> None:
        if kind == self.kind or kind not in dict(shops.TYPES):
            return
        self.kind = kind
        # The other type's filters mean nothing here: keep the names only.
        for count in self.counts:
            count["filters"] = self._blank()
        self.forget_test()

    def set_filter(self, count_id: int, key: str, value: str) -> None:
        count = self.count_of(count_id)
        if count is None or self.kind != "shopify":
            return
        filters = count["filters"]
        if key == "fulfillment" and value in shops.FULFILLMENT:
            filters[key] = value
            # Shopify can archive a fulfilled order by itself.
            if value == "shipped":
                filters["status"] = "any"
                filters["days"] = filters["days"] or _FULFILLED_DAYS
        elif key == "payment" and value in shops.PAYMENT:
            filters[key] = value
        elif key == "status" and value in shops.ORDER_STATUS:
            filters.pop("status", None)
            if value != "open":
                filters["status"] = value
        elif key == "days" and value in shops.CALENDAR_DAYS:
            filters[key] = value
        elif key == "days" and value.isascii() and value.isdigit() and int(value) <= shops.MAX_DAYS:
            filters[key] = int(value)
        else:
            return
        self.forget_test()

    def toggle_status(self, count_id: int, slug: str) -> None:
        count = self.count_of(count_id)
        if count is None or self.kind != "woocommerce":
            return
        ticked = set(count["filters"]["statuses"]) ^ {slug}
        count["filters"]["statuses"] = sorted(ticked)
        self.forget_test()

    def shop(self) -> dict:
        typed = self.address.strip()
        out = {
            "name": self.name.strip(),
            "type": self.kind,
            "address": shops.shop_address(self.kind, typed) or typed,
            "counts": [
                {"name": c["name"].strip(), "filters": dict(c["filters"])} for c in self.counts
            ],
        }
        if self.kind == "woocommerce" and self.statuses:
            out["statuses"] = self.statuses
        return out

    def problem(self) -> str:
        """Why this shop can't be saved, or ""."""
        shop = self.shop()
        if not shop["name"]:
            return _("Give the shop a name.")
        if not shops.shop_address(shop["type"], shop["address"]):
            return (
                _("A Shopify address looks like admin.shopify.com/store/name.")
                if shop["type"] == "shopify"
                else _("Type the shop's web address, starting with https://.")
            )
        names = [c["name"].casefold() for c in shop["counts"]]
        if not all(names):
            return _("Give every count a name.")
        if len(set(names)) != len(names):
            return _("Two counts have the same name.")
        if shop["type"] == "woocommerce" and not all(c["filters"]["statuses"] for c in shop["counts"]):
            return _("Tick at least one status in every count.")
        return ""

    def _status_words(self) -> dict:
        """Slug -> label of every status to offer. A ticked status the shop isn't
        listing now stays: it has no orders."""
        out = dict(self.statuses or dict(shops.WOO_STATUSES))
        for count in self.counts:
            for slug in count["filters"].get("statuses", []):
                out.setdefault(slug, slug)
        return out

    def _chips(self, filters: dict) -> list[dict]:
        if self.kind == "woocommerce":
            words = self._status_words()
            ticked = filters["statuses"]
            shown = ", ".join(words[s] for s in words if s in ticked) or _("None")
            return [_chip("statuses", _("Status"), shown, words.items(), ticked)]
        days = filters["days"]
        return [
            _chip("fulfillment", _("Fulfilment"), _words(_FULFILLMENT, filters["fulfillment"]),
                  [(v, _words(_FULFILLMENT, v)) for v in _FULFILLMENT], [filters["fulfillment"]]),
            _chip("payment", _("Payment"), _words(_PAYMENT, filters["payment"]),
                  [(v, _words(_PAYMENT, v)) for v in _PAYMENT], [filters["payment"]]),
            {
                **_chip("days", _("Ordered"),
                        _words(_DAYS, days) if days in _DAYS else _("Last {n} days", n=days),
                        [(v, _words(_DAYS, v)) for v in _DAYS], [days]),
                "custom": "" if days in _DAYS else str(days),
            },
            _chip("status", _("Orders"), _words(_ORDER_STATUS, filters.get("status", "open")),
                  [(v, _words(_ORDER_STATUS, v)) for v in _ORDER_STATUS],
                  [filters.get("status", "open")]),
        ]

    def view(self) -> dict:
        numbers = self.tested.get("numbers", {})
        return {
            "id": self.id,
            "name": self.name,
            "type": self.kind,
            "address": self.address,
            "hint": "admin.shopify.com/store/…" if self.kind == "shopify" else "https://…",
            "counts": [
                {
                    "id": c["id"],
                    "name": c["name"],
                    "number": numbers.get(c["id"], ""),
                    "chips": self._chips(c["filters"]),
                }
                for c in self.counts
            ],
            "reading": bool(self.tested.get("reading")),
            "note": self.tested.get("note", ""),
            "error": self.tested.get("error", ""),
            "sign_in": bool(self.tested.get("sign_in")),
        }
