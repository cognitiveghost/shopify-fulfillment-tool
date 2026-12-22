"""Archive by activity, whole-or-nothing files, and inventory memory across PCs."""

import json
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from shopify_tool import profile_manager as pm
from shopify_tool.atomic_file import atomic_binary
from shopify_tool.profile_manager import ProfileManager, ProfileManagerError
from shopify_tool.session_lifecycle import age_cell, derive_status_updates

NOW = datetime(2026, 12, 21, 12, 0).astimezone()


def ago(days):
    return (NOW - timedelta(days=days)).isoformat()


def entry(**fields):
    return {"session_name": "s", "status": "active", "created_at": ago(90), **fields}


def packed(days):
    return {"DHL": {"status": "in_progress", "updated_at": ago(days)}}


# --- archive --------------------------------------------------------------------


@pytest.mark.parametrize(
    "activity",
    [{"packing_progress": packed(1)}, {"last_updated": ago(2)}],
)
def test_an_old_session_still_being_worked_on_is_not_archived(activity):
    assert derive_status_updates([entry(**activity)], NOW) == {}


def test_a_truly_idle_session_is_archived():
    idle = entry(last_updated=ago(40), packing_progress=packed(31))
    assert derive_status_updates([idle], NOW) == {"s": "archived"}


def test_the_countdown_counts_from_the_last_write():
    _, tooltip, warn = age_cell(entry(last_updated=ago(1)), NOW)
    assert warn is False and "Archives" not in tooltip
    _, tooltip, warn = age_cell(entry(last_updated=ago(25)), NOW)
    assert warn is True and "Archives in 5 d" in tooltip


# --- files ----------------------------------------------------------------------


def test_a_failed_write_keeps_the_old_file_and_leaves_no_temp(tmp_path):
    target = tmp_path / "list.xlsx"
    target.write_bytes(b"old")
    with pytest.raises(RuntimeError), atomic_binary(target) as handle:
        handle.write(b"half")
        raise RuntimeError("share went away")
    assert target.read_bytes() == b"old"
    assert [f.name for f in tmp_path.iterdir()] == ["list.xlsx"]


def test_a_finished_write_replaces_the_file(tmp_path):
    target = tmp_path / "list.xlsx"
    with atomic_binary(target) as handle:
        handle.write(b"new")
        assert not target.exists()
    assert target.read_bytes() == b"new"


def test_a_client_that_cannot_be_written_leaves_no_half_profile(tmp_path, monkeypatch):
    manager = ProfileManager(str(tmp_path))
    monkeypatch.setattr(pm, "atomic_write_json", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    with pytest.raises(ProfileManagerError):
        manager.create_client_profile("ACME", "Acme")
    assert not (manager.clients_dir / "CLIENT_ACME").exists()


# --- inventory memory -----------------------------------------------------------


@pytest.fixture
def two_pcs(tmp_path):
    first = ProfileManager(str(tmp_path))
    first.create_client_profile("ACME", "Acme")
    second = ProfileManager(str(tmp_path))
    # Two PCs share no thread lock: only the file lock stands between them.
    first._config_write_lock = threading.RLock()
    second._config_write_lock = threading.RLock()
    return first, second


def memory(manager):
    path = manager.clients_dir / "CLIENT_ACME" / "shopify_config.json"
    return json.loads(path.read_text(encoding="utf-8"))["inventory_memory"]


def test_two_pcs_saving_memory_lose_neither_update(two_pcs, monkeypatch):
    first, second = two_pcs
    loaded, release = threading.Event(), threading.Event()
    real_save = first.save_shopify_config

    def slow_save(*args, **kwargs):
        loaded.set()  # the first PC has read the file and not written it yet
        release.wait(5)
        return real_save(*args, **kwargs)

    monkeypatch.setattr(first, "save_shopify_config", slow_save)
    a = threading.Thread(
        target=first.save_inventory_memory, args=("ACME", {"A": 1}), kwargs={"names_dict": {"A": "Apple"}}
    )
    b = threading.Thread(target=second.save_inventory_memory, args=("ACME", {"A": 2}))
    a.start()
    assert loaded.wait(5)
    b.start()
    b.join(0.5)
    assert b.is_alive()  # waiting for the first PC
    release.set()
    a.join(10)
    b.join(10)
    assert memory(first)["skus"] == {"A": 2.0}
    assert memory(first)["names"] == {"A": "Apple"}


def test_a_lock_that_never_frees_fails_and_keeps_the_memory(two_pcs, monkeypatch):
    first, second = two_pcs
    first.save_inventory_memory("ACME", {"A": 1})
    monkeypatch.setattr(pm, "INVENTORY_LOCK_TIMEOUT", 0.3)
    with first._inventory_file_lock("ACME"), pytest.raises(ProfileManagerError, match="previous"):
        second.save_inventory_memory("ACME", {"A": 9})
    assert memory(first)["skus"] == {"A": 1.0}


def test_memory_another_run_took_over_is_not_rewritten(two_pcs):
    first, second = two_pcs
    first.save_inventory_memory("ACME", {"A": 5}, session="run_a")
    second.save_inventory_memory("ACME", {"A": 3}, session="run_b")
    assert first.save_inventory_memory("ACME", {"A": 9}, session="run_a", only_if_session="run_a") is False
    assert memory(first)["skus"] == {"A": 3.0}


def test_a_locked_workbook_is_named_not_its_temp_file(tmp_path, monkeypatch):
    from shopify_tool import atomic_file

    def busy(src, dst):
        raise PermissionError(13, "in use", str(src))

    monkeypatch.setattr(atomic_file, "replace_with_retry", busy)
    target = tmp_path / "DHL.xlsx"
    with pytest.raises(PermissionError) as caught, atomic_binary(target) as handle:
        handle.write(b"x")
    assert caught.value.filename == str(target)


def test_a_session_resumed_after_the_listing_is_not_archived(tmp_path):
    from shopify_tool.session_manager import SessionManager

    profiles = ProfileManager(str(tmp_path))
    profiles.create_client_profile("ACME", "Acme")
    sessions = SessionManager(profiles)
    path = sessions.create_session("ACME")
    (listed,) = sessions.list_client_sessions("ACME")
    # Packing Tool starts on it after the listing.
    info_path = Path(path) / "session_info.json"
    info = json.loads(info_path.read_text(encoding="utf-8"))
    later = (datetime.now().astimezone() + timedelta(minutes=1)).isoformat()
    info["packing_progress"] = {"DHL": {"status": "in_progress", "updated_at": later}}
    info_path.write_text(json.dumps(info), encoding="utf-8")

    assert sessions.apply_status_updates("ACME", {listed["session_name"]: "archived"}) == 0
    assert sessions.get_session_info(path)["status"] == "active"
