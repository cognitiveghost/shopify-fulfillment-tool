"""Order exports sitting in this PC's Downloads folder, as CSV or zip.

Pure: reads files, never a page, and writes nothing but the CSVs it unpacks
from a zip into a folder of this PC's own temp space. Exports hold customer
data, so only file names are logged and nothing goes to the server from here.
Used by the Client sites window and the Setup page (and later by Compare).
"""

from __future__ import annotations

import atexit
import csv
import logging
import os
import shutil
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from shopify_tool import core
from shopify_tool.csv_utils import resolve_delimiter
from shopify_tool.preflight import file_sha256

logger = logging.getLogger(__name__)

# What a file's header must hold to count as an orders export.
_NEEDED = ("Order_Number", "SKU", "Quantity")
RECENT_HOURS = 24.0
# A folder full of other CSVs must not be read end to end.
_MOST_LOOKED_AT = 20
_MOST_MEMBERS = 20
_MOST_UNPACKED = 200 * 1024 * 1024

_unpacked: Path | None = None


@dataclass(frozen=True)
class Export:
    path: Path  # the CSV to load
    name: str
    orders: int
    modified: float  # when the file arrived in Downloads
    digest: str  # the same content twice is one export
    source: Path  # the file in Downloads: the CSV itself, or the zip


def unpack_folder() -> Path:
    """This run's folder for unzipped exports, removed when the app ends."""
    global _unpacked
    if _unpacked is None or not _unpacked.is_dir():
        _unpacked = Path(tempfile.mkdtemp(prefix="fulfilment-export-"))
        atexit.register(shutil.rmtree, _unpacked, ignore_errors=True)
    return _unpacked


def _read_csv_export(
    path: Path, columns: dict, setting: str | None, source: Path, modified: float
) -> Export | None:
    wanted = {name: column for column, name in columns.items() if name in _NEEDED}
    if len(wanted) < len(_NEEDED) or not core.is_utf8_text(path):
        return None
    delimiter = resolve_delimiter(str(path), setting, "orders")
    with open(path, encoding="utf-8-sig", newline="") as handle:
        header = next(csv.reader(handle, delimiter=delimiter), [])
    if not set(wanted.values()) <= set(header):
        return None
    _rows, orders = core.csv_row_stats(path, delimiter, wanted["Order_Number"])
    if not orders:
        return None
    return Export(path, path.name, orders, modified, file_sha256(path), source)


def _unzip(path: Path, unpack_to: Path) -> list[Path]:
    """The zip's CSVs, written flat under `unpack_to`. Member paths are never
    followed: only the file name is used."""
    out: list[Path] = []
    with zipfile.ZipFile(path) as archive:
        members = [
            m
            for m in archive.infolist()
            if not m.is_dir()
            and m.filename.lower().endswith(".csv")
            and not m.filename.startswith("__MACOSX")
            and not m.flag_bits & 1  # asks for a password
        ][:_MOST_MEMBERS]
        if sum(m.file_size for m in members) > _MOST_UNPACKED:
            logger.warning("%s unpacks to too much; left alone", path.name)
            return []
        folder = unpack_to / file_sha256(path)[:16]
        folder.mkdir(parents=True, exist_ok=True)
        stamp = path.stat().st_mtime
        for number, member in enumerate(members, 1):
            name = member.filename.replace("\\", "/").rsplit("/", 1)[-1]
            target = folder / name
            if target in out:
                target = folder / f"{number}_{name}"
            if not target.is_file() or target.stat().st_size != member.file_size:
                with archive.open(member) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            # The export check asks how old the file is: as old as the download.
            os.utime(target, (stamp, stamp))
            out.append(target)
    return out


def read_export(
    path: Path,
    columns: dict,
    setting: str | None = None,
    unpack_to: Path | None = None,
) -> list[Export]:
    """The orders exports in one downloaded file: none when it isn't one.

    `columns` is the client's orders mapping (CSV column -> internal name) and
    `setting` its orders delimiter setting.
    """
    path = Path(path)
    kind = path.suffix.lower()
    if kind not in (".csv", ".zip"):
        return []
    try:
        modified = path.stat().st_mtime
        files = [path] if kind == ".csv" else _unzip(path, unpack_to or unpack_folder())
        found = [_read_csv_export(f, columns, setting, path, modified) for f in files]
    except Exception:
        # A download is anyone's file: whatever is wrong with it, it isn't an export.
        logger.exception("Could not read the downloaded file %s", path.name)
        return []
    return [export for export in found if export is not None]


def newest_export(
    folder: Path,
    columns: dict,
    setting: str | None = None,
    unpack_to: Path | None = None,
    now: float | None = None,
    cache: dict | None = None,
) -> list[Export]:
    """The newest export in `folder`'s top level from the last day, or nothing.

    All of one file: a zip can hold several. `cache` keeps what a file held,
    so looking again doesn't read it again.
    """
    since = (now if now is not None else time.time()) - RECENT_HOURS * 3600
    recent = []
    try:
        for path in Path(folder).iterdir():
            if path.suffix.lower() in (".csv", ".zip") and path.is_file():
                stat = path.stat()
                if stat.st_mtime >= since:
                    recent.append((stat.st_mtime, path.name, stat.st_size, path))
    except OSError:
        logger.exception("Could not list the Downloads folder")
        return []
    cache = cache if cache is not None else {}
    for mtime, _name, size, path in sorted(recent, reverse=True)[:_MOST_LOOKED_AT]:
        key = (str(path), mtime, size, tuple(sorted(columns.items())), setting)
        if key not in cache:
            cache[key] = read_export(path, columns, setting, unpack_to)
        if cache[key]:
            return cache[key]
    return []
