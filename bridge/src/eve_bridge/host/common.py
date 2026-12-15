"""What every part of the daemon uses: its log and its fire-and-forget tasks."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

log = logging.getLogger("eve_bridge.daemon")      # one name for the whole daemon, whichever part writes the line


def spawn(daemon: Any, coro: Any, name: Optional[str] = None) -> "asyncio.Task[Any]":
    """Fire-and-forget work, held in the daemon's `_background` set. The event loop keeps only a weak
    reference to a task, so one nobody holds can be collected mid-run; held here it also gets drained at
    shutdown (_drain_background) rather than cancelled. A stub daemon in a test may have no set: the task
    still runs."""
    task = asyncio.create_task(coro, name=name)
    background = getattr(daemon, "_background", None)
    if isinstance(background, set):
        background.add(task)
        task.add_done_callback(background.discard)
    return task
