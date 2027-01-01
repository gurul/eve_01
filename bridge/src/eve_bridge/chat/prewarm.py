"""Warming the chat model's prompt cache before the owner sends (docs/app-chat.md, "Warm before you send").

The chat's prompt is about 42k tokens, and the first turn after a quiet spell pays to read all of it. When the owner
opens the app's composer, the phone asks for a warm-up (``POST /api/link/warm``, link_chat.py), and the chat's prompt
is sent once with nothing to answer, so the turn that follows finds it cached (telegram._warm).

This module is the policy and its bookkeeping, pure: which models have a cache to warm, how long an entry lasts, and
which prompts are warm now. A warm-up never carries the draft (the phone does not send it), never offers a reply, and
never runs a tool: its response is dropped unread.

``EVE_PREWARM=0`` turns the app's warm-ups off. A phone call's (telegram._warm, since 2026-09-25) are not affected.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Optional

from ..models import anthropic_responses, openrouter

ENV = "EVE_PREWARM"
# The instructions before the "today" block, and the tools, are cached for an hour on Anthropic
# (anthropic_responses.system_blocks). Counted from the start of the last call that read them, so a little less.
CLAUDE_SECS = 55 * 60.0
# OpenAI caches by itself and keeps an idle prefix for 5 to 10 minutes: the short end.
OPENAI_SECS = 4.5 * 60.0
RETRY_SECS = 5 * 60.0                 # after a warm-up fails, before another is tried
NO_ANSWER_TOKENS = 0                  # Anthropic reads the prompt into its cache and writes nothing back
FEWEST_TOKENS = 16                    # the Responses API's least
_KEPT = 32                            # prompts remembered, newest last


def enabled(environ: Any = None) -> bool:
    env = os.environ if environ is None else environ
    return str(env.get(ENV) or "").strip().lower() not in ("0", "false", "no", "off")


def lifetime(model: str) -> float:
    """Seconds a cached prompt of this model lasts unused; 0 for a model whose cache the chat cannot warm. Claude
    through OpenRouter is one: that request marks nothing to cache (only anthropic_responses does)."""
    if anthropic_responses.wanted({"model": model}):
        return CLAUDE_SECS
    return OPENAI_SECS if openrouter.is_openai(model) else 0.0


def prefix_key(payload: dict[str, Any]) -> str:
    """The part of a request that is the same from one turn to the next, as a hash: the model, its effort, the tools
    and the instructions before the day's transcript. Two requests share a cached prefix when their keys match. An
    edited profile, a restart on new code or a toolset opened for one turn is another key."""
    text = str(payload.get("instructions") or "")
    cut = anthropic_responses.stable_end(text)
    effort = (payload.get("reasoning") or {}).get("effort")
    whole = json.dumps([payload.get("model"), effort, payload.get("tools"), text[:cut] if cut > 0 else text],
                       ensure_ascii=False, default=str)
    return hashlib.sha256(whole.encode("utf-8", "replace")).hexdigest()


class Prewarm:
    """Which prompts are cached now, from the model calls the chat made. Times are wall-clock: a Mac asleep does not
    count on the monotonic clock, and the cache expires all the same."""

    def __init__(self) -> None:
        self._read: dict[str, float] = {}            # key → when a call that read or wrote it started
        self._waiting: dict[str, float] = {}         # key → a finished warm-up no turn has used yet
        self._retry_at = 0.0
        self.calls = 0                               # model calls noted, to see whether one ran meanwhile
        self.no_answer = True                        # until Anthropic refuses a request for zero tokens

    def ready(self, now: float) -> bool:
        return now >= self._retry_at

    def fresh(self, payload: dict[str, Any], now: float) -> bool:
        """Whether a call read this request's prefix recently enough that it is still cached."""
        at = self._read.get(prefix_key(payload))
        return at is not None and 0 <= now - at < lifetime(str(payload.get("model") or ""))

    def called(self, payload: dict[str, Any], started: float) -> None:
        """A model call with this request came back: its prefix is cached from when it started."""
        self.calls += 1
        key = prefix_key(payload)
        self._read.pop(key, None)
        self._read[key] = started
        while len(self._read) > _KEPT:
            self._read.pop(next(iter(self._read)))

    def warmed(self, payload: dict[str, Any], started: float) -> None:
        self.called(payload, started)
        self._waiting[prefix_key(payload)] = started
        while len(self._waiting) > _KEPT:
            self._waiting.pop(next(iter(self._waiting)))

    def failed(self, now: float) -> None:
        self._retry_at = now + RETRY_SECS

    def claim(self, payload: dict[str, Any], now: float) -> bool:
        """Whether a turn's first call is the one a finished warm-up was for. Each warm-up is counted once."""
        at: Optional[float] = self._waiting.pop(prefix_key(payload), None)
        return at is not None and 0 <= now - at < lifetime(str(payload.get("model") or ""))
