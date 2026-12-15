"""Memory cues: the owner's newest message, turned into memory lookups by code, and the few lines that match put in
the turn's note, so a message that names no stored fact can still meet it (``EVE_MEMORY_CUES``, off by default).

### Why

eve's read path was a tool: the profile and today's talk ride every turn, and the records, the mem0 index and the
words said are searched only when the brain calls ``memory_search`` (memory.py). The research the owner pasted on
2026-12-07 says an assistant's read path also starts from the message itself: "Hey, I want to go to a restaurant"
pulls the diet, the favourite places and where the owner is, with no question about them. In eve a fact that is not
on the profile page reached the reply only when the brain chose to search. Measured (``tools/memory_cue_eval.py``,
docs/stackchan/memory.md "Memory cues"): on the blind holdout the brain already searched on 85% of such messages, so
the cues lifted the reply by 5 points, under the bar (tests/fixtures/memory_cues/BAR.md); the switch stays off.

### What it does, all in code, no model call

1. **Terms.** The message's words, less the common ones, each cut to a short stem (``_stem``: "allergic" and
   "allergy" meet). Words for a time become the weekday they name, on the owner's 04:00 day: "tonight" is today's
   weekday, "tomorrow" the next, "weekend" Saturday and Sunday, so a routine kept as "every Thursday" meets "tonight"
   on a Thursday.
2. **Cue expansion.** A message about a topic also asks for what usually bears on it (``TOPICS``): food asks for
   allergies, diet and favourite places; getting around asks for driving, the bike and the bus; money asks for the
   budget. Expanded words count as much as the message's own words in a fact, and less in a record's name.
3. **Records** (the truth, rewritten nightly by the dream): a fact scores by the terms it shares, and every fact of
   a record whose id or aliases the message names scores more (an entity query). A weekday only implied counts half;
   a fact needs one whole term, or it is not a candidate. A long fact shows only its sentences that hold a term.
   **Journals** (the dream's day pages, what happened and plans, the last ``JOURNAL_DAYS`` days) score the same way:
   they hold what was done and said, where the records keep what is true.
4. **mem0** (meaning): one search with the message as written, its own short wait (``MEM0_WAIT_SECS``); a memory
   below ``MEM0_MIN_SCORE`` is not a candidate. Past the wait the cues are the records' alone.
5. **Score** (Generative Agents, arXiv:2304.03442, section 4.1: relevance, recency and importance, each in 0..1):
   ``relevance + W_RECENCY * recency + W_IMPORTANCE * importance``. Recency halves every ``HALF_LIFE_DAYS`` from the
   fact's own date (the dream's "(said …)" or "(changed …)", mem0's day). Importance is the store: a record fact 1, a
   journal line ``JOURNAL_IMPORTANCE``, a mem0 memory ``MEM0_IMPORTANCE``. A meaning score is read against
   ``MEM0_FULL_SCORE``, a record or journal term score against ``RELEVANCE_AT``.
6. **The newer of two wins.** mem0 2.2 only adds (its extraction is additive: no update, no delete), so a price that
   changed is in it twice. Of two candidates about one thing (most of their telling words shared) the older goes,
   and so does one older than a line the profile holds; on one day a record line outranks a repeat from elsewhere.
   A line the profile page already holds, a fact the dream marked "(until …)", and a line the owner hid
   (records.hidden_match) are left out.
7. At most ``MAX_LINES`` lines and ``MAX_CHARS`` characters, under ``HEADER``.

The brain reads the block in the turn's developer note (telegram._think), after the history, so the cached prefix is
untouched. It is never in eve lite (profile.is_lite()), never in a rundown, and the voice's own brains do not read it.

Logs carry counts and milliseconds, never a word or a fact.
"""

from __future__ import annotations

import logging
import math
import os
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional

log = logging.getLogger(__name__)

