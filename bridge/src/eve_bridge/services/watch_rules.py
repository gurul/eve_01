"""One watch and when it fires: the stored row (``Watch``), the edge-triggered conditions (``evaluate``) and a watch in
words. Pure: the clock and the reading are given. The loop, the store and the chat tools are watch.py.
"""

from __future__ import annotations

import dataclasses
import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from .page_readings import Reading, money, plain_note

KINDS = ("quote", "page", "search", "ticketmaster")
CONDITIONS = ("below", "above", "drop_pct", "rise_pct", "change", "available", "appears")
PRICE_CONDITIONS = ("below", "above", "drop_pct", "rise_pct")
# How often a watch may be checked, at least, and by default. A quote is one small JSON read; a page is a whole
# page from someone's shop; a search costs money.
# Ticketmaster's Discovery API allows 5000 calls a day at 5 a second (developer.ticketmaster.com, 2026-09-25).
FLOOR_SECS = {"quote": 60, "page": 300, "search": 3600, "ticketmaster": 300,
              "browser": 900,                     # a page that needs headless Chromium: a render is seconds of CPU
              "hosted": 3600}                      # a hosted read through TinyFish: free, but someone else's service
DEFAULT_EVERY_SECS = {"quote": 900, "page": 1800, "search": 6 * 3600, "ticketmaster": 1800}
MAX_EVERY_SECS = 7 * 24 * 3600
MAX_PERIOD_HOURS = 24 * 366          # a watch window or a pause, at most a year
MAX_ERROR_STRETCH = 8                # a failing watch is checked at most this many times its interval apart


# ---- a watch and its conditions ---------------------------------------------------------------

