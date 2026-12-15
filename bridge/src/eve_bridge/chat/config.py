"""Settings for the chat brain's door: which models it runs on, who may speak to it, and how long it waits.

``configured`` reads them from the environment (EVE_TELEGRAM*), and from eve lite's fixed setup when EVE_PROFILE=lite.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any

from ..services import websearch
from . import self_context

# One logger for the whole door, under the name its log lines have always had.
log = logging.getLogger("eve_bridge.chat.telegram")

TELEGRAM_DEFAULT = False            # ships off: no evaluation of the text brain exists yet
# The chat's model. Owner, 2026-12-10: "switch the general model from gpt luna to sonnet" (luna since 2026-09-24, when
# astra answered a tool turn in 39 s). Measured that day on the dev sets, Sonnet then Luna: cards 10/10 and 9/10
# (tools/openui_eval.py --engine json-render), tool routing 13/15 and 14/15 (tools/intent_eval.py intent_dev.json).
# The same day: "hope ur using anthropic key for this", "not open router": it is called on Anthropic's own API with
# ANTHROPIC_API_KEY (anthropic_responses.py), where the same two sets scored the same (10/10, 13/15).
# EVE_TELEGRAM_MODEL overrides.
DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_EFFORT = "low"              # a text is a chat turn; think_hard is there for the hard ones
EFFORTS = ("low", "medium", "high", "xhigh", "max")   # what gpt-6-astra accepts (probed 2026-09-21)
# Eve Link's speed dial (link_chat.py, owner 2026-10-08): how hard an app turn thinks. "auto" is the chat as it
# is; "instant" is the chat's model at low effort with no think_hard; "think" runs the whole turn on the app's
# think model (EVE_APP_THINK_MODEL at EVE_APP_THINK_EFFORT). Quick answers by code come first in each.
# An "auto" app turn is graded by Jev (grade_router.py, EVE_GRADE_ROUTER): graded think, it runs as "think";
# graded instant (or Jev erring, slow or off), it runs as "auto" always has. Telegram turns are never graded.
GRADES = ("auto", "instant", "think")
DEFAULT_APP_THINK_MODEL = "gpt-6.1-sol"
DEFAULT_APP_THINK_EFFORT = "medium"
DEFAULT_STALE_SECS = 120.0          # a message older than this when it arrives is a backlog, not a request
DEFAULT_ASK_TIMEOUT_SECS = 180.0    # a task's question waits this long (the voice waits 60: thumbs are slower)
DEFAULT_IDLE_CLOSE_SECS = 600.0     # a chat this quiet is over: its RAM history is cleared, its transcript closed
CHANNEL = "telegram"                # this door's name in the transcript (transcripts.CHANNELS)
DRAFTS_DEFAULT = True               # the "Thinking…" bubble (work_signs.py, DRAFT_REFRESH_SECS)


def _lite(environ: Any = None) -> bool:
    """eve lite (EVE_PROFILE=lite): every lite branch in this module asks here, for ``environ`` or the process's
    environment. profile.py is read when asked; with EVE_PROFILE unset this is False and no lite branch is taken."""
    from ..core import profile

    return profile.is_lite(environ)


@dataclass(frozen=True)
class TelegramConfig:
    enabled: bool = TELEGRAM_DEFAULT
    token: str = ""
    owner_ids: frozenset[int] = frozenset()
    model: str = DEFAULT_MODEL
    effort: str = DEFAULT_EFFORT
    app_think_model: str = DEFAULT_APP_THINK_MODEL     # an app turn graded "think" (GRADES)
    app_think_effort: str = DEFAULT_APP_THINK_EFFORT
    stale_secs: float = DEFAULT_STALE_SECS
    ask_timeout_secs: float = DEFAULT_ASK_TIMEOUT_SECS
    idle_close_secs: float = DEFAULT_IDLE_CLOSE_SECS
    # EVE_TELEGRAM=app (owner, 2026-10-08: "turn off telegram … it still exists but doesnt need data streamed
    # there"): the inlet stays as the brain of the Eve Link app, calls and the watcher, but Telegram is never
    # polled and nothing is sent to it (MutedBotApi). eve's lines land in the transcript, which the app shows.
    app_only: bool = False
    ask_permissions: bool = False          # the phone asks about Claude Code's tool calls: off (owner, 2026-09-21)
    drafts: bool = DRAFTS_DEFAULT          # "Thinking…" (sendMessageDraft) while a relayed Claude turn works
    search: websearch.SearchConfig = field(default_factory=websearch.SearchConfig)   # websearch.configured's engine
    # What eve runs on (self_context.py), filled by configured() at boot; "" in a hand-built config, and then the
    # instructions are what they were before it (owner, 2026-09-29: "proper context of itself").
    about: str = field(default="", compare=False)

    def __repr__(self) -> str:       # a config can end up in a log line or a traceback: never the token
        return (f"TelegramConfig(enabled={self.enabled}, token={'set' if self.token else 'unset'}, "
                f"owners={len(self.owner_ids)}, model={self.model!r}, effort={self.effort!r})")


def _owner_ids(raw: str) -> frozenset[int]:
    ids: set[int] = set()
    for piece in raw.replace(";", ",").split(","):
        piece = piece.strip()
        if not piece:
            continue
        if piece.isdigit() and int(piece) > 0:
            ids.add(int(piece))
        else:
            # A @username is not an identity: it can be changed and re-registered. Numbers only.
            log.warning("telegram: EVE_TELEGRAM_OWNER has an entry that is not a numeric user id; ignored")
    return frozenset(ids)


def configured(environ: Any = None) -> TelegramConfig:
    """``EVE_TELEGRAM=1`` turns it on, and only together with ``EVE_TELEGRAM_TOKEN`` and at
    least one numeric id in ``EVE_TELEGRAM_OWNER``. A door with no allowlist never opens.
    eve lite (EVE_PROFILE=lite in ``environ``) has a brain of its own (``_lite_configured``)."""
    env = os.environ if environ is None else environ
    if _lite(env):
        return _lite_configured(env)
    switch = (env.get("EVE_TELEGRAM") or ("1" if TELEGRAM_DEFAULT else "0")).strip().lower()
    app_only = switch == "app"
    wanted = app_only or switch in ("1", "true", "yes", "on")
    token = (env.get("EVE_TELEGRAM_TOKEN") or "").strip()
    owners = _owner_ids(env.get("EVE_TELEGRAM_OWNER") or "")
    model = (env.get("EVE_TELEGRAM_MODEL") or DEFAULT_MODEL).strip()
    effort = (env.get("EVE_TELEGRAM_EFFORT") or DEFAULT_EFFORT).strip().lower()
    if effort not in EFFORTS:
        log.warning("telegram: EVE_TELEGRAM_EFFORT=%r is not a reasoning effort; using %s",
                    effort, DEFAULT_EFFORT)
        effort = DEFAULT_EFFORT
    think_model = (env.get("EVE_APP_THINK_MODEL") or DEFAULT_APP_THINK_MODEL).strip()
    think_effort = (env.get("EVE_APP_THINK_EFFORT") or DEFAULT_APP_THINK_EFFORT).strip().lower()
    if think_effort not in EFFORTS:
        log.warning("telegram: EVE_APP_THINK_EFFORT=%r is not a reasoning effort; using %s",
                    think_effort, DEFAULT_APP_THINK_EFFORT)
        think_effort = DEFAULT_APP_THINK_EFFORT
    ask = (env.get("EVE_TELEGRAM_ASK") or "0").strip().lower() in ("1", "true", "yes", "on")
    drafts = (env.get("EVE_TELEGRAM_DRAFTS") or ("1" if DRAFTS_DEFAULT else "0")).strip().lower() in (
        "1", "true", "yes", "on")
    enabled = wanted and bool(token) and bool(owners)
    if wanted and not enabled:
        missing = [name for name, have in (("EVE_TELEGRAM_TOKEN", token),
                                           ("EVE_TELEGRAM_OWNER", owners)) if not have]
        log.warning("telegram: asked for (EVE_TELEGRAM=1) but off: %s not set", " and ".join(missing))
    return TelegramConfig(enabled=enabled, app_only=app_only, token=token, owner_ids=owners, model=model, effort=effort,
                          app_think_model=think_model, app_think_effort=think_effort, ask_permissions=ask, drafts=drafts, search=websearch.configured(env),
                          about=self_context.block(env))


def _lite_configured(env: Any) -> TelegramConfig:
    """``configured`` in eve lite: the brain of eve's web app and nothing of Telegram's. Always on and app-only, so
    Telegram is never polled and nothing is sent to it (MutedBotApi). No token, which hide_token and MutedBotApi take
    as nothing to hide and nothing to reach. One owner, the web app's own chat (profile.LITE_CHAT_ID), so the app's
    chat and the watcher's alerts have a chat to be in (TelegramInlet._chat_id). The models, the efforts and the web
    search are read as full eve reads them, and ``about`` is eve lite's block (self_context._lite_lines)."""
    from ..core import profile

    return TelegramConfig(enabled=True, app_only=True, token="", owner_ids=frozenset({profile.LITE_CHAT_ID}),
                          model=(env.get("EVE_TELEGRAM_MODEL") or DEFAULT_MODEL).strip(),
                          effort=_effort(env, "EVE_TELEGRAM_EFFORT", DEFAULT_EFFORT),
                          app_think_model=(env.get("EVE_APP_THINK_MODEL") or DEFAULT_APP_THINK_MODEL).strip(),
                          app_think_effort=_effort(env, "EVE_APP_THINK_EFFORT", DEFAULT_APP_THINK_EFFORT),
                          search=websearch.configured(env), about=self_context.block(env))


def _effort(env: Any, name: str, default: str) -> str:
    """The reasoning effort ``name`` sets, or ``default`` (with one warning) when it is not one of EFFORTS."""
    effort = (env.get(name) or default).strip().lower()
    if effort not in EFFORTS:
        log.warning("telegram: %s=%r is not a reasoning effort; using %s", name, effort, default)
        return default
    return effort
