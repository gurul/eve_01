"""What an app turn is told about drawing cards, and what the history keeps of them (link_chat.py's generative UI).

``app_block`` ends an app turn's instructions: when to draw (``APP_RULE``), the block's reference
(``openui_prompt.txt`` or ``json_render_prompt.txt``, written by ios/EveLink/Web's scripts) and a one-line reminder
(``APP_LINE``). ``card_engine`` says which of the two formats a turn writes. ``repair_cards`` closes a block the model
left open; ``history_text`` and ``strip_openui`` are what a later turn, or a door that cannot draw, reads instead.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from ..apps import app_registry

log = logging.getLogger(__name__)

PROMPT_PATH = Path(__file__).with_name("openui_prompt.txt")
# What an app turn's instructions end with (app_block), in this order: APP_RULE, the openui-lang reference
# (PROMPT_PATH), APP_LINE. The rule is first because it decides whether the reference is used at all: with the rule as
# one sentence after 54,000 characters of signatures (until 2026-10-08), 1 of 24 app replies in a week used OpenUI.
# GPT-6 models follow format instructions literally and stall on conflicting ones (OpenAI's GPT-6 guide), so the rule
# is a plain two-way decision, the texting style that forbade lists is swapped out for app turns
# (telegram.APP_STYLE), and the example below is one small program that the app's own parser accepts
# (tests/test_openui_eval.py runs ios/EveLink/Web/scripts/validate.mjs on it). Every component it names is in the
# reference (ios/EveLink/Web/scripts/gen-prompt.mjs, CHAT_COMPONENTS).
APP_EXAMPLE = """Here's how they compare.
```openui-lang
root = Card([header, table, next])
header = CardHeader("Tea or coffee", "One cup")
table = Table([Col("Drink", ["Tea", "Coffee"]), Col("Caffeine (mg)", [47, 95], "number")])
next = FollowUpBlock([f1, f2])
f1 = FollowUpItem("Which is better in the evening?")
f2 = FollowUpItem("What about green tea?")
```"""
APP_RULE = (
    "## Replying in the Eve Link app\n\n"
    "This message came from the Eve Link app on the owner's iPhone. The app shows plain text as Markdown and "
    "draws an openui-lang block as native cards, tables, charts and buttons.\n\n"
    "Before you write, decide the form of the reply:\n"
    "- Write an openui-lang block when the answer has a shape the owner will scan: a comparison of two or more "
    "things, options to pick from, steps to follow, a plan or schedule by time or day, numbers that make a chart, "
    "articles, books or headlines from a tool, a question the owner can answer with a tap, or facts a tool just "
    "returned that are worth seeing at a glance: a stock or price quote (the price, its change and the day), the "
    "weather, a score, a place, an event.\n"
    "- Write plain text, one to three short sentences, for talk: chat, a greeting, thanks, feelings, a yes or no, a "
    "confirmation that you started something, a question back to the owner, or a single fact you already knew.\n"
    "When either form would do, write the block: the owner prefers a card to a sentence.\n"
    "Earlier replies in this conversation may have the other form. Choose each reply's form by this section and by "
    "what the owner asks for, never by copying an earlier reply.\n"
    "In the app, a table, a list of options or a set of steps goes in the openui-lang block rather than in "
    "Markdown. When the owner asks how to do something or for a plan, give the usual answer in the block first; "
    "if a detail would change it, ask about that in one short sentence after the block. You will see the block in "
    "the next turn, so the owner's answer can change it.\n\n"
    "The block: at most one short sentence of plain text before it, then the program in a fence that opens with "
    "```openui-lang and closes with ```. The program starts with root = Card(...) and stays small enough for a "
    "phone screen. A tool's answer can be shown this way too: a list of events, results or prices is a table or "
    "a list.\n\n"
    "A complete reply with a block:\n" + APP_EXAMPLE)
APP_LINE = ("This turn is from the Eve Link app: use one openui-lang block for a comparison, options, steps, a "
            "schedule, a chart, articles or books, a quote or facts from a tool, or tap choices, whatever "
            "form an earlier reply took; when either form would do, use the block; short plain sentences for chat.")

# ---- the card engine (trial, 2026-11-16) ---------------------------------------------------------------------
# Owner, 2026-11-16: "lets start by testing just json renderer for this week". The app draws a card from one of two
# engines, and EVE_CARD_ENGINE says which one an app turn is told to write: unset (or any other value) is OpenUI Lang,
# as before; "json-render" is a json-render block (vercel-labs/json-render: JSON patches over eve's own catalog,
# ios/EveLink/Web/src/jsonCatalog.ts). It is read on every turn. The app draws both fences whatever the switch says.
# One engine's rule, reference and history never name the other (an app turn's history shows the other engine's old
# cards as CARD_ELSEWHERE): a prompt that named both would hand the brain a second format to pick, which is the
# choice the switch exists to make.
CARD_ENGINE_ENV = "EVE_CARD_ENGINE"
ENGINE_OPENUI = "openui"
ENGINE_JSON = "json-render"
JSON_PROMPT_PATH = Path(__file__).with_name("json_render_prompt.txt")


# The Eve Link app on the iPhone draws its cards natively (json-render's Swift renderer, ios/EveLink/Packages/EveCards)
# and says so with each turn: ``"cards": "json-render"`` in POST /api/link/turn. That turn is told to write the
# engine its client draws, whatever the switch says; a turn that names none (eve lite's web app, an older app) follows
# the switch. The set of values a turn may name is exactly ``TURN_ENGINES``.
TURN_ENGINES = (ENGINE_JSON,)
_TURN_ENGINE: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("link_chat_turn_engine", default=None)


def turn_engine(value: Any) -> Optional[str]:
    """A turn request's ``cards`` as the engine that turn writes, or None (not named, or not one of TURN_ENGINES)."""
    return value if isinstance(value, str) and value in TURN_ENGINES else None