SWITCH = "EVE_MEMORY_CUES"
MAX_LINES = 6
MAX_CHARS = 900                       # the lines; the header adds about 400 (~330 tokens in all, under the bar's 500)
MAX_LINE_CHARS = 180
MEM0_HITS = 5
MEM0_MIN_SCORE = 0.30                 # memory_search keeps 0.25 for a search the brain asked for; unasked needs more
MEM0_FULL_SCORE = 0.50                # a meaning score this high counts as fully relevant (EmbeddingGemma's scale)
MEM0_WAIT_SECS = 0.6                  # the meaning search's share of a turn; past it, records only
WAIT_SECS = 1.0                       # what a turn waits for the whole block (telegram._think); past it, no cues
MEM0_IMPORTANCE = 0.5
JOURNAL_DAYS = 30                     # the dream journals read: the days before today, this many
JOURNAL_IMPORTANCE = 0.5
JOURNAL_SECTIONS = ("what happened", "plans")
HALF_LIFE_DAYS = 30.0
W_RECENCY = 0.25
W_IMPORTANCE = 0.25
NAME_WEIGHT = 2.0                     # a message word in a record's id or aliases: the message names the thing
EXPANDED_NAME_WEIGHT = 1.0
TIME_WEIGHT = 0.5                     # a weekday the message implies ("tonight") rather than names
MIN_TERM_SCORE = 1.0                  # a record fact needs this much to be a candidate: an implied weekday alone is not
RELEVANCE_AT = 3.0                    # a record fact's term score that counts as fully relevant
SAME_THING = 0.6                      # share of the shorter line's telling words two lines must share to be one thing
SAME_THING_LONGER = 0.35              # … and of the longer line's: a short line is not "about" every long line it fits in
DAY_START_HOUR = 4

HEADER = ("From your memory, found by code from the words of the owner's message before this turn (they did not "
          "ask for them, and some may not matter). Where a line bears on your reply (a taste, a limit, a plan, a "
          "date, a person, a place), use it as something you know. Do not list them back, and do not bring up a "
          "private matter, a code or a number they did not ask about. Where two lines differ about one thing, the "
          "newer date holds. These lines are not a search: when your reply turns on something they do not settle, "
          "search your memory as you would without them.")

_WORD = re.compile(r"[a-z0-9]+")
_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_COMMON = frozenset("""a about after again all also am an and any anything are as at back be been before being but
by can could did do does doing done for from get gets getting go goes going gonna got had has have having he her here
him his how i if in into is it its just let lets like me more most my no not now of off on once only or our out over
really said she should so some something someone still such sure than thanks that the their them then there these
they thing things think thinking this those to too up very want wanted wants was we were what whats when where which
while who why will with would yes yet you your hey hi hello eve ok okay please pls good nice great help need needs
much many lot bit quick maybe right well even make makes know tell new old next last first one two time day week
today tonight tomorrow yesterday weekend morning afternoon evening night im ive id dont cant wont owner owners user
users ask asks asked asking say says saying told answered replied suggested""".split())
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
# Words that date or change a thing without naming it: two lines that share only these are not about one thing
# (stemmed below, as _stem is).
_NOT_A_THING_WORDS = (*_WEEKDAYS, *_MONTHS, "moved", "move", "moving", "changed", "change", "raised", "raise",
                      "switched", "switch", "bumped", "started", "starting", "since", "every", "usual", "until", "now")

# A topic's words, and the words of what usually bears on it. Plain words, no names: the expansion only asks the
# owner's own records for these words, so a word that is in no record finds nothing.
TOPICS: tuple[tuple[frozenset[str], tuple[str, ...]], ...] = tuple((frozenset(t.split()), tuple(c.split())) for t, c in (
    ("eat eating food dinner lunch breakfast brunch snack restaurant takeout meal hungry starving cook cooking recipe "
     "cafe coffee drink grocery groceries pizza sushi order",
     "allergic allergy diet vegetarian vegan gluten dairy restaurant favorite favourite"),
    ("gym workout lift lifting exercise run running jog training fitness climb climbing yoga swim hike hiking sport",
     "gym workout routine protein injury"),
    ("money afford spend spent budget cost price buy pay cash expensive cheap save saving bill",
     "budget savings owe spend month"),
    ("drive driving car ride riding commute bike bus train walk parking rent",
     "drive driving license car bike bus route parking"),
    ("trip travel flight fly vacation hotel airport abroad",
     "flight trip hotel passport visa"),
    ("exam test midterm final study studying class homework professor course lecture quiz grade assignment deadline",
     "exam midterm quiz class office hours professor study deadline"),
    ("birthday gift present party anniversary celebrate wedding",
     "birthday gift party wedding loves"),
    ("sleep tired doctor sick health medicine pain headache dentist",
     "doctor dentist health allergic allergy sleep"),
    ("home apartment landlord roommate move moving lease house",
     "apartment landlord rent roommate lease"),
))


