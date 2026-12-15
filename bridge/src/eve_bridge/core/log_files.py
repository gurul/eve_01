"""A size bound for the two files the daemon appends to forever: its log and the tool-call audit.

Each keeps one older file beside it (``<name>.1``), so the two together hold at most twice ``MAX_BYTES``.

The log is special: launchd opens it (append mode) and hands it to the daemon as stdout and stderr, and the daemon is
the only one writing. So the daemon turns it over itself: rename the file, open a new one at the same path, and put
that on the same file descriptors. Nothing is copied and no line is lost; a child that inherited the old descriptor
keeps writing to ``.1``, and the next start gets the new file from launchd. Where stderr is a terminal, a pipe or
systemd's journal, nothing happens.
"""

from __future__ import annotations

import logging
import os
import stat
import sys
from pathlib import Path
from typing import Any, Optional, Union

MAX_BYTES = 20 * 1024 * 1024
CHECK_EVERY = 200                        # log lines between two looks at the size


def older(path: Union[str, Path]) -> Path:
    """Where the file before ``path`` is kept."""
    path = Path(path)
    return path.with_name(path.name + ".1")


def turn_over(path: Path, max_bytes: int = MAX_BYTES) -> bool:
    """Rename ``path`` to its ``.1`` (replacing the one there) once it is past ``max_bytes``. For a file that is
    opened for each write. → turned over? Raises OSError."""
    try:
        if path.stat().st_size < max_bytes:
            return False
    except FileNotFoundError:
        return False
    os.replace(path, older(path))
    return True


def turn_over_fds(path: Path, fds: tuple[int, ...] = (1, 2), max_bytes: int = MAX_BYTES) -> bool:
    """The same for a file that is open as ``fds``: those that are ``path`` go on in a new file there. A descriptor
    that is anything else is left alone, and so is everything when none of them is ``path``. → turned over?"""
    try:
        here = os.stat(path)
    except OSError:
        return False
    if not stat.S_ISREG(here.st_mode) or here.st_size < max_bytes:
        return False
    ours = []
    for fd in fds:
        try:
            if os.path.samestat(os.fstat(fd), here):
                ours.append(fd)
        except OSError:
            continue
    if not ours:
        return False
    os.replace(path, older(path))
    try:
        new = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, stat.S_IMODE(here.st_mode))
    except OSError:
        os.replace(older(path), path)    # no new file: go on in the old one, under its own name
        raise
    try:
        for fd in ours:
            os.dup2(new, fd)             # atomic: a write is in the old file or in the new one; inheritable, as before
    finally:
        os.close(new)
    return True


class BoundedStreamHandler(logging.StreamHandler):
    """``logging.StreamHandler`` on stderr that keeps the file behind it, ``path``, under ``max_bytes``. The check runs
    inside the handler's own lock, on the first line and every ``CHECK_EVERY`` after it."""

    def __init__(self, path: Path, stream: Any = None, *, max_bytes: int = MAX_BYTES) -> None:
        super().__init__(stream if stream is not None else sys.stderr)
        self.path, self.max_bytes = Path(path), max_bytes
        self._left = 0
        self._failed: Optional[str] = None

    def emit(self, record: logging.LogRecord) -> None:
        if self._left <= 0:
            self._left = CHECK_EVERY
            self._check()
        self._left -= 1
        super().emit(record)

    def _check(self) -> None:
        try:
            self.flush()
            turned = turn_over_fds(self.path, max_bytes=self.max_bytes)
        except OSError as e:
            if self._failed is None:     # once: a folder that cannot be written must not fill the log it bounds
                self._failed = type(e).__name__
                self._note(logging.WARNING, f"log: could not start a new file ({self._failed}); it goes on growing")
            return
        if turned:
            self._failed = None
            self._note(logging.INFO, f"log: a new file; the one before it is {older(self.path).name}")

    def _note(self, level: int, text: str) -> None:
        super().emit(logging.LogRecord(__name__, level, __file__, 0, text, None, None))
