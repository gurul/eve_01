"""movement.py: the Movement app's sheet (docs/movement.md), from the places history with a lent clock and synthetic
tracks (no network, no real file)."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

import pytest

from eve_bridge.apps import app_registry, movement, phone_location, places
from eve_bridge.link import link_cards, link_chat

PT = ZoneInfo("America/Los_Angeles")
# made-up points in Chicago, none of them anyone's
HOME = (41.8800, -87.6300)
WORK = (41.8890, -87.6350)
GYM = (41.8700, -87.6400)
NOW = datetime(2026, 10, 22, 12, 0, tzinfo=PT)       # a Thursday noon
TODAY = NOW.date()
M_PER_DEG = 2 * math.pi * 6_371_008.8 / 360           # places.distance_m's earth, along a meridian
KEYS = {"ok", "ui", "status", "line", "controls", "movement"}
TRACK_KEYS = {"day", "today", "days", "distance_m", "moving_s", "fixes", "points", "stays", "last_fix_age_s",
              "pins"}


def t(d: date, hh: int, mm: int = 0, ss: float = 0) -> datetime:
    return (datetime(d.year, d.month, d.day, hh, mm, tzinfo=PT) + timedelta(seconds=ss)).astimezone(timezone.utc)


def env(tmp_path: Path, **over: str) -> dict[str, str]:
    out = {"EVE_TIMEZONE": "America/Los_Angeles", "EVE_PLACES_FILE": str(tmp_path / "places.db"),
           "EVE_PHONE_LOCATION_FILE": str(tmp_path / "phone.json")}
    out.update(over)
    return out


def clock() -> datetime:
    return NOW.astimezone(timezone.utc)


def store(tmp_path: Path) -> places.Places:
    return places.Places(environ=env(tmp_path), now=clock)


def sheet(tmp_path: Path, body: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    out = asyncio.run(movement.Movement(env(tmp_path), now=clock).panel(body or {"action": "status"}))
    assert app_registry.check_panel(out) == []
    assert set(out) - {"pinned", "unpinned"} == KEYS and set(out["movement"]) == TRACK_KEYS
    return out


def pin_body(where: tuple[float, float] = GYM, name: str = "the overlook", **over: Any) -> dict[str, Any]:
    """The sheet's pin as the phone sends it: one sharp fix, taken now, and the name the owner typed."""
    fix = {"lat": where[0], "lon": where[1], "accuracy_m": 6.0, "at": datetime.now(timezone.utc).isoformat(),
           "place": "5 Lake St", "speed_mps": None}
    return {"action": "pin", "fix": {**fix, **over}, "name": name, "note": ""}


def offset(origin: tuple[float, float], north_m: float, east_m: float) -> tuple[float, float]:
    return (origin[0] + north_m / M_PER_DEG,
            origin[1] + east_m / (M_PER_DEG * math.cos(math.radians(origin[0]))))


def fix(where: tuple[float, float], at: datetime, acc: float = 5.0) -> phone_location.Fix:
    return phone_location.Fix(where[0], where[1], acc, at)


def square_walk(start: datetime, side_m: float = 400.0, step_m: float = 10.0,
                step_s: float = 7.0) -> list[phone_location.Fix]:
    """A walk around a square from HOME, one fix every 10 m and 7 s (1.4 m/s), accuracy 5 m: what a track sends."""
    n = int(side_m / step_m)
    legs = [(1, 0), (0, 1), (-1, 0), (0, -1)]
    north = east = 0.0
    out = [fix(HOME, start)]
    for dn, de in legs:
        for _ in range(n):
            north, east = north + dn * step_m, east + de * step_m
            out.append(fix(offset(HOME, north, east), start + timedelta(seconds=len(out) * step_s)))
    return out


def true_length(fixes: list[phone_location.Fix]) -> float:
    return sum(places.distance_m(a.lat, a.lon, b.lat, b.lon) for a, b in zip(fixes, fixes[1:], strict=False))


def in_batches(s: places.Places, fixes: list[phone_location.Fix], size: int = 200) -> int:
    return sum(s.record_fixes(fixes[i:i + size])["kept"] for i in range(0, len(fixes), size))


# ---- the distance ------------------------------------------------------------------------------------------------

