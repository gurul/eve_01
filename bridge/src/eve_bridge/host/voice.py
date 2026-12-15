"""The desk's voice: the microphone, the wake word, the conversation, hold-to-talk, notes on the room."""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Optional

from ..memory import recall as recall_mod
from ..robot.sound import quiet_caption
from ..voice import voice_agent
from ..voice.ears import Ears, keyword_id
from ..voice.notes import RoomNotes, make_notes_client
from ..voice.notes import configured as notes_configured
from .apps import AppsHost
from .common import log, spawn
from .doors import DoorsHost
from .memory import MemoryHost


class VoiceHost:
    """One spoken conversation at a time, mirrored on the board by its phase."""

    def _mic_wanted(self) -> bool:
        """The mic policy: the owner's switch is on, and the robot is connected
        (or EVE_MIC_ALWAYS=1 says to listen from boot)."""
        return self._mic.on and (self._ears_cfg.always or self.ble.connected)

    def _apply_mic(self, why: str) -> None:
        """Open or close the Mac microphone to match _mic_wanted. Called at boot,
        on every robot connect and drop, and when the owner flips the switch."""
        if self._ears is None:
            return
        want = self._mic_wanted()
        if want and not self._ears.listening:
            if not self._ears.start():
                log.warning("ears: the microphone did not open (%s); the wake word is off until it does", why)
        elif not want and self._ears.listening:
            self._ears.stop()
            log.info("ears: microphone closed — %s", why)

    def _mic_status(self) -> dict[str, Any]:
        listening = self._ears is not None and self._ears.listening
        return {"ok": True, "mic": "on" if self._mic.on else "off", "listening": listening,
                "connected": self.ble.connected, "always": self._ears_cfg.always,
                "available": self._ears is not None}

    def _start_ears(self, loop: asyncio.AbstractEventLoop) -> None:
        if not self._ears_cfg.enabled:
            log.info("ears: disabled (EVE_VOICE=0)")
            return
        self._ears = Ears(self._ears_cfg, self._on_wake, loop, suppressed=self._wake_suppressed)
        # Load the model now so a missing one shows at boot; the mic itself opens
        # and closes in _apply_mic, to the policy in _mic_wanted.
        if not self._ears.prepare():
            self._ears = None
            return
        if not self._mic.on:
            log.info("ears: microphone off (owner's choice, %s) — `eve-bridge mic on` turns it back on",
                     self._mic.path)
        elif not self._ears_cfg.always:
            log.info("ears: the microphone opens when the robot connects and closes when it leaves "
                     "(EVE_MIC_ALWAYS=1 keeps it open)")
        self._apply_mic("boot")
        if not voice_agent.live_available():
            log.warning("voice: OPENAI_API_KEY not set — eve will hear its name but the desk voice (OpenAI's Live "
                        "API, not yet on OpenRouter) cannot talk back; everything else runs on OPENROUTER_API_KEY")
        log.info("agent: Codex Computer Use %s; app permissions are requested by Codex per task",
                 "ready" if self._agent_cfg.enabled else "disabled (EVE_COMPUTER_CONTROL=0)")

    def _wake_suppressed(self) -> bool:
        """Reasons not to wake: the human is dictating, a conversation is
        already open, or the board's button is held to talk. The button is
        the board's last ptt edge, not the desk call's ``held``: a call that
        ends mid-hold drops ``held``, and a press during a conversation never
        reaches the desk."""
        return (self._listen_down
                or (self._conversation is not None and not self._conversation.done())
                or getattr(self, "_ptt_held", False))

    def _on_wake(self, keyword: str) -> None:
        log.info("ears: heard %r", keyword)
        self._note_activity()          # a conversation is activity: the explorer stops
        if self._conversation is not None and not self._conversation.done():
            return
        # A manual explore ignores activity, so end it here: the board
        # cannot pan the room and hold the conversation pose at once.
        spawn(self, self._dismiss_explore("wake word"))
        # "lesson" on its own: the conversation opens with the lesson already requested.
        lesson_word = getattr(getattr(self, "_ears_cfg", None), "lesson_word", "")
        lesson = bool(lesson_word) and keyword == keyword_id(lesson_word)
        conversation = self._converse(lesson_wake=True) if lesson else self._converse()
        self._conversation = asyncio.create_task(conversation, name="voice-conversation")

    async def _converse(self, think_aloud: Optional[dict[str, Any]] = None, lesson_wake: bool = False) -> None:
        # getattr: the daemon tests stand in a bare object for the ears.
        if self._ears is None or not getattr(self._ears, "listening", True):
            return
        server = getattr(self, "_learning_server", None)
        if lesson_wake and server is not None:
            # The word itself is the request: open the lesson window now, with no model in the loop.
            # The conversation then asks learn-a-topic or bring-a-problem and starts the lesson.
            try:
                await asyncio.to_thread(server.app.voice, action="open")
            except Exception as e:  # noqa: BLE001
                log.warning("lesson word: could not open the lesson window: %s: %s", type(e).__name__, e)
        # What eve remembers of talking with the owner (memory.py, recall.py), when memory is on: the
        # opening brief (one clause), this conversation's transcript id, and today's lines for the voice and
        # its backend. Read here because the prompt is built once, at session.start, before the owner has
        # finished their first sentence, and before the microphone is taken, so a hush during the read
        # leaves nothing to undo. The session reads the profile itself. Memory off: all empty.
        memory = getattr(self, "_memory", None)
        brief = recall_mod.opening_brief(self._recall_cfg, memory.transcripts if memory is not None else None)
        if brief:
            log.info("recall: an opening brief of %d chars", len(brief))
        conv, today, backend_today = await MemoryHost._voice_memory(self, memory)
        self._voice_conv = conv
        mic = self._ears.subscribe()
        keepalive = asyncio.create_task(self._agent_keepalive(), name="agent-keepalive")
        gate = await VoiceHost._voice_gate_for(self, think_aloud)
        try:
            await voice_agent.open_session(mic, self._on_agent_state, self._make_agent,
                                           config=self._voice_cfg, agent_enabled=self._agent_cfg.enabled,
                                           on_caption=self._on_caption, on_explore=self._on_voice_explore,
                                           on_expression=lambda who, text: VoiceHost._on_expression_text(self, who, text),
                                           scene=self._scene, head=self._head, intent=self._intent,
                                           on_sound=self._set_sound, muted=lambda: self._sound.muted,
                                           thinker=self._thinker, on_photo=self._photo_for_owner,
                                           brief=brief, memory=memory, conv=conv, today=today,
                                           backend_today=backend_today,
                                           learning=server.app.voice if server is not None else None,
                                           think_aloud=think_aloud, lesson_wake=lesson_wake,
                                           head_pose=VoiceHost._head_pose_asker(self), gate=gate,
                                           on_spoken_idea=server.app.append_spoken if server is not None else None,
                                           on_think_aloud=lambda on, lesson_id: VoiceHost._on_think_aloud(
                                               self, on, lesson_id),
                                           on_open=lambda session: VoiceHost._on_voice_session(self, session),
                                           mac_busy=lambda: DoorsHost._texted_task_running(self),
                                           meeter=getattr(self, "_meeter", None),
                                           **AppsHost._app_hubs(self, tools_only=True))
        except asyncio.CancelledError:
            self._explore_after_conversation = None      # hushed: stay put
            self._think_aloud_wish = None                # a hush or a stop cancels a pending listen too
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("voice: conversation failed: %s: %s", type(e).__name__, e)
            self._on_agent_state("error")
        finally:
            keepalive.cancel()
            await asyncio.gather(keepalive, return_exceptions=True)
            self._ears.unsubscribe(mic)                  # the microphone stops reaching the session here
            if gate is not None:
                log.info("voice gate: %s", gate.summary())   # counts and seconds only: never words, never audio
                gate.reset()                             # the enrolled voice does not outlive the conversation
            self._voice_session = None
            if getattr(self, "_think_aloud_state", "off") != "off":
                VoiceHost._on_think_aloud(self, False, None)
            chief = getattr(getattr(self, "_telegram", None), "chief", None)
            if chief is not None:
                try:
                    chief.breakpoint("wake_end")         # a held reminder or a queued Mac step may go now
                except Exception as e:  # noqa: BLE001 — the chief never costs the conversation its close
                    log.warning("chief: the wake breakpoint failed (%s)", type(e).__name__)
            self._on_agent_state("idle")
            wish = getattr(self, "_think_aloud_wish", None)
            if wish is not None and not self._shutdown.is_set():
                # Listening was asked for while this conversation was closing: open it now.
                self._think_aloud_wish = None
                self._start_think_aloud_conversation(wish)
            reason, self._explore_after_conversation = self._explore_after_conversation, None
            if reason is not None:
                await self._request_explore(reason)

    async def _voice_gate_for(self, think_aloud: Optional[dict[str, Any]]) -> Optional[Any]:
        """EVE_VOICE_GATE=shadow|on: this conversation's speaker gate, enrolled from the audio that woke
        eve (voice_gate.py). None — today's behaviour — when it is off, when the conversation was opened
        without a wake word, or for a think-aloud lesson, where eve takes notes on whoever speaks. The model
        loads once, off the loop; anything wrong with it is simply "no gate"."""
        from ..voice import voice_gate

        ears = getattr(self, "_ears", None)
        wake = getattr(ears, "last_wake_audio", b"") or b""
        if ears is not None and wake:
            ears.last_wake_audio = b""                   # one conversation's enrolment, then gone
        cfg = voice_gate.configured()
        if cfg.mode == "off" or think_aloud is not None or not wake:
            return None

        def make() -> Optional[Any]:
            if getattr(self, "_voice_embedder", None) is None:
                self._voice_embedder = voice_gate.SherpaEmbedder(cfg.model)
            return voice_gate.build(cfg, wake, embedder=self._voice_embedder)

        try:
            return await asyncio.to_thread(make)
        except Exception as e:  # noqa: BLE001 — no model file, a bad one: eve hears as it always has
            log.warning("voice gate: off for this conversation (%s: %s)", type(e).__name__, e)
            return None

    def _head_pose_asker(self) -> Optional[Any]:
        """EVE_HEAD_MODEL=jev: "look left" is decided by Jev, asked in its own idiom (typed_ask.py), in a
        quarter of a second instead of ~3.2 s through the backend. Off by default: the words of a turn that
        mentions a direction leave the Mac. Built once; anything wrong with it is simply "off"."""
        if getattr(self, "_head_asker", None) is None:
            self._head_asker = False
            if (os.environ.get("EVE_HEAD_MODEL") or "").strip().lower() == "jev":
                try:
                    from ..models import jev, typed_ask

                    url, key, model = jev.route_config(os.environ)
                    sync = typed_ask.make_jev_head_asker(jev.make_predict(url, key, model, timeout_s=1.5),
                                                         time.perf_counter)

                    async def ask(text: str) -> str:          # a network call: never on the loop
                        return await asyncio.to_thread(sync, text)

                    self._head_asker = ask
                    log.info("head: poses are chosen by Jev (EVE_HEAD_MODEL); the backend remains the fallback")
                except Exception as e:  # noqa: BLE001
                    log.warning("head: the pose model is off (%s: %s)", type(e).__name__, e)
        return self._head_asker or None

    def _on_voice_session(self, session: Any) -> None:
        """open_session connected: remember the session, and hand it a listen asked for while connecting."""
        self._voice_session = session
        wish, self._think_aloud_wish = getattr(self, "_think_aloud_wish", None), None
        if wish is not None:
            session.prepare_think_aloud(wish)

    def _on_voice_explore(self) -> None:
        """The voice tool go_explore: remember the wish; it is granted in
        _converse once the conversation has closed."""
        self._explore_after_conversation = "requested by voice"

    async def _agent_keepalive(self) -> None:
        """While a conversation is open, repeat the current phase every 10 s."""
        while True:
            await asyncio.sleep(10.0)
            await self._resync_agent()

    async def _resync_agent(self) -> None:
        """Tell a (re)connected or rebooted board which conversation phase is live —
        idle when none. The board drops a phase that goes 30 s without a word from
        us, so a lost 'idle' can no longer pin the listening pose (bench 2026-09-06)."""
        if self.ble.connected:
            await self.ble.send({"cmd": "agent", "state": self._agent_state})

    def _on_agent_state(self, state: str) -> None:
        """Mirror the conversation/task phase on the board."""
        if state == self._agent_state:
            return
        self._agent_state = state
        self._note_activity()
        log.info("agent: %s", state)
        bus = getattr(self, "bus", None)
        if bus is not None:
            bus.publish("/eve/state", {"state": state, "time": time.time()})
        if self.ble.connected:
            spawn(self, self.ble.send({"cmd": "agent", "state": state}))
        follower = getattr(self, "_follower", None)
        if follower is not None:
            spawn(self, follower.on_phase(state))
        VoiceHost._sync_listen_pose(self)   # by class: test stubs bind only the handlers they exercise

    def _on_caption(self, msg: dict) -> None:
        """One page of eve's reply (or a clear) onto the robot's screen; the pager owns the timing.
        Muted, the page goes without its talk chirp (older firmware has no sound command)."""
        if self.ble.connected:
            spawn(self, self.ble.send(quiet_caption(msg, self._sound.muted)))

    def _on_expression_text(self, who: str, text: str) -> None:
        service = getattr(self, "_expressions", None)
        if service is not None:
            service.offer(who, text)

    def _on_think_aloud(self, on: bool, lesson_id: Optional[str]) -> None:
        """The session started or stopped listening. The web page polls this state."""
        self._think_aloud_state = "on" if on else "off"
        self._think_aloud_lesson_id = lesson_id if on else None
        log.info("think aloud: %s", "listening" if on else "off")
        VoiceHost._sync_listen_pose(self)

    def _sync_listen_pose(self) -> None:
        """The board's listening pose (face the learner, solid blue "mic is live" LEDs).

        Raised while the dictation key is held, or while eve listens to a learner thinking out loud.
        The pose pins the head and overrides the phase LEDs, so it is lowered while eve thinks or
        speaks: the robot acts those out like any conversation, then shows listening again."""
        listening = getattr(self, "_think_aloud_state", "off") == "on" and getattr(
            self, "_agent_state", "idle") not in ("thinking", "speaking", "working", "error", "done")
        want = bool(getattr(self, "_listen_down", False)) or listening
        if not self.ble.connected or want == getattr(self, "_listen_sent", None):
            return
        self._listen_sent = want
        spawn(self, self.ble.send({"cmd": "listen", "on": want}))

    def _on_listen_key(self, on: bool) -> None:
        """Debounced edge from listen_key.py, delivered on the loop thread.
        Dedupe here, synchronously, so two fast edges cannot both read the
        same last-sent state and put duplicates on the wire."""
        log.info("listen key: %s", "down" if on else "up")
        self._listen_down = on
        self._note_activity()
        # Releasing the key while eve listens to a learner keeps the pose up.
        VoiceHost._sync_listen_pose(self)   # by class: test stubs bind only the handlers they exercise

    async def _reset_listen(self) -> None:
        """Board (re)connected or rebooted: tell it the key is up. Its listen
        state lives in RAM, and a reboot mid-hold would otherwise leave the
        pose stuck until the next key press."""
        await self.ble.send({"cmd": "listen", "on": False})
        self._listen_sent = False
        if getattr(self, "_think_aloud_state", "off") == "on":
            VoiceHost._sync_listen_pose(self)   # eve is listening to a learner: raise the pose again

    def _desk_calls_get(self):
        """The board's hold-to-talk calls (desk_call.py), made on the first press: they borrow the Telegram
        chat as the brain and the phone call's OpenAI voice, and wait while the phone is on a call. Each call
        speaks on the Voice PE when the controller is connected as it starts, else on the Mac."""
        if getattr(self, "_desk_calls", None) is None:
            from ..voice.desk_call import BoardSpeaker, DeskCalls, Speaker
            from ..voice.phone_call import make_voice

            def phone_busy() -> bool:
                # Only a phone call that has the chat and is using it (phone_call.IDLE_YIELD_SECS): an open, unused
                # call must not hold the Voice PE's button.
                server = getattr(getattr(self, "_miniapp", None), "server", None)
                calls = getattr(server, "calls", None)
                if calls is None or getattr(calls, "active", None) is None:
                    return False
                holding = getattr(calls, "holding_chat", None)
                return holding() if callable(holding) else True

            def speaker():
                # eve's reply on the Voice PE when it is the connected controller, else on the Mac.
                ctl = getattr(self, "_controller", None)
                if ctl is not None and ctl.connected:
                    return BoardSpeaker(ctl.send_audio)
                return Speaker()

            self._desk_calls = DeskCalls(getattr(self, "_telegram", None), make_voice(), self.ble.send,
                                         mic_device=self._ears_cfg.device, busy=phone_busy,
                                         speaker_factory=speaker,
                                         # a desk call is a conversation: eve follows whoever is talking
                                         on_phase=self._follower.on_phase)
        return self._desk_calls

    def _room_notes_taker(self) -> RoomNotes:
        if self._room_notes is None:
            self._room_notes = RoomNotes(self._recall_cfg, notes_configured(), make_notes_client(),
                                         self._ears, on_state=self._on_agent_state)
        return self._room_notes

    async def _close_notes(self) -> None:
        """Notes still recording when the daemon stops are written now, transcript only, so a restart never
        loses them: they live only in memory until written (review, 2026-10-04, of notes on the phone: "notes
        never lost"). Each gets ``phone_call.NOTES_SHUTDOWN_SECS``; the phone's are texted as usual."""
        from ..voice.phone_call import NOTES_SHUTDOWN_SECS

        server = getattr(getattr(self, "_miniapp", None), "server", None)
        phone = getattr(getattr(server, "calls", None), "notes", None)
        if phone is not None and getattr(phone, "active", False):
            try:
                await phone.stop("the daemon stopped", quick=True)
            except Exception as e:  # noqa: BLE001 — shutting down: best effort
                log.warning("notes: the phone's notes were not written at shutdown (%s)", type(e).__name__)
        room = getattr(self, "_room_notes", None)
        if room is not None and room.active:
            room.quick = True
            room.request_stop("the daemon stopped")
            if room.task is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(room.task), timeout=NOTES_SHUTDOWN_SECS)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    log.warning("notes: not written within %.0f s of shutdown", NOTES_SHUTDOWN_SECS)
                except Exception as e:  # noqa: BLE001
                    log.warning("notes: not written at shutdown (%s)", type(e).__name__)
