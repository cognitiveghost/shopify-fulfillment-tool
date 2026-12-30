"""What "Compare with shop" draws on the Reports page. No Qt and no I/O."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from gui.reports_state import _cell, _col, _dash, _day, _session_cell, _View, range_text
from shared.i18n import N_, _, _n
from shopify_tool import shop_compare as sc

_SEGMENTS = (
    (sc.MISSED, N_("Missed")),
    (sc.CANCELLED, N_("Cancelled")),
    (sc.CHANGED, N_("Changed")),
    (sc.OPEN, N_("Packed, still open")),
    (sc.SENT, N_("Sent, not packed")),
)
# These two need the file to say what the shop did with an order.
_NEED_STATUS = (sc.CANCELLED, sc.SENT)
_STATUS_WORDS = {
    "fulfilled": N_("Fulfilled"),
    "unfulfilled": N_("Unfulfilled"),
    "partial": N_("Partly fulfilled"),
}
_PAYMENTS = {
    "paid": N_("Paid in full"),
    "pending": N_("Payment pending"),
    "refunded": N_("Refunded"),
    "partially_refunded": N_("Partly refunded"),
    "partially_paid": N_("Partly paid"),
    "authorized": N_("Authorised"),
    "voided": N_("Voided"),
}
_SHOWN_CHANGES = 2


def units(value: float) -> str:
    return str(int(value)) if value == int(value) else str(value)


def _word(table: dict, value: str) -> str:
    return _(table[value]) if value in table else value.replace("_", " ").capitalize()


def _age(day: date | None, today: date) -> str:
    if day is None:
        return ""
    days = max((today - day).days, 0)
    return _("today") if days == 0 else _("{n} d", n=days)


def _dated(day: date | None, today: date) -> dict:
    if day is None:
        return _dash("")
    age = _age(day, today)
    return _cell(f"{_day(day)} · {age}", day.isoformat(), own=True)


def change_text(changes: tuple) -> str:
    parts = []
    for name, theirs, ours in changes[:_SHOWN_CHANGES]:
        if not ours:
            parts.append(_("{p} ×{a} only in the shop", p=name, a=units(theirs)))
        elif not theirs:
            parts.append(_("{p} ×{a} only with us", p=name, a=units(ours)))
        else:
            parts.append(_("{p}: shop {a}, ours {b}", p=name, a=units(theirs), b=units(ours)))
    if len(changes) > _SHOWN_CHANGES:
        parts.append(f"+{len(changes) - _SHOWN_CHANGES}")
    return "; ".join(parts)


def _where(row: sc.Row) -> str:
    name = row.session.name if row.session else ""
    if row.where == sc.BLOCKED:
        return _("Blocked in {s}", s=name)
    if row.where == sc.LOADED:
        return _("Loaded in {s}, not analysed", s=name)
    if row.where == sc.EXCLUDED:
        return _("Excluded in {s}", s=name)
    if row.where == sc.READY:
        return _("Ready in {s}, not packed", s=name)
    return _("In no session")


def _with_us(row: sc.Row, today: date) -> dict:
    if not row.packed:
        if row.tracking:
            return _cell(_("Has tracking"))
        return _cell(_("Not packed yet"), cls="bad")
    day = row.packed_on
    if day is None:
        return _cell(_("Packed"))
    return _cell(_("Packed {d}", d=_day(day)), day.isoformat(), own=True)


def _shop_status(row: sc.Row) -> dict:
    order = row.order
    if order.cancelled:
        moment = order.cancelled
        text = _("Cancelled {d}", d=_day(moment.date())) if moment.year > 1 else _("Cancelled")
        return _cell(text, tone="danger")
    if order.refunded:
        return _cell(_("Refunded"), tone="danger")
    if order.status not in _STATUS_WORDS:
        return _dash("")
    tone = "success" if order.status == "fulfilled" else "warning"
    return _cell(_word(_STATUS_WORDS, order.status), tone=tone)


def _session(row: sc.Row) -> dict:
    return _session_cell(row.session.name) if row.session else _dash("")


def _tracking(row: sc.Row) -> dict:
    # A tab keeps Excel from turning a long number into 6.1E+11.
    if row.tracking:
        return _cell(row.tracking, export=f"\t{row.tracking}")
    return _dash("")


def _columns(which: str, has_status: bool) -> list:
    order = _col(_("Order"), "mono")
    if which == sc.MISSED:
        columns = [
            {**_col("", "ck"), "skip": True}, order, _col(_("Placed")), _col(_("Payment")),
            _col(_("Items"), "n"), _col(_("Where it stopped"), "grow"),
        ]
    elif which == sc.CANCELLED:
        columns = [
            order, _col(_("In the shop")), _col(_("With us")), _col(_("Session"), "mono"),
            _col(_("Courier")), _col(_("Tracking"), "mono grow"),
        ]
    elif which == sc.CHANGED:
        columns = [order, _col(_("What changed"), "b"), _col(_("With us")), _col(_("Session"), "mono grow")]
    elif which == sc.OPEN:
        columns = [
            order, _col(_("With us")), _col(_("In the shop")), _col(_("Courier")),
            _col(_("Tracking"), "mono"), _col(_("Session"), "mono grow"),
        ]
    else:
        columns = [
            order, _col(_("In the shop")), _col(_("With us")), _col(_("Session"), "mono"),
            _col(_("Courier"), "grow"),
        ]
    if not has_status:
        dropped = (_("Payment"), _("In the shop"))
        columns = [c for c in columns if c["title"] not in dropped]
    return [*columns, {**_col("", "go1"), "skip": True}]


def _cells(which: str, row: sc.Row, result, ticks: dict, has_status: bool, today: date) -> list:
    order = row.order
    number = _cell(order.number)
    if which == sc.MISSED:
        can = sc.can_tick(row)
        on = can and ticks.get(order.key, sc.ticked_by_default(row, result))
        placed = order.placed.astimezone().date() if order.placed else None
        cells = [
            _cell("", int(on), check=on, off=not can, id=order.key, label=order.number),
            number,
            _dated(placed, today),
            _cell(_word(_PAYMENTS, order.payment)) if order.payment else _dash(""),
            _cell(units(order.units), order.units),
            _cell(_where(row)),
        ]
        if not has_status:
            del cells[3]
    elif which == sc.CANCELLED:
        cells = [
            number, _shop_status(row), _with_us(row, today), _session(row),
            _cell(row.courier), _tracking(row),
        ]
    elif which == sc.CHANGED:
        cells = [number, _cell(change_text(row.changes)), _with_us(row, today), _session(row)]
    elif which == sc.OPEN:
        cells = [
            number, _with_us(row, today), _shop_status(row), _cell(row.courier),
            _tracking(row) if row.tracking else _cell(_("None"), "", cls="bad"), _session(row),
        ]
        if not has_status:
            del cells[2]
    else:
        cells = [number, _shop_status(row), _with_us(row, today), _session(row), _cell(row.courier)]
    cells.append(_cell("", "", open=order.key, label=_("Open in shop")))
    return cells


_DEFAULT_SORT = {sc.MISSED: (2, 1)}


def view(which: str, result, ticks: dict, has_status: bool, sort: dict, today: date) -> dict:
    """The open list as a Reports table. A row's key is "cmp|<order key>"."""
    name = f"compare-{which}" + ("" if has_status else "-bare")
    table = _View(name, _columns(which, has_status), _DEFAULT_SORT.get(which, (0, 1)))
    for row in result.lists[which]:
        table.add(_cells(which, row, result, ticks, has_status, today), key=f"cmp|{row.order.key}")
    return table.sorted(sort)


