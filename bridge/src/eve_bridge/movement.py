"""Movement: where the owner moved today, on a map in Eve Link (docs/movement.md).

A phone sheet only (``tools=False`` in app_registry.py): no model reads anything from it (eve's own pin tool is
places.py's ``place_pin``). The phone sends its track to
``POST /api/link/track`` (link_chat.py), and places.py keeps every point in its history (``Places.record_fixes``).
This module answers the sheet, ``POST /api/link/controls/movement``, from that history:

* ``{"action": "status"}``: today; ``{"action": "day", "day": "YYYY-MM-DD"}``: that local day (the places time zone).
  A missing or malformed day is today, and any other action is ``status``.
* ``{"action": "pin", "fix": <a fix, as on POST /api/link/location>, "name", "note"}``: pin the spot the phone just
  measured (``Places.save_pin``). The fix is also the phone's latest fix and a point of the history. The answer is
  today, with ``pinned`` (the pin's ``id`` and ``name``). A fix that is not one answers ``ok: false`` with the reason.
  ``{"action": "unpin", "id": N}``: remove that pin; the answer is today, with ``unpinned`` (true when there was one).
* The answer is the generic sheet's ``ok``, ``ui``, ``status`` (the distance in words), ``line`` (time moving and
  the stays) and ``controls`` (empty), plus ``movement``: the day's distance and moving time (places.path_stats), its
  points thinned to places.TRACK_POINTS, its stays, the days that have fixes and the newest fix's age
  (``Places.day_track``), and ``pins``: every pin, newest first (``Places.phone_pins``), whatever the day. An older
  phone draws the generic sheet from the first part.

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
PIN_FAILED = "The Mac could not keep the pin."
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

    def _pin(self, store: places.Places, body: Mapping[str, Any]) -> dict[str, Any]:
        """The sheet's pin: the fix the phone took for it becomes the latest fix, a point of the history and a pin.
        Raises phone_location.BadFix for a body that has no valid fix."""
        fix = phone_location.parse(body.get("fix"))
        phone_location.store(fix, phone_location.state_path(self._environ))
        store.record_fix(fix)
        name, note = body.get("name"), body.get("note")
        return store.save_pin(name if isinstance(name, str) else "", note if isinstance(note, str) else "", fix=fix)

    def _read(self, body: Mapping[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any]]:
        store = self._store()
        today = store._local(store._ts()).date()
        action = str(body.get("action") or "status")
        extra: dict[str, Any] = {}
        if action == "pin":
            saved = self._pin(store, body)
            if not saved.get("ok"):
                raise phone_location.BadFix(str(saved.get("reason") or PIN_FAILED))
            extra["pinned"] = {"id": saved["id"], "name": saved["pin"]}
        elif action == "unpin":
            extra["unpinned"] = store.remove_pin(body.get("id"))
        day = parse_day(body.get("day"), today) if action == "day" else today
        track = store.day_track(day)
        track["pins"] = store.phone_pins()
        return (action if action in ("day", "pin", "unpin") else "status"), track, extra

    async def panel(self, body: dict[str, Any]) -> dict[str, Any]:
        """The phone's sheet (POST /api/link/controls/movement): a day's distance, moving time, points and stays, and
        the pins; also the sheet's two acts, pin and unpin."""
        try:
            action, track, extra = await asyncio.to_thread(self._read, body if isinstance(body, dict) else {})
        except phone_location.BadFix as e:
            log.info("movement: a pin was refused")
            return app_registry.panel(ok=False, line=f"The pin was not kept: {e}.")
        except (sqlite3.Error, OSError) as e:
            log.warning("movement: the history could not be read (%s)", type(e).__name__)
            return app_registry.panel(ok=False, line=READ_FAILED)
        status, line = words(track)
        log.info("movement: %s, %d fixes, %d points, %d stays, %d pins", action, track["fixes"], len(track["points"]),
                 len(track["stays"]), len(track["pins"]))
        out = app_registry.panel(status=status, line=line, controls=[])
        out["line"] = line                                # always present, empty when there is nothing to say
        out["movement"] = {k: v for k, v in track.items() if k != "usable"}
        out.update(extra)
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
