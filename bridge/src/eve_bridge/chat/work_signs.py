""""typing…" and "Thinking…": the signs a chat shows while eve or Claude works.
"""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any, Awaitable, Callable, Optional

from .bot_api import BotApiError
from .turn_state import _FROM_APP

# One logger for the whole door, under the name its log lines have always had.
log = logging.getLogger("eve_bridge.chat.telegram")

# "typing…" while eve or Claude works. Telegram shows a chat action for 5 s at most and clears it when the
# bot's next message arrives (sendChatAction), so it is sent again every 4 s, and only for a bounded number of
# ticks: a turn whose end is never seen (a lost Stop hook) stops showing it on its own. Counted in ticks, not
# clock time, so a slow network cannot stretch it and the tests need no clock (owner, 2026-09-23).
TYPING_EVERY_SECS = 4.0
TYPING_TURN_SECS = 120.0             # an eve text turn: most answer in seconds, a tool round in tens of seconds
TYPING_THINK_SECS = 300.0            # think_hard: the slow brain may take its whole timeout (think.py caps it at 300)
TYPING_RELAY_SECS = 300.0            # a relayed line, until Claude says something, asks, waits or ends its turn
# A "Thinking…" bubble while Claude works on a relayed line (owner, 2026-09-23; proposal 9 in
# docs/stackchan/telegram-bot-api.md). sendMessageDraft with an empty text shows Telegram's own "Thinking…"
# placeholder in the chat itself, not only "typing…" under the bot's name. It is private chats only (the
# owner's chat is one) and a draft lives 30 s, so it is sent again every DRAFT_REFRESH_SECS; any message the
# bot sends clears it, so it is shown again after each relayed message while the turn goes on. It replaces the
# relay's "typing…": the turn keeps its bubble between Claude's messages, where "typing…" stopped at the first.
#
# Only the empty placeholder is drafted, never Claude's words. The transcript tailer hands over whole text
# blocks, not tokens, and each block is sent as a real message within RELAY_BATCH_SECS; streaming a block into
# a draft first would only show it twice, and a draft that the final send never followed would lose it. So
# no text ever lives only in a draft. No Stop button (can_stop) either: stopping a Claude turn would mean an
# Esc keystroke into whatever window is frontmost (relay weakness 1).
#
# Fail-soft: the first draft Telegram refuses turns drafts off for the rest of the process, and the relay's
# "typing…" (TYPING_RELAY_SECS) takes over for the time left. EVE_TELEGRAM_DRAFTS=0 keeps "typing…".
DRAFT_REFRESH_SECS = 20.0            # a draft is "a temporary 30-second preview": sent again well inside that


