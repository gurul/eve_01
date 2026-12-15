"""What one message from the owner does: code words first, then whatever it answers or is relayed to, then a turn.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
from typing import Any, Optional

from ..apps import app_registry
from ..coding import claude_launch
from ..core import tool_gate, turn_ledger
from ..link import link_reactions
from ..routing import quick_answers, small_talk
from ..services import opentable
from . import chat_log, rundown
from .config import _lite
from .inbound import FORWARDED, NOT_TEXT, Inbound, Tap, _code_match, accept, accept_tap, sender_id
from .lines import (
    AMERICA_COMMAND,
    APPS_WORDS,
    CHIEF_WORD,
    CLAUDE_OFF,
    CLAUDE_ON,
    CLAUDE_PREFIX,
    CODEX_IN_USE_LINE,
    EVE_PREFIX,
    FORWARDED_LINE,
    HELLO_LINE,
    JOBS_COMMAND,
    LITE_NOT_HERE,
    MEET_COMMAND,
    MUSE_OFF,
    MUSE_ON,
    NOT_TEXT_LINE,
    SCREEN_NOW,
    SEEN_REACTION,
    SPEND_WORDS,
    STEALTH_OFF,
    STEALTH_OFF_LINE,
    STEALTH_ON,
    STEALTH_ON_LINE,
    STICK_NEW_WORDS,
    STICK_WORDS,
    STOP_WORDS,
    WATCH_COMMAND,
    WATCH_OFF_LINE,
    WATCH_WORDS,
)
from .turn_state import _APP_GRADE, _ARRIVED, _FROM_APP, _FROM_CALL
from .work_signs import TYPING_TURN_SECS

# One logger for the whole door, under the name its log lines have always had.
log = logging.getLogger("eve_bridge.chat.telegram")

class InboundMixin:
    """One message in, decided and sent on its way.

    Part of TelegramInlet (telegram.py), whose ``__init__`` sets every attribute read here."""

    def _dispatch(self, update: Any) -> None:
        """Decide one update and return at once: a turn is a job, so a slow one never stops the poll."""
        if isinstance(update, dict) and "callback_query" in update:
            verdict, tap = accept_tap(update, self.config)
            if tap is None:
                uid = sender_id(update)
                query = update.get("callback_query")
                if (uid in self.config.owner_ids and isinstance(query, dict)
                        and isinstance(query.get("id"), str)):
                    # The owner's own tap outside their private chat: nothing acts on it, but it is answered,
                    # empty, so their button does not spin until Telegram gives up (review, 2026-09-23). A
                    # stranger's tap stays unanswered: the sender learns nothing.
                    self._spawn(self._answer_tap(Tap(query["id"], 0, uid, ""), ""), "telegram-tap")
                if uid is not None and uid not in self._dropped_ids and len(self._dropped_ids) < 256:
                    self._dropped_ids.add(uid)
                    log.info("telegram: dropped a tap (%s) from user id %d", verdict, uid)
                return
            self._on_tap(tap)
            return
        verdict, inbound = accept(update, self.config, self._wall())
        if inbound is None:
            uid = sender_id(update)
            if uid is not None and uid not in self._dropped_ids and len(self._dropped_ids) < 256:
                # Once per id: enough to find your own number in the log, not enough to be flooded.
                self._dropped_ids.add(uid)
                log.info("telegram: dropped a message (%s) from user id %d", verdict, uid)
            return
        if verdict == FORWARDED:
            self._spawn(self._say(inbound.chat_id, FORWARDED_LINE), "telegram-say")
            return
        if verdict == NOT_TEXT:
            self._spawn(self._say(inbound.chat_id, NOT_TEXT_LINE), "telegram-say")
            return
        self._handle(inbound)

    def _handle(self, inbound: Inbound) -> None:
        """One accepted message from the owner, routed. A picker's tap comes here too, with the button's
        words as its text (``_on_tap``), so a tap and a typed reply do exactly the same thing. In eve lite a code
        word of a feature it does not have is answered first (``_lite_code_word``)."""
        if _lite() and self._lite_code_word(inbound):
            return
        if (self._purchases is not None and self._purchases.active(inbound.chat_id)
                and inbound.image is None and inbound.text.strip().lower().rstrip(".!?") in STOP_WORDS):
            # A relay listing or folder picker must never defer withdrawal of
            # purchase consent until after an already answered prompt submits.
            self._route_stop(inbound.chat_id)
            return
        opentable_command = opentable.COMMAND.fullmatch(inbound.text.strip())
        if opentable_command is not None:
            self._spawn(self._opentable_command(inbound, (opentable_command.group(1) or "").strip()),
                        "telegram-opentable")
            return
        america_command = AMERICA_COMMAND.fullmatch(inbound.text.strip())
        if america_command is not None:
            self._start_america_command(inbound, (america_command.group(1) or "").strip())
            return
        if self._answer_america_question(inbound):
            return
        if self._claude_on_job is not None and not self._claude_on_job.done():
            # routed once "claude on" has decided: never ahead of it
            arrived = _ARRIVED.get()
            self._held.append((inbound, _FROM_CALL.get(), self._question_seq if arrived is None else arrived))
            return
        if inbound.image is not None:
            if self._image_waits():
                self._spawn(self._say(inbound.chat_id, "Please answer the pending question in a separate text, then resend the image."), "telegram-say")
                return
            for_eve = EVE_PREFIX.match(inbound.text)
            target = "eve" if for_eve else ("codex" if self._codex_chat == inbound.chat_id
                                               else "claude" if self.claude else "eve")
            if for_eve:
                inbound = dataclasses.replace(inbound, text=for_eve.group(2).strip())
            self._spawn(self._image(inbound, target, self._codex_epoch, claude_epoch=self._claude_epoch),
                        "telegram-image")
            return
        meet_ask = MEET_COMMAND.match(inbound.text.strip())
        if meet_ask:
            # eve's own command, from eve's own menu: by code, ahead of both relays and any open picker
            self._note("user", inbound.text, "command")
            self._spawn(self._meet_command(inbound.chat_id, (meet_ask.group(1) or "").strip()), "telegram-meet")
            return
        word = inbound.text.lower().rstrip(".! ")
        if re.fullmatch(r"/watch(es|list)?@\w+", word):
            word = word.split("@", 1)[0]                 # "/watch@EveBot", as a menu in a group sends it
        watch_ask = WATCH_COMMAND.match(inbound.text.strip())
        if watch_ask:
            # a model turn, worded as the owner would say it, with the watch tools
            inbound = dataclasses.replace(inbound, text="Watch " + watch_ask.group(1).strip())
            word = inbound.text.lower().rstrip(".! ")
        # "/watch <words>" is never an answer to an open "new claude" tree (it was taken as a folder name)
        if not watch_ask and not re.match(r"/?claude[ _](on|off)\b", word) and self._launch_dispatch(inbound, word):
            return
        if rundown.matches(inbound.text):
            self._spawn(self._turn(inbound), "telegram-rundown")
            return
        command = re.fullmatch(r"/?codex(?:\s+([^:].*))?", inbound.text.strip(), re.I)
        if command:
            argument = (command.group(1) or '').strip()
            verb, _, remainder = argument.partition(' ')
            action, selection = (verb.lower(), remainder.strip() or None) if verb.lower() in {
                'on', 'off', 'use', 'status'} else ('use', argument) if argument else ('on', None)
            if not self._codex_switch(inbound.chat_id, action, selection):
                self._spawn(self._say(inbound.chat_id, CODEX_IN_USE_LINE), "telegram-say")
            return
        if word in STOP_WORDS:
            self._route_stop(inbound.chat_id)
            return
        self._chat_id = inbound.chat_id
        if word in MUSE_ON or word in MUSE_OFF:
            self._note("user", inbound.text, "command")
            self.set_muse(word in MUSE_ON, chat_id=inbound.chat_id)
            return
        claude_on_target = re.fullmatch(r"/?claude[ _]on\s+(.+)", word)
        if word in CLAUDE_ON or word in CLAUDE_OFF or claude_on_target:
            self._claude_switch(inbound, word not in CLAUDE_OFF,
                                claude_on_target.group(1).strip() if claude_on_target else "", note=True)
            return
        codex_text = re.match(r"^/?codex\s*:\s*(.+)$", inbound.text, re.I | re.S)
        # "eve: yes" while a prompt with buttons waits is words for eve: the prefix came off on the way
        # (below), and the "yes" left over must not answer the prompt (review, 2026-09-23: it allowed an rm).
        addressed_eve = False
        if codex_text:
            # Codex traffic is in the transcript (the words were said), never in the model's history: there it
            # is one note that it was passed on (the chat log's).
            self._record("user", "relay", inbound.text)
            self._event("The owner passed to Codex: " + chat_log.note_text(codex_text.group(1)))
            self._spawn(self._codex_send(inbound.chat_id, codex_text.group(1), self._codex_epoch,
                                         message_id=inbound.message_id), "telegram-codex")
            return
        # "/watch <words>" is eve's own command, from eve's own menu: like a code word it skips both relays
        # and reaches the brain. It used to be typed into the session.
        if (self._codex_chat == inbound.chat_id
                and word not in STEALTH_ON + STEALTH_OFF + APPS_WORDS + SPEND_WORDS + WATCH_WORDS
                and word not in STICK_WORDS + STICK_NEW_WORDS
                and not watch_ask
                and not SCREEN_NOW.match(inbound.text)
                and self._chief_word(inbound.text) is None
                and not self._answers_pending(inbound.text)):
            for_eve = EVE_PREFIX.match(inbound.text)
            if for_eve is None:
                self._record("user", "relay", inbound.text)
                self._event("The owner passed to Codex: " + chat_log.note_text(inbound.text))
                self._spawn(self._codex_send(inbound.chat_id, inbound.text, self._codex_epoch,
                                             message_id=inbound.message_id), "telegram-codex")
                return
            inbound = dataclasses.replace(inbound, text=for_eve.group(2).strip())
            word = inbound.text.lower().rstrip(".! ")
            addressed_eve = True
        typed = CLAUDE_PREFIX.match(inbound.text)
        if typed:
            self._note("user", inbound.text, "relay")
            self._spawn(self._type_to_claude(inbound.chat_id, typed.group(2).strip(), inbound.message_id),
                        "telegram-claude")
            return
        if (word in STEALTH_ON or word in STEALTH_OFF or word in APPS_WORDS or word in SPEND_WORDS
                or word in STICK_WORDS or word in STICK_NEW_WORDS
                or word in WATCH_WORDS or SCREEN_NOW.match(inbound.text)
                or self._chief_word(inbound.text) is not None):
            pass                                          # eve's own code words, relay or not
        elif self.muse and not watch_ask and not self._answers_pending(inbound.text):
            # Muse on: the owner's words are for Muse, "eve: ..." for eve. eve's own code words stay eve's (above).
            for_eve = EVE_PREFIX.match(inbound.text)
            if for_eve is None:
                self._record("user", "relay", inbound.text)
                self._spawn(self._muse_send(inbound.chat_id, inbound.text), "telegram-muse")
                return
            inbound = dataclasses.replace(inbound, text=for_eve.group(2).strip())
            word = inbound.text.lower().rstrip(".! ")
            addressed_eve = True
        elif self.claude and not watch_ask and not self._answers_pending(inbound.text):
            # Relay on: the chat IS the terminal. A yes/no while Claude is asking answers Claude (below);
            # "eve: ..." is for eve; everything else is typed into the session. With Allow/Deny on the
            # screen, only a clear yes/no is the answer: other words still go to Claude, the prompt waits.
            for_eve = EVE_PREFIX.match(inbound.text)
            if for_eve is None:
                self._note("user", inbound.text, "relay")
                self._spawn(self._type_to_claude(inbound.chat_id, inbound.text, inbound.message_id),
                            "telegram-claude")
                return
            inbound = dataclasses.replace(inbound, text=for_eve.group(2).strip())
            word = inbound.text.lower().rstrip(".! ")
            addressed_eve = True
        if word in APPS_WORDS:
            self._note("user", inbound.text, "command")
            self._spawn(self._open_apps(inbound.chat_id), "telegram-apps")
            return
        if word in SPEND_WORDS:
            self._note("user", inbound.text, "command")
            self._spawn(self._spend_now(inbound.chat_id), "telegram-spend")
            return
        if word in STICK_WORDS or word in STICK_NEW_WORDS:
            self._note("user", inbound.text, "command")
            self._spawn(self._stick_link(inbound.chat_id, word in STICK_NEW_WORDS), "telegram-stick")
            return
        chief_word = self._chief_word(inbound.text)
        if chief_word is not None:
            # the chief's own words, by code: never a model call, never an answer to a question waiting
            self._note("user", inbound.text, "command")
            self._spawn(self._chief_command(inbound, *chief_word), "telegram-chief")
            return
        if word in WATCH_WORDS:
            self._note("user", inbound.text, "command")
            self._spawn(self._say(inbound.chat_id, self._watcher.listing() if self._watcher is not None
                                  else WATCH_OFF_LINE, title="Watching"), "telegram-watches")
            return
        if word in STEALTH_ON or word in STEALTH_OFF:
            self._note("user", inbound.text, "command")
            self._set_stealth(inbound.chat_id, word in STEALTH_ON)
            return
        if SCREEN_NOW.match(inbound.text):
            self._note("user", inbound.text, "command")
            self._spawn(self._screen_now(inbound.chat_id), "telegram-screen")
            return
        if (not inbound.tapped and not (addressed_eve and self._pending_strict)
                and self._answers_pending(inbound.text)):
            # A task is waiting on the human. This message is the answer, and only the answer.
            if self._pending_answer_chat is not None and self._pending_answer_chat != inbound.chat_id:
                self._spawn(self._say(inbound.chat_id, "A question is waiting in another owner chat."), "telegram-say")
                return
            # An Allow/Deny answer is said to Claude, not to eve: a relay line, as the prompt it answers is.
            kind = "relay" if self._pending_answer is self._permission_future else "say"
            self._pending_answer.set_result(self._strict_answer(inbound.text))
            self._note("user", inbound.text, kind)
            return
        if word == "/start":
            self._spawn(self._say(inbound.chat_id, HELLO_LINE), "telegram-say")
            return
        # eve's apps' code paths (app_registry.by_code): a plain command done by code, no model turn. The TV first:
        # a light named "TV strip" would claim "turn on the tv", and the TV's matcher leaves "play the music on the
        # tv" to Spotify's transfer. The camera's patterns all name the camera, so no TV, light or music command
        # reaches it.
        for app in app_registry.by_code():
            hub = getattr(self, "_" + app.slot, None)
            cmd = None if inbound.tapped else _code_match(app, hub, inbound.text)
            if cmd is None:
                continue
            if hub is None:
                mod = app.mod()
                if getattr(mod, "NOT_SET_UP_LINE", None) and mod.enabled():
                    # a command for an app that is switched on but not set up: say so, rather than send it to a
                    # model with none of its tools
                    self._spawn(self._say(inbound.chat_id, mod.NOT_SET_UP_LINE), "telegram-" + app.slot)
                    return
                continue
            self._spawn(self._app_by_code(app, hub, inbound, cmd), "telegram-" + app.slot)
            return
        ask = None if inbound.tapped else self._quick.match(inbound.text)
        if ask is not None:
            # the time, the weather, a sum...: answered by code, no model turn and no search (quick_answers.py)
            self._spawn(self._quick_answer(inbound, ask), "telegram-quick")
            return
        if self._withdraw(inbound, addressed_eve):
            return                                        # the waiting turn reads the words: no second turn
        # Every code path above has had its say: a small-talk phrase may now be answered by the small-talk lane,
        # inside the turn (small_talk.py, _small_talk_lane), before the routers, the prompt and the brain.
        steer = self._steer_entry(inbound, addressed_eve)
        if steer is None:
            self._spawn(self._turn(inbound, lane=True), "telegram-turn")
        else:
            self._spawn(self._turn(inbound, lane=True, steer=steer), "telegram-turn")

    def _lite_code_word(self, inbound: Inbound) -> bool:
        """eve lite: the code word of a feature eve lite does not have (the Claude Code relay, a new coding session,
        Codex, stealth, the Mini App, pairing the phone app, the screen, Meet, /america, OpenTable, the chief's
        jobs) is answered LITE_NOT_HERE by code, and nothing else happens. True when it was one. Stop, spend and
        watch words, quick answers and every other message go on as in full eve, as does a message with an
        attachment, which is never a code word."""
        if inbound.image is not None:
            return False
        text = inbound.text.strip()
        word = inbound.text.lower().rstrip(".! ")
        said = text.rstrip(".! ")
        if not (opentable.COMMAND.fullmatch(text) or AMERICA_COMMAND.fullmatch(text) or MEET_COMMAND.match(text)
                or claude_launch.TRIGGER.match(text) or word in CLAUDE_ON or word in CLAUDE_OFF
                or re.fullmatch(r"/?claude[ _]on\s+(.+)", word) or CLAUDE_PREFIX.match(inbound.text)
                or re.fullmatch(r"/?codex(?:\s+([^:].*))?", text, re.I)
                or re.match(r"^/?codex\s*:\s*(.+)$", inbound.text, re.I | re.S)
                or word in STEALTH_ON or word in STEALTH_OFF or word in APPS_WORDS
                or word in STICK_WORDS or word in STICK_NEW_WORDS or SCREEN_NOW.match(inbound.text)
                or JOBS_COMMAND.fullmatch(said) or CHIEF_WORD.fullmatch(said)):
            return False
        log.info("telegram: lite: answered a code word of a feature eve lite does not have")
        self._note("user", inbound.text)
        self._note("eve", LITE_NOT_HERE)
        self._spawn(self._say(inbound.chat_id, LITE_NOT_HERE), "telegram-say")
        return True

    def _set_stealth(self, chat_id: int, on: bool) -> None:
        """Stealth on ("act asleep at the desk") or off ("wake up"), and the line that says so."""
        self.stealth = on
        if on:
            self._on_state("idle")                   # asleep: whatever the face showed, it stops now
        log.info("telegram: stealth %s", "on" if on else "off")
        self._spawn(self._say(chat_id, STEALTH_ON_LINE if on else STEALTH_OFF_LINE), "telegram-say")

    async def _app_by_code(self, app: app_registry.App, hub: Any, inbound: Inbound, cmd: Any) -> None:
        """A message that is only an app's command, done by code; the line says what the app did. An app with a
        ``code_taint_tool`` (Spotify: a play by name answers with the catalog's words) keeps its line as outside
        words when that tool's call would taint, so the next turn that shows it starts tainted (tool_gate)."""
        line = await hub.run(cmd)
        if line is None:
            # the app could not place a name in the words (a device nobody has): the model answers instead
            await self._turn(inbound)
            return
        self._note("user", inbound.text)
        if app.code_taint_tool:
            self._note("eve", line, outside=tool_gate.taints(app.code_taint_tool, {
                "action": getattr(cmd, "action", None), "query": getattr(cmd, "query", None)}))
        else:
            self._note("eve", line)
        await self._say(inbound.chat_id, line)

    def _live_apps(self) -> list[tuple[app_registry.App, Any]]:
        """The tools apps whose hub is here, in tool order (app_registry.APPS): the order the model reads them in."""
        return [(app, hub) for app in app_registry.with_tools()
                if (hub := getattr(self, "_" + app.slot, None)) is not None]

    async def _quick_answer(self, inbound: Inbound, ask: quick_answers.Ask) -> None:
        """A standard question, answered by code. When the source fails the model answers, as it always did."""
        answer = await self._quick.answer(ask)
        if answer is None:
            await self._turn(inbound)
            return
        log.info("telegram: %s answered by code", ask.kind)
        self._note("user", inbound.text)
        self._note("eve", answer)
        await self._say(inbound.chat_id, answer)

    async def _image(self, inbound: Inbound, target: str, epoch: int, *, claude_epoch: Optional[int] = None) -> None:
        """One image from the owner, downloaded and handed to its recipient. For the Claude or Codex relay a
        👀 on the owner's message says it arrived (owner, 2026-09-23), and the 👍 that replaces it says it was
        delivered; when it is not delivered, the 👀 comes off again and the line saying why stays."""
        relayed = target in ("claude", "codex")
        # In the Eve Link app (owner, 2026-10-09) eve's own turn wears it too: 👀 while it reads the photo or
        # file, taken off when the turn ends (or replaced by the turn's own receipt, a ✍ or a 🏆).
        reading = relayed or (bool(inbound.uploads) and link_reactions.Reactions.is_app(inbound.message_id))
        seen = reading and await self._receipt(inbound.chat_id, inbound.message_id, SEEN_REACTION)
        if seen:
            self._seen_marks.add(inbound.message_id)
        delivered = False
        try:
            delivered = await self._relay_image(inbound, target, epoch, claude_epoch)
        finally:
            if seen and not delivered and inbound.message_id in self._seen_marks:
                await self._unreact(inbound.chat_id, inbound.message_id)
            self._seen_marks.discard(inbound.message_id)

    async def _screen_now(self, chat_id: int) -> None:
        result = await self._send_screen(chat_id, "")
        if not result.get("ok"):
            await self._say(chat_id, "I couldn't grab the screen: " + str(result.get("reason")))

    # -- the small-talk lane (small_talk.py, owner 2026-10-12: "hi shouldn't take this long") --
    def _small_talk_state(self, inbound: Inbound) -> small_talk.State:
        """What waits on the owner as this message arrives, read from the inlet's own state, for small_talk.gate.
        Anything it cannot read counts as waiting."""
        live = self._live_question()
        permission = self._permission_future is not None and not self._permission_future.done()
        confirming = permission or (live is not None and (live.firm or live.strict or {"yes", "no"} <= live.words))
        chief_waiting, chief_running = self._chief_waits()
        purchase = self._purchases is not None and self._purchases.active(inbound.chat_id)
        # a relay on (Claude Code or Codex) is a conversation with an agent: its questions arrive as chat lines
        relay = bool(self.claude) or self._codex_chat is not None
        try:
            desk = bool(self._busy())
        except Exception:  # noqa: BLE001
            desk = True
        return small_talk.State(
            attachment=inbound.image is not None or bool(inbound.uploads),
            awaiting_confirmation=confirming or purchase,
            awaiting_answer=self._awaiting_answer or live is not None or chief_waiting or relay,
            running_task=(self.task_running or chief_running or desk
                          or (self._claude_on_job is not None and not self._claude_on_job.done())),
            tapped=inbound.tapped)

    def _small_talk_voice(self) -> str:
        """The owner's "how they like to talk" from the profile, when memory is on; "" otherwise. Blocking. Read
        from the whole page (Memory.talking_section), never from the clipped voice profile, whose cut drops this
        section first. A memory without it (a test's stand-in) lends its voice profile."""
        if self._memory is None:
            return ""
        try:
            section = getattr(self._memory, "talking_section", None)
            return small_talk.voice_from_profile(section() if callable(section) else self._memory.profile_for_voice())
        except Exception as e:  # noqa: BLE001
            log.warning("telegram: small talk: profile unavailable (%s)", type(e).__name__)
            return ""

    async def _small_talk_lane(self, inbound: Inbound) -> bool:
        """The small-talk lane, inside the turn's lock: True when it answered (the turn is over); False when the
        brain answers, with nothing written or said (off, not a small-talk phrase, eve waiting on the owner, a
        call, the think grade, or Haiku failed)."""
        ask = self._small_talk_ask
        if ask is None or not small_talk.matches(inbound.text):
            return False
        if _FROM_CALL.get() is not None or (_FROM_APP.get() is not None and _APP_GRADE.get() == "think"):
            return False                  # a call reads its answer aloud as the brain streams it; the thinking model
        if small_talk.gate(inbound.text, self._small_talk_state(inbound)):
            return False
        t0, arrived = self._clock(), self._wall()
        voice = await asyncio.to_thread(self._small_talk_voice)
        self._signs.keep_typing(inbound.chat_id, "turn", TYPING_TURN_SECS)
        try:
            answer = await ask(inbound.text, voice)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — a lane that breaks costs nothing: the brain answers
            answer = small_talk.Answer(reason="error", error=type(e).__name__)
        finally:
            self._signs.stop_typing(inbound.chat_id, "turn")
        if answer.model:
            # the lane's one model call, timed, in the turn ledger (names and numbers only)
            turn_ledger.model(answer.model, answer.secs * 1000, usd=answer.cost)
        if not answer.answered:
            # reasons and seconds only, never the message or the reply
            log.info("telegram: small talk fell through (%s%s) after %.1f s", answer.reason,
                     f" {answer.error}" if answer.error else "", answer.secs)
            return False
        if self._chat_log is not None and self._memory is not None and self._log_chat() not in self._seeded_chats:
            await asyncio.to_thread(self._seed_log)
        self._note("user", inbound.text, "say", at=arrived)
        self._note("eve", answer.reply)
        await self._say(inbound.chat_id, answer.reply)
        await self._chief_heard(inbound.chat_id, inbound.text)
        log.info("telegram: turn answered in %.1f s (small talk, %s)", self._clock() - t0, answer.model)
        return True
