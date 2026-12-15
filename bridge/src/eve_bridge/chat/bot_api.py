"""The Telegram Bot API: the only code that talks to Telegram, its muted twin for EVE_TELEGRAM=app, the log redaction that
keeps the bot's token out of every record, and `eve-bridge telegram-check`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from . import telegram_format as fmt
from . import telegram_images
from .config import _owner_ids
from .telegram_format import plain

# One logger for the whole door, under the name its log lines have always had.
log = logging.getLogger("eve_bridge.chat.telegram")

API_ROOT = "https://api.telegram.org"
POLL_TIMEOUT_SECS = 50              # long poll: Telegram holds the request open this long
MAX_CAPTION_CHARS = 1024            # Bot API limit on a photo caption
MAX_BUTTON_CHARS = 64
# Inline buttons (owner, 2026-09-23): a tap sends nothing to the chat, so a yes/no or a pick can never be
# mistaken for a message meant for Claude or eve. The Bot API hands each tap back as a callback_query whose
# callback_data is at most 64 bytes, so a button carries only a short key ("<generation>.<n>") and what the tap
# means stays here, on the Mac (TelegramInlet._taps). The generation is new at every start: a button left on a
# message from before a restart is answered "expired", never acted on.
ALLOWED_UPDATES = ("message", "callback_query")
MAX_TOAST_CHARS = 200               # answerCallbackQuery text


class BotApiError(Exception):
    """A Bot API failure. Carries a code and Telegram's description — never a URL, because the URL is
    the token."""

    def __init__(self, code: int, description: str) -> None:
        super().__init__(f"{code}: {description}")
        self.code = code
        self.description = description


_hidden_tokens: set[str] = set()
_plain_record_factory: Optional[Callable[..., logging.LogRecord]] = None


def _redacting_record_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
    assert _plain_record_factory is not None
    record = _plain_record_factory(*args, **kwargs)
    try:
        message = record.getMessage()
    except Exception:  # noqa: BLE001 — a record that cannot format is the logging module's to report
        return record
    for token in _hidden_tokens:
        if token in message:
            message = message.replace(token, "<token>")
            record.msg, record.args = message, None
    return record


def hide_token(token: str) -> None:
    """Keep the token out of every log record in the process, whoever writes it.

    httpx logs each request line at INFO, URL included, and the Bot API URL *is* the token. A filter on the
    "httpx" logger would miss httpcore's child loggers and anything else that quotes a URL (logger filters
    are not inherited), so the record factory is wrapped instead: every record is checked as it is made.
    Idempotent; ``unhide_tokens`` undoes it (tests)."""
    global _plain_record_factory
    if not token:
        return
    _hidden_tokens.add(token)
    if _plain_record_factory is None:
        _plain_record_factory = logging.getLogRecordFactory()
        logging.setLogRecordFactory(_redacting_record_factory)


def unhide_tokens() -> None:
    global _plain_record_factory
    _hidden_tokens.clear()
    if _plain_record_factory is not None:
        logging.setLogRecordFactory(_plain_record_factory)
        _plain_record_factory = None


class BotApi:
    """The Bot API methods eve uses. ``client`` is an ``httpx.AsyncClient`` (tests hand it one
    with a mock transport, so the real request and logging paths run)."""

    def __init__(self, token: str, client: Any = None) -> None:
        import httpx

        self._token = token
        self._httpx = httpx
        hide_token(token)
        self._client = client if client is not None else httpx.AsyncClient(
            timeout=httpx.Timeout(POLL_TIMEOUT_SECS + 15.0, connect=10.0))

    async def _call(self, method: str, data: dict[str, Any], files: Any = None) -> Any:
        url = f"{API_ROOT}/bot{self._token}/{method}"
        try:
            if files is not None:
                r = await self._client.post(url, data=data, files=files)
            else:
                r = await self._client.post(url, json=data)
        except self._httpx.HTTPError as e:
            # str(e) can carry the request URL. Keep the kind of failure, drop the rest, cut the chain.
            raise BotApiError(0, type(e).__name__) from None
        try:
            body = r.json()
        except ValueError:
            raise BotApiError(r.status_code, "reply was not JSON") from None
        if not isinstance(body, dict) or not body.get("ok"):
            description = str((body or {}).get("description") or "no description") if isinstance(body, dict) \
                else "malformed reply"
            code = (body or {}).get("error_code") if isinstance(body, dict) else None
            raise BotApiError(int(code) if isinstance(code, int) else r.status_code,
                              description.replace(self._token, "<token>"))
        return body.get("result")

    async def get_me(self) -> dict[str, Any]:
        result = await self._call("getMe", {})
        return result if isinstance(result, dict) else {}

    async def get_updates(self, offset: Optional[int], timeout: int = POLL_TIMEOUT_SECS) -> list[dict[str, Any]]:
        # "callback_query" is a tap on an inline button (TelegramInlet._on_tap); every other kind stays off.
        data: dict[str, Any] = {"timeout": timeout, "allowed_updates": list(ALLOWED_UPDATES)}
        if offset is not None:
            data["offset"] = offset
        result = await self._call("getUpdates", data)
        return [u for u in result if isinstance(u, dict)] if isinstance(result, list) else []

    async def receive_image(self, item: telegram_images.Attachment) -> telegram_images.ReceivedImage:
        return await telegram_images.download(self._client, self._call, self._token, item)

    async def send_message(self, chat_id: int, text: str, title: Optional[str] = None,
                           subtitle: Optional[str] = None, buttons: Sequence[str] = (), *,
                           reply_to: int = 0, force_reply: Optional[str] = None) -> None:
        """One message, composed by telegram_format (a bold ``title`` when the voice is not eve's, an
        italic ``subtitle`` when an identifier helps, the body as HTML paragraphs) and sent in pieces
        under the Bot API limit. A piece Telegram will not parse goes again as plain text: a message is
        never lost to markup. ``buttons`` become a one-time reply keyboard under the last piece: a tap
        sends that button's text as the owner's own message, so no callback path is needed. It is what
        a picker falls back to when its inline keyboard cannot be sent (TelegramInlet._send_choices).

        ``reply_to`` makes the first piece a reply to that message of the owner's (reply_parameters, with
        allow_sending_without_reply, so a request the owner has since deleted never stops the send).
        ``force_reply`` opens the owner's reply box on the last piece (ForceReply), with that text as the
        placeholder, or none when it is empty."""
        markup: Optional[dict[str, Any]] = None
        if buttons:
            markup = {"keyboard": [[{"text": b[:MAX_BUTTON_CHARS]}] for b in buttons],
                      "one_time_keyboard": True, "resize_keyboard": True}
        elif force_reply is not None:
            markup = {"force_reply": True, **({"input_field_placeholder": force_reply[:64]} if force_reply else {})}
        await self._send_pieces(chat_id, text, title, subtitle, markup, reply_to=reply_to)

    async def send_inline(self, chat_id: int, text: str, keyboard: Sequence[Sequence[tuple[str, str, str]]],
                          title: Optional[str] = None, subtitle: Optional[str] = None) -> int:
        """A message with an inline keyboard under its last piece → that piece's message id, which is what a
        later edit names. ``keyboard`` is rows of (label, callback_data, style); callback_data is a short key
        the inlet maps to what the tap means (1-64 bytes, InlineKeyboardButton), and style is "success",
        "danger", "primary" or "" for the app's own look. A tap sends nothing to the chat: it arrives as a
        callback_query (get_updates)."""
        rows = [[{"text": label[:MAX_BUTTON_CHARS], "callback_data": data, **({"style": style} if style else {})}
                 for label, data, style in row] for row in keyboard]
        return await self._send_pieces(chat_id, text, title, subtitle, {"inline_keyboard": rows})

    async def _send_pieces(self, chat_id: int, text: str, title: Optional[str], subtitle: Optional[str],
                           markup: Optional[dict[str, Any]], *, reply_to: int = 0) -> int:
        pieces = fmt.split(fmt.compose(text, title, subtitle))
        sent_id = 0
        for i, piece in enumerate(pieces):
            extra: dict[str, Any] = {}
            if reply_to > 0 and i == 0:
                extra["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
            if markup is not None and i == len(pieces) - 1:
                extra["reply_markup"] = markup
            try:
                result = await self._call("sendMessage", {"chat_id": chat_id, "text": piece,
                                                          "parse_mode": fmt.PARSE_MODE, **extra})
            except BotApiError as e:
                if e.code != 400 or "parse" not in e.description.lower():
                    raise
                log.warning("telegram: Telegram would not parse a message (%s); sent as plain text", e.description[:80])
                result = await self._call("sendMessage", {"chat_id": chat_id, "text": fmt.visible(piece), **extra})
            if isinstance(result, dict) and isinstance(result.get("message_id"), int):
                sent_id = result["message_id"]
        return sent_id

    async def edit_message(self, chat_id: int, message_id: int, text: str, title: Optional[str] = None,
                           subtitle: Optional[str] = None,
                           keyboard: Optional[Sequence[Sequence[tuple[str, str, str]]]] = None) -> None:
        """Rewrite one of the bot's own messages (editMessageText) and take its inline keyboard away: the
        empty ``inline_keyboard`` says so explicitly. ``keyboard`` (rows as in send_inline) keeps buttons on
        it instead: a progress message is edited with its Stop button still under it. Only the first piece:
        a prompt or a progress message is short. Unparseable markup goes again as plain text, as in
        send_message."""
        piece = fmt.split(fmt.compose(text, title, subtitle))[0]
        rows = [[{"text": label[:MAX_BUTTON_CHARS], "callback_data": key, **({"style": style} if style else {})}
                 for label, key, style in row] for row in (keyboard or ())]
        data: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": rows}}
        try:
            await self._call("editMessageText", {**data, "text": piece, "parse_mode": fmt.PARSE_MODE})
        except BotApiError as e:
            if e.code != 400 or "parse" not in e.description.lower():
                raise
            await self._call("editMessageText", {**data, "text": fmt.visible(piece)})

    async def drop_buttons(self, chat_id: int, message_id: int) -> None:
        """Take a message's inline keyboard away and leave its text (editMessageReplyMarkup)."""
        await self._call("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id,
                                                    "reply_markup": {"inline_keyboard": []}})

    async def answer_callback(self, query_id: str, text: str = "") -> None:
        """The answer every tap needs (answerCallbackQuery): until it comes, the owner's phone shows a
        progress bar on the button. ``text`` is a toast of 0-200 characters, or nothing."""
        data: dict[str, Any] = {"callback_query_id": query_id}
        if text:
            data["text"] = text[:MAX_TOAST_CHARS]
        await self._call("answerCallbackQuery", data)

    async def react(self, chat_id: int, message_id: int, emoji: str) -> None:
        """A reaction on one of the owner's messages: the receipt, instead of a line saying it arrived. An
        empty ``emoji`` takes the bot's reaction off again (setMessageReaction with an empty list)."""
        await self._call("setMessageReaction", {"chat_id": chat_id, "message_id": message_id,
                                                "reaction": [{"type": "emoji", "emoji": emoji}] if emoji else []})

    async def send_photo(self, chat_id: int, path: Path, caption: str = "") -> None:
        blob = await asyncio.to_thread(Path(path).read_bytes)
        await self._call("sendPhoto", {"chat_id": str(chat_id), "caption": plain(caption)[:MAX_CAPTION_CHARS]},
                         files={"photo": (Path(path).name, blob, mimetypes.guess_type(path)[0] or "image/jpeg")})

    async def send_document(self, chat_id: int, path: Path, caption: str = "") -> None:
        blob = await asyncio.to_thread(Path(path).read_bytes)
        await self._call("sendDocument", {"chat_id": str(chat_id), "caption": plain(caption)[:MAX_CAPTION_CHARS]},
                         files={"document": (Path(path).name, blob, "application/octet-stream")})

    async def typing(self, chat_id: int) -> None:
        """"typing…" under the bot's name for 5 s at most, or until its next message (sendChatAction). The
        inlet repeats it while work goes on (work_signs.WorkSigns.keep_typing)."""
        await self._call("sendChatAction", {"chat_id": chat_id, "action": "typing"})

    async def send_draft(self, chat_id: int, draft_id: int, text: str = "") -> None:
        """A draft in a private chat (sendMessageDraft): an empty ``text`` shows Telegram's "Thinking…"
        placeholder. ``draft_id`` is non-zero; the same id animates a change, a new one replaces the draft.
        A draft is not a message: it lasts 30 s, and the bot's next message clears it. The inlet sends only
        the empty placeholder (work_signs.WorkSigns.start_thinking)."""
        data: dict[str, Any] = {"chat_id": chat_id, "draft_id": draft_id}
        if text:
            data["text"] = text
        await self._call("sendMessageDraft", data)

    async def send_web_apps(self, chat_id: int, text: str, buttons: Sequence[tuple[str, str]]) -> None:
        """A message with inline ``web_app`` buttons, one per row: each opens its URL as a Mini App (with the
        owner's signed initData), not in a browser. Private chats only, which is all the door serves."""
        rows = [[{"text": label[:MAX_BUTTON_CHARS], "web_app": {"url": url}}] for label, url in buttons]
        await self._call("sendMessage", {"chat_id": chat_id, "text": text, "reply_markup": {"inline_keyboard": rows}})

    async def send_url_buttons(self, chat_id: int, text: str, buttons: Sequence[tuple[str, str]]) -> None:
        """A message with inline ``url`` buttons, one per row: each opens its link in the browser."""
        rows = [[{"text": label[:MAX_BUTTON_CHARS], "url": url}] for label, url in buttons]
        await self._call("sendMessage", {"chat_id": chat_id, "text": text, "reply_markup": {"inline_keyboard": rows}})

    async def send_photo_web_apps(self, chat_id: int, jpeg: bytes, caption: str,
                                  buttons: Sequence[tuple[str, str]]) -> None:
        """A picture (JPEG bytes, not a file) with inline ``web_app`` buttons under it: a finished app's
        screenshot and its Open button (apps_maker.ChatMaker). A multipart form carries every field as text, so
        the keyboard goes as JSON. The caption is written in code, not by a model, and leads with the app's own
        icon, so it is sent as it is (like send_web_apps), only cut to the caption limit."""
        rows = [[{"text": label[:MAX_BUTTON_CHARS], "web_app": {"url": url}}] for label, url in buttons]
        await self._call("sendPhoto", {"chat_id": str(chat_id), "caption": caption[:MAX_CAPTION_CHARS],
                                       "reply_markup": json.dumps({"inline_keyboard": rows})},
                         files={"photo": ("app.jpg", jpeg, "image/jpeg")})

    async def set_commands(self, commands: Sequence[tuple[str, str]], chat_id: int) -> None:
        """The / menu for one chat only (setMyCommands with a BotCommandScopeChat scope): the owner's
        private chat shows eve's code words, and no other chat's menu changes."""
        await self._call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in commands],
                                           "scope": {"type": "chat", "chat_id": chat_id}})

    async def close(self) -> None:
        await self._client.aclose()


