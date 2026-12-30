"""Reports: reading a session's files, and the tables made from them."""

import json
import pickle
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from gui.reports_state import (
    Query,
    export_rows,
    needed,
    ranges,
    reports_state,
    session_of,
    with_sort,
)
from shopify_tool import session_reports
from shopify_tool.session_reports import Details, Order, Packed, PackingList

NOW = datetime(2026, 12, 29, 12, 0).astimezone()
TODAY = NOW.date()


def _order(number, ready=True, courier="DHL", skus=(("A-1", "Candle", 2),)):
    return Order(number, number.lstrip("#"), ready, courier, sum(q for _s, _n, q in skus), skus)


def _session(client="ALMA", name="2026-12-28_1", opened=True, completed=("1001",), total=2, **entry):
    status = "completed" if len(completed) >= total else "in_progress"
    progress = {"DHL": {"total_orders": total, "completed_orders": list(completed), "status": status}}
    return session_of(client, f"Client {client}", {
        "session_name": name,
        "session_path": f"/s/{client}/{name}",
        "created_at": f"{name[:10]}T09:00:00+02:00",
        "status": "active",
        "analysis_completed": True,
        "fulfillable_orders": 2,
        "not_fulfillable_orders": 1,
        "total_orders": 3,
        "statistics": {"packing_lists": ["DHL"]},
        "packing_progress": progress if opened else {},
        **entry,
    })


def _details(*orders, tracked=(), lists=(), unfinished=False, failed=False):
    return Details(list(orders), frozenset(tracked), list(lists), unfinished, failed)


def _state(sessions, details, **query):
    return reports_state(
        q=Query(**query), sessions=sessions, clients={s.client_id: s.client for s in sessions},
        details=details, now=NOW, listing=None, lost=False,
    )


def _texts(state):
    return [[c["t"] for c in row["cells"]] for row in state["table"]["rows"]]


@pytest.mark.parametrize("period, now, before", [
    ("30", (date(2026, 11, 30), TODAY), (date(2026, 10, 31), date(2026, 11, 29))),
    ("month", (date(2026, 12, 1), TODAY), (date(2026, 11, 1), date(2026, 11, 29))),
    ("last", (date(2026, 11, 1), date(2026, 11, 30)), (date(2026, 10, 1), date(2026, 10, 31))),
])
def test_periods_and_the_period_before(period, now, before):
    assert ranges(Query(period=period), TODAY) == (now, before)


def test_this_month_on_the_31st_clamps_the_month_before():
    assert ranges(Query(period="month"), date(2026, 12, 31))[1] == (date(2026, 11, 1), date(2026, 11, 30))


def test_only_clients_reads_the_period_before():
    old = _session(name="2026-11-10_1")
    assert needed(Query(), [old], TODAY) == []
    assert needed(Query(tab="clients"), [old], TODAY) == [old]


def test_sessions_rows_and_total():
    s = _session()
    d = _details(_order("#1001"), _order("#1002"), _order("#1003", ready=False, courier="Speedy"))
    state = _state([s], {s.path: d})

    assert _texts(state) == [["Client ALMA", "2026-12-28_1", "Packing", "2", "1", "4", "1 of 2", "–", "DHL, Speedy"]]
    assert [c["t"] for c in state["table"]["total"]][3:8] == ["2", "1", "4", "1", "–"]
    assert state["table"]["rows"][0]["key"] == f"s|{s.path}"


def test_rows_come_from_the_index_before_the_files_are_read():
    s = _session()
    state = _state([s], {})

    assert _texts(state)[0][3:7] == ["2", "1", "–", "1 of 2"]
    assert state["reading"] == "Reading 0 of 1 sessions"
    assert state["table"]["total"] == []


def test_totals_views_wait_for_every_session():
    s = _session()
    for tab in ("check", "clients", "products", "days", "packing"):
        state = _state([s], {}, tab=tab)
        assert state["table"] is None and state["charts"] == [], tab


