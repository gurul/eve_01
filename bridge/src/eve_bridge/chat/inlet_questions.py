"""Questions that wait on the owner: asking, matching an answer to the right one, withdrawing it, and the gate that asks
before an acting tool runs.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable, Optional, Sequence

from ..core import consent, spend, tool_gate
from ..services import apps_mcp
from . import telegram_format as fmt
from .choices import ALLOW_DENY, ANSWER, YES_NO, Choice, _Keyboard, _Question, answer_choices
from .inbound import Inbound
from .lines import (
    ANSWERED_LINE,
    ASK_CLOSED_LINE,
    ASK_PLACEHOLDER,
    ASK_RESTARTED_LINE,
    CALL_ASK_AGAIN,
    GATE_TITLE,
    SESSION_TITLE,
    TASK_ASKS_TITLE,
    UNANSWERED_LINE,
    WITHDRAWN_LINE,
)
from .model_call import parse_response
from .turn_state import _ARRIVED, _SESSION, _gate_withdraw

# One logger for the whole door, under the name its log lines have always had.
log = logging.getLogger("eve_bridge.chat.telegram")

_UNCAPTURED_ANSWER = object()
ANSWER_SCHEMA_NAME = "spoken_answer"
ASK_RESTARTED_SECS = 3.0             # every such edit together: a restart is never held up longer


class _QuestionWaiting(Exception):
    """_ask_alone refused to ask: another question is waiting on the owner."""


QUESTION_WAITING_REASON = ("another question is waiting for the owner; nothing was asked and nothing was done. Tell "
                           "the owner to answer that question first, then try again.")
# A Work session's tool calls (session_tools, session_call; eve_mcp.py, docs/work-sessions.md). A session reads repos
# and the web, so every call it makes counts as coming after outside text: the gate's question names this as the read.
SESSION_READ = "what a Claude Code session wrote"


class QuestionsMixin:
    """Questions waiting on the owner.

    Part of TelegramInlet (telegram.py), whose ``__init__`` sets every attribute read here."""

    @property
    def _awaiting_answer(self) -> bool:
        """A question (a task's, or a permission yes/no) is waiting. Whether a given text answers it is
        ``_answers_pending``: any text for a task's question, only a clear yes/no for a prompt with buttons."""
        return self._pending_answer is not None and not self._pending_answer.done()

    async def _settle_open_asks(self) -> None:
        """Every firm question still waiting with buttons (the taint gate's, the chief's Go, an app's ask) is
        edited at shutdown to say ``ASK_RESTARTED_LINE``, and its buttons go. After the restart, a tap on one
        answered only "This button has expired." Its keys are forgotten and it leaves the question slot first, so
        no tap and no typed or spoken yes answers it now; its
        future is left as it is, so nothing is approved and the gated call never runs (its asker is cancelled
        with the jobs, as before). The line goes to Telegram only: nothing is noted in the transcript or the
        model's history. Best effort, all within ASK_RESTARTED_SECS; never raises."""
        open_asks = [q for q in self._questions
                     if q.firm and not q.future.done() and q.board is not None and q.board.message_id
                     and q.board.chat_id is not None]
        if not open_asks:
            return
        for asked in open_asks:
            self._retire(asked.board)
            # Out of the slot too: a "yes" typed or spoken in the Eve Link app while these edits run (or before
            # the jobs are cancelled) must not answer it, or the gated call would run under "I restarted".
            self._close_question(asked)
        try:
            await asyncio.wait_for(asyncio.gather(*(self._settle_restarted(q) for q in open_asks),
                                                  return_exceptions=True), timeout=ASK_RESTARTED_SECS)
        except Exception:  # noqa: BLE001 — shutting down: best effort only
            pass
        log.info("telegram: %d open question(s) settled by the restart, best effort", len(open_asks))

    async def _settle_restarted(self, asked: _Question) -> None:
        """One open question's message, rewritten at shutdown: its words, then ASK_RESTARTED_LINE, no buttons
        (``edit_message`` sends an empty keyboard). A question longer than one piece loses its buttons and the
        line goes as a short message of its own, as ``_settle_prompt`` does. Errors are swallowed."""
        board = asked.board
        if board is None or board.chat_id is None or not board.message_id:
            return
        text = asked.text + "\n\n" + ASK_RESTARTED_LINE
        try:
            if len(fmt.split(fmt.compose(text, asked.title, None))) > 1:
                await self._drop_buttons(board.chat_id, board.message_id)
                await self.api.send_message(board.chat_id, ASK_RESTARTED_LINE)
                return
            await self.api.edit_message(board.chat_id, board.message_id, text, title=asked.title)
        except Exception as e:  # noqa: BLE001 — shutting down: a refused edit leaves only an "expired" button
            log.debug("telegram: could not settle an open question (%s)", type(e).__name__)
            await self._drop_buttons(board.chat_id, board.message_id)

    def waiting_on_owner(self) -> bool:
        """A question is waiting on the owner's answer (a chief's Go, an approval, a task's question). The app's
        ``busy`` is False meanwhile (link_chat ``_messages``): waiting on the owner is not working, so no typing
        dots under the question. ``owner_busy`` itself is unchanged, since a stream's end is decided by it and a
        new request typed while a question waits must keep its stream open."""
        return self._live_question() is not None

    def _answers_pending(self, text: Optional[str]) -> bool:
        """Is this message the answer to the question waiting on the owner? Any message is, for a task's
        question and for a prompt sent without buttons (the next message is the answer). A strict prompt
        (Allow/Deny buttons on the screen) takes only a reply that is wholly a yes or a no
        (``consent.bare_decision``) or one of its buttons' words typed out: "ok, also update the README" opens
        with a yes-word but is a message for Claude, and it must not allow an rm on the way (owner,
        2026-09-23). Other text is not the answer only while a relay (Claude or Codex) is on to take it: with
        no relay, the next message answers even a prompt with buttons, as it always has, so a task's
        "yes, but the cheaper one" is still its answer. ``None`` (an image) never is. A firm question (the
        chief's Go) is strict like a permission prompt, relay or not, buttons or not: with no relay on, "ok, also
        what's the weather tomorrow?" approved a one-way act and never reached the brain (reviewer after P4,
        2026-09-29)."""
        if not self._awaiting_answer:
            return False
        if not self._pending_strict and not self._pending_firm:
            return True
        if text is None:
            return False
        if consent.bare_decision(text) or text.strip().lower().rstrip(".!") in self._pending_words:
            return True
        if self._permission_future is self._pending_answer or self._pending_firm:
            return False                                  # a permission prompt and a Go stay strict, relay or not
        return not (self.claude or self._codex_chat is not None)

    def _strict_answer(self, text: str) -> str:
        """What a typed answer hands the waiting question. A prompt with buttons takes a bare yes or no in
        any wording ("ok", "sure", "nope"): it is handed on as the buttons' own "yes" or "no", so the words
        the owner typed do what a tap does. A Codex command's prompt accepts only "yes" (ONCE_ANSWERS), and
        a typed "ok" used to decline it (review, 2026-09-23). Any other answer goes on as it was typed."""
        if not (self._pending_strict or self._pending_firm) or text.strip().lower().rstrip(".!") in self._pending_words:
            return text
        bare = consent.bare_decision(text)
        return {"allow": "yes", "deny": "no"}.get(bare, text)

    def _image_waits(self) -> bool:
        """An image cannot answer a question, so while one waits on a typed answer the image is refused.
        That is every question with no relay on (the next message is its answer, buttons or not), and a
        question without buttons with one on. A prompt with buttons while a relay takes the chat's words
        lets the image through to the relay, as it lets other text through."""
        if not self._awaiting_answer:
            return False
        return not self._pending_strict or not (self.claude or self._codex_chat is not None)

    def _withdraw(self, inbound: Inbound, addressed_eve: bool = False) -> bool:
        """EVE_GATE_WITHDRAW: text that would open a new turn while the running turn's gate or app question waits
        withdraws that question instead (consent.Withdrawn, a no: the call does not run), and the same turn goes on
        with the words as the refused call's result (tool_gate.withdrawn). Before, the text queued behind the turn
        until the question timed out as a no, and a second turn answered it. Only a ``withdrawable`` question (_gate,
        _app_tool, _direct_tool; never a Work session's, the chief's Go, a share, a task's or a relay's), only the
        newest live one, only in its own chat, and only one already open when the message arrived. Only text that
        got this far: a bare yes or no, a button's words, a tap, a code word, a quick answer, "eve: …" while a strict
        prompt waits and text for a relay have all been routed above, as before. Nothing here can approve. True when
        it withdrew."""
        if not _gate_withdraw() or inbound.tapped or inbound.image is not None or addressed_eve:
            return False
        live = self._live_question()
        if live is None or not live.withdrawable or live.future.done():
            return False
        if live.chat_id is not None and live.chat_id != inbound.chat_id:
            return False                                  # never settles a question in another chat
        arrived = _ARRIVED.get()
        if arrived is not None and live.seq > arrived:
            return False                                  # opened after this message arrived
        text = inbound.text.strip()
        if not text or consent.bare_decision(text) or text.lower().rstrip(".!") in live.words:
            return False                                  # an answer, not a correction (_answers_pending had it)
        live.future.set_result(consent.Withdrawn(text))
        # The transcript keeps what was said; the history gets the words only through the refused call's result.
        self._record("user", "say", inbound.text)
        log.info("telegram: gate: a typed message withdrew the waiting question")
        return True

    def _live_question(self) -> Optional[_Question]:
        return next((q for q in reversed(self._questions) if not q.future.done()), None)

    async def _hear_answer(self, chat: int, text: str, asked: _Question) -> None:
        """A spoken answer to a question with choices. The exact choice or a plain yes/no counts at once; a
        Claude permission prompt takes nothing else. Other words are read against the question by the model
        ("Can you search, bro?" to "press Return?" is a yes); when it cannot tell, eve asks again, and the
        words never start a new request while the question waits. A firm question (the chief's Go) is read as a
        permission prompt is: a model's reading of the owner's words never approves a one-way act (design
        principle 3; reviewer after P4, 2026-09-29: "hmm, I'll think about it after lunch" was judged a yes)."""
        if (asked.future.done() or self._live_question() is not asked
                or (asked.chat_id is not None and asked.chat_id != chat)):
            return
        choices = sorted(asked.words)
        said = text.lower().strip().rstrip(".!?")
        pick = said if said in asked.words else None
        if pick is None and {"yes", "no"} <= asked.words:
            pick = {"allow": "yes", "deny": "no"}.get(consent.bare_decision(text))
        strict = asked.future is self._permission_future or asked.firm
        if pick is None and not strict:
            pick = await self._judge_answer(asked.text, choices, text)
        if (asked.future.done() or self._live_question() is not asked
                or (asked.chat_id is not None and asked.chat_id != chat)):
            return                                        # answered meanwhile (a tap, a timeout)
        if pick is None or pick not in asked.words:
            self._to_call(chat, CALL_ASK_AGAIN if {"yes", "no"} <= asked.words
                          else "Sorry, which one: " + ", ".join(choices) + "?", None)
            return
        self._handle(Inbound(chat_id=chat, user_id=chat, text=pick))

    async def _judge_answer(self, question: str, choices: list[str], said: str) -> Optional[str]:
        """Which choice a spoken answer means, or None when it is not clearly one of them."""
        payload = {
            "model": self.config.model, "store": False, "reasoning": {"effort": "low"}, "max_output_tokens": 400,
            "instructions": ("The owner was asked a question on a voice call and answered out loud; the answer "
                             "was transcribed automatically. Say which choice they meant. Pick a choice only "
                             "when they clearly mean it; for anything unsure, sarcastic, or about something "
                             "else, pick unclear."),
            "input": f"Question: {question}\nChoices: {', '.join(choices)}\nThey said: {said}",
            "text": {"format": {"type": "json_schema", "name": ANSWER_SCHEMA_NAME, "strict": True, "schema": {
                "type": "object", "additionalProperties": False, "required": ["choice"],
                "properties": {"choice": {"type": "string", "enum": [*choices, "unclear"]}}}}},
        }
        try:
            response = await self._create(payload)
            spend.record_response(spend.CALLS, response, model=self.config.model)
            _, out, _ = parse_response(response, ())
            choice = json.loads(out or "{}").get("choice")
        except Exception as e:  # noqa: BLE001 — not understood is asked again, never taken as an answer
            log.info("telegram: a spoken answer could not be judged (%s)", type(e).__name__)
            return None
        return choice if choice in choices else None

    def _write_question(self, describer: Any, name: str, args: dict[str, Any], *,
                        mail: bool = False) -> Optional[str]:
        """Show every argument for a consequential app approval, or refuse it unasked.

        Gmail keeps its larger whole-email allowance: a describer's own (``asks_whole``), or ``mail`` when the
        caller knows the call sends email (eve lite's Gmail through Composio). Clean turns use the same full preview
        as tainted turns: an approval must never hide an argument behind a clipped label.
        """
        whole_ask = mail or bool(getattr(describer, "asks_whole", lambda _n: False)(name))
        limit = max(tool_gate.SHOW_CHARS, apps_mcp.WHOLE_ASK_CHARS) if whole_ask else tool_gate.SHOW_CHARS
        whole = describer.describe_whole(name, args, limit)
        return None if whole is None else whole + "\n\nyes / no?"

    async def _gate(self, name: str, args: dict[str, Any], chat_id: int,
                    read: Optional[str] = None) -> Optional[dict[str, Any]]:
        """The taint gate's question (tool_gate.py): None when the owner said yes and the call may run, else the
        call's result. Firm (only a bare yes or a tap answers it, relay or not), asked only while no other question
        waits (as _ask_alone: a yes meant for another question must not approve this one). The history gets a
        neutral line in place of the question, so no words from the read become eve's own. ``read``: what was read
        before the call (a Work session passes SESSION_READ); by default the turn's own taint (``_read_now``)."""
        if self._live_question() is not None:
            return {"ok": False, "reason": QUESTION_WAITING_REASON}
        read = read or self._read_now() or "your request"
        asked = tool_gate.question(name, args, read)
        if asked is None:
            # too long to show whole: the owner is never asked to approve words they cannot read (tool_gate.py)
            log.info("telegram: gate: %s refused unasked (too long to show)", name)
            return dict(tool_gate.TOO_LONG)
        log.info("telegram: gate: %s needs confirmation; asking the owner first", name)
        answer = await self._ask_user(asked, chat_id, title=GATE_TITLE, choices=YES_NO, firm=True,
                                      about=tool_gate.about(name, read), withdrawable=True)
        if isinstance(answer, consent.Withdrawn):
            log.info("telegram: gate: %s withdrawn by a typed message", name)
            return tool_gate.withdrawn(answer.text)
        if consent.bare_decision(answer) != "allow":
            log.info("telegram: gate: %s not approved", name)
            return dict(tool_gate.REFUSED)
        return None

    async def _ask_alone(self, question: str, chat_id: int, *, title: str, about: Optional[str] = None,
                         read_all: bool = False) -> str:
        """A firm Allow/Deny for an outward send, asked only while no other question waits (as chief_ask).
        Review, 2026-10-05: a task's "Reply yes or no." was open when an Allow question opened; the
        newest question takes a typed yes, so the owner's yes for the task approved the other one. Checked again
        here, after the preview's awaits, as the caller's check may be stale by now. Any live question counts, not
        only the slot ``_awaiting_answer`` reads, which lags a loop turn behind a settled question (Lean ShareGate
        P3, 2026-10-05)."""
        if self._live_question() is not None:
            raise _QuestionWaiting()
        return await self._ask_user(question, chat_id, title=title, choices=ALLOW_DENY, firm=True, about=about,
                                    read_all=read_all)

    def _open_question(self, future: asyncio.Future, chat_id: Optional[int], *, strict: bool,
                       words: frozenset[str] = frozenset(), firm: bool = False,
                       withdrawable: bool = False) -> _Question:
        """A new question waiting on the owner: the newest, so the slot names it. When its future is
        settled (an answer, a tap, a timeout, its asker gone) the slot moves on at once, not only when the
        asker's ``finally`` runs (``_close_question``)."""
        self._question_seq += 1
        asked = _Question(future, chat_id, strict, words, firm=firm, withdrawable=withdrawable,
                          seq=self._question_seq)
        self._questions.append(asked)
        future.add_done_callback(lambda _f: self._show_question())
        self._show_question()
        return asked

    def _close_question(self, asked: _Question) -> None:
        if asked in self._questions:
            self._questions.remove(asked)
        self._show_question()

    def _show_question(self) -> None:
        """The slot (``_pending_answer`` and the three fields beside it) names the newest open question whose
        future is not done, or nothing when none is."""
        live = next((q for q in reversed(self._questions) if not q.future.done()), None)
        if live is None:
            self._pending_answer, self._pending_answer_chat = None, None
            self._pending_strict, self._pending_words, self._pending_firm = False, frozenset(), False
        else:
            self._pending_answer, self._pending_answer_chat = live.future, live.chat_id
            self._pending_strict, self._pending_words, self._pending_firm = live.strict, live.words, live.firm

    async def _ask_user(self, question: str, chat_id: int, title: str = TASK_ASKS_TITLE,
                        choices: Optional[Sequence[Choice]] = None, about: Optional[str] = None,
                        firm: bool = False, read_all: bool = False,
                        on_open: Optional[Callable[[_Question], None]] = None, outside: bool = False,
                        withdrawable: bool = False) -> str:
        """A question for the owner from a task, an app or Codex. A free question needs words: the owner's
        next message is its answer, whatever it says. A question whose answers are known (``choices``, or
        what ``answer_choices`` reads off its wording: a yes/no, Codex's app-access choices) also gets
        buttons, and a tap is that same answer. Afterwards the question is edited to say what was chosen.

        A question with buttons is strict from the moment it is created, like ``decide_permission``: while a
        relay is on, only a tap, a bare yes/no or a button's words typed answer it, and any other text goes
        to Claude or Codex as usual. Before this a Composio consent or a Codex "Reply yes or no." took the
        owner's next message for Claude as the answer, and "ok, also update the README" ran a Drive delete
        (owner, 2026-09-23). Only a send that falls back to plain text makes it non-strict again.

        A question already waiting (a Claude permission prompt, another task's question) gets the slot back
        once every question asked after it has ended, in whatever order they end: a typed yes then reaches
        it again, instead of going to Claude while the prompt waits out its timeout (review, 2026-09-23;
        ``_questions``).

        ``about``: the history's line in place of the question (the chief's Go, whose pick is quoted from the web:
        as tell_owner's ``about``, web words never become eve's own words in the history). ``firm``: only a bare
        yes or no or a button answers it, relay or not, on a call too (``_Question.firm``). ``outside``: the question's
        words are not eve's (a task's or Codex's question, written after reading screens and pages): its history
        line is marked, so a later turn that shows it starts tainted (tool_gate.py; v3 safety review).
        ``withdrawable``: other text typed in the chat settles it as consent.Withdrawn (``_withdraw``), only while
        EVE_GATE_WITHDRAW is on and never for a Work session's question."""
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        session = _SESSION.get()
        if session is not None:
            title = f"{title} ({SESSION_TITLE})"     # the owner sees the question is a Work session's, not the chat's
        choices = tuple(answer_choices(question) if choices is None else choices)
        # A free question: any next message answers it.
        asked = self._open_question(future, chat_id, strict=bool(choices), words=frozenset(c.value for c in choices),
                                    firm=firm, withdrawable=withdrawable and session is None and _gate_withdraw())
        if on_open is not None:
            on_open(asked)
        asked.text = question
        self._note("eve", question if about is None else about, outside=about is None and outside)
        board = _Keyboard(chat_id, ANSWER, list(choices), future=future) if choices else None
        asked.board, asked.title = board, title
        # Waiting on the owner is not working: no "typing…" under the question. It comes back with the answer.
        resume_signs = self._signs.pause(chat_id)
        line = UNANSWERED_LINE
        try:
            if board is not None:
                buttons = await self._send_choices(chat_id, question, board, title=title,
                                                   per_row=2 if len(choices) == 2 else 1, read_all=read_all)
                if not buttons and not future.done():
                    asked.strict, asked.words = False, frozenset()   # plain text after all: the next message answers
                    self._show_question()
            else:
                # A free question opens the reply box on itself (ForceReply): the next message is its answer.
                await self._say(chat_id, question, title=title, force_reply=ASK_PLACEHOLDER)
            answer = await asyncio.wait_for(future, timeout=self.config.ask_timeout_secs)
            if isinstance(answer, consent.Withdrawn):
                line = WITHDRAWN_LINE
                return answer
            said = answer.strip().lower().rstrip(".!")
            line = next((c.done or c.label for c in choices if c.value == said), ANSWERED_LINE)
            return answer
        except asyncio.CancelledError:
            # The asker went away (a stopped task, Chrome's dialog answered at the Mac, a restart): nothing was
            # taken as a no, so the question must not say so (review, 2026-09-23).
            line = ASK_CLOSED_LINE
            raise
        except asyncio.TimeoutError:
            await self._say(chat_id, UNANSWERED_LINE)
            if session is not None:
                session["unanswered"] = True        # session_call reports OWNER_NO_ANSWER, not a plain refusal
            return f"no (no answer within {int(self.config.ask_timeout_secs)} seconds)"
        finally:
            self._close_question(asked)
            if board is not None:
                self._retire(board)
                if not self._stopping:                     # a restart's buttons answer "expired" anyway
                    self._spawn(self._settle_prompt(board, question, line, title, None), "telegram-edit")
            resume_signs()
