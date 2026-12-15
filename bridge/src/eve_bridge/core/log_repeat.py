"""One condition, one line: for a loop that meets the same trouble again and again.

Two thirds of the daemon's first 67 MB of log (2026-10-10 to 12-15) was a handful of conditions written every few
seconds for hours: a board off the bus, a board that would not drain, a local service that was gone. ``Repeats`` logs a
condition in full the first time, then at doubling gaps with how many were held back, so a storm costs tens of lines
instead of tens of thousands. A condition that stayed away for ``forget`` seconds is new again: logged in full at once.

Not thread-safe: each loop that retries owns one.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

FIRST_GAP_SECS = 60.0
MAX_GAP_SECS = 6 * 3600.0
FORGET_SECS = 900.0
MAX_KEYS = 256


@dataclass
class _Seen:
    last: float          # the latest time it happened, logged or not
    due: float           # it is logged again from here on
    gap: float
    held: int = 0        # happened since the last line, and not logged


class Repeats:
    def __init__(self, log: logging.Logger, *, first_gap: float = FIRST_GAP_SECS, max_gap: float = MAX_GAP_SECS,
                 forget: float = FORGET_SECS, clock: Callable[[], float] = time.monotonic) -> None:
        self.log = log
        self.first_gap, self.max_gap, self.forget = first_gap, max_gap, forget
        self._clock = clock
        self._seen: dict[str, _Seen] = {}

    def hit(self, level: int, key: str, msg: str, *args: Any) -> bool:
        """The condition ``key`` happened: log ``msg % args`` when it is new or its reminder is due. → logged?"""
        now = self._clock()
        seen = self._seen.get(key)
        if seen is not None and now - seen.last <= self.forget:
            seen.last = now
            if now < seen.due:
                seen.held += 1
                return False
            held, gap = seen.held, min(seen.gap * 2, self.max_gap)
        else:
            held, gap = (seen.held if seen is not None else 0), self.first_gap
        self._seen.pop(key, None)                        # re-added last: the oldest key is the first one
        self._seen[key] = _Seen(last=now, due=now + gap, gap=gap)
        if len(self._seen) > MAX_KEYS:
            del self._seen[next(iter(self._seen))]
        if held:
            msg, args = msg + " [%d more like this since the last such line]", (*args, held)
        self.log.log(level, msg, *args)
        return True

    def clear(self) -> int:
        """It is over: every condition is new again. → how many were held back and never counted in a line. The
        caller logs the recovery."""
        held = sum(s.held for s in self._seen.values())
        self._seen.clear()
        return held
