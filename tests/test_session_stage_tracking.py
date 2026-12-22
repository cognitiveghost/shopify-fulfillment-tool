"""Shipped needs shipments.csv: the reader, and the loader that uses it (ADR 0025)."""

from gui.session_browser_widget import _read_tracking
from shopify_tool.shipments import tracked_order_keys, upsert_shipments


def test_no_file_means_nothing_tracked(tmp_path):
    assert tracked_order_keys(tmp_path) == set()


def test_keys_ignore_the_hash_and_rows_without_tracking(tmp_path):
    (tmp_path / "shipments.csv").write_text(
        "order_number;tracking\n#1001;A1\n1002;\n;B2\n", encoding="utf-8-sig"
    )
    assert tracked_order_keys(tmp_path) == {"1001"}


def test_what_the_label_tools_write_is_read_back(tmp_path):
    upsert_shipments(tmp_path, [{"order_number": "#1001", "courier": "Speedy", "tracking": "A1"}])
    assert tracked_order_keys(tmp_path) == {"1001"}


def test_an_unreadable_file_only_holds_back_shipped(tmp_path):
    (tmp_path / "shipments.csv").write_bytes(b"\xff\xfe\x00broken")
    assert tracked_order_keys(tmp_path) == set()


def test_only_fully_packed_open_sessions_are_read(tmp_path):
    (tmp_path / "shipments.csv").write_text("order_number,tracking\n1,A\n", encoding="utf-8")
    packed = {
        "session_path": str(tmp_path),
        "status": "active",
        "statistics": {"packing_lists": ["a"]},
        "packing_progress": {"a": {"status": "completed"}},
    }
    packing = {**packed, "packing_progress": {"a": {"status": "in_progress"}}}
    closed = {**packed, "status": "completed", "status_manually_set": True}
    _read_tracking([packed, packing, closed])
    assert packed["tracked_orders"] == {"1"}
    assert "tracked_orders" not in packing
    assert "tracked_orders" not in closed


def test_a_cancelled_load_stops_reading(tmp_path):
    entry = {
        "session_path": str(tmp_path),
        "status": "active",
        "statistics": {"packing_lists": ["a"]},
        "packing_progress": {"a": {"status": "completed"}},
    }
    _read_tracking([entry], stop=lambda: True)
    assert "tracked_orders" not in entry