def test_session_numbers_sort_as_numbers():
    sessions = [_session(name=f"2026-12-28_{n}") for n in (2, 10, 1)]
    state = _state(sessions, {})
    assert [row[1] for row in _texts(state)] == ["2026-12-28_10", "2026-12-28_2", "2026-12-28_1"]


def test_courier_filter_keeps_only_that_couriers_orders():
    s = _session()
    d = _details(_order("#1001"), _order("#1002", courier="Speedy"))
    assert _texts(_state([s], {s.path: d}, courier="Speedy"))[0][3:7] == ["1", "0", "2", "0 of 1"]
    assert _state([s], {s.path: d}, courier="DPD")["empty"]


def test_not_packed_leaves_out_never_opened_sessions_and_says_so():
    opened, never = _session(), _session(name="2026-12-27_1", opened=False)
    details = {s.path: _details(_order("#1001"), _order("#1002")) for s in (opened, never)}
    state = _state([opened, never], details, tab="check")

    assert [row[0] for row in _texts(state)] == ["#1002"]
    assert state["segments"][0]["count"] == "1"
    assert state["foot"].startswith("1 session was never opened") and state["show_them"]
    assert state["table"]["rows"][0]["key"] == f"o|{opened.path}|#1002"

    shown = _state([opened, never], details, only_never=True)
    assert [row[1] for row in _texts(shown)] == ["2026-12-27_1"]


def test_not_packed_leaves_out_closed_sessions():
    s = _session(status="closed")
    assert _state([s], {s.path: _details(_order("#1002"))}, tab="check")["empty"]


def test_no_tracking_uses_todays_rule():
    packed = _session(completed=("1001", "1002"), fulfillable_order_keys=["1001", "1002"])
    packed.entry["fulfillable_order_numbers"] = ["#1001", "#1002"]
    bare = _session(name="2026-12-27_1", completed=("1001", "1002"))
    details = {
        packed.path: _details(_order("#1001"), _order("#1002"), tracked={"1001"}),
        bare.path: _details(_order("#1001")),
    }
    state = _state([packed, bare], details, tab="check", check="notrack")

    assert [row[0] for row in _texts(state)] == ["#1002"]
    assert state["foot"].startswith("1 session has no tracking")


def test_clients_count_an_order_once_and_compare_periods():
    a, b = _session(), _session(name="2026-12-26_1")
    old = _session(name="2026-11-10_1")
    details = {
        a.path: _details(_order("#1001")),
        b.path: _details(_order("#1001"), _order("#1002", skus=(("A-1", "Candle", 1), ("B-2", "Box", 1)))),
        old.path: _details(_order("#900"), _order("#901"), _order("#902"), _order("#903")),
    }
    state = _state([a, b, old], details, tab="clients")

    assert _texts(state) == [["Client ALMA", "2", "4", "−2 (−50%)", "4", "2.0", "50%", "2"]]
    assert state["table"]["columns"][1]["title"] == "Orders, 30 Nov – 29 Dec"


def test_products_units_and_share_of_the_clients_orders():
    s = _session()
    d = _details(_order("#1001"), _order("#1002", skus=(("B-2", "Box", 1),)))
    state = _state([s], {s.path: d}, tab="products")

    assert _texts(state) == [
        ["A-1", "Candle", "Client ALMA", "2", "1", "50%"],
        ["B-2", "Box", "Client ALMA", "1", "1", "50%"],
    ]


def test_busy_days_counts_an_order_on_its_first_session():
    a, b = _session(name="2026-12-21_1"), _session(name="2026-12-22_1")
    details = {a.path: _details(_order("#1001")), b.path: _details(_order("#1001"), _order("#1002"))}
    state = _state([a, b], details, tab="days", period="month")
    weeks, weekdays = state["charts"]

    assert state["foot_right"] == "2 orders"
    assert [bar["count"] for bar in weeks["bars"]] == [0, 0, 0, 2, 0]
    assert weeks["bars"][-1]["part"]
    assert [bar["name"] for bar in weekdays["bars"]] == ["Mon", "Tue", "Wed", "Thu", "Fri"]
    assert weekdays["bars"][0]["count"] == 0.25