def test_a_dense_walk_adds_up_to_its_real_length(tmp_path: Path) -> None:
    walk = square_walk(t(TODAY, 9))
    assert in_batches(store(tmp_path), walk) == len(walk) == 161
    length = true_length(walk)                                       # 1600 m
    out = sheet(tmp_path)
    track = out["movement"]
    assert abs(track["distance_m"] - length) <= 0.05 * length, (track["distance_m"], length)
    walked_s = (walk[-1].at - walk[0].at).total_seconds()            # 1120 s
    assert abs(track["moving_s"] - walked_s) <= 0.05 * walked_s, (track["moving_s"], walked_s)
    assert isinstance(track["distance_m"], int) and isinstance(track["moving_s"], int)
    assert out["status"] == places.distance_words(track["distance_m"]) == "about 1.6 km"
    assert out["line"] == "Moving 19 min"
    assert track["fixes"] == len(walk) == len(track["points"])
    # the digest says the same distance (it read about zero for 10 m hops before the anchor rule)
    assert store(tmp_path).digest(TODAY)["moved"] == "about 1.6 km"


def test_a_sparse_day_counts_each_move_but_not_the_waits_as_moving(tmp_path: Path) -> None:
    # significant-change fixes: 600 m apart, 15 minutes apart, accuracy 65 m; one cell-tower guess in between
    hops = [fix(offset(HOME, 600.0 * i, 0.0), t(TODAY, 8, 0, 900 * i), 65.0) for i in range(6)]
    vague = fix(offset(HOME, 5000.0, 0.0), t(TODAY, 8, 20), 1500.0)
    store(tmp_path).record_fixes(hops + [vague])
    track = sheet(tmp_path)["movement"]
    assert abs(track["distance_m"] - 3000) <= 3                      # five hops of 600 m; the vague fix adds nothing
    assert track["moving_s"] == 0                                    # each hop took 15 minutes: not counted as moving
    assert track["fixes"] == 7 and len(track["points"]) == 6         # the vague fix is not drawn


def test_a_still_phone_with_jitter_under_its_accuracy_moved_nowhere(tmp_path: Path) -> None:
    rnd = random.Random(7)
    fixes = []
    for i in range(240):                                             # two hours, every 30 s, within 10 m of HOME
        r, a = 10.0 * math.sqrt(rnd.random()), rnd.uniform(0, 2 * math.pi)
        fixes.append(fix(offset(HOME, r * math.cos(a), r * math.sin(a)), t(TODAY, 9, 0, 30 * i), 10.0))
    store(tmp_path).record_fixes(fixes)
    out = sheet(tmp_path)
    assert out["movement"]["distance_m"] == 0 and out["movement"]["moving_s"] == 0
    assert out["status"] == movement.NO_MOVEMENT and out["movement"]["fixes"] == 240
    assert "moved" not in store(tmp_path).digest(TODAY)


# ---- the days, the points, the empty day -------------------------------------------------------------------------

def test_an_empty_history_answers_empty_and_creates_no_file(tmp_path: Path) -> None:
    out = sheet(tmp_path)
    assert out["ok"] is True and out["ui"] == 1 and out["controls"] == []
    assert out["status"] == movement.NO_MOVEMENT and out["line"] == ""
    assert out["movement"] == {"day": "2026-10-22", "today": "2026-10-22", "days": [], "distance_m": 0,
                               "moving_s": 0, "fixes": 0, "points": [], "stays": [], "last_fix_age_s": None,
                               "pins": []}
    assert not (tmp_path / "places.db").exists()


def test_days_are_local_newest_first_and_at_most_31_and_an_empty_day_is_empty(tmp_path: Path) -> None:
    s = store(tmp_path)
    for back in range(35):
        d = TODAY - timedelta(days=back)
        if back == 2:
            continue                                                 # no fix on this day
        hh, mm = (23, 30) if back == 3 else (10, 0)                  # 23:30 local is the next day in UTC
        s.record_fix(fix(HOME, t(d, hh, mm)))
    track = sheet(tmp_path)["movement"]
    want = [d.isoformat() for d in (TODAY - timedelta(days=b) for b in range(35)) if d != TODAY - timedelta(days=2)]
    assert track["days"] == want[:31]
    assert track["last_fix_age_s"] == 7200                           # today's 10:00 fix, at noon
    empty = sheet(tmp_path, {"action": "day", "day": (TODAY - timedelta(days=2)).isoformat()})
    assert empty["ok"] is True and empty["movement"]["day"] == "2026-10-20"
    assert empty["movement"]["points"] == [] and empty["movement"]["stays"] == [] and empty["movement"]["fixes"] == 0
    assert empty["status"] == movement.NO_MOVEMENT and empty["line"] == ""
    assert empty["movement"]["days"] == want[:31] and empty["movement"]["last_fix_age_s"] == 7200


