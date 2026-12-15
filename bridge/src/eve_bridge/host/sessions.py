"""Claude Code's sessions: their hook events, their turns on the board, and what the transcripts say."""

from __future__ import annotations

import asyncio
import os
from typing import Any

from ..core.state import notification_waits
from ..robot.protocol import ENTRY_MAX_BYTES, truncate_utf8_bytes
from .common import log, spawn

# Entry text is prefixed with a 2-byte marker ("> ", "@ ", "+ ") before being
# stored. Budget the user-supplied portion so the full entry stays within the
# firmware's line buffer without _format_entry needing to re-truncate.
_ENTRY_PAYLOAD_MAX_BYTES = ENTRY_MAX_BYTES - 2

class SessionsHost:
    """Hook events over IPC and the transcript tailer, into ``self.state`` and on to the board and the phone."""

    async def _ipc_session_start(self, req: dict[str, Any]) -> dict[str, Any]:
        self.state.session_start(
            req["session_id"],
            transcript_path=req.get("transcript_path"),
            cwd=req.get("cwd"),
        )
        _work_note(self, "session_start", req)
        inlet = getattr(self, "_telegram", None)
        if inlet is not None and inlet.claude:
            try:
                inlet.relay_session_started(str(req.get("cwd") or ""))
            except Exception:  # noqa: BLE001 — the hook's reply must never wait on the phone
                log.exception("telegram: relay_session_started failed")
        await self._push_heartbeat()
        return {"ok": True}

    async def _ipc_session_end(self, req: dict[str, Any]) -> dict[str, Any]:
        self.state.session_end(req["session_id"])
        _work_note(self, "session_end", req)
        await self._push_heartbeat()
        return {"ok": True}

    async def _ipc_turn_begin(self, req: dict[str, Any]) -> dict[str, Any]:
        session_id = req["session_id"]
        # A new user prompt cancels any pending deferred turn_end.
        pending = self._pending_turn_ends.pop(session_id, None)
        if pending is not None and not pending.done():
            pending.cancel()
        # Also kill any active celebrate pulse — user moved on.
        self.state.completed_until = 0.0
        self.state.session_start(session_id)  # idempotent
        self.state.turn_begin(session_id)
        _work_note(self, "turn_begin", req)
        prompt = req.get("prompt")
        if isinstance(prompt, str) and prompt:
            self.state.add_entry(f"> {truncate_utf8_bytes(prompt, _ENTRY_PAYLOAD_MAX_BYTES)}")
        # The relay's turn boundary: the lines that follow answer this prompt, read on the call it was said on only
        # if eve typed it from a call (telegram.relay_turn_began).
        inlet = getattr(self, "_telegram", None)
        if inlet is not None and inlet.claude:
            sess = self.state.sessions.get(session_id)
            try:
                inlet.relay_turn_began(prompt if isinstance(prompt, str) else "", getattr(sess, "cwd", None) or "")
            except Exception:  # noqa: BLE001 — the hook's reply must never wait on the phone
                log.exception("telegram: relay_turn_began failed")
        await self._push_heartbeat()
        return {"ok": True}

    async def _ipc_turn_end(self, req: dict[str, Any]) -> dict[str, Any]:
        # Don't flip running→0 immediately; the firmware enters clock mode
        # as soon as running+waiting both hit zero, which blanks the
        # transcript HUD before the user has a chance to read the entry
        # we just added. Schedule the flip 15s out — long enough to read,
        # short enough that idle really does clock. A new turn_begin
        # cancels the scheduled task.
        session_id = req["session_id"]
        _work_note(self, "turn_end", req)       # exact, not the 15 s deferral below
        previous = self._pending_turn_ends.get(session_id)
        if previous is not None and not previous.done():
            previous.cancel()
        self._pending_turn_ends[session_id] = asyncio.create_task(
            self._deferred_turn_end(session_id, delay=15.0)
        )
        # Trigger the firmware's celebrate animation for a few seconds.
        # Set the pulse state synchronously so the heartbeat snapshot is
        # correct before anything is pushed.
        CELEBRATE_SECS = 5.0
        self.state.pulse_completed(duration_secs=CELEBRATE_SECS)
        # The phone's "typing…" for a relayed line ends with the joined session's turn.
        inlet = getattr(self, "_telegram", None)
        if inlet is not None and inlet.claude:
            sess = self.state.sessions.get(session_id)
            try:
                inlet.relay_turn_ended(getattr(sess, "cwd", None) or "")
            except Exception:  # noqa: BLE001 — the Stop hook's reply must never wait on the phone
                log.exception("telegram: relay_turn_ended failed")
        # Kick off the BLE push in the background so this coroutine can
        # return {"ok": True} immediately — the Stop hook caller must not
        # block on _push_heartbeat(force=True) or it surfaces as ETIMEDOUT
        # in the plugin's spawnSync call.
        spawn(self, self._turn_end_side_effects(CELEBRATE_SECS))
        return {"ok": True}

    async def _turn_end_side_effects(self, celebrate_secs: float) -> None:
        """Post-response work for a turn_end event, run as a background task.

        Runs *after* the IPC ``{"ok": True}`` reply has been sent, so the Stop
        hook's spawnSync call never waits on a BLE write.

        1. Force-push the heartbeat carrying ``completed=true`` so the stick's
           celebrate animation fires within ~50 ms of the turn ending.
        2. Schedule a follow-up push at pulse end so ``completed`` flips back
           to false on time rather than waiting for the next keepalive.
        """
        try:
            await self._push_heartbeat(force=True)
        except Exception:  # noqa: BLE001
            log.exception("turn_end side effects: _push_heartbeat(force=True) failed")
        spawn(self, self._heartbeat_after(celebrate_secs + 0.1))

    async def _deferred_turn_end(self, session_id: str, delay: float) -> None:
        """Delay the state.turn_end so that running>0 keeps the firmware out of
        clock mode long enough to render the @-entry the tailer just pushed."""
        try:
            await asyncio.sleep(delay)
            self.state.turn_end(session_id)
            await self._push_heartbeat()
        except asyncio.CancelledError:
            return
        finally:
            # Self-cleanup. If a new turn_begin already replaced the task, the
            # pop returns that task instead — ignore the mismatch.
            current = self._pending_turn_ends.get(session_id)
            if current is not None and current.done():
                self._pending_turn_ends.pop(session_id, None)

    async def _ipc_pretooluse(self, req: dict[str, Any]) -> dict[str, Any]:
        _work_note(self, "pretooluse", req)      # an AskUserQuestion: the Work session waits on the owner
        return await self._handle_pretooluse(req)

    async def _ipc_permissionrequest(self, req: dict[str, Any]) -> dict[str, Any]:
        return await self._handle_permission_request(req)

    async def _ipc_posttooluse(self, req: dict[str, Any]) -> dict[str, Any]:
        # A tool ran → any terminal-side permission prompt was answered.
        self.state.input_received(req.get("session_id", ""))
        _work_note(self, "posttooluse", req)
        tool_name = req.get("tool_name")
        if isinstance(tool_name, str):
            self.state.add_entry(f"+ {tool_name}")
            self._ensure_session(req)
            self.state.note_tool(req.get("session_id", ""), tool_name)
        await self._push_heartbeat()
        return {"ok": True}

    async def _ipc_notification(self, req: dict[str, Any]) -> dict[str, Any]:
        # Only a session blocked on the user (a permission prompt, a question
        # dialog) marks the session, so heartbeats carry waiting>0 — the
        # firmware's attention animation + LED pulse. An idle reminder is
        # news, not a request: it must not take over a live conversation.
        kind = req.get("notification_type")
        kind = kind if isinstance(kind, str) else None
        waits = notification_waits(kind)
        if waits:
            self.state.needs_input(req.get("session_id", ""))
        _work_note(self, "notification", req)
        msg = req.get("message")
        if isinstance(msg, str) and msg.strip():
            self.state.add_entry(f"! {msg.strip()}")
        log.info("notification: session=%s type=%s → %s",
                 (req.get("session_id") or "?")[:8],
                 kind or "?", "attention" if waits else "not waiting")
        await self._push_heartbeat()
        inlet = getattr(self, "_telegram", None)
        if inlet is not None and inlet.claude:
            spawn(self, inlet.relay_notification(kind or "", msg if isinstance(msg, str) else "", waits))
        return {"ok": True}

    async def _on_tokens(
        self,
        cumulative: int,
        today: int,
        cost_cumulative: float,
        cost_today: float,
        _entries: list,
    ) -> None:
        self.state.set_tokens(cumulative, today, cost_cumulative, cost_today)
        await self._push_heartbeat()

    async def _on_assistant_text(self, _transcript_path: str, text: str, _uuid: str) -> None:
        """Fired by the JSONL tailer the moment a new assistant text record
        lands on disk (typically <500 ms after Claude Code finishes the
        message). Emitting here beats the Stop hook, so the stick receives
        the '@ ...' entry while the user is still looking at the terminal —
        before auto-off kicks in.

        Only a session eve's hooks know: the tailer reads every transcript
        under the roots, and a background Claude (claude-mem's observer,
        whose hooks never reach eve) once had its "Prompt is too long" error
        relayed to the phone as Claude's answer (2026-10-12). Claude Code
        names a transcript <session_id>.jsonl."""
        session = next((s for s in self.state.sessions.values()
                        if s.transcript_path == _transcript_path), None) \
            or self.state.sessions.get(os.path.splitext(os.path.basename(_transcript_path))[0])
        if session is None:
            log.debug("tailer: assistant text from an unknown session, not relayed")
            return
        self.state.add_entry(f"@ {truncate_utf8_bytes(text, _ENTRY_PAYLOAD_MAX_BYTES)}")
        log.info("tailer: new assistant text → entry added (state.entries=%d)",
                 len(self.state.entries))
        await self._push_heartbeat(force=True)
        inlet = getattr(self, "_telegram", None)
        if inlet is not None and inlet.claude:
            spawn(self, inlet.relay_text(text, session.cwd or ""))


def _work_note(daemon: Any, evt: str, req: dict[str, Any]) -> None:
    """A hook event for the Work sessions' registry (work_sessions.WorkSessions.note), when it exists. A stub
    daemon in a test has none; a failure costs the Work tab's state, never the hook's reply."""
    work = getattr(daemon, "_work", None)
    if work is None:
        return
    try:
        work.note(evt, req)
    except Exception as e:  # noqa: BLE001
        log.warning("work sessions: note %s failed (%s)", evt, type(e).__name__)