@contextlib.contextmanager
def drawing(engine: Optional[str]) -> Iterator[None]:
    """While this runs (and in the tasks it starts), ``card_engine()`` is ``engine``; None changes nothing."""
    if engine not in TURN_ENGINES:
        yield
        return
    mark = _TURN_ENGINE.set(engine)
    try:
        yield
    finally:
        _TURN_ENGINE.reset(mark)


def card_engine(environ: Any = None) -> str:
    """The engine this turn writes: the one its client named (``drawing``), else ``ENGINE_JSON`` when EVE_CARD_ENGINE
    says json-render (case and "_" for "-" forgiven), else ``ENGINE_OPENUI``. With ``environ`` given, that alone."""
    if environ is None:
        named = _TURN_ENGINE.get()
        if named is not None:
            return named
    env = os.environ if environ is None else environ
    value = str(env.get(CARD_ENGINE_ENV) or "").strip().lower().replace("_", "-")
    return ENGINE_JSON if value in ("json-render", "jsonrender", "json") else ENGINE_OPENUI


# The json-render engine's rule and reminder: APP_RULE and APP_LINE with the block's name and format changed and
# nothing else, so a week on this engine differs from OpenUI in the engine alone. The example is one small block the
# app's own validator accepts (tests/test_card_engine.py runs ios/EveLink/Web/scripts/validate-spec.mjs on it).
JSON_APP_EXAMPLE = """Here's how they compare.
```json-render
{"op":"add","path":"/root","value":"card"}
{"op":"add","path":"/elements/card","value":{"type":"Card","props":{"title":"Tea or coffee","subtitle":"One cup"},"children":["table","next"]}}
{"op":"add","path":"/elements/table","value":{"type":"Table","props":{"columns":["Drink","Caffeine (mg)"],"rows":[["Tea",47],["Coffee",95]]},"children":[]}}
{"op":"add","path":"/elements/next","value":{"type":"FollowUps","props":{"items":["Which is better in the evening?","What about green tea?"]},"children":[]}}
```"""
JSON_APP_RULE = (
    "## Replying in the Eve Link app\n\n"
    "This message came from the Eve Link app on the owner's iPhone. The app shows plain text as Markdown and "
    "draws a json-render block as native cards, tables, charts and buttons.\n\n"
    "Before you write, decide the form of the reply:\n"
    "- Write a json-render block when the answer has a shape the owner will scan: a comparison of two or more "
    "things, options to pick from, steps to follow, a plan or schedule by time or day, numbers that make a chart, "
    "articles, books or headlines from a tool, a question the owner can answer with a tap, or facts a tool just "
    "returned that are worth seeing at a glance: a stock or price quote (the price, its change and the day), the "
    "weather, a score, a place, an event.\n"
    "- Write plain text, one to three short sentences, for talk: chat, a greeting, thanks, feelings, a yes or no, a "
    "confirmation that you started something, a question back to the owner, or a single fact you already knew.\n"
    "When either form would do, write the block: the owner prefers a card to a sentence.\n"
    "Earlier replies in this conversation may have the other form. Choose each reply's form by this section and by "
    "what the owner asks for, never by copying an earlier reply.\n"
    "In the app, a table, a list of options or a set of steps goes in the json-render block rather than in "
    "Markdown. When the owner asks how to do something or for a plan, give the usual answer in the block first; "
    "if a detail would change it, ask about that in one short sentence after the block. You will see the block in "
    "the next turn, so the owner's answer can change it.\n\n"
    "The block: at most one short sentence of plain text before it, then the card in a fence that opens with "
    "```json-render and closes with ```. Inside the fence is one JSON object per line: the first names the root, "
    "and each one after adds an element. The root is a Card, and the card stays small enough for a phone screen. A "
    "tool's answer can be shown this way too: a list of events, results or prices is a table or a list.\n\n"
    "A complete reply with a block:\n" + JSON_APP_EXAMPLE)
