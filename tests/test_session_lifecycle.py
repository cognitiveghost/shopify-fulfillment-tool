"""Session status derivation from packing progress and age (pure -- no Qt, no file server)."""
from datetime import datetime, timedelta

import pytest

from shopify_tool.session_lifecycle import (
    ARCHIVE_WARNING_DAYS,
    DISPLAY_STATUSES,
    IN_FLIGHT,
    age_cell,
    blocked_orders,
    derive_status_updates,
    display_status,
    is_fully_packed,
    needs_attention,
    packing_completion,
    parse_created_at,
)

NOW = datetime.now().astimezone()


def _entry(name="s", status="active", lists=None, progress=None, created=None, manual=None):
    entry = {
        "session_name": name,
        "status": status,
        "statistics": {"packing_lists": lists if lists is not None else []},
    }
    if progress is not None:
        entry["packing_progress"] = progress
    if created is not None:
        entry["created_at"] = created
    if manual is not None:
        entry["status_manually_set"] = manual
    return entry


def _done(*names):
    return {n: {"status": "completed"} for n in names}


class TestPackingCompletion:
    def test_counts_completed_lists(self):
        assert packing_completion(_entry(lists=["a", "b", "c"], progress=_done("a", "b"))) == (2, 3)

    def test_session_with_no_packing_lists_is_zero_of_zero(self):
        assert packing_completion(_entry(lists=[], progress={})) == (0, 0)

    def test_full_session_key_covers_every_list(self):
        # Packing Tool's whole-session mode records progress under the literal
        # key "full_session", which matches no list's file stem. Two of the 29
        # real sessions carrying packing_progress already use it; without this
        # they would read 0/N forever despite being entirely packed.
        assert packing_completion(_entry(lists=["a", "b"], progress=_done("full_session"))) == (2, 2)

    def test_full_session_with_no_lists_on_disk_reads_one_of_one(self):
        assert packing_completion(_entry(lists=[], progress=_done("full_session"))) == (1, 1)

    def test_incomplete_full_session_does_not_count(self):
        entry = _entry(lists=["a"], progress={"full_session": {"status": "in_progress"}})
        assert packing_completion(entry) == (0, 1)

    def test_progress_key_with_no_file_on_disk_cannot_block_completion(self):
        assert packing_completion(_entry(lists=["a"], progress=_done("a", "ghost"))) == (1, 1)

    def test_only_completed_counts_not_paused(self):
        assert packing_completion(_entry(lists=["a"], progress={"a": {"status": "paused"}})) == (0, 1)

    def test_malformed_shapes_do_not_raise(self):
        # Every value here comes from a file another tool writes.
        assert packing_completion({"packing_progress": "nonsense"}) == (0, 0)
        assert packing_completion({"statistics": "nonsense"}) == (0, 0)
        assert packing_completion(_entry(lists=["a"], progress={"a": ["not", "a", "dict"]})) == (0, 1)
        assert packing_completion(_entry(lists=["a"], progress={"a": {}})) == (0, 1)
        assert packing_completion({}) == (0, 0)


class TestIsFullyPacked:
    def test_all_lists_complete(self):
        assert is_fully_packed(_entry(lists=["a"], progress=_done("a"))) is True

    def test_empty_session_is_never_complete(self):
        # Vacuous truth would mark all 9 real list-less sessions complete.
        assert is_fully_packed(_entry(lists=[], progress={})) is False

    def test_partial_is_not_complete(self):
        assert is_fully_packed(_entry(lists=["a", "b"], progress=_done("a"))) is False


class TestParseCreatedAt:
    def test_naive_timestamp_becomes_local_aware(self):
        # created_at only became offset-aware on 2026-07-27 (PR #253), so every
        # session old enough to archive predates the fix. Skipping naive stamps
        # would archive nothing at all, forever.
        # Assert the *local* offset, not merely "aware": the tempting
        # .replace(tzinfo=timezone.utc) is the bug the docstring warns
        # against, and it satisfies a bare `tzinfo is not None`.
        naive = datetime(2026, 7, 20, 10, 0, 0)
        parsed = parse_created_at("2026-07-20T10:00:00")
        assert parsed.utcoffset() == naive.astimezone().utcoffset()
        assert parsed.replace(tzinfo=None) == naive

    def test_aware_timestamp_instant_is_preserved(self):
        aware = "2026-08-20T10:00:00+03:00"
        assert parse_created_at(aware) == datetime.fromisoformat(aware)

    def test_unreadable_values_return_none_and_never_raise(self):
        # A naive stamp once crashed the whole refresh and left the widget
        # stuck on "Loading..." forever. Nothing here may raise.
        assert parse_created_at("garbage") is None
        assert parse_created_at("") is None
        assert parse_created_at(None) is None
        assert parse_created_at(12345) is None


