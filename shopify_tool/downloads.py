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
from dataclasses import dataclass, replace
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
    skipped: int = 0  # CSVs in the same zip that couldn't be taken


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
    """The export in `path`, or None when it isn't one. One with no orders
    comes back with `orders` 0: nothing to load, but nothing lost either."""
    wanted = {name: column for column, name in columns.items() if name in _NEEDED}
    if len(wanted) < len(_NEEDED):
        return None
    try:
        delimiter = resolve_delimiter(str(path), setting, "orders")
        with open(path, encoding="utf-8-sig", newline="") as handle:
            header = next(csv.reader(handle, delimiter=delimiter), [])
    except (UnicodeDecodeError, csv.Error):
        return None
    # The header first: a big file of something else is not read to the end.
    if not set(wanted.values()) <= set(header) or not core.is_utf8_text(path):
        return None
    _rows, orders = core.csv_row_stats(path, delimiter, wanted["Order_Number"])
    return Export(path, path.name, orders or 0, modified, file_sha256(path), source)


def _unzip(path: Path, unpack_to: Path) -> tuple[list[Path], int]:
    """The zip's CSVs, written flat under `unpack_to`, and how many were left
    in it. Member paths are never followed: only the file name is used."""
    out: list[Path] = []
    with zipfile.ZipFile(path) as archive:
        every = [
            m
            for m in archive.infolist()
            if not m.is_dir()
            and m.filename.lower().endswith(".csv")
            and not m.filename.startswith("__MACOSX")
        ]
        members = [m for m in every if not m.flag_bits & 1][:_MOST_MEMBERS]  # 1: password
        if not members:
            return [], len(every)
        if sum(m.file_size for m in members) > _MOST_UNPACKED:
            logger.warning("%s unpacks to too much; left alone", path.name)
            return [], len(every)
        folder = unpack_to / file_sha256(path)[:16]
        folder.mkdir(parents=True, exist_ok=True)
        stamp = path.stat().st_mtime
        for number, member in enumerate(members, 1):
            name = member.filename.replace("\\", "/").rsplit("/", 1)[-1]
            target = folder / name
            if target in out:
                target = folder / f"{number}_{name}"
            if not target.is_file() or target.stat().st_size != member.file_size:
                # Whole or not at all: two readers can unpack the same zip.
                part, part_name = tempfile.mkstemp(dir=folder, suffix=".part")
                with archive.open(member) as src, os.fdopen(part, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.replace(part_name, target)
            # The export check asks how old the file is: as old as the download.
            os.utime(target, (stamp, stamp))
            out.append(target)
    return out, len(every) - len(members)


def read_export(
    path: Path,
    columns: dict,
    setting: str | None = None,
    unpack_to: Path | None = None,
) -> list[Export]:
    """The orders exports in one downloaded file: none when it isn't one.

    `columns` is the client's orders mapping (CSV column -> internal name) and
    `setting` its orders delimiter setting.

    Raises:
        OSError: the file can't be read just now (another program holds it);
            asking again later can work.
    """
    path = Path(path)
    kind = path.suffix.lower()
    if kind not in (".csv", ".zip"):
        return []
    try:
        modified = path.stat().st_mtime
        if kind == ".csv":
            files, left = [path], 0
        else:
            files, left = _unzip(path, unpack_to or unpack_folder())
        found = [_read_csv_export(f, columns, setting, path, modified) for f in files]
    except OSError:
        raise
    except Exception:
        # A download is anyone's file: whatever is wrong with it, it isn't an export.
        logger.exception("Could not read the downloaded file %s", path.name)
        return []
    left += sum(export is None for export in found)
    return [
        replace(export, skipped=left) for export in found if export is not None and export.orders
    ]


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
        found = cache.get(key)
        if found is None:
            try:
                found = read_export(path, columns, setting, unpack_to)
            except OSError:
                logger.warning("Could not read %s just now", path.name)
                continue  # not remembered: the next look tries again
            cache[key] = found
        if found:
            return found
    return []
