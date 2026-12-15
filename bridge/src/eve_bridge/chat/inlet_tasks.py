"""Computer tasks started from the chat: the one task slot, its progress message and Stop button, and the /opentable and
/america commands.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
import textwrap
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

from ..computer import app_reflex
from ..computer.agent_contract import AgentEvent
from ..services import america, opentable
from . import chat_log
from . import telegram_format as fmt
from .bot_api import BotApiError
from .choices import STOP, Choice, _Keyboard, _Question
from .inbound import Inbound
from .lines import (
    AMERICA_CANCEL,
    NOTHING_TO_STOP_LINE,
    ON_IT_LINE,
    PROGRESS_CLOSED_LINE,
    PROGRESS_DONE_LINE,
    PROGRESS_LONG_STEP_LINE,
    PROGRESS_STOPPED_LINE,
    STOP_BUTTON,
    STOP_WORDS,
    STOPPED_LINE,
    TASK_DONE_TITLE,
    TASK_FAILED_TITLE,
)
from .owner_files import TASK_FILE_HINT, task_files
from .telegram_format import MAX_MESSAGE_CHARS

# One logger for the whole door, under the name its log lines have always had.
log = logging.getLogger("eve_bridge.chat.telegram")

DONE_HOLD_SECS = 3.0                # the board shows "done" this long after a texted task, then idle
MAX_CHIEF_STEPS = 200                 # a Mac step's progress lines kept for the reflection's loop check
# Task progress in one message (owner, 2026-09-23; proposal 10 in docs/stackchan/telegram-bot-api.md). A
# computer task started from the chat, and each Codex relay turn, gets ONE progress message with a Stop button
# under it. Each step edits that message in place (editMessageText) instead of sending one more: a busy task
# used to post a message per event, past the Bot API FAQ's one message per second per chat. Edits are paced to
# one per PROGRESS_EDIT_SECS, and an edit that would change nothing is not sent. When an edit fails, the steps
# go as new messages again, as before. The result is a NEW message (an edit does not notify), sent as a reply
# to the owner's request (reply_parameters, allow_sending_without_reply), so it says which request it answers.
PROGRESS_EDIT_SECS = 1.0             # at most one edit per this long, per progress message
# Steps are kept whole: in the Codex relay a step is Codex's own commentary, and the chat is its terminal, so
# nothing of it may be cut (owner, 2026-09-23, review of the progress batch). The message holds every step
# while it fits. Near the Bot API's 4096-character limit (an edit carries one piece only) the oldest steps
# scroll off; one the phone never showed goes as a message of its own first. A single step too long for the
# message at all goes as its own message, and the progress message says so in PROGRESS_LONG_STEP_LINE.
MAX_PROGRESS_CHARS = MAX_MESSAGE_CHARS - 96    # the composed HTML, room left for the closing line
WANTS_SCREEN = re.compile(r"\b(screen ?shots?|screen ?grab|show me|send me (a |the )?(picture|screen|image)|"
                          r"picture of (the|my) (screen|mac)|what does .{0,40}look like)\b", re.I)
# A Mac task that sends email, while Gmail is up and may send: refused before the gate asks, so the model sends it
# with Gmail's own tool, which shows the owner the whole email (apps_mcp.WHOLE_ASKS). On 2026-10-09 "Email me a test
# saying hi" went to Codex, which drafted it in the browser and asked twice. The words are sending ones only:
# "open my email" or "check my inbox" on the screen still start a task.
MAIL_SEND = re.compile(r"^\W*e-?mail\s+\S|\b(?:send|write|compose|draft|reply)\b.{0,60}\b(?:e-?mails?|mail|gmail)\b"
                       r"|\be-?mail\s+(?:me|him|her|them|us|my|back)\b", re.I | re.S)
MAIL_SEND_REASON = ("not started: email is sent with gmail__send_message, which shows the owner the whole email "
                    "before it goes; send it with that tool this turn (open_app gmail first if it is closed).")


@dataclass(eq=False)
class _Progress:
    """One running piece of work's progress message: a computer task started from the chat, or one Codex
    relay turn. ``head`` is what it says before any step ("On it…", "Sent to Codex."); ``steps`` are the
    latest few; ``unsent`` are the steps no edit has shown yet, which go as a new message if editing fails.
    ``request_id`` is the owner's message that asked for the work: the result replies to it. Steps are
    whole; ``text`` shows them all, and ``_progress_step`` scrolls the oldest off near the message limit."""
    chat_id: int
    head: str
    title: Optional[str] = None
    subtitle: Optional[str] = None
    request_id: int = 0
    steps: list[str] = field(default_factory=list)
    unsent: list[str] = field(default_factory=list)
    message_id: int = 0
    shown: str = ""                                               # the text last put on the phone
    edited_at: float = float("-inf")
    broken: bool = False                                          # edits failed: steps go as new messages
    closed: bool = False
    stopped: bool = False                                         # a stop was asked for: it closes as "Stopped."
    board: Optional[_Keyboard] = None                             # the Stop button
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)      # the first send, edits and the close, in order
    flush: Optional[asyncio.Task] = None
    pushing: bool = False                                         # the flush holds steps it took: never cancel it
    taking: int = 0                                               # the first unsent steps a send or edit in flight shows

    def text(self) -> str:
        return "\n\n".join([self.head] + (["\n".join("- " + s for s in self.steps)] if self.steps else []))


class TasksMixin:
    """The computer task slot and the commands that use it.

    Part of TelegramInlet (telegram.py), whose ``__init__`` sets every attribute read here."""

    # -- one progress message per piece of work, edited in place --
    def _open_progress(self, chat_id: int, head: str, on_stop: Callable[[int], None], *,
                       title: Optional[str] = None, subtitle: Optional[str] = None,
                       request_id: int = 0) -> _Progress:
        """Start a progress message for work that is starting now → its handle. It is sent at once (a job)
        with a Stop button (a STOP keyboard) whose tap calls ``on_stop``: it stops this work, as texting
        "stop" would (a task is cancelled, a Codex turn interrupted), and never some other work that the
        typed word would reach first. The button is live only while the work is: after the close, a tap is
        "expired"."""
        progress = _Progress(chat_id, head, title=title, subtitle=subtitle, request_id=request_id)
        progress.board = _Keyboard(chat_id, STOP, [Choice(STOP_BUTTON, "stop", "danger")],
                                   valid=lambda: not progress.closed, on_stop=on_stop)
        self._spawn(self._send_progress(progress), "telegram-progress")
        return progress

    async def _send_progress(self, progress: _Progress) -> None:
        async with progress.lock:
            if progress.closed:
                return
            text = progress.text()
            progress.taking = len(progress.unsent)         # the steps this send shows; later ones stay unsent
            try:
                sent = await self._send_choices(progress.chat_id, text, progress.board, title=progress.title,
                                                subtitle=progress.subtitle)
                progress.shown, progress.edited_at = text, self._clock()
                del progress.unsent[:progress.taking]
            finally:
                progress.taking = 0
            if sent and progress.board is not None and progress.board.message_id:
                progress.message_id = progress.board.message_id
            else:
                progress.broken = True                     # sent plain, or not at all: nothing to edit later

    def _progress_step(self, progress: Optional[_Progress], line: str) -> None:
        """One step of the work (a task's narration, a Codex commentary), whole. It is added to the progress
        message by an edit, paced to one per PROGRESS_EDIT_SECS; the same step twice in a row is shown once.
        Nothing is cut: a step too long for the message goes as its own message, and near the limit the
        oldest steps scroll off, each one the phone never showed sent as its own message first."""
        line = str(line or "").strip()
        if progress is None or progress.closed or not line or (progress.steps and progress.steps[-1] == line):
            return
        if progress.broken:
            progress.steps.append(line)                    # edits failed: each step goes as a message anyway
            progress.unsent.append(line)
        elif not self._progress_fits(progress, [line], alone=True):
            self._spawn(self._say(progress.chat_id, line, title=progress.title, subtitle=progress.subtitle),
                        "telegram-progress")
            if progress.steps and progress.steps[-1] == PROGRESS_LONG_STEP_LINE:
                return                                     # the pointer is already the latest line
            progress.steps.append(PROGRESS_LONG_STEP_LINE)
            progress.unsent.append(PROGRESS_LONG_STEP_LINE)
        else:
            progress.steps.append(line)
            progress.unsent.append(line)
        while len(progress.steps) > 1 and not self._progress_fits(progress):
            if len(progress.unsent) >= len(progress.steps):      # never shown: it goes on its own, not lost
                gone = progress.unsent.pop(0)
                progress.taking = max(0, progress.taking - 1)    # it left the in-flight share too
                if gone != PROGRESS_LONG_STEP_LINE:
                    self._spawn(self._say(progress.chat_id, gone, title=progress.title, subtitle=progress.subtitle),
                                "telegram-progress")
            progress.steps.pop(0)
        if progress.flush is None or progress.flush.done():
            progress.flush = self._spawn(self._flush_progress(progress), "telegram-progress")

    @staticmethod
    def _progress_fits(progress: _Progress, extra: Sequence[str] = (), *, alone: bool = False) -> bool:
        """True when the progress message, with ``extra`` steps and its longest closing line, is one piece
        under the limit once composed as HTML (escaping makes it longer than the words). With ``alone``,
        the steps already there are left out: would ``extra`` fit even after they all scroll off?"""
        steps = ([] if alone else progress.steps) + list(extra)
        text = "\n\n".join([progress.head] + (["\n".join("- " + s for s in steps)] if steps else []))
        closing = max((PROGRESS_DONE_LINE, PROGRESS_STOPPED_LINE, PROGRESS_CLOSED_LINE), key=len)
        return len(fmt.compose(text + "\n\n" + closing, progress.title, progress.subtitle)) <= MAX_PROGRESS_CHARS

    def _restore_stop(self, progress: Optional[_Progress]) -> None:
        """A Stop tap retires its key before the stop runs. When the stop then fails (Codex: "still starting",
        "nothing is running" before the turn has an id) the work goes on, so the button comes back under a
        fresh key and the next edit shows it; without this nothing on the message could stop it any more
        (review, 2026-09-23)."""
        if progress is None or progress.closed or progress.board is None:
            return
        self._register(progress.board)
        progress.shown = ""                                # the same text, but its button changed: edit it
        if progress.flush is None or progress.flush.done():
            progress.flush = self._spawn(self._flush_progress(progress), "telegram-progress")

    def _stop_rows(self, progress: _Progress) -> Optional[list[list[tuple[str, str, str]]]]:
        """The Stop button's row while its key is live, else None (a tapped or retired button stays gone)."""
        board = progress.board
        if board is None or not board.keys or not all(k in self._taps for k in board.keys):
            return None
        return [[(c.label, k, c.style) for c, k in zip(board.choices, board.keys, strict=True)]]

    async def _flush_progress(self, progress: _Progress) -> None:
        """Put the latest steps on the phone, no sooner than PROGRESS_EDIT_SECS after the last change, and
        again while steps keep coming. An edit that would change nothing is skipped."""
        while not progress.closed:
            seen = progress.edited_at
            wait = seen + PROGRESS_EDIT_SECS - self._clock()
            if wait > 0:
                await self._sleep(wait)
            async with progress.lock:
                if progress.closed:
                    return
                if progress.edited_at != seen:
                    # The first send (or another edit) landed while this waited for the lock: its second is
                    # waited out again, not skipped (review, 2026-09-23: an edit followed the send at once).
                    continue
                text = progress.text()
                if text == progress.shown and not progress.unsent:
                    return
                progress.pushing = True                    # from here the steps are ours: the close waits
                progress.taking = len(progress.unsent)     # the steps this edit shows; later ones stay unsent
                try:
                    await self._push_progress(progress, text)
                finally:
                    progress.pushing, progress.taking = False, 0

    async def _push_progress(self, progress: _Progress, text: str) -> None:
        """Edit ``text`` into the progress message. On success only the steps taken with ``text`` count as
        shown: a step that arrives while the edit is in flight stays unsent, so a later failed edit or a
        failed close still sends it as a plain message rather than losing it (owner, 2026-09-23)."""
        progress.edited_at = self._clock()
        if not progress.broken and progress.message_id:
            try:
                rows = self._stop_rows(progress)
                if rows:
                    await self.api.edit_message(progress.chat_id, progress.message_id, text, title=progress.title,
                                                subtitle=progress.subtitle, keyboard=rows)
                else:
                    await self.api.edit_message(progress.chat_id, progress.message_id, text, title=progress.title,
                                                subtitle=progress.subtitle)
                progress.shown = text
                del progress.unsent[:progress.taking]
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 — a failed edit is today's behaviour: one message per step
                if isinstance(e, BotApiError) and "not modified" in e.description.lower():
                    progress.shown = text
                    del progress.unsent[:progress.taking]
                    return
                log.warning("telegram: could not edit a progress message (%s); steps go as new messages",
                            e if isinstance(e, BotApiError) else type(e).__name__)
                progress.broken = True
        progress.shown = text
        await self._say_unsent(progress)

    async def _say_unsent(self, progress: _Progress) -> None:
        """The steps no edit has shown, as one plain message: today's behaviour when editing does not work.
        The long-step pointer is left out, since the step it points to already went on its own."""
        lines = [s for s in progress.unsent if s != PROGRESS_LONG_STEP_LINE]
        progress.unsent = []
        if lines:
            await self._say(progress.chat_id, "\n".join(lines), title=progress.title, subtitle=progress.subtitle)

    async def _close_progress(self, progress: Optional[_Progress], line: str) -> None:
        """The work is over: the progress message says ``line`` under its last steps and loses its Stop
        button. That closing edit shows every step, so none waits for the paced flush. When there is no
        message to edit (the buttons were refused) or the edit fails, the steps not yet shown go as one plain
        message before the result: a step is never lost, least of all a Codex commentary (owner, 2026-09-23).
        A flush waiting out its second is cancelled; one already sending steps is waited for, not cut off.
        Fail-soft throughout."""
        if progress is None or progress.closed:
            return
        progress.closed = True
        self._retire(progress.board)
        flush = progress.flush
        if flush is not None and not flush.done() and flush is not asyncio.current_task() and not progress.pushing:
            flush.cancel()
        async with progress.lock:
            if progress.message_id:
                text = progress.text() + "\n\n" + line
                try:
                    await self.api.edit_message(progress.chat_id, progress.message_id, text, title=progress.title,
                                                subtitle=progress.subtitle)
                    progress.unsent = []                   # every step is on the phone now
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001 — the result still goes; a stale Stop only answers "expired"
                    log.debug("telegram: could not close a progress message (%s)", type(e).__name__)
                    await self._drop_buttons(progress.chat_id, progress.message_id)
            await self._say_unsent(progress)

    async def _stop_task(self, progress: _Progress, chat_id: int) -> None:
        """The Stop button on a task's progress message: that task stops, exactly as "stop" typed outside a
        Codex chat. A Codex chat that is on is left alone; the button belongs to the task."""
        if self._task_progress is progress:
            await self._stop(chat_id)
        else:
            await self._say(chat_id, NOTHING_TO_STOP_LINE)

    def _route_stop(self, chat_id: int) -> None:
        america_stop = self._cancel_america_command(chat_id)
        purchase_stop = self._purchases.stop(chat_id) if self._purchases is not None else None
        if america_stop:
            self._spawn(self._say(chat_id, "Cancelled the /america question."), "telegram-america-cancel")
            if (self._codex_chat != chat_id and not self.task_running
                    and not (purchase_stop and (purchase_stop.get("stopped") or purchase_stop.get("in_flight")))):
                return
        if self._codex_chat == chat_id:
            self._spawn(self._codex_send(chat_id, "", self._codex_epoch, interrupt=True), "telegram-codex")
            if purchase_stop and (purchase_stop.get("stopped") or purchase_stop.get("in_flight")):
                self._spawn(self._say(chat_id, purchase_stop["line"]), "telegram-purchase-stop")
        else:
            self._spawn(self._stop(chat_id, purchase_stop), "telegram-stop")

    async def _stop(self, chat_id: int, purchase_stop: Optional[dict[str, Any]] = None) -> None:
        if purchase_stop is None and self._purchases is not None:
            purchase_stop = self._purchases.stop(chat_id)
        stopped_purchase = bool(purchase_stop and (purchase_stop.get("stopped") or purchase_stop.get("in_flight")))
        stopped_task = self._agent is not None and self.task_running and not self._task_returned
        if stopped_task:
            # Said now, by code: the agent can take seconds to unwind, and its own "I stopped" would
            # only repeat this, so that one is not sent (_run_agent).
            self._stopped_from_chat = True
            self._agent.cancel(reason="stopped from Telegram")
        if stopped_purchase:
            await self._say(chat_id, purchase_stop["line"])
        if stopped_task:
            await self._say(chat_id, STOPPED_LINE)
        elif not stopped_purchase:
            await self._say(chat_id, NOTHING_TO_STOP_LINE)

    # -- the fixed tools, one handler each: (self, name, args, chat_id) -> result --
    def _mail_task(self, args: dict[str, Any]) -> bool:
        """Whether a start_task goal sends email while Gmail is up and may send (MAIL_SEND)."""
        d = self._direct
        if d is None or not getattr(d, "started", False) or "gmail" not in d.apps:
            return False
        if getattr(d, "policy", {}).get("gmail", "ask") == "read":
            return False
        return bool(MAIL_SEND.search(str(args.get("goal") or "")))

    async def _tool_start_task(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        return self._start_task(str(args.get("goal") or "").strip(), chat_id)

    async def _tool_opentable_search(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        if chat_id not in self.config.owner_ids:
            return {"ok": False, "status": "unavailable", "reason": "Only a configured owner can use /opentable."}
        if not self._opentable_enabled:
            return {"ok": False, "status": "unavailable", "reason": opentable.OFF_REASON,
                    "opentable_url": opentable.OPENTABLE_URL}
        try:
            if not isinstance(args, dict) or set(args) != {"request"}:
                raise ValueError("OpenTable search expects only a request.")
            goal = opentable.build_goal(args["request"])
        except ValueError as exc:
            return {"ok": False, "status": "invalid_request", "reason": str(exc)}
        try:
            result = self._start_task(goal, chat_id, floor="codex", display_goal="OpenTable: " + args["request"].strip())
        except Exception:
            progress, self._task_progress = self._task_progress, None
            await self._close_progress(progress, PROGRESS_STOPPED_LINE)
            raise
        if result.get("ok"):
            self._opentable_agent = self._agent
            return {"ok": True, "status": "started", "provider": "opentable_browser",
                    "reservation_submitted": False,
                    "note": "Search started; observed availability and links will be sent when it finishes. No reservation has been made."}
        return {**result, "status": "unavailable", "reservation_submitted": False}

    async def _opentable_command(self, inbound: Inbound, rest: str) -> None:
        chat = inbound.chat_id
        if chat not in self.config.owner_ids or inbound.user_id not in self.config.owner_ids:
            await self._say(chat, "Only a configured owner can use /opentable.")
            return
        if not self._opentable_enabled:
            await self._say(chat, opentable.OFF_REASON + "\n" + opentable.OPENTABLE_URL)
            return
        if inbound.image is not None:
            await self._say(chat, "Please send the /opentable request in text without attachments.")
            return
        if rest.lower().rstrip(".! ") in STOP_WORDS:
            if self._opentable_agent is self._agent and self.task_running and self._task_chat == chat:
                await self._stop(chat, {})  # Only this search; unrelated purchase consent stays open.
            else:
                await self._say(chat, "No /opentable search is running.")
            return
        if not rest:
            await self._say(chat, opentable.HELP_LINE)
            return
        self._chat_id = chat
        self._note("user", inbound.text, "command")
        result = await self._tool("opentable_search", {"request": rest}, chat)
        if not result.get("ok"):
            await self._say(chat, str(result.get("reason") or "OpenTable search could not start."))

    async def _tool_steer_task(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        if self._chief_task is not None and self.task_running:
            # a chief's step runs what its card says (and an act, what its Go showed): the turn may hold web text
            # from its own searches, so it never steers one; the owner changes the card (reviewer after P4,
            # 2026-09-29: steer_task reached an approved act mid-run). Stop still works.
            cid = self._chief_task[0]
            return {"ok": False, "reason": f"that is step {self._chief_task[1]} of {cid}; it cannot be steered. "
                                           f"The owner can say change {cid}, or stop it"}
        ok = self._agent is not None and self.task_running and self._agent.steer(str(args.get("text") or ""))
        if ok:
            self._event("You told the running computer task: " + chat_log.note_text(args.get("text")))
        return {"ok": bool(ok)} if ok else {"ok": False, "reason": "no task is running"}

    async def _tool_stop_task(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        purchase_stop = self._purchases.stop(chat_id) if self._purchases is not None else None
        stopped_purchase = bool(purchase_stop and (purchase_stop.get("stopped") or purchase_stop.get("in_flight")))
        if self._agent is not None and self.task_running and not self._task_returned:
            self._agent.cancel(reason="stopped from Telegram")
            self._event("You stopped the running computer task")
            return {"ok": True, "purchase": purchase_stop} if stopped_purchase else {"ok": True}
        if stopped_purchase:
            return {"ok": True, "purchase": purchase_stop}
        return {"ok": False, "reason": "no task is running"}

    def _cancel_america_command(self, chat_id: int) -> bool:
        job = self._america_jobs.pop(chat_id, None)
        asked = self._america_questions.pop(chat_id, None)
        self._america_phases.pop(chat_id, None)
        if asked is not None and not asked.future.done():
            asked.future.cancel()
            self._show_question()
        if job is not None and not job.done():
            job.cancel()
            return True
        return False

    def _start_america_command(self, inbound: Inbound, question: str) -> None:
        """A menu command owns its question, even while a relay or another prompt is active."""
        chat = inbound.chat_id
        if chat not in self.config.owner_ids or inbound.user_id not in self.config.owner_ids:
            self._spawn(self._say(chat, "Only a configured owner can use /america."), "telegram-america-denied")
            return
        if self._america is None:
            self._spawn(self._say(chat, america.OFF_REASON + "\n" + america.AMERICA_URL), "telegram-america-off")
            return
        if inbound.image is not None:
            self._spawn(self._say(chat, "Please send the /america question in text without attachments."),
                        "telegram-america-image")
            return
        self._chat_id = chat
        self._note("user", inbound.text, "command")
        if question.lower().rstrip(".! ") in AMERICA_CANCEL:
            cancelled = self._cancel_america_command(chat)
            self._spawn(self._say(chat, "Cancelled the /america question." if cancelled
                                  else "No /america question is waiting."), "telegram-america-cancel")
            return
        job = self._america_jobs.get(chat)
        if job is not None and not job.done():
            if self._america_phases.get(chat) == "running":
                self._spawn(self._say(chat, "Your /america question is already running. Use /america cancel to stop waiting."),
                            "telegram-america-busy")
                return
            self._cancel_america_command(chat)
        self._america_phases[chat] = "queued"
        self._america_jobs[chat] = self._spawn(self._america_command(inbound, question), "telegram-america")

    def _answer_america_question(self, inbound: Inbound) -> bool:
        asked = self._america_questions.get(inbound.chat_id)
        if asked is None or asked.future.done() or inbound.user_id not in self.config.owner_ids:
            return False
        latest = next((q for q in reversed(self._questions)
                       if q.chat_id == inbound.chat_id and not q.future.done()), None)
        if latest is not asked:
            return False
        word = inbound.text.strip().lower().rstrip(".! ")
        if word in AMERICA_CANCEL or word in STOP_WORDS:
            self._cancel_america_command(inbound.chat_id)
            self._spawn(self._say(inbound.chat_id, "Cancelled the /america question."), "telegram-america-cancel")
            return True
        if inbound.text.strip().startswith("/"):
            return False
        if inbound.image is not None:
            self._spawn(self._say(inbound.chat_id, "Please send the /america question in text without attachments."),
                        "telegram-america-image")
            return True
        asked.future.set_result(inbound.text)
        self._note("user", inbound.text)
        return True

    async def _america_command(self, inbound: Inbound, question: str) -> None:
        chat = inbound.chat_id
        asked: Optional[_Question] = None

        def opened(prompt: _Question) -> None:
            nonlocal asked
            asked = prompt
            self._america_questions[chat] = prompt

        try:
            if not question:
                self._america_phases[chat] = "asking"
                question = await self._ask_user(
                    "What U.S. legal or government question should I research? Include the state/city or say U.S. federal. Reply cancel to stop.",
                    chat, title="U.S. government sources", choices=(), on_open=opened)
                if asked is not None and asked.future.cancelled():
                    return  # _ask_user's timeout text is never submitted as a legal question
            if self._america_questions.get(chat) is asked:
                self._america_questions.pop(chat, None)
            if not question.strip() or question.strip().lower().rstrip(".! ") in AMERICA_CANCEL:
                await self._say(chat, "Cancelled the /america question.")
                return
            self._america_phases[chat] = "running"
            await self._turn(dataclasses.replace(inbound, text="Search official U.S. sources via america_ask: " + question.strip()))
        finally:
            if self._america_questions.get(chat) is asked:
                self._america_questions.pop(chat, None)
            if self._america_jobs.get(chat) is asyncio.current_task():
                self._america_jobs.pop(chat, None)
                self._america_phases.pop(chat, None)

    def _start_task(self, goal: str, chat_id: int, *, card: Optional[tuple[str, int]] = None,
                    floor: Optional[str] = None, display_goal: Optional[str] = None) -> dict[str, Any]:
        """A computer task. ``card`` (card id, step) makes it a chief's step (``chief_start``): its goal is the
        chief's own, exactly as the owner's Go showed it, so no link from the chat is added. ``floor`` selects
        an explicit executor ("codex" for a chief's act or OpenTable's browser search). ``display_goal`` is
        the owner's short request when ``goal`` includes fixed integration instructions. A chief's result
        goes to the chief, which sends the receipt, in place of "Task result"."""
        if not goal:
            return {"ok": False, "reason": "empty goal"}
        if card is None:
            # "Use Google search to open it up" after the owner shared a link: the model writes only this
            # message's words, so the link the owner means is carried in from their recent messages
            # (app_reflex, 2026-09-24).
            goal = app_reflex.with_referenced_links(goal, [text for who, text in self._current_turns()
                                                           if who == "user"])
        if not self._agent_enabled or self._agent_factory is None:
            return {"ok": False, "reason": "computer control is disabled (EVE_COMPUTER_CONTROL=0)"}
        if self.task_running:
            return {"ok": False, "reason": "a task is already running; steer or stop it first"}
        if self._busy():
            return {"ok": False, "reason": "someone is talking with eve at the desk right now; the Mac is theirs "
                                           "until that conversation ends"}
        self._stopped_from_chat = self._task_returned = False
        # One message for the task's progress, "On it" with a Stop button, edited as steps come (owner,
        # 2026-09-23). It stands for the "On it" reply a started task used to get.
        head = ON_IT_LINE if card is None else f"On it: {card[0]}, step {card[1]}."
        progress = self._task_progress = self._open_progress(
            chat_id, head, lambda cid: self._spawn(self._stop_task(progress, cid), "telegram-stop"),
            request_id=self._turn_request if card is None else 0)
        self._event(f"You asked the computer agent: {chat_log.note_text(display_goal or goal)}" if card is None
                    else f"You started step {card[1]} of {card[0]} on the computer agent")
        self._note("eve", head)
        if card is None:
            callbacks = (lambda ev: self._on_agent_event(ev, chat_id, progress),
                         lambda question: self._ask_user(question, chat_id, outside=True))
            self._agent = (self._agent_factory(*callbacks) if floor is None
                           else self._agent_factory(*callbacks, floor=floor))
        else:
            steps: list[str] = []                         # the step lines, for the reflection's loop check
            broke: list[str] = []                         # an error or a stop the agent reported, not raised

            def on_event(ev: AgentEvent) -> None:
                if ev.kind == "progress" and len(steps) < MAX_CHIEF_STEPS:
                    steps.append(str(ev.text or "")[:200])
                if ev.kind in ("error", "cancelled"):
                    broke.append(ev.kind)
                self._on_agent_event(ev, chat_id, progress)

            ask = (lambda question: self._ask_user(question, chat_id, outside=True))  # noqa: E731
            self._agent = (self._agent_factory(on_event, ask) if floor is None
                           else self._agent_factory(on_event, ask, floor=floor))
        self._chief_task = card
        self._task_chat, self._task_goal = chat_id, display_goal or goal
        self._task_started = time.time()                  # a file the task writes after this is the owner's to get
        self._agent_task = self._spawn(
            self._run_agent(goal, chat_id, progress, display_goal=display_goal) if card is None
            else self._run_agent(goal, chat_id, progress, card=card, steps=steps, broke=broke), "telegram-agent")
        return {"ok": True, "goal": goal, "note": "started, not finished; the result is texted when it is done"}

    async def _run_agent(self, goal: str, chat_id: int, progress: Optional[_Progress] = None, *,
                         card: Optional[tuple[str, int]] = None, steps: Sequence[str] = (),
                         broke: Sequence[str] = (), display_goal: Optional[str] = None) -> None:
        since = getattr(self, "_task_started", time.time())
        try:
            # The hint goes beside the goal, never in it: the router reads only the owner's words (app_reflex.run).
            final = await self._agent.run(goal, note=TASK_FILE_HINT)
        except asyncio.CancelledError:
            raise                                        # the daemon is stopping: nothing to say or settle
        except Exception as e:  # noqa: BLE001
            log.warning("telegram: task failed: %s", type(e).__name__)
            self._on_state("error")
            final = "That task failed on my side."
            failed = True
        else:
            failed = False
        self._task_returned = True                       # before any await: a stop from here on is too late
        final = str(final or "").strip() or "The task ended without a result."
        # A chief's step: the owner never sees its sentence (the receipt goes instead), and it may carry web text,
        # so the history gets a line composed by code, never the executor's words as eve's own (reviewer after
        # P4, 2026-09-29; tell_owner's ``about`` pattern).
        self._note("eve", final if card is None else f"(Step {card[1]} of {card[0]} ended.)", outside=card is None)
        self._show(None, final)
        if self._task_progress is progress:
            self._task_progress = None
        await self._close_progress(progress, PROGRESS_STOPPED_LINE if self._stopped_from_chat else PROGRESS_DONE_LINE)
        if card is not None:
            # a chief's step: the chief reads the evidence and sends the receipt (never the agent's sentence)
            if self._chief_task == card:
                self._chief_task = None
            # Codex returns its failure sentence instead of raising (codex_computer.py:585-588): the error or stop
            # it reported is a failed step, never "ok" (reviewer after P4, 2026-09-29: such a run closed done)
            await self._chief_result(card, final, ok=not failed and not self._stopped_from_chat and not broke,
                                     secs=time.time() - since, steps=steps)
        elif not self._stopped_from_chat:
            # The result arrives minutes after the request: the goal under the title says which one, and it
            # is a new message (an edit would not notify) replying to the owner's request.
            await self._say(chat_id, final, title=TASK_FAILED_TITLE if failed else TASK_DONE_TITLE,
                            subtitle=display_goal or goal,
                            reply_to=progress.request_id if progress is not None else 0)
            for path in await asyncio.to_thread(task_files, final, since):
                sent = await self._send_file(chat_id, str(path), "From the task: " + path.name)
                if not sent.get("ok"):
                    await self._say(chat_id, f"I couldn't send {path.name}: {sent.get('reason')}")
            # A picture only when the owner asked to see one (owner, 2026-10-13: "I don't need this browser shit for
            # computer use"): a task that merely used a browser used to send its tab's last view, often a blank card.
            if WANTS_SCREEN.search(goal):
                result = await self._send_screen(chat_id, "the screen when the task ended")
                if not result.get('ok'):
                    await self._say(chat_id, "I couldn't send the task picture: " + str(result.get('reason')))
        if self.chief is not None:
            try:
                self.chief.breakpoint("task_end")        # a queued step or a held reminder may go now
            except Exception as e:  # noqa: BLE001 — the chief never costs a task its close
                log.warning("telegram: the chief's task breakpoint failed (%s)", type(e).__name__)
        self._spawn(self._settle_board(), "telegram-board")

    async def _settle_board(self) -> None:
        await self._sleep(DONE_HOLD_SECS)
        if not self.task_running and not self._busy():
            self._on_state("idle")

    def _show(self, state: Optional[str], text: str = "", chirp: bool = True) -> None:
        """The robot acts out what the chat is doing — unless it is playing asleep."""
        if self.stealth:
            return
        if state is not None:
            self._on_state(state)
        if text and self._on_caption is not None:
            lines = textwrap.wrap(" ".join(text.split()), width=17)[:4]   # 4 lines of 17 (caption_pager)
            if lines:
                self._on_caption({"cmd": "caption", "page": 0, "of": 1, "lines": lines, "hold_ms": 5000,
                                  "final": True, "chirp": chirp})

    def _on_agent_event(self, ev: AgentEvent, chat_id: Optional[int] = None,
                        progress: Optional[_Progress] = None) -> None:
        """A task's event: the robot acts it out (unless in stealth), and a step ("progress") also goes into
        the task's progress message in the chat, whichever provider runs it. Before 2026-09-23 only Codex's
        steps reached the chat, one message each; stealth never hid the chat, only the robot."""
        state = {"started": "working", "exec": "working", "commentary": "working", "turn": "working",
                 "ask": "asking", "final": "done", "error": "error", "cancelled": "idle"}.get(ev.kind)
        if ev.kind == "progress":
            self._show(None, ev.text, chirp=False)
            if chat_id is not None and progress is not None:
                self._progress_step(progress, ev.text)
            elif chat_id is not None and getattr(self._agent, "provider", None) == "codex":
                # No progress message to edit: a Codex step goes as a message of its own, as before.
                self._spawn(self._say(chat_id, ev.text, title="Codex progress"), "telegram-codex-progress")
        elif state is not None:
            self._show(state)