class TestDeriveStatusUpdates:
    def setup_method(self):
        self.old = (NOW - timedelta(days=45)).isoformat()
        self.recent = (NOW - timedelta(days=5)).isoformat()

    def test_a_fully_packed_session_is_never_closed_automatically(self):
        entries = [_entry(created=self.recent, lists=["a"], progress=_done("a"))]
        assert derive_status_updates(entries, NOW) == {}

    def test_empty_session_is_not_completed(self):
        assert derive_status_updates([_entry(created=self.recent, lists=[], progress={})], NOW) == {}

    def test_abandoned_session_is_not_completed(self):
        entries = [_entry(status="abandoned", created=self.recent, lists=["a"], progress=_done("a"))]
        assert derive_status_updates(entries, NOW) == {}

    def test_old_active_session_is_archived(self):
        assert derive_status_updates([_entry(created=self.old)], NOW) == {"s": "archived"}

    def test_old_completed_session_is_archived(self):
        assert derive_status_updates([_entry(status="completed", created=self.old)], NOW) == {"s": "archived"}

    def test_abandoned_is_an_explicit_human_judgment_and_is_left_alone(self):
        assert derive_status_updates([_entry(status="abandoned", created=self.old)], NOW) == {}

    def test_already_archived_is_terminal(self):
        assert derive_status_updates([_entry(status="archived", created=self.old)], NOW) == {}

    def test_archive_beats_complete(self):
        entries = [_entry(created=self.old, lists=["a"], progress=_done("a"))]
        assert derive_status_updates(entries, NOW) == {"s": "archived"}

    def test_manual_edit_wins_permanently(self):
        # Without this the automation fights the user: they un-archive an old
        # session and the next refresh archives it straight back.
        assert derive_status_updates([_entry(created=self.old, manual=True)], NOW) == {}
        packed = _entry(created=self.recent, lists=["a"], progress=_done("a"), manual=True)
        assert derive_status_updates([packed], NOW) == {}

    def test_unreadable_date_is_never_archived(self):
        assert derive_status_updates([_entry(created="garbage")], NOW) == {}
        assert derive_status_updates([_entry()], NOW) == {}

    def test_legacy_naive_stamp_older_than_cutoff_does_archive(self):
        # The whole point: this is the entire existing backlog.
        assert derive_status_updates([_entry(created="2026-07-01T09:00:00")], NOW) == {"s": "archived"}

    def test_steady_state_writes_nothing(self):
        entries = [_entry(status="completed", created=self.recent, lists=["a"], progress=_done("a"))]
        assert derive_status_updates(entries, NOW) == {}

    def test_junk_entries_do_not_raise(self):
        assert derive_status_updates([None, "nope", {}, {"session_name": ""}], NOW) == {}
        assert derive_status_updates(None, NOW) == {}


class TestBlockedOrders:
    def test_reads_the_stored_key(self):
        assert blocked_orders({"not_fulfillable_orders": 4}) == 4

    def test_zero_is_zero_not_none(self):
        assert blocked_orders({"not_fulfillable_orders": 0}) == 0

    def test_falls_back_to_the_complement(self):
        entry = {"total_orders": 31, "fulfillable_orders": 27}
        assert blocked_orders(entry) == 4

    def test_stored_key_wins_over_the_complement(self):
        entry = {"not_fulfillable_orders": 4, "total_orders": 31,
                 "fulfillable_orders": 99}
        assert blocked_orders(entry) == 4

    def test_never_analysed_is_none_not_zero(self):
        assert blocked_orders({"session_name": "2026-09-01_1"}) is None

    def test_nonsense_reads_as_none(self):
        assert blocked_orders({"not_fulfillable_orders": "four"}) is None
        assert blocked_orders({"not_fulfillable_orders": -1}) is None
        assert blocked_orders({"total_orders": 3, "fulfillable_orders": 9}) is None

    def test_survives_a_non_dict(self):
        assert blocked_orders(None) is None
        assert blocked_orders([]) is None