def ticked(result, ticks: dict) -> list:
    """Order keys a new session would take."""
    return [
        row.order.key
        for row in result.lists[sc.MISSED]
        if sc.can_tick(row) and ticks.get(row.order.key, sc.ticked_by_default(row, result))
    ]


def _summary(result, shop, files: int) -> str:
    to_check = sum(len(rows) for rows in result.lists.values())
    values = {
        "t": f"{result.total:,}", "d": f"{to_check:,}", "a": f"{result.agree:,}",
        "n": f"{result.came_after:,}", "p": f"{result.packed_today:,}",
    }
    if files > 1:
        text = _(
            "{t} orders in the files: {d} to check, {a} agree, {n} came after the last "
            "session, {p} packed today.",
            **values,
        )
    else:
        text = _(
            "{t} orders in the file: {d} to check, {a} agree, {n} came after the last "
            "session, {p} packed today.",
            **values,
        )
    if result.unknown:
        text += " " + _n(
            "{n} has a status the app doesn't know.",
            "{n} have a status the app doesn't know.",
            result.unknown,
        )
    if result.fulfilled_nowhere and shop.has_status:
        text += " " + _n(
            "{n} fulfilled order is in no session.",
            "{n} fulfilled orders are in no session.",
            result.fulfilled_nowhere,
        )
    return text


