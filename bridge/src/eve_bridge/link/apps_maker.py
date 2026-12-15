"""eve makes apps: "make me a habit tracker" becomes a small web app that opens inside Telegram.

Owner, 2026-09-24: "mini apps are to replace websites, like i want to build a habit tracker, it should do it",
then "give the opus api all the context it needs to build these simple apps, optimize heavily for this" and
"allow apps to be deleted and mutated easily".

Claude (``claude-opus-5-5``) writes one self-contained HTML file for the request; it is kept on the Mac under
``~/.config/eve-bridge/apps/<slug>/`` and served by the Mini App server (miniapp.py) at ``/apps/<slug>/``,
so it opens from a button in the chat or from the Mini App's home screen. "Add streaks to the habit tracker"
edits the same app: Claude gets the current file, a sample of its saved data and what was asked of it before,
and returns the whole new file.

A build is a loop, not one shot. Claude's file is checked in code (it keeps its data with window.eve, loads
nothing it may not) and then used for real in a headless phone-sized browser (app_check.py). Anything that
broke goes back to Claude, with the tap that broke it, for a repair round (up to ``max_repairs``), answered as
FIND/REPLACE edits to the file rather than the whole file again; the version with the fewest problems is kept. The system prompt carries everything a one-shot build needs: the Telegram
runtime, the storage contract, a design system and a reference skeleton.

An app keeps its data through ``window.eve`` (``/eve.js``, injected into every app): ``await eve.load()``
returns what it saved last (or null) and ``await eve.save(obj)`` keeps a JSON value, on the Mac, in
``data.json`` beside the app. An app is model-written code, so it is fenced in: served sandboxed, it never
holds the owner's initData, and every load and save carries an app token bound to that app alone
(miniapp.app_token), so an app reaches its own data and nothing else. A library it loads must be an npm
package at an exact version on jsdelivr (``load_issues``, a gate, not a hint). Earlier versions of an app are
kept under ``versions/`` (``MAX_VERSIONS``) for undo; a deleted app moves to ``<root>/.trash/`` and can be
restored, never removed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from . import app_check, jev_verify
from .apps_prompt import MAKER_PROMPT, owner_context

# The other packages reach these through this module.
from .apps_store import DEFAULT_ROOT as DEFAULT_ROOT
from .apps_store import (
    AppInfo,
    AppStore,
    build_record,
    data_sample,
    extract_html,
    load_issues,
    owner_issues,
    static_issues,
)

log = logging.getLogger(__name__)

MAKE_MAX_TOKENS = 96_000             # thinking counts toward it too; a whole app is ~10-25k tokens of text
SYSTEM_CACHE_TTL = "1h"              # the maker prompt outlives one build's rounds (see claude_generate)
CHAT_PROGRESS_SECS = 20.0            # a chat build's progress lines, at most this often

# ---- Claude writes the app ------------------------------------------------------------------------

@dataclass
class Made:
    ok: bool
    app: Optional[AppInfo] = None
    reason: str = ""
    usd: float = 0.0
    secs: float = 0.0
    check: Optional[app_check.CheckReport] = None      # the check of the version that was kept
    rounds: int = 0                                    # repair rounds used
    issues: list[str] = field(default_factory=list)    # what is still wrong with the kept version, if anything
    history: list[list[str]] = field(default_factory=list)   # the problems each round found, in order


@dataclass
class Generated:
    text: str                 # the answer's text
    usage: Any                # the API's usage, for the bill
    stop_reason: str
    content: Any = None       # the assistant's final content, appended unchanged for a repair round


# progress(stage, n): stage is "thinking", "writing" (n = characters written so far), "testing", "fixing"
# (n = how many problems are being fixed) or "saving".
Progress = Callable[[str, int], None]
Generate = Callable[[list[dict[str, Any]], Progress], Awaitable[Generated]]
Check = Callable[..., Awaitable[app_check.CheckReport]]


def _no_progress(stage: str, n: int) -> None:
    return None


def claude_generate(model: str, effort: str = "high", client: Any = None) -> Generate:
    """One maker turn: stream ``messages`` to Claude under MAKER_PROMPT, reporting "thinking", then "writing"
    with the characters written so far.

    The system prompt is cached for an hour (``SYSTEM_CACHE_TTL``): it is the same for every build, and a first
    round writes for four minutes or more, so the default five-minute cache had expired by the repair round and
    every repair paid to write the whole prefix again. The request's top-level breakpoint (five minutes) covers
    the conversation, which a quick edit-style repair round reads back in time."""
    from ..models import openrouter

    # Claude through OpenRouter on the owner's key (openrouter.py, 2026-10-08): "claude-opus-5-5" goes out as
    # "anthropic/claude-opus-5.5"; adaptive thinking, effort and cache_control work there as on Anthropic's API.
    api = client                       # built at the first build, so a Mini App starts before the key is read

    async def generate(messages: list[dict[str, Any]], progress: Progress) -> Generated:
        nonlocal api
        if api is None:
            api = openrouter.anthropic_client()
        parts: list[str] = []
        chars = 0
        progress("thinking", 0)
        async with api.messages.stream(
                model=model, max_tokens=MAKE_MAX_TOKENS, messages=messages,
                system=[{"type": "text", "text": MAKER_PROMPT,
                         "cache_control": {"type": "ephemeral", "ttl": SYSTEM_CACHE_TTL}}],
                thinking={"type": "adaptive"}, output_config={"effort": effort},
                cache_control={"type": "ephemeral"}) as s:
            async for event in s:
                if event.type == "text":
                    parts.append(event.text)
                    chars += len(event.text)
                    progress("writing", chars)
                elif event.type == "content_block_start" and getattr(event.content_block, "type", "") == "thinking":
                    progress("thinking", chars)
            final = await s.get_final_message()
        return Generated("".join(parts), final.usage, str(final.stop_reason or ""), final.content)

    return generate


def build_prompt(request: str, context: str) -> str:
    return f"<owner_context>\n{context}\n</owner_context>\n\nBuild this app: {request.strip()}"


def edit_prompt(app: AppInfo, html: str, data: Any, requests: list[dict[str, str]], change: str,
                context: str, journeys: Optional[list[jev_verify.Journey]] = None) -> str:
    asked = "\n".join(f"- {str(r.get('at', ''))[:16].replace('T', ' ')}: {r.get('text', '')}" for r in requests[-12:])
    saved = ("It has no saved data yet." if data is None else
             "Its saved data right now (what eve.load() returns; long lists and strings shortened). The new "
             f"version must open this as it is, migrating it in code if the shape changes:\n```json\n"
             f"{data_sample(data)}\n```")
    return (f"<owner_context>\n{context}\n</owner_context>\n\n"
            f"You are changing the owner's existing app \"{app.title}\".\n\n"
            f"What the owner has asked of it so far, oldest first:\n{asked or '- (not recorded)'}\n\n{saved}\n\n"
            f"The current file:\n```html\n{html}\n```\n\n"
            + (f"Its journeys now:\n```journeys\n{json.dumps(jev_verify.journeys_json(journeys), ensure_ascii=False)}"
               "\n```\n\n" if journeys else "It has no journeys yet.\n\n")
            + f"The change the owner wants now: {change.strip()}\n\n"
            "Return the whole updated file, every line, in one ```html block, keeping everything they did not "
            "ask to change, then the whole ```journeys block for the app as it now is, with made-up example values "
            "(the saved data above stays on the Mac).")


def repair_prompt(issues: list[str], *, tested: bool = True, editable: bool = True) -> str:
    """The problems, and how to answer. With a file to change (``editable``), edits: a repair of one or two
    problems then costs a few hundred tokens and seconds, not the whole file again (25k tokens, minutes)."""
    listed = "\n".join(f"{i}. {text}" for i, text in enumerate(issues, 1))
    how = ("I opened that file on a phone-sized screen with a stand-in Telegram and eve, filled every field, "
           "tapped every button, pressed the MainButton, and reopened the app with the data it saved. "
           if tested else "")
    if not editable:
        return (f"{how}These problems came up:\n{listed}\n\n"
                "Fix the cause of each one and return the whole fixed file, every line, in one ```html block, then "
                "its ```journeys block.")
    return (f"{how}These problems came up:\n{listed}\n\n"
            "Fix the cause of each one and keep everything that works. Answer with edits to the file you wrote "
            "last, one block per change, in this form:\n\n"
            f"{EDIT_START}\n(lines copied exactly from the file, enough of them to be found only once)\n"
            f"{EDIT_MID}\n(the lines that replace them)\n{EDIT_END}\n\n"
            "The blocks apply in order. If the fixes change most of the file, return the whole fixed file, "
            "every line, in one ```html block instead." + JOURNEY_REPAIR)


# A journey problem is the app's until shown otherwise: the maker may correct a journey, never weaken one.
JOURNEY_REPAIR = ("\n\nWhen a journey problem came from the journey itself (the app does the right thing and the journey "
                  "names a control or a result in other words than the app shows), put the whole corrected ```journeys "
                  "block after your fixes. Never change a journey to get around a problem in the app.")


EDIT_START, EDIT_MID, EDIT_END = "<<<<<<< FIND", "=======", ">>>>>>> REPLACE"
_EDIT = re.compile(r"^<{7} ?FIND[^\n]*\n(.*?)\n={7}[ \t]*\n(.*?)\n?>{7} ?REPLACE[^\n]*$", re.S | re.M)


def apply_edits(html: str, answer: str) -> tuple[Optional[str], str]:
    """``html`` with the FIND/REPLACE blocks of ``answer`` applied in order: (the new file, "") or (None, what to
    tell Claude). (None, "") when the answer holds no edits at all. A FIND must occur exactly once; when it
    differs from the file only in the spaces around its lines, the one place it fits is used."""
    edits = _EDIT.findall(answer)
    if not edits:
        return None, ""
    out = html
    for n, (find, replace) in enumerate(edits, 1):
        where = f"Edit {n} of {len(edits)}"
        if not find.strip():
            return None, f"{where} has nothing between {EDIT_START} and {EDIT_MID}, so it cannot be placed."
        count = out.count(find)
        if count == 1:
            out = out.replace(find, replace, 1)
            continue
        loose = re.compile("\n".join(r"[ \t]*" + re.escape(line.strip()) + r"[ \t]*" for line in find.split("\n")))
        spans = [m.span() for m in loose.finditer(out)]
        if count == 0 and len(spans) == 1:
            out = out[:spans[0][0]] + replace + out[spans[0][1]:]
            continue
        found = count or len(spans)
        return None, (f"{where} could not be applied: its FIND lines occur {found} times in the file, not exactly "
                      "once. Copy them exactly from the file you wrote last, with enough lines to be unique, or "
                      "return the whole fixed file in one ```html block.")
    if extract_html(out) is None:
        return None, ("After your edits the file is no longer one complete HTML document. Return the whole fixed "
                      "file in one ```html block.")
    return out, ""


_DATE_LIKE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def owner_values(data: Any, html: str) -> set[str]:
    """The words in the owner's saved data that are theirs: every string and key with a letter, 3 characters or
    more, that the app's own page does not hold (a default category the app ships is not the owner's). Dates are
    left out: a journey that types today's date is not the owner's record."""
    page = html.casefold()
    out: set[str] = set()

    def walk(v: Any, depth: int = 0) -> None:
        if depth > 12 or len(out) > 2000:
            return
        if isinstance(v, dict):
            for k, x in v.items():
                walk(k, depth + 1)
                walk(x, depth + 1)
        elif isinstance(v, list):
            for x in v:
                walk(x, depth + 1)
        elif isinstance(v, str):
            t = " ".join(v.split())
            if 3 <= len(t) <= 80 and re.search(r"[^\W\d_]", t) and not _DATE_LIKE.match(t) and t.casefold() not in page:
                out.add(t)

    walk(data)
    return out


def without_owner_data(journeys: list[jev_verify.Journey], data: Any, html: str,
                       ) -> tuple[list[jev_verify.Journey], list[str]]:
    """The journeys that carry none of the owner's saved data, and a problem for each that does. Jev runs off
    the Mac (jev_verify: the step's words, the values typed and the expected text go to it), and an edit's
    prompt shows Claude a sample of the saved data, which a journey can copy ("type Priya into Name")."""
    mine = owner_values(data, html)
    if not mine:
        return journeys, []
    keep, problems = [], []
    for j in journeys:
        text = " \n ".join([s.target for s in j.steps] + [s.value for s in j.steps] + list(j.expect))
        if any(re.search(r"(?<!\w)" + re.escape(v) + r"(?!\w)", text, re.I) for v in mine):
            problems.append(f'journey "{j.name}" uses the owner\'s saved data; the verifier runs off the Mac, so '
                            "write it with made-up example values. It was not walked.")
        else:
            keep.append(j)
    return keep, problems


def stopped_reason(e: BaseException) -> str:
    """Why a build stopped on an exception, as the change chat keeps it: the Claude API's own reason where
    there is one (a refused key, a rate limit), else that it stopped."""
    from ..link.miniapp import _error_line

    line = _error_line(e) if isinstance(e, Exception) else ""
    return "the build stopped before it finished" if line in ("", "Something went wrong answering that.") \
        else line.rstrip(".")


class AppMaker:
    """Claude builds or changes one app: generate, check (in code, then in a headless phone), repair, keep the
    best version. Every dollar goes to ``spend``; there is no cap (owner: "no claude limit, just track spend")."""

    def __init__(self, store: AppStore, generate: Generate, *, cost: Callable[[Any], float],
                 spend: Callable[[float], Any], context: Optional[Callable[[], str]] = None,
                 check: Optional[Check] = app_check.check_app, max_repairs: int = 2) -> None:
        self.store, self._generate = store, generate
        self._cost, self._spend = cost, spend
        self._context = context or owner_context
        self._check, self.max_repairs = check, max(0, max_repairs)

    async def make(self, request: str, progress: Progress = _no_progress) -> Made:
        return await self._run(build_prompt(request, self._context()), request, "", None, progress, None)

    async def edit(self, name: str, change: str, progress: Progress = _no_progress) -> Made:
        # A slug is taken as it is (the Mini App and the chat door both pass one): the door locked that app,
        # so the build must change that app and no other that happens to share its name.
        app = self.store.info(name) or self.store.find(name)
        if app is None:
            return Made(False, reason=f"there is no app called {name!r}")
        html = self.store.html(app.slug) or ""
        try:
            data = self.store.load_data(app.slug)
        except KeyError:
            data = None
        journeys = self.store.journeys(app.slug)
        prompt = edit_prompt(app, html, data, self.store.requests(app.slug), change, self._context(), journeys)
        t0 = time.perf_counter()
        tally: dict[str, Any] = {"usd": 0.0, "rounds": 0}
        try:
            made = await self._run(prompt, change, app.slug, data, progress, journeys, tally)
        except Exception as e:
            # Claude could not be reached: the change chat still shows the request, why it did nothing, and what
            # the rounds before the failure already cost
            self._record_failed(app.slug, change, Made(False, reason=stopped_reason(e), usd=tally["usd"],
                                                       secs=time.perf_counter() - t0, rounds=tally["rounds"]))
            raise
        if not made.ok:
            self._record_failed(app.slug, change, made)
        return made

    def _record_failed(self, slug: str, change: str, made: Made) -> None:
        try:
            self.store.record_build(slug, change, build_record(
                ok=False, report=made.check, issues=made.issues, usd=made.usd, secs=made.secs, rounds=made.rounds,
                reason=made.reason))
        except (KeyError, OSError) as e:                 # deleted meanwhile, or the disk: never fails the build
            log.info("apps: the failed build of %s was not recorded (%s)", slug, type(e).__name__)

    async def _test(self, html: str, seed: Any, journeys: Optional[list[jev_verify.Journey]] = None,
                    ) -> tuple[list[str], Optional[app_check.CheckReport]]:
        issues = static_issues(html)
        if self._check is None:
            return issues, None
        try:
            # journeys only when there are some: a check written before them takes (html, seed=) alone
            report = await (self._check(html, seed=seed, journeys=journeys) if journeys else
                            self._check(html, seed=seed))
        except Exception as e:  # noqa: BLE001 — a broken checker never fails a build
            log.warning("apps: the check failed to run (%s)", type(e).__name__)
            return issues, None
        return issues + [i for i in report.issues if i not in issues], report

    async def _run(self, prompt: str, request: str, slug: str, seed: Any, progress: Progress,
                   journeys: Optional[list[jev_verify.Journey]], tally: Optional[dict[str, Any]] = None) -> Made:
        """The build loop. ``journeys`` are the ones in hand (an edit's current ones, else None): an answer with a
        usable ```journeys block replaces them, one without keeps them, and the version kept is saved with the
        journeys it was checked with. A block that is empty or does not parse keeps them too, and stays a
        problem until a usable one comes: otherwise it would switch the verifier off for the app. A repair
        round's block never weakens the set: a journey it leaves out is still walked. On an edit (``seed``, the
        saved data), a journey that carries the owner's data is never walked (without_owner_data).
        ``tally`` gets the running cost and rounds, for a caller whose build raises part way."""
        tally = tally if tally is not None else {}
        t0 = time.perf_counter()
        messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
        usd = 0.0
        # (untested, problems, -round, file, problems, report, journeys): a version the phone check really ran
        # on beats one it could not (a checker that did not start), whatever their counts; fewer problems next;
        # the later round on a tie.
        best: Optional[tuple[bool, int, int, str, list[str], Optional[app_check.CheckReport],
                             Optional[list[jev_verify.Journey]]]] = None
        why = "Claude did not return a complete app"
        issues: list[str] = []
        history: list[list[str]] = []
        last: Optional[str] = None          # the file Claude wrote last: what a repair's edits apply to
        stuck: list[str] = []               # an unusable journeys block's problems, until a usable one comes
        for round_no in range(self.max_repairs + 1):
            if round_no:
                n = len(issues)
                progress("fixing", n)
                step: Progress = lambda stage, chars, n=n: progress("fixing", n)  # noqa: E731
            else:
                step = progress
            try:
                gen = await self._generate(messages, step)
            except Exception:
                if best is None:
                    raise
                log.warning("apps: a repair round failed; keeping the best version so far", exc_info=True)
                break
            spent = self._cost(gen.usage) if gen.usage is not None else 0.0
            if gen.usage is not None:
                self._spend(spent)
            usd += spent
            tally["usd"] = usd
            if gen.stop_reason == "refusal":
                why = "Claude declined to build that"
                break
            html, bad_edit = apply_edits(last, gen.text) if last is not None else (None, "")
            if html is None and not bad_edit:
                html = extract_html(gen.text)
            found, journey_problems = jev_verify.extract_journeys(gen.text)
            if found:
                if round_no and journeys:
                    names = {j.name for j in found}
                    found = (found + [j for j in journeys if j.name not in names])[:jev_verify.MAX_JOURNEYS]
                journeys, stuck = found, []
            elif found is not None:
                stuck = journey_problems        # the journeys in hand stay
            elif stuck:
                journey_problems = stuck
            if html is None and not bad_edit and last is not None and found is not None:
                html = last                     # a repair that corrected only the journeys
            if html is None:
                cut = gen.stop_reason == "max_tokens"
                why = "the app was too long to finish" if cut else "Claude did not return a complete app"
                issues = [bad_edit or "Your answer was cut off at the length limit before the file was complete. "
                          "Write it again more compactly (shorter CSS, fewer comments, no repetition) so it fits."
                          if cut else bad_edit or "Your answer did not contain one complete HTML document in a "
                          "```html block."]
                tested = False
            else:
                last = html
                if seed is not None and journeys:
                    kept, leaked = without_owner_data(journeys, seed, html)
                    journeys, journey_problems = kept or None, journey_problems + leaked
                progress("testing", len(html))
                issues, report = await self._test(html, seed, journeys)
                if not journeys and not journey_problems:
                    # not a problem to repair (a round costs more than it proves): the build is checked by the
                    # script alone, as an app from before journeys is
                    log.info("apps: round %d came with no journeys; only the scripted check runs", round_no)
                issues = issues + [f"Journeys block: {p}" for p in journey_problems]
                tested = report is not None and not report.skipped
                untested = self._check is not None and not tested
                if load_issues(html):
                    # never kept: a script from outside would run with the owner's data (load_issues)
                    why = "the app kept loading code from outside cdn.jsdelivr.net/npm at an exact version"
                elif best is None or (untested, len(issues), -round_no) < best[:3]:
                    best = (untested, len(issues), -round_no, html, issues, report, journeys)
            history.append(list(issues))
            if html is not None and not issues:
                break
            log.info("apps: round %d found %d problem(s): %s", round_no, len(issues), "; ".join(issues)[:500])
            if round_no == self.max_repairs:
                break
            messages = messages + [{"role": "assistant", "content": gen.content if gen.content is not None
                                    else gen.text},
                                   {"role": "user", "content": repair_prompt(issues, tested=tested,
                                                                             editable=last is not None)}]
            tally["rounds"] = sum(1 for m in messages if m["role"] == "assistant")
        secs = time.perf_counter() - t0
        rounds = sum(1 for m in messages if m["role"] == "assistant")
        if best is None:
            return Made(False, reason=why, usd=usd, secs=secs, rounds=rounds, history=history)
        _, _, _, html, left, report, kept_journeys = best
        if slug and self.store.info(slug) is None:
            return Made(False, reason="the app was deleted while it was being changed", usd=usd, secs=secs,
                        check=report, rounds=rounds, issues=left, history=history)
        progress("saving", len(html))
        app = self.store.save(html, request, slug, journeys=kept_journeys,
                              build=build_record(ok=True, report=report, issues=left, usd=usd, secs=secs,
                                                 rounds=rounds))
        log.info("apps: %s %s in %.0f s, %d repair round(s), %d problem(s) left, $%.3f",
                 "edited" if slug else "made", app.slug, secs, rounds, len(left), usd)
        return Made(True, app=app, usd=usd, secs=secs, check=report, rounds=rounds, issues=left, history=history)


# ---- the chat door: "make me a habit tracker" texted to eve ---------------------------------------

def _app_arg(description: str = "Which app, by its name.") -> dict[str, Any]:
    return {"type": "string", "description": description}


MAKER_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function", "name": "make_app", "strict": True,
        "description": "Build a NEW small app (a tracker, a log, a list, a calculator, a planner…) that opens inside "
                       "Telegram and saves its data. Use it whenever the owner asks for an app, tracker or tool "
                       "to be made. Takes a few minutes; the app's picture and an Open button are sent to the chat "
                       "when it is ready.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["request"],
                       "properties": {"request": {"type": "string", "description":
                                                  "What the app should do, in the owner's words plus any detail "
                                                  "they gave."}}},
    },
    {
        "type": "function", "name": "change_app", "strict": True,
        "description": "Change one of the owner's EXISTING apps: add a feature, fix something, restyle it. Its "
                       "saved data is kept. The new version's picture and Open button are sent when it is ready.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["app", "change"],
                       "properties": {"app": _app_arg(), "change": {"type": "string", "description": "What to change."}}},
    },
    {
        "type": "function", "name": "undo_app", "strict": True,
        "description": "Put one of the owner's apps back to how it was before its last change (undo, revert, "
                       "go back, \"the last change broke it\"). Its saved data is untouched. When the name fits no "
                       "app or more than one, nothing is undone and the candidates come back: ask which.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["app"],
                       "properties": {"app": _app_arg()}},
    },
    {
        "type": "function", "name": "rename_app", "strict": True,
        "description": "Give one of the owner's apps a new name. Only the name changes.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["app", "title"],
                       "properties": {"app": _app_arg("Which app, by its current name."),
                                      "title": {"type": "string", "description": "The new name."}}},
    },
    {
        "type": "function", "name": "delete_app", "strict": True,
        "description": "Delete one of the owner's apps when they ask to delete or remove it. Code asks for "
                       "approval before deletion. It moves to eve's trash and restore_app brings it back. When the name fits no "
                       "app or more than one, nothing is deleted and the candidates come back: ask which.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["app"],
                       "properties": {"app": _app_arg()}},
    },
    {
        "type": "function", "name": "restore_app", "strict": True,
        "description": "Bring back an app the owner deleted (\"undelete\", \"I deleted it by mistake\"), with its "
                       "saved data.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["app"],
                       "properties": {"app": _app_arg("Which deleted app, by its name.")}},
    },
    {
        "type": "function", "name": "list_apps", "strict": True,
        "description": "The apps eve has made for the owner, and a button to open each.",
        "parameters": {"type": "object", "additionalProperties": False, "required": [], "properties": {}},
    },
]
MAKER_TOOL_NAMES = frozenset(t["name"] for t in MAKER_TOOLS)