@pytest.mark.parametrize("raw", [None, "", "yesterday", "2026-13-45", "2026-02-30", 20261021, "2026-10-21x"])
def test_a_missing_or_malformed_day_is_today(tmp_path: Path, raw: Any) -> None:
    body = {"action": "day"} if raw is None else {"action": "day", "day": raw}
    assert sheet(tmp_path, body)["movement"]["day"] == "2026-10-22"


def test_a_day_is_that_day_and_another_action_is_status(tmp_path: Path) -> None:
    s = store(tmp_path)
    s.record_fix(fix(HOME, t(TODAY - timedelta(days=1), 9)))
    yesterday = sheet(tmp_path, {"action": "day", "day": "2026-10-21"})["movement"]
    assert yesterday["day"] == "2026-10-21" and yesterday["today"] == "2026-10-22" and yesterday["fixes"] == 1
    assert sheet(tmp_path, {"action": "zoom", "day": "2026-10-21"})["movement"]["day"] == "2026-10-22"
    assert sheet(tmp_path, {})["movement"]["day"] == "2026-10-22"


def test_points_are_capped_with_the_first_and_last_kept_and_vague_ones_dropped(tmp_path: Path) -> None:
    fixes = [fix(offset(HOME, 3.0 * i, 0.0), t(TODAY, 6, 0, 5 * i), 8.4) for i in range(4000)]
    fixes[2000] = fix(offset(HOME, 6000.0, 0.0), fixes[2000].at, 500.0)      # vague: never drawn
    store(tmp_path).record_fixes(fixes)
    track = sheet(tmp_path)["movement"]
    assert track["fixes"] == 4000 and len(track["points"]) == movement.places.TRACK_POINTS == 1500
    first, last = fixes[0], fixes[-1]
    assert track["points"][0] == [round(first.lat, 5), round(first.lon, 5), int(first.at.timestamp()), 8]
    assert track["points"][-1] == [round(last.lat, 5), round(last.lon, 5), int(last.at.timestamp()), 8]
    times = [p[2] for p in track["points"]]
    assert times == sorted(times) and len(set(times)) == 1500
    assert all(p[3] <= places.PATH_MAX_ACC_M for p in track["points"])
    assert all(isinstance(p[2], int) and isinstance(p[3], int) for p in track["points"])


def test_a_day_of_vague_fixes_draws_them_but_moved_nowhere(tmp_path: Path) -> None:
    store(tmp_path).record_fixes([fix(offset(HOME, 2000.0 * i, 0.0), t(TODAY, 9, i), 1500.0) for i in range(3)])
    out = sheet(tmp_path)
    assert len(out["movement"]["points"]) == 3 and out["movement"]["distance_m"] == 0
    assert out["status"] == movement.NO_MOVEMENT


# ---- stays -------------------------------------------------------------------------------------------------------

def visit(s: places.Places, where: tuple[float, float], a: datetime, b: Optional[datetime], *,
          poi: Optional[str] = None) -> None:
    s.record_visit(places.Visit(where[0], where[1], 20.0, a, None, None, poi, None))
    if b is not None:
        s.record_visit(places.Visit(where[0], where[1], 20.0, a, b, None, poi, None))


