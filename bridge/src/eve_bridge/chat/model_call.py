"""One call to the chat model: building its request, reading its response, and what its errors mean. Pure: nothing here
sends anything.
"""

from __future__ import annotations

import json
import re
from typing import Any, Awaitable, Callable, Collection, Optional, Sequence

from ..memory import second_brain
from ..models import anthropic_responses
from ..routing import menu_tools
from ..services import apps_mcp, composio_tools, websearch
from .config import TelegramConfig, _lite
from .prompts import (
    _RECALL_NOTES,
    _RECALL_NOTES_LITE,
    _TEXT_STYLE_LITE,
    APP_STYLE_LITE,
    APPS_BLOCK,
    APPS_BLOCK_REST,
    APPS_BLOCK_REST_NO_WEB,
    INSTRUCTIONS,
    INSTRUCTIONS_LITE,
    INSTRUCTIONS_ROBOT,
    MEMORY_HINT,
    PROFILE_HEADER,
    TODAY_HEADER,
    WRITTEN_MARK,
    app_instructions,
    apps_block_lite,
    apps_direct_line,
    lite_app_block,
    turn_context,
)
from .tool_offer import TOOL_NAMES, menu_instructions, robot_enabled, tools_for

PROMPT_CACHE_KEY = "eve-telegram"  # every turn shares one prefix: route them to the same cache
anthropic_responses.CACHE_HOURLY.add(PROMPT_CACHE_KEY)
MAX_OUTPUT_TOKENS = 1200

NO_CREDIT_STATUS = 402        # OpenRouter's answer to a call the key has no credit for ("Payment Required")
KEY_REJECTED_STATUS = 401     # OpenRouter's answer when the key is gone or revoked ("Unauthorized")


def _model_http_status(error: BaseException, want: int) -> bool:
    """Whether ``error`` (or one it was raised from) carries HTTP ``want`` from the model call: the OpenAI SDK's
    APIStatusError keeps it on ``status_code``, an httpx error on its ``response``."""
    seen: set[int] = set()
    e: Optional[BaseException] = error
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        status = getattr(e, "status_code", None)
        if status is None:
            status = getattr(getattr(e, "response", None), "status_code", None)
        if status == want:
            return True
        e = e.__cause__ or e.__context__
    return False


def no_credit(error: BaseException) -> bool:
    """Whether a model call failed for want of credit: HTTP 402, on the error or one it was raised from."""
    return _model_http_status(error, NO_CREDIT_STATUS)


def key_rejected(error: BaseException) -> bool:
    """Whether a model call failed because OpenRouter turned the key down: HTTP 401. In eve lite the key was minted
    by the OAuth sign-in, so the fix is to sign in again, not to touch a file (LITE_KEY_REJECTED_LINE)."""
    return _model_http_status(error, KEY_REJECTED_STATUS)


def graded(payload: dict[str, Any], config: TelegramConfig, grade: str) -> dict[str, Any]:
    """One round's request as the app's speed dial grades it. "auto" (and anything else): the payload as it is.
    "instant": the chat's model at low effort, think_hard not offered. "think": the app's think model and effort.
    The instructions and the other tools stay, so the cached prefix is the chat's own."""
    if grade == "instant":
        return {**payload, "model": config.model, "reasoning": {"effort": "low"},
                "tools": [t for t in payload.get("tools") or [] if t.get("name") != "think_hard"]}
    if grade == "think":
        return {**payload, "model": config.app_think_model, "reasoning": {"effort": config.app_think_effort}}
    return payload


def with_turn_context(items: list[dict[str, Any]], context: str) -> list[dict[str, Any]]:
    """`items` with the developer note put right before the newest user message (after everything when
    there is none). The note changes every turn, so it sits after the history, where it costs the cache
    nothing; the model still reads it next to what it answers."""
    if not context:
        return list(items)
    note = message_item("developer", context)
    for i in range(len(items) - 1, -1, -1):
        item = items[i]
        if isinstance(item, dict) and item.get("type") == "message" and item.get("role") == "user":
            return items[:i] + [note] + items[i:]
    return list(items) + [note]


def with_after_tool(payload: dict[str, Any], text: str) -> dict[str, Any]:
    """``payload`` with ``text`` as one developer message after its last item, when that item is a tool's result (a
    round that answers a tool call); ``payload`` itself otherwise, or with no ``text``. The line is the last thing the
    model reads before it writes, and it follows the newest result in every such round, so nothing before it in the
    request changes and the cached prefix is the turn's own."""
    items = payload.get("input")
    if not text or not isinstance(items, list) or not items:
        return payload
    last = items[-1]
    if not (isinstance(last, dict) and last.get("type") == "function_call_output"):
        return payload
    return {**payload, "input": [*items, message_item("developer", text)]}


