"""Tests for store_input and session_input_path (session inputs are never overwritten)."""

import json

import pytest

from shopify_tool import session_manager
from shopify_tool.session_manager import session_input_path, store_input


def _write(path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_a_new_input_takes_the_base_name(tmp_path):
    src = _write(tmp_path / "src" / "orders_export.csv", b"new")
    input_dir = tmp_path / "input"
    input_dir.mkdir()

    assert store_input(src, input_dir, "orders_export.csv") == "orders_export.csv"
    assert (input_dir / "orders_export.csv").read_bytes() == b"new"


def test_an_existing_input_is_never_overwritten(tmp_path):
    input_dir = tmp_path / "input"
    _write(input_dir / "orders_export.csv", b"old")
    src = _write(tmp_path / "src" / "orders_export.csv", b"new")

    assert store_input(src, input_dir, "orders_export.csv") == "orders_export_2.csv"
    assert (input_dir / "orders_export.csv").read_bytes() == b"old"
    assert (input_dir / "orders_export_2.csv").read_bytes() == b"new"


def test_numbering_continues_past_the_last_copy(tmp_path):
    input_dir = tmp_path / "input"
    _write(input_dir / "orders_export.csv", b"a")
    _write(input_dir / "orders_export_2.csv", b"b")
    src = _write(tmp_path / "src" / "orders_export.csv", b"c")

    assert store_input(src, input_dir, "orders_export.csv") == "orders_export_3.csv"


def test_a_source_inside_input_is_used_in_place(tmp_path):
    input_dir = tmp_path / "input"
    src = _write(input_dir / "inventory_2.csv", b"stock")
    before = sorted(p.name for p in input_dir.iterdir())

    assert store_input(src, input_dir, "inventory.csv") == "inventory_2.csv"
    assert sorted(p.name for p in input_dir.iterdir()) == before


def test_identical_bytes_reuse_the_current_copy(tmp_path):
    input_dir = tmp_path / "input"
    _write(input_dir / "inventory.csv", b"same")
    src = _write(tmp_path / "downloads" / "inventory.csv", b"same")

    assert store_input(src, input_dir, "inventory.csv", current_name="inventory.csv") == "inventory.csv"
    assert sorted(p.name for p in input_dir.iterdir()) == ["inventory.csv"]


def test_different_bytes_from_the_current_copy_make_a_new_one(tmp_path):
    input_dir = tmp_path / "input"
    _write(input_dir / "inventory.csv", b"old")
    src = _write(tmp_path / "downloads" / "inventory.csv", b"new")

    assert store_input(src, input_dir, "inventory.csv", current_name="inventory.csv") == "inventory_2.csv"
    assert (input_dir / "inventory.csv").read_bytes() == b"old"
    assert (input_dir / "inventory_2.csv").read_bytes() == b"new"


def test_a_failed_copy_leaves_no_partial_file(tmp_path, monkeypatch):
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    src = _write(tmp_path / "src" / "orders_export.csv", b"data")

    def boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(session_manager.shutil, "copyfileobj", boom)

    with pytest.raises(OSError):
        store_input(src, input_dir, "orders_export.csv")
    assert not list(input_dir.glob("orders_export*.csv"))


def _session_with_info(tmp_path, info):
    session = tmp_path / "session"
    (session / "input").mkdir(parents=True)
    if info is not None:
        (session / "session_info.json").write_text(json.dumps(info), encoding="utf-8")
    return session


def test_session_input_path_follows_session_info(tmp_path):
    session = _session_with_info(tmp_path, {"stock_file": "inventory_2.csv"})
    _write(session / "input" / "inventory_2.csv", b"x")

    assert session_input_path(session, "stock") == session / "input" / "inventory_2.csv"


def test_session_input_path_falls_back_to_legacy_names(tmp_path):
    no_info = _session_with_info(tmp_path / "a", None)
    _write(no_info / "input" / "inventory.csv", b"x")
    assert session_input_path(no_info, "stock") == no_info / "input" / "inventory.csv"

    no_key = _session_with_info(tmp_path / "b", {"status": "active"})
    _write(no_key / "input" / "inventory.csv", b"x")
    assert session_input_path(no_key, "stock") == no_key / "input" / "inventory.csv"

    orders = _session_with_info(tmp_path / "c", None)
    _write(orders / "input" / "orders_export.csv", b"x")
    assert session_input_path(orders, "orders") == orders / "input" / "orders_export.csv"


def test_session_input_path_null_key_means_none(tmp_path):
    session = _session_with_info(tmp_path, {"stock_file": None})
    _write(session / "input" / "inventory.csv", b"stale")

    assert session_input_path(session, "stock") is None


def test_session_input_path_missing_file_is_none(tmp_path):
    session = _session_with_info(tmp_path, {"stock_file": "inventory_2.csv"})

    assert session_input_path(session, "stock") is None
