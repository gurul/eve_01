"""The gate every request of the watcher goes through (watch.py): a global token bucket, a gap between two requests
to one host, a host's backoff after it said slow down, and the day's count of model calls.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Callable, Optional

# The limiter's defaults (EVE_WATCH_RATE, _BURST, _HOST_GAP, _MODEL_CALLS).
DEFAULT_RATE_PER_MIN = 12.0          # requests leaving the Mac, over all hosts
DEFAULT_BURST = 4                    # how many may go back to back after a quiet spell
DEFAULT_HOST_GAP_SECS = 20.0         # between two requests to one host
BACKOFF_BASE_SECS = 60.0             # a host's first backoff after a 429/503 with no Retry-After
BACKOFF_MAX_SECS = 3600.0
DEFAULT_MODEL_CALLS_PER_DAY = 48     # page fallbacks and searches together


class RateLimiter:
    """One gate for every request the watcher sends. Pure: the clock is lent, nothing sleeps here.

    ``ready_in(host)`` says how long until a request to ``host`` may go (0: now) without spending anything;
    ``take(host)`` spends it. The wait is the longest of three: the global bucket's next token, the host's gap
    since its last request, and the host's backoff. ``penalize`` starts or doubles a host's backoff (at least
    the server's Retry-After, never past ``backoff_max``); ``clear`` ends it on the next success.

    Model calls are counted per local day, apart from requests: ``model_ok`` / ``model_used``.
    """

    def __init__(self, *, rate_per_min: float = DEFAULT_RATE_PER_MIN, burst: int = DEFAULT_BURST,
                 host_gap_secs: float = DEFAULT_HOST_GAP_SECS, backoff_base: float = BACKOFF_BASE_SECS,
                 backoff_max: float = BACKOFF_MAX_SECS, model_calls_per_day: int = DEFAULT_MODEL_CALLS_PER_DAY,
                 clock: Callable[[], float] = time.time,
                 day: Callable[[float], str] = lambda t: datetime.fromtimestamp(t).strftime("%Y-%m-%d")) -> None:
        self.rate = max(1e-6, rate_per_min) / 60.0           # tokens per second
        self.burst = max(1, int(burst))
        self.host_gap = max(0.0, host_gap_secs)
        self.backoff_base, self.backoff_max = backoff_base, backoff_max
        self.model_cap = max(0, int(model_calls_per_day))
        self._clock, self._day = clock, day
        self._tokens = float(self.burst)
        self._refilled = clock()
        self._last: dict[str, float] = {}                    # host -> when its last request went
        self._until: dict[str, float] = {}                   # host -> backed off until
        self._strikes: dict[str, int] = {}                   # host -> 429/503s in a row
        self._model_day = ""
        self._model_n = 0
        self._model_seen: dict[str, int] = {}                # day -> model calls, for the days left behind

    def _refill(self) -> None:
        now = self._clock()
        self._tokens = min(float(self.burst), self._tokens + max(0.0, now - self._refilled) * self.rate)
        # A clock that steps back must not be refilled twice over the same stretch (PyrateLimiter's GCRA keeps
        # max(state, now) for the same reason): the refill mark only ever moves forward.
        self._refilled = max(self._refilled, now)

    def ready_in(self, host: str) -> float:
        self._refill()
        now = self._clock()
        bucket = 0.0 if self._tokens >= 1.0 else (1.0 - self._tokens) / self.rate
        gap = max(0.0, self._last.get(host, float("-inf")) + self.host_gap - now)
        backoff = max(0.0, self._until.get(host, 0.0) - now)
        return max(bucket, gap, backoff)

    def take(self, host: str) -> None:
        self._refill()
        self._tokens -= 1.0                                  # may go below 0 when forced: the debt is repaid first
        self._last[host] = self._clock()

    def penalize(self, host: str, retry_after: Optional[float] = None) -> float:
        """The host said slow down (429, 503): back off, and return for how long."""
        strikes = self._strikes.get(host, 0) + 1
        self._strikes[host] = strikes
        secs = min(self.backoff_max, self.backoff_base * 2 ** min(strikes - 1, 30))   # 2**1024 overflowed a float
        if retry_after is not None and retry_after > 0:
            secs = max(secs, min(self.backoff_max, float(retry_after)))
        # A later refusal never shortens a hold still in force: the server's earlier Retry-After stands.
        self._until[host] = max(self._until.get(host, 0.0), self._clock() + secs)
        return secs

    def clear(self, host: str) -> None:
        self._strikes.pop(host, None)
        self._until.pop(host, None)

    def backed_off(self, host: str) -> float:
        return max(0.0, self._until.get(host, 0.0) - self._clock())

    def _roll_day(self) -> None:
        today = self._day(self._clock())
        if today != self._model_day:
            # A day left is remembered: a clock or time zone that steps back onto it finds its calls spent.
            self._model_seen[self._model_day] = self._model_n
            self._model_day, self._model_n = today, self._model_seen.pop(today, 0)

    def model_ok(self) -> bool:
        self._roll_day()
        return self._model_n < self.model_cap

    def model_used(self) -> None:
        self._roll_day()
        self._model_n += 1

    @property
    def model_calls_today(self) -> int:
        self._roll_day()
        return self._model_n
