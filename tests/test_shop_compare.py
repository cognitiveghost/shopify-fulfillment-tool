"""The shop's export against the sessions: which list each order lands in."""

import json
from datetime import date, datetime

import pytest

from gui import compare_state
from shopify_tool import shop_compare as sc

COLUMNS = {
    "Name": "Order_Number",
    "Lineitem sku": "SKU",
    "Lineitem quantity": "Quantity",
    "Lineitem name": "Product_Name",
}
HEADER = "Name,Id,Created at,Financial Status,Fulfillment Status,Cancelled at,Lineitem sku,Lineitem quantity,Lineitem name"
TODAY = date(2026, 12, 29)
NOW = datetime(2026, 12, 29, 15, 0).astimezone()


def _line(number, sku="A", qty=1, status="unfulfilled", placed=20, payment="paid", cancelled="", shop_id="9"):
    return (
        f"#{number},{shop_id},2026-12-{placed:02d} 10:00:00 +0200,{payment},{status},"
        f"{cancelled},{sku},{qty},{sku} name"
    )


def _export(tmp_path, *lines, name="orders_export.csv", header=HEADER):
    path = tmp_path / name
    path.write_text("\n".join([header, *lines]) + "\n", encoding="utf-8")
    return path


def _session(name, day, results=None, wanted=None, packed=(), parcels=(), packed_day=22,
             opened=True, status="packing", failed=False):
    progress = {}
    if opened:
        progress["list"] = {
            "status": "completed",
            "completed_orders": [f"#{n}" for n in packed],
            "started_at": f"2026-12-{packed_day:02d}T10:00:00",
        }
    entry = {
        "session_name": name,
        "session_path": f"/s/{name}",
        "created_at": f"2026-12-{day:02d}T09:00:00",
        "status": "active",
        "packing_progress": progress,
    }
    data = sc.SessionData(
        results=None if results is None else {str(k): (v, "Speedy") for k, v in results.items()},
        input={str(k): v for k, v in (wanted or {}).items()},
        parcels={str(k): [{"courier": "Speedy", "tracking": "61234567890"}] for k in parcels},
        failed=failed,
    )
    found = sc.session(entry, data, NOW)
    return found if status == "packing" else sc.replace(found, status=status)


def _run(tmp_path, lines, sessions, **kwargs):
    shop = sc.read_shop([_export(tmp_path, *lines)], COLUMNS)
    return shop, sc.compare(shop, sessions, TODAY, **kwargs)


def _numbers(result, which):
    return [row.order.number for row in result.lists[which]]


def _total(result):
    return (
        sum(len(rows) for rows in result.lists.values())
        + result.agree + result.came_after + result.packed_today + result.unknown
    )


def test_every_order_lands_in_one_place(tmp_path):
    lines = [
        _line(1),  # in no session
        _line(2, cancelled="2026-12-21 10:00:00 +0200"),  # cancelled, we have it Ready
        _line(3, qty=2),  # changed: the session had 1
        _line(4),  # packed, still open
        _line(5, status="fulfilled"),  # ready in an opened session, not packed
        _line(6, status="fulfilled"),  # packed and fulfilled: agrees
        _line(7),  # packed today
        _line(8, placed=28),  # placed after the newest session
        _line(9, cancelled="2026-12-21 10:00:00 +0200"),  # cancelled, never with us
    ]
    one = {"A": 1}
    sessions = [
        _session("2026-12-22_1", 22, results={2: True, 3: True, 4: True, 5: True, 6: True},
                 wanted={2: one, 3: one, 4: one, 5: one, 6: one}, packed=(4, 6)),
        _session("2026-12-23_1", 23, results={7: True}, wanted={7: one}, packed=(7,), packed_day=29),
    ]
    _shop, result = _run(tmp_path, lines, sessions)
    assert _numbers(result, sc.MISSED) == ["#1"]
    assert _numbers(result, sc.CANCELLED) == ["#2"]
    assert _numbers(result, sc.CHANGED) == ["#3"]
    assert _numbers(result, sc.OPEN) == ["#4"]
    assert _numbers(result, sc.SENT) == ["#5"]
    assert (result.agree, result.came_after, result.packed_today) == (2, 1, 1)
    assert _total(result) == result.total == 9
    assert result.lists[sc.CHANGED][0].changes == (("A name", 2, 1),)


