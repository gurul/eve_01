"""Who may speak, and what they said: a raw Bot API update becomes an ``Inbound`` or a ``Tap`` from the owner, or nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from . import telegram_images
from .config import TelegramConfig


def _code_match(app: Any, hub: Any, text: str) -> Any:
    """An app's code-path command in ``text``, or None: the module's own ``match`` when it has one (it matches with
    no hub, so a switched-on app that is not set up can say so), else the hub's (the lights match their names)."""
    match = getattr(app.mod(), "match", None)
    if match is not None:
        return match(text)
    return hub.match(text) if hub is not None else None


@dataclass(frozen=True)
class Inbound:
    chat_id: int
    user_id: int
    text: str
    image: Optional[telegram_images.Attachment] = None
    message_id: int = field(default=0, compare=False)   # what a reaction lands on; 0 when unknown
    # A picker's tap, fed to _handle as its words: it means that picker's choice and nothing else, so it is
    # never taken as the answer to a different question that happens to be waiting.
    tapped: bool = field(default=False, compare=False)
    # Attachments from the Eve Link app (link_uploads.Upload, link_chat.py): with any, ``image`` is set too, so
    # the message takes the Telegram photo's path (_image), and _relay_image reads them from disk instead of
    # downloading.
    uploads: tuple[Any, ...] = field(default=(), compare=False)


def _attached(inbound: Inbound) -> str:
    """The history's note for what came with a message: "[image attached]", as Telegram's, or what the app sent."""
    if not inbound.uploads:
        return "[image attached]"
    pics = sum(1 for u in inbound.uploads if u.kind == "image")
    names = [u.name for u in inbound.uploads if u.kind != "image"]
    parts = ([f"{pics} images" if pics > 1 else "image"] if pics else []) + [f"file {n}" for n in names]
    return "[" + ", ".join(parts) + " attached]"


def _att_of(inbound: Inbound) -> Optional[list[dict[str, str]]]:
    """The transcript's ``att`` for an app message's attachments, or None."""
    if not inbound.uploads:
        return None
    from ..link.link_chat import att_record

    return att_record(list(inbound.uploads))


# accept() verdicts. OK carries an Inbound; the two *_LINE verdicts are the owner, so they get one fixed
# line back; every other verdict is a drop: no reply, no model call, the sender learns nothing.
OK, NOT_TEXT, FORWARDED = "ok", "not-text", "forwarded"


def accept(update: Any, config: TelegramConfig, now: float) -> tuple[str, Optional[Inbound]]:
    """Decide one update. Pure. ``now`` is wall-clock seconds (Telegram stamps messages in Unix time)."""
    if not isinstance(update, dict):
        return "malformed", None
    msg = update.get("message")
    if not isinstance(msg, dict):
        return "not-a-new-message", None         # edited_message, channel_post, callback_query, …
    sender, chat = msg.get("from"), msg.get("chat")
    if not isinstance(sender, dict) or not isinstance(chat, dict):
        return "malformed", None
    user_id, chat_id = sender.get("id"), chat.get("id")
    if not isinstance(user_id, int) or isinstance(user_id, bool) or not isinstance(chat_id, int):
        return "malformed", None
    if user_id not in config.owner_ids:
        return "stranger", None
    if sender.get("is_bot"):
        return "bot", None
    if chat.get("type") != "private" or chat_id != user_id:
        return "not-private", None               # a group the owner is in is other people's words too
    date = msg.get("date")
    if not isinstance(date, (int, float)) or now - float(date) > config.stale_secs:
        return "stale", None
    message_id = msg.get("message_id") if isinstance(msg.get("message_id"), int) else 0
    inbound = Inbound(chat_id=chat_id, user_id=user_id, text="", message_id=message_id)
    if any(key in msg for key in ("forward_origin", "forward_from", "forward_from_chat", "forward_sender_name",
                                  "forward_date")):
        return FORWARDED, inbound
    image = telegram_images.attachment(msg)
    if image is not None:
        caption = msg.get("caption")
        return OK, Inbound(chat_id, user_id, caption.strip() if isinstance(caption, str) else "", image, message_id)
    text = msg.get("text")
    if not isinstance(text, str) or not text.strip():
        return NOT_TEXT, inbound
    return OK, Inbound(chat_id=chat_id, user_id=user_id, text=text.strip(), message_id=message_id)


@dataclass(frozen=True)
class Tap:
    """A tap on one of eve's inline buttons, from the owner, in their private chat."""
    query_id: str
    chat_id: int
    user_id: int
    data: str                        # the button's key; "" when the query carries none
    message_id: int = 0              # the bot's message the button sits on; 0 when unknown


def accept_tap(update: Any, config: TelegramConfig) -> tuple[str, Optional[Tap]]:
    """Decide one callback_query update. Pure. The same rule as ``accept``: only an owner id, never a bot,
    and only in the owner's own private chat. A tap has no date to check for staleness (its message's date
    is when eve sent it); a stale button is caught by its key instead (TelegramInlet._on_tap)."""
    if not isinstance(update, dict):
        return "malformed", None
    query = update.get("callback_query")
    if not isinstance(query, dict):
        return "not-a-tap", None
    sender, msg = query.get("from"), query.get("message")
    if not isinstance(sender, dict) or not isinstance(query.get("id"), str):
        return "malformed", None
    user_id = sender.get("id")
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return "malformed", None
    if user_id not in config.owner_ids:
        return "stranger", None
    if sender.get("is_bot"):
        return "bot", None
    chat = msg.get("chat") if isinstance(msg, dict) else None
    if not isinstance(chat, dict) or chat.get("type") != "private" or chat.get("id") != user_id:
        return "not-private", None           # a button in a group, or one whose chat Telegram did not say
    message_id = msg.get("message_id") if isinstance(msg.get("message_id"), int) else 0
    data = query.get("data")
    return OK, Tap(query_id=query["id"], chat_id=user_id, user_id=user_id,
                   data=data if isinstance(data, str) else "", message_id=message_id)


def sender_id(update: Any) -> Optional[int]:
    """The numeric id behind an update, for the one log line a drop gets. Never the name, never the words."""
    if not isinstance(update, dict):
        return None
    for key in ("message", "edited_message", "channel_post", "callback_query"):
        msg = update.get(key)
        if isinstance(msg, dict) and isinstance(msg.get("from"), dict):
            uid = msg["from"].get("id")
            return uid if isinstance(uid, int) else None
    return None
