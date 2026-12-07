"""Movement: where the owner moved today, on a map in Eve Link (docs/movement.md).

A phone sheet only (``tools=False`` in app_registry.py): no model reads anything from it. The phone sends its track to
``POST /api/link/track`` (link_chat.py), and places.py keeps every point in its history (``Places.record_fixes``).
This module answers the sheet, ``POST /api/link/controls/movement``, from that history:

* ``{"action": "status"}``: today; ``{"action": "day", "day": "YYYY-MM-DD"}``: that local day (the places time zone).
  A missing or malformed day is today, and any other action is ``status``.
* The answer is the generic sheet's ``ok``, ``ui``, ``status`` (the distance in words), ``line`` (time moving and
  the stays) and ``controls`` (empty), plus ``movement``: the day's distance and moving time (places.path_stats), its
  points thinned to places.TRACK_POINTS, its stays, the days that have fixes and the newest fix's age
  (``Places.day_track``). An older phone draws the generic sheet from the first part.

**Privacy.** ``movement`` carries coordinates. It goes only to the paired phone, over the link's own door (the link
token, no Origin), and is never logged: a log line names the action and counts. Nothing here makes a network call.

**The switch.** ``EVE_MOVEMENT``, on unless 0/false/no/off. ``make`` is also None while the phone's location
(``EVE_PHONE_LOCATION``) or places (``EVE_PLACES``) is off: then the phone shows no Movement row.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
from datetime import date, datetime
from typing import Any, Callable, Mapping, Optional

from . import app_registry, phone_location, places

log = logging.getLogger(__name__)

SWITCH = "EVE_MOVEMENT"
NO_MOVEMENT = "No movement recorded"
READ_FAILED = "The Mac could not read the movement history."
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def enabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    """EVE_MOVEMENT: on unless 0, false, no or off."""
    env = os.environ if environ is None else environ
    return (env.get(SWITCH) or "").strip().lower() not in ("0", "false", "no", "off")


def parse_day(raw: Any, today: date) -> date:
    """A ``YYYY-MM-DD`` local day; anything else is ``today``."""
    if isinstance(raw, str) and _DAY.match(raw.strip()):
        try:
            return date.fromisoformat(raw.strip())
        except ValueError:
            pass
    return today


def words(track: Mapping[str, Any]) -> tuple[str, str]:
    """The sheet's ``status`` and ``line`` for a day: 'about 3.2 km', 'Moving 41 min · 3 places'."""
    status = places.distance_words(track["distance_m"]) if track["usable"] and track["distance_m"] > 0 \
        else NO_MOVEMENT
    parts = []
    if track["moving_s"] > 0:
        parts.append(f"Moving {places.duration(track['moving_s'])}")
    n = len(track["stays"])
    if n:
        parts.append(f"{n} place" if n == 1 else f"{n} places")
    return status, " · ".join(parts)


class Movement:
    """The Movement sheet's ``panel(body)``. Every call reads the places history in a worker thread; nothing is kept
    in memory. ``now`` is lent for tests."""

    def __init__(self, environ: Optional[Mapping[str, str]] = None,
                 now: Optional[Callable[[], datetime]] = None) -> None:
        self._environ = environ
        self._now = now

    def _store(self) -> places.Places:
        if self._now is not None:
            return places.Places(environ=self._environ, now=self._now)
        return places.Places(environ=self._environ)

    def _read(self, body: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
        store = self._store()
        today = store._local(store._ts()).date()
        action = str(body.get("action") or "status")
        day = parse_day(body.get("day"), today) if action == "day" else today
        return ("day" if action == "day" else "status"), store.day_track(day)

    async def panel(self, body: dict[str, Any]) -> dict[str, Any]:
        """The phone's sheet (POST /api/link/controls/movement): a day's distance, moving time, points and stays."""
        try:
            action, track = await asyncio.to_thread(self._read, body if isinstance(body, dict) else {})
        except (sqlite3.Error, OSError) as e:
            log.warning("movement: the history could not be read (%s)", type(e).__name__)
            return app_registry.panel(ok=False, line=READ_FAILED)
        status, line = words(track)
        log.info("movement: %s, %d fixes, %d points, %d stays", action, track["fixes"], len(track["points"]),
                 len(track["stays"]))
        out = app_registry.panel(status=status, line=line, controls=[])
        out["line"] = line                                # always present, empty when there is nothing to say
        out["movement"] = {k: v for k, v in track.items() if k != "usable"}
        return out

    async def close(self) -> None:
        """The daemon stops: nothing is held."""


def make(environ: Optional[Mapping[str, str]] = None) -> Optional[Movement]:
    """The app, or None when EVE_MOVEMENT, the phone's location or places is off (then the phone shows no row). Makes
    no network call and touches no file."""
    if not enabled(environ):
        log.info("movement: off (EVE_MOVEMENT)")
        return None
    if not phone_location.enabled(environ) or not places.enabled(environ):
        log.info("movement: off (the phone's location or places is off)")
        return None
    return Movement(environ)