def _lifecycle_entry(status="active", lists=(), progress=None, updated=None):
    entry = {
        "session_name": "2026-09-01_1",
        "status": status,
        "statistics": {"packing_lists": list(lists)},
        "packing_progress": dict(progress or {}),
    }
    if status == "completed":
        entry["status_manually_set"] = True
    if updated:
        entry["last_updated"] = updated.isoformat()
    return entry


class TestDisplayStatus:
    def test_the_vocabulary_is_the_pipeline_then_the_exceptions(self):
        assert DISPLAY_STATUSES == (
            "loaded", "analysed", "packing", "packed", "shipped", "closed",
            "paused", "stale", "incomplete", "abandoned", "archived",
        )

    def test_active_with_no_progress_is_not_started(self):
        assert display_status(_lifecycle_entry(lists=["a", "b"]), NOW) == "loaded"

    def test_active_with_some_progress_is_in_progress(self):
        entry = _lifecycle_entry(lists=["a", "b"], progress={"a": {"status": "completed"}},
                       updated=NOW - timedelta(days=1))
        assert display_status(entry, NOW) == "packing"

    def test_a_list_still_being_packed_is_active_not_not_started(self):
        # Spec section 4 draws the line at "no packing progress at all", not
        # at "nothing finished". Scoring on completed lists alone made a
        # session read Not started for the whole packing run.
        entry = _lifecycle_entry(lists=["a"],
                                 progress={"a": {"status": "in_progress"}},
                                 updated=NOW - timedelta(hours=1))
        assert display_status(entry, NOW) == "packing"

    def test_a_half_packed_session_left_a_week_goes_stale(self):
        # Unreachable while not_started swallowed every session with nothing
        # completed: stale is only reachable from in_progress.
        entry = _lifecycle_entry(lists=["a"],
                                 progress={"a": {"status": "in_progress"}},
                                 updated=NOW - timedelta(days=8))
        assert display_status(entry, NOW) == "stale"

    def test_packing_tool_progress_counts_as_recent_activity(self):
        # packing-tool never writes last_updated -- it stamps updated_at on
        # the block it touched. Reading only last_updated called a session
        # being packed right now idle since the day it was created.
        entry = _lifecycle_entry(lists=["a", "b"],
                                 progress={"a": {"status": "completed"}})
        entry["created_at"] = (NOW - timedelta(days=40)).isoformat()
        entry["packing_progress"]["a"]["updated_at"] = (
            NOW - timedelta(hours=2)
        ).isoformat()
        assert display_status(entry, NOW) == "packing"

    def test_a_null_status_reads_as_active_rather_than_escaping(self):
        # session_info.json is written by two tools; `.get(key, default)`
        # does not cover a key present with a null value, and the row builder
        # calls str.replace on whatever comes back.
        entry = _lifecycle_entry(lists=["a"])
        entry["status"] = None
        assert display_status(entry, NOW) == "loaded"

    def test_a_paused_list_beats_progress(self):
        entry = _lifecycle_entry(lists=["a", "b"],
                       progress={"a": {"status": "completed"},
                                 "b": {"status": "paused"}},
                       updated=NOW - timedelta(days=1))
        assert display_status(entry, NOW) == "paused"

    def test_an_incomplete_list_reads_paused(self):
        entry = _lifecycle_entry(lists=["a"], progress={"a": {"status": "incomplete"}},
                                 updated=NOW - timedelta(days=1))
        assert display_status(entry, NOW) == "paused"

    def test_stored_completed_with_an_incomplete_list_stays_incomplete(self):
        entry = _lifecycle_entry(lists=["a"], progress={"a": {"status": "incomplete"}},
                                 updated=NOW - timedelta(days=1))
        entry.update(status="completed", status_manually_set=True)
        assert display_status(entry, NOW) == "incomplete"

    def test_in_progress_untouched_a_week_is_stale(self):
        entry = _lifecycle_entry(lists=["a", "b"], progress={"a": {"status": "completed"}},
                       updated=NOW - timedelta(days=8))
        assert display_status(entry, NOW) == "stale"

    def test_not_started_never_goes_stale(self):
        # Nothing has been touched because nothing was started. Age is the
        # column that says so; Stale would be the same fact drawn twice.
        entry = _lifecycle_entry(lists=["a"], updated=NOW - timedelta(days=90))
        assert display_status(entry, NOW) == "loaded"

    def test_completed_and_fully_packed_is_completed(self):
        entry = _lifecycle_entry(status="completed", lists=["a"],
                       progress={"a": {"status": "completed"}})
        assert display_status(entry, NOW) == "closed"

    def test_completed_with_work_left_is_incomplete(self):
        entry = _lifecycle_entry(status="completed", lists=["a", "b"],
                       progress={"a": {"status": "completed"}})
        assert display_status(entry, NOW) == "incomplete"

    def test_completed_with_no_lists_at_all_is_completed(self):
        # packing_completion returns (0, 0) here. A session with nothing to
        # pack that a person called done is done, not unfinished.
        assert display_status(_lifecycle_entry(status="completed"), NOW) == "closed"

    def test_abandoned_and_archived_pass_through(self):
        assert display_status(_lifecycle_entry(status="abandoned"), NOW) == "abandoned"
        assert display_status(_lifecycle_entry(status="archived"), NOW) == "archived"

    def test_an_unknown_stored_status_renders_as_itself(self):
        assert display_status(_lifecycle_entry(status="frozen"), NOW) == "frozen"

    def test_an_unreadable_timestamp_is_not_stale(self):
        entry = _lifecycle_entry(lists=["a", "b"], progress={"a": {"status": "completed"}})
        entry["last_updated"] = "not a date"
        assert display_status(entry, NOW) == "packing"

    def test_survives_a_non_dict(self):
        assert display_status(None, NOW) == "loaded"


    def test_analysis_moves_a_session_on_from_loaded(self):
        entry = _lifecycle_entry(lists=["a"])
        entry["analysis_completed"] = True
        assert display_status(entry, NOW) == "analysed"

    def test_every_list_packed_is_packed_however_long_ago(self):
        entry = _lifecycle_entry(lists=["a"], progress={"a": {"status": "completed"}},
                                 updated=NOW - timedelta(days=20))
        assert display_status(entry, NOW) == "packed"

    def test_completed_written_by_an_earlier_build_is_not_closed(self):
        entry = _lifecycle_entry(lists=["a"], progress={"a": {"status": "completed"}})
        entry["status"] = "completed"
        assert display_status(entry, NOW) == "packed"

    @pytest.mark.parametrize(("tracked", "shown"), [
        ({"1", "2"}, "shipped"),
        ({"1", "2", "9"}, "shipped"),
        ({"1"}, "packed"),
        (set(), "packed"),
        (None, "packed"),
    ])
    def test_shipped_needs_tracking_for_every_packed_order(self, tracked, shown):
        entry = _lifecycle_entry(lists=["a"],
                                 progress={"a": {"status": "completed", "completed_orders": ["#1", "2"]}})
        entry["tracked_orders"] = tracked
        assert display_status(entry, NOW) == shown

    def test_a_list_with_no_record_of_its_orders_is_never_shipped(self):
        entry = _lifecycle_entry(lists=["a"], progress={"a": {"status": "completed"}})
        entry["tracked_orders"] = {"1"}
        assert display_status(entry, NOW) == "packed"


