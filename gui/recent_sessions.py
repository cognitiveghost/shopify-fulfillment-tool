"""The command bar's session list: the newest sessions, worded as Browse words them.

Runs on a worker: it reads the share.
"""

from datetime import datetime

from gui.browse_state import _STATUS_LABELS, _TONES
from gui.components.commandbar import RecentSession
from gui.session_browser_widget import _read_tracking
from gui.today_state import clock_text
from shared.i18n import _
from shopify_tool.session_lifecycle import display_status


def _when(created_at, now: datetime) -> str:
    try:
        moment = datetime.fromisoformat(created_at or "").astimezone()
    except (TypeError, ValueError):
        return ""
    return clock_text(moment, now)


def recent_sessions(session_manager, client_id: str, limit: int) -> list[RecentSession]:
    entries = session_manager.list_client_sessions(client_id)[:limit]
    # Shipped is packed with every order tracked, which only shipments.csv says.
    _read_tracking(entries)
    now = datetime.now().astimezone()
    rows = []
    for entry in entries:
        status = display_status(entry, now)
        label = _(_STATUS_LABELS[status]) if status in _STATUS_LABELS else status.replace("_", " ").capitalize()
        rows.append(
            RecentSession(
                entry.get("session_name") or "?",
                entry.get("session_path") or "",
                _when(entry.get("created_at"), now),
                label,
                _TONES.get(status, "neutral"),
            )
        )
    return rows