def test_stays_are_the_visits_clipped_to_the_day_in_order(tmp_path: Path) -> None:
    s = store(tmp_path)
    yesterday = TODAY - timedelta(days=1)
    visit(s, HOME, t(yesterday, 20), t(TODAY, 8, 30))
    visit(s, GYM, t(TODAY, 9), t(TODAY, 10), poi="Equinox")
    visit(s, WORK, t(TODAY, 10, 30), None)                                    # still there
    with s._db() as con:
        con.execute("update places set label = 'home' where abs(lat - ?) < 0.001", (HOME[0],))
    s.record_fix(fix(WORK, t(TODAY, 11)))
    out = sheet(tmp_path)
    stays = out["movement"]["stays"]
    ts = lambda d: int(d.timestamp())                                          # noqa: E731
    assert stays == [
        {"name": "Home", "lat": round(HOME[0], 5), "lon": round(HOME[1], 5), "from": ts(t(TODAY, 0)),
         "to": ts(t(TODAY, 8, 30)), "label": "home"},
        {"name": "Equinox", "lat": round(GYM[0], 5), "lon": round(GYM[1], 5), "from": ts(t(TODAY, 9)),
         "to": ts(t(TODAY, 10)), "label": None},
        {"name": "an unnamed place", "lat": round(WORK[0], 5), "lon": round(WORK[1], 5), "from": ts(t(TODAY, 10, 30)),
         "to": None, "label": None}]
    assert out["line"] == "3 places"
    back = sheet(tmp_path, {"action": "day", "day": yesterday.isoformat()})["movement"]["stays"]
    assert back == [{"name": "Home", "lat": round(HOME[0], 5), "lon": round(HOME[1], 5), "from": ts(t(yesterday, 20)),
                     "to": ts(t(TODAY, 0)), "label": "home"}]


def test_a_visit_still_open_ends_with_a_past_day_and_is_open_today(tmp_path: Path) -> None:
    s = store(tmp_path)
    yesterday = TODAY - timedelta(days=1)
    visit(s, GYM, t(yesterday, 18), None, poi="Equinox")
    past = sheet(tmp_path, {"action": "day", "day": yesterday.isoformat()})["movement"]["stays"]
    assert [(x["from"], x["to"]) for x in past] == [(int(t(yesterday, 18).timestamp()), int(t(TODAY, 0).timestamp()))]
    now = sheet(tmp_path)["movement"]["stays"]
    assert [(x["from"], x["to"]) for x in now] == [(int(t(TODAY, 0).timestamp()), None)]


# ---- the app -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("off", [{"EVE_MOVEMENT": "0"}, {"EVE_PHONE_LOCATION": "off"}, {"EVE_PLACES": "no"}])
def test_make_is_none_when_any_of_its_three_switches_is_off(tmp_path: Path, off: dict[str, str]) -> None:
    assert movement.make(env(tmp_path)) is not None                          # positive control: on by default
    assert movement.make(env(tmp_path, **off)) is None
    assert not (tmp_path / "places.db").exists()                              # making it touches no file


def test_it_is_registered_as_a_native_phone_sheet_with_no_model_tools() -> None:
    app = app_registry.get("movement")
    assert app is not None and app_registry.check(app) == []
    assert (app.module, app.make, app.switch, app.default_on) == ("movement", "make", "EVE_MOVEMENT", True)
    assert (app.title, app.symbol, app.detail, app.doc) == ("Movement", "figure.walk", "Where you moved",
                                                             "docs/movement.md")
    assert not app.tools and app.controls and app.native_sheet and not app.stream and not app.code
    assert app.no_control and "EVE_MOVEMENT" in app.no_control
    assert not (app.acting or app.clean or app.policy or app.sources or app.label or app.tool_prefix)
    assert app_registry.PHONE_ORDER[-1] == "movement"
    assert app not in app_registry.with_tools() and "movement" not in dict(app_registry.prefixes()).values()
    assert app_registry.get("movement").slot in link_chat.CONTROLS
    assert link_chat.NO_CONTROL["movement"] == app.no_control
    assert (Path(__file__).resolve().parents[2] / app.doc).is_file()


def test_the_phone_lists_it_with_its_native_sheet(tmp_path: Path) -> None:
    hub = movement.Movement(env(tmp_path), now=clock)
    listing = link_cards.controls_listing(lambda n: hub if n == "movement" else None)
    assert listing["apps"] == [{"id": "movement", "title": "Movement", "symbol": "figure.walk",
                                "detail": "Where you moved", "sheet": "native"}]
    assert "movement" not in listing                                          # no legacy key for a newer app


def test_the_answer_meets_the_generic_sheet_contract(tmp_path: Path) -> None:
    store(tmp_path).record_fixes(square_walk(t(TODAY, 9)))
    for body in ({"action": "status"}, {"action": "day", "day": "2026-10-21"}, {"action": "zoom"}, {}):
        out = sheet(tmp_path, body)                                           # check_panel and the exact keys
        assert out["ok"] is True and out["ui"] == app_registry.UI_VERSION and out["controls"] == []
        assert isinstance(out["status"], str) and out["status"] and isinstance(out["line"], str)
        json.dumps(out, allow_nan=False)                                       # plain JSON for the phone's decoder