class TestNeedsAttention:
    def test_the_three_states_that_always_need_it(self):
        assert needs_attention("paused", 0)
        assert needs_attention("stale", 0)
        assert needs_attention("incomplete", 0)

    def test_blocked_work_still_in_flight_needs_it(self):
        assert needs_attention("packing", 4)
        assert needs_attention("analysed", 4)

    def test_blocked_work_already_over_does_not(self):
        assert not needs_attention("closed", 4)
        assert not needs_attention("abandoned", 4)
        assert not needs_attention("archived", 4)

    def test_unblocked_work_in_flight_does_not(self):
        assert not needs_attention("packing", 0)
        assert not needs_attention("packing", None)


def _aged(age, **fields):
    """An entry created `age` ago; active unless a field says otherwise."""
    return {"created_at": (NOW - age).isoformat(), "status": "active", **fields}


class TestAgeCell:
    def test_under_an_hour(self):
        assert age_cell(_aged(timedelta(minutes=20)), NOW)[0] == "<1 h"

    def test_hours_under_a_day(self):
        assert age_cell(_aged(timedelta(hours=6)), NOW)[0] == "6 h"
        assert age_cell(_aged(timedelta(hours=23, minutes=59)), NOW)[0] == "23 h"

    def test_days_from_the_first_day(self):
        assert age_cell(_aged(timedelta(hours=24)), NOW)[0] == "1 d"
        assert age_cell(_aged(timedelta(days=3)), NOW)[0] == "3 d"

    def test_days_never_roll_up_into_weeks_or_months(self):
        assert age_cell(_aged(timedelta(days=52)), NOW)[0] == "52 d"

    def test_a_date_ahead_of_this_clock_reads_as_just_now(self):
        assert age_cell(_aged(timedelta(hours=-5)), NOW)[0] == "<1 h"

    def test_the_tooltip_carries_the_absolute_stamp(self):
        created = NOW - timedelta(days=3)
        assert age_cell(_aged(timedelta(days=3)), NOW)[1] == f"Created {created:%Y-%m-%d %H:%M}"

    @pytest.mark.parametrize("entry", [{"created_at": "nope"}, {}, None, "text"])
    def test_an_unreadable_date_says_so(self, entry):
        assert age_cell(entry, NOW) == ("—", "Created date unreadable", False)

    @pytest.mark.parametrize("status", ["active", "completed"])
    @pytest.mark.parametrize("days", [23, 26, 29])
    def test_the_countdown_runs_for_the_last_seven_days(self, status, days):
        cell, tooltip, warn = age_cell(_aged(timedelta(days=days), status=status), NOW)
        assert cell == f"{days} d"
        assert warn is True
        assert tooltip.endswith(f" · Archives in {30 - days} d")

    @pytest.mark.parametrize("days", [22, 30, 40])
    def test_no_countdown_outside_the_window(self, days):
        _cell, tooltip, warn = age_cell(_aged(timedelta(days=days)), NOW)
        assert warn is False
        assert "Archives" not in tooltip

    @pytest.mark.parametrize(
        "fields",
        [
            {"status": "abandoned"},
            {"status": "archived"},
            {"status": "active", "status_manually_set": True},
            {"status": None},
        ],
    )
    def test_a_session_the_automation_will_not_archive_never_counts_down(self, fields):
        _cell, tooltip, warn = age_cell(_aged(timedelta(days=26), **fields), NOW)
        assert warn is False
        assert "Archives" not in tooltip

    def test_the_warning_window_is_derived_not_typed(self):
        assert ARCHIVE_WARNING_DAYS == 7


