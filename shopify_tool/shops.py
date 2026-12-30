"""Each client's online shops and the orders waiting in them (ADR 0026).

The setup lives in client_config.json under "shops". It is data only: an
address and filters, never a script. The numbers read are saved beside it in
shop_counts.json, so every PC sees them. gui/shop_reader.py does the reading.
No Qt import.

A number is only ever taken from a page that is certainly the one asked for.
Anything else is "couldn't read".
"""

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from shared.atomic_write import atomic_write_json
from shared.file_lock import FileLockError, locked_file  # noqa: F401
from shopify_tool.client_sites import is_valid_url, normalize_url

logger = logging.getLogger(__name__)

CONFIG_KEY = "shops"
COUNTS_FILE = "shop_counts.json"
TYPES = (("shopify", "Shopify"), ("woocommerce", "WooCommerce"))

# Saved numbers older than this are read again when Today opens.
# A number this old says its own time on the card.
STALE_AFTER = timedelta(minutes=30)
# "Read now" shows a number younger than this instead of asking the shop again.
FRESH_FOR = timedelta(minutes=5)
_KEPT_FOR = timedelta(days=30)
# A number dated further ahead than this is from a PC with a wrong clock.
_CLOCK_SLACK = timedelta(minutes=5)

# The filter values a count may hold, in menu order; gui/shops_state.py words
# them. "any" fulfilment or payment, and "open" orders, are never sent as such.
FULFILLMENT = ("any", "unfulfilled", "unshipped", "partial", "shipped")
PAYMENT = (
    "any", "paid", "partially_paid", "pending", "authorized",
    "refunded", "partially_refunded", "voided",
)
# Which orders are counted: open ones (not saved), archived, or both.
ORDER_STATUS = ("open", "closed", "any")
# "days" is 0 for any date, a number of rolling days, or one of these.
CALENDAR_DAYS = ("today", "month")
MAX_DAYS = 365
# WooCommerce's own statuses, offered before the first Test read finds the shop's.
WOO_STATUSES = (
    ("wc-processing", "Processing"),
    ("wc-on-hold", "On hold"),
    ("wc-pending", "Pending payment"),
    ("wc-completed", "Completed"),
    ("wc-refunded", "Refunded"),
)

# Why a read gave no number.
SIGN_IN, NO_PAGE, NO_COUNT, BUSY = "sign_in", "no_page", "no_count", "busy"
UNSURE = "unsure"  # a 0 that a second read didn't bear out
CANCELLED = "cancelled"  # nobody is told about this one

_HANDLE = re.compile(r"[a-z0-9][a-z0-9-]*")


def shop_address(kind: str, text: str) -> str:
    """What was typed, as the address saved, or "" when it isn't a shop's.

    Shopify: https://admin.shopify.com/store/<handle>, also typed as
    <handle>.myshopify.com. WooCommerce: the site's address, without wp-admin.
    """
    url = normalize_url(text or "")
    if not is_valid_url(url):
        return ""
    parts = urlsplit(url)
    host = parts.netloc.lower()
    path = [p for p in parts.path.split("/") if p]
    if kind == "shopify":
        if host == "admin.shopify.com" and len(path) >= 2 and path[0] == "store":
            handle = path[1].lower()
        elif host.endswith(".myshopify.com"):
            handle = host.removesuffix(".myshopify.com")
        else:
            return ""
        return f"https://admin.shopify.com/store/{handle}" if _HANDLE.fullmatch(handle) else ""
    if kind == "woocommerce":
        for i, part in enumerate(path):
            if part in ("wp-admin", "wp-login.php"):
                path = path[:i]
                break
        return "/".join([f"https://{host}", *path])
    return ""


def _filters(kind: str, raw) -> dict | None:
    """One count's filters, or None when they can't be trusted to be complete."""
    if not isinstance(raw, dict):
        return None
    if kind == "shopify":
        out = {
            "fulfillment": raw.get("fulfillment"),
            "payment": raw.get("payment"),
            "days": raw.get("days"),
        }
        status = raw.get("status", "open")
        days = out["days"]
        known = (
            out["fulfillment"] in FULFILLMENT
            and out["payment"] in PAYMENT
            and status in ORDER_STATUS
            and (days in CALENDAR_DAYS or (type(days) is int and 0 <= days <= MAX_DAYS))
        )
        # A filter this version doesn't know would make the number too large.
        if not known or not set(raw) <= {*out, "status"}:
            return None
        # Left out when open, so numbers saved by an older version still match.
        return out if status == "open" else {**out, "status": status}
    statuses = raw.get("statuses")
    if set(raw) != {"statuses"} or not isinstance(statuses, list) or not statuses:
        return None
    if not all(isinstance(s, str) and s for s in statuses):
        return None
    return {"statuses": sorted(set(statuses))}


def _known_type(shop: dict) -> bool:
    return isinstance(shop.get("type"), str) and shop["type"] in dict(TYPES)


