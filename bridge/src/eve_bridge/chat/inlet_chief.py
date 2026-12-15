"""The chief of staff's hooks into the chat: its code words, its tools, and the callables the daemon lends it.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Any, Optional, Sequence

from ..chief import chief_card
from .choices import YES_NO, Choice
from .inbound import Inbound
from .lines import CHIEF_TITLE, CHIEF_WORD, JOBS_COMMAND
from .turn_state import _FROM_APP

# One logger for the whole door, under the name its log lines have always had.
log = logging.getLogger("eve_bridge.chat.telegram")

CHIEF_OFF_REASON = "the chief of staff is off on this computer (EVE_CHIEF)"
CHIEF_SNOOZE_AT = "09:00"             # "Tomorrow 9:00" on a reminder
MAX_APP_FILED = 64                 # app turns whose filed card is remembered (TelegramInlet.app_filed)


class ChiefMixin:
    """The chief of staff's side of the chat.

    Part of TelegramInlet (telegram.py), whose ``__init__`` sets every attribute read here."""

    def app_filed(self, turn: str) -> Optional[str]:
        """The id of the card Eve Link app turn ``turn`` filed through take_on (its first), or None."""
        return self._app_filed.get(turn)

    def _chief_waits(self) -> tuple[bool, bool]:
        """(a chief card waits on the owner's answer, a chief job is running): its Go, its question or its budget;
        a step under way. A ledger that cannot be read is both, the cautious reading."""
        if self.chief is None:
            return False, False
        try:
            cards = self.chief.ledger.open()
        except Exception:  # noqa: BLE001
            return True, True
        waiting = any(c.status == "waiting" and c.waiting_for in ("go", "question", "budget") for c in cards)
        running = any(p.status == "running" for c in cards for p in c.phases)
        return waiting, running

    # ---- the chief of staff (chief.py): lent by the daemon when EVE_CHIEF has it on ----
    def _chief_word(self, text: str) -> Optional[tuple[str, str]]:
        """("jobs", "" | card id) or (word, card id) for a chief code word, or None: always None while the chief is
        off, so the words go where they always went."""
        if self.chief is None:
            return None
        said = (text or "").strip().rstrip(".! ")
        jobs = JOBS_COMMAND.fullmatch(said)
        if jobs:
            return "jobs", (jobs.group(1) or "").lower()
        word = CHIEF_WORD.fullmatch(said)
        if word:
            return word.group(1).lower().replace("'", ""), word.group(2).lower()
        return None

    async def _chief_command(self, inbound: Inbound, verb: str, cid: str) -> None:
        """/jobs, "/jobs c12" and "<word> c12", by code (chief.py's own methods), never a model call. A word that
        sends its own message (done, happened: the receipt) is answered only when it could not act."""
        chief, chat = self.chief, inbound.chat_id
        if chief is None:
            return
        line = ""
        try:
            if verb == "jobs":
                line = chief.details(cid) if cid else chief.listing()
            elif verb == "go":
                r = chief.approve(cid, via="id")
                line = f"Go: {cid}, step {r['phase']}, runs now." if r.get("ok") else str(r.get("reason"))
            elif verb == "drop":
                r = chief.drop(cid)
                line = f"Dropped {cid}." if r.get("ok") else str(r.get("reason"))
            elif verb == "keep":
                r = chief.keep(cid)
                line = f"Kept {cid}." if r.get("ok") else str(r.get("reason"))
            elif verb == "done":
                r = await chief.done(cid)
                line = "" if r.get("ok") else str(r.get("reason"))
            elif verb == "raise":
                r = chief.raise_budget(cid)
                line = (f"{cid} may now spend ${r['usd']:.2f} and {r['minutes']} min." if r.get("ok")
                        else str(r.get("reason")))
            elif verb == "reopen":
                r = chief.reopen(cid)
                line = f"Reopened {cid}." if r.get("ok") else str(r.get("reason"))
            elif verb == "happened":
                r = await chief.happened(cid)
                card = chief.ledger.get(cid)
                line = (str(r.get("reason")) if not r.get("ok")
                        else "" if card is None or card.terminal else f"Noted. {cid} goes on.")
            elif verb == "didnt":
                r = chief.didnt(cid)
                line = str(r.get("say") or "") if r.get("ok") else str(r.get("reason"))
            elif verb == "tomorrow":
                day = (datetime.fromtimestamp(self._wall()) + timedelta(days=1)).date().isoformat()
                r = chief.snooze(cid, f"{day} {CHIEF_SNOOZE_AT}", said=inbound.text)
                line = f"Moved {cid} to {r['at']}." if r.get("ok") else str(r.get("reason"))
            elif verb == "change":
                # A correction in the owner's words needs a model to become a card; the chat's tools are take_on,
                # jobs_list and close_card, and a changed card is a new one: the card as it stands, and how.
                card = chief.ledger.get(cid)
                line = (f"There is no open card {cid}." if card is None or card.terminal else
                        chief_card.backbrief(card) + f"\nTo change it: drop {cid}, then tell me the job again "
                                                     "the way you want it.")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — a card word that breaks is a line, never a silence
            log.warning("telegram: the chief's %s failed (%s)", verb, type(e).__name__)
            line = "I couldn't do that just now."
        if line:
            await self._say(chat, line, title=CHIEF_TITLE)

    async def _chief_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """take_on, jobs_list or close_card. take_on and close_card get this turn's own words (``_turn_said``, taken by code from the
        owner's message, never from the model) for its door floor, and a reference to them (the transcript day
        and time). Its backbrief, composed by code, goes out here with Change and Drop; the turn then ends
        (``_think``). A card filed on an Eve Link app turn is recorded against that turn (``app_filed``)."""
        assert self.chief is not None
        ref = datetime.fromtimestamp(self._wall()).strftime("%Y-%m-%d %H:%M:%S")
        result = await self.chief.handle(name, args, said=self._turn_said, said_ref=ref, door="telegram")
        turn = _FROM_APP.get()
        if name == "take_on" and result.get("ok") and result.get("id") and turn is not None:
            self._app_filed.setdefault(turn, str(result["id"]))     # the card this app turn filed (link_chat)
            while len(self._app_filed) > MAX_APP_FILED:
                del self._app_filed[next(iter(self._app_filed))]
        if name == "take_on" and result.get("ok") and result.get("backbrief"):
            cid, text = str(result.get("id")), str(result["backbrief"])
            buttons = (Choice("Change", f"change {cid}", "primary"), Choice("Drop", f"drop {cid}", "danger"))
            result = {**result, "sent": await self.tell_owner(text, text, title=CHIEF_TITLE, buttons=buttons)}
        return result

    def _chief_line(self) -> str:
        """The chief's line for the turn's note (open cards, what waits on the owner), or ""."""
        if self.chief is None:
            return ""
        try:
            return self.chief.for_turn()
        except Exception as e:  # noqa: BLE001 — a ledger that cannot be read costs the line, never the turn
            log.warning("telegram: the chief's turn line is unavailable (%s)", type(e).__name__)
            return ""

    def _chief_spoke(self, text: str) -> None:
        """A message the owner sent through the Claude relay: the chief's breakpoint clock and their own actions
        on its cards, without the day's brief (that rides eve's own reply, _chief_heard)."""
        if self.chief is None:
            return
        try:
            self.chief.owner_spoke(text)
        except Exception as e:  # noqa: BLE001
            log.warning("telegram: the chief could not hear a relayed message (%s)", type(e).__name__)

    async def _chief_heard(self, chat_id: int, text: str) -> None:
        """The owner wrote: the chief hears it (their action cancels a queued nudge, 90 s later is a moment), and
        the day's first message gets the brief after the reply, with any problem the ledger had."""
        if self.chief is None:
            return
        try:
            extra = self.chief.heard(text)
        except Exception as e:  # noqa: BLE001
            log.warning("telegram: the chief could not hear the turn (%s)", type(e).__name__)
            return
        if extra:
            self._note("eve", extra)
            await self._say(chat_id, extra, title=CHIEF_TITLE)

    async def _chief_result(self, card: tuple[str, int], final: str, *, ok: bool, secs: float,
                            steps: Sequence[str]) -> None:
        """A chief's Mac step ended: its closing sentence and the agent's UI states go to the chief, which reads
        the evidence (chief_receipt) and sends the receipt. The wrappers hand ``ui_evidence`` on from whoever
        ran (app_reflex, chrome_lane, web_reader)."""
        if self.chief is None:
            return
        evidence = getattr(self._agent, "ui_evidence", None)
        evidence = list(evidence) if isinstance(evidence, (list, tuple)) else []
        try:
            await self.chief.on_agent_result(card[0], card[1], final, evidence, ok=ok, secs=max(0.0, secs),
                                             steps=list(steps))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — a result the chief cannot take leaves the step for its ceiling
            log.warning("telegram: the chief could not take %s step %d's result (%s)", card[0], card[1],
                        type(e).__name__)

    def chief_start(self, goal: str, *, card_id: str, n: int, floor: Optional[str] = None) -> dict[str, Any]:
        """The chief's Mac step (chief.StartTask): the same slot, the same agent and the same Stop as a texted task."""
        if self._chat_id is None:
            return {"ok": False, "reason": "there is no owner chat"}
        return self._start_task(goal, self._chat_id, card=(card_id, n), floor=floor)

    def chief_stop(self, card_id: str, n: int) -> None:
        """Stop the chief's step at its ceiling (chief.StopTask): only that step, never another task."""
        if self._chief_task == (card_id, n) and self._agent is not None and self.task_running \
                and not self._task_returned:
            self._agent.cancel(reason="the job's step reached its time limit")

    def chief_mac_free(self) -> bool:
        """The Mac can take a chief's step: tasks are on, no task runs, and the desk does not have it."""
        try:
            busy = bool(self._busy())
        except Exception:  # noqa: BLE001 — a slot that cannot be read is busy
            busy = True
        return (self._agent_enabled and self._agent_factory is not None and self._chat_id is not None
                and not self.task_running and not busy)

    async def chief_ask(self, text: str) -> str:
        """The chief's Go (chief.Ask), with Yes and No. Never while another question waits: its typed yes would
        answer this one. The history gets a line naming the card, not the Go's quoted pick. Firm: only a bare yes
        or no or a tap answers it, typed or spoken, relay or not; other words go on as a new message."""
        chat = self._chat_id
        if chat is None:
            raise RuntimeError("there is no owner chat to ask in")
        if self._awaiting_answer:
            raise RuntimeError("another question is waiting for the owner")
        cid = re.match(r"(c\d+),", text or "")
        about = f"(I asked your Go for {cid.group(1)}.)" if cid else "(I asked your Go.)"
        return await self._ask_user(text, chat, title=CHIEF_TITLE, choices=YES_NO, about=about, firm=True)

    async def chief_notify(self, text: str, about: str = "") -> bool:
        """The chief's messages (chief.Notify), through ``tell_owner``, with the buttons the card has now
        (chief.choices). The card is the first id in ``about``, a line the chief composes from the card."""
        cid = re.search(r"\bc\d+\b", about or "")
        buttons: tuple[Choice, ...] = ()
        if cid and self.chief is not None:
            try:
                buttons = tuple(Choice(label, word, "danger" if word.startswith("drop") else "")
                                for label, word in self.chief.choices(cid.group(0)))
            except Exception as e:  # noqa: BLE001 — no buttons is a plain message
                log.warning("telegram: the chief's buttons are unavailable (%s)", type(e).__name__)
        return await self.tell_owner(text, about, title=CHIEF_TITLE, buttons=buttons)