def test_the_in_flight_states_are_the_ones_before_a_session_is_packed():
    assert IN_FLIGHT == ("loaded", "analysed", "packing", "paused", "stale")


def _counted(entry, counts):
    entry["statistics"]["packing_list_orders"] = counts
    return entry


def test_a_completed_run_short_of_its_list_is_not_packed():
    progress = {"ALL": {"status": "completed", "completed_orders": [f"#{i}" for i in range(38)]}}
    entry = _counted(_entry(lists=["ALL"], progress=progress), {"ALL": 40})
    assert packing_completion(entry) == (0, 1)
    assert not is_fully_packed(entry)


def test_a_completed_run_with_every_order_is_packed():
    progress = {"ALL": {"status": "completed", "completed_orders": [f"#{i}" for i in range(40)]}}
    entry = _counted(_entry(lists=["ALL"], progress=progress), {"ALL": 40})
    assert packing_completion(entry) == (1, 1)


def test_no_recorded_count_trusts_the_status():
    progress = {"ALL": {"status": "completed", "completed_orders": ["#1"]}}
    assert packing_completion(_entry(lists=["ALL"], progress=progress)) == (1, 1)


def test_a_short_full_session_run_is_not_packed():
    progress = {"full_session": {"status": "completed", "completed_orders": ["#1", "#2"]}}
    entry = _counted(_entry(lists=["A", "B"], progress=progress), {"A": 2, "B": 1})
    assert packing_completion(entry) == (0, 2)


def test_duplicate_order_numbers_count_once():
    progress = {"ALL": {"status": "completed", "completed_orders": ["#1", "#1"]}}
    entry = _counted(_entry(lists=["ALL"], progress=progress), {"ALL": 2})
    assert packing_completion(entry) == (0, 1)


@pytest.mark.parametrize(
    ("progress", "expected"),
    [({}, "closed"), ({"a": {"status": "in_progress"}}, "incomplete")],
)
def test_closing_is_incomplete_only_once_packing_started(progress, expected):
    entry = _lifecycle_entry(lists=["a"], progress=progress, status="completed")
    entry["status_manually_set"] = True
    assert display_status(entry, NOW) == expected
