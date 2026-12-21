"""Write a non-JSON file whole or not at all (shared/atomic_write.py covers JSON)."""

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from shared.atomic_write import replace_with_retry


@contextmanager
def atomic_binary(path):
    """A binary handle on a temp file beside `path`, renamed onto it on success.

    A failed write leaves whatever was at `path` as it was. The temp name ends
    in .tmp, so the folder's *.xlsx and *.json scans never see it.
    """
    path = Path(path)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}_tmp_", suffix=".tmp")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            yield handle
        try:
            replace_with_retry(temp, path)
        except PermissionError as e:
            # Name the file someone has open, not the temp file.
            raise PermissionError(e.errno, e.strerror, str(path)) from e
    finally:
        temp.unlink(missing_ok=True)
