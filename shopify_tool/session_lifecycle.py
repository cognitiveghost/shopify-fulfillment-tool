"""Derive a session's stage from analysis, packing progress, tracking and age (ADR 0025).

Pure functions over the entry dicts `SessionManager.list_client_sessions()`
returns. No I/O and no Qt, so the rules can be tested without a file server
or a QApplication.

Every value read here comes from a file another tool writes, so no shape it
can take may raise -- a session list that will not load is far worse than one
carrying a stale status.
"""

import logging
from datetime import datetime, timedelta

from .shipments import order_key

logger = logging.getLogger(__name__)

# Packing Tool's whole-session mode records progress under this literal key
# instead of a packing list's file stem (packing-tool src/main.py:2249). It
# can never match a stem, so a plain "are all lists completed?" check scores
# such a session 0/N forever even though every order in it was packed.
FULL_SESSION_KEY = "full_session"

AUTO_ARCHIVE_AFTER_DAYS = 30

# Statuses the automation is allowed to move a session out of. "abandoned" is
# an explicit human judgment and "archived" is already terminal.
_ARCHIVABLE_FROM = ("active", "completed")


def packing_completion(entry: dict) -> tuple[int, int]:
    """(packed, total) packing lists for one session entry.

    total == 0 means the session has nothing to pack, which is never
    "complete" -- vacuous truth would mark every empty session done.
    """
    stats = entry.get("statistics")
    lists = stats.get("packing_lists") if isinstance(stats, dict) else None
    if not isinstance(lists, list):
        lists = []
    names = [n for n in lists if isinstance(n, str)]

    progress = entry.get("packing_progress")
    if not isinstance(progress, dict):
        progress = {}

    counts = stats.get("packing_list_orders") if isinstance(stats, dict) else None
    if not isinstance(counts, dict):
        counts = {}

    def _done(key: str, expected: int | None = None) -> bool:
        block = progress.get(key)
        # Only "completed" counts; "in_progress" and "paused" do not.
        if not (isinstance(block, dict) and block.get("status") == "completed"):
            return False
        if expected is None:
            return True  # written before order counts were recorded
        # The Packer writes "completed" for a run ended with orders unpacked (AUDIT-10-3).
        orders = block.get("completed_orders")
        packed = {o for o in orders if isinstance(o, str)} if isinstance(orders, list) else set()
        return len(packed) >= expected

    total = len(names)
    known = [_count(counts.get(name)) for name in names]
    full_expected = sum(known) if names and all(k is not None for k in known) else None
    if _done(FULL_SESSION_KEY, full_expected):
        # The whole session was packed in one go. Report it as covering every
        # list, and as 1/1 when the lists were never written to disk.
        return (total, total) if total else (1, 1)

    # Denominator is the lists actually on disk, so a progress key with no
    # matching file is ignored rather than able to block completion.
    return sum(1 for name, k in zip(names, known, strict=True) if _done(name, k)), total


def is_fully_packed(entry: dict) -> bool:
    """True only when the session has packing lists and every one is done."""
    packed, total = packing_completion(entry)
    return total > 0 and packed == total