@pytest.mark.parametrize(
    ("results", "wanted", "where"),
    [
        ({1: False}, {1: {"A": 1}}, sc.BLOCKED),
        ({2: True}, {1: {"A": 1}}, sc.EXCLUDED),
        ({1: True}, {1: {"A": 1}}, sc.READY),
    ],
)
def test_where_a_missed_order_stopped(tmp_path, results, wanted, where):
    older = _session("2026-12-22_1", 22, results=results, wanted=wanted, opened=False)
    newer = _session("2026-12-23_1", 23, results={}, opened=False)
    _shop, result = _run(tmp_path, [_line(1)], [older, newer])
    (row,) = result.lists[sc.MISSED]
    assert (row.where, row.session.name) == (where, "2026-12-22_1")
    assert sc.can_tick(row) == (where != sc.READY)
    assert sc.ticked_by_default(row, result) == (where == sc.BLOCKED)


@pytest.mark.parametrize(
    "session",
    [
        _session("2026-12-22_1", 22, results={1: False}, wanted={1: {"A": 1}}),  # blocked in the newest
        _session("2026-12-29_1", 29, results={1: True}, wanted={1: {"A": 1}}),  # made today
        _session("2026-12-22_1", 22, wanted={1: {"A": 1}}, failed=True),  # couldn't be read
    ],
)
def test_orders_that_are_not_called_missed(tmp_path, session):
    _shop, result = _run(tmp_path, [_line(1)], [session])
    assert not result.lists[sc.MISSED]
    assert result.agree == 1


def test_an_abandoned_session_counts_as_none(tmp_path):
    gone = _session("2026-12-22_1", 22, results={1: True}, wanted={1: {"A": 1}}, status="abandoned")
    _shop, result = _run(tmp_path, [_line(1)], [gone])
    assert [r.where for r in result.lists[sc.MISSED]] == [sc.NOWHERE]


def test_fulfilled_in_no_session_is_counted_until_told_it_may_wait(tmp_path):
    lines = [_line(1, status="fulfilled")]
    _shop, result = _run(tmp_path, lines, [])
    assert (result.agree, result.fulfilled_nowhere) == (1, 1)
    _shop, waits = _run(tmp_path, lines, [], fulfilled_waits=True)
    assert _numbers(waits, sc.MISSED) == ["#1"]


def test_an_unknown_status_is_never_agreement(tmp_path):
    _shop, result = _run(tmp_path, [_line(1, status="restocked")], [])
    assert (result.unknown, result.agree) == (1, 0)


def test_no_status_column_takes_every_order_as_open(tmp_path):
    path = _export(tmp_path, "#1,A,1", header="Name,Lineitem sku,Lineitem quantity")
    shop = sc.read_shop([path], COLUMNS)
    assert not shop.has_status
    assert _numbers(sc.compare(shop, [], TODAY), sc.MISSED) == ["#1"]


def test_the_newest_file_owns_a_number_and_a_difference_is_said(tmp_path):
    import os

    old = _export(tmp_path, _line(1, "A"), name="a.csv")
    new = _export(tmp_path, _line(1, "B"), name="b.csv")
    os.utime(old, (1000, 1000))
    shop = sc.read_shop([old, new], COLUMNS)
    assert shop.conflicts == 1
    assert shop.orders["1"].lines[0].sku == "B"