def diagnose(environ: Any = None, api: Any = None) -> int:
    """`eve-bridge telegram-check`: is the token good, and what is my numeric id?

    Reads without acknowledging (no offset), so the daemon still sees every message afterwards. Prints
    ids and first names only — never what anyone wrote. Run it with the daemon's inlet off: Telegram
    allows one poller per bot and answers the second with 409."""
    env = os.environ if environ is None else environ
    token = (env.get("EVE_TELEGRAM_TOKEN") or "").strip()
    if not token:
        print("EVE_TELEGRAM_TOKEN is not set. Create a bot with @BotFather, then add the token to "
              "~/.config/eve-bridge/env.")
        return 1
    owners = _owner_ids(env.get("EVE_TELEGRAM_OWNER") or "")

    async def check() -> int:
        bot = api if api is not None else BotApi(token)
        try:
            me = await bot.get_me()
            print(f"token ok: the bot is @{me.get('username') or '?'}")
            updates = await bot.get_updates(None, timeout=0)
        except BotApiError as e:
            hint = {401: "the token is wrong", 404: "the token is malformed",
                    409: "another program is polling this bot (the daemon?): turn EVE_TELEGRAM off "
                         "and restart it, then run this again"}.get(e.code, "")
            print(f"the Bot API answered {e}" + (f" — {hint}" if hint else ""))
            return 1
        finally:
            if api is None:
                await bot.close()
        seen: dict[int, str] = {}
        for update in updates:
            msg = update.get("message") if isinstance(update, dict) else None
            sender = msg.get("from") if isinstance(msg, dict) else None
            if isinstance(sender, dict) and isinstance(sender.get("id"), int):
                seen[sender["id"]] = str(sender.get("first_name") or "")
        if not seen:
            print("no waiting messages. Send your bot any message from your phone, then run this again.")
        for uid, name in seen.items():
            mark = "  <- already an owner" if uid in owners else ""
            print(f"user id {uid} ({name}){mark}")
        if seen and not owners:
            print("put yours in ~/.config/eve-bridge/env as EVE_TELEGRAM_OWNER=<id>")
        return 0

    return asyncio.run(check())


