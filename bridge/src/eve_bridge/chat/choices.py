"""Questions and buttons: the choices a question offers, the keyboard that shows them and the question that waits on one.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence


@dataclass(frozen=True)
class Choice:
    """One inline button: its ``label``, what a tap means (``value``: the answer, the line to type, the
    words to send), its colour, and the line the prompt is edited to once it is chosen."""
    label: str
    value: str
    style: str = ""
    done: str = ""


ALLOW_DENY = (Choice("Allow", "yes", "success", "Allowed."), Choice("Deny", "no", "danger", "Denied."))
YES_NO = (Choice("Yes", "yes", "success", "Yes."), Choice("No", "no", "danger", "No."))


def reply_words(choices: Sequence[Choice]) -> str:
    """How the Eve Link app shows a keyboard's buttons: the words that answer it, typed by the owner (the app has
    no buttons for eve's own messages; a typed value takes the path its tap would)."""
    return "Reply " + " or ".join(f'"{c.value}"' for c in choices) + "."


# A question that ends asking for a yes or a no (Composio's "yes / no?", Chrome's "yes / no", a Codex command's
# "Reply yes or no.") gets Allow and Deny; the planner's own "Should I go ahead: …?" gets Yes and No.
YES_NO_END = re.compile(r"(\byes\s*/\s*no\??|\breply yes or no\.?)\s*$", re.I)
GO_AHEAD = re.compile(r"^should i go ahead\b", re.I)
CODEX_REPLY = re.compile(r"\nReply: (?P<choices>[^\n]+?)\.?\s*$")
CODEX_CHOICES = (   # codex_computer.py's app-access prompt, piece by piece; the value is what it accepts typed
    ("yes to allow once", Choice("Allow once", "yes", "success", "Allowed once.")),
    ('"allow for task"', Choice("Allow for this task", "allow for task", "primary", "Allowed for this task.")),
    ('"always allow"', Choice("Always allow", "always allow", "primary", "Always allowed.")),
    ("no to deny", Choice("Deny", "no", "danger", "Denied.")),
)
ASK_OPTIONS = re.compile(r"^(?P<question>.+?) \((?P<options>1\. .+)\)$", re.S)


def answer_choices(question: str) -> tuple[Choice, ...]:
    """The buttons a task's question gets, or none. Only a question whose answers are known is given
    buttons: a free question ("which account?") is answered in words, as before."""
    text = (question or "").strip()
    codex = CODEX_REPLY.search(text)
    if codex:
        chosen = []
        for piece in (p.strip() for p in codex.group("choices").split(";")):
            match = next((c for start, c in CODEX_CHOICES if piece.startswith(start)), None)
            if match is None:
                return ()                    # a choice this code does not know: words only, never a guess
            chosen.append(match)
        return tuple(chosen)
    if YES_NO_END.search(text):
        return ALLOW_DENY
    if GO_AHEAD.match(text):
        return YES_NO
    return ()


def question_options(hint: str) -> list[tuple[int, str]]:
    """An AskUserQuestion hint (hooks/pretooluse._question) → its numbered options, when it is one question.
    Several questions ("… | …") are answered one after another in the terminal, so they get no buttons."""
    body = " ".join(str(hint or "").split())
    m = ASK_OPTIONS.match(body)
    if m is None or " | " in body:
        return []
    options = []
    for n, piece in enumerate(re.split(r" / (?=\d+\. )", m.group("options")), 1):
        if not piece.startswith(f"{n}. ") or not piece[len(f"{n}. "):].strip():
            return []
        options.append((n, piece[len(f"{n}. "):].strip()))
    return options


def spoken_question(text: str, choices: Sequence[Choice]) -> str:
    """A question with buttons, as words to hear: the question, then how to answer it out loud. Buttons that
    mean yes and no (Yes/No, Allow/Deny) are asked as "Yes or no?"."""
    if {c.value for c in choices} <= {"yes", "no"}:
        return f"{text} Yes or no?"
    plain_labels = [" ".join(re.sub(r"[^\w\s'-]", " ", c.label).split()) for c in choices]
    return f"{text} Say " + ", or ".join(lb for lb in plain_labels if lb) + "."


# What a keyboard's tap does. ANSWER resolves the question waiting on it, exactly as a typed answer would;
# TYPE types its value into the joined Claude terminal (an AskUserQuestion option); SAY feeds its value to
# TelegramInlet._handle as if the owner had typed it (a picker), so a tap and a typed reply take one path.
# STOP is a progress message's Stop button: it calls the keyboard's ``on_stop`` with the chat, which stops
# the very work that message belongs to. It is not SAY "stop": inside a Codex chat that word interrupts Codex,
# so a computer task started there with "eve: ..." could not be stopped from its own button (owner,
# 2026-09-23, review of the progress batch).
ANSWER, TYPE, SAY, STOP = "answer", "type", "say", "stop"


@dataclass(eq=False)
class _Keyboard:
    """One message's inline buttons, while they mean something. Every keyboard is one-shot: the first tap
    retires all its keys, so a second tap on the same message is "already answered" or "expired"."""
    chat_id: Optional[int]
    kind: str
    choices: list[Choice]
    future: Optional[asyncio.Future] = None                       # ANSWER: the question it answers
    valid: Callable[[], bool] = field(default=lambda: True)       # still meaningful? (a picker's flow is open)
    on_stop: Optional[Callable[[int], None]] = None               # STOP: stops this message's work, by chat id
    keys: list[str] = field(default_factory=list)
    message_id: int = 0                                           # set once the message is sent


@dataclass(eq=False)
class _Question:
    """One question waiting on the owner (``_ask_user``, ``decide_permission``): its future and what answers
    it. ``chat_id`` None is any owner chat, as a permission prompt has always been answered."""
    future: asyncio.Future
    chat_id: Optional[int]
    strict: bool
    words: frozenset[str] = frozenset()
    text: str = ""                                  # the question as asked: what a spoken answer is judged against
    # Firm: answered only by a bare yes or no or a button, relay or not, typed or spoken, as a permission prompt
    # is. A firm question (a one-way act): a sentence that opens with "ok" is a new request, never a yes.
    firm: bool = False
    # Withdrawable (EVE_GATE_WITHDRAW): the chat turn's own gate or app question, waiting inside that turn. Other
    # text typed in its chat settles it as consent.Withdrawn, a no, and the same turn reads the words (_withdraw).
    # Only _gate, _app_tool and _direct_tool ask for it, and never from a Work session.
    withdrawable: bool = False
    seq: int = 0                                    # the question count when it opened (_ARRIVED)
    board: Optional["_Keyboard"] = None             # its buttons, when it has any (_ask_user): settled at shutdown
    title: Optional[str] = None                     # the title it was sent under, for that edit
