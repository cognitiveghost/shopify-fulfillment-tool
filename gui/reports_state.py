"""What the Reports page draws. No Qt and no I/O.

The loaded sessions and the filters in, one table (or two charts) out. Every
word and number is made here; the page draws them and reports clicks. Export
writes the same table, so what is saved is what is shown.
"""

from calendar import monthrange
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta

from gui.browse_state import _STATUS_LABELS, _TONES
from gui.today_state import untracked_orders
from shared.i18n import N_, _, _n, month_abbr
from shopify_tool.session_lifecycle import (
    blocked_orders,
    display_status,
    is_fully_packed,
    packed_order_keys,
    parse_created_at,
)
from shopify_tool.session_reports import Details
from shopify_tool.shipments import order_key

TABS = (
    ("sessions", N_("Sessions")),
    ("check", N_("To check")),
    ("compare", N_("Compare with shop")),
    ("clients", N_("Clients")),
    ("products", N_("Products")),
    ("days", N_("Busy days")),
    ("packing", N_("Packing")),
)
PERIODS = (
    ("month", N_("This month")),
    ("last", N_("Last month")),
    ("30", N_("Last 30 days")),
    ("90", N_("Last 3 months")),
)
_CHECKS = (("notpacked", N_("Not packed")), ("notrack", N_("No tracking")))
_PACKS = (("client", N_("By client")), ("session", N_("By session")), ("packer", N_("By packer")))
_WEEKDAYS = (N_("Mon"), N_("Tue"), N_("Wed"), N_("Thu"), N_("Fri"), N_("Sat"), N_("Sun"))
# "To check" leaves out what somebody already finished with.
_DONE_WITH = ("closed", "abandoned", "archived")


@dataclass(frozen=True)
class Query:
    """Everything the operator has chosen on the page."""

    tab: str = "sessions"
    client: str = ""
    period: str = "30"
    start: date | None = None  # for period "own"
    end: date | None = None
    status: str = ""
    courier: str = ""
    check: str = "notpacked"
    pack: str = "client"
    only_never: bool = False
    sort: dict = field(default_factory=dict)  # table id -> (column, 1 or -1)


@dataclass(frozen=True)
class Session:
    client_id: str
    client: str
    name: str
    path: str
    day: date
    entry: dict


def session_of(client_id: str, client_name: str, entry: dict) -> Session | None:
    """An index entry as a report session, or None when it has no date or folder."""
    created = parse_created_at(entry.get("created_at"))
    path, name = entry.get("session_path"), entry.get("session_name")
    if created is None or not path or not name:
        return None
    return Session(client_id, client_name, name, str(path), created.date(), entry)


def ranges(q: Query, today: date) -> tuple[tuple[date, date], tuple[date, date]]:
    """(the chosen period, the period before it)."""
    day = timedelta(days=1)
    if q.period == "month":
        start = today.replace(day=1)
        before = (start - day).replace(day=1)
        last = before.replace(day=min(today.day, monthrange(before.year, before.month)[1]))
        return (start, today), (before, last)
    if q.period == "last":
        end = today.replace(day=1) - day
        start = end.replace(day=1)
        return (start, end), ((start - day).replace(day=1), start - day)
    if q.period == "own" and q.start and q.end:
        start, end = q.start, q.end
    else:
        start, end = today - timedelta(days=90 if q.period == "90" else 29), today
    days = (end - start).days + 1
    return (start, end), (start - timedelta(days=days), start - day)


def needed(q: Query, sessions: list, today: date) -> list:
    """The sessions whose files the open view has to read, newest first."""
    now, before = ranges(q, today)
    spans = (now, before) if q.tab == "clients" else (now,)
    found = [
        s
        for s in sessions
        if (not q.client or s.client_id == q.client) and any(a <= s.day <= b for a, b in spans)
    ]
    return sorted(found, key=lambda s: (s.day, s.name), reverse=True)


# --- words and numbers ------------------------------------------------------


def _day(d: date) -> str:
    return f"{d.day} {month_abbr(d.month)}"


def range_text(span: tuple[date, date]) -> str:
    a, b = span
    if a.year != b.year:
        return f"{_day(a)} {a.year} – {_day(b)} {b.year}"
    if a == b:
        return _day(a)
    if a.month == b.month:
        return f"{a.day}–{_day(b)}"
    return f"{_day(a)} – {_day(b)}"


