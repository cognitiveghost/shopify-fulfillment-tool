"""What the Today page draws: every client's open sessions and their next step.

One pure function: what has been read in, one map out. No Qt and no I/O. A
session's stage word, tone and rules are Browse's (gui/browse_state.py and
shopify_tool/session_lifecycle.py), never a second copy.
"""

from datetime import datetime, timedelta

from gui.browse_state import _STATUS_LABELS, _TONES, _dot
from shared.i18n import N_, _, _n
from shopify_tool.session_lifecycle import (
    FULL_SESSION_KEY,
    blocked_orders,
    display_status,
    last_activity,
    packing_completion,
    parse_created_at,
)
from shopify_tool.shipments import order_key

# Open sessions untouched for longer than this get one line per client.
OLDER_AFTER_DAYS = 14
FINISHED_DAYS = 2

# What needs a person first, then what is being packed. Its keys are the open
# stages; "shipped" and "closed" are finished, anything else is set aside.
# The order is the page's order: each stage gets its own heading.
_ORDER = ("paused", "stale", "incomplete", "packed", "analysed", "loaded", "packing")
# stage -> (what the button does, its words). Packing has no next step.
_ACTIONS = {
    "loaded": ("run", N_("Run analysis")),
    "analysed": ("export", N_("Export packing lists")),
    "packed": ("tracking", N_("Add tracking")),
    "paused": ("open", N_("Open session")),
    "stale": ("open", N_("Open session")),
    "incomplete": ("open", N_("Open session")),
}


# Order numbers a row names before it says how many more; the tooltip has all.
UNTRACKED_SHOWN = 3

# The stages a person can finish from the page: packed with no tracking to come,
# or analysed and never going to Packing Tool.
CLOSABLE = ("packed", "analysed")


def row_key(client_id: str, session_name: str) -> str:
    """How the page names a row. Two clients can hold the same session name."""
    return f"{client_id}/{session_name}"


def action_for(entry: dict, now: datetime) -> str:
    """The next step's name for one session, or "" when it has none."""
    return _ACTIONS.get(display_status(entry, now), ("", ""))[0]


