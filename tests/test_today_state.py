"""gui/today_state.py: which sessions Today shows, in what order, saying what."""

import pytest
from test_browse_state import NOW, D, H, session

from gui.today_state import (
    _untracked_text,
    action_for,
    packed_orders,
    today_state,
    untracked_orders,
)


def make(clients, **overrides):
    args = {"clients": clients, "names": {}, "now": NOW, "reading": None, "updated": NOW, "lost": False}
    args.update(overrides)
    return today_state(**args)


def shipped(**kwargs):
    entry = session(lists=1, done=1, **kwargs)
    entry["packing_progress"]["list0"]["completed_orders"] = ["#1"]
    entry["tracked_orders"] = {"1"}
    return entry


def test_what_needs_a_person_comes_first_then_packing_oldest_first():
    state = make({"A": [
        session("packing", lists=2, done=1),
        session("loaded"),
        session("analysed-new", blocked=0, idle=H, last_updated=(NOW - H).isoformat()),
        session("analysed-old", blocked=0, last_updated=(NOW - 2 * D).isoformat()),
        session("packed", lists=1, done=1),
        session("paused", lists=2, paused=True),
    ]})

    assert [r["session"] for r in state["rows"]] == [
        "paused", "packed", "analysed-old", "analysed-new", "loaded", "packing",
    ]
    assert [r["action"] for r in state["rows"]] == ["open", "tracking", "export", "export", "run", ""]
    assert state["summary"] == "5 of 6 sessions need you"


def test_two_clients_with_the_same_session_name_get_their_own_rows():
    state = make({"A": [session("2026-09-30_1")], "B": [session("2026-09-30_1")]}, names={"A": "Alma"})

    assert sorted((r["key"], r["client"]) for r in state["rows"]) == [
        ("A/2026-09-30_1", "Alma"), ("B/2026-09-30_1", "B"),
    ]


def test_orders_ready_and_blocked():
    state = make({"A": [session(orders=64, blocked=25)]})

    assert state["rows"][0]["stands"] == "39 Ready, 25 Blocked"


def test_packed_orders_are_counted_in_orders():
    entry = session(lists=2, done=1)
    entry["statistics"]["packing_list_orders"] = {"list0": 3, "list1": 5}
    entry["packing_progress"]["list0"]["completed_orders"] = ["1", "2", "3"]
    entry["packing_progress"]["list1"] = {"status": "in_progress", "completed_orders": ["4"]}

    assert packed_orders(entry) == (4, 8)
    row = make({"A": [entry]})["rows"][0]
    assert (row["stands"], row["pct"]) == ("4 of 8 orders packed", 50)


def test_without_order_counts_the_lists_are_counted():
    row = make({"A": [session(lists=3, done=1)]})["rows"][0]

    assert row["stands"] == "1 of 3 packing lists packed"


def test_the_whole_session_packed_in_one_go():
    entry = session(lists=1, done=0)
    entry["statistics"]["packing_list_orders"] = {"list0": 4}
    entry["packing_progress"] = {"full_session": {"status": "in_progress", "completed_orders": ["1"]}}

    assert packed_orders(entry) == (1, 4)


def test_old_sessions_become_one_line_per_client():
    old = [session(f"old{i}", age=30 * D, idle=20 * D, lists=2, done=1) for i in range(3)]
    state = make({"A": old + [session("new")]})

    assert [r["session"] for r in state["rows"]] == ["new"]
    assert state["older"] == [{"id": "A", "name": "A", "count": 3}]


def test_finished_holds_two_days_and_leaves_abandoned_out():
    state = make({"A": [
        shipped(name="today"),
        shipped(name="last-week", idle=5 * D),
        session("closed", status="completed", status_updated_at=(NOW - H).isoformat(), idle=9 * D),
        session("gone", status="abandoned"),
    ]})

    assert sorted(r["session"] for r in state["finished"]) == ["closed", "today"]
    assert state["rows"] == []


