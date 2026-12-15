"""memory_cues.py: the owner's message turned into memory lookups by code (EVE_MEMORY_CUES). Terms and the 04:00 day,
cue expansion, the record and meaning candidates, the newer of two lines about one thing, what the profile already
says and what the owner hid, the caps, and the chat brain's turn note with the switch on and off. Offline, on
made-up records."""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

import pytest

from eve_bridge.memory import memory_cues as mc
from eve_bridge.memory import records
from eve_bridge.memory.memory import Memory
from eve_bridge.memory.recall import RecallConfig
from eve_bridge.memory.transcripts import TranscriptConfig, Transcripts

TZ = datetime(2026, 9, 21, 12, 0).astimezone().tzinfo
THURSDAY = datetime(2026, 10, 1, 18, 0, tzinfo=TZ)          # 2026-10-01 is a Thursday


def write_record(folder: Path, rid: str, rtype: str, aliases: list[str], facts: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    rec = records.Record(id=rid, type=rtype, aliases=aliases, facts=facts, updated="2026-09-30")
    (folder / f"{rid}.md").write_text(records.render_record(rec), encoding="utf-8")


class FakeIndex:
    """mem0 as memory_cues reads it: search(text, limit, scored=, wait=) → scored hits."""

    def __init__(self, hits: list[dict[str, Any]], fail: bool = False) -> None:
        self.hits = hits
        self.fail = fail
        self.asked: list[tuple[str, int, bool, Optional[float]]] = []

    def search(self, query: str, limit: int = 5, *, scored: bool = False,
               wait: Optional[float] = None) -> list[dict[str, Any]]:
        self.asked.append((query, limit, scored, wait))
        if self.fail:
            raise RuntimeError("index down")
        return [dict(h) for h in self.hits[:limit]]


def make_memory(tmp_path: Path, index: Any = None, now: datetime = THURSDAY) -> Memory:
    store = tmp_path / "mem"
    tr = Transcripts(TranscriptConfig(enabled=True, root=store / "transcripts"), wall=lambda: now)
    assert tr.enabled
    cfg = RecallConfig(store=store, notes=store / "notes")
    rdir = cfg.records_dir
    write_record(rdir, "peanut-allergy", "preference", ["peanuts", "nut allergy"],
                 ["Allergic to peanuts (said 2026-08-20)."])
    write_record(rdir, "the-workshop", "place", ["makerspace", "workshop"],
                 ["Open build night every Thursday at 7 pm (said 2026-08-25).",
                  "Elected secretary there (said 2026-09-24)."])
    write_record(rdir, "swim-club", "routine", ["pool", "swimming"],
                 ["Swims Tuesday and Friday at 6:15 (changed 2026-09-03; was 7 am)."])
    write_record(rdir, "laptop", "project", ["laptop"], ["Bought a used laptop for $400 (said 2026-08-11)."])
    return Memory(cfg, tr, index)


# ---- the switch and the terms ---------------------------------------------------------------------------------------

def test_the_switch_is_off_unless_set() -> None:
    assert not mc.enabled({})
    assert not mc.enabled({mc.SWITCH: "0"})
    assert not mc.enabled({mc.SWITCH: "maybe"})
    for on in ("1", "true", "yes", "on", " ON "):
        assert mc.enabled({mc.SWITCH: on})


def test_common_words_go_and_stems_meet() -> None:
    assert "want" not in mc.telling("I want to get something")
    assert mc._stem("allergic") == mc._stem("allergy") == "allerg"
    assert mc._stem("sundays") == mc._stem("sunday")
    assert mc._stem("2026") == "2026"
    assert mc.telling("go to a gym") == {"gym"}


def test_time_words_become_weekdays_on_the_owners_day() -> None:
    assert mc.time_terms("anything on tonight?", THURSDAY) == {mc._stem("thursday")}
    assert mc.time_terms("gym tomorrow", THURSDAY) == {mc._stem("friday")}
    assert mc.time_terms("this weekend", THURSDAY) == {mc._stem("saturday"), mc._stem("sunday")}
    # 02:00 on Friday is still Thursday's evening (the 04:00 day)
    late = datetime(2026, 10, 2, 2, 0, tzinfo=TZ)
    assert mc.time_terms("tonight", late) == {mc._stem("thursday")}
    assert mc.time_terms("no time named", THURSDAY) == set()


def test_a_topic_asks_for_what_bears_on_it() -> None:
    direct, expanded, timed = mc.terms("Ordering takeout tonight, thinking noodles", THURSDAY)
    assert "takeou" in direct and "allerg" in expanded and "diet" in expanded
    assert timed == {mc._stem("thursday")} and mc._stem("thursday") not in direct
    direct, expanded, timed = mc.terms("Can you check the spelling of this word", THURSDAY)
    assert expanded == set() and timed == set()
    direct, expanded, timed = mc.terms("Is Sunday free?", THURSDAY)
    assert mc._stem("sunday") in direct                       # a weekday named is the message's own word


def test_an_implied_weekday_alone_does_not_make_a_candidate(tmp_path: Path) -> None:
    mem = make_memory(tmp_path)
    assert "Swims Tuesday" not in mem.cues("Anything fun this weekend?")
    tuesday = datetime(2026, 9, 29, 18, 0, tzinfo=TZ)
    assert "Swims Tuesday" in make_memory(tmp_path / "t", now=tuesday).cues("Going to the pool tonight")


def test_what_was_said_and_asked_is_not_a_term() -> None:
    assert mc.telling("My mom asked, and the owner said") == {"mom"}


# ---- candidates ---------------------------------------------------------------------------------------------------

def test_expansion_reaches_a_fact_the_message_does_not_name(tmp_path: Path) -> None:
    out = make_memory(tmp_path).cues("Ordering takeout tonight, anything I should tell them?")
    assert out.startswith(mc.HEADER)
    assert "Allergic to peanuts" in out
    assert "laptop" not in out                                # shares no term: never a candidate


def test_a_named_thing_lends_its_facts_and_tonight_meets_a_weekday(tmp_path: Path) -> None:
    out = make_memory(tmp_path).cues("Heading to the makerspace tonight")
    assert "Open build night every Thursday at 7 pm" in out
    assert "Elected secretary there" in out                   # the record's name was named: all its facts


def test_nothing_to_match_is_no_block(tmp_path: Path) -> None:
    assert make_memory(tmp_path).cues("What is the square root of nine?") == ""
    assert make_memory(tmp_path).cues("   ") == ""


def test_hidden_and_closed_facts_never_ride(tmp_path: Path) -> None:
    mem = make_memory(tmp_path)
    records.hide(mem.cfg, "Allergic to peanuts")
    assert "peanuts" not in mem.cues("Ordering takeout tonight")
    write_record(mem.cfg.records_dir, "old-cafe", "place", ["cafe"],
                 ["Goes to Corner Cafe {said: 2026-08-01; valid_from: 2026-08-01; valid_to: 2026-09-01}",
                  "(until 2026-09-10) Goes to Hilltop Cafe on Mondays.", "Goes to Bay Cafe now (said 2026-09-10)."])
    out = mem.cues("Where should I get coffee at the cafe?")
    assert "Corner Cafe" not in out and "Hilltop Cafe" not in out and "Bay Cafe" in out


def write_journal(folder: Path, day: str, happened: list[str], plans: list[str] = ()) -> None:
    days = folder / records.DAYS_DIR
    days.mkdir(parents=True, exist_ok=True)
    body = "\n".join(f"- {day} 12:00 {h}" for h in happened) or "- (nothing)"
    plan = "\n".join(f"- {p}" for p in plans) or "- (nothing)"
    (days / f"{day}.md").write_text(f"---\nday: {day}\ntitle: A day\n---\n\n# A day\n\n## What happened\n{body}\n\n"
                                    f"## What eve learned\n- Likes kites.\n\n## Plans\n{plan}\n", encoding="utf-8")


def test_the_journals_of_the_last_days_are_read(tmp_path: Path) -> None:
    mem = make_memory(tmp_path)
    write_journal(mem.cfg.records_dir, "2026-09-20", ["Owner said dinner at the Blue Lantern was great."],
                  ["Book the kayak tour. (when: no date yet; said 2026-09-20)"])
    write_journal(mem.cfg.records_dir, "2026-07-01", ["Owner said dinner at Old Mill was fine."])   # past 30 days
    out = mem.cues("Where should we go for dinner?")
    assert "(2026-09-20) Owner said dinner at the Blue Lantern was great." in out
    assert "Old Mill" not in out
    assert "kayak" in mem.cues("Thinking about the kayak tour")
    assert "kites" not in mem.cues("Should I buy kites?")                   # what eve learned is in the records
    records.hide(mem.cfg, "Blue Lantern")
    assert "Blue Lantern" not in mem.cues("Where should we go for dinner?")


def test_meaning_hits_below_the_bar_are_dropped_and_the_wait_is_short(tmp_path: Path) -> None:
    idx = FakeIndex([{"text": "Likes spicy noodles", "day": "2026-09-01", "score": 0.62},
                     {"text": "Has a cat named Pixel", "day": "2026-09-02", "score": 0.12}])
    out = make_memory(tmp_path, idx).cues("Ordering takeout tonight")
    assert "(2026-09-01) Likes spicy noodles" in out and "Pixel" not in out
    query, limit, scored, wait = idx.asked[0]
    assert scored and wait == mc.MEM0_WAIT_SECS and limit == mc.MEM0_HITS


def test_a_failing_index_leaves_the_records_cues(tmp_path: Path) -> None:
    out = make_memory(tmp_path, FakeIndex([], fail=True)).cues("Ordering takeout tonight")
    assert "Allergic to peanuts" in out


def test_the_newer_of_two_lines_about_one_thing_wins() -> None:
    old = mc.Cue("(2026-08-11) Usual latte at Bluebird is $5.25", mc.telling("Usual latte at Bluebird is $5.25"),
                 "2026-08-11", 0.9, mc.MEM0_IMPORTANCE, "meaning")
    new = mc.Cue("(2026-09-14) Bluebird raised the usual latte to $5.75",
                 mc.telling("Bluebird raised the usual latte to $5.75"), "2026-09-14", 0.6, mc.MEM0_IMPORTANCE,
                 "meaning")
    other = mc.Cue("(2026-08-12) Allergic to peanuts", mc.telling("Allergic to peanuts"), "2026-08-12", 0.5,
                   mc.MEM0_IMPORTANCE, "meaning")
    kept = mc.choose([old, new, other], date(2026, 10, 1))
    texts = [c.text for c in kept]
    assert any("5.75" in t for t in texts) and not any("5.25" in t for t in texts)
    assert any("peanuts" in t for t in texts)


def test_lines_that_share_only_a_kind_and_a_month_stay_two_things() -> None:
    a = mc.Cue("(2026-09-10) Statistics midterm is October 6", mc.telling("Statistics midterm is October 6"),
               "2026-09-10", 0.8, 1.0, "record")
    b = mc.Cue("(2026-09-25) Physics midterm moved to October 8", mc.telling("Physics midterm moved to October 8"),
               "2026-09-25", 0.8, 1.0, "record")
    assert len(mc.choose([a, b], date(2026, 10, 1))) == 2
    assert not mc.same_thing(a, b)


def test_stems_meet_across_plurals() -> None:
    assert mc._stem("classes") == mc._stem("class")
    assert mc._stem("groceries") == mc._stem("grocery")
    assert mc._stem("ordering") == mc._stem("order")
    assert mc._stem("bus") == "bus"
    assert mc._stem("drive") == mc._stem("driving")
    assert mc._stem("office") == mc._stem("offices")


def test_a_fact_is_dated_by_when_it_was_said_not_by_the_plan_it_names() -> None:
    assert mc._day_of("Dentist on 2026-09-16 at 10 am (said 2026-09-08).") == "2026-09-08"
    assert mc._day_of("Swims at 6:15 (changed 2026-09-03; was 7 am).") == "2026-09-03"
    assert mc._day_of("Flight home 2026-11-25") == "2026-11-25"
    assert mc._day_of("no date") == ""


def test_a_newer_line_on_the_profile_still_outdates_an_older_one() -> None:
    held = mc.Cue("hours: Office hours are Thursdays at 16:00 (changed 2026-09-21).",
                  mc.telling("Office hours are Thursdays at 16:00"), "2026-09-21", 0.6, 1.0, "record")
    old = mc.Cue("(2026-09-01) Office hours are Wednesdays at 15:00.", mc.telling("Office hours are Wednesdays at 15:00"),
                 "2026-09-01", 0.9, mc.MEM0_IMPORTANCE, "meaning")
    assert mc.choose([held, old], date(2026, 10, 1), profile="Office hours are Thursdays at 16:00.") == []


def test_two_record_lines_of_one_day_both_stay_and_a_same_day_repeat_goes() -> None:
    a = mc.Cue("mina: Was the lab partner; switched to the other lab section (said 2026-09-17).",
               mc.telling("Was the lab partner; switched to the other lab section"), "2026-09-17", 0.6, 1.0, "record")
    b = mc.Cue("tobias: Is the new lab partner after the section switch (said 2026-09-17).",
               mc.telling("Is the new lab partner after the section switch"), "2026-09-17", 0.6, 1.0, "record")
    rep = mc.Cue("(2026-09-17) New lab partner after the section switch.",
                 mc.telling("New lab partner after the section switch"), "2026-09-17", 0.9, mc.MEM0_IMPORTANCE,
                 "meaning")
    kept = [c.text for c in mc.choose([a, b, rep], date(2026, 10, 1))]
    assert a.text in kept and b.text in kept and rep.text not in kept


def test_a_long_fact_shows_the_sentences_that_hold_a_term() -> None:
    fact = ("Schedule: Lab meets Mondays at 9:00 in Hall 1 with Dr. Ames. Seminar meets Fridays at 13:00 in Hall 2. "
            "Dr. Ruiz now holds office hours Thursdays at 16:00 (changed 2026-09-21; was Wednesdays at 15:00).")
    cut = mc.snippet(fact, mc.telling("office hours"), 120)
    assert cut.startswith("… ") and "office hours Thursdays at 16:00 (changed 2026-09-21" in cut and len(cut) <= 120
    assert mc.snippet("short", {"x"}) == "short"
    assert mc.snippet(fact, {"nothing"}, 50).endswith("…") and len(mc.snippet(fact, {"nothing"}, 50)) <= 50


def test_a_line_the_profile_holds_is_left_out() -> None:
    cue = mc.Cue("peanut-allergy: Allergic to peanuts (said 2026-08-20).", mc.telling("Allergic to peanuts"),
                 "2026-08-20", 1.0, 1.0, "record")
    assert mc.choose([cue], date(2026, 10, 1), profile="## Life context\nAllergic to peanuts, always.") == []
    assert mc.choose([cue], date(2026, 10, 1), profile="## Life context\nLikes rain.") == [cue]


def test_recency_halves_and_scores_mix_the_three() -> None:
    today = date(2026, 10, 1)
    assert mc.recency("2026-10-01", today) == 1.0
    assert abs(mc.recency("2026-09-01", today) - 0.5) < 1e-9
    assert mc.recency("", today) == 0.0 and mc.recency("not a day", today) == 0.0
    a = mc.Cue("a", {"alpha"}, "2026-10-01", 0.5, 1.0, "record")
    b = mc.Cue("b", {"beta"}, "2026-06-01", 0.5, 1.0, "record")
    assert [c.text for c in mc.choose([b, a], today)] == ["a", "b"]


def test_the_block_is_capped(tmp_path: Path) -> None:
    folder = tmp_path / "mem" / "records"
    for i in range(12):
        write_record(folder, f"snack-{i}", "preference", ["snack"], [f"Snack number {i} is fine (said 2026-09-{10 + i})."])
    mem = make_memory(tmp_path)
    out = mem.cues("What snack should I eat?")
    lines = [ln for ln in out.splitlines() if ln.startswith("- ")]
    assert 0 < len(lines) <= mc.MAX_LINES
    assert len(out) - len(mc.HEADER) - 1 <= mc.MAX_CHARS


def test_logs_carry_counts_never_words(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger="eve_bridge.memory.memory_cues")
    make_memory(tmp_path).cues("Ordering takeout tonight")
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "memory cues:" in text and "peanut" not in text.lower() and "takeout" not in text.lower()


# ---- the chat brain's turn ---------------------------------------------------------------------------------------

def _turn(mem: Memory, words: str, monkeypatch: pytest.MonkeyPatch, *, lite: bool = False) -> list[dict[str, Any]]:
    """One Telegram turn through the real _think; → the first request's input items."""
    from eve_bridge.chat import inlet_history, inlet_tools, model_call, tool_offer
    from eve_bridge.chat import telegram as tg
    from eve_bridge.core import spend

    seen: list[dict[str, Any]] = []

    async def create(payload: dict[str, Any]) -> dict[str, Any]:
        seen.append(payload)
        return {"output": [{"type": "message", "role": "assistant",
                            "content": [{"type": "output_text", "text": "ok"}]}]}

    for module in (tg, inlet_history, inlet_tools, model_call, tool_offer):      # each reads its own imported name
        monkeypatch.setattr(module, "_lite", lambda: lite)
    inlet = tg.TelegramInlet(tg.TelegramConfig(), object(), create, memory=mem, toolset_mode="off", brief=lambda: "")
    inlet._turn_said = words
    spend.set_dir(None)
    asyncio.run(inlet._think([tg.message_item("user", words)], 0))
    return list(seen[0]["input"])


def _developer_text(items: list[dict[str, Any]]) -> str:
    return json.dumps([i for i in items if i.get("role") == "developer"])


def test_the_turn_note_carries_the_cues_only_with_the_switch_on(tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(mc.SWITCH, raising=False)
    off = _developer_text(_turn(make_memory(tmp_path / "off"), "Ordering takeout tonight", monkeypatch))
    assert "Allergic to peanuts" not in off and mc.HEADER[:40] not in off
    monkeypatch.setenv(mc.SWITCH, "1")
    on = _developer_text(_turn(make_memory(tmp_path / "on"), "Ordering takeout tonight", monkeypatch))
    assert "Allergic to peanuts" in on and mc.HEADER[:40] in on


def test_eve_lite_never_gets_cues(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(mc.SWITCH, "1")
    lite = _developer_text(_turn(make_memory(tmp_path), "Ordering takeout tonight", monkeypatch, lite=True))
    assert "Allergic to peanuts" not in lite