def _int(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _total_orders(entry: dict) -> int | None:
    stats = entry.get("statistics")
    for value in (entry.get("total_orders"), stats.get("total_orders") if isinstance(stats, dict) else None):
        if _int(value):
            return value
    return None


def _orders_text(n: int) -> str:
    return _n("{n} order", "{n} orders", n)


def packed_orders(entry: dict) -> tuple[int, int] | None:
    """(packed, total) orders across the session's packing lists, or None.

    None when a list didn't record its order count, or a finished list didn't
    record which orders it packed: then only the lists can be counted.
    """
    stats = entry.get("statistics")
    stats = stats if isinstance(stats, dict) else {}
    counts = stats.get("packing_list_orders")
    names = [n for n in stats.get("packing_lists") or [] if isinstance(n, str)]
    if not isinstance(counts, dict) or not names or any(_int(counts.get(n)) is None for n in names):
        return None
    total = sum(counts[n] for n in names)
    progress = entry.get("packing_progress")
    progress = progress if isinstance(progress, dict) else {}

    def done(key) -> int | None:
        block = progress.get(key)
        if not isinstance(block, dict):
            return 0
        orders = block.get("completed_orders")
        if isinstance(orders, list):
            return len({o for o in orders if isinstance(o, str)})
        return None if block.get("status") == "completed" else 0

    if FULL_SESSION_KEY in progress:
        whole = done(FULL_SESSION_KEY)
        return None if whole is None else (min(whole, total), total)
    per_list = [done(name) for name in names]
    if any(n is None for n in per_list):
        return None
    return sum(min(n, counts[name]) for n, name in zip(per_list, names, strict=True)), total


def _stands(entry: dict, status: str) -> tuple[str, int | None]:
    """("31 of 48 orders packed", bar percent or None) for one open session."""
    total = _total_orders(entry)
    if status == "loaded":
        return _("Not analysed yet"), None
    if status == "analysed":
        if total is None:
            return _("Analysed"), None
        blocked = blocked_orders(entry)
        if blocked is None:
            return _orders_text(total), None
        return _("{ready} Ready, {blocked} Blocked", ready=max(total - blocked, 0), blocked=blocked), None
    orders = packed_orders(entry)
    if orders and orders[1]:
        packed, of = orders
        return _("{packed} of {total} orders packed", packed=packed, total=of), round(packed / of * 100)
    packed, of = packing_completion(entry)
    if not of:
        return "", None
    return _("{packed} of {total} packing lists packed", packed=packed, total=of), round(packed / of * 100)


def untracked_orders(entry: dict) -> list[str]:
    """Packed orders with no tracking number, when the others have one.

    Empty when none has: a session nobody adds tracking to would list them all.
    """
    tracked = entry.get("tracked_orders")
    progress = entry.get("packing_progress")
    if not tracked or not isinstance(progress, dict):
        return []
    missing = {}
    for block in progress.values():
        orders = block.get("completed_orders") if isinstance(block, dict) else None
        for order in orders if isinstance(orders, list) else []:
            if isinstance(order, str) and order and order_key(order) not in tracked:
                missing[order_key(order)] = order
    return [missing[key] for key in sorted(missing, key=lambda k: (len(k), k))]


def _untracked_text(orders: list[str]) -> str:
    if not orders:
        return ""
    shown = ", ".join(orders[:UNTRACKED_SHOWN])
    if len(orders) <= UNTRACKED_SHOWN:
        return _("No tracking: {orders}", orders=shown)
    return _("No tracking: {orders} and {n} more", orders=shown, n=len(orders) - UNTRACKED_SHOWN)


def clock_text(moment: datetime, now: datetime) -> str:
    """"today 14:02", "yesterday 16:40", or "12-20 09:00"."""
    days = (now.date() - moment.date()).days
    if days <= 0:
        return _("today {time}", time=f"{moment:%H:%M}")
    if days == 1:
        return _("yesterday {time}", time=f"{moment:%H:%M}")
    return f"{moment:%m-%d %H:%M}"


def _label(status: str) -> str:
    return _(_STATUS_LABELS[status]) if status in _STATUS_LABELS else status.capitalize()


def _finished_at(entry: dict) -> datetime | None:
    # Closing stamps status_updated_at, and tracking only shipments.csv.
    stamps = [last_activity(entry)]
    stamps += [parse_created_at(entry.get(key)) for key in ("status_updated_at", "tracked_at")]
    return max((s for s in stamps if s is not None), default=None)


def _sessions(clients: dict, names: dict, now: datetime) -> tuple[list, list, list]:
    """(open rows in order, finished rows, "3 older sessions" lines)."""
    rows, finished, older = [], [], []
    for client_id, sessions in clients.items():
        client = names.get(client_id) or client_id
        old = 0
        for entry in sessions or []:
            name = entry.get("session_name") if isinstance(entry, dict) else None
            if not isinstance(name, str) or not name:
                continue
            status = display_status(entry, now)
            if status in ("shipped", "closed"):
                when = _finished_at(entry)
                if when is not None and now - when <= timedelta(days=FINISHED_DAYS):
                    total = _total_orders(entry)
                    finished.append((when, {
                        "client": client,
                        "session": name,
                        "label": _label(status),
                        "tone": _TONES.get(status, "neutral"),
                        "dot": _dot(status),
                        "orders": _orders_text(total) if total else "",
                    }))
                continue
            if status not in _ORDER:
                continue
            active = last_activity(entry)
            if active is not None and now - active > timedelta(days=OLDER_AFTER_DAYS):
                old += 1
                continue
            stands, pct = _stands(entry, status)
            comment = entry.get("comments")
            action, words = _ACTIONS.get(status, ("", ""))
            # A date that can't be read sorts first: it may be the oldest.
            order = (_ORDER.index(status), active.timestamp() if active else 0.0, client, name)
            missing = untracked_orders(entry) if status == "packed" else []
            rows.append((order, {
                "key": row_key(client_id, name),
                "client": client,
                "session": name,
                "stage": status,
                "comment": comment.strip() if isinstance(comment, str) else "",
                "label": _label(status),
                "tone": _TONES.get(status, "neutral"),
                "dot": _dot(status),
                "stands": stands,
                "pct": pct,
                "when": clock_text(active, now) if active else "",
                "action": action,
                "closable": status in CLOSABLE,
                "untracked": _untracked_text(missing),
                "untracked_all": ", ".join(missing),
                "action_label": _(words) if words else "",
            }))
        if old:
            older.append((client, _(
                "{client}: {sessions} in Browse",
                client=client,
                sessions=_n("{n} older session is", "{n} older sessions are", old),
            )))
    return (
        [row for _order, row in sorted(rows, key=lambda r: r[0])],
        [row for _when, row in sorted(finished, key=lambda r: r[0], reverse=True)],
        [line for _client, line in sorted(older)],
    )


def today_state(
    *,
    clients: dict,
    names: dict,
    now: datetime,
    reading: tuple[int, int] | None,
    updated: datetime | None,
    lost: bool,
) -> dict:
    """The map the Today page draws.

    `clients` is {client id: its sessions, or None when it couldn't be read}.
    `reading` is (clients read, clients to read) while a run is going.
    `updated` is when the last full run finished. `lost` is a server that
    can't be reached: the rows stay and their buttons go off.
    """
    rows, finished, older = _sessions(clients, names, now)
    unreadable = [
        _("CLIENT_{client_id} could not be read", client_id=client_id)
        for client_id, sessions in clients.items()
        if sessions is None
    ]
    need = sum(1 for row in rows if row["action"])

    if rows or finished or older or unreadable:
        view = "list"
    elif lost:
        view = "lost"
    elif reading is not None or updated is None:
        view = "loading"
    elif not clients:
        view = "no_clients"
    else:
        view = "nothing"

    summary = ""
    if view == "list":
        summary = _n("{n} open session", "{n} open sessions", len(rows))
        if need:
            summary = _("{sessions}, {n} need you", sessions=summary, n=need)
    read_note = ""
    if reading is not None and view == "list":
        read_note = _("Reading {done} of {total} clients…", done=reading[0], total=reading[1])
    elif updated is not None and view in ("list", "nothing"):
        read_note = _("updated {time}", time=f"{updated:%H:%M}")

    return {
        "view": view,
        "summary": summary,
        "read_note": read_note,
        "need": need,
        "offline": lost,
        "offline_note": (
            _("The server can't be reached. Showing what was read at {time}.", time=f"{updated:%H:%M}")
            if lost and updated
            else _("The server can't be reached.") if lost else ""
        ),
        "rows": rows,
        "finished": finished,
        "older": older,
        "unreadable": unreadable,
    }