def _count(value) -> int | None:
    """A non-negative int, or None for anything else.

    bool is an int in Python and would sail through isinstance; a True here
    means the file holds something we do not understand, so it reads as None.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def blocked_orders(entry: dict) -> int | None:
    """Orders this session cannot fulfil, or None when it was never analysed.

    None is not 0: a session with no analysis has no answer, and the Blocked
    column must stay blank rather than claim nothing is blocked.

    `core.py` has written `not_fulfillable_orders` into session_info.json on
    every session-mode analysis since the session architecture landed, and the
    index carries whole session_info dicts, so the stored key is the normal
    path. The subtraction is the fallback for a session written by something
    that recorded only the two halves.
    """
    if not isinstance(entry, dict):
        return None

    stored = _count(entry.get("not_fulfillable_orders"))
    if stored is not None:
        return stored

    total = _count(entry.get("total_orders"))
    fulfillable = _count(entry.get("fulfillable_orders"))
    if total is None or fulfillable is None or fulfillable > total:
        return None
    return total - fulfillable


# The stages a row shows, in the order a session passes through them, then the
# three that ask for someone and the two that take a session out of the way.
# Only "closed", "abandoned" and "archived" are set by a person.
DISPLAY_STATUSES = (
    "loaded", "analysed", "packing", "packed", "shipped", "closed",
    "paused", "stale", "incomplete", "abandoned", "archived",
)

# An in-flight session nobody has touched for this long has stopped moving.
# Not age from creation -- the Age column already carries that, and drawing
# one fact twice is what this phase keeps deleting.
STALE_AFTER_DAYS = 7


def _progress_blocks(entry: dict) -> list[dict]:
    """Every readable packing_progress block, ignoring anything malformed."""
    progress = entry.get("packing_progress")
    if not isinstance(progress, dict):
        return []
    return [block for block in progress.values() if isinstance(block, dict)]


def _has_paused_list(entry: dict) -> bool:
    # packing-tool writes `incomplete` for a run ended with orders unpacked
    # (gui/main_window.py:1470) and never `paused`, so both need attention.
    return any(block.get("status") in ("paused", "incomplete") for block in _progress_blocks(entry))


def last_activity(entry: dict) -> datetime | None:
    """When this session was last written, or None if unreadable.

    packing-tool never writes `last_updated` -- its progress writer stamps
    `packing_progress[*].updated_at` instead (packing_tool/session_manager.py
    :721). Reading only `last_updated` therefore calls a session that is being
    packed right now idle since the day it was created, which is exactly the
    false Stale row the Needs attention group exists to avoid. Take the latest
    of every stamp we can read, and fall back to created_at when there is none.
    """
    stamps = [parse_created_at(entry.get("last_updated"))]
    stamps += [
        parse_created_at(block.get("updated_at"))
        for block in _progress_blocks(entry)
    ]
    readable = [s for s in stamps if s is not None]
    return max(readable) if readable else parse_created_at(entry.get("created_at"))


def stored_status(entry: dict) -> str:
    """The status a person or the automation gave this session.

    "completed" counts only when a person set it: earlier builds wrote it on
    their own once every list was packed, and older installs still do.
    """
    # `.get(key, default)` does not cover a key that is present and null, and
    # this file is written by two tools.
    stored = entry.get("status")
    if not isinstance(stored, str) or not stored:
        return "active"
    if stored == "completed" and not entry.get("status_manually_set"):
        return "active"
    return stored


def is_analysed(entry: dict) -> bool:
    return bool(entry.get("analysis_completed")) or blocked_orders(entry) is not None


def packed_order_keys(entry: dict) -> set[str] | None:
    """Every packed order, or None when a finished list didn't record them."""
    keys: set[str] = set()
    for block in _progress_blocks(entry):
        orders = block.get("completed_orders")
        if not isinstance(orders, list):
            if block.get("status") == "completed":
                return None
            continue
        keys.update(order_key(o) for o in orders if isinstance(o, str) and o)
    return keys


def _is_shipped(entry: dict) -> bool:
    """Every packed order has a tracking number.

    `tracked_orders` is the order keys in the session's shipments.csv, put on
    the entry by whoever loaded it; this module reads no files.
    """
    tracked = entry.get("tracked_orders")
    packed = packed_order_keys(entry)
    return bool(packed) and isinstance(tracked, (set, frozenset)) and packed <= tracked


def display_status(entry: dict, now: datetime) -> str:
    """One of DISPLAY_STATUSES for this entry. Pure, total, never raises.

    An unrecognised stored status is returned unchanged, so a value some
    future version writes renders as its own name rather than as a lie.
    """
    if not isinstance(entry, dict):
        return "loaded"

    stored = stored_status(entry)
    if stored in ("abandoned", "archived"):
        return stored

    if stored == "completed":
        # A person closed it. Packing started and not finished is still someone's
        # to act on; a session nobody ever packed needed no Packing Tool.
        packed, total = packing_completion(entry)
        started = bool(_progress_blocks(entry))
        return "incomplete" if started and packed < total else "closed"

    if stored != "active":
        return stored

    if not _progress_blocks(entry):
        return "analysed" if is_analysed(entry) else "loaded"
    if is_fully_packed(entry):
        return "shipped" if _is_shipped(entry) else "packed"
    if _has_paused_list(entry):
        return "paused"

    idle_since = last_activity(entry)
    if idle_since is not None and now - idle_since >= timedelta(days=STALE_AFTER_DAYS):
        return "stale"
    return "packing"


