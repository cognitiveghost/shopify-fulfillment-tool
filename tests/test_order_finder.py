"""Find an order in any session: the index, its cache on this PC, and the matching."""

import json
import os
from pathlib import Path

import pytest

from shopify_tool import order_finder as of


def _session(root: Path, client: str, name: str, orders, *, data=None, created=None):
    path = root / f"CLIENT_{client}" / name
    (path / "analysis").mkdir(parents=True, exist_ok=True)
    if data is None:
        data = {"orders": [{"order_number": o} for o in orders]}
    (path / "analysis" / "analysis_data.json").write_text(json.dumps(data), encoding="utf-8")
    return of.Session(client, client + " name", name, str(path), created or name)


def _scan(sessions, index):
    for session in sessions:
        found = of.read_session(session, index.stamp(session))
        if found is not of.UNCHANGED:
            index.put(session, found)


@pytest.fixture
def index(tmp_path):
    return of.OrderIndex(tmp_path / "cache", r"\\server\share")


def _keys(result):
    return [(h.session.client_id, h.session.name, h.order) for h in result.hits]


def test_hash_and_spaces_agree(tmp_path, index):
    _scan([_session(tmp_path, "A", "2026-12-01_1", ["#1042"])], index)
    for query in ("1042", "#1042", "  #1042 "):
        assert _keys(index.search(query)) == [("A", "2026-12-01_1", "#1042")]


def test_plain_list_json_is_read(tmp_path, index):
    session = _session(tmp_path, "A", "2026-12-01_1", [], data=[{"Order_Number": "7001"}])
    _scan([session], index)
    assert [h.order for h in index.search("7001").hits] == ["7001"]


def test_prefix_needs_three_characters_and_exact_comes_first(tmp_path, index):
    _scan(
        [
            _session(tmp_path, "A", "2026-12-02_1", ["10421"]),
            _session(tmp_path, "A", "2026-12-01_1", ["104"]),
        ],
        index,
    )
    assert index.search("10").hits == []
    assert [h.order for h in index.search("104").hits] == ["104", "10421"]


def test_current_client_first_then_newest(tmp_path, index):
    _scan(
        [
            _session(tmp_path, "A", "2026-12-01_1", ["55"]),
            _session(tmp_path, "B", "2026-12-03_1", ["55"]),
            _session(tmp_path, "A", "2026-12-02_1", ["55"]),
            _session(tmp_path, "B", "2026-11-01_1", ["55"]),
        ],
        index,
    )
    assert [h.session.name for h in index.search("55", current_client="B").hits] == [
        "2026-12-03_1", "2026-11-01_1", "2026-12-02_1", "2026-12-01_1",
    ]
    assert [h.session.name for h in index.search("55").hits][:2] == ["2026-12-03_1", "2026-12-02_1"]


def test_more_than_fifty_hits_are_cut(tmp_path, index):
    _scan([_session(tmp_path, "A", "2026-12-01_1", [str(1000 + i) for i in range(60)])], index)
    result = index.search("10")
    assert result.hits == [] and not result.more
    result = index.search("100")
    assert len(result.hits) == 10 and not result.more
    _scan([_session(tmp_path, "A", "2026-12-02_1", [f"200{i:02}" for i in range(60)])], index)
    result = index.search("200")
    assert len(result.hits) == of.LIMIT and result.more


def test_cache_survives_and_holds_no_names(tmp_path, index):
    data = {"orders": [{"order_number": "1", "customer_name": "Jane Roe", "address": "Main St"}]}
    _scan([_session(tmp_path, "A", "2026-12-01_1", [], data=data)], index)
    index.save()
    text = index.path.read_text(encoding="utf-8")
    assert "Jane" not in text and "Main St" not in text and "A name" not in text
    again = of.OrderIndex(tmp_path / "cache", r"\\server\share")
    assert [h.order for h in again.search("1").hits] == []  # not listed yet
    again.listed([_session(tmp_path, "A", "2026-12-01_1", [], data=data)], {"A"})
    assert [h.order for h in again.search("1").hits] == ["1"]