def test_the_sheet_pins_the_fix_the_phone_took_and_shows_every_pin_on_any_day(tmp_path: Path) -> None:
    out = sheet(tmp_path, pin_body())
    assert out["pinned"] == {"id": 1, "name": "the overlook"}
    pins = out["movement"]["pins"]
    assert [(p["id"], p["name"], p["address"], p["lat"], p["lon"]) for p in pins] \
        == [(1, "the overlook", "5 Lake St", GYM[0], GYM[1])]
    assert sheet(tmp_path, {"action": "day", "day": "2026-10-01"})["movement"]["pins"] == pins   # not the day's alone
    # the fix is also the phone's latest fix and a point of the history
    kept = phone_location.load(Path(env(tmp_path)["EVE_PHONE_LOCATION_FILE"]))
    assert kept is not None and (kept.lat, kept.lon) == GYM
    with store(tmp_path)._db() as con:
        assert con.execute("select count(*) from fixes").fetchone()[0] == 1


def test_a_pin_sent_twice_is_one_pin_and_a_pin_with_no_name_gets_the_address(tmp_path: Path) -> None:
    body = pin_body(name="")
    assert sheet(tmp_path, body)["pinned"] == {"id": 1, "name": "5 Lake St"}
    again = sheet(tmp_path, body)
    assert again["pinned"]["id"] == 1 and len(again["movement"]["pins"]) == 1


@pytest.mark.parametrize("body", [{"action": "pin"}, {"action": "pin", "fix": "here"},
                                  {"action": "pin", "fix": {"lat": 91, "lon": 0, "accuracy_m": 5, "at": "x"}}])
def test_a_pin_without_a_valid_fix_is_refused_and_keeps_nothing(tmp_path: Path, body: dict[str, Any]) -> None:
    out = asyncio.run(movement.Movement(env(tmp_path), now=clock).panel(body))
    assert out["ok"] is False and out["line"].startswith("The pin was not kept: ") and app_registry.check_panel(out) == []
    assert sheet(tmp_path)["movement"]["pins"] == []


def test_unpin_removes_one_pin_by_its_id(tmp_path: Path) -> None:
    sheet(tmp_path, pin_body())
    sheet(tmp_path, pin_body(HOME, "the bakery"))
    out = sheet(tmp_path, {"action": "unpin", "id": 1})
    assert out["unpinned"] is True and [p["name"] for p in out["movement"]["pins"]] == ["the bakery"]
    assert sheet(tmp_path, {"action": "unpin", "id": 1})["unpinned"] is False
    assert sheet(tmp_path, {"action": "unpin"})["unpinned"] is False


def test_the_pin_log_says_counts_never_the_name_or_where(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        sheet(tmp_path, pin_body(name="the secret overlook"))
    said = " ".join(r.getMessage() for r in caplog.records)
    assert "1 pins" in said and "overlook" not in said and "Lake" not in said and str(GYM[0]) not in said


def test_a_history_that_cannot_be_read_is_a_line_not_a_crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(self: places.Places, day: date, max_points: int = 0) -> dict[str, Any]:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(places.Places, "day_track", broken)
    out = asyncio.run(movement.Movement(env(tmp_path), now=clock).panel({"action": "status"}))
    assert out == {"ok": False, "ui": 1, "line": movement.READ_FAILED} and app_registry.check_panel(out) == []


def test_the_log_says_counts_never_where(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    s = store(tmp_path)
    s.record_fixes(square_walk(t(TODAY, 9)))
    visit(s, GYM, t(TODAY, 10), t(TODAY, 11), poi="Equinox")
    with caplog.at_level(logging.DEBUG):
        out = sheet(tmp_path)
    said = "\n".join(r.getMessage() for r in caplog.records)
    assert "movement: status, 161 fixes, 161 points, 1 stays" in said
    for secret in ("41.8", "87.6", "Equinox", str(out["movement"]["points"][0][0])):
        assert secret not in said


def test_close_holds_nothing(tmp_path: Path) -> None:
    asyncio.run(movement.Movement(env(tmp_path), now=clock).close())
