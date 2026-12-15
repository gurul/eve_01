"""The lessons on the robot: a lesson action, its caption, and listening while the learner thinks out loud."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from ..learning.think_aloud import LISTEN_ACTIONS
from ..voice import voice_agent
from .common import log, spawn

# Think out loud: how long the learning server's thread waits for the loop to take a listen request,
# and the name of a conversation task opened for listening (so a stop can cancel one still connecting).
THINK_ALOUD_CALL_SECS = 12.0
THINK_ALOUD_TASK = "think-aloud-conversation"

class LessonsHost:
    """The learning server's side of the daemon (learning/)."""

    async def _handle_lesson(self, req: dict[str, Any]) -> dict[str, Any]:
        """One lesson action over IPC, through the same run_lesson helper the voice tool uses.

        The robot acts it out: "thinking" while the tutor works, then one caption with the answer.
        While a conversation is open, Live owns the screen and nothing is drawn."""
        from ..learning import TUTOR_ACTIONS, lesson_request, run_lesson
        try:
            request = lesson_request(req)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        action = request["action"]
        server = getattr(self, "_learning_server", None)
        voice = server.app.voice if server is not None else None
        talking = self._conversation is not None and not self._conversation.done()
        if action != "status":
            # The board cannot pan the room and teach at once (the wake word does the same).
            await self._dismiss_explore("lesson")
            if voice is not None and not talking and action in TUTOR_ACTIONS:
                self._on_agent_state("thinking")
        before = getattr(self, "_learning_notices", 0)
        self._lesson_action = action          # names the action in the lesson event the notice publishes
        try:
            result = await asyncio.to_thread(run_lesson, voice, request)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            # run_lesson lets unexpected errors (a disk error, a tutor bug) through. Treat one as a
            # refusal, so the robot never stays on "thinking". Log only the type: the message may
            # carry the learner's text.
            log.warning("lesson: %s failed (%s)", action, type(e).__name__)
            result = {"ok": False, "reason": "Something went wrong with the lesson. Try again."}
        # A notice the worker queued with call_soon_threadsafe is not certain to have run when to_thread returns
        # (3 in 40 under load, 2026-10-09: the answer's caption then showed twice). One pass of the loop runs it.
        await asyncio.sleep(0)
        # Only the action and the outcome are logged, never the learner's text, topic or answer.
        log.info("lesson: %s -> ok=%s", action, result.get("ok"))
        if not result.get("ok"):
            reason = result.get("reason") or "That did not work."
            if voice is not None:
                self._learning_notice(reason, "error")
            self._lesson_action = ""
            return {**result, "ok": False, "action": action, "reason": reason, "error": reason}
        # dispatch's notify callback is queued on the loop from the worker thread before to_thread's
        # completion, so it has run by now. open, ideas and help-mode start never notify: show those here.
        # listen and stop-listening show the listening pose instead of a caption over the new session.
        if (getattr(self, "_learning_notices", 0) == before and action != "status"
                and action not in LISTEN_ACTIONS):
            stage = (result.get("lesson") or {}).get("stage") or ""
            self._learning_notice(result.get("answer") or "", stage)
        self._lesson_action = ""
        return {**result, "ok": True, "action": action}

    def _learning_notice(self, text: str, stage: str) -> None:
        """A lesson moved on (from the web page, `eve-bridge lesson`, or an error): the robot
        shows it. The existing voice session speaks tool results, so nothing is drawn while it is open."""
        import textwrap
        self._note_activity()
        self._learning_notices = getattr(self, "_learning_notices", 0) + 1
        if getattr(self, "bus", None) is not None:
            LessonsHost._publish_lesson(self, getattr(self, "_lesson_action", "") or "notice", stage, text)
        if self._conversation is not None and not self._conversation.done():
            return  # Live owns captions while the owner is talking.
        state = "error" if stage == "error" else "done" if stage == "complete" else "speaking"
        self._on_agent_state(state)
        # The robot screen holds 4 lines of 17 columns (caption_pager.PagerConfig).
        lines = textwrap.wrap(" ".join(str(text).split()), width=17)[:4] or ["..."]
        self._on_caption({"cmd": "caption", "page": 0, "of": 1, "lines": lines,
                          "hold_ms": 6000, "final": True, "chirp": state != "error"})
        # Only the latest notice may send the robot back to idle.
        handle = getattr(self, "_learning_idle_handle", None)
        if handle is not None:
            handle.cancel()
        self._learning_idle_handle = asyncio.get_running_loop().call_later(6, self._learning_idle)

    def _learning_idle(self) -> None:
        if self._conversation is None or self._conversation.done():
            self._on_agent_state("idle")

    def _publish_lesson(self, action: str, stage: str, feedback: str) -> None:
        """A lesson moved on. Only the action, the stage, the lesson's topic and level, and eve's OWN
        feedback: the learner's ideas, strokes, images and spoken words never leave the lesson store."""
        topic = level = mode = lesson_id = ""
        server = getattr(self, "_learning_server", None)
        app = getattr(server, "app", None)
        try:
            active = getattr(app, "active", None)
            store = getattr(app, "store", None)
            if active and store is not None:
                summary = store.summary(store.get(active))
                topic, level = str(summary.get("topic") or ""), str(summary.get("level") or "")
                mode, lesson_id = str(summary.get("mode") or ""), str(summary.get("id") or "")
                stage = stage or str(summary.get("stage") or "")
        except Exception:  # noqa: BLE001 — a missing lesson is not an error worth a caption
            pass
        self.bus.publish("/eve/memory/lesson", {
            "action": action or "notice", "stage": stage or "", "topic": topic, "level": level,
            "mode": mode, "lesson_id": lesson_id, "feedback": " ".join(str(feedback or "").split()),
            "time": time.time(),
        })

    def _make_listener(self, loop: asyncio.AbstractEventLoop) -> Any:
        """The learning server's handle on eve's microphone (LearningApp.listener).

        start() and stop() are called on the server's worker threads (an HTTP request, or run_lesson
        in asyncio.to_thread). They hand the change to the event loop, which owns every piece of
        think-aloud state, so the browser toggle, `eve-bridge lesson` and the voice tool cannot
        race each other. status() only reads."""
        daemon = self

        def call(make: Any) -> dict[str, Any]:
            try:
                on_loop = asyncio.get_running_loop() is loop
            except RuntimeError:
                on_loop = False
            if on_loop:
                raise RuntimeError("the think-out-loud listener blocks; call it from a worker thread")
            future = asyncio.run_coroutine_threadsafe(make(), loop)
            try:
                return future.result(timeout=THINK_ALOUD_CALL_SECS)
            except TimeoutError:
                future.cancel()
                return {"ok": False, "reason": "eve did not answer in time. Try again."}
            except Exception as e:  # noqa: BLE001
                log.warning("think aloud: request failed (%s)", type(e).__name__)
                return {"ok": False, "reason": "Something went wrong. Try again."}

        class Listener:
            def start(self, lesson: dict[str, Any]) -> dict[str, Any]:
                return call(lambda: daemon._think_aloud_start(lesson))

            def stop(self) -> dict[str, Any]:
                return call(daemon._think_aloud_stop)

            def status(self) -> dict[str, Any]:
                return {"state": daemon._think_aloud_state, "lesson_id": daemon._think_aloud_lesson_id}

        return Listener()

    async def _think_aloud_start(self, lesson: dict[str, Any]) -> dict[str, Any]:
        """Listen while the learner thinks out loud. Idempotent; never opens a second conversation."""
        if self._ears is None:
            return {"ok": False, "reason": "eve's microphone is off (EVE_VOICE=0, or no microphone "
                                           "was found), so eve cannot listen."}
        if not getattr(self._ears, "listening", True):
            return {"ok": False, "reason": "eve's microphone is closed because the robot is not connected. "
                                           "Plug eve in, or set EVE_MIC_ALWAYS=1."}
        if not voice_agent.live_available():
            return {"ok": False, "reason": "eve cannot listen yet: its desk voice still needs OPENAI_API_KEY in "
                                           "~/.config/eve-bridge/env (until it moves to OpenRouter)."}
        self._note_activity()
        session = self._voice_session
        talking = self._conversation is not None and not self._conversation.done()
        entered = False
        if talking and session is not None and not session.ended:
            # A conversation is open (the wake word, or listening already): it switches, no second session.
            result = await session.enter_think_aloud(lesson)
            entered = bool(result.get("ok"))
            if not entered and not session.ended:
                log.info("think aloud: start -> ok=False")
                return {"ok": False, "reason": result.get("reason") or "eve cannot listen right now."}
        if not entered and talking:
            # Still connecting (on_open applies it) or closing (_converse opens a new one after it).
            self._think_aloud_wish = lesson
            if self._think_aloud_state == "off":
                self._think_aloud_state, self._think_aloud_lesson_id = "starting", str(lesson.get("id"))
        elif not entered:
            self._start_think_aloud_conversation(lesson)
        log.info("think aloud: start -> ok=True (%s)", self._think_aloud_state)
        return {"ok": True, "answer": "I'm listening. Think out loud whenever you're ready."}

    async def _think_aloud_stop(self) -> dict[str, Any]:
        """Stop listening now: the toggle, the command, or the voice tool outside a listening session."""
        was = self._think_aloud_state
        self._think_aloud_wish = None
        session = self._voice_session
        conversation = self._conversation
        if session is not None and session.think_aloud_lesson_id is not None:
            session.stop_think_aloud("stopped")
        elif (conversation is not None and not conversation.done() and session is None
              and conversation.get_name() == THINK_ALOUD_TASK):
            conversation.cancel()               # still connecting for listening: nothing to say goodbye to
        if was != "off":
            self._on_think_aloud(False, None)
        log.info("think aloud: stop -> ok=True (was %s)", was)
        return {"ok": True, "answer": "Okay, I stopped listening." if was != "off" else "eve was not listening."}

    def _start_think_aloud_conversation(self, lesson: dict[str, Any]) -> None:
        """Open a conversation for listening, without the wake word."""
        self._think_aloud_state, self._think_aloud_lesson_id = "starting", str(lesson.get("id"))
        spawn(self, self._dismiss_explore("think out loud"))
        self._conversation = asyncio.create_task(self._converse(think_aloud=lesson), name=THINK_ALOUD_TASK)
