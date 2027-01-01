"""A Responses API request, answered by Anthropic's own Messages API.

Owner, 2026-12-10: "hope ur using anthropic key for this" / "not open router" / "all anthropic and open ai go
directly to their respective keys, hard rule". eve's chat is written against the Responses API (telegram.request:
instructions, input items, function tools, a reasoning effort), and Anthropic has no Responses API. Until this day a
Claude model on that path went to OpenRouter, which translated. Now the translation is here, and the call goes to
api.anthropic.com on ``ANTHROPIC_API_KEY`` through the anthropic SDK (openrouter.anthropic_client).

``create`` and ``stream`` take the Responses body the chat builds and return the Responses dict it reads
(telegram.parse_response), so no caller changes. computer_agent.make_response_creator and make_stream_creator send a
Claude model here when ``openrouter.anthropic_key()`` is set (``wanted``).

What is translated:

* ``instructions`` → the top-level ``system``. A developer message that sits before a user message (the turn's clock
  and brief, telegram.with_turn_context) is added to ``system`` after the cached part; a developer message after a
  tool's result (telegram.with_after_tool) is a mid-conversation ``system`` message, in its own place.
* input items → messages: text, pictures (``input_image``) and PDFs (``input_file``); ``function_call`` →
  ``tool_use``; ``function_call_output`` → ``tool_result``; a ``reasoning`` item this module wrote → the model's own
  thinking block, unchanged (``_MARK``). Another provider's reasoning item is left out: Claude cannot read it.
* function tools → tools with ``input_schema``; ``parallel_tool_calls: False`` → ``disable_parallel_tool_use``;
  ``tool_choice`` "none" stays, anything else is "auto" (the current models refuse a forced call).
* ``reasoning.effort`` → ``output_config.effort``; ``text.format`` json_schema → ``output_config.format``.
* The reply → ``output`` items (reasoning, message, function_call) and ``usage`` in the Responses shape, with
  Anthropic's own usage under ``usage["anthropic"]`` for the spend ledger (pricing.estimate_anthropic_cost).

Thinking is adaptive (the current models refuse "disabled"); the effort is the caller's. The chat changes its system
prompt and tools inside a turn (a toolset opened mid-turn), which Anthropic's history check refuses for a replayed
thinking block, so the request asks for such a block to be dropped instead (``BINDING_BETA``). A policy decline is
retried once by Anthropic on its fallback model (``FALLBACK_BETA``); a decline that stays is a ``refusal`` part,
which the chat already reads.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import re
import uuid
from typing import Any, Callable, Optional

from . import openrouter

log = logging.getLogger(__name__)

PROVIDER = "anthropic"                   # the spend ledger's provider name for these calls
_MARK = "anthropic-thinking:"            # a reasoning item's encrypted_content that holds a thinking block, as JSON
BINDING_BETA = "thinking-binding-controls-2026-08-01"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models whose thinking blocks are bound to the conversation (so the drop setting applies), and models Anthropic
# retries on a fallback after a decline. Matched on Anthropic's own id.
_BOUND = re.compile(r"^claude-(?:sonnet-5-5|opus-5-5|haiku-5-5|fable-5-[12]|mythos-5-[12])$")
_FALLBACK = re.compile(r"^claude-(?:sonnet-5-5|opus-5-5|opus-5|fable-5(?:-[12])?)$")
_ADAPTIVE = re.compile(r"^claude-(?:sonnet|opus|haiku|fable|mythos)-5")
_EFFORTS = {"none": "low", "minimal": "low", "low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh",
            "max": "max"}
# max_tokens counts the model's thinking too; a Responses caller's max_output_tokens was written for the words alone.
THINKING_HEADROOM = 2048
DEFAULT_MAX_TOKENS = 16000
REFUSAL_LINE = "I can't help with that."
TIMEOUT_S = 120.0
# Text that starts the part of a caller's instructions that changes within the hour (telegram.py adds its own).
CACHE_SPLITS: set[str] = set()
# Callers (by their ``prompt_cache_key``) whose instructions hold still for an hour when no split is in them: the chat's
# have none while nothing was said today, which is the quiet spell an hour's entry is for (model_call.py adds it).
CACHE_HOURLY: set[str] = set()
# Whether a tool's name is one that comes and goes between turns (a toolset opened for one turn). Callers keep those
# last in the list, and the tools before the first of them are cached by themselves (inlet_offer.py adds the chat's).
CACHE_TOOL_TAILS: list[Callable[[str], bool]] = []
_warned = False


def wanted(request: dict[str, Any], env: Any = None) -> bool:
    """Whether this Responses request goes to Anthropic: a Claude model, and the Anthropic key in use."""
    name = request.get("model") if isinstance(request, dict) else None
    if not (isinstance(name, str) and openrouter.is_claude(name) and openrouter.anthropic_key(env)):
        return False
    if importlib.util.find_spec("anthropic") is None:
        global _warned
        if not _warned:
            _warned = True
            log.warning("anthropic: the anthropic SDK is not installed, so Claude goes through OpenRouter; "
                        "run `uv sync` in bridge/")
        return False
    return True


def _text(part: dict[str, Any]) -> str:
    v = part.get("text")
    return v if isinstance(v, str) else ""


def _picture(part: dict[str, Any]) -> Optional[dict[str, Any]]:
    url = part.get("image_url")
    if isinstance(url, dict):
        url = url.get("url")
    if not isinstance(url, str) or not url:
        return None
    m = re.match(r"^data:([\w.+-]+/[\w.+-]+);base64,(.*)$", url, re.S)
    if m:
        return {"type": "image", "source": {"type": "base64", "media_type": m.group(1), "data": m.group(2)}}
    return {"type": "image", "source": {"type": "url", "url": url}}


def _file(part: dict[str, Any]) -> dict[str, Any]:
    data = part.get("file_data")
    name = str(part.get("filename") or "file")
    if isinstance(data, str):
        m = re.match(r"^data:application/pdf;base64,(.*)$", data, re.S)
        if m:
            return {"type": "document", "title": name,
                    "source": {"type": "base64", "media_type": "application/pdf", "data": m.group(1)}}
    return {"type": "text", "text": f"(The attached file \"{name}\" is of a kind that cannot be read here.)"}


def _parts(content: Any) -> list[dict[str, Any]]:
    """A Responses message's content → Messages content blocks."""
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    out: list[dict[str, Any]] = []
    for part in content if isinstance(content, list) else []:
        if not isinstance(part, dict):
            continue
        kind = part.get("type")
        if kind in ("input_text", "output_text", "text"):
            if _text(part):
                out.append({"type": "text", "text": _text(part)})
        elif kind == "input_image":
            block = _picture(part)
            if block:
                out.append(block)
        elif kind == "input_file":
            out.append(_file(part))
        elif kind == "refusal" and isinstance(part.get("refusal"), str) and part["refusal"]:
            out.append({"type": "text", "text": part["refusal"]})
    return out


