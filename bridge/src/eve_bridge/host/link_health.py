"""Two small state machines over the board's acks: do our writes still land, and who waits for which ack."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Optional

from .common import log


class LinkHealth:
    """Whether the board answers its status polls, and how hard to push when it does not.

    The status ack is the only proof that host→board writes land (BoardLink._status_poller). ``escalation`` counts the
    episodes of missed acks: the first gets a reconnect, the second a board reset."""

    MISSED_LIMIT = 2          # ~2min of unanswered polls before reconnecting

    def __init__(self) -> None:
        self.sent_at: Optional[float] = None
        self.missed = 0
        self.escalation = 0   # consecutive missed-ack episodes
        self.clean_polls = 0  # consecutive answered watchdog polls (resync acks excluded)

    def polled(self) -> None:
        """A watchdog poll is about to go out."""
        self.sent_at = time.monotonic()

    def overdue(self) -> bool:
        """Called before each poll: True when the last MISSED_LIMIT polls went unanswered, which starts an episode."""
        if self.sent_at is None:
            return False
        self.missed += 1
        # A missed poll ends the clean streak: de-escalation needs
        # CONSECUTIVE answered polls, or a link that answers every
        # other poll would keep resetting the escalation.
        self.clean_polls = 0
        if self.missed < self.MISSED_LIMIT:
            return False
        self.missed = 0
        self.sent_at = None
        # Escalate: first a plain reconnect (which now holds the
        # port closed for a while — the only host-side action that
        # ever revived this wedge); if acks are STILL missing a
        # cycle later, the wedge is board-side (its RX died while
        # TX kept going) and we pulse RTS to reboot it. The
        # escalation counter survives a lone post-reopen ack —
        # the field pattern is a flap, not a clean recovery — and
        # only a streak of clean polls (see answered) resets it.
        self.escalation += 1
        log.info("ack escalation → %d", self.escalation)
        return True

    def reset_sent(self) -> None:
        """The board is being rebooted: the next episode starts from the first step again."""
        self.escalation = 0
        self.clean_polls = 0

    def answered(self) -> None:
        """A status ack arrived.

        A status reply proves the write path works RIGHT NOW — but the
        observed wedge pattern is flapping: a fresh reopen restores TX
        for one exchange (63-183s) and then goes deaf again. Zeroing the
        escalation on any single ack meant pulse_reset could never fire.
        Only a streak of clean poll cycles de-escalates; a single ack just
        marks the poll answered.

        Only an ack that answers an OUTSTANDING watchdog poll counts.
        The {"cmd":"status"} in _send_resync goes out on every reconnect
        and is answered by the same fresh link that then goes deaf; when
        it counted, "resync ack + one poll ack" made the streak of two
        after every reconnect and the RTS pulse never fired."""
        answered_poll = self.sent_at is not None
        self.sent_at = None
        self.missed = 0
        if not answered_poll:
            return
        self.clean_polls += 1
        if self.escalation and self.clean_polls >= 2:
            log.info("status acks stable for %d clean polls — "
                     "resetting ack escalation (was %d)",
                     self.clean_polls, self.escalation)
            self.escalation = 0


class AckWaiters:
    """Futures awaiting a specific ack type, oldest first. Used by folder_push's chunk-by-chunk flow control.
    ``n``, when not None, is the ack's "n" the waiter expects."""

    def __init__(self) -> None:
        self._waiting: list[tuple[str, Optional[int], asyncio.Future[dict[str, Any]]]] = []

    def expect(self, ack_type: str, n: Optional[int] = None) -> asyncio.Future[dict[str, Any]]:
        """Register a waiter for ``ack_type`` NOW, before the request goes out,
        and return its future; pass it to wait(waiter=...). Registering
        after the send left a window in which the board's ack reached the
        router with no waiter and was dropped."""
        # Waiters whose request never went out (the send failed) were cancelled
        # by their caller; prune them here.
        self._waiting = [w for w in self._waiting if not w[2].done()]
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._waiting.append((ack_type, n, fut))
        return fut

    async def wait(self, waiter: asyncio.Future[dict[str, Any]], timeout: float) -> dict[str, Any]:
        try:
            return await asyncio.wait_for(waiter, timeout=timeout)
        finally:
            self._waiting = [w for w in self._waiting if w[2] is not waiter]

    def route(self, ack: Any, obj: dict[str, Any]) -> None:
        """Hand an ack (char_begin, file, chunk, file_end, char_end, name, owner, unpair, etc.) to the
        oldest waiter that registered for that ack type. A waiter that names
        an "n" takes only a successful ack carrying that n: a late ack from a
        timed-out request must not answer the next one (firmware failure acks
        carry n=0, so those still match)."""
        for waiter_type, want_n, fut in self._waiting:
            if waiter_type != ack or fut.done():
                continue
            if want_n is not None and obj.get("ok") and obj.get("n") != want_n:
                log.debug("ack %s n=%r is stale (waiting for n=%r) — ignored",
                          ack, obj.get("n"), want_n)
                continue
            fut.set_result(obj)
            break