def test_cache_is_per_server(tmp_path):
    one = of.OrderIndex(tmp_path, r"\\live\share")
    two = of.OrderIndex(tmp_path, r"C:\test")
    assert one.path != two.path


def test_damaged_cache_is_deleted_and_rebuilt(tmp_path, index):
    index.path.parent.mkdir(parents=True, exist_ok=True)
    index.path.write_text("{not json", encoding="utf-8")
    again = of.OrderIndex(tmp_path / "cache", r"\\server\share")
    assert not again.path.exists()
    session = _session(tmp_path, "A", "2026-12-01_1", ["9"])
    _scan([session], again)
    again.save()
    assert json.loads(again.path.read_text(encoding="utf-8"))["sessions"]


def test_changed_file_is_reread_unchanged_is_not(tmp_path, index):
    session = _session(tmp_path, "A", "2026-12-01_1", ["1"])
    _scan([session], index)
    assert of.read_session(session, index.stamp(session)) is of.UNCHANGED
    _session(tmp_path, "A", "2026-12-01_1", ["1", "2"])
    _scan([session], index)
    assert [h.order for h in index.search("2").hits] == ["2"]


def test_a_gone_session_is_dropped_only_for_a_listed_client(tmp_path, index):
    a = _session(tmp_path, "A", "2026-12-01_1", ["1"])
    b = _session(tmp_path, "B", "2026-12-01_1", ["1"])
    _scan([a, b], index)
    index.listed([], {"A"})  # B's listing failed: its entry stays
    assert [h.session.client_id for h in index.search("1").hits] == ["B"]


def test_no_analysis_and_broken_json(tmp_path, index):
    session = _session(tmp_path, "A", "2026-12-01_1", ["1"])
    _scan([session], index)
    file = Path(session.path) / "analysis" / "analysis_data.json"
    file.write_text("{half", encoding="utf-8")
    index_before = index.search("1").hits
    assert index_before
    assert of.read_session(session, index.stamp(session)) is of.FAILED  # keep what was read
    os.remove(file)
    _scan([session], index)
    assert index.search("1").hits == []


def test_ready_keys(tmp_path):
    history = tmp_path / "fulfillment_history.csv"
    assert of.read_ready(history) is None
    history.write_text(
        "Order_Number,Execution_Date,Session\n#1,2026-12-01,S1\n2,2026-12-01,S2\n", encoding="utf-8"
    )
    assert of.read_ready(history) == {"S1": {"1"}, "S2": {"2"}}
    history.write_bytes(b"\xff\xfe\x00bad")
    assert of.read_ready(history) is None


def test_state_is_never_guessed():
    ready = {"S1": {"1"}}
    assert of.state_of(ready, "S1", "#1", False) is True
    assert of.state_of(ready, "S1", "2", True) is False
    assert of.state_of(ready, "S1", "2", False) is None  # held or removed since the run
    assert of.state_of(ready, "S2", "1", True) is None  # the history says nothing about it
    assert of.state_of(None, "S1", "1", True) is None


def test_the_runs_blocked_orders_are_kept(tmp_path, index):
    data = {"orders": [
        {"order_number": "1", "order_fulfillment_status": "Fulfillable"},
        {"order_number": "2", "order_fulfillment_status": "Not Fulfillable"},
    ]}
    _scan([_session(tmp_path, "A", "2026-12-01_1", [], data=data)], index)
    assert [index.search(n).hits[0].blocked for n in ("1", "2")] == [False, True]


def test_tracking(tmp_path):
    assert of.read_tracking(tmp_path) == {}
    (tmp_path / "shipments.csv").write_text(
        "order_number;courier;tracking;parcel_count;weight_kg\n"
        "#1;Speedy;6123;2;\n1;Speedy;6124;2;\n2;DHL;;1;\n",
        encoding="utf-8-sig",
    )
    assert of.read_tracking(tmp_path) == {"1": "Speedy 6123 +1"}