JSON_APP_LINE = ("This turn is from the Eve Link app: use one json-render block for a comparison, options, steps, a "
            "schedule, a chart, articles or books, a quote or facts from a tool, or tap choices, whatever "
            "form an earlier reply took; when either form would do, use the block; short plain sentences for chat.")
# The app style (telegram.APP_STYLE, APP_STYLE_LITE) names the block an app reply may hold; ``card_words`` swaps the
# name for the json-render engine's. tests/test_card_engine.py holds that the words are still there to swap.
BLOCK_WORDS = ("an openui-lang block", "a json-render block")


def card_words(text: str, environ: Any = None) -> str:
    """``text`` (an app turn's instructions, before the app block) naming the block the current engine writes."""
    return text.replace(*BLOCK_WORDS) if card_engine(environ) == ENGINE_JSON else text


# ---- the generative UI prompt ----------------------------------------------------------------------------

_prompt: dict[str, Any] = {"key": None, "text": "", "warned": False}


# The keys an Eve Link from before the registry reads (2026-10-12): the owner's five apps. An app added since is
# listed only in ``apps``.
LEGACY_CONTROLS = ("lights", "spotify", "firetv", "pika", "obsbot")


def controls_listing(get: Callable[[str], Any]) -> dict[str, Any]:
    """``GET /api/link/controls``: which of eve's controls this Mac has. ``get(name)`` is the Mini App server's
    attribute, read now. The legacy keys keep their meaning for an installed app: ``lights`` is the lights' names and
    rooms (``listing()``), every other app and eve's Memory and Notes a bool. ``apps`` (added 2026-10-12) is the
    phone's Apps list from the registry (app_registry.for_phone): only the apps present here, each with its row's
    words and which sheet opens it ("native" when the phone has Swift for it, else "generic"). An older phone reads
    only the keys it knows."""
    def here(hub: Any) -> bool:
        return hub is not None and bool(getattr(hub, "available", True))

    legacy: dict[str, Any] = {}
    for slot in LEGACY_CONTROLS:                       # the legacy keys, in their order; a newer app has none
        app = app_registry.get(slot)
        if app is None:
            continue
        hub = get(app.slot)
        legacy[app.slot] = (hub.listing() if hub is not None else []) if app.listing else here(hub)
        if app.slot == "firetv":
            # the Memory card (link_memory.py): its object is always there, its memory only while EVE_MEMORY is on
            # and the daemon has built it; Notes (link_notes.py): while the second brain is on and its vault is there
            legacy["memory"] = here(get("memory"))
            legacy["notes"] = here(get("notes"))
    legacy.setdefault("memory", here(get("memory")))
    legacy.setdefault("notes", here(get("notes")))
    rows: list[dict[str, str]] = []
    for app in app_registry.for_phone():
        hub = get(app.slot)
        listed = (legacy[app.slot] if app.slot in legacy else hub.listing()) if app.listing and here(hub) else None
        if not here(hub) or (app.listing and not listed):
            continue
        detail = app.detail
        if app.listing:
            n = len(listed)
            detail = f"{n} light" if n == 1 else f"{n} lights"
        rows.append({"id": app.slot, "title": app.title, "symbol": app.symbol, "detail": detail,
                     "sheet": "native" if app.native_sheet else "generic"})
    legacy["apps"] = rows
    return legacy