def saved_shops(config: dict | None) -> list[dict]:
    """The shops this version can read, each with the counts it can read."""
    shops = (config or {}).get(CONFIG_KEY)
    out: list[dict] = []
    for shop in shops if isinstance(shops, list) else []:
        if not isinstance(shop, dict) or not _known_type(shop):
            continue
        name, kind = shop.get("name"), shop["type"]
        address = shop_address(kind, str(shop.get("address") or ""))
        if not isinstance(name, str) or not name.strip() or not address:
            continue
        counts = []
        for count in shop.get("counts") if isinstance(shop.get("counts"), list) else []:
            if not isinstance(count, dict):
                continue
            filters = _filters(kind, count.get("filters"))
            label = count.get("name")
            if filters is not None and isinstance(label, str) and label.strip():
                counts.append({"name": label.strip(), "filters": filters})
        entry = {"name": name.strip(), "type": kind, "address": address, "counts": counts}
        statuses = shop.get("statuses")
        if kind == "woocommerce" and isinstance(statuses, dict):
            entry["statuses"] = {str(k): str(v) for k, v in statuses.items()}
        out.append(entry)
    return out


def with_shops(config: dict, shops: list[dict]) -> dict:
    """`config` with these shops. What this version can't read is kept: a newer
    version's shop or count must survive a Save here."""
    old = config.get(CONFIG_KEY)
    old = old if isinstance(old, list) else []
    unread = [s for s in old if not saved_shops({CONFIG_KEY: [s]})]
    out = []
    names = {(s.get("name"), s.get("type")) for s in shops}
    for shop in shops:
        kept = []
        for before in old:
            readable = saved_shops({CONFIG_KEY: [before]})
            if not readable or readable[0]["type"] != shop.get("type"):
                continue
            # By name; a renamed shop is known by its address.
            was = readable[0]
            renamed = (was["name"], was["type"]) not in names and was["address"] == shop.get("address")
            if was["name"] != shop.get("name") and not renamed:
                continue
            counts = before.get("counts")
            kept = [
                c for c in (counts if isinstance(counts, list) else [])
                if not saved_shops({CONFIG_KEY: [{**before, "counts": [c]}]})[0]["counts"]
            ]
        out.append({**shop, "counts": [*shop["counts"], *kept]} if kept else shop)
    return {**config, CONFIG_KEY: [*out, *unread]}


def _since(days, now: datetime) -> datetime:
    """Where a date filter starts. Today and This month are the PC's calendar."""
    if days not in CALENDAR_DAYS:
        return now - timedelta(days=days)
    local = now.astimezone()
    # From a naive midnight, so a clock change in between gets its own offset.
    return datetime(local.year, local.month, 1 if days == "month" else local.day).astimezone()


def is_current(filters: dict, read: datetime, now: datetime) -> bool:
    """Whether a number read then still answers these filters now: yesterday's
    "Today only" is another question."""
    if filters.get("days") not in CALENDAR_DAYS:
        return True
    return read >= _since(filters["days"], now)


def count_url(shop: dict, filters: dict, now: datetime) -> str:
    """Shopify's order count, as the signed-in admin serves it.

    A filter set to "any" is left out, not sent: with financial_status=any the
    admin answers 0 (seen on a real shop, 2026-12-29). A `fulfillment` of
    "any" or None counts every order of the status asked.
    """
    query = {"status": filters.get("status", "open")}
    if filters["fulfillment"] not in (None, "any"):
        query["fulfillment_status"] = filters["fulfillment"]
    if filters["payment"] != "any":
        query["financial_status"] = filters["payment"]
    if filters["days"]:
        since = _since(filters["days"], now).astimezone(UTC)
        query["created_at_min"] = f"{since:%Y-%m-%dT%H:%M:%SZ}"
    return f"{shop['address']}/orders/count.json?{urlencode(query)}"


def zero_checks(filters: dict) -> list[dict]:
    """The two counts that must match to bear out this 0, or [] to take it as is.

    Shopify answers 0, not an error, to a filter it doesn't understand. A 0
    with a payment or date filter stands: nothing pending or nothing this week
    is ordinary. So does a 0 with no fulfilment filter at all. The others are
    checked, against the same open, archived or all orders.
    """
    state = filters["fulfillment"]
    if filters["payment"] != "any" or filters["days"] or state in (None, "any"):
        return []
    plain = {**filters, "payment": "any", "days": 0}
    # "unfulfilled" is "unshipped" and "partial" together.
    if state == "unfulfilled":
        pair = (None, "shipped")
    elif state == "shipped":
        pair = (None, "unfulfilled")
    else:
        pair = ("unfulfilled", "unshipped" if state == "partial" else "partial")
    return [{**plain, "fulfillment": other} for other in pair]


def orders_urls(shop: dict) -> tuple[str, str]:
    """WooCommerce's order list: the current screen, then the older one."""
    admin = f"{shop['address']}/wp-admin"
    return f"{admin}/admin.php?page=wc-orders", f"{admin}/edit.php?post_type=shop_order"


@dataclass(frozen=True)
class Outcome:
    """What one page gave. `error` is one of the reasons above, else None."""

    error: str | None = None
    count: int | None = None  # Shopify
    statuses: dict | None = None  # WooCommerce: slug -> (label, orders)
    complete: bool = True  # the links account for every order under "All"
    asked: datetime | None = None  # when the address with its date was made
    order: dict | None = None  # one order's lines (shopify_tool/order_compare.py)