@dataclass
class Watch:
    id: str
    kind: str
    target: str
    label: str
    condition: str
    value: Optional[float] = None       # the price mark, or the percentage
    text: str = ""                      # the phrase, for "appears"
    city: str = ""                      # ticketmaster: the city filter
    every_secs: int = 0
    created: float = 0.0
    next_at: float = 0.0
    checks: int = 0
    last_checked: float = 0.0
    last_value: Optional[float] = None
    last_available: Optional[bool] = None
    last_hit: Optional[bool] = None
    currency: str = ""
    baseline: Optional[float] = None
    armed: bool = True
    fired: int = 0
    last_fired: float = 0.0
    errors: int = 0
    told_error: bool = False
    last_error: str = ""
    pending: str = ""                    # an alert whose send failed, sent again at the next tick
    paused: bool = False                 # not checked while paused (its state is kept)
    paused_until: float = 0.0            # a pause that ends by itself at this time; 0: until resumed
    ends_at: float = 0.0                 # the watch is removed at this time, and the owner told; 0: no end
    last_note: str = ""
    last_url: str = ""
    via: str = ""                        # "tls" (read as Chrome would), "browser" (rendered, then seen) or "search"
    #                                      when a page refuses a plain read
    ref: str = ""                        # ticketmaster: the attraction id the keyword resolved to
    ref_at: float = 0.0                  # when it was looked up
    digest: str = ""                     # the page text the last model reading was made from (a hash)
    cached: dict[str, Any] = dataclasses.field(default_factory=dict)   # that model reading, reused while the text is the same

    def to_json(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_json(cls, raw: Any) -> Optional["Watch"]:
        """A stored watch, defensively: an unknown key is dropped, a field of the wrong type goes back to its
        default, a number that is not finite (or past a bound) is none, an id is a lowercase wN. A hand-edited
        file with a 400-digit number or a NaN used to raise out of the loader and stop the daemon's start
        (re-verification, 2026-09-25)."""
        if not isinstance(raw, dict):
            return None
        kind, cond, wid, target = raw.get("kind"), raw.get("condition"), raw.get("id"), raw.get("target")
        if kind not in KINDS or cond not in CONDITIONS or not isinstance(target, str) or not target.strip():
            return None
        if not isinstance(wid, str) or not re.fullmatch(r"[wW]\d{1,9}", wid.strip()):
            return None
        w = cls(id=wid.strip().lower(), kind=kind, target=target, label="", condition=cond)
        for f in dataclasses.fields(cls):
            if f.name in ("id", "kind", "target", "condition") or f.name not in raw:
                continue
            v, cur = raw[f.name], getattr(w, f.name)
            if isinstance(cur, bool) or f.name in _OPTIONAL_BOOLS:
                ok = isinstance(v, bool) or (v is None and f.name in _OPTIONAL_BOOLS)
            elif isinstance(cur, int) or isinstance(cur, float) or f.name in _OPTIONAL_FLOATS:
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    try:
                        v = float(v)
                    except OverflowError:
                        v = math.inf
                    ok = math.isfinite(v) and abs(v) < 1e15
                    if ok and isinstance(cur, int) and f.name not in _OPTIONAL_FLOATS:
                        v = int(v)
                else:
                    ok = v is None and f.name in _OPTIONAL_FLOATS
            elif isinstance(cur, str):
                ok = isinstance(v, str)
                v = v[:4000] if ok else v
            elif isinstance(cur, dict):
                ok = isinstance(v, dict)
            else:
                ok = False
            if ok:
                setattr(w, f.name, v)
        w.label = " ".join(w.label.split())[:80] or w.target[:80]
        w.errors, w.checks, w.fired = (max(0, min(x, 10**6)) for x in (w.errors, w.checks, w.fired))
        if w.via not in ("", "tls", "browser", "hosted", "search"):
            w.via = ""
        floor = FLOOR_SECS[w.via] if w.via in ("browser", "hosted") else FLOOR_SECS[w.kind]
        w.every_secs = max(floor, min(MAX_EVERY_SECS, w.every_secs or DEFAULT_EVERY_SECS[w.kind]))
        return w


_OPTIONAL_FLOATS = ("value", "last_value", "baseline")
_OPTIONAL_BOOLS = ("last_available", "last_hit")


def describe(w: Watch) -> str:
    """The condition in words: "below $300", "a 10% drop", "on sale"."""
    c, cur = w.condition, w.currency
    if c in ("below", "above"):
        return f"at or {c} {money(w.value, cur)}"
    if c in ("drop_pct", "rise_pct"):
        return f"a {w.value or 0:g}% {'drop' if c == 'drop_pct' else 'rise'}"   # a percentage, never tiny
    if c == "appears":
        return f"\"{w.text}\" on the page"
    return {"change": "any price change", "available": "in stock or on sale"}.get(c, c)


def evaluate(w: Watch, r: Reading, *, shown: bool = True) -> Optional[str]:
    """Fold one reading into the watch's state; the alert to text, or None. Edge-triggered: a condition that
    holds fires once and re-arms only once it has stopped holding. A first reading shown in the add reply never
    fires; it only sets the baseline and the arming (a price already under the mark waits for it to go back over
    first). A first reading the owner never saw (the add's own check failed or was queued) fires when it holds."""
    first = w.checks == 0
    quiet = first and shown      # the owner saw this first reading in the add reply; one they never saw can fire
    prev_value, prev_avail = w.last_value, w.last_available
    w.checks += 1
    if r.currency and w.currency and r.currency != w.currency and r.value is not None:
        # A reading in another currency is no price (check() counts it as a failed read before it gets here)
        r = dataclasses.replace(r, value=None)
    elif r.currency and r.value is not None:
        w.currency = r.currency                      # only a priced reading sets it: a bare currency locked it in
    if r.url:
        w.last_url = r.url
    if r.note:
        w.last_note = r.note
    if r.value is not None:
        w.last_value = r.value
    if r.available is not None:
        w.last_available = r.available
    if r.hit is not None:
        w.last_hit = r.hit
    cur = w.currency
    alert: Optional[str] = None
    c = w.condition

    if c in ("below", "above") and r.value is not None and w.value is not None:
        holds = r.value <= w.value if c == "below" else r.value >= w.value
        if quiet:
            w.armed = not holds
        elif holds and w.armed:
            w.armed = False
            word = "dropped to" if c == "below" else "rose to"
            alert = f"{w.label} {word} {money(r.value, cur)}" + (
                f" (was {money(prev_value, cur)})" if prev_value is not None else "") + f", past your {money(w.value, cur)} mark."
        elif not holds:
            w.armed = True
    elif c in ("drop_pct", "rise_pct") and r.value is not None and w.value:
        if w.baseline is None or first or w.baseline <= 0:
            w.baseline = r.value                        # a baseline of 0 is no baseline: nothing moves by a % from it
        else:
            base = w.baseline
            moved = (base - r.value) / base * 100 if c == "drop_pct" else (r.value - base) / base * 100
            if moved >= w.value - 1e-9:                  # an exact move (3.00 -> 2.70 is 9.999...% in floats) counts
                word = "down" if c == "drop_pct" else "up"
                alert = f"{w.label} is {word} {moved:.1f}% to {money(r.value, cur)} (from {money(base, cur)})."
                w.baseline = r.value
    elif c == "change":
        if not first:
            if r.value is not None and prev_value is not None and abs(r.value - prev_value) > 1e-9:
                word = "down" if r.value < prev_value else "up"
                alert = f"{w.label} changed: {money(r.value, cur)}, {word} from {money(prev_value, cur)}."
                if r.available is not None and prev_avail is not None and r.available != prev_avail:
                    alert += f" It is {'available now' if r.available else 'no longer available'}."
            elif r.available is not None and prev_avail is not None and r.available != prev_avail:
                alert = f"{w.label} is {'available now' if r.available else 'no longer available'}."
    elif c == "available" and r.available is not None:
        if quiet:
            w.armed = not r.available
        elif r.available and w.armed:
            w.armed = False
            price = f" From {money(r.value, cur)}." if r.value is not None else ""
            alert = f"{w.label} is available now.{price}"
        elif not r.available:
            w.armed = True
    elif c == "appears" and r.hit is not None:
        if quiet:
            w.armed = not r.hit
        elif r.hit and w.armed:
            w.armed = False
            alert = f"\"{w.text}\" is now on the page for {w.label}."
        elif not r.hit:
            w.armed = True
    if alert:
        link = w.target if w.kind == "page" else w.last_url
        if r.note and (w.kind in ("search", "ticketmaster") or w.via == "search"):
            alert += f" {plain_note(r.note)}"
        if link:
            alert += f"\n{link}"
        w.fired += 1
    return alert


def now_line(w: Watch) -> str:
    """The latest reading in words, for the chat and /watches."""
    bits = []
    if w.last_value is not None:
        bits.append(money(w.last_value, w.currency) + (f" ({w.last_note})" if w.kind == "quote" and w.last_note
                                                        else ""))
    if w.last_available is not None:
        bits.append("available" if w.last_available else "not available")
    if w.condition == "appears" and w.last_hit is not None:
        bits.append("phrase present" if w.last_hit else "phrase not there")
    return ", ".join(bits) or "no reading yet"


def _takes_about(fn: Any) -> bool:
    import inspect

    try:
        return "about" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def _alert_about(w: "Watch") -> str:
    """What the chat's history keeps of an alert: built by code from the watch, no word from the web."""
    return f"(I texted a watch alert: {w.id}, {w.label}, {describe(w)}.)"


def _hours(raw: Any) -> tuple[Optional[float], str]:
    """A period in hours from a tool call: a positive number up to MAX_PERIOD_HOURS, or None for none."""
    if raw is None:
        return None, ""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw) or raw <= 0:
        return None, "the period must be a positive number of hours"
    if raw > MAX_PERIOD_HOURS:
        return None, "a period of at most a year"
    return float(raw), ""


def _when(t: float) -> str:
    """A local time for the owner: "Fri Sep 26, 3:00 PM"."""
    try:
        return datetime.fromtimestamp(t).astimezone().strftime("%a %b %d, %I:%M %p").replace(" 0", " ")
    except (ValueError, OverflowError, OSError):
        return "later"


def _stretch(errors: int) -> float:
    """How far a failing watch's interval is stretched: 1, 2, 4 … up to MAX_ERROR_STRETCH. The exponent is capped:
    2.0 ** 1024 overflowed a float at the 1025th failure in a row and stopped the tick (re-verification, 2026-09-25)."""
    return min(float(MAX_ERROR_STRETCH), 2.0 ** min(max(errors - 1, 0), 16))


def _every_words(secs: int) -> str:
    if secs < 3600:
        return f"{round(secs / 60)} min"
    if secs < 86400:
        h = secs / 3600
        return f"{h:g} h" if h == int(h) else f"{h:.1f} h"
    return f"{secs / 86400:g} d"