class MutedBotApi(BotApi):
    """EVE_TELEGRAM=app: a BotApi that never reaches Telegram. Every send "works" (message id 0) and nothing
    leaves the Mac; polling is never asked of it (TelegramInlet.run waits instead). The inlet then behaves as it does
    with Telegram on, so app turns, calls, the watcher and the chief keep their one path; their lines reach the owner
    through the transcript, which the Eve Link app reads.

    Its sends are exactly what Telegram would have pushed to the phone, so they go to ``notifier`` (notify.py,
    ntfy.sh) when there is one: sendMessage, sendPhoto and sendDocument only, never an edit, "typing…", a draft, a
    reaction or a tap's answer. A reply to an Eve Link app turn goes to the app (TelegramInlet._to_app) and never
    gets here."""

    muted = True

    def __init__(self, token: str = "", notifier: Any = None) -> None:   # no HTTP client: nothing to reach
        self._token = ""
        self.dropped = 0                   # Bot API calls not made, for the log and tests
        self.notifier = notifier
        hide_token(token)                  # other code (the Mini App's pin) may still quote the token in a log line

    async def _call(self, method: str, data: dict[str, Any], files: Any = None) -> Any:
        self.dropped += 1
        if self.notifier is not None:
            self.notifier.offer_send(method, data)     # never blocks, never raises
        if method == "getUpdates":
            return []
        if method == "getMe":
            return {"id": 0, "is_bot": True, "username": "muted"}
        if method.startswith("send"):
            return {"message_id": 0}
        return True

    async def close(self) -> None:
        if self.notifier is not None:
            await self.notifier.close()