def is_sign_in_url(url: str) -> bool:
    """Shopify's or WordPress's own sign-in page."""
    parts = urlsplit(url)
    host, path = parts.hostname or "", parts.path.rstrip("/")
    return (
        host == "accounts.shopify.com"
        or (host == "admin.shopify.com" and path.endswith("/login"))
        or path.endswith("/wp-login.php")
    )


def read_shopify(expected: str, url: str, text: str) -> Outcome | None:
    """What the loaded page says, or None while it says nothing yet."""
    parts, want = urlsplit(url), urlsplit(expected)
    if is_sign_in_url(url):
        return Outcome(error=SIGN_IN)
    if (parts.hostname, parts.path) != (want.hostname, want.path):
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict) or set(data) != {"count"}:
        return None
    count = data["count"]
    if type(count) is not int or count < 0:
        return None
    return Outcome(count=count)


def read_woocommerce(shop: dict, url: str, page: dict) -> Outcome | None:
    """What the order list says, or None while it isn't one.

    `page` is {"login": bool, "views": [{"cls", "label", "count"}]}, taken from
    the status links above the list.
    """
    parts, home = urlsplit(url), urlsplit(shop["address"])
    # Many sites send example.com on to www.example.com, or back.
    if (parts.hostname or "").removeprefix("www.") != (home.hostname or "").removeprefix("www."):
        return None
    if parts.path.endswith("/wp-login.php") or page.get("login"):
        return Outcome(error=SIGN_IN)
    query = parse_qs(parts.query)
    admin = home.path + "/wp-admin"
    orders = (
        parts.path == f"{admin}/admin.php" and query.get("page") == ["wc-orders"]
    ) or (parts.path == f"{admin}/edit.php" and query.get("post_type") == ["shop_order"])
    if not orders:
        return None
    statuses: dict = {}
    every = None  # the number beside "All"
    for view in page.get("views") or []:
        cls = str(view.get("cls") or "").split()
        digits = re.sub(r"\D", "", str(view.get("count") or ""))
        if "all" in cls and digits:
            every = int(digits)
        slug = next((c for c in cls if c.startswith("wc-")), None)
        if slug:
            if not digits:
                return None
            statuses[slug] = (str(view.get("label") or slug).strip(), int(digits))
    # Without "All" this is not the whole row of links, and a status missing
    # from it could not be told from an empty one.
    if every is None:
        return None
    covered = sum(n for _label, n in statuses.values()) >= every
    return Outcome(statuses=statuses, complete=covered)


def woo_total(found: Outcome, filters: dict) -> int | None:
    """WooCommerce leaves a status with no orders out of the links, so a missing
    one is 0, but only when the links listed account for every order. None when
    they don't."""
    if not found.complete and any(s not in found.statuses for s in filters["statuses"]):
        return None
    return sum(found.statuses.get(slug, ("", 0))[1] for slug in filters["statuses"])


def fingerprint(shop: dict, filters: dict) -> str:
    """Names one question put to a shop. Changed filters never show the old answer."""
    text = json.dumps([shop["type"], shop["address"], filters], sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def parse_time(value) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.astimezone()


def _valid_entry(entry) -> bool:
    return (
        isinstance(entry, dict)
        and type(entry.get("value")) is int
        and entry["value"] >= 0
        and parse_time(entry.get("at")) is not None
    )


def load_counts(client_dir: Path, now: datetime) -> dict:
    """{fingerprint: {"value", "at", "pc"}}. Empty when there is nothing usable.

    Raises:
        OSError: the file is there and couldn't be read.
    """
    try:
        with open(Path(client_dir) / COUNTS_FILE, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except ValueError:
        logger.warning("Unreadable %s in %s; it will be written again", COUNTS_FILE, client_dir)
        return {}
    counts = data.get("counts") if isinstance(data, dict) else None
    if not isinstance(counts, dict):
        return {}
    return {
        k: v for k, v in counts.items()
        if _valid_entry(v) and parse_time(v["at"]) - now <= _CLOCK_SLACK
    }


def newer(a: dict | None, b: dict | None) -> dict | None:
    """The later of two saved numbers."""
    if a is None or b is None:
        return a or b
    return b if parse_time(b["at"]) >= parse_time(a["at"]) else a


def save_counts(client_dir: Path, entries: dict, now: datetime) -> None:
    """Add these numbers to the client's file, keeping another PC's newer ones.

    Raises:
        OSError, FileLockError: nothing was written.
    """
    client_dir = Path(client_dir)
    with (
        open(client_dir / f"{COUNTS_FILE}.lock", "a+") as handle,
        locked_file(handle, timeout=5),
    ):
        merged = load_counts(client_dir, now)
        for key, entry in entries.items():
            merged[key] = newer(merged.get(key), entry)
        merged = {
            k: v for k, v in merged.items() if now - parse_time(v["at"]) <= _KEPT_FOR
        }
        atomic_write_json(client_dir / COUNTS_FILE, {"version": 1, "counts": merged})