# How long before the auto-archive the row starts counting down. The 23-day
# threshold the countdown appears at is AUTO_ARCHIVE_AFTER_DAYS minus this;
# writing 23 anywhere would let the two drift apart.
ARCHIVE_WARNING_DAYS = 7

# The states still in flight. Blocked orders matter on these and nowhere
# else: a blocked count on a session someone already closed is history.
IN_FLIGHT = ("loaded", "analysed", "packing", "paused", "stale")


def age_cell(entry: dict, now: datetime) -> tuple[str, str, bool]:
    """(cell, tooltip, warn) for the Age column.

    The cell is short: hours under a day, days after that, never weeks or
    months. The absolute stamp goes in the tooltip. `warn` is True when the
    automation will archive this session within ARCHIVE_WARNING_DAYS, and the
    tooltip then carries the countdown. It asks the two questions
    derive_status_updates asks, so a session that will never be archived --
    abandoned, already archived, or set by hand -- never counts down.
    """
    created = parse_created_at(entry.get("created_at")) if isinstance(entry, dict) else None
    if created is None:
        return ("—", "Created date unreadable", False)

    # A created_at ahead of this PC's clock reads as "just now", not as a
    # negative age.
    age = max(now - created, timedelta(0))
    hours = int(age.total_seconds() // 3600)
    if hours < 1:
        cell = "<1 h"
    elif hours < 24:
        cell = f"{hours} h"
    else:
        cell = f"{age.days} d"

    tooltip = f"Created {created:%Y-%m-%d %H:%M}"
    # Counts from the last write, as derive_status_updates does.
    idle_since = last_activity(entry) or created
    remaining = AUTO_ARCHIVE_AFTER_DAYS - max(now - idle_since, timedelta(0)).days
    warn = (
        entry.get("status") in _ARCHIVABLE_FROM
        and not entry.get("status_manually_set")
        and 0 < remaining <= ARCHIVE_WARNING_DAYS
    )
    if warn:
        tooltip += f" · Archives in {remaining} d"
    return (cell, tooltip, warn)


def needs_attention(state: str, blocked: int | None) -> bool:
    """True when this row belongs in the Needs attention group.

    Either the state itself is a request for someone -- paused, stale, or
    finished-but-not-packed -- or the session is still in flight and carrying
    orders it cannot fulfil.
    """
    if state in ("paused", "stale", "incomplete"):
        return True
    return bool(blocked) and state in IN_FLIGHT


def parse_created_at(value) -> datetime | None:
    """ISO timestamp -> aware datetime, or None if unreadable.

    `.astimezone()` with no argument does both cases in one call: on a naive
    datetime Python attaches the local offset (DST-correctly), and on an
    already-aware one it preserves the instant.

    Reading naive stamps as local rather than skipping them is load-bearing.
    created_at only became offset-aware on 2026-07-27 (PR #253), so every
    session old enough to archive predates the fix -- skipping them would
    archive nothing at all, forever.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value).astimezone()
    except (ValueError, TypeError, OSError):
        return None


def derive_status_updates(entries, now: datetime) -> dict:
    """{session_name: new_status} for sessions whose status should change.

    Returns only actual changes, so a steady state writes nothing and the
    pass is self-limiting: the first refresh clears the backlog, every later
    one derives an empty set.

    `entries` must come from a single client. Session names are unique only
    within a client, so pooling clients silently collapses same-named
    sessions into one key -- and apply_status_updates is per-client anyway.
    """
    cutoff = now - timedelta(days=AUTO_ARCHIVE_AFTER_DAYS)
    updates = {}

    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("session_name")
        if not isinstance(name, str) or not name:
            continue
        # Once a human sets a status by hand, this stops managing that session
        # -- otherwise un-archiving an old session just re-archives it.
        if entry.get("status_manually_set"):
            continue

        status = entry.get("status")

        # Nothing is ever marked completed here: closing is a person's act.
        if status in _ARCHIVABLE_FROM:
            # Idle time, not age: a session still being worked on stays.
            idle_since = last_activity(entry)
            # Never act on a date that could not be read.
            if idle_since is not None and idle_since < cutoff:
                updates[name] = "archived"

    return updates
