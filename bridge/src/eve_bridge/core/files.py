"""Small private files, written whole: the one atomic write and the one tolerant JSON read.

A reader never sees half a file, and nobody but this user sees any of it: the new text goes to a temporary file
beside the target (``mkstemp``: a fresh random name, 0600 from its first byte, never through a link) and is renamed
over it. A write that fails leaves the old file as it was, removes the temporary one, and raises.

The folder must exist: whether it is made, and how private, is the caller's to say. A store that differs on purpose
(it fsyncs its folder and fails if it cannot, or stages the file before other moves) keeps its own code and says why.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

PRIVATE = 0o600


def write_bytes(path: Path, data: bytes, *, mode: int = PRIVATE, fsync: bool = False) -> None:
    """Replace ``path`` whole. ``mode`` is the file's mode whatever the umask; pass another only to keep the mode of
    a file that is the owner's. ``fsync``: the data is on the disk before the rename, for what a crash must not lose."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".eve-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            os.chmod(tmp, mode)
            f.write(data)
            f.flush()
            if fsync:
                os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def write_text(path: Path, text: str, *, mode: int = PRIVATE, fsync: bool = False) -> None:
    """``write_bytes``, of UTF-8 text."""
    write_bytes(path, text.encode("utf-8"), mode=mode, fsync=fsync)


def read_json(path: Path) -> Any:
    """What the file holds, or None when it is missing, unreadable or not JSON. A caller that must tell those apart
    (to keep a broken file, or to log it) reads the file itself."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_dict(path: Path) -> dict[str, Any]:
    """``read_json``, and {} for anything that is not a JSON object."""
    data = read_json(path)
    return data if isinstance(data, dict) else {}