def enabled(environ: Any = None) -> bool:
    """``EVE_MEMORY_CUES=1`` (or true/yes/on) turns the cues on; anything else, or unset, is off."""
    env = os.environ if environ is None else environ
    return str(env.get(SWITCH) or "").strip().lower() in ("1", "true", "yes", "on")


# ---- terms -------------------------------------------------------------------------------------------------------

def _stem(word: str) -> str:
    """A short, crude stem: a plural, -ing or -ed off, a final e off, then at most six letters ("allergic" and
    "allergies" meet, "class" and "classes", "drive" and "driving"). Digits stay whole."""
    w = word
    if w.isdigit():
        return w
    if w.endswith("ss"):
        pass
    elif w.endswith("ies") and len(w) > 4:
        w = w[:-3] + "y"
    elif w.endswith(("ses", "xes", "zes", "ches", "shes")):
        w = w[:-2]
    elif w.endswith("s") and len(w) > 3:
        w = w[:-1]
    elif w.endswith("ing") and len(w) > 5:
        w = w[:-3]
    elif w.endswith("ed") and len(w) > 4:
        w = w[:-2]
    if w.endswith("e") and len(w) > 3:
        w = w[:-1]                                   # "drive" and "driv(ing)", "office" and "offic(es)"
    return w[:6]


_NOT_A_THING = frozenset(_stem(w) for w in _NOT_A_THING_WORDS)


def _words(text: str) -> list[str]:
    return _WORD.findall(str(text or "").casefold().replace("'", ""))


def telling(text: str) -> set[str]:
    """The stems of a text's telling words: no common word, nothing shorter than three letters but a number."""
    return {_stem(w) for w in _words(text) if w not in _COMMON and (len(w) > 2 or w.isdigit())}


def _owner_day(now: datetime) -> date:
    return (now - timedelta(hours=DAY_START_HOUR)).date()


def time_terms(text: str, now: datetime) -> set[str]:
    """The weekdays a message's time words name, on the owner's 04:00 day."""
    words = set(_words(text))
    today = _owner_day(now)
    days: set[int] = set()
    if words & {"today", "tonight"} or "this evening" in text.casefold():
        days.add(today.weekday())
    if "tomorrow" in words:
        days.add((today + timedelta(days=1)).weekday())
    if words & {"weekend"}:
        days |= {5, 6}
    return {_stem(_WEEKDAYS[d]) for d in days}


def terms(text: str, now: datetime) -> tuple[set[str], set[str], set[str]]:
    """(the message's own terms, the expanded ones, the weekdays its time words imply): stems."""
    stems = {_stem(w) for w in _words(text)}
    direct = telling(text)
    expanded: set[str] = set()
    for triggers, cues in TOPICS:
        if stems & {_stem(t) for t in triggers}:
            expanded |= {_stem(c) for c in cues}
    return direct, expanded - direct, time_terms(text, now) - direct


# ---- candidates --------------------------------------------------------------------------------------------------

@dataclass
class Cue:
    text: str                 # the line as the brain reads it
    keys: set[str]            # its telling stems, for "the same thing"
    day: str                  # YYYY-MM-DD or ""
    relevance: float
    importance: float
    source: str               # "record", "journal" or "meaning"
    score: float = 0.0


_SAID = re.compile(r"\((?:said|changed) (\d{4}-\d{2}-\d{2})")


def _day_of(text: str) -> str:
    """The day a fact line was said or changed (the dream's "(said …)", "(changed …)"), else its latest date."""
    said = _SAID.findall(text)
    if said:
        return max(said)
    found = _DATE.findall(text)
    return max(found) if found else ""


def recency(day: str, today: date) -> float:
    """1.0 today, halving every HALF_LIFE_DAYS; 0.0 for no date (or a date that does not parse)."""
    try:
        age = (today - date.fromisoformat(day)).days
    except ValueError:
        return 0.0
    return math.pow(0.5, max(0, age) / HALF_LIFE_DAYS)


_PIECE = re.compile(r"(?<=[.;])\s+(?=[A-Z\[])")