def test_packing_speed_uses_finished_lists_only():
    done = _session(completed=("1001", "1002"))
    half = _session(name="2026-12-27_1")
    listed = PackingList(3600, [Packed("1001", 30, "Ann", 2), Packed("1002", 42, "Bo", 1)])
    details = {done.path: _details(_order("#1001"), lists=[listed]), half.path: _details(unfinished=True)}

    state = _state([done, half], details, tab="packing")
    assert _texts(state) == [["Client ALMA", "2", "1 h 0 min", "2.0", "36 s", "1 of 2"]]

    packers = _state([done, half], details, tab="packing", pack="packer")
    assert _texts(packers) == [["Ann", "1", "1", "2"], ["Bo", "1", "1", "1"]]
    assert packers["table"]["rows"][0]["key"] == ""


def test_header_click_turns_the_same_column_round():
    q = with_sort(Query(), "sessions", 3)
    assert q.sort["sessions"] == (3, 1)
    assert with_sort(q, "sessions", 3).sort["sessions"] == (3, -1)


def test_export_writes_numbers_and_guards_outside_text():
    s = _session()
    d = _details(_order("#1001", skus=(("=cmd", "+SUM(A1)", 1500),)))
    rows = export_rows(_state([s], {s.path: d}, tab="products"), decimal=",")

    assert rows[1] == ["'=cmd", "'+SUM(A1)", "Client ALMA", "1500", "1", "100%"]


def test_export_of_the_charts():
    s = _session(name="2026-12-21_1")
    rows = export_rows(_state([s], {s.path: _details(_order("#1001"))}, tab="days"), decimal=",")
    assert ["Mon", "0,2"] in rows or ["Mon", "0,3"] in rows


def _write_session(path, orders=True):
    (path / "analysis").mkdir(parents=True)
    if orders:
        df = pd.DataFrame([
            {"Order_Number": "#1001", "SKU": "A-1", "Product_Name": "Candle", "Quantity": 2,
             "Shipping_Provider": "DHL", "Order_Fulfillment_Status": "Fulfillable"},
            {"Order_Number": "#1002", "SKU": "B-2", "Product_Name": "Box", "Quantity": 1,
             "Shipping_Provider": "DHL", "Order_Fulfillment_Status": "Not Fulfillable"},
        ])
        with open(path / "analysis" / "current_state.pkl", "wb") as f:
            pickle.dump(df, f)


def _summary(path, name, completed, total):
    folder = path / "packing" / name
    folder.mkdir(parents=True)
    (folder / "session_summary.json").write_text(json.dumps({
        "worker_name": "Ann", "duration_seconds": 120,
        "total_orders": total, "completed_orders": completed,
        "orders": [{"order_number": "#1001", "duration_seconds": 30, "items_count": 2}],
    }), encoding="utf-8")


def test_read_details_from_the_current_state(tmp_path):
    _write_session(tmp_path)
    _summary(tmp_path, "DHL", 1, 1)
    d = session_reports.read_details(str(tmp_path))

    assert [(o.number, o.ready, o.items, o.courier) for o in d.orders] == [
        ("#1001", True, 2, "DHL"), ("#1002", False, 1, "DHL"),
    ]
    assert d.lists[0].orders[0].worker == "Ann" and not d.unfinished and not d.failed


def test_an_unfinished_list_is_not_counted(tmp_path):
    _write_session(tmp_path)
    _summary(tmp_path, "DHL", 1, 5)
    d = session_reports.read_details(str(tmp_path))
    assert not d.lists and d.unfinished


