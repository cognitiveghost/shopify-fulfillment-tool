"""Order exports found in Downloads, CSV or zip."""

import os
import time
import zipfile

import pytest

from shopify_tool import downloads

COLUMNS = {"Name": "Order_Number", "Lineitem sku": "SKU", "Lineitem quantity": "Quantity"}
HEADER = "Name,Lineitem sku,Lineitem quantity\n"


def _csv(path, *orders, age_hours=0.0):
    path.write_text(HEADER + "".join(f"{n},A1,1\n" for n in orders), encoding="utf-8")
    stamp = time.time() - age_hours * 3600
    os.utime(path, (stamp, stamp))
    return path


def test_an_export_is_counted_by_its_orders_not_its_lines(tmp_path):
    path = _csv(tmp_path / "orders_export.csv", "#1", "#1", "#2")
    [found] = downloads.read_export(path, COLUMNS)
    assert (found.name, found.orders, found.path) == ("orders_export.csv", 2, path)


def test_other_files_are_not_exports(tmp_path):
    stock = tmp_path / "stock.csv"
    stock.write_text("SKU;Stock\nA1;3\n", encoding="utf-8")
    header_only = _csv(tmp_path / "empty.csv")
    cp1251 = tmp_path / "excel.csv"
    cp1251.write_bytes(HEADER.encode() + "#1,Щ,1\n".encode("cp1251"))
    note = tmp_path / "note.txt"
    note.write_text(HEADER + "#1,A1,1\n")
    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not a zip")
    for path in (stock, header_only, cp1251, note, broken):
        assert downloads.read_export(path, COLUMNS) == [], path.name
    with pytest.raises(OSError):  # "not just now", which is not "not an export"
        downloads.read_export(tmp_path / "gone.csv", COLUMNS)


def test_a_mapping_without_the_quantity_recognises_nothing(tmp_path):
    path = _csv(tmp_path / "o.csv", "#1")
    assert downloads.read_export(path, {"Name": "Order_Number", "Lineitem sku": "SKU"}) == []


def test_every_export_in_a_zip_is_unpacked_flat(tmp_path):
    plain = _csv(tmp_path / "a.csv", "#1", age_hours=3)
    zipped = tmp_path / "orders.zip"
    with zipfile.ZipFile(zipped, "w") as archive:
        archive.write(plain, "../../a.csv")
        archive.writestr("sub/a.csv", HEADER + "#2,A1,1\n#3,A1,1\n")
        archive.writestr("readme.txt", "hello")
    out = tmp_path / "unpacked"
    found = downloads.read_export(zipped, COLUMNS, unpack_to=out)
    assert [e.orders for e in found] == [1, 2]
    assert len({e.path for e in found}) == 2
    assert all(e.path.parent.parent == out and e.source == zipped for e in found)
    # As old as the download, so the export check's age warning means the same.
    assert abs(found[0].path.stat().st_mtime - zipped.stat().st_mtime) < 2
    assert downloads.read_export(zipped, COLUMNS, unpack_to=out) == found


def test_the_newest_export_of_the_last_day_wins(tmp_path):
    _csv(tmp_path / "older.csv", "#1", age_hours=2)
    newer = _csv(tmp_path / "newer.csv", "#2", age_hours=1)
    other = tmp_path / "newest.csv"
    other.write_text("a,b\n1,2\n")
    (tmp_path / "sub").mkdir()
    _csv(tmp_path / "sub" / "deeper.csv", "#3")
    [found] = downloads.newest_export(tmp_path, COLUMNS)
    assert found.path == newer


def test_nothing_older_than_a_day_and_no_folder_is_nothing(tmp_path):
    _csv(tmp_path / "old.csv", "#1", age_hours=25)
    assert downloads.newest_export(tmp_path, COLUMNS) == []
    assert downloads.newest_export(tmp_path / "missing", COLUMNS) == []


def test_looking_again_does_not_read_again(tmp_path, monkeypatch):
    _csv(tmp_path / "o.csv", "#1")
    cache = {}
    first = downloads.newest_export(tmp_path, COLUMNS, cache=cache)
    monkeypatch.setattr(downloads, "read_export", lambda *a: 1 / 0)
    assert downloads.newest_export(tmp_path, COLUMNS, cache=cache) == first


def test_a_zip_says_how_many_of_its_files_were_not_read(tmp_path):
    zipped = tmp_path / "orders.zip"
    with zipfile.ZipFile(zipped, "w") as archive:
        archive.writestr("a.csv", HEADER + "#1,A1,1\n")
        archive.writestr("b.csv", HEADER.encode() + "#2,Щ,1\n".encode("cp1251"))
        archive.writestr("empty.csv", HEADER)
    [found] = downloads.read_export(zipped, COLUMNS, unpack_to=tmp_path / "out")
    assert (found.orders, found.skipped) == (1, 1)


def test_a_file_held_for_a_moment_is_read_at_the_next_look(tmp_path, monkeypatch):
    path = _csv(tmp_path / "o.csv", "#1")
    cache = {}
    read = downloads.read_export
    monkeypatch.setattr(downloads, "read_export", lambda *a: (_ for _ in ()).throw(PermissionError()))
    assert downloads.newest_export(tmp_path, COLUMNS, cache=cache) == []
    monkeypatch.setattr(downloads, "read_export", read)
    assert [e.path for e in downloads.newest_export(tmp_path, COLUMNS, cache=cache)] == [path]