def _file_time(modified: float, today: date) -> str:
    when = datetime.fromtimestamp(modified)
    clock = when.strftime("%H:%M")
    return clock if when.date() == today else f"{_day(when.date())} {clock}"


def _file_name(paths: list) -> str:
    return Path(paths[0]).name if len(paths) == 1 else _("{n} files", n=len(paths))


def file_menu(paths: list, recent: list, today: date) -> list:
    """Recent choices, the open one marked. `recent` is (paths, modified)."""
    return [
        {
            "key": str(index),
            "label": f"{_file_name(files)} · {_file_time(modified, today)}",
            "on": files == paths,
        }
        for index, (files, modified) in enumerate(recent)
    ]


def state(
    *,
    client_name: str,
    paths: list,
    recent: list,
    shop,  # sc.Shop or None
    result,  # sc.Comparison or None
    which: str,
    ticks: dict,
    sort: dict,
    today: date,
    reading: str = "",
    error: str = "",
    newest: dict | None = None,
    ask: bool = False,
    fulfilled_waits: bool = False,
    blocked: str = "",
) -> dict:
    """The keys of the page's state that Compare fills."""
    label = _("None")
    span = ""
    if shop is not None:
        label = _file_name(paths)
        span = _file_time(shop.modified, today)
        if shop.first:
            span = f"{range_text((shop.first, shop.last))} · {span}"
    compare = {
        "file_label": label,
        "file_span": span,
        "files": file_menu(paths, recent, today),
        "start": None,
        "ask": None,
        "warnings": [],
        "action": "",
        "action_off": "",
        "switch": None,
    }
    out = {"client_label": client_name, "compare": compare, "reading": reading}
    if error:
        compare["warnings"].append(error)
    if reading and result is None:
        return out
    if shop is None:
        compare["start"] = {
            "drop": _("Drop the shop's orders export here"),
            "open": _("Open the shop"),
            "choose": _("Choose file…"),
            "note": _("Best: all orders from the last 30 days."),
            "newest": newest,
        }
        return out
    if result is None:
        return out
    if ask:
        compare["ask"] = {
            "title": _("These files have no order status") if len(paths) > 1
            else _("This file has no order status"),
            "text": _("Are all {n} orders still open in the shop?", n=f"{len(shop.orders):,}"),
            "yes": _("Yes, compare"),
            "choose": _("Choose another file…"),
        }
        return out

    if result.total and not result.matched:
        compare["warnings"].append(
            _("None of these orders are in {client}'s sessions. Right client?", client=client_name)
        )
    if shop.conflicts:
        compare["warnings"].append(_n(
            "{n} order number is in two files with different items. The newest file is used.",
            "{n} order numbers are in two files with different items. The newest file is used.",
            shop.conflicts,
        ))
    if result.unreadable:
        out["unreadable"] = [_n(
            "{n} session couldn't be read. Orders in it may be listed as missed.",
            "{n} sessions couldn't be read. Orders in them may be listed as missed.",
            result.unreadable,
        )]
    blank = [] if shop.has_status else list(_NEED_STATUS)
    out["segments"] = [
        {
            "key": key,
            "label": _(text),
            "count": "–" if key in blank else f"{len(result.lists[key]):,}",
            "on": key == which,
            "off": _("The file doesn't say") if key in blank else "",
        }
        for key, text in _SEGMENTS
    ]
    if shop.has_status:
        compare["switch"] = {"on": fulfilled_waits, "label": _("Fulfilled orders may not be sent yet")}
    if which == sc.MISSED and result.lists[sc.MISSED]:
        count = len(ticked(result, ticks))
        compare["action"] = _n("New session with {n} order", "New session with {n} orders", count)
        compare["action_off"] = blocked or ("" if count else _("Tick the orders to take."))
    out["table"] = view(which, result, ticks, shop.has_status, sort, today)
    if not out["table"]["rows"]:
        out["empty"] = _("Nothing here")
    out["foot"] = _summary(result, shop, len(paths))
    out["foot_right"] = _("Click a row to open the order")
    return out


def newest_line(found: list, today: date) -> dict | None:
    """The start screen's "Newest in Downloads", or None."""
    if not found:
        return None
    orders = sum(export.orders for export in found)
    return {
        "title": _("Newest in Downloads"),
        "name": found[0].source.name,
        "meta": _n("{n} order", "{n} orders", orders) + " · " + _file_time(found[0].modified, today),
        "use": _("Use"),
    }