class WorkSigns:
    """The signs of work in each chat, for TelegramInlet. It holds its own state and needs only the Bot API (``api``)
    and a ``sleep``; nothing here can fail a turn."""

    def __init__(self, api: Any, sleep: Callable[[float], Awaitable[None]], drafts: bool) -> None:
        self.api = api
        self._sleep = sleep
        # "typing…" per chat: why it is shown (an eve turn, think_hard, a relayed line) and how many more
        # ticks each reason is worth. One loop per chat sends it while any reason is left (_loop).
        self._reasons: dict[int, dict[str, int]] = {}
        self._tasks: dict[int, asyncio.Task] = {}
        # The reasons a question to the owner paused (pause), per chat, until it is answered. A reason that
        # ends meanwhile (Claude answered, its turn ended) is dropped here too, so it does not come back.
        self._paused: dict[int, dict[str, int]] = {}
        # "Thinking…" while a relayed Claude turn works (start_thinking): one draft loop at most, how many more
        # refreshes it is worth, and its draft id (a new one per turn, so a turn's bubble never animates from the
        # last one's). ``_drafts_ok`` goes False for good at the first refusal; the relay then uses "typing…".
        self._drafts_ok = drafts
        self._draft_task: Optional[asyncio.Task] = None
        self._draft_ticks = 0
        self._draft_id = 0

    def pause(self, chat_id: int) -> Callable[[], None]:
        """No "typing…" while a question waits on the owner → what brings it back once the question is over, except
        a reason that ended while the question waited (stop_typing drops it from the paused set).

        Only the outermost question in a chat owns the paused set: a question asked under another one adds
        to it and resumes nothing, so no "typing…" shows under the outer question still waiting (review,
        2026-09-23)."""
        owner = chat_id not in self._paused
        paused = self._paused.setdefault(chat_id, {})
        paused.update(self._end_typing(chat_id))

        def resume() -> None:
            if not owner:
                return
            if self._paused.get(chat_id) is paused:
                del self._paused[chat_id]
            for reason, ticks in paused.items():
                self.keep_typing(chat_id, reason, ticks * TYPING_EVERY_SECS)

        return resume

    def close(self) -> list[asyncio.Task]:
        """Every sign off, for a shutdown → the typing loops, cancelled, for the caller to wait on."""
        self.stop_thinking(None)
        typing = list(self._tasks.values())
        self._reasons.clear()
        self._tasks.clear()
        for job in typing:
            job.cancel()
        return typing

    async def said_while_thinking(self, chat_id: int) -> None:
        """A message just cleared the "Thinking…" draft, and Claude is still at work: show it again now, not at the
        next refresh."""
        if self._thinking:
            await self._show_draft(chat_id, self._draft_id)

    def extend_thinking(self) -> None:
        """Claude said something and works on: the draft's cap starts again from its last words."""
        if self._thinking:
            self._draft_ticks = max(1, math.ceil(TYPING_RELAY_SECS / DRAFT_REFRESH_SECS))

    # -- "typing…" while work goes on --
    def keep_typing(self, chat_id: Optional[int], reason: str, secs: float) -> None:
        """Show "typing…" in this chat for ``reason`` for about ``secs`` (in 4 s ticks), until
        ``stop_typing`` with the same reason. A second call for a reason already shown extends it, never
        doubles it: one loop per chat, one sendChatAction per tick, whatever the number of reasons. Not for work
        an app turn began (``_FROM_APP``): the owner is in Eve Link, which shows its own, and a "typing…" in a
        Telegram chat nobody wrote in would only puzzle them."""
        if chat_id is None or _FROM_APP.get() is not None:
            return
        reasons = self._reasons.setdefault(chat_id, {})
        reasons[reason] = max(reasons.get(reason, 0), max(1, math.ceil(secs / TYPING_EVERY_SECS)))
        task = self._tasks.get(chat_id)
        if task is None or task.done():
            # Not one of the inlet's jobs: it is not work to wait for, only a sign that work is going on.
            self._tasks[chat_id] = asyncio.ensure_future(self._loop(chat_id))

    def stop_typing(self, chat_id: Optional[int], reason: str) -> None:
        """Drop one reason; with none left, the loop ends now, so no "typing…" follows the reply. A reason
        paused under a question to the owner is dropped as well: it is over, and must not resume after the
        answer (review, 2026-09-23: the relay's "typing…" came back for minutes after Claude had finished)."""
        paused = self._paused.get(chat_id) if chat_id is not None else None
        if paused is not None:
            paused.pop(reason, None)
        reasons = self._reasons.get(chat_id) if chat_id is not None else None
        if reasons is None:
            return
        reasons.pop(reason, None)
        if not reasons:
            self._end_typing(chat_id)

    def _end_typing(self, chat_id: int) -> dict[str, int]:
        """Every reason at once, returned so ``_ask_user`` can put them back after the owner answers."""
        reasons = self._reasons.pop(chat_id, {})
        task = self._tasks.pop(chat_id, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        return reasons

    async def _loop(self, chat_id: int) -> None:
        try:
            while True:
                reasons = self._reasons.get(chat_id)
                if not reasons:
                    self._reasons.pop(chat_id, None)
                    return
                try:
                    await self.api.typing(chat_id)
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001 — a missing "typing…" is not worth more than a debug line
                    log.debug("telegram: typing failed (%s); not shown for this work", type(e).__name__)
                    self._reasons.pop(chat_id, None)
                    return
                for reason in list(reasons):
                    reasons[reason] -= 1
                    if reasons[reason] <= 0:
                        del reasons[reason]
                await self._sleep(TYPING_EVERY_SECS)
        finally:
            if self._tasks.get(chat_id) is asyncio.current_task():
                del self._tasks[chat_id]

    # -- "Thinking…" while a relayed Claude turn works --
    def start_thinking(self, chat_id: Optional[int]) -> None:
        """A line went into Claude's terminal: show the "Thinking…" draft until Claude asks, waits on the
        owner or ends its turn (``stop_thinking``), for TYPING_RELAY_SECS at most. With drafts off, or once
        Telegram has refused one, this is the relay's "typing…" exactly as before."""
        if chat_id is None:
            return
        if not self._drafts_ok:
            self.keep_typing(chat_id, "relay", TYPING_RELAY_SECS)
            return
        self._draft_ticks = max(1, math.ceil(TYPING_RELAY_SECS / DRAFT_REFRESH_SECS))
        if self._draft_task is None or self._draft_task.done():
            self._draft_id += 1                            # non-zero, and new for each turn
            # Not one of the inlet's jobs, as the typing loop is not: only a sign that work is going on.
            self._draft_task = asyncio.ensure_future(self._draft_loop(chat_id, self._draft_id))

    def stop_thinking(self, chat_id: Optional[int]) -> None:
        """The turn is not working any more (it asks, waits, ended, or the relay went off): no bubble is sent
        again. One already on the screen goes when the next message arrives, or by itself within 30 s."""
        self.stop_typing(chat_id, "relay")
        self._draft_ticks = 0
        task, self._draft_task = self._draft_task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    @property
    def _thinking(self) -> bool:
        return self._draft_task is not None and not self._draft_task.done() and self._draft_ticks > 0

    async def _draft_loop(self, chat_id: int, draft_id: int) -> None:
        try:
            while self._draft_ticks > 0 and self._drafts_ok:
                if not await self._show_draft(chat_id, draft_id):
                    return
                self._draft_ticks -= 1
                await self._sleep(DRAFT_REFRESH_SECS)
        finally:
            if self._draft_task is asyncio.current_task():
                self._draft_task = None

    async def _show_draft(self, chat_id: int, draft_id: int) -> bool:
        """One "Thinking…" placeholder → False when Telegram refused it. A refusal turns drafts off for the
        process and hands the time left to the relay's "typing…", so the owner still sees work going on."""
        try:
            await self.api.send_draft(chat_id, draft_id, "")
            return True
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — a missing bubble is cosmetic; "typing…" takes over
            log.warning("telegram: could not show a draft (%s); \"typing…\" from now on",
                        e if isinstance(e, BotApiError) else type(e).__name__)
            self._drafts_ok = False
            left, self._draft_ticks = self._draft_ticks, 0
            if left > 0:
                self.keep_typing(chat_id, "relay", left * DRAFT_REFRESH_SECS)
            return False
