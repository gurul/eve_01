"""What leaves for the owner: messages, buttons and their taps, reactions, pictures and files.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
import textwrap
import time
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from ..core import turn_ledger
from ..link import link_reactions
from . import telegram_format as fmt
from .bot_api import MAX_CAPTION_CHARS, BotApiError
from .choices import ANSWER, SAY, STOP, TYPE, Choice, _Keyboard, reply_words, spoken_question
from .inbound import Inbound, Tap
from .lines import SEEN_REACTION, TAP_ANSWERED_LINE, TAP_EXPIRED_LINE
from .model_call import split_for_call
from .owner_files import MAX_DOCUMENT_BYTES, resolve_owner_path
from .turn_state import _FROM_APP

# One logger for the whole door, under the name its log lines have always had.
log = logging.getLogger("eve_bridge.chat.telegram")

RESENT_FILE_SECS = 600              # the same file to the same chat within this long is sent once
MAX_LIVE_BUTTONS = 256              # keys kept at once; the oldest go first
MAX_INLINE_BUTTONS = 24             # a picker shows at most this many; the full list is in its text


class MessagesMixin:
    """Everything sent to the owner.

    Part of TelegramInlet (telegram.py), whose ``__init__`` sets every attribute read here."""

    def _to_app(self, chat_id: Optional[int], text: str, kind: str = "say") -> bool:
        """One of eve's lines, for the Eve Link app turn this work began on (``_FROM_APP``) → whether the app
        has it. False (not an app turn, no link, or nobody reading) leaves it to Telegram, so nothing is lost."""
        turn = _FROM_APP.get()
        if turn is None or self.app_out is None or chat_id != self._chat_id or not text:
            return False
        try:
            heard = bool(self.app_out(turn, text, kind))
            if heard:
                turn_ledger.first_words()
            return heard
        except Exception as e:  # noqa: BLE001 — a broken link costs the app the line, never the owner
            log.warning("telegram: a line for the app was not delivered (%s); sent to Telegram", type(e).__name__)
            return False

    async def _unreact(self, chat_id: int, message_id: int) -> None:
        """Take the bot's reaction off a message (a 👀 whose image never arrived). Best effort, never raises."""
        try:
            await self._react(chat_id, message_id, "")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("telegram: could not take a reaction off (%s)", type(e).__name__)

    async def _react(self, chat_id: int, message_id: int, emoji: str) -> None:
        """Set eve's one reaction on an owner message ("" takes it off): an Eve Link app message's
        (link_reactions.Reactions, a negative id) in the app's store, which the app reads with its messages; any
        other in Telegram (setMessageReaction). Raises when it cannot be set."""
        if link_reactions.Reactions.is_app(message_id):
            self.app_reactions.set(message_id, emoji)
            return
        await self.api.react(chat_id, message_id, emoji)

    async def _say(self, chat_id: int, text: str, title: Optional[str] = None, subtitle: Optional[str] = None,
                   buttons: Sequence[str] = (), *, reply_to: int = 0, force_reply: Optional[str] = None) -> None:
        """Send one message. ``title`` names the voice or the event when it is not eve's own reply
        (telegram_format.compose); ``subtitle`` is an identifier that helps a person, or nothing;
        ``buttons`` are tap-to-send replies; ``reply_to`` is the owner's message this answers; ``force_reply``
        opens the reply box on it. A message Telegram refuses with a reply link or a reply box goes again
        without them: the words always matter more than the link.

        Work an Eve Link app turn began goes to the app instead (``_to_app``), and is not posted here; a free
        question (``force_reply``) goes as an "ask", which ends the app's stream for this turn so the owner's next
        text from the app can answer it. When the app is not reading, it comes here as before."""
        if self._to_app(chat_id, f"**{title}**\n\n{text}" if title else text,
                        "ask" if force_reply is not None else "say"):
            return
        if _FROM_APP.get() is not None:
            # An app turn's line nobody in the app is reading: Telegram cannot render OpenUI Lang, so a program
            # in it becomes one plain line pointing at the app (link_chat.strip_openui).
            from ..link.link_chat import strip_openui

            text = strip_openui(text)
        if (self._call_reader() is not None and chat_id == self._chat_id and title is None and not buttons
                and force_reply is None):
            # on a call: said, not texted, save what the owner needs in writing
            spoken, written = split_for_call(text)
            streamed, self._streamed = self._streamed, None
            if spoken and (streamed is None or split_for_call(streamed)[0] != spoken):
                self._to_call(chat_id, spoken, None)
            if not written:
                return
            text = written
        else:
            self._to_call(chat_id, text, title)
        extra: dict[str, Any] = {}
        if reply_to > 0:                              # an app message's id (negative) is no Telegram message
            extra["reply_to"] = reply_to
        if force_reply is not None:
            extra["force_reply"] = force_reply
        try:
            if buttons:
                await self.api.send_message(chat_id, text, title=title, subtitle=subtitle, buttons=list(buttons), **extra)
            else:
                await self.api.send_message(chat_id, text, title=title, subtitle=subtitle, **extra)
            turn_ledger.first_words()
            return
        except BotApiError as e:
            if not extra or e.code != 400:
                # Only Telegram refusing the link or the box (a 400) is worth a plain resend. A 429, a 5xx or a
                # network failure may come after earlier pieces of a long message went out, and a resend
                # would send them twice (review, 2026-09-23).
                log.warning("telegram: could not send (%s)", e)
                return
            log.warning("telegram: could not send with a reply link or reply box (%s); sending it plain", e)
        await self._say(chat_id, text, title=title, subtitle=subtitle, buttons=buttons)

    # -- inline buttons --
    def _register(self, board: _Keyboard) -> None:
        """Give each of a keyboard's choices a fresh short key. Old keys are forgotten past MAX_LIVE_BUTTONS,
        oldest first: a tap on one of those is "expired", as after a restart."""
        board.keys = []
        for choice in board.choices:
            self._tap_seq += 1
            key = f"{self._tap_gen}.{self._tap_seq}"
            board.keys.append(key)
            self._taps[key] = (board, choice)
        while len(self._taps) > MAX_LIVE_BUTTONS:
            del self._taps[next(iter(self._taps))]

    def _retire(self, board: Optional[_Keyboard], *, drop: bool = False) -> None:
        """Forget a keyboard's keys; with ``drop``, take its buttons off the message too (fail-soft)."""
        if board is None:
            return
        for key in board.keys:
            self._taps.pop(key, None)
        if drop and board.message_id and board.chat_id is not None:
            self._spawn(self._drop_buttons(board.chat_id, board.message_id), "telegram-edit")

    async def _send_choices(self, chat_id: Optional[int], text: str, board: _Keyboard, *,
                            title: Optional[str] = None, subtitle: Optional[str] = None,
                            fallback: Sequence[str] = (), per_row: int = 1, read_all: bool = False) -> bool:
        """Send ``text`` with the keyboard's buttons under it → True. When Telegram (or a fake) will not take
        an inline keyboard, the keys are forgotten and the message goes as it did before buttons: plain,
        or with ``fallback`` as a reply keyboard. The message is never lost for want of its buttons.

        A question or a picker from work an Eve Link app turn began goes to the app as words with the replies
        that answer it (the app has no buttons: the owner types one), and True keeps the question strict, as a
        sent keyboard does. A question goes as an "ask", which ends the app's stream for the turn. A progress
        card (Stop) and the relay's choices stay in Telegram, where they are edited and tapped."""
        if chat_id is None:
            return False
        if board.kind in (ANSWER, SAY) and board.choices:
            line = (f"**{title}**\n\n" if title else "") + f"{text}\n\n{reply_words(board.choices)}"
            if self._to_app(chat_id, line, "ask" if board.kind == ANSWER else "say"):
                return True
        # A progress card (STOP) is never read on a call: the task already got CALL_ON_IT, and its result is
        # spoken there, so "I'll text you the result. Say Stop." was false (owner, 2026-12-09, of the Voice PE:
        # "it doesnt need to do that for this connection"). The card is still texted, with its Stop button.
        if (self._call_reader() is not None and chat_id == self._chat_id and board.choices
                and board.kind != STOP):
            words = spoken_question(text, board.choices)
            # Purchase details must survive both the call's 1500-character message cap and its
            # 880-character sentence cap. Queue every part, including the final yes/no instruction.
            for piece in textwrap.wrap(words, width=400) if read_all else (words,):
                self._to_call(chat_id, piece, title)
        self._register(board)
        rows: list[list[tuple[str, str, str]]] = []
        for i, (choice, key) in enumerate(zip(board.choices, board.keys, strict=True)):
            if i % per_row == 0:
                rows.append([])
            rows[-1].append((choice.label, key, choice.style))
        try:
            board.message_id = int(await self.api.send_inline(chat_id, text, rows, title=title, subtitle=subtitle) or 0)
            turn_ledger.first_words()
            return True
        except asyncio.CancelledError:
            self._retire(board)
            raise
        except Exception as e:  # noqa: BLE001 — no buttons is today's message, never no message
            self._retire(board)
            log.warning("telegram: inline buttons not sent (%s); sent as a plain message",
                        e if isinstance(e, BotApiError) else type(e).__name__)
            await self._say(chat_id, text, title=title, subtitle=subtitle, buttons=fallback)
            return False

    async def _offer_picker(self, chat_id: int, text: str, choices: Sequence[Choice], *,
                            title: Optional[str] = None, subtitle: Optional[str] = None,
                            valid: Callable[[], bool] = lambda: True, fallback: Sequence[str] = ()) -> None:
        """A picker as inline buttons whose tap sends the button's words (SAY). Only the latest picker is
        live: a new one retires the last, whose buttons would now answer the wrong question."""
        self._retire(self._picker_board, drop=True)
        board = _Keyboard(chat_id, SAY, list(choices)[:MAX_INLINE_BUTTONS], valid=valid)
        self._picker_board = board
        await self._send_choices(chat_id, text, board, title=title, subtitle=subtitle, fallback=fallback)

    def _on_tap(self, tap: Tap) -> None:
        """One tap from the owner, decided here, synchronously, so two quick taps cannot both act. Every tap
        is answered (answerCallbackQuery), whatever it did. A key this run did not make, a keyboard already
        used, one for another chat or one whose moment has passed is answered and does nothing."""
        entry = self._taps.get(tap.data)
        board = entry[0] if entry is not None else None
        if (entry is None or board is None or board.chat_id != tap.chat_id
                or (board.message_id and tap.message_id and board.message_id != tap.message_id)):
            self._spawn(self._answer_tap(tap, TAP_EXPIRED_LINE, drop=True), "telegram-tap")
            return
        choice = entry[1]
        self._retire(board)
        if not board.valid():
            self._spawn(self._answer_tap(tap, TAP_EXPIRED_LINE, drop=True), "telegram-tap")
            return
        log.info("telegram: a %s button was tapped", board.kind)          # the kind, never the words
        if board.kind == ANSWER:
            future = board.future
            if future is None or future.done():
                self._spawn(self._answer_tap(tap, TAP_ANSWERED_LINE, drop=True), "telegram-tap")
                return
            # Exactly what a typed answer does (_handle): the waiting question gets these words. The prompt's
            # own code then edits the message to say what was decided.
            future.set_result(choice.value)
            self._note("user", choice.value, "relay" if future is self._permission_future else "say")
            self._spawn(self._answer_tap(tap, choice.done or choice.label), "telegram-tap")
            return
        self._spawn(self._answer_tap(tap, ("Typed " + choice.value) if board.kind == TYPE else choice.label,
                                     drop=True), "telegram-tap")
        if board.kind == TYPE:
            self._note("user", choice.label, "relay")               # as a typed reply is: the chat's record keeps the choice
            self._spawn(self._type_to_claude(tap.chat_id, choice.value, tapped=True), "telegram-claude")
        elif board.kind == STOP:
            if board.on_stop is not None:
                board.on_stop(tap.chat_id)
        else:
            self._handle(Inbound(chat_id=tap.chat_id, user_id=tap.user_id, text=choice.value, tapped=True))

    async def _answer_tap(self, tap: Tap, text: str, *, drop: bool = False) -> None:
        try:
            await self.api.answer_callback(tap.query_id, text)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — the spinner times out on its own; the tap already acted
            log.warning("telegram: could not answer a tap (%s)", e if isinstance(e, BotApiError) else type(e).__name__)
        if drop and tap.message_id:
            await self._drop_buttons(tap.chat_id, tap.message_id)

    async def _drop_buttons(self, chat_id: int, message_id: int) -> None:
        try:
            await self.api.drop_buttons(chat_id, message_id)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — buttons left on a message only answer "expired"
            log.debug("telegram: could not take buttons off a message (%s)", type(e).__name__)

    async def _settle_prompt(self, board: _Keyboard, body: str, line: str, title: Optional[str],
                             subtitle: Optional[str]) -> None:
        """A decided prompt, rewritten to say what was decided (``body`` then ``line``), its buttons gone
        (fail-soft: the decision stands whether or not the message changes). An edit holds one piece, on the
        message the buttons sit on, which is the last piece of a long prompt: rewriting it with the prompt's
        start would duplicate that and cut the outcome (review, 2026-09-23). A prompt longer than one piece
        loses its buttons instead, and the outcome goes as a short message of its own."""
        if not board.message_id or board.chat_id is None:
            return
        text = body + "\n\n" + line
        if len(fmt.split(fmt.compose(text, title, subtitle))) > 1:
            await self._drop_buttons(board.chat_id, board.message_id)
            await self._say(board.chat_id, line)
            return
        try:
            await self.api.edit_message(board.chat_id, board.message_id, text, title=title, subtitle=subtitle)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.debug("telegram: could not edit a prompt (%s)", type(e).__name__)
            await self._drop_buttons(board.chat_id, board.message_id)

    def _retire_options(self) -> None:
        """The relayed question's option buttons stop meaning anything once the owner types to Claude, the
        turn ends, or the relay moves: a late tap would type a number into whatever comes next."""
        board, self._options_board = self._options_board, None
        self._retire(board, drop=True)

    async def _receipt(self, chat_id: int, message_id: int, emoji: str, fallback: str = "") -> bool:
        """A reaction on the owner's own message in place of a one-line acknowledgement → True when it was
        set. When it cannot be (no message id to put it on, Telegram refused it, the network failed), the
        ``fallback`` line is sent instead, so the owner is never left without the receipt; with no fallback
        the failure is only logged (a 👀 is a status light, not something to confirm). Never raises."""
        try:
            if not message_id:
                raise BotApiError(0, "no message id")
            await self._react(chat_id, message_id, emoji)
            if emoji != SEEN_REACTION:
                self._seen_marks.discard(message_id)       # the 👀 was replaced
            return True
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — a receipt that fails must never cost the message or the loop
            log.warning("telegram: could not react (%s)%s", e if isinstance(e, BotApiError) else type(e).__name__,
                        "; said it instead" if fallback else "")
        if message_id in self._seen_marks and emoji != SEEN_REACTION:
            # The 👍 did not replace the 👀: take the 👀 off, so the message does not still say "on its way".
            self._seen_marks.discard(message_id)
            await self._unreact(chat_id, message_id)
        if fallback:
            await self._say(chat_id, fallback)
        return False

    # -- pictures and files for the owner --
    async def _send_media(self, chat_id: int, path: Optional[Path] = None, caption: str = "", *,
                          document: bool = False, data: Optional[bytes] = None, name: str = "",
                          buttons: Sequence[tuple[str, str]] = ()) -> None:
        """Every picture or file eve sends the owner goes through here (owner, 2026-10-09, in Eve Link: "It can't
        send attachments" / "Like images"; with Telegram app-only the photos went nowhere the owner could see). First a
        copy for the Eve Link app (``_keep_for_app``), then the Bot API exactly as before: Telegram when it is on,
        the notifier when it is muted (MutedBotApi). ``document``: sendDocument of ``path``; ``data`` (JPEG bytes):
        a picture with Web App ``buttons`` under it (a built app's, send_photo_web_apps); otherwise sendPhoto of
        ``path``. A Bot API failure is raised as before, unless the app has the copy: then the owner has the picture,
        and the failure is one warning line."""
        kept = await self._keep_for_app(path, data, name or (Path(path).name if path is not None else ""), caption)
        if kept and getattr(self.api, "muted", False) and _FROM_APP.get() is not None:
            # Asked for from the app, which shows it now: no ntfy push for what is already on the screen.
            return
        try:
            if data is not None:
                await self.api.send_photo_web_apps(chat_id, data, caption, buttons)
            elif document:
                await self.api.send_document(chat_id, path, caption)
            else:
                await self.api.send_photo(chat_id, path, caption)
        except Exception as e:  # noqa: BLE001 — re-raised unless the app has it
            if not kept:
                raise
            log.warning("telegram: a picture or file reached the app only (%s)", type(e).__name__)

    async def _send_app_photo(self, chat_id: int, jpeg: bytes, caption: str,
                              buttons: Sequence[tuple[str, str]]) -> None:
        """apps_maker.ChatMaker's ``send_photo``: a finished app's picture and its Open button (_send_media)."""
        await self._send_media(chat_id, caption=caption, data=jpeg, name="app.jpg", buttons=buttons)

    async def _keep_for_app(self, path: Optional[Path], data: Optional[bytes], name: str, caption: str) -> bool:
        """The app's copy of one picture or file → whether the app has it: the bytes into the link door's upload store
        (link_uploads.UploadStore.keep) and eve's ``media`` transcript line with ``att``, the caption as its text,
        which /api/link/messages returns as eve's message with the attachment. Over ``link_uploads.MAX_BYTES``, the
        line names the file instead (False). Nothing without the store or a transcript (no app to show it). The line
        is the transcript's only: never the model's chat history, since the model had the picture as its tool's
        result, and no prompt block reads the kind; the transcript ``read`` and ``search`` tools do show it, as one
        line of what was said that day. Never raises; logs carry sizes and kinds, never a name."""
        store = self.link_uploads
        if store is None or self._memory is None:
            return False
        from ..link import link_uploads
        from ..link.link_chat import att_record

        caption = (caption or "").strip()[:MAX_CAPTION_CHARS]
        try:
            if data is None:
                if path is None:
                    return False
                size = await asyncio.to_thread(lambda: Path(path).stat().st_size)
                if size > link_uploads.MAX_BYTES:
                    mb = max(1, round(size / (1024 * 1024)))
                    line = f"{name} ({mb} MB) is too large to show here."
                    self._record("eve", "media", f"{caption}\n{line}" if caption else line)
                    return False
                data = await asyncio.to_thread(Path(path).read_bytes)
            upload = await asyncio.to_thread(store.keep, data, name)
        except (link_uploads.UploadError, OSError, ValueError) as e:
            log.warning("telegram: no app copy of a picture or file (%s)", type(e).__name__)
            return False
        return self._record("eve", "media", caption, att=att_record([upload]))

    async def _send_screen(self, chat_id: int, caption: str, *, agent: Any = None) -> dict[str, Any]:
        agent = agent or (self._codex if self._codex_chat == chat_id else self._agent)
        shooter = getattr(agent, "browser_shot", None)
        if callable(shooter):
            # The Chrome lane (chrome_lane.py): the page in the owner's Chrome, full size — never the desktop.
            try:
                shot = await shooter()
            except Exception:  # noqa: BLE001
                shot = None
            if shot is not None:
                data, suffix, label = shot
                with tempfile.TemporaryDirectory(prefix='eve-browser-') as folder:
                    path = Path(folder) / ('browser' + suffix)
                    await asyncio.to_thread(path.write_bytes, data)
                    try:
                        await self._send_media(chat_id, path, (caption or label)[:MAX_CAPTION_CHARS])
                    except (BotApiError, OSError):
                        return {'ok': False, 'reason': 'The browser picture could not be delivered.'}
                return {'ok': True, 'sent': True, 'source': 'chrome_lane'}
        if (getattr(agent, 'provider', None) == 'codex'
                and (getattr(agent, 'browser_used', False) or getattr(agent, 'running', False))):
            shot = getattr(agent, 'browser_screenshot', None)
            if shot is None:
                return {'ok': False, 'reason': 'No verified picture from the task browser tab is available yet.'}
            # Reuse validated bytes from this task's own cua result, never the foreground desktop.
            with tempfile.TemporaryDirectory(prefix='eve-browser-') as folder:
                path = Path(folder) / ('browser' + shot.suffix)
                await asyncio.to_thread(path.write_bytes, shot.data)
                label = f"Task browser tab {agent.browser_tab_id} (last captured view)"
                try:
                    await self._send_media(chat_id, path, label)
                except (BotApiError, OSError):
                    return {'ok': False, 'reason': 'The browser picture could not be delivered.'}
            return {'ok': True, 'sent': True, 'source': 'task_browser'}
        path = await asyncio.to_thread(self._screen)
        if path is None:
            return {"ok": False, "reason": "could not capture the screen (is Screen Recording allowed for eve?)"}
        try:
            await self._send_media(chat_id, path, caption, name="Screen" + Path(path).suffix)
        finally:
            await asyncio.to_thread(lambda: Path(path).unlink(missing_ok=True))
        return {"ok": True, "sent": True}

    async def _send_file(self, chat_id: int, raw: str, caption: str) -> dict[str, Any]:
        real, why = resolve_owner_path(raw)
        if real is None:
            return {"ok": False, "reason": why}
        if real.is_dir():
            return {"ok": False, "reason": "that is a folder; name a file in it (list_files shows them)"}
        if not real.is_file():
            return {"ok": False, "reason": "not a regular file"}
        size = real.stat().st_size
        if size > MAX_DOCUMENT_BYTES:
            return {"ok": False, "reason": f"too big for Telegram ({size // (1024 * 1024)} MB; the limit is 50 MB)"}
        # The same file to the same chat once (owner, 2026-10-10: "why did it send two pictures"): a task hands over
        # the files it wrote, and the chat turn that waited on it then sent the same photo again.
        stat = real.stat()
        key = (chat_id, str(real), stat.st_size, stat.st_mtime_ns)
        now = time.time()
        sent_files = self.__dict__.setdefault("_sent_files", {})
        for k in [k for k, at in sent_files.items() if now - at > RESENT_FILE_SECS]:
            del sent_files[k]
        if key in sent_files:
            log.info("telegram: that file was just sent; not again (%d bytes)", size)
            return {"ok": True, "sent": real.name, "bytes": size, "note": "already sent a moment ago; not sent twice"}
        sent_files[key] = now
        await self._send_media(chat_id, real, caption, document=True)
        log.info("telegram: sent a file (%d bytes)", size)     # the size, never the name
        return {"ok": True, "sent": real.name, "bytes": size}

    async def _take_photo(self, note: str, chat_id: int) -> dict[str, Any]:
        if self._on_photo is None:
            return {"ok": False, "reason": "no camera to take a photo with right now"}
        shot = await self._on_photo(note)
        if not shot.get("ok") or not shot.get("path"):
            return {"ok": False, "reason": str(shot.get("reason") or "the camera gave no picture just now")}
        caption = str(shot.get("caption") or "")
        await self._send_media(chat_id, Path(shot["path"]), caption)
        return {"ok": True, "sent": True, "shows": caption}