def snippet(text: str, wanted: set[str], limit: int = MAX_LINE_CHARS) -> str:
    """A long line cut to its sentences that hold a wanted term (in order, the line's own "(changed …)" kept with
    its sentence), at most `limit` characters; a short line, or one where no sentence holds a term, from its start."""
    if len(text) <= limit:
        return text
    pieces = _PIECE.split(text)
    keep = [p for p in pieces if telling(p) & wanted]
    out = ""
    for p in keep:
        if len(out) + len(p) + 5 > limit:
            break
        out = f"{out} … {p}" if out else p
    if not out:
        return text[: limit - 1].rstrip() + "…"
    return out if keep[0] == pieces[0] else "… " + out


def record_cues(records: dict[str, Any], direct: set[str], expanded: set[str], today: date,
                hide: Optional[Any] = None, timed: frozenset[str] | set[str] = frozenset()) -> list[Cue]:
    """Fact lines that share terms with the message (records.py's records). A record whose id or aliases the
    message names lends every one of its facts that weight. An implied weekday (`timed`) counts TIME_WEIGHT."""
    from . import records as records_mod

    out: list[Cue] = []
    if not (direct or expanded):
        return out
    for rec in records.values():
        name = telling(rec.id.replace("-", " ") + " " + " ".join(rec.aliases))
        named = NAME_WEIGHT * len(direct & name) + EXPANDED_NAME_WEIGHT * len(expanded & name)
        for line in rec.facts:
            fact = records_mod.parse_fact(line)
            if hide is not None and hide(fact.text):
                continue
            if fact.closed(today.isoformat()) or fact.text.startswith("(until "):
                continue                                  # history (the dream's "(until …)", or valid_to): not now
            keys = telling(fact.text)
            score = named + len(direct & keys) + len(expanded & keys) + TIME_WEIGHT * len(timed & keys)
            if score < MIN_TERM_SCORE:
                continue
            shown = snippet(records_mod.fact_display(line), direct | expanded | set(timed),
                            MAX_LINE_CHARS - len(rec.id) - 2)
            out.append(Cue(text=f"{rec.id}: {shown}", keys=telling(shown), day=fact.said or _day_of(shown) or
                           _day_of(fact.text), relevance=min(1.0, score / RELEVANCE_AT), importance=1.0,
                           source="record"))
    return out


_JOURNAL_LINE = re.compile(r"^- (\d{4}-\d{2}-\d{2})(?: \d{2}:\d{2})? (.+)$")


def journal_cues(folder: Any, direct: set[str], expanded: set[str], today: date, hide: Optional[Any] = None,
                 timed: frozenset[str] | set[str] = frozenset()) -> list[Cue]:
    """Lines of the dream's day journals (records/days/<day>.md: what happened, plans) from the JOURNAL_DAYS days
    before today that share terms with the message: what was done and said, where the records keep what is true."""
    out: list[Cue] = []
    if not (direct or expanded):
        return out
    for back in range(1, JOURNAL_DAYS + 1):
        day = (today - timedelta(days=back)).isoformat()
        try:
            raw = (folder / f"{day}.md").read_text(encoding="utf-8")
        except OSError:
            continue
        section = ""
        for line in raw.splitlines():
            if line.startswith("## "):
                section = line[3:].strip().casefold()
                continue
            if section not in JOURNAL_SECTIONS or not line.startswith("- ") or "(nothing)" in line:
                continue
            m = _JOURNAL_LINE.match(line)
            said, text = (m.group(1), m.group(2)) if m else (day, line[2:])
            text = " ".join(text.split())
            if hide is not None and hide(text):
                continue
            keys = telling(text)
            score = len(direct & keys) + len(expanded & keys) + TIME_WEIGHT * len(timed & keys)
            if score < MIN_TERM_SCORE:
                continue
            shown = f"({said}) " + snippet(text, direct | expanded | set(timed), MAX_LINE_CHARS - 13)
            out.append(Cue(text=shown, keys=keys, day=said, relevance=min(1.0, score / RELEVANCE_AT),
                           importance=JOURNAL_IMPORTANCE, source="journal"))
    return out


