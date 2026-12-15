"""What the work running now belongs to: the call, app turn or Work session it began on, and the running turn's inbox.

The context variables are set where work starts and copied into every task it spawns.
"""

from __future__ import annotations

import contextvars
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .inbound import Inbound

# The count belongs to one turn: a ContextVar holding that turn's own counter, set when _think starts. Two turns
# running at once (a daily brief and a typed message) are two tasks, so neither resets or spends the other's.
_TURN_MEMORY_CALLS: contextvars.ContextVar[Optional[list[int]]] = contextvars.ContextVar("tg_turn_memory_calls",
                                                                                         default=None)
# The memory lines this turn's reads found (memory_sources.py), written with its reply as the transcript's ``src``
# so the app shows them as Sources under it. Set to a fresh list where the turn starts (with _recall_seen); a
# ContextVar for the same reason as the count above: a daily brief running beside a typed turn keeps its own.
_TURN_SOURCES: contextvars.ContextVar[Optional[list[dict[str, str]]]] = contextvars.ContextVar("tg_turn_sources",
                                                                                              default=None)

# Which call the work running now began on: that call's reader, set by hear around the owner's words; None for work
# not begun on a call. Only that work is read out, and only on that same call; a reply to a typed message stays in
# the chat even while a call is open (owner, 2026-10-04: "dont read aloud things from telegram unless its something
# explicit from like the action call"). The call's reader, not a yes/no: work that outlives its call (a task whose
# result comes minutes later) is not read on whatever call holds the listener then. A ContextVar,
# because the turn and everything it starts are tasks spawned from hear, and a task copies the context it was made in.
_FROM_CALL: contextvars.ContextVar[Optional[Callable[[str], None]]] = contextvars.ContextVar(
    "telegram_from_call", default=None)
# Which Eve Link app turn the work running now began on (link_chat.py): the turn's id, set by hear(app=…) around
# the owner's words; None for everything else. The same ContextVar shape as _FROM_CALL, for the same reason: the turn
# and what it starts are tasks spawned from hear. While it is set, eve's lines go to the app's open stream
# (``app_out``) instead of Telegram, the transcript marks them ``via: "app"``, "typing…" is not shown in Telegram,
# and the brain is told its reply is rendered by the app (link_chat.app_block).
_FROM_APP: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("telegram_from_app", default=None)
# The speed dial's grade of the app turn the work running now began on (GRADES), set by hear(grade=…) beside
# _FROM_APP; "auto" for everything else, which is the chat exactly as it was.
_APP_GRADE: contextvars.ContextVar[str] = contextvars.ContextVar("telegram_app_grade", default="auto")
# A Work session's tool call running now (session_call, eve_mcp.py, docs/work-sessions.md): ``{"sid", "unanswered"}``,
# None for everything else. While it is set, the call counts as having read outside text (SESSION_READ) without
# touching the chat turn's own ``_taint``, the owner's questions say they come from a Work session, and a question
# that times out is reported as unanswered. A ContextVar for the same reason as _FROM_APP.
_SESSION: contextvars.ContextVar[Optional[dict[str, Any]]] = contextvars.ContextVar("telegram_work_session",
                                                                                     default=None)
# The question count (``_question_seq``) when the message being handled now arrived, for a message replayed later
# (``_held``); None for a message handled as it arrives. A withdrawal (_withdraw) never settles a question opened
# after its message arrived.
_ARRIVED: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar("telegram_arrived", default=None)
# A typed correction withdraws the waiting gate (_withdraw, docs/stackchan/telegram.md): "1" turns it on. Off by
# default, because the withdrawn call's result is new text the brain reads, and that ships only after its blind eval
# (corrections against today's queue) passes. Unset or "0" is today's behaviour byte for byte.
GATE_WITHDRAW_ENV = "EVE_GATE_WITHDRAW"


def _gate_withdraw(environ: Optional[Any] = None) -> bool:
    env = os.environ if environ is None else environ
    return str(env.get(GATE_WITHDRAW_ENV) or "").strip().lower() in ("1", "true", "yes", "on")


# Chat steering (_steer_entry, _steer_into, docs/stackchan/telegram.md): "1" turns it on. A plain message typed while
# the chat's text turn runs is folded into that turn, as an owner message before its next model call, instead of
# queueing behind it. Off by default until its blind eval (docs/evals/chat-steer-BAR.md) passes. Unset or "0" is
# today's behaviour byte for byte.
CHAT_STEER_ENV = "EVE_CHAT_STEER"


def _chat_steer(environ: Optional[Any] = None) -> bool:
    env = os.environ if environ is None else environ
    return str(env.get(CHAT_STEER_ENV) or "").strip().lower() in ("1", "true", "yes", "on")


@dataclass(eq=False)
class _SteerEntry:
    """One message waiting in a running turn's inbox (EVE_CHAT_STEER). ``folded``: the running turn read it as an
    owner message, so its own queued turn ends at once; else that turn runs after the running one, as today."""

    inbound: Inbound
    arrived: float
    folded: bool = False


@dataclass(eq=False)
class _Steering:
    """The running text turn's inbox (EVE_CHAT_STEER): its chat, the messages waiting to be folded in, and whether
    it still folds (``open``; closed when the turn makes no further model call with tools, or when another turn is
    queued behind it, so a later message never jumps that one). ``turn``: the running turn's key in
    ``_open_turns``; ``said``: its own message's words; ``keys``: every steered message's key, folded or not."""

    chat_id: int
    turn: int = 0
    said: str = ""
    inbox: list[_SteerEntry] = field(default_factory=list)
    open: bool = True
    folded: list[str] = field(default_factory=list)
    keys: set[int] = field(default_factory=set)
