"""The daemon's local socket: one method per event, and the table that finds it."""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from ..robot.explore import ExploreRefused
from .common import log
from .sessions import SessionsHost

CHAT_MAX_CHARS = 4000     # a Telegram message is at most 4096 characters
MCP_CALL_MARGIN_SECS = 120.0   # an eve MCP call waits the chat's ask_timeout_secs plus this (eve_mcp.py)
MCP_CALL_BOUND_SECS = 90.0     # the daemon answers within ask_timeout_secs plus this: before the MCP side gives up
MCP_STILL_RUNNING = ("that call is still running in eve, so its outcome is unknown: it may yet run or finish. "
                     "Do not retry it; ask the owner what happened.")

class IpcHost:
    """Every request on the 0600 socket: the hooks, the CLI, the menu-bar app and a Work session's tools."""

    async def _handle_ipc(self, req: dict[str, Any]) -> dict[str, Any]:
        evt = req.get("evt")
        # At DEBUG: one line per hook event was half the log. pretooluse has its own line, and the polls
        # (get_state is the hud's) say nothing even there.
        if evt not in ("pretooluse", "get_state", "expressions"):
            log.debug("ipc evt=%r session=%s", evt, (req.get("session_id") or "?")[:8])
        # Every hook event is activity for the idle explorer, except the
        # polls that fire on their own (statusline, diag watch).
        if evt not in ("get_state", "diag", "explore", "expressions"):
            self._note_activity()

        # One method per event (_ipc_<evt>), found in IPC_HANDLERS below the class. Called through the class,
        # not self: tests drive these handlers on a stub that carries only the methods it needs.
        handler = IPC_HANDLERS.get(evt) if isinstance(evt, str) else None
        if handler is None:
            return {"ok": False, "error": f"unknown evt: {evt!r}"}
        return await handler(self, req)

    async def _ipc_expressions(self, req: dict[str, Any]) -> dict[str, Any]:
        service = self._expressions
        action = req.get("action", "status")
        if action in ("on", "off"):
            await service.set_enabled(action == "on")
        elif action in ("react", "audition"):
            text = req.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > 2000:
                return {"ok": False, "error": "text must contain 1..2000 characters"}
            phone = getattr(self, "_phone_expressions", None)
            if (action == "react" and not self.ble.connected and phone is not None and phone.enabled
                    and phone.connected()):
                service = phone                 # no board: a react shows on the live phone call's face
            elif not service.enabled or not service.ready or not self.ble.connected:
                return {"ok": False, "error": "expressions are not ready or board is disconnected"}
            if action == "audition":
                phase = req.get("phase", "speaking")
                if phase not in ("speaking", "listening", "idle"):
                    return {"ok": False, "error": "audition phase must be speaking, listening, or idle"}
                if ((self._conversation is not None and not self._conversation.done())
                        or (self._expression_audition is not None and not self._expression_audition.done())):
                    return {"ok": False, "error": "wait until the conversation or audition ends"}
                previous = self._agent_state
                self._on_agent_state(phase)

                async def restore_phase():
                    try:
                        await asyncio.sleep(6)
                    finally:
                        if (self._agent_state == phase and
                                (self._conversation is None or self._conversation.done())):
                            self._on_agent_state(previous)

                self._expression_audition = asyncio.create_task(restore_phase(), name="expression-audition")
            event = service.offer("demo", text)
            return {"ok": event is not None, "id": event, "expressions": service.status()}
        elif action != "status":
            return {"ok": False, "error": "unknown expression action"}
        phone = getattr(self, "_phone_expressions", None)
        return {"ok": True, "connected": self.ble.connected, "expressions": service.status(),
                "phone": None if phone is None else {"connected": phone.connected(), **phone.status()}}

    async def _ipc_explore(self, req: dict[str, Any]) -> dict[str, Any]:
        # `eve-bridge explore [start|stop|status]`: the owner sends
        # the robot off to look around (or calls it back) by hand.
        action = str(req.get("action") or "start")
        if action == "start":
            try:
                await self._request_explore("requested by cli")
            except ExploreRefused as e:
                return {"ok": False, "error": str(e), "connected": self.ble.connected,
                        "explore": self._explorer.status()}
        elif action == "stop":
            self._note_activity()   # the human is here
            await self._dismiss_explore("requested by cli")
        elif action != "status":
            return {"ok": False, "error": f"unknown explore action: {action!r}"}
        return {"ok": True, "connected": self.ble.connected, "explore": self._explorer.status()}

    async def _ipc_lesson(self, req: dict[str, Any]) -> dict[str, Any]:
        # `eve-bridge lesson <action>`: the lesson voice tool's path, from a terminal.
        return await self._handle_lesson(req)

    async def _ipc_notes(self, req: dict[str, Any]) -> dict[str, Any]:
        # `eve-bridge notes start|stop|status`, and the voice path.
        action = str(req.get("action") or "status")
        # stop and status reach the phone's notes while they are on; start is always the room's
        server = getattr(getattr(self, "_miniapp", None), "server", None)
        calls = getattr(server, "calls", None)
        if action != "start" and calls is not None and getattr(calls, "notes", None) is not None:
            phone = await calls.notes_action(action, reason=str(req.get("reason") or "asked"))
            if phone is not None:
                return phone
        taker = self._room_notes_taker()
        if action == "start":
            return taker.start()
        if action == "stop":
            return await taker.stop(str(req.get("reason") or "asked"))
        return {"ok": True, **taker.status()}

    async def _ipc_trace(self, req: dict[str, Any]) -> dict[str, Any]:
        # The pose series the board reported during the last motion.
        return {"ok": True, "trace": [[round(t, 3), y, p] for t, y, p in self._motion_trace]}

    async def _ipc_pose(self, req: dict[str, Any]) -> dict[str, Any]:
        # Where the head actually is, as the BOARD reports it on every camera
        # frame (~4.3/s, head.observe). Sampling this during a motion is how a
        # delivered swing is measured without a camera pointed at the room —
        # the plan's own check, and the only one that reads the servos rather
        # than the request.
        head = self._head
        return {"ok": True, "yaw": getattr(head, "yaw", None),
                "pitch": getattr(head, "pitch", None),
                "at": getattr(head, "pose_at", None),
                "connected": self.ble.connected}

    async def _ipc_follow(self, req: dict[str, Any]) -> dict[str, Any]:
        # A follow-only test: the follower gets a conversation phase ("listening") for `secs` seconds, with no
        # voice, ring or expressions, so eve just keeps its eyes on whoever is in front of it. "stop" ends it.
        follower = self._follower
        task = getattr(self, "_follow_test", None)
        if task is not None and not task.done():
            task.cancel()
        if str(req.get("action") or "start") == "stop":
            await follower.on_phase("idle")
            if self.ble.connected:
                await self.ble.send({"cmd": "agent", "state": "idle"})
            return {"ok": True, "phase": follower.phase}
        secs = max(1.0, min(600.0, float(req.get("secs") or 60)))

        async def hold() -> None:
            try:
                await asyncio.sleep(secs)
            finally:
                if follower.phase == "listening":
                    await follower.on_phase("idle")
                    if self.ble.connected:
                        await self.ble.send({"cmd": "agent", "state": "idle"})
                    log.info("follow test: over")

        # The board accepts a host look in any state only during a conversation (hostlook.h), so the test
        # shows it one, as a desk call would; otherwise an attention state silently keeps the head.
        if self.ble.connected:
            await self.ble.send({"cmd": "agent", "state": "listening"})
        await follower.on_phase("listening")
        log.info("follow test: following for %.0f s", secs)
        self._follow_test = asyncio.create_task(hold(), name="follow-test")
        return {"ok": True, "phase": follower.phase, "secs": secs, "connected": self.ble.connected}

    async def _ipc_axis(self, req: dict[str, Any]) -> dict[str, Any]:
        # The head's axis directions (body.cpp, saved on the board). With "pitch_rev"/"yaw_rev" it sets them;
        # without, it reads them. The head calibration page (head_cal.py) drives this.
        if not self.ble.connected:
            return {"ok": False, "error": "the robot is not connected"}
        cmd: dict[str, Any] = {"cmd": "axis"}
        for k in ("pitch_rev", "yaw_rev"):
            if req.get(k) is not None:
                cmd[k] = bool(req[k])
        waiter = self.expect_ack("axis")
        try:
            await self.ble.send(cmd)
            ack = await self.wait_for_ack("axis", timeout=3.0, waiter=waiter)
        except asyncio.TimeoutError:
            return {"ok": False, "error": "the board did not answer (older firmware?)"}
        n = int(ack.get("n") or 0)
        log.info("axis: pitch_rev=%s yaw_rev=%s", bool(n & 2), bool(n & 1))
        return {"ok": True, "pitch_rev": bool(n & 2), "yaw_rev": bool(n & 1)}

    async def _ipc_move(self, req: dict[str, Any]) -> dict[str, Any]:
        # `eve-bridge move …`: a named motion the BOARD runs. The host
        # only names it; motion.h admits every number before a servo sees it,
        # so this path cannot ask for something unsafe however it is called.
        from ..robot import motion as motion_mod
        kind = str(req.get("kind") or "osc")
        try:
            if kind == "stop":
                cmd = motion_mod.stop_command()
            elif kind == "keys":
                cmd = motion_mod.keys_command(req.get("preset"), req.get("keys"))
            else:
                cmd = motion_mod.osc_command(
                    req.get("preset"), speed=float(req.get("speed") or 1.0),
                    **{k: req[k] for k in ("yaw_amp", "pitch_amp", "period_ms",
                                           "pitch_period_ms", "phase_deg", "cycles",
                                           "dwell_pct", "jitter_pct", "center_yaw",
                                           "center_pitch") if req.get(k) is not None})
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if not self.ble.connected:
            return {"ok": False, "error": "the board is not connected"}
        ok = await self.ble.send(cmd)
        if kind != "stop":
            log.info("move: %s — %s", req.get("preset") or kind, motion_mod.describe(cmd))
        else:
            log.info("move: stop")
        return {"ok": bool(ok), "sent": cmd, "asked": motion_mod.predict(cmd),
                "connected": self.ble.connected}

    async def _ipc_celebrate(self, req: dict[str, Any]) -> dict[str, Any]:
        # Host-triggered celebration. Reuses the same `completed: true`
        # heartbeat flag the pet already celebrates on, so no firmware
        # support is needed — the board cannot tell this from a finished
        # Claude turn, which is exactly the point.
        secs = float(req.get("secs") or 5.0)
        self.state.pulse_completed(secs)
        await self._push_heartbeat(force=True)
        log.info("celebrate: pulsed for %.0fs", secs)
        return {"ok": True, "connected": self.ble.connected}

    async def _ipc_species(self, req: dict[str, Any]) -> dict[str, Any]:
        # Replaces the retired on-device menu. Firmware persists the index
        # in NVS, so this survives reboots.
        idx = int(req.get("idx") or 0)
        if self.ble.connected:
            await self.ble.send({"cmd": "species", "idx": idx})
            log.info("species: set to index %d", idx)
        return {"ok": True, "connected": self.ble.connected}

    async def _ipc_diag(self, req: dict[str, Any]) -> dict[str, Any]:
        # `eve-bridge diag`: ask the board for a fresh report, then
        # return the last one we hold. The board's reply arrives
        # asynchronously over serial, so a request now shows up in the
        # NEXT call — hence returning both.
        if self.ble.connected:
            await self.ble.send({"cmd": "diag"})
        return {"ok": True, "connected": self.ble.connected,
                "diag": self._last_diag}

    async def _ipc_identity(self, req: dict[str, Any]) -> dict[str, Any]:
        # `eve-bridge identity status|reset`. The daemon owns the
        # in-memory prints, so a reset must go through it while it runs.
        return self._handle_identity(str(req.get("action") or "status"))

    async def _ipc_push_character(self, req: dict[str, Any]) -> dict[str, Any]:
        path = req.get("path")
        if not isinstance(path, str) or not path:
            return {"ok": False, "error": "missing 'path'"}
        if not self.ble.connected:
            return {"ok": False, "error": "ble not connected"}
        try:
            from ..robot.folder_push import push_character
            result = await push_character(self, path)
        except Exception as e:  # noqa: BLE001
            log.exception("push_character failed")
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
        return {"ok": True, **result}

    async def _ipc_unpair(self, req: dict[str, Any]) -> dict[str, Any]:
        # Tell the stick to erase its stored bond so the next pairing
        # shows a fresh passkey (REFERENCE.md §Security and pairing).
        # Macos side still needs a manual 'Forget' from System Settings.
        if not self.ble.connected:
            return {"ok": False, "error": "ble not connected"}
        ok = await self.ble.send({"cmd": "unpair"})
        log.info("unpair: sent cmd:unpair to stick (ble write %s)",
                 "ok" if ok else "fail")
        return {"ok": bool(ok)}

    async def _ipc_sound(self, req: dict[str, Any]) -> dict[str, Any]:
        # `eve-bridge sound [on|off|status]`
        action = req.get("action")
        if action in ("on", "off"):
            self._set_sound(action == "on")
        return {"ok": True, "sound": "on" if self._sound.on else "off", "connected": self.ble.connected}

    async def _ipc_mic(self, req: dict[str, Any]) -> dict[str, Any]:
        # `eve-bridge mic [on|off|status]`, and the menu-bar app's switch.
        action = req.get("action")
        if action in ("on", "off"):
            if self._mic.set(action == "on"):
                log.info("mic: %s (owner's choice)", action)
            self._apply_mic("your choice")
        return self._mic_status()

    async def _ipc_chat(self, req: dict[str, Any]) -> dict[str, Any]:
        """The chat window's reply box (widget/StackChanNotes/ChatView.swift): typed words, handled as a
        Telegram text from the owner, so they reach the same brain with every tool. The transcript records
        them and the replies, which is where the window reads the conversation from. The socket is 0600:
        only the owner's own programs can speak as the owner here."""
        text = str(req.get("text") or "").strip()[:CHAT_MAX_CHARS]
        tg = getattr(self, "_telegram", None)
        if tg is None or getattr(tg, "_chat_id", None) is None:
            return {"ok": False, "error": "eve's Telegram chat isn't running, or no owner has texted it yet"}
        if not text:
            return {"ok": False, "error": "nothing to send"}
        tg.hear(text, on_call=False)                     # typed, not said: never read on a call
        return {"ok": True}

    async def _ipc_mcp_tools(self, req: dict[str, Any]) -> dict[str, Any]:
        """A Work session's eve MCP server (eve_mcp.py) asks for the tools: the chat brain's own, now
        (TelegramInlet.session_tools). Only with the token of a Work session eve started that has not ended."""
        refused = _mcp_refusal(self, req)
        if refused is not None:
            return refused
        inlet = getattr(self, "_telegram", None)
        try:
            tools, _ = inlet.session_tools()
        except Exception as e:  # noqa: BLE001 — the type only: the request holds a token
            log.warning("work sessions: the tool list failed (%s)", type(e).__name__)
            return {"ok": False, "error": "eve couldn't list its tools"}
        log.info("work sessions: %s listed %d tools", str(req.get("sid"))[:8], len(tools))
        secs = float(getattr(getattr(inlet, "config", None), "ask_timeout_secs", 180.0)) + MCP_CALL_MARGIN_SECS
        return {"ok": True, "tools": tools, "call_secs": secs}

    async def _ipc_mcp_call(self, req: dict[str, Any]) -> dict[str, Any]:
        """One tool call from a Work session's eve MCP server, run through the chat's own gate and tool path
        (TelegramInlet.session_call): an acting tool asks the owner on the phone, and this waits for the answer."""
        refused = _mcp_refusal(self, req)
        if refused is not None:
            return refused
        inlet = getattr(self, "_telegram", None)
        name, args = req.get("name"), req.get("args")
        # The daemon bounds the call, never the MCP side: it answers within MCP_CALL_BOUND_SECS of the ask timeout,
        # before eve_mcp.py gives up waiting. A call still running then is not cancelled (an owner-approved
        # purchase or send may be half done); it goes on in _background and the session is told the outcome is
        # unknown and not to retry it.
        ask = float(getattr(getattr(inlet, "config", None), "ask_timeout_secs", 180.0))
        task = asyncio.ensure_future(inlet.session_call(name, args if isinstance(args, dict) else {},
                                                        sid=str(req.get("sid"))))
        try:
            result, outside = await asyncio.wait_for(asyncio.shield(task), timeout=ask + MCP_CALL_BOUND_SECS)
        except asyncio.TimeoutError:
            background = getattr(self, "_background", None)
            if isinstance(background, set):
                background.add(task)
                task.add_done_callback(background.discard)
            task.add_done_callback(_mcp_late_done)
            log.warning("work sessions: %s's tool call is still running after %.0f s; told the session the "
                        "outcome is unknown", str(req.get("sid"))[:8], ask + MCP_CALL_BOUND_SECS)
            return {"ok": False, "error": MCP_STILL_RUNNING}
        except asyncio.CancelledError:
            task.cancel()
            raise
        except Exception as e:  # noqa: BLE001 — the type only: the request holds a token and the arguments
            log.warning("work sessions: a tool call failed (%s)", type(e).__name__)
            return {"ok": False, "error": "that tool call failed in eve"}
        return {"ok": True, "result": result, "outside": outside}

    async def _ipc_get_state(self, req: dict[str, Any]) -> dict[str, Any]:
        # Queried by the `eve-bridge hud` subcommand (or anyone else
        # who wants a one-shot snapshot). Kept small on purpose.
        return {
            "ok": True,
            "state": {
                "ble_connected": self.ble.connected,
                "mic_listening": self._ears is not None and self._ears.listening,
                "sec": self._last_stick_sec,
                "battery_pct": self._last_stick_battery_pct,
                "total": self.state.total,
                "running": self.state.running_count,
                "waiting": self.state.waiting_count,
                "tokens_cumulative": self.state.tokens_cumulative,
                "tokens_today": self.state.tokens_today,
                "cost_cumulative": self.state.cost_cumulative,
                "cost_today": self.state.cost_today,
                "last_entry": self.state.entries[0].text if self.state.entries else "",
            },
        }