def split_for_call(text: str) -> tuple[str, str]:
    """(what to say, what to text) for a reply on a phone call: the words before a line of just WRITTEN_MARK are
    said, what follows is texted, and every link is texted too (a link read aloud is no use)."""
    head, _, written = (text or "").partition(WRITTEN_MARK)
    spoken, written = head.strip(), written.strip()
    links = [u.rstrip(").,;") for u in re.findall(r"https?://\S+", spoken)]
    extra = [u for u in links if u not in written]
    return spoken, "\n".join(x for x in (written, *extra) if x)


class SentenceStream:
    """A streamed reply into sentences: each finished sentence goes to ``say`` while the rest is still being
    written. The written part (after WRITTEN_MARK) is never said."""

    def __init__(self, say: Callable[[str], None], min_chars: int = 12) -> None:
        self.say, self.min_chars = say, min_chars
        self.text = ""
        self._buf = ""
        self._stopped = False

    def feed(self, delta: str) -> None:
        self.text += delta
        if self._stopped:
            return
        self._buf += delta
        if WRITTEN_MARK in self._buf:
            self._emit(self._buf.split(WRITTEN_MARK, 1)[0])
            self._buf, self._stopped = "", True
            return
        cut = -1
        for m in re.finditer(r"[.!?](?:\s)|\n", self._buf):
            if m.end() >= self.min_chars:
                cut = m.end()
        if cut > 0:
            self._emit(self._buf[:cut])
            self._buf = self._buf[cut:]

    def flush(self) -> None:
        if not self._stopped:
            self._emit(self._buf)
        self._buf = ""

    def _emit(self, piece: str) -> None:
        if piece.strip():
            self.say(piece.strip())


def call_names(calls: Sequence[dict[str, Any]]) -> str:
    """The tools of one round, for the log: names only, and a multi-execute's slugs (never arguments, which can
    hold mail text). The office-hours turns of 2026-09-30 had to be read back from Composio's own log."""
    out = []
    for c in calls:
        name = str(c.get("name") or "?")
        if name == composio_tools.MULTI_EXECUTE:
            slugs = [str(t.get("tool_slug") or "?") for t in composio_tools._multi_execute_tools(c.get("args") or {})]
            name += "[" + ",".join(slugs) + "]"
        elif name == apps_mcp.OPEN_TOOL:
            # the apps list (2026-10-04, several apps in one call) and the older single app, both logged
            args = c.get("args") or {}
            raw = args.get("apps")
            apps = [raw] if isinstance(raw, str) else list(raw) if isinstance(raw, (list, tuple)) else []
            if args.get("app"):
                apps.append(args["app"])
            name += "[" + (",".join(str(a) for a in apps) or "?") + "]"
        out.append(name)
    return ", ".join(out)