def app_block(path: Optional[Path] = None, engine: Optional[str] = None) -> str:
    """What an app turn's instructions end with: the rule (when to write a card, with one example), the engine's
    reference and the reminder line. ``engine`` (default: ``card_engine()``, read now) picks OpenUI Lang (``APP_RULE``,
    ``PROMPT_PATH``, ``APP_LINE``) or json-render (``JSON_APP_RULE``, ``JSON_PROMPT_PATH``, ``JSON_APP_LINE``); a
    ``path`` is that engine's reference from somewhere else. The file is read once per change (mtime and size). An
    absent or empty file means no addition at all, logged once: the brain then answers in plain Markdown, which
    the app also shows, and is never told to write a language it has no reference for."""
    is_json = (engine or card_engine()) == ENGINE_JSON
    path = path or (JSON_PROMPT_PATH if is_json else PROMPT_PATH)
    try:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
        if _prompt["key"] != key:
            _prompt["key"], _prompt["text"] = key, path.read_text(encoding="utf-8").strip()
    except OSError:
        _prompt["key"], _prompt["text"] = None, ""
    if not _prompt["text"]:
        if not _prompt["warned"]:
            _prompt["warned"] = True
            log.warning("link chat: %s is missing or empty; app turns get no card guide "
                        "(run pnpm gen-prompt and pnpm gen-json-prompt in ios/EveLink/Web)", path.name)
        return ""
    rule, line = (JSON_APP_RULE, JSON_APP_LINE) if is_json else (APP_RULE, APP_LINE)
    return rule + "\n\n" + _prompt["text"] + "\n\n" + line


# After a tool's result on an app turn (telegram.with_after_tool): the last thing read before the reply is written.
# The rule and the reminder sit in the instructions, before the history, and there a history of plain replies decided
# the form: replayed against the chat's model on 2026-11-17, a stock quote from web search got a card 6 times in 6 on
# an empty history and 6 times in 12 after five plain quotes (5 in 12 with the reminder also in the turn's note,
# before the owner's message). With this line after the result: 32 in 32 (quotes and the weather), with thanks, a
# greeting, a known fact, feelings, a started task and "no card" all still plain text.
APP_AFTER_TOOL = (
    "A tool's result is above. When it holds facts worth seeing at a glance (a quote or price, the weather, a score, "
    "a place, an event, a list), show them in one openui-lang block, whatever form earlier replies took, unless the "
    "owner asked for plain text. A confirmation that something was done or started, a yes or no, and chat stay short "
    "plain text.")
JSON_APP_AFTER_TOOL = APP_AFTER_TOOL.replace("one openui-lang block", "one json-render block")


def app_after_tool(engine: Optional[str] = None) -> str:
    """The line an app turn reads after a tool's result: ``JSON_APP_AFTER_TOOL`` or ``APP_AFTER_TOOL`` by ``engine``
    (default: ``card_engine()``, read now)."""
    return JSON_APP_AFTER_TOOL if (engine or card_engine()) == ENGINE_JSON else APP_AFTER_TOOL


OPENUI_PLACEHOLDER = "(A table or chart is here: open Eve Link to see it.)"
_OPENUI_FENCE = re.compile(r"```openui-lang[ \t]*\n.*?(?:\n```|\Z)", re.DOTALL)
_OPENUI_BARE_LINE = re.compile(r"(?:^|\n)[ \t]*root[ \t]*=[ \t]*[A-Z][A-Za-z0-9]*\(")   # replyParts.ts ROOT_RE


# A json-render block (the other card engine): always a fence, never bare. An unclosed one runs to the end.
_SPEC_FENCE = re.compile(r"```json-render[ \t]*\n.*?(?:\n```|\Z)", re.DOTALL)


_SPEC_BODY = re.compile(r"(```json-render[ \t]*\n)(.*?)(\n```|\Z)", re.DOTALL)
MAX_SURPLUS_CLOSERS = 3


def _is_patch(line: str) -> bool:
    """Whether ``line`` is one patch as the app reads it: a JSON object with an ``op`` and a ``path``."""
    try:
        value = json.loads(line)
    except ValueError:
        return False
    return isinstance(value, dict) and bool(value.get("op")) and "path" in value


def _closed(line: str) -> Optional[str]:
    """``line`` with the brackets it left open closed, in order; None when none is open, a closer does not match its
    opener, or the line ends inside a string. Brackets inside strings are text."""
    open_: list[str] = []
    in_string = escaped = False
    for ch in line:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "{[":
            open_.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if not open_ or open_.pop() != ch:
                return None
    return line + "".join(reversed(open_)) if open_ and not in_string else None


def _repaired_patch(line: str) -> Optional[str]:
    """A patch line that is not JSON only because its closing brackets are miscounted, made JSON: the open ones closed,
    or up to ``MAX_SURPLUS_CLOSERS`` extra ones at the end dropped. None for any other line: nothing is guessed."""
    closed = _closed(line)
    if closed is not None:
        return closed if _is_patch(closed) else None
    cut = line
    for _ in range(MAX_SURPLUS_CLOSERS):
        if not cut or cut[-1] not in "}]":
            return None
        cut = cut[:-1].rstrip()
        if _is_patch(cut):
            return cut
    return None


