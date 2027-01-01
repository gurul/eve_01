"""Voice calls, the Eve Link app's turns, and eve speaking first (``tell_owner``).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Optional, Sequence

from ..core import turn_ledger
from . import prewarm, telegram_images
from .bot_api import BotApiError
from .choices import SAY, Choice, _Keyboard, reply_words
from .config import GRADES
from .inbound import Inbound
from .inlet_messages import MAX_INLINE_BUTTONS
from .inlet_questions import _UNCAPTURED_ANSWER
from .lines import STOP_WORDS, WATCH_TITLE
from .turn_state import _APP_GRADE, _FROM_APP, _FROM_CALL

# One logger for the whole door, under the name its log lines have always had.
log = logging.getLogger("eve_bridge.chat.telegram")

class CallsMixin:
    """Calls, app turns and unprompted messages.

    Part of TelegramInlet (telegram.py), whose ``__init__`` sets every attribute read here."""

    # ---- "Call eve" (phone_call.py): the chat, spoken ----
    def chat_ready(self) -> bool:
        """Whether a call has an owner chat to be in, asked without taking the listener (phone_call.Call.run: a
        call takes it at its first press). The model's cache is warmed for the first answer either way."""
        if self._chat_id is None:
            return False
        self._spawn(self._warm(), "telegram-call-warm")
        return True

    def warm_for_app(self, grade: str = "auto", cards: Optional[str] = None) -> str:
        """The Eve Link composer opened (link_chat ``/api/link/warm``): warm the cache for the turn that may follow,
        in the background → one word on what was done, for the answer. Nothing is started for a message that would
        not reach the chat's own model (a relay on, the think grade's other model), while a turn runs (it warms the
        cache itself), or for a model with no cache to warm. ``cards``: the engine that client draws."""
        if not prewarm.enabled() or self._chat_id is None:
            return "off"
        if self.muse or self.claude or self._codex_chat is not None:
            return "relay"
        if grade == "think" or not prewarm.lifetime(self.config.model):
            return "no_cache"
        if self.owner_busy():
            return "busy"
        running = self._app_warms.get((grade, cards))       # another grade's is another prompt: both may run
        if (running is not None and not running.done()) or not self._prewarm.ready(self._wall()):
            return "wait"
        from ..link.link_chat import drawing

        app_mark = _FROM_APP.set(prewarm.ENV)      # an app turn's tools and history; no line is ever sent to it
        grade_mark = _APP_GRADE.set(grade if grade in GRADES else "auto")
        try:
            with drawing(cards):
                self._app_warms[(grade, cards)] = self._spawn(self._warm(app=True), "telegram-app-warm")
        finally:
            _APP_GRADE.reset(grade_mark)
            _FROM_APP.reset(app_mark)
        return "asked"

    def _call_reader(self) -> Optional[Callable[[str], None]]:
        """The call's reader, for work that began on this same call (``_FROM_CALL``) while it still holds the
        listener; None for anything else: typed work, and work begun on a call that has since ended. ``==``, not
        ``is``, as in ``listen``: each ``call.say`` is a new bound method."""
        began_on, say = _FROM_CALL.get(), self._call_say
        return say if began_on is not None and say is not None and say == began_on else None

    def listen(self, say: Optional[Callable[[str], None]], owner: Optional[Callable[[str], None]] = None) -> bool:
        """A phone call starts (``say``) or ends (None). While it lasts, what eve says in the owner's chat is also
        read out on the call. False when there is no owner chat to be in.

        An ending call passes its own reader as ``owner``, and the listener is cleared only if it is still that
        one. The phone and the desk share this one listener, and a phone call can start while a desk call is on:
        the desk call's end used to clear the phone call's reader, and the rest of that call was texted, not
        spoken. ``==``, not ``is``: each ``call.say`` is a new bound method."""
        if say is None and owner is not None and self._call_say != owner:
            return self._chat_id is not None
        self._call_say = say
        if say is not None and self._chat_id is not None:
            self._spawn(self._warm(), "telegram-call-warm")     # the first answer should not pay a cold cache
        return self._chat_id is not None

    def answer_context(self) -> object | None:
        """Opaque question identity, captured when a push-to-talk recording begins."""
        return self._live_question()

    def hear(self, text: str, *, answer_context: object = _UNCAPTURED_ANSWER, on_call: bool = True,
             call: Optional[Callable[[str], None]] = None, app: Optional[str] = None, grade: str = "auto",
             attachments: Sequence[Any] = (), cards: Optional[str] = None) -> None:
        """The owner's words from a call, handled exactly as a text from them, so the call can do everything the
        chat can. Not echoed into the chat (owner: no text unless it is needed); the transcript keeps them.
        What they start is marked as this call's (``_FROM_CALL``), so its answer is read out on this call.
        ``call``: the reader of the call that heard the words (phone_call.Call.heard passes its own ``say``). The
        desk and the phone share one listener, and a call can hold the button while the other holds the listener:
        the words are marked with the call that heard them, not the one holding the listener, and that call takes
        the listener back, so its answer is read where it was asked. None: the
        listener's (a caller that does not say which call it is).
        ``on_call=False``: words typed in the Mac chat window (daemon ``_ipc_chat``), which take this path for
        its stop and answer handling but are typed, so nothing they start is read aloud.
        ``app``: the Eve Link app turn these typed words are (link_chat.py, with ``on_call=False``): what they
        start is marked as that turn's (``_FROM_APP``), so its lines go to the app and not to Telegram.
        ``grade``: the app's speed dial for that turn (GRADES, ``graded``); anything else is "auto".
        ``attachments``: the app turn's photos and files (link_uploads.Upload): the words and they go as one
        message with an image does in Telegram (``_image``), never as an answer to a waiting question.
        ``cards``: the card engine that app turn's client draws (link_chat.turn_engine); None follows the switch."""
        from ..link.link_chat import drawing

        reader = None
        if on_call:
            if call is not None and self._call_say != call:
                self._call_say = call                      # the hearing call takes the listener back (no re-warm)
            reader = self._call_say
        mark = _FROM_CALL.set(reader)
        app_mark = _FROM_APP.set(app)
        grade_mark = _APP_GRADE.set(grade if grade in GRADES else "auto")
        try:
            with drawing(cards):
                if attachments:
                    self._hear_attached(text, tuple(attachments))
                else:
                    self._hear(text, answer_context)
        finally:
            _APP_GRADE.reset(grade_mark)
            _FROM_APP.reset(app_mark)
            _FROM_CALL.reset(mark)

    def _hear(self, text: str, answer_context: object) -> None:
        chat = self._chat_id
        if chat is None or not text.strip():
            return
        if text.strip().lower().rstrip(".!?") in STOP_WORDS:
            # Stop withdraws all queued approvals too, rather than just answering
            # the top question with a no. This path also serves the Mac chat IPC.
            self._handle(Inbound(chat_id=chat, user_id=chat, text="stop", message_id=self._app_message_id()))
            return
        pending = self._live_question()
        if answer_context is not _UNCAPTURED_ANSWER and answer_context is not pending:
            self._to_call(chat, "The question changed while you were speaking. Please repeat your answer.", None)
            return
        # Spoken words take the spoken-answer rules. Text typed in the Eve Link app (``_FROM_APP``) takes the
        # typed rules (``_handle``: _answers_pending, _strict_answer), as Telegram text does: on the spoken path a
        # new request typed while a question waits was dropped, unheard, since an app turn has no call to read
        # "which one?" to (review, 2026-10-08).
        if pending is not None and pending.words and _FROM_APP.get() is None:
            self._spawn(self._hear_answer(chat, text.strip(), pending), "telegram-call-answer")
            return
        self._handle(Inbound(chat_id=chat, user_id=chat, text=text.strip(), message_id=self._app_message_id()))

    def _app_message_id(self) -> int:
        """The id a reaction lands on for the Eve Link app message being heard (link_reactions.Reactions.mint:
        negative, never a Telegram message's); 0 for words that are not an app turn's, as before."""
        turn = _FROM_APP.get()
        if turn is None:
            return 0
        try:
            return self.app_reactions.mint(turn)
        except ValueError:
            return 0

    def _hear_attached(self, text: str, uploads: tuple[Any, ...]) -> None:
        """Words with attachments from the Eve Link app: routed as a Telegram photo with its caption is."""
        chat = self._chat_id
        if chat is None:
            return
        size = sum(int(getattr(u, "size", 0)) for u in uploads)
        self._handle(Inbound(chat_id=chat, user_id=chat, text=text.strip(),
                             image=telegram_images.Attachment("app", size), uploads=uploads,
                             message_id=self._app_message_id()))

    def _to_call(self, chat_id: int, text: str, title: Optional[str]) -> None:
        """Read a message out on the phone call, when one is on: the owner's chat only, and not the call's own
        echo of what they said or a task's step-by-step progress."""
        say = self._call_reader()
        if say is None or chat_id != self._chat_id or not text:
            return
        if title and "progress" in title.lower():
            return
        try:
            say(text)
            turn_ledger.first_words()
        except Exception:  # noqa: BLE001 — a call that cannot read costs the reading, never the message
            log.exception("telegram: could not read a message out on the call")

    async def tell_owner(self, text: str, about: str = "", title: str = WATCH_TITLE,
                         buttons: Sequence[Choice] = ()) -> bool:
        """A watch alert (watch.Watcher.notify): a new message in the owner's chat, unasked. It goes into the
        chat's history and transcript as eve's, so "stop watching that" in reply has something to point at.
        Stealth does not hold it back: stealth is the desk's, and this is the phone. Returns whether it was sent:
        the watcher keeps an alert Telegram refused and sends it again (``_say`` would swallow the refusal).
        The history and the transcript get ``about``, a line the watcher builds from the watch alone: the alert
        itself can carry words from the web, and the brain reading them as its own words was a stored prompt
        injection (re-verification, 2026-09-25).

        ``buttons`` (2026-09-29): SAY buttons under the message, whose tap types their words, so a
        tap and the typed code word take one path (``_on_tap``). A keyboard Telegram refuses leaves the message
        plain, never unsent.

        While the owner is in Eve Link (an app turn's work, ``_FROM_APP``, or Telegram app-only), the buttons
        reach the app the way a picker's do (``_send_choices``): as the words that answer them (``reply_words``),
        which the owner types or taps back and which take the tap's own path (a code word).
        An app turn's message goes to the app's open stream, not to Telegram, when its words are eve's own
        (no separate ``about``); the transcript line, which the app's chat shows, carries the reply words."""
        if self._chat_id is None:
            return False
        self._to_call(self._chat_id, text, title)
        choices = list(buttons)[:MAX_INLINE_BUTTONS]
        on_app = bool(choices) and (_FROM_APP.get() is not None or self.config.app_only)
        noted = about or text
        shown = f"{noted}\n\n{reply_words(choices)}" if on_app else None     # the transcript's words
        if on_app and (not about or about == text):
            line = (f"**{title}**\n\n" if title else "") + f"{text}\n\n{reply_words(choices)}"
            if self._to_app(self._chat_id, line, "say"):
                self._note("eve", noted, said=shown)
                return True
        if buttons:
            board = _Keyboard(self._chat_id, SAY, list(buttons)[:MAX_INLINE_BUTTONS])
            self._register(board)
            rows = [[(c.label, key, c.style) for c, key in zip(board.choices, board.keys, strict=True)]]
            try:
                board.message_id = int(await self.api.send_inline(self._chat_id, text, rows, title=title) or 0)
            except asyncio.CancelledError:
                self._retire(board)
                raise
            except Exception as e:  # noqa: BLE001 — no buttons is a plain message, never no message
                self._retire(board)
                log.warning("telegram: buttons not sent (%s); sent as a plain message",
                            e if isinstance(e, BotApiError) else type(e).__name__)
            else:
                self._note("eve", noted, said=shown)
                return True
        try:
            await self.api.send_message(self._chat_id, text, title=title)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — BotApiError, a network error: not sent, tried again later
            log.warning("telegram: a watch alert was not sent (%s)", e if isinstance(e, BotApiError) else type(e).__name__)
            return False
        self._note("eve", noted, said=shown)
        return True
