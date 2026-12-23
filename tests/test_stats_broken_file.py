"""A broken global_stats.json is kept and recovered, never replaced by zeros (R2-5)."""

import json
import os

import pytest

from shared import stats_manager
from shared.stats_manager import StatsManager, StatsManagerError


def _packed(manager, orders):
    manager.record_packing("M", "s", "001", orders, orders)


def _tear(path, keep=0.5):
    """What an interrupted in-place write leaves: the first part of the file."""
    data = path.read_bytes()
    path.write_bytes(data[: int(len(data) * keep)])


def _kept_aside(manager):
    return sorted(manager.stats_file.parent.glob("global_stats.corrupt-*.json"))


@pytest.fixture
def manager(tmp_path):
    m = StatsManager(str(tmp_path), retry_delay=0)
    _packed(m, 10)
    _packed(m, 20)
    return m


def test_a_half_written_file_is_read_from_the_backup(manager):
    _tear(manager.stats_file)
    broken = manager.stats_file.read_bytes()

    assert manager.get_global_stats()["total_orders_packed"] == 10
    assert manager.stats_file.read_bytes() == broken  # a read writes nothing


def test_the_next_update_recovers_and_keeps_the_broken_copy(manager):
    _tear(manager.stats_file)
    broken = manager.stats_file.read_bytes()

    _packed(manager, 1)

    stats = json.loads(manager.stats_file.read_text(encoding="utf-8"))
    assert stats["total_orders_packed"] == 11  # the backup's 10, plus this one
    assert [p.read_bytes() for p in _kept_aside(manager)] == [broken]


def test_a_file_cut_inside_a_cyrillic_letter_is_recovered(manager):
    manager.record_label_print("M", "Артикул", 1)
    data = manager.stats_file.read_bytes()
    manager.stats_file.write_bytes(data[: data.index("А".encode()) + 1])

    _packed(manager, 1)

    assert manager.get_global_stats()["total_orders_packed"] == 31


def test_an_emptied_file_is_recovered_from_the_backup(manager):
    manager.stats_file.write_bytes(b"")

    _packed(manager, 1)

    assert manager.get_global_stats()["total_orders_packed"] == 11


def test_without_a_backup_the_broken_copy_is_still_kept(tmp_path):
    m = StatsManager(str(tmp_path), retry_delay=0)
    m.stats_file.write_text('{"total_orders_packed": 3', encoding="utf-8")

    _packed(m, 1)

    assert m.get_global_stats()["total_orders_packed"] == 1
    assert _kept_aside(m)[0].read_text(encoding="utf-8") == '{"total_orders_packed": 3'


def test_an_old_versions_file_loads_and_gains_a_backup(tmp_path):
    # What 2.8.0 leaves: the file alone, no backup beside it.
    m = StatsManager(str(tmp_path), retry_delay=0)
    old = m._get_default_stats() | {"total_orders_packed": 7}
    m.stats_file.write_text(json.dumps(old), encoding="utf-8")

    _packed(m, 1)
    _tear(m.stats_file)

    assert m.get_global_stats()["total_orders_packed"] == 7


def test_the_file_is_still_written_in_place_under_its_lock(manager):
    # A PC on the old version waits on the lock of this very file.
    before = os.stat(manager.stats_file).st_ino
    _packed(manager, 1)
    assert os.stat(manager.stats_file).st_ino == before


def test_a_write_that_dies_halfway_is_not_counted_twice_on_retry(manager, monkeypatch):
    real_fsync = os.fsync
    calls = []

    def share_hiccup_once(fd):
        calls.append(fd)
        if len(calls) == 1:
            os.ftruncate(fd, 20)
            raise OSError("The specified network name is no longer available")
        real_fsync(fd)

    monkeypatch.setattr(stats_manager.os, "fsync", share_hiccup_once)

    _packed(manager, 5)

    assert manager.get_global_stats()["total_orders_packed"] == 35


def test_an_unreadable_backup_does_not_let_zeros_over_the_file(manager, monkeypatch):
    _tear(manager.stats_file)
    broken = manager.stats_file.read_bytes()
    real_read = stats_manager.Path.read_text

    def share_went_away(self, *args, **kwargs):
        if self.name.endswith(".bak"):
            raise OSError("The specified network name is no longer available")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(stats_manager.Path, "read_text", share_went_away)

    with pytest.raises(StatsManagerError):
        _packed(manager, 1)
    assert manager.stats_file.read_bytes() == broken


def test_a_backup_that_cannot_be_written_does_not_stop_the_update(manager, monkeypatch):
    def held_open(src, dst):
        raise PermissionError("The process cannot access the file")

    monkeypatch.setattr(stats_manager, "replace_with_retry", held_open)

    _packed(manager, 1)

    assert manager.get_global_stats()["total_orders_packed"] == 31
    assert not list(manager.stats_file.parent.glob(".*_tmp_*"))


def test_a_temp_file_held_open_does_not_stop_the_update(manager, monkeypatch):
    def held_open(*_a, **_k):
        raise PermissionError("The process cannot access the file")

    monkeypatch.setattr(stats_manager, "replace_with_retry", held_open)
    monkeypatch.setattr(stats_manager.Path, "unlink", held_open)

    _packed(manager, 1)

    assert manager.get_global_stats()["total_orders_packed"] == 31