def _cell(text: str, value=None, **extra) -> dict:
    """`text` is drawn, `value` is what sorts and what Export writes."""
    return {"t": text, "v": text if value is None else value, **extra}


def _session_cell(name: str) -> dict:
    """Sorts 2026-12-16_10 after 2026-12-16_2."""
    day, _sep, number = name.rpartition("_")
    return _cell(name, f"{day}_{number.zfill(4)}" if number.isdigit() else name)


def _num(n: int, cls: str = "") -> dict:
    return _cell(f"{n:,}", n, cls=cls or ("dim" if n == 0 else ""))


def _dash(value=-1) -> dict:
    return {"t": "–", "v": value, "cls": "dim", "blank": True}


def _status_word(status: str) -> str:
    return _(_STATUS_LABELS[status]) if status in _STATUS_LABELS else status.replace("_", " ").capitalize()


def _badge(status: str) -> dict:
    return _cell(_status_word(status), tone=_TONES.get(status, "neutral"))


def _duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    return _("{h} h {m} min", h=minutes // 60, m=minutes % 60)


def _col(title: str, cls: str = "") -> dict:
    return {"title": title, "cls": cls}


# --- facts about one session ------------------------------------------------


def _status(s: Session, d: Details | None, now: datetime) -> str:
    entry = s.entry if d is None else {**s.entry, "tracked_orders": d.tracked}
    return display_status(entry, now)


def _opened(s: Session) -> bool:
    """Somebody started packing it in Packer."""
    progress = s.entry.get("packing_progress")
    return isinstance(progress, dict) and any(isinstance(v, dict) for v in progress.values())


def _orders(d: Details, courier: str) -> list:
    return [o for o in d.orders if not courier or o.courier == courier]


def _untracked(s: Session, d: Details, status: str) -> set | None:
    """Today's rule. None when it does not apply to this session."""
    if status not in ("packed", "shipped") or not d.tracked:
        return None
    return {order_key(n) for n in untracked_orders({**s.entry, "tracked_orders": d.tracked})}


class _View:
    """One table being built."""

    def __init__(self, table: str, columns: list, default: tuple):
        self.table, self.columns, self.default = table, columns, default
        self.rows: list = []  # (key, cells)
        self.total: list = []

    def add(self, cells: list, key: str = "") -> None:
        self.rows.append((key, cells))

    def sorted(self, sort: dict) -> dict:
        column, direction = sort.get(self.table) or self.default
        column = min(column, len(self.columns) - 1)
        rows = list(self.rows)
        rows.sort(key=lambda r: _sort_key(r[1][column]["v"]), reverse=direction < 0)
        return {
            "id": self.table,
            "columns": self.columns,
            "rows": [{"key": key, "cells": cells} for key, cells in rows],
            "total": self.total if rows else [],
            "sort": [column, direction],
        }


def _sort_key(value):
    return (0, value, "") if isinstance(value, (int, float)) else (1, 0, str(value).casefold())


# --- the views ----------------------------------------------------------------


def _sessions_view(q: Query, sessions: list, details: dict, now: datetime, complete: bool) -> dict:
    view = _View(
        "sessions",
        [
            _col(_("Client"), "b"), _col(_("Session"), "mono"), _col(_("Status")), _col(_("Ready"), "n"),
            _col(_("Blocked"), "n"), _col(_("Items"), "n"), _col(_("Packed"), "n"),
            _col(_("No tracking"), "n"), _col(_("Courier")),
        ],
        (1, -1),
    )
    totals = [0, 0, 0, 0, 0]  # ready, blocked, items, packed, no tracking
    have_items = have_tracking = False
    for s in sessions:
        d = details.get(s.path)
        if d is not None and d.failed:
            d = None
        status = _status(s, d, now)
        if q.status and status != q.status:
            continue
        opened = _opened(s)
        if q.only_never and (opened or status in _DONE_WITH):
            continue
        packed_keys = packed_order_keys(s.entry)
        items, courier, untracked = _dash(), _dash(""), None
        packed = None
        if d is None:
            if q.courier:
                continue
            ready = s.entry.get("fulfillable_orders")
            ready = ready if isinstance(ready, int) else 0
            blocked = blocked_orders(s.entry) or 0
            if packed_keys is not None:
                packed = min(len(packed_keys), ready)
        else:
            orders = _orders(d, q.courier)
            if q.courier and not orders:
                continue
            ready_orders = [o for o in orders if o.ready]
            ready, blocked = len(ready_orders), len(orders) - len(ready_orders)
            units = sum(o.items for o in ready_orders)
            items = _num(units)
            totals[2] += units
            have_items = True
            couriers = sorted({o.courier for o in orders if o.courier})
            text = ", ".join(couriers[:2]) + (f" +{len(couriers) - 2}" if len(couriers) > 2 else "")
            courier = _cell(text)
            if packed_keys is not None:
                packed = sum(o.key in packed_keys for o in ready_orders)
            untracked = _untracked(s, d, status)
            if untracked is not None:
                untracked = len(untracked & {o.key for o in orders})
        if not opened:
            packed_cell = _cell(_("Not in Packer"), -1, cls="dim")
        elif packed is None:
            packed_cell = _dash()
        else:
            packed_cell = _cell(_("{a} of {b}", a=f"{packed:,}", b=f"{ready:,}"), packed / ready if ready else 0)
            totals[3] += packed
        totals[0] += ready
        totals[1] += blocked
        totals[4] += untracked or 0
        have_tracking = have_tracking or untracked is not None
        view.add(
            [
                _cell(s.client), _session_cell(s.name), _badge(status), _num(ready), _num(blocked), items, packed_cell,
                _dash() if untracked is None else _num(untracked, "bad" if untracked else "dim"),
                courier,
            ],
            key=f"s|{s.path}",
        )
    if complete:
        view.total = [
            _cell(_("Total")), _cell(""), _cell(""), _num(totals[0]), _num(totals[1]),
            _num(totals[2]) if have_items else _dash(), _num(totals[3]),
            _num(totals[4]) if have_tracking else _dash(), _cell(""),
        ]
    out = view.sorted(q.sort)
    out["foot"] = _("Click a row to open the session")
    out["foot_right"] = _n("{n} session", "{n} sessions", len(view.rows))
    return out


def _check_view(q: Query, sessions: list, details: dict, now: datetime, today: date) -> dict:
    lists: dict = {"notpacked": [], "notrack": []}
    hidden = {"notpacked": 0, "notrack": 0}
    for s in sessions:
        d = details[s.path]
        if d.failed:
            continue
        status = _status(s, d, now)
        if status in _DONE_WITH:
            continue
        orders = _orders(d, q.courier)
        if not orders:
            continue
        packed = packed_order_keys(s.entry)
        if not _opened(s):
            hidden["notpacked"] += 1
        elif packed is not None:
            lists["notpacked"] += [(s, status, o) for o in orders if o.ready and o.key not in packed]
        if status == "packed" and not d.tracked:
            hidden["notrack"] += 1
        missing = _untracked(s, d, status)
        if missing:
            lists["notrack"] += [(s, status, o) for o in orders if o.key in missing]
    check = q.check if q.check in lists else "notpacked"
    view = _View(
        f"check-{check}",
        [
            _col(_("Order"), "mono"), _col(_("Client"), "b"), _col(_("Session"), "mono"), _col(_("Status")),
            _col(_("Courier")), _col(_("Items"), "n"), _col(_("Age"), "n"),
        ],
        (6, -1),
    )
    for s, status, o in lists[check]:
        age = max((today - s.day).days, 0)
        words = _("today") if age == 0 else _("{n} d", n=age)
        view.add(
            [
                _cell(o.number), _cell(s.client), _session_cell(s.name), _badge(status), _cell(o.courier),
                _num(o.items), _cell(words, age),
            ],
            key=f"o|{s.path}|{o.number}",
        )
    out = view.sorted(q.sort)
    out["segments"] = [
        {"key": key, "label": _(label), "count": f"{len(lists[key]):,}", "on": key == check}
        for key, label in _CHECKS
    ]
    n = hidden[check]
    if n and check == "notpacked":
        out["foot"] = _n(
            "{n} session was never opened in Packer, so it is not listed here.",
            "{n} sessions were never opened in Packer, so they are not listed here.",
            n,
        )
        out["show_them"] = _("Show them")
    elif n:
        out["foot"] = _n(
            "{n} session has no tracking at all, so it is not listed here.",
            "{n} sessions have no tracking at all, so they are not listed here.",
            n,
        )
    out["foot_right"] = _("Click a row to open the order")
    return out


def _counted(sessions: list, details: dict, now: datetime) -> list:
    """(session, details) of the sessions the totals take in, oldest first."""
    return [
        (s, details[s.path])
        # Oldest first, so the newest copy of an order wins.
        for s in sorted(sessions, key=lambda s: (s.day, _session_cell(s.name)["v"]))
        if not details[s.path].failed and _status(s, details[s.path], now) != "abandoned"
    ]


def _once(pairs: list) -> dict:
    """(client, order key) -> (session, order): ready orders, the latest session's copy."""
    found = {}
    for s, d in pairs:
        for o in d.orders:
            if o.ready:
                found[(s.client_id, o.key)] = (s, o)
    return found


def _clients_view(q: Query, sessions: list, details: dict, now: datetime, spans: tuple) -> dict:
    groups: dict = {}  # client id -> [name, orders now, before, items, one-product, sessions]
    for index, (start, end) in enumerate(spans):
        pairs = [(s, d) for s, d in _counted(sessions, details, now) if start <= s.day <= end]
        for s, o in _once(pairs).values():
            row = groups.setdefault(s.client_id, [s.client, 0, 0, 0, 0, 0])
            if index:
                row[2] += 1
            else:
                row[1] += 1
                row[3] += o.items
                row[4] += len(o.skus) == 1
        if not index:
            for s, _d in pairs:
                groups.setdefault(s.client_id, [s.client, 0, 0, 0, 0, 0])[5] += 1

    def cells(name, orders, before, items, one, count):
        delta = orders - before
        if before:
            sign = "+" if delta > 0 else "−" if delta < 0 else ""
            change = _cell(f"{sign}{abs(delta):,} ({sign}{round(abs(delta) / before * 100)}%)", delta, own=True)
        else:
            change = _dash(delta)
        return [
            _cell(name), _num(orders, "b"), _num(before, "dim"), change, _num(items),
            _cell(f"{items / orders:.1f}", items / orders) if orders else _dash(),
            _cell(f"{round(one / orders * 100)}%", one / orders) if orders else _dash(),
            _num(count),
        ]

    view = _View(
        "clients",
        [
            _col(_("Client"), "b"),
            _col(_("Orders, {period}", period=range_text(spans[0])), "n"),
            _col(_("Orders, {period}", period=range_text(spans[1])), "n"),
            _col(_("Change"), "n"), _col(_("Items"), "n"), _col(_("Items per order"), "n"),
            _col(_("One-product orders"), "n"), _col(_("Sessions"), "n"),
        ],
        (1, -1),
    )
    for client_id, row in groups.items():
        view.add(cells(*row), key=f"c|{client_id}")
    view.total = cells(_("Total"), *(sum(r[i] for r in groups.values()) for i in range(1, 6)))
    out = view.sorted(q.sort)
    out["foot"] = _("An order that appears in two sessions is counted once.")
    out["foot_right"] = _("Click a row to see the client's sessions")
    return out


def _products_view(q: Query, sessions: list, details: dict, now: datetime) -> dict:
    products: dict = {}  # (client id, sku) -> [client, name, units, orders]
    orders: dict = {}  # client id -> ready orders
    for s, o in _once(_counted(sessions, details, now)).values():
        orders[s.client_id] = orders.get(s.client_id, 0) + 1
        for sku, name, quantity in o.skus:
            row = products.setdefault((s.client_id, sku, "" if sku else name), [s.client, name, 0, 0])
            row[1] = name or row[1]
            row[2] += quantity
            row[3] += 1
    most = max((r[2] for r in products.values()), default=0) or 1
    view = _View(
        "products",
        [
            _col(_("SKU"), "mono"), _col(_("Product"), "grow"), _col(_("Client")), _col(_("Units"), "n b"),
            _col(_("In orders"), "n"), _col(_("% of client's orders"), "n"),
        ],
        (3, -1),
    )
    for (client_id, sku, _unnamed), (client, name, units, count) in products.items():
        share = count / orders[client_id]
        view.add([
            _cell(sku) if sku else _dash(""), _cell(name), _cell(client), _cell(f"{units:,}", units, bar=round(units / most * 100)),
            _num(count), _cell(f"{round(share * 100)}%", share),
        ])
    out = view.sorted(q.sort)
    out["foot"] = _("An order that appears in two sessions is counted once.")
    out["foot_right"] = _n("{n} product", "{n} products", len(view.rows))
    return out


def _bars(items: list) -> list:
    """(label, value, part, sessions) as the page draws one chart."""
    top = max((v for _l, v, _p, _n in items), default=0) or 1
    crowded = len(items) > 14
    step = len(items) // 14 + 1
    return [
        {
            "label": label if not crowded or i % step == 0 else "",
            "value": "" if crowded and value != top else f"{round(value):,}",
            "height": round(value / top * 86, 1),
            "max": value == top,
            "part": part,
            "title": f"{label}: {round(value):,} · " + _n("{n} session", "{n} sessions", count),
            "name": label,
            "count": value,
        }
        for i, (label, value, part, count) in enumerate(items)
    ]


def _days_view(sessions: list, details: dict, now: datetime, span: tuple) -> dict:
    start, end = span
    pairs = _counted(sessions, details, now)
    first: dict = {}  # an order counts once, on its first session
    for s, d in pairs:
        for o in d.orders:
            if o.ready:
                first.setdefault((s.client_id, o.key), s.day)
    days: dict = {}
    for day in first.values():
        days[day] = days.get(day, 0) + 1
    made: dict = {}
    for s, _d in pairs:
        made[s.day] = made.get(s.day, 0) + 1

    weeks = []
    monday = start - timedelta(days=start.weekday())
    while monday <= end:
        within = [monday + timedelta(days=i) for i in range(7)]
        weeks.append((
            _day(monday),
            sum(days.get(d, 0) for d in within),
            monday < start or monday + timedelta(days=4) > end,
            sum(made.get(d, 0) for d in within),
        ))
        monday += timedelta(days=7)

    weekdays = []
    calendar = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    for number, label in enumerate(_WEEKDAYS):
        dates = [d for d in calendar if d.weekday() == number]
        orders = sum(days.get(d, 0) for d in dates)
        if number >= 5 and not orders:
            continue
        weekdays.append((
            _(label), orders / len(dates) if dates else 0, False, sum(made.get(d, 0) for d in dates),
        ))
    return {
        "charts": [
            {
                "title": _("Orders per week"),
                "note": _("Week starting Monday. Outlined: only part of the week is in the period."),
                "bars": _bars(weeks),
            },
            {
                "title": _("Average orders per weekday"),
                "note": _("Total orders divided by the number of those days."),
                "bars": _bars(weekdays),
            },
        ] if first else [],
        "foot": _("Counted on the day the session was created, not the day the customer ordered."),
        "foot_right": _n("{n} order", "{n} orders", len(first)),
    }


def _speed(pairs: list) -> tuple:
    """(orders, list seconds, scanning seconds, scanned orders), pooled."""
    lists = [packing for _s, d in pairs for packing in d.lists]
    # A list packed twice (whole session, then by list) counts its orders once.
    orders = len({(s.path, o.key) for s, d in pairs for packing in d.lists for o in packing.orders})
    timed = [o.seconds for packing in lists for o in packing.orders if o.seconds]
    return orders, sum(packing.seconds for packing in lists), sum(timed), len(timed)


def _speed_cells(orders: int, seconds: float, scanning: float, timed: int) -> list:
    return [
        _num(orders, "n"),
        _cell(_duration(seconds), round(seconds)),
        _cell(f"{orders / seconds * 3600:.1f}", orders / seconds * 3600, cls="b") if seconds else _dash(),
        _cell(_("{n} s", n=round(scanning / timed)), scanning / timed) if timed else _dash(),
    ]


def _packing_view(q: Query, sessions: list, details: dict, now: datetime) -> dict:
    pairs = _counted(sessions, details, now)
    done = [(s, d) for s, d in pairs if d.lists and not d.unfinished and is_fully_packed(s.entry)]
    covered = _(
        "{a} of {b} sessions. The others were not packed in Packer or have unfinished lists.",
        a=len(done), b=len(pairs),
    )
    speed = [
        _col(_("Orders packed"), "n"), _col(_("Packing time"), "n"), _col(_("Orders per hour"), "n b"),
        _col(_("Scanning one order"), "n"),
    ]
    between = _("Orders per hour includes the time between orders.")
    if q.pack == "session":
        view = _View("packing-session", [_col(_("Client"), "b"), _col(_("Session"), "mono"), *speed], (1, -1))
        for s, d in done:
            view.add([_cell(s.client), _session_cell(s.name), *_speed_cells(*_speed([(s, d)]))], key=f"s|{s.path}")
        foot, right = between, covered
    elif q.pack == "packer":
        workers: dict = {}  # name -> [lists, order count, items]
        for s, d in done:
            seen = set()
            for number, packing in enumerate(d.lists):
                for o in packing.orders:
                    if o.key in seen:
                        continue
                    seen.add(o.key)
                    row = workers.setdefault(o.worker, [set(), 0, 0])
                    row[0].add((s.path, number))
                    row[1] += 1
                    row[2] += o.items
        view = _View(
            "packing-packer",
            [_col(_("Packer"), "b"), _col(_("Lists finished"), "n"), _col(_("Orders packed"), "n"),
             _col(_("Items"), "n")],
            (0, 1),
        )
        for name, (lists, orders, items) in workers.items():
            view.add([_cell(name or _("Unknown")), _num(len(lists)), _num(orders), _num(items)])
        foot, right = _("Only finished lists, because only they name the packer."), covered
    else:
        view = _View(
            "packing-client",
            [_col(_("Client"), "b"), *speed, _col(_("Sessions counted"), "n")],
            (0, 1),
        )
        everyone: dict = {}
        for s, d in pairs:
            everyone[s.client_id] = everyone.get(s.client_id, 0) + 1
        groups: dict = {}
        for s, d in done:
            groups.setdefault(s.client_id, []).append((s, d))
        for client_id, mine in groups.items():
            view.add([
                _cell(mine[0][0].client), *_speed_cells(*_speed(mine)),
                _cell(_("{a} of {b}", a=len(mine), b=everyone[client_id]), len(mine) / everyone[client_id],
                      cls="dim"),
            ])
        view.total = [
            _cell(_("Total")), *_speed_cells(*_speed(done)),
            _cell(_("{a} of {b}", a=len(done), b=len(pairs))),
        ]
        foot, right = between, covered
    out = view.sorted(q.sort)
    out["segments"] = [{"key": key, "label": _(label), "count": "", "on": key == q.pack} for key, label in _PACKS]
    out["foot"], out["foot_right"] = foot, right
    return out


# --- the page -------------------------------------------------------------------


def _options(values: list, chosen: str) -> list:
    return [{"key": key, "label": label, "on": key == chosen} for key, label in values]


def reports_state(
    *,
    q: Query,
    sessions: list,
    clients: dict,  # client id -> name
    details: dict,  # path -> Details, for the sessions read so far
    now: datetime,
    listing: tuple | None,  # (clients read, clients) while the session lists are read
    lost: bool,
    unreadable_clients: int = 0,
    pending: frozenset = frozenset(),  # paths being read again
    compare: dict | None = None,  # compare_state.state(), for that tab
) -> dict:
    """The map the page draws."""
    today = now.date()
    now_span, before_span = ranges(q, today)
    # Compare reads for itself and has no dates.
    wanted = [] if q.tab == "compare" else needed(q, sessions, today)
    read = sum(s.path in details and s.path not in pending for s in wanted)
    complete = listing is None and read == len(wanted)

    couriers = sorted({o.courier for s in wanted if s.path in details for o in details[s.path].orders if o.courier})
    statuses = sorted({_status(s, details.get(s.path), now) for s in wanted}, key=_status_word)
    state = {
        "tabs": [{"key": key, "label": _(label), "on": key == q.tab} for key, label in TABS],
        "client_label": clients.get(q.client) or _("All clients"),
        "clients": _options([("", _("All clients")), *sorted(clients.items(), key=lambda c: c[1].casefold())], q.client),
        "period_label": _(dict(PERIODS).get(q.period, N_("Your dates"))),
        "period_text": range_text(now_span),
        "periods": _options([(key, _(label)) for key, label in PERIODS], q.period),
        "from": (q.start or now_span[0]).isoformat(),
        "to": (q.end or now_span[1]).isoformat(),
        "statuses": [],
        "couriers": [],
        "only_never": "",
        "reading": "",
        "unreadable": [],
        "offline": _("The server can't be reached") if lost else "",
        "empty": "",
        "segments": [],
        "table": None,
        "charts": [],
        "foot": "",
        "foot_right": "",
        "show_them": "",
        "compare": None,
    }
    if q.tab == "compare":
        state["clients"] = [o for o in state["clients"] if o["key"]]
        for option in state["clients"]:
            option["on"] = bool(compare) and option["label"] == compare.get("client_label")
        state.update(compare or {})
        return state
    if listing is not None:
        state["reading"] = _("Reading clients: {n} of {total}", n=listing[0], total=listing[1])
    elif read < len(wanted):
        state["reading"] = _("Reading {n} of {total} sessions", n=read, total=len(wanted))
    failed = sum(details[s.path].failed for s in wanted if s.path in details)
    if failed:
        state["unreadable"].append(_n(
            "{n} session couldn't be read and is not counted.",
            "{n} sessions couldn't be read and are not counted.",
            failed,
        ))
    if unreadable_clients:
        state["unreadable"].append(_n("{n} client couldn't be read.", "{n} clients couldn't be read.", unreadable_clients))

    if q.tab == "sessions":
        state["statuses"] = _options([("", _("All")), *((s, _status_word(s)) for s in statuses)], q.status)
        state["status_label"] = _status_word(q.status) if q.status else _("All")
        if q.only_never:
            state["only_never"] = _("Not in Packer")
    if q.tab in ("sessions", "check"):
        state["couriers"] = _options([("", _("All")), *((c, c) for c in couriers)], q.courier)
        state["courier_label"] = q.courier or _("All")

    # The period before is only read for Clients; every other view filters to the period.
    current = [s for s in wanted if now_span[0] <= s.day <= now_span[1]]
    if q.tab == "sessions":
        if not wanted and listing is not None:
            return state
        view = _sessions_view(q, current, details, now, complete)
    elif not complete:
        return state  # never half totals
    elif q.tab == "check":
        view = _check_view(q, current, details, now, today)
    elif q.tab == "clients":
        view = _clients_view(q, wanted, details, now, (now_span, before_span))
    elif q.tab == "products":
        view = _products_view(q, current, details, now)
    elif q.tab == "days":
        view = _days_view(current, details, now, now_span)
    else:
        view = _packing_view(q, current, details, now)

    for name in ("segments", "foot", "foot_right", "show_them"):
        if name in view:
            state[name] = view.pop(name)
    if "charts" in view:
        state["charts"] = view["charts"]
        if not view["charts"]:
            state["empty"] = _("Nothing here for this period.")
    else:
        state["table"] = view
        if not view["rows"]:
            state["empty"] = _("Nothing here for this period.")
    return state


def with_sort(q: Query, table: str, column: int) -> Query:
    """A header click: the same column turns round, another starts ascending."""
    current = q.sort.get(table)
    direction = -current[1] if current and current[0] == column else 1
    return replace(q, sort={**q.sort, table: (column, direction)})


def export_rows(state: dict, decimal: str = ".") -> list[list]:
    """The open view as CSV rows: numbers without thousands separators."""

    def value(cell: dict):
        if cell.get("blank"):
            return ""
        if "export" in cell:
            return cell["export"]
        text = cell["t"]
        if isinstance(cell["v"], (int, float)):
            # A plain count or a one-decimal figure is written as a number.
            plain = text.replace(",", "")
            if plain.isdigit():
                return plain
            if plain.replace(".", "", 1).isdigit():
                return plain.replace(".", decimal)
        return text if cell.get("own") else _safe(text)  # "+12 (+5%)" is ours

    if state["charts"]:
        rows = []
        for chart in state["charts"]:
            rows.append([chart["title"], _("Orders")])
            rows += [[b["name"], f"{b['count']:.1f}".removesuffix(".0").replace(".", decimal)] for b in chart["bars"]]
            rows.append([])
        return rows[:-1]
    table = state["table"]
    if not table:
        return []
    kept = [i for i, c in enumerate(table["columns"]) if not c.get("skip")]
    rows = [[table["columns"][i]["title"] for i in kept]]
    rows += [[value(row["cells"][i]) for i in kept] for row in table["rows"]]
    if table["total"]:
        rows.append([value(table["total"][i]) for i in kept])
    return rows


def _safe(text: str) -> str:
    """Product and client names are outside text: a spreadsheet must not run one."""
    if text[:1] in ("=", "@", "+", "-", "\t", "\r"):
        return "'" + text
    return text