def repair_cards(text: str) -> str:
    """``text`` with each json-render block's miscounted patch lines repaired (``_repaired_patch``), and everything
    else exactly as written: prose, the other engine's blocks, a block that is one whole JSON spec, every line that
    already is JSON, and every line whose fault is anything but its closing brackets.

    The model sometimes ends a patch line one ``}`` short (2026-11-17: 1 card in 32 in tools/openui_eval.py's
    after-tool cases, and the phone then shows "This card couldn't be displayed"). The fix is lossless: no value is
    added, dropped or changed. It runs once, where a reply's text is read (telegram.parse_response), so the app, the
    transcript and the next turn's history all hold the repaired line."""
    if "```json-render" not in text:
        return text
    fixed = 0

    def block(match: re.Match[str]) -> str:
        nonlocal fixed
        body = match.group(2)
        try:
            json.loads(body)
            return match.group(0)               # one whole JSON spec: not ours to touch
        except ValueError:
            pass
        lines = body.split("\n")
        for i, raw in enumerate(lines):
            line = raw.strip()
            if not line.startswith("{") or _is_patch(line):
                continue
            better = _repaired_patch(line)
            if better is not None:
                lines[i] = better
                fixed += 1
        return match.group(1) + "\n".join(lines) + match.group(3)

    out = _SPEC_BODY.sub(block, text)
    if fixed:
        log.info("link chat: repaired the closing brackets of %d card line(s)", fixed)
    return out


def _strip_openui_only(text: str, line: str) -> str:
    """``text`` with each OpenUI Lang program swapped for ``line``."""
    # a program at the start, or after some prose, as replyParts.ts draws it (`root = Card(` at a line start, no ``` before it):
    # the prose stays, the program goes (review, 2026-10-08: it reached Telegram and voice history unstripped)
    at = _OPENUI_BARE_LINE.search(text)
    if at and "```" not in text[: at.start() + 1]:
        before = text[: at.start()].rstrip()
        return f"{before}\n{line}".strip() if before else line
    if "```openui-lang" not in text:
        return text
    return _OPENUI_FENCE.sub(line, text).strip()


def _strip_spec_only(text: str, line: str) -> str:
    """``text`` with each json-render block swapped for ``line``."""
    return _SPEC_FENCE.sub(line, text).strip() if "```json-render" in text else text


def strip_openui(text: str) -> str:
    """``text`` with each card swapped for one plain line: an OpenUI Lang program (a ```openui-lang fence, or a whole
    reply that is a bare ``root =`` program, as the app's replyParts.ts reads them) and a json-render block (a
    ```json-render fence), whichever engine wrote it. For an app turn's line that goes to Telegram after all (nobody
    reading in the app), and for eve's lines in the history of a Telegram, voice or call turn (``history_text``), so
    Telegram never shows a raw card and those turns never read past replies in a card format and copy it. An unclosed
    fence runs to the end, as the app renders it."""
    return _strip_spec_only(_strip_openui_only(text, OPENUI_PLACEHOLDER), OPENUI_PLACEHOLDER)


# An eve line the chat log holds from before app history kept programs (2026-10-08): the placeholder is all that is
# left of its block. An app turn is shown this instead, since "open Eve Link" makes no sense to a turn in the app.
OPENUI_GONE = "(A card was shown here; what it held is no longer in this history.)"
# A card the other engine wrote, as an app turn's history shows it (EVE_CARD_ENGINE changed since): the turn is told
# to write one format, and a past reply in the other would be a second one to copy.
CARD_ELSEWHERE = "(A card was shown here.)"


def history_text(text: str, app: bool, engine: Optional[str] = None) -> str:
    """One of eve's lines as the model's history shows it. The chat log keeps the reply whole, cards included.
    An app turn (``app``) reads the current engine's cards as written, so a follow-up ("make it 4 days", "the second
    one", a tapped button's words) has the block's titles, rows and options to work from; a card the other engine
    wrote reads as ``CARD_ELSEWHERE`` (``engine``: default ``card_engine()``). A Telegram, voice or call turn reads
    every card as ``OPENUI_PLACEHOLDER`` (``strip_openui``): those channels cannot draw it, and a reply there must
    not copy the format."""
    if not app:
        return strip_openui(text)
    if OPENUI_PLACEHOLDER in text:
        text = text.replace(OPENUI_PLACEHOLDER, OPENUI_GONE)
    if (engine or card_engine()) == ENGINE_JSON:
        return _strip_openui_only(text, CARD_ELSEWHERE)
    return _strip_spec_only(text, CARD_ELSEWHERE)