def _mcp_late_done(task: "asyncio.Future[Any]") -> None:
    """A Work session's tool call that outlived its answer: log how it ended (never its result)."""
    if task.cancelled():
        log.info("work sessions: a late tool call was cancelled")
        return
    err = task.exception()
    log.info("work sessions: a late tool call finished (%s)", type(err).__name__ if err else "done")


def _mcp_refusal(daemon: Any, req: dict[str, Any]) -> Optional[dict[str, Any]]:
    """None when the request carries the token of a live Work session and the chat is up; else the refusal."""
    work = getattr(daemon, "_work", None)
    if work is None or not work.check_token(req.get("sid"), req.get("token")):
        log.info("work sessions: refused an eve MCP request (no such session, or a wrong token)")
        return {"ok": False, "error": "not a live Work session eve started"}
    inlet = getattr(daemon, "_telegram", None)
    if inlet is None or getattr(inlet, "_chat_id", None) is None:
        return {"ok": False, "error": "eve's chat isn't running, or no owner has texted it yet"}
    return None


# _handle_ipc's dispatch table: event name -> handler (called as handler(daemon, req)).
IPC_HANDLERS: dict[str, Any] = {
    "expressions": IpcHost._ipc_expressions,
    "explore": IpcHost._ipc_explore,
    "lesson": IpcHost._ipc_lesson,
    "notes": IpcHost._ipc_notes,
    "trace": IpcHost._ipc_trace,
    "pose": IpcHost._ipc_pose,
    "axis": IpcHost._ipc_axis,
    "follow": IpcHost._ipc_follow,
    "move": IpcHost._ipc_move,
    "celebrate": IpcHost._ipc_celebrate,
    "species": IpcHost._ipc_species,
    "diag": IpcHost._ipc_diag,
    "identity": IpcHost._ipc_identity,
    "session_start": SessionsHost._ipc_session_start,
    "session_end": SessionsHost._ipc_session_end,
    "turn_begin": SessionsHost._ipc_turn_begin,
    "turn_end": SessionsHost._ipc_turn_end,
    "pretooluse": SessionsHost._ipc_pretooluse,
    "permissionrequest": SessionsHost._ipc_permissionrequest,
    "push_character": IpcHost._ipc_push_character,
    "unpair": IpcHost._ipc_unpair,
    "sound": IpcHost._ipc_sound,
    "mic": IpcHost._ipc_mic,
    "chat": IpcHost._ipc_chat,
    "mcp_tools": IpcHost._ipc_mcp_tools,
    "mcp_call": IpcHost._ipc_mcp_call,
    "get_state": IpcHost._ipc_get_state,
    "posttooluse": SessionsHost._ipc_posttooluse,
    "notification": SessionsHost._ipc_notification,
}