def test_nothing_open_is_never_said_after_a_failed_read():
    assert make({"A": []})["view"] == "list"
    assert make({"A": []})["summary"] == "No open sessions"
    assert make({})["view"] == "no_clients"
    unreadable = make({"ACME": None})
    assert unreadable["view"] == "list"
    assert unreadable["clients"][0]["error"] == "CLIENT_ACME could not be read"
    assert unreadable["summary"] == ""
    assert make({"A": []}, reading=(1, 2))["summary"] == ""
    assert make({}, lost=True, updated=None)["view"] == "lost"
    assert make({"A": []}, lost=True)["offline"]
    assert make({}, updated=None, reading=(0, 1))["view"] == "loading"


def test_a_lost_server_keeps_the_rows_and_says_when_they_were_read():
    state = make({"A": [session()]}, lost=True)

    assert state["view"] == "list" and state["offline"] and state["rows"]
    assert "14:00" in state["offline_note"]


def test_action_for_matches_the_row():
    assert action_for(session(), NOW) == "run"
    assert action_for(session(lists=2, done=1), NOW) == ""


def test_tracking_added_today_counts_as_finished_today():
    entry = shipped(name="late", idle=3 * D)
    entry["tracked_at"] = (NOW - H).isoformat()

    assert [r["session"] for r in make({"A": [entry]})["finished"]] == ["late"]


@pytest.mark.parametrize(
    ("tracked", "expected"),
    [
        (set(), []),  # nothing tracked: nothing to single out
        ({"1", "2"}, ["#3", "#10", "#11", "#12"]),
        ({"1", "2", "3", "10", "11", "12"}, []),
    ],
)
def test_untracked_orders_are_those_left_when_others_have_tracking(tracked, expected):
    entry = {
        "tracked_orders": tracked,
        "packing_progress": {"a": {"completed_orders": ["#12", "#1", "#2", "#11", "#10", "#3"]}},
    }
    assert untracked_orders(entry) == expected


def test_a_long_list_of_untracked_orders_is_cut_short():
    assert _untracked_text(["#3", "#10", "#11", "#12"]) == "No tracking: #3, #10, #11 and 1 more"


def test_paused_stale_and_incomplete_rows_stay_together_by_stage():
    state = make({"A": [
        session("stale", age=12 * D, idle=10 * D, last_updated=(NOW - 10 * D).isoformat(), lists=2, done=1),
        session("paused-new", lists=2, paused=True, idle=H),
        session("paused-old", lists=2, paused=True, idle=5 * H),
    ]})

    stages = [r["stage"] for r in state["rows"]]
    assert stages == sorted(stages, key=("paused", "stale", "incomplete").index)
    assert [r["session"] for r in state["rows"] if r["stage"] == "paused"] == ["paused-old", "paused-new"]


def test_the_header_and_the_read_time_are_said_apart():
    state = make({"A": [session()]})

    assert (state["summary"], state["read_note"]) == ("1 session needs you", "updated 14:00")


def test_only_a_finished_session_reads_100_percent():
    entry = session(lists=1, done=0)
    entry["statistics"]["packing_list_orders"] = {"list0": 400}
    entry["packing_progress"] = {"list0": {"status": "in_progress", "completed_orders": [str(i) for i in range(399)]}}

    assert make({"A": [entry]})["rows"][0]["pct"] == 99


def test_every_client_has_a_block_and_those_with_a_next_step_come_first():
    state = make(
        {"A": [], "B": [session("packing", lists=2, done=1)], "C": [session()], "D": []},
        names={"A": "Zed", "B": "beta", "C": "Gamma", "D": "Alfa"},
        colours={"A": "#ff0000", "B": 'red"; x', "C": None},
    )

    assert [b["name"] for b in state["clients"]] == ["Gamma", "Alfa", "beta", "Zed"]
    assert [b["colour"] for b in state["clients"]] == ["", "", "", "#ff0000"]
    assert [r["client_id"] for r in state["rows"]] == ["C", "B"]


@pytest.mark.parametrize(("entries", "summary"), [
    ([session("a"), session("b")], "2 sessions need you"),
    ([session("a", lists=2, done=1)], "1 open session"),
    ([session("a"), session("b", lists=2, done=1)], "1 of 2 sessions needs you"),
])
def test_the_header_says_how_many_need_you(entries, summary):
    assert make({"A": entries})["summary"] == summary