def _words(content: Any) -> str:
    return "\n\n".join(b["text"] for b in _parts(content) if b.get("type") == "text")


def _result(output: Any) -> Any:
    """A function_call_output's output → a tool_result's content."""
    if isinstance(output, str):
        return output or "(no output)"
    if isinstance(output, list):
        return _parts(output) or "(no output)"
    return json.dumps(output, ensure_ascii=False, default=str)


def _thinking(item: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The thinking block a reasoning item of ours holds, or None (another provider's reasoning)."""
    raw = item.get("encrypted_content")
    if not (isinstance(raw, str) and raw.startswith(_MARK)):
        return None
    try:
        block = json.loads(raw[len(_MARK):])
    except ValueError:
        return None
    return block if isinstance(block, dict) and block.get("type") in ("thinking", "redacted_thinking") else None


def _is_system(item: Any) -> bool:
    return isinstance(item, dict) and item.get("type", "message") == "message" and item.get("role") in ("developer", "system")


def messages(items: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """Responses input items → (Messages ``messages``, the notes that belong in the top-level system)."""
    if isinstance(items, str):
        return [{"role": "user", "content": items}], []
    out: list[dict[str, Any]] = []
    notes: list[str] = []
    items = [i for i in (items if isinstance(items, list) else []) if isinstance(i, dict)]

    def add(role: str, blocks: list[dict[str, Any]]) -> None:
        if not blocks:
            return
        if out and out[-1]["role"] == role and isinstance(out[-1]["content"], list):
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    for i, item in enumerate(items):
        kind = item.get("type", "message")
        if _is_system(item):
            text = _words(item.get("content"))
            if not text:
                continue
            nxt = next((n for n in items[i + 1:] if not _is_system(n)), None)
            before_assistant = nxt is None or nxt.get("type") in ("function_call", "reasoning") or (
                nxt.get("type", "message") == "message" and nxt.get("role") == "assistant")
            if out and out[-1]["role"] == "user" and before_assistant:
                out.append({"role": "system", "content": text})      # in its own place: after a result, before Claude
            else:
                notes.append(text)
        elif kind == "message":
            role = "assistant" if item.get("role") == "assistant" else "user"
            add(role, _parts(item.get("content")))
        elif kind == "function_call":
            try:
                args = json.loads(item.get("arguments") or "{}")
            except ValueError:
                args = {}
            add("assistant", [{"type": "tool_use", "id": str(item.get("call_id") or item.get("id") or ""),
                               "name": str(item.get("name") or ""), "input": args if isinstance(args, dict) else {}}])
        elif kind == "function_call_output":
            add("user", [{"type": "tool_result", "tool_use_id": str(item.get("call_id") or ""),
                          "content": _result(item.get("output"))}])
        elif kind == "reasoning":
            block = _thinking(item)
            if block is not None:
                add("assistant", [block])
    if not out or out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": [{"type": "text", "text": "(no message)"}]})
    return out, notes


def tools(listed: Any) -> list[dict[str, Any]]:
    """Responses function tools → Messages tools. A tool of another kind (a provider's hosted tool) is left out."""
    out: list[dict[str, Any]] = []
    for tool in listed if isinstance(listed, list) else []:
        if not isinstance(tool, dict) or tool.get("type", "function") != "function":
            continue
        fn = tool.get("function") if isinstance(tool.get("function"), dict) else tool
        name = fn.get("name")
        if not isinstance(name, str) or not name:
            continue
        schema = fn.get("parameters")
        out.append({"name": name, "description": str(fn.get("description") or ""),
                    "input_schema": schema if isinstance(schema, dict) else {"type": "object", "properties": {}}})
    # Tools are the first thing in the cached prefix, so a turn that opens one more toolset misses the whole of it.
    # A mark before the first tool that comes and goes keeps every tool ahead of it cached for such a turn too.
    tail = next((i for i, t in enumerate(out) if any(changes(t["name"]) for changes in CACHE_TOOL_TAILS)), 0)
    if tail > 0:
        out[tail - 1]["cache_control"] = {"type": "ephemeral", "ttl": "1h"}
    return out


def stable_end(instructions: str) -> int:
    """Where the part of the instructions that changes within the hour starts (the last ``CACHE_SPLITS`` marker), or
    -1 when none of them is there."""
    return max((instructions.rfind(m) for m in CACHE_SPLITS if m), default=-1)


def system_blocks(instructions: Any, notes: list[str], *, hourly: bool = False) -> list[dict[str, Any]]:
    """The top-level system: the instructions, cached, then the turn's notes, which change every turn.

    The instructions are cut at the last ``CACHE_SPLITS`` marker in them (the chat's "today" block, which grows all
    day). What is before it holds still from one turn to the next and is cached for an hour: the owner texts in
    bursts minutes apart, and an hour's entry costs twice a plain read once, then a twentieth of it each turn.
    What is after it is cached for five minutes, which covers the rounds of one turn. With no marker in them, all of
    the instructions are cached: for an hour when ``hourly`` (the caller is one of ``CACHE_HOURLY``), else five minutes."""
    hour = {"type": "ephemeral", "ttl": "1h"}
    blocks: list[dict[str, Any]] = []
    if isinstance(instructions, str) and instructions:
        cut = stable_end(instructions)
        if cut > 0:
            blocks.append({"type": "text", "text": instructions[:cut], "cache_control": hour})
            blocks.append({"type": "text", "text": instructions[cut:], "cache_control": {"type": "ephemeral"}})
        else:
            blocks.append({"type": "text", "text": instructions,
                           "cache_control": hour if hourly else {"type": "ephemeral"}})
    blocks.extend({"type": "text", "text": n} for n in notes)
    return blocks


def body(request: dict[str, Any]) -> dict[str, Any]:
    """The Messages API arguments for a Responses request (``betas`` included: the call is beta.messages)."""
    model = openrouter.anthropic_model(openrouter.model(str(request.get("model") or "")))
    msgs, notes = messages(request.get("input"))
    cap = request.get("max_output_tokens")
    if isinstance(cap, int) and not isinstance(cap, bool) and cap > 0:
        max_tokens = cap + THINKING_HEADROOM if cap >= 256 else cap
    elif cap == 0 and not isinstance(cap, bool):
        max_tokens = 0                               # a cache warm-up: the prompt is read and nothing is written
    else:
        max_tokens = DEFAULT_MAX_TOKENS
    out: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "messages": msgs}
    system = system_blocks(request.get("instructions"), notes,
                           hourly=request.get("prompt_cache_key") in CACHE_HOURLY)
    if system:
        out["system"] = system
    betas: list[str] = []
    config: dict[str, Any] = {}
    reasoning = request.get("reasoning")
    effort = _EFFORTS.get(str(reasoning.get("effort") or "").lower()) if isinstance(reasoning, dict) else None
    if _ADAPTIVE.match(model):
        if effort:
            config["effort"] = effort
        thinking: dict[str, Any] = {"type": "adaptive"}
        if _BOUND.match(model):
            thinking["block_binding"] = {"prefix_mismatch_behavior": "drop_block"}
            betas.append(BINDING_BETA)
        out["thinking"] = thinking
    if _FALLBACK.match(model):
        out["fallbacks"] = "default"
        betas.append(FALLBACK_BETA)
    fmt = (request.get("text") or {}).get("format") if isinstance(request.get("text"), dict) else None
    if isinstance(fmt, dict) and fmt.get("type") == "json_schema" and isinstance(fmt.get("schema"), dict):
        config["format"] = {"type": "json_schema", "schema": fmt["schema"]}
    if config:
        out["output_config"] = config
    offered = tools(request.get("tools"))
    if offered:
        out["tools"] = offered
        choice: dict[str, Any] = {"type": "none"} if request.get("tool_choice") == "none" else {"type": "auto"}
        if choice["type"] == "auto" and request.get("parallel_tool_calls") is False:
            choice["disable_parallel_tool_use"] = True
        out["tool_choice"] = choice
    if betas:
        out["betas"] = betas
    return out


def _dump(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump(exclude_none=True) if callable(dump) else {}


def _count(usage: dict[str, Any], name: str) -> int:
    v = usage.get(name)
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def response(message: Any, request: dict[str, Any]) -> dict[str, Any]:
    """A Messages reply → the Responses dict the chat reads."""
    msg = _dump(message)
    output: list[dict[str, Any]] = []
    texts: list[str] = []

    def flush() -> None:
        if texts:
            output.append({"type": "message", "id": "msg_" + uuid.uuid4().hex[:24], "role": "assistant",
                           "status": "completed",
                           "content": [{"type": "output_text", "text": "".join(texts), "annotations": []}]})
            texts.clear()

    for block in msg.get("content") or []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            if isinstance(block.get("text"), str):
                texts.append(block["text"])
        elif kind in ("thinking", "redacted_thinking"):
            flush()
            output.append({"type": "reasoning", "id": "rs_" + uuid.uuid4().hex[:24], "summary": [],
                           "encrypted_content": _MARK + json.dumps(block, ensure_ascii=False)})
        elif kind == "tool_use":
            flush()
            call_id = str(block.get("id") or "")
            output.append({"type": "function_call", "id": "fc_" + call_id, "call_id": call_id, "status": "completed",
                           "name": str(block.get("name") or ""),
                           "arguments": json.dumps(block.get("input") if isinstance(block.get("input"), dict) else {},
                                                   ensure_ascii=False)})
    flush()
    stop = msg.get("stop_reason")
    if stop == "refusal" and not any(i["type"] in ("message", "function_call") for i in output):
        output.append({"type": "message", "id": "msg_" + uuid.uuid4().hex[:24], "role": "assistant",
                       "status": "completed", "content": [{"type": "refusal", "refusal": REFUSAL_LINE}]})
    native = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
    read, wrote = _count(native, "cache_read_input_tokens"), _count(native, "cache_creation_input_tokens")
    fresh, written = _count(native, "input_tokens"), _count(native, "output_tokens")
    out: dict[str, Any] = {
        "id": str(msg.get("id") or ""), "object": "response", "provider": PROVIDER,
        "model": str(request.get("model") or msg.get("model") or ""),
        "served_by": str(msg.get("model") or ""),
        "status": "incomplete" if stop == "max_tokens" else "completed",
        "output": output,
        "usage": {"input_tokens": fresh + read + wrote, "input_tokens_details": {"cached_tokens": read},
                  "output_tokens": written, "total_tokens": fresh + read + wrote + written, "anthropic": native},
    }
    if stop == "max_tokens":
        out["incomplete_details"] = {"reason": "max_output_tokens"}
    dropped = [t for t in msg.get("input_transformations") or [] if isinstance(t, dict)]
    if dropped:
        log.info("anthropic: %d thinking block(s) not replayed (%s)", len(dropped),
                 ", ".join(sorted({str(t.get("reason") or t.get("type") or "?") for t in dropped})))
    return out


class Client:
    """One anthropic SDK client per event loop (its connections belong to the loop that made them)."""

    def __init__(self, factory: Optional[Callable[[], Any]] = None) -> None:
        self._factory = factory or (lambda: openrouter.anthropic_client(timeout=TIMEOUT_S))
        self._made: dict[int, Any] = {}

    def get(self) -> Any:
        loop = id(asyncio.get_running_loop())
        if loop not in self._made:
            self._made = {loop: self._factory()}
        return self._made[loop]


async def create(request: dict[str, Any], client: Any) -> dict[str, Any]:
    """The request, answered in one piece."""
    return response(await client.beta.messages.create(**body(request)), request)


async def stream(request: dict[str, Any], on_text: Callable[[str], None], client: Any) -> dict[str, Any]:
    """The request, with each piece of the reply's text handed to ``on_text`` as it is written."""
    async with client.beta.messages.stream(**body(request)) as s:
        async for piece in s.text_stream:
            if piece:
                on_text(piece)
        final = await s.get_final_message()
    return response(final, request)