SendButtons = Callable[[int, str, list[tuple[str, str]]], Awaitable[Any]]
SendPhoto = Callable[[int, bytes, str, list[tuple[str, str]]], Awaitable[Any]]


class ChatMaker:
    """The Telegram brain's app tools, over a live Mini App (miniapp.MiniApp).

    A build runs in the background like a Mac task: the tool returns at once, and when it is done the app's
    screenshot (from the check) goes to the chat with an Open button under it (an inline ``web_app`` button,
    so it opens as a Mini App with the owner's signed initData); a change also gets a Change button to the
    app's change chat on the home page, to keep refining it. Undo, rename, delete and restore are instant;
    the first three act only on an app the owner named for sure (AppStore.resolve), never on a guess."""

    def __init__(self, app: Any, spawn: Callable[[Awaitable[Any], str], Any]) -> None:
        # miniapp.MiniApp: .maker, .store, .app_url(slug), .chat_url(slug), .url
        self._app, self._spawn = app, spawn
        self.building: set[str] = set()

    @property
    def live(self) -> bool:
        return bool(getattr(self._app, "url", ""))

    def tools(self) -> list[dict[str, Any]]:
        return list(MAKER_TOOLS) if self.live else []

    def home_url(self) -> str:
        """The Mini App's home screen right now ("" while the tunnel is down)."""
        return f"{self._app.url}/" if self.live else ""

    async def stick_link(self, rotate: bool = False) -> str:
        """The owner's /stick (stick_link.py): Eve Link's pairing link, "" while the tunnel is down."""
        return await self._app.stick_link(rotate) if self.live else ""

    def _missing(self, target: str, candidates: Optional[list[AppInfo]] = None) -> dict[str, Any]:
        """Nothing was done: the name fits no app, or more than one. The brain asks the owner which."""
        if candidates:
            named = [a.title if [c.title for c in candidates].count(a.title) == 1 else f"{a.title} ({a.slug})"
                     for a in candidates[:8]]
            return {"ok": False, "reason": f"{target!r} could mean more than one app; nothing was done. Ask the "
                                           "owner which, then call again with its exact name.",
                    "candidates": named}
        names = ", ".join(a.title for a in self._app.store.list()) or "none yet"
        return {"ok": False, "reason": f"no app called {target!r}; nothing was done. The apps are: {names}"}

    async def handle(self, name: str, args: dict[str, Any], chat_id: int, send: SendButtons,
                     say: Callable[[int, str], Awaitable[Any]], send_photo: Optional[SendPhoto] = None
                     ) -> dict[str, Any]:
        if not self.live:
            return {"ok": False, "reason": "the Mini App is not running right now"}
        store = self._app.store
        if name == "list_apps":
            apps = store.list()
            if not apps:
                return {"ok": True, "apps": [], "note": "no apps yet"}
            await send(chat_id, "Your apps:",
                       [(f"{a.icon} {a.title}".strip(), self._app.app_url(a.slug)) for a in apps[:8]])
            return {"ok": True, "apps": [a.title for a in apps], "sent": "the buttons are in the chat already"}
        target = str(args.get("app") or "").strip()
        if name == "restore_app":
            return await self._restore(target, chat_id, send)
        if name in ("delete_app", "rename_app", "undo_app"):
            # Acted on at once, so never on a guess: "delete the water app" with Water Log and Water Plants,
            # or "undo the water tracker" when only a Habit Tracker is left, does nothing and asks.
            app, candidates = store.resolve(target) if target else (None, [])
            if app is None:
                return self._missing(target, candidates)
            if app.slug in self.building or app.title in self.building:
                return {"ok": False, "reason": f"{app.title} is being changed right now; try again when it is done"}
            if name == "delete_app":
                store.delete(app.slug)
                return {"ok": True, "deleted": app.title,
                        "note": "moved to eve's trash (apps/.trash on the Mac) with its data; restore_app "
                                "brings it back"}
            if name == "rename_app":
                try:
                    renamed = store.rename(app.slug, str(args.get("title") or ""))
                except ValueError as e:
                    return {"ok": False, "reason": str(e)}
                return {"ok": True, "renamed": {"from": app.title, "to": renamed.title}}
            try:
                back = store.revert(app.slug)
            except KeyError:
                return {"ok": False, "reason": f"{app.title} has no earlier version to go back to"}
            url = self._app.app_url(back.slug)
            line = f"{back.title} is back to how it was before its last change."
            if app.undo_warning:
                line += (" Entries saved since that change may not open in this version; changing the app again "
                         "brings them back.")
            if url:
                await send(chat_id, line, [(f"Open {back.title}", url)])
            out = {"ok": True, "undone": back.title, "earlier_versions_left": back.versions,
                   "sent": "an Open button is in the chat already"}
            if app.undo_warning:
                out["note"] = "its saved data has a newer shape than this version knows; said so in the chat"
            return out
        request = str(args.get("request") or args.get("change") or "").strip()
        if name != "change_app":
            target = ""
        if not request:
            return {"ok": False, "reason": "say what the app should do"}
        if target:
            found = store.find(target)
            if found is None:
                return self._missing(target)
            target = found.slug
        key = target or request
        if key in self.building:
            return {"ok": False, "reason": "that one is already being built"}
        self.building.add(key)
        self._spawn(self._build(chat_id, request, target, key, send, say, send_photo), "apps-build")
        return {"ok": True, "sent": "building now (a few minutes, tested on a phone before it is sent); a short "
                                    "line comes when it is being tested, and the app's picture and Open button "
                                    "when it is ready — say only a word or two"}

    async def _restore(self, target: str, chat_id: int, send: SendButtons) -> dict[str, Any]:
        store = self._app.store
        gone = store.trashed()
        app, candidates = AppStore.pick(gone, target)
        if app is None:
            if candidates:
                return self._missing(target, candidates)
            names = ", ".join(a.title for a in gone[:8]) or "none"
            return {"ok": False, "reason": f"no deleted app called {target!r}; the deleted apps are: {names}"}
        try:
            back = store.restore(app.slug)
        except FileExistsError:
            return {"ok": False, "reason": f"a new app now has {app.title}'s address, so it cannot come back "
                                           "under it; rename or delete the new one first"}
        except KeyError:
            return {"ok": False, "reason": f"{app.title} is no longer in the trash"}
        url = self._app.app_url(back.slug)
        if url:
            await send(chat_id, f"{back.icon} {back.title} is back, with its data.".strip(),
                       [(f"Open {back.title}", url)])
        return {"ok": True, "restored": back.title, "sent": "an Open button is in the chat already"}

    def _progress(self, chat_id: int, say: Callable[[int, str], Awaitable[Any]]) -> Progress:
        """A short line when a chat build reaches the phone test and each repair round, never more often than
        CHAT_PROGRESS_SECS: a build runs for minutes, and silence reads as a build that died."""
        state: dict[str, Any] = {"stage": "", "tested": False, "at": -CHAT_PROGRESS_SECS}
        tasks: set[asyncio.Task] = set()

        def settled(task: asyncio.Task) -> None:
            tasks.discard(task)
            if not task.cancelled() and task.exception() is not None:
                log.info("apps: a progress line did not reach the chat (%s)", type(task.exception()).__name__)

        def progress(stage: str, n: int) -> None:
            before, state["stage"] = state["stage"], stage
            if stage == before or stage not in ("testing", "fixing") or (stage == "testing" and state["tested"]):
                return                                     # the first test, then each repair round; no more
            state["tested"] = True
            if time.monotonic() - state["at"] < CHAT_PROGRESS_SECS:
                return
            state["at"] = time.monotonic()
            line = ("Written. Testing it on a phone…" if stage == "testing" else
                    f"The phone test found {n} {'problem' if n == 1 else 'problems'}; fixing "
                    f"{'it' if n == 1 else 'them'}…")
            try:
                task = asyncio.get_running_loop().create_task(say(chat_id, line))
            except RuntimeError:
                return
            tasks.add(task)
            task.add_done_callback(settled)

        return progress

    async def _build(self, chat_id: int, request: str, target: str, key: str, send: SendButtons,
                     say: Callable[[int, str], Awaitable[Any]], send_photo: Optional[SendPhoto]) -> None:
        info = self._app.store.info(target) if target else None
        # a change that fails leaves the app as it was, and the line says so
        failed = f"I couldn't change {info.title if info else target}; it is unchanged" if target \
            else "I couldn't build that app"
        progress = self._progress(chat_id, say)

        async def fail(line: str) -> None:
            # a change that failed leads to the app's change chat too: its thread shows the try, and it is where
            # to ask again in other words
            chat = self._app.chat_url(target) if target and self._app.store.info(target) is not None else ""
            await (send(chat_id, line, [("Change", chat)]) if chat else say(chat_id, line))

        try:
            made = await (self._app.maker.edit(target, request, progress) if target
                          else self._app.maker.make(request, progress))
        except Exception as e:  # noqa: BLE001 — a failed build is a line in the chat
            from ..link.miniapp import _error_line

            log.warning("apps: building from the chat failed (%s)", type(e).__name__)
            await fail(f"{failed}: {_error_line(e)}")
            return
        finally:
            self.building.discard(key)
        if not made.ok or made.app is None:
            await fail(f"{failed}: {made.reason}.")
            return
        app = made.app
        url = self._app.app_url(app.slug)
        if not url:
            await say(chat_id, f"{app.title} is ready. Open it from the Apps tab on the menu button.")
            return
        caption = f"{app.icon} {app.title} is {'updated' if target else 'ready'}.".strip()
        if app.description:
            caption += f"\n{app.description}"
        if made.issues:
            first = owner_issues(made.check, made.issues[:1], 240)[0]
            caption += (f"\nIt may still have a problem: {first} "
                        + ('Say "undo" to go back.' if target else "Tell me what to fix."))
        buttons = [(f"Open {app.title}", url)]
        if target and self._app.chat_url(app.slug):
            buttons.append(("Change", self._app.chat_url(app.slug)))      # the app's change chat, to keep refining
        shot = made.check.screenshot if made.check is not None else None
        if shot and send_photo is not None:
            try:
                # the picture is the phone test's run: its sample entries, not the owner's data
                await send_photo(chat_id, shot, caption + "\n(Picture: a test run with sample entries.)", buttons)
                return
            except Exception as e:  # noqa: BLE001 — no picture is fine; the button still goes
                log.warning("apps: sending the app's picture failed (%s)", type(e).__name__)
        await send(chat_id, caption, buttons)
