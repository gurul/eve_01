"""What the board sends the daemon: frames, reports, touches and acks, one method each, found in two tables."""

from __future__ import annotations

import logging
import time
from typing import Any

from ..robot.vision import decode_frame
from .common import log, spawn


class BoardEvents:
    """Every object the robot or the controller puts on the link (``self.ble``'s on_message)."""

    async def _handle_ble(self, obj: dict[str, Any]) -> None:
        # Handlers are called through the tables, not self: tests drive this on a stub with only the parts it needs.
        for key, report in BLE_REPORTS:
            part = obj.get(key)
            if isinstance(part, dict):
                await report(self, part)
                return
        cmd = obj.get("cmd")
        handler = BLE_COMMANDS.get(cmd) if isinstance(cmd, str) else None
        if handler is not None:
            await handler(self, obj)
            return
        pose = obj.get("pose")
        if isinstance(pose, dict):
            BoardEvents._ble_pose(self, pose)
            return
        ack = obj.get("ack")
        if ack == "status":
            self._link_health.answered()
            if obj.get("ok"):
                BoardEvents._ble_status(self, obj.get("data") or {})
                return
        if ack is not None:
            self._acks.route(ack, obj)
            return
        if cmd in {"name", "owner", "unpair", "char_begin", "char_end", "file", "file_end", "chunk"}:
            # We're the central; we don't send these, but acknowledge defensively.
            return
        log.debug("ble: unhandled %r", obj)

    async def _ble_frame(self, frame: dict[str, Any]) -> None:
        if frame.get("snap") is True:
            # The photo we asked for: hand it to the waiting diary, never
            # to the face tracker (it is 320x240, and it is not a stream
            # frame). An unasked-for snap is dropped.
            waiter, self._snap_waiter = self._snap_waiter, None
            if waiter is not None and not waiter.done():
                try:
                    waiter.set_result(decode_frame(frame))
                except ValueError as e:
                    waiter.set_exception(e)
            return
        # Camera frame: hottest object on the link (5/s). Hand it to the
        # tracker, which parks or runs it and replies with the face cmd.
        # While exploring, also keep the newest one for the next waypoint
        # sample (the explore loop decodes it, once, when it is due).
        if self._explorer.active:
            self._explore_raw_frame = frame
        # The head pose rides on every frame; the scene watcher keeps only the
        # newest frame, and only while a conversation is open.
        self._head.observe(frame.get("yaw"), frame.get("pitch"))
        self._scene.offer(frame)
        await self._vision.on_frame(frame)

    async def _ble_expression(self, expression: dict[str, Any]) -> None:
        service = getattr(self, "_expressions", None)
        if service is not None:
            service.observe(expression)

    async def _ble_diag(self, diag: dict[str, Any]) -> None:
        # Crash/hang report from the board (see firmware diag.h). Logged at
        # WARNING when the previous run died abnormally, because that line
        # is the whole point: it says what the board was doing when it
        # froze, which nothing else on this link can tell us.
        reset = diag.get("reset", "?")
        abnormal = reset in ("PANIC", "TASK-WATCHDOG", "INT-WATCHDOG",
                             "BROWNOUT", "other-watchdog")
        self._last_diag = diag
        log.log(
            logging.WARNING if abnormal else logging.INFO,
            "board diag: boot #%s after %s (up=%ss heap=%s min=%s psram=%s)",
            diag.get("boot"), reset, diag.get("up"),
            diag.get("heap"), diag.get("minheap"), diag.get("psram"),
        )
        # The single most valuable field after a watchdog reset: which
        # loop() phase never returned. The firmware has always sent it;
        # dropping it here is why a week of TASK-WATCHDOG resets never
        # named the hanging call.
        if "diedIn" in diag:
            log.log(
                logging.WARNING if abnormal else logging.INFO,
                "  died in: %s (entered %sms, %s loops)",
                diag.get("diedIn"), diag.get("diedAtMs"), diag.get("loops"),
            )
        for ev in diag.get("last") or []:
            log.log(logging.WARNING if abnormal else logging.INFO,
                    "  pre-reset event: %s", ev)

    async def _ble_explore(self, obj: dict[str, Any]) -> None:
        # Two quick taps on the screen: come back. The board only sends
        # this while it is exploring, so it always means stop.
        self._note_activity()
        log.info("explore: called back by a double tap")
        await self._dismiss_explore("double tap")

    async def _ble_music(self, obj: dict[str, Any]) -> None:
        # Spotify mode's input from the Voice PE (music_mode.py): clicks, holds and the dial.
        self._note_activity()
        mode = getattr(self, "_music_mode", None)
        if mode is not None:
            await mode.on_input(obj)
        else:
            ctl = getattr(self, "_controller", None)
            if ctl is not None:                        # no Spotify: a board stuck in the mode is put back
                await ctl.show({"cmd": "music_mode", "on": False})

    async def _ble_ptt(self, obj: dict[str, Any]) -> None:
        # The board's button held to talk (Voice PE, desk_call.py): the Mini App's push-to-talk call, on
        # the desk. A wake-word conversation already has the mic, so a press during one is ignored. A
        # release always goes through: dropped, it left the mic of a press made before the conversation
        # open.
        self._note_activity()
        on = bool(obj.get("on"))
        self._ptt_held = on
        if on and self._conversation is not None and not self._conversation.done():
            log.info("board ptt during a conversation — ignored")
            return
        await self._desk_calls_get().press(on)

    async def _ble_touched(self, cmd: str) -> bool:
        """A touch on the board ("focus" or "key"): True when a conversation is open and it does nothing more."""
        # The human is here, stop exploring — at
        # once, and even a manual explore, which ignores the idle clock.
        self._note_activity()
        await self._dismiss_explore(f"touch ({cmd})")
        # ... but a touch during a conversation does nothing more. On
        # 2026-09-10 a phantom body-pad blip in the attention pose sent
        # focus and killed a live task; a terminal raise would also take
        # the frontmost app from a running computer-use task. The
        # conversation ends by voice (goodbye), not by a touch.
        if self._conversation is not None and not self._conversation.done():
            log.info("board touch (%s) during a conversation — ignored", cmd)
            return True
        return False

    async def _ble_focus(self, obj: dict[str, Any]) -> None:
        if await BoardEvents._ble_touched(self, "focus"):
            return
        # A tap on the pet in attention state: raise the terminal of the
        # session that is waiting on the human (oldest pending permission,
        # else newest needs-input session).
        from ..coding.focus_terminal import focus_session_terminal
        cwd = self.state.attention_cwd()
        log.info("focus: requested for %r", cwd or "(unknown session)")
        spawn(self, focus_session_terminal(cwd))

    async def _ble_key(self, obj: dict[str, Any]) -> None:
        if await BoardEvents._ble_touched(self, "key"):
            return
        # Swipe-down on the pet → Enter on the host.
        if self._keys is None:
            from ..computer.key_tap import KeyTapper
            self._keys = KeyTapper()
        self._keys.tap(str(obj.get("name") or ""))

    def _ble_pose(self, pose: dict[str, Any]) -> None:
        # {"pose":{"y":tenths,"p":tenths}}: where the head actually is, ten times a
        # second, but only while a motion runs. It exists because the camera
        # frames that normally carry the pose are quarantined for the whole of a
        # movement, so this is the only way to measure a delivered swing.
        yaw, pitch = pose.get("y"), pose.get("p")
        if isinstance(yaw, (int, float)) and isinstance(pitch, (int, float)):
            self._head.observe(yaw / 10.0, pitch / 10.0)
            self._motion_trace.append((time.monotonic(), yaw / 10.0, pitch / 10.0))
            del self._motion_trace[:-400]

    def _ble_status(self, data: dict[str, Any]) -> None:
        """The board's answer to {"cmd":"status"}, per REFERENCE.md:
        {"ack":"status","ok":true,"data":{"name","sec","bat":{...},"sys":{...},"stats":{...}}}."""
        # "sec" is the board's BLE encryption; over a USB cable there is nothing to sniff,
        # so leave it unknown (no warning, no HUD "UNSEC").
        sec = None if getattr(self.ble, "wired", False) else data.get("sec")
        if sec is not None and sec != self._last_stick_sec:
            log.info(
                "stick link: %s (was %s)",
                "ENCRYPTED" if sec else "UNENCRYPTED — transcript sniffable!",
                self._last_stick_sec,
            )
            self._last_stick_sec = bool(sec)
        snd = data.get("snd")               # firmware with {"cmd":"sound"}; older boards omit it
        if isinstance(snd, bool) and snd != self._sound.on:
            log.info("sound: board has sound %s but the owner chose %s — re-sending",
                     "on" if snd else "off", "on" if self._sound.on else "off")
            spawn(self, self._send_sound())
        bat = data.get("bat") or {}
        if isinstance(bat, dict) and bat:
            pct = bat.get("pct")
            ma = bat.get("mA")
            if isinstance(pct, int) and pct != self._last_stick_battery_pct:
                charging = "+" if isinstance(ma, int) and ma < 0 else " "
                log.info("stick battery: %d%% %s", pct, charging)
                self._last_stick_battery_pct = pct
        sys_info = data.get("sys") or {}
        if isinstance(sys_info, dict):
            free = sys_info.get("fsFree")
            total = sys_info.get("fsTotal")
            if isinstance(free, int) and isinstance(total, int):
                if total == 0:
                    # LittleFS isn't mounted. Firmware calls begin(false),
                    # so an un-formatted partition reports 0/0. push-character
                    # will fail with "have 0K" until the user factory-resets
                    # the stick (hold A → settings → reset → factory reset),
                    # which runs LittleFS.format().
                    log.error(
                        "stick LittleFS appears unformatted (fsTotal=0). "
                        "Run factory reset on the stick to format it; "
                        "push-character will reject until then."
                    )
                else:
                    log.info("stick fs: %d/%d bytes free (%.0f%%)",
                             free, total, 100.0 * free / total)


# _handle_ble's tables: what the board reports under its own key (checked first, in this order: a camera frame is the
# hottest object on the link), and what it asks with {"cmd": ...}. Called as handler(daemon, part).
BLE_REPORTS = (("frame", BoardEvents._ble_frame), ("expression", BoardEvents._ble_expression),
               ("diag", BoardEvents._ble_diag))
BLE_COMMANDS: dict[str, Any] = {
    "explore": BoardEvents._ble_explore,
    "music": BoardEvents._ble_music,
    "ptt": BoardEvents._ble_ptt,
    "focus": BoardEvents._ble_focus,
    "key": BoardEvents._ble_key,
}