def request(config: TelegramConfig, items: list[dict[str, Any]], brief: str = "",
            profile: str = "", app_tools: Sequence[dict[str, Any]] = (), vault: bool = False, *,
            today: str = "", memory_tools: Sequence[dict[str, Any]] = (),
            context: Optional[str] = None, watch_tools: Sequence[dict[str, Any]] = (),
            watch_block: str = "", direct_apps: Sequence[str] = (), lent_block: str = "",
            app_block: str = "", recall: str = "",
            chat_tools: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    """The exact Responses body. Stateless: ``store=False`` and the turn's own items sent back each round
    (with the model's reasoning as ``encrypted_content``), so nothing the owner texted is kept on OpenAI's
    side and no ``previous_response_id`` is needed.

    Ordered for the prompt cache, most stable first (owner, 2026-09-23): the instructions are INSTRUCTIONS,
    what eve runs on (``config.about``, self_context.py: fixed from boot to restart, so it is part of the
    stable prefix; 2026-09-29), ``recall`` (recall_line: what the model knows of earlier messages, fixed per
    install), the profile (with a Memory lent), the second brain, the apps, then ``today`` (the day's transcript, which
    only grows). What changes every turn — the clock and the opening ``brief`` — is not in them: it
    is one developer message right before the newest user message (``turn_context``; pass ``context`` to
    keep it identical across the rounds of one turn). Before, the clock sat in the middle of the
    instructions and every text paid for the whole prompt again. With no Memory lent the instructions are
    INSTRUCTIONS, ``config.about`` and ``recall`` only.

    ``app_block``: a turn from the Eve Link app (link_chat.app_block: OpenUI Lang's component guide and the line
    saying the app renders it). Before ``today``, which grows every turn, so consecutive app turns keep it in the
    cached prefix; a Telegram turn has none, and its instructions are exactly what they were. An app turn also reads
    ``APP_STYLE`` in place of the texting style (``app_instructions``), which forbids the lists the app draws.

    eve lite (``_lite``): INSTRUCTIONS_LITE, with APP_STYLE_LITE for an app turn; the app block names eve's web app
    (``lite_app_block``); the apps block names no app (``apps_block_lite``); the recall paragraph's notes are the
    quiet spells alone (``_RECALL_NOTES_LITE``); the tools are eve lite's (``tools_for``), so the second brain's
    block, whose tools eve lite does not have, is never added. Everything else is built as for full eve, in the
    same order."""
    tools = tools_for(config, memory_tools, app_tools, vault, watch_tools, chat_tools)
    lite = _lite()
    if lite:
        instructions = INSTRUCTIONS_LITE
        if app_block:
            app_block = lite_app_block(app_block)
            instructions = instructions.replace(_TEXT_STYLE_LITE, APP_STYLE_LITE)
        recall = recall.replace(_RECALL_NOTES, _RECALL_NOTES_LITE)     # no agent's hand-off notes in lite
    else:
        instructions = INSTRUCTIONS_ROBOT if robot_enabled() else INSTRUCTIONS
        if menu_tools.enabled():
            instructions = menu_instructions(instructions)  # the screen and the files are their own tools' (switch on)
        if app_block:
            instructions = app_instructions(instructions)     # the app draws lists and tables (APP_STYLE)
    if app_block:
        from ..link.link_chat import card_words

        instructions = card_words(instructions)            # the app style names the block this engine writes
    instructions += config.about + recall
    if profile:
        instructions += PROFILE_HEADER + "\n" + profile
    elif memory_tools:
        instructions += MEMORY_HINT
    if vault and not lite:
        instructions += "\n\n" + second_brain.INSTRUCTIONS_BLOCK
    if watch_block:
        instructions += "\n\n" + watch_block
    if lent_block:
        # the routed toolsets' instructions (2026-10-05): after every block that holds still, so a toolset opened
        # by this turn's words, or mid-turn, keeps the longest cached prefix it can
        instructions += "\n\n" + lent_block
    if any(str(t.get("name", "")).startswith("COMPOSIO_") for t in app_tools):
        if lite:
            # from the names the bridge lists, and web_search only when this turn offers it
            instructions += apps_block_lite([str(t.get("name", "")) for t in app_tools],
                                            web=websearch.TOOL_NAME in offered_names(tools))
        else:
            rest = APPS_BLOCK_REST if websearch.tools_for(config.search) else APPS_BLOCK_REST_NO_WEB
            instructions += APPS_BLOCK + apps_direct_line(direct_apps) + rest
    if app_block:
        instructions += "\n\n" + app_block
    if today:
        instructions += TODAY_HEADER + today
    note = context if context is not None else turn_context(brief)
    return {
        "model": config.model,
        "instructions": instructions,
        "input": with_turn_context(items, note),
        "tools": tools,
        "tool_choice": "auto",
        "parallel_tool_calls": False,
        "reasoning": {"effort": config.effort},
        "include": ["reasoning.encrypted_content"],
        "max_output_tokens": MAX_OUTPUT_TOKENS,
        "truncation": "auto",
        "store": False,
        "prompt_cache_key": PROMPT_CACHE_KEY,
    }


def message_item(role: str, text: str) -> dict[str, Any]:
    kind = "output_text" if role == "assistant" else "input_text"
    return {"type": "message", "role": role, "content": [{"type": kind, "text": text}]}


# Empty markdown links, which the hosted web search's citations can leave in a reply (live, 2026-09-24
# 23:35:17: "([]())" reached the phone). A group in parentheses holding only links with no label goes whole,
# with the space before it; a link with no label goes; a label with no address stays as plain words.
_CODE_SPAN = re.compile(r"(```.*?```|`[^`\n]*`)", re.S)
_EMPTY_LINK_GROUP = re.compile(r"[ \t]*\(\s*\[\s*\]\([^)]*\)(?:\s*[,;]?\s*\[\s*\]\([^)]*\))*\s*\)")
_UNLABELLED_LINK = re.compile(r"[ \t]*\[\s*\]\([^)]*\)")
_ADDRESSLESS_LINK = re.compile(r"\[([^\]\n]+)\]\(\s*\)")


def _repair_cards(text: str) -> str:
    """link_chat.repair_cards for a reply that holds a json-render block (an app turn's); any other text as it is,
    without loading link_chat."""
    if "```json-render" not in text:
        return text
    from ..link.link_chat import repair_cards

    return repair_cards(text)


def strip_empty_links(text: str) -> str:
    """`text` without empty markdown links ("([]())", "[](url)", "[label]()" → "label"). Code spans and
    fenced blocks are left exactly as written: there "[]()" may be code."""
    parts = _CODE_SPAN.split(text)
    for i in range(0, len(parts), 2):                      # the even parts are prose, the odd ones code
        prose = _EMPTY_LINK_GROUP.sub("", parts[i])
        prose = _UNLABELLED_LINK.sub("", prose)
        parts[i] = _ADDRESSLESS_LINK.sub(r"\1", prose)
    return "".join(parts)


def offered_names(tools: Sequence[dict[str, Any]]) -> list[str]:
    """The callable names in a request's tools, in order (a hosted tool without a name is left out)."""
    return [str(t["name"]) for t in tools if isinstance(t, dict) and t.get("name")]


class AllowedNames(set):
    """A turn's callable tool names: the offered ones, plus any name ``owns`` claims (apps_mcp.AppsBridge.owns: a
    tool of a direct app that is up but not opened this turn, or one it lacks). Before 2026-10-04 a call to
    calendar__list_events on "what's next today?" (no app word, so the calendar was not opened) failed the whole
    turn with FAILED_LINE; now it reaches _direct_tool, which opens the app or answers with its real tools."""

    def __init__(self, names: Collection[str] = (), owns: Optional[Callable[[str], bool]] = None) -> None:
        super().__init__(names)
        self._owns = owns

    def __contains__(self, name: object) -> bool:
        if super().__contains__(name):
            return True
        return isinstance(name, str) and self._owns is not None and bool(self._owns(name))


def parse_response(response: Any, allowed: Collection[str] = (), *,
                   keep_unknown: bool = False) -> tuple[list[dict[str, Any]], str, list[dict[str, Any]]]:
    """→ (function calls, text, items to send back next round). Raises on a reply the loop cannot read.
    `allowed` names the lent tools (the apps') this turn offered beside TOOL_NAMES. A call to any other name
    raises, unless `keep_unknown`: then it is kept with ``"unknown": True`` and the turn answers it with a
    refusal (_think; review, 2026-10-05: one wrong name threw away a whole rundown's reads). A name that is
    empty or not a string is unknown too, kept as "" (Lean RoutedTurn P1, 2026-10-05)."""
    if not isinstance(response, dict) or not isinstance(response.get("output"), list):
        raise RuntimeError("malformed Responses API reply")
    calls: list[dict[str, Any]] = []
    texts: list[str] = []
    carry: list[dict[str, Any]] = []
    for item in response["output"]:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "function_call":
            raw_name = item.get("name")
            name = raw_name if isinstance(raw_name, str) else ""   # a blank or non-string name is unknown too
            unknown = not name or (name not in TOOL_NAMES and name not in allowed)
            if unknown and not keep_unknown:
                raise RuntimeError(f"unexpected function call {raw_name!r}")
            try:
                args = json.loads(item.get("arguments") or "{}")
            except ValueError as e:
                raise RuntimeError("function call arguments are not JSON") from e
            if not isinstance(args, dict):
                raise RuntimeError("function call arguments must be an object")
            calls.append({"name": name, "call_id": item["call_id"], "args": args, **({"unknown": True} if unknown else {})})
            carry.append(item)
        elif kind == "reasoning":
            carry.append(item)                   # its encrypted_content is what makes the next round stateless
        elif kind == "message":
            for part in item.get("content") or []:
                if part.get("type") == "output_text" and part.get("text"):
                    texts.append(strip_empty_links(_repair_cards(part["text"])))
                elif part.get("type") == "refusal":
                    texts.append(part.get("refusal") or "I can't do that.")
    return calls, "\n".join(t.strip() for t in texts if t.strip()), carry


Create = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