def test_a_damaged_state_file_is_a_failed_session_not_a_crash(tmp_path):
    (tmp_path / "analysis").mkdir()
    (tmp_path / "analysis" / "current_state.pkl").write_bytes(b"not a pickle")
    assert session_reports.read_details(str(tmp_path)).failed


def test_the_stamp_changes_when_a_file_does(tmp_path):
    before = session_reports.stamp(str(tmp_path))
    _write_session(tmp_path)
    assert session_reports.stamp(str(tmp_path)) != before


def test_export_guards_a_formula_that_starts_with_a_digit_and_keeps_the_change():
    s, old = _session(), _session(name="2026-11-10_1")
    d = _details(_order("#1001", skus=(("-2+3+cmd", "x", 1),)), _order("#1002"))
    assert export_rows(_state([s], {s.path: d}, tab="products"))[1][0] != "-2+3+cmd"
    details = {s.path: d, old.path: _details(_order("#900"))}
    assert export_rows(_state([s, old], details, tab="clients"))[1][3] == "+1 (+100%)"


def test_totals_wait_while_a_session_is_read_again():
    s = _session()
    state = reports_state(
        q=Query(tab="products"), sessions=[s], clients={}, details={s.path: _details(_order("#1001"))},
        now=NOW, listing=None, lost=False, pending=frozenset({s.path}),
    )
    assert state["table"] is None and state["reading"]


def test_lines_without_a_sku_are_kept_apart_by_name(tmp_path):
    (tmp_path / "analysis").mkdir()
    (tmp_path / "analysis" / "analysis_data.json").write_text(json.dumps([{"order_number": "#1", "items": [
        {"sku": "NO_SKU", "product_name": "Gift wrap", "quantity": 5},
        {"sku": "NO_SKU", "product_name": "Engraving", "quantity": 7},
    ]}]), encoding="utf-8")
    order = session_reports.read_details(str(tmp_path)).orders[0]
    assert order.skus == (("", "Gift wrap", 5), ("", "Engraving", 7))


def test_tracking_that_cannot_be_read_is_a_failed_session(tmp_path, monkeypatch):
    _write_session(tmp_path)

    def locked(_path):
        raise PermissionError

    monkeypatch.setattr(session_reports, "read_tracked_order_keys", locked)
    assert session_reports.read_details(str(tmp_path)).failed


def test_the_stamp_sees_each_file_read_details_reads(tmp_path):
    _write_session(tmp_path)
    _summary(tmp_path, "DHL", 2, 2)
    (tmp_path / "analysis" / "analysis_data.json").write_text("[]", encoding="utf-8")
    (tmp_path / "shipments.csv").write_text("order_number,tracking\n1,T\n", encoding="utf-8")
    (tmp_path / "packing" / "stray.txt").write_text("x", encoding="utf-8")

    found = {Path(p).relative_to(tmp_path).as_posix(): size for p, _mtime, size in session_reports.stamp(str(tmp_path))}

    assert sorted(found) == [
        "analysis/analysis_data.json",
        "analysis/current_state.pkl",
        "packing/DHL/session_summary.json",
        "shipments.csv",
    ]
    assert found["shipments.csv"] == (tmp_path / "shipments.csv").stat().st_size


def test_reading_in_several_threads_leaves_the_warning_filters_alone(tmp_path):
    _write_session(tmp_path)
    # Its own process: the filters are one list for the whole interpreter, and a
    # thread left by an earlier test changes it while this one is looking.
    code = """
import sys, threading, warnings
from shopify_tool import session_reports
before = list(warnings.filters)
threads = [
    threading.Thread(target=lambda: [session_reports.read_details(sys.argv[1]) for _ in range(50)])
    for _ in range(8)
]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
assert warnings.filters == before, warnings.filters
"""
    done = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        cwd=Path(__file__).parent.parent, capture_output=True, text=True, timeout=120, check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