def test_a_new_file_holds_only_the_ticked_orders_and_reads_back(tmp_path):
    path = _export(tmp_path, _line(1, "A"), "#1,,,,,,C,3,C name", _line(2, "B"))
    shop = sc.read_shop([path], COLUMNS)
    out = sc.write_orders(shop, ["1"], tmp_path)
    again = sc.read_shop([out], COLUMNS)
    assert list(again.orders) == ["1"]
    assert [(line.sku, line.quantity) for line in again.orders["1"].lines] == [("A", 1), ("C", 3)]


def test_reading_a_session_from_its_folder(tmp_path):
    (tmp_path / "input").mkdir()
    (tmp_path / "analysis").mkdir()
    _export(tmp_path / "input", _line(1, "A", 2), name="orders_export.csv")
    (tmp_path / "analysis" / "analysis_data.json").write_text(
        json.dumps([{"order_number": "#1", "status": "Fulfillable", "courier": "DHL", "items": []}]),
        encoding="utf-8",
    )
    data = sc.read_session(tmp_path, {"column_mappings": {"orders": COLUMNS}})
    assert data.results == {"1": (True, "DHL")}
    assert data.input == {"1": {"A": 2}}
    assert not data.failed


def _state(shop, result, **kwargs):
    return compare_state.state(
        client_name="Alma", paths=["/d/orders_export.csv"], recent=[], shop=shop, result=result,
        which=kwargs.pop("which", sc.MISSED), ticks=kwargs.pop("ticks", {}), sort={}, today=TODAY,
        **kwargs,
    )


def test_the_footer_adds_up_and_the_button_counts_the_ticks(tmp_path):
    shop, result = _run(tmp_path, [_line(1), _line(2, placed=28)], [])
    state = _state(shop, result)
    assert state["foot"].startswith(
        "2 orders in the file: 2 to check, 0 agree, 0 came after the last session, 0 packed today."
    )
    assert state["compare"]["action"] == "New session with 2 orders"
    off = _state(shop, result, ticks={"1": False, "2": False})
    assert off["compare"]["action_off"]
    assert any("Right client?" in line for line in state["compare"]["warnings"])


def test_without_status_two_lists_are_off_and_it_asks_first(tmp_path):
    path = _export(tmp_path, "#1,A,1", header="Name,Lineitem sku,Lineitem quantity")
    shop = sc.read_shop([path], COLUMNS)
    result = sc.compare(shop, [], TODAY)
    assert _state(shop, result, ask=True)["compare"]["ask"]["text"] == "Are all 1 orders still open in the shop?"
    state = _state(shop, result)
    off = {g["key"] for g in state["segments"] if g["off"]}
    assert off == {sc.CANCELLED, sc.SENT}
    assert state["compare"]["switch"] is None


def test_packed_in_an_abandoned_session_is_not_missed(tmp_path):
    gone = _session("2026-12-22_1", 22, results={1: True}, wanted={1: {"A": 1}}, packed=(1,),
                    status="abandoned")
    _shop, result = _run(tmp_path, [_line(1)], [gone])
    assert not result.lists[sc.MISSED]
    assert _numbers(result, sc.OPEN) == ["#1"]


def test_loaded_but_not_analysed_is_unticked(tmp_path):
    loaded = _session("2026-12-22_1", 22, wanted={1: {"A": 1}}, opened=False)
    _shop, result = _run(tmp_path, [_line(1)], [loaded])
    (row,) = result.lists[sc.MISSED]
    assert row.where == sc.LOADED
    assert not sc.ticked_by_default(row, result)


def test_a_cancel_date_it_cannot_read_and_a_comma_quantity(tmp_path):
    path = _export(tmp_path, _line(1, qty='"1,0"', cancelled="21.12.2026 10:00"))
    order = sc.read_shop([path], COLUMNS).orders["1"]
    assert order.cancelled
    assert order.units == 1


def test_the_orders_a_session_was_made_with_are_read_back(tmp_path):
    sc.write_taken(tmp_path, ["1", "2"])
    assert sc.read_session(tmp_path, {"column_mappings": {"orders": COLUMNS}}).taken == {"1", "2"}