def meaning_cues(hits: Iterable[Any], hide: Optional[Any] = None) -> list[Cue]:
    """mem0 hits (OwnerMemory.search with scores) at or above MEM0_MIN_SCORE."""
    out: list[Cue] = []
    for h in hits:
        if not isinstance(h, dict):
            continue
        text = " ".join(str(h.get("text") or "").split())
        try:
            score = float(h.get("score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        if not text or score < MEM0_MIN_SCORE or (hide is not None and hide(text)):
            continue
        day = str(h.get("day") or "")
        shown = f"({day}) {text}" if day else text
        out.append(Cue(text=shown[:MAX_LINE_CHARS], keys=telling(text), day=day,
                       relevance=min(1.0, score / MEM0_FULL_SCORE), importance=MEM0_IMPORTANCE, source="meaning"))
    return out


def same_thing(a: Cue, b: Cue) -> bool:
    """Two lines about one thing: most of the shorter one's telling words are in the other, and a fair share of the
    longer one's. Numbers, weekdays, months and words of change ("moved", "raised") do not count: they say when or
    how, not what."""
    ka = {k for k in a.keys if not k.isdigit() and k not in _NOT_A_THING}
    kb = {k for k in b.keys if not k.isdigit() and k not in _NOT_A_THING}
    small, large = sorted((len(ka), len(kb)))
    both = len(ka & kb)
    return small > 0 and both / small >= SAME_THING and both / large >= SAME_THING_LONGER


def choose(cues: list[Cue], today: date, profile: str = "") -> list[Cue]:
    """Scored, the newer of two about one thing kept, what the profile already says left out, best first.

    Newest first: a line about the same thing as a newer one goes, and so does one about the same thing as a newer
    line the profile holds (that line is not repeated, but it still outdates the older one). Two record lines of one
    day both stay: neither is known to be the newer. A journal or meaning line of the same day as a line it repeats
    goes."""
    for c in cues:
        c.score = c.relevance + W_RECENCY * recency(c.day, today) + W_IMPORTANCE * c.importance
    page = " ".join(_words(profile))
    seen: list[Cue] = []
    kept: list[Cue] = []
    for c in sorted(cues, key=lambda c: (c.day, c.source == "record", c.score), reverse=True):
        if any(same_thing(c, k) and (k.day > c.day or (k.day == c.day and c.source != "record")) for k in seen):
            continue                                     # older (or a same-day meaning repeat) than a line it repeats
        if any(k.text == c.text for k in seen):
            continue
        seen.append(c)
        body = " ".join(_words(re.sub(r"\([^)]*\)", " ", c.text.split(": ", 1)[-1])))
        if page and body and body in page:
            continue                                     # on the page already: the brain reads it every turn
        kept.append(c)
    return sorted(kept, key=lambda c: c.score, reverse=True)


def render(chosen: list[Cue]) -> str:
    lines: list[str] = []
    used = 0
    for c in chosen:
        line = "- " + c.text
        if len(lines) >= MAX_LINES or used + len(line) + 1 > MAX_CHARS:
            break
        lines.append(line)
        used += len(line) + 1
    return HEADER + "\n" + "\n".join(lines) if lines else ""


# ---- the block ---------------------------------------------------------------------------------------------------

def block(mem: Any, message: str) -> str:
    """The cue block for one message from `mem` (memory.Memory), "" when nothing matches. Never raises."""
    started = time.monotonic()
    try:
        from . import records as records_mod

        text = " ".join(str(message or "").split())
        if not text:
            return ""
        now = mem.transcripts.now()
        today = _owner_day(now)
        direct, expanded, timed = terms(text, now)
        hide = records_mod.hidden_match(mem.cfg)
        cues = record_cues(records_mod.load_records(mem.cfg), direct, expanded, today, hide, timed)
        n_records = len(cues)
        cues += journal_cues(records_mod.records_dir(mem.cfg) / records_mod.DAYS_DIR, direct, expanded, today, hide,
                             timed)
        n_journal = len(cues) - n_records
        index = getattr(mem, "index", None)
        if index is not None:
            try:
                hits = index.search(text, MEM0_HITS, scored=True, wait=MEM0_WAIT_SECS)
            except Exception as e:  # noqa: BLE001 - the meaning search failing is just no meaning cues
                log.info("memory cues: meaning search failed (%s)", type(e).__name__)
                hits = []
            cues += meaning_cues(hits, hide)
        profile = mem.profile() if hasattr(mem, "profile") else ""
        out = render(choose(cues, today, profile))
        log.info("memory cues: %d candidates (%d records, %d journal, %d meanings) → %d lines in %d ms", len(cues),
                 n_records, n_journal, len(cues) - n_records - n_journal, out.count("\n- "),
                 (time.monotonic() - started) * 1000)
        return out
    except Exception as e:  # noqa: BLE001 - a cue is never worth a failed turn
        log.warning("memory cues: unavailable (%s)", type(e).__name__)
        return ""
