"""What the daemon sends the board, and whether it arrives: heartbeat, resync, status polls, camera, sound."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Optional

from ..robot.identity import FaceIdentity, OwnerIdentity, configured_threshold, make_describer
from ..robot.identity import default_path as identity_default_path
from ..robot.protocol import HEARTBEAT_KEEPALIVE, build_heartbeat, build_time_sync
from ..robot.sound import build_sound_cmd
from ..robot.vision import STATS_INTERVAL_SECS as VISION_STATS_SECS
from ..robot.vision import build_cam_cmd
from .common import log, spawn


class BoardLink:
    """The daemon's side of the link to the robot and the controller (``self.ble``)."""

    async def _heartbeat_loop(self) -> None:
        while not self._shutdown.is_set():
            await self._push_heartbeat()
            try:
                await asyncio.wait_for(self._shutdown.wait(), timeout=HEARTBEAT_KEEPALIVE)
            except asyncio.TimeoutError:
                continue

    async def _push_heartbeat(self, force: bool = False) -> None:
        import json

        snap = build_heartbeat(self.state, codec=self._cjk_codec)
        # Dedup key is the Python-side serialized snapshot, not the wire bytes
        # — same dict means same content regardless of wire codec.
        serialized = json.dumps(snap, sort_keys=True, ensure_ascii=False)
        now = time.monotonic()
        changed = serialized != self._last_hb_serialized
        stale = (now - self._last_hb_sent_at) >= HEARTBEAT_KEEPALIVE
        if not (force or changed or stale):
            return
        if self.ble.connected:
            # Monitor build: what actually went on the wire for the agent
            # table. Keep this — "the board shows 0 sessions" has to be
            # separable from "the daemon sent 0 sessions", and reading that
            # off a photo of an e-ink panel is not a diagnosis.
            log.debug(
                "hb->board: total=%d running=%d waiting=%d agents=%s",
                snap["total"], snap["running"], snap["waiting"],
                [f"{a['n']}:{a['s']}" for a in snap.get("agents", [])],
            )
            log.debug(
                "heartbeat: %d bytes, entries=%d (last=%r), force=%s, changed=%s",
                len(serialized), len(snap.get("entries", [])),
                snap["entries"][-1] if snap.get("entries") else None,
                force, changed,
            )
            ok = await self.ble.send(snap, codec=self._cjk_codec)
            if ok:
                self._last_hb_serialized = serialized
                self._last_hb_sent_at = now
            else:
                log.warning("heartbeat: ble.send returned failure")
        else:
            # No robot plugged in: the controller still needs the heartbeat. Its copy came only from the robot's
            # sends, so with the StackChan retired the Voice PE heard nothing, counted itself offline after 30 s
            # and refused hold to talk (2026-10-24).
            ctl = getattr(self, "_controller", None)
            if ctl is not None and ctl.connected:
                await ctl.mirror(snap)
                self._last_hb_serialized = serialized
                self._last_hb_sent_at = now

    async def _heartbeat_after(self, delay: float) -> None:
        """Schedule one heartbeat push after ``delay`` seconds. Used by the
        celebrate-pulse logic to flush the completed=false transition right
        when the pulse expires, instead of waiting for the next keepalive."""
        try:
            await asyncio.sleep(delay)
            await self._push_heartbeat(force=True)
        except asyncio.CancelledError:
            return

    async def _resync_board(self) -> None:
        """Re-run the on-connect resync after a board reboot on a live link:
        time sync, forced heartbeat, status poll. The board buffers serial RX
        during its boot-time panel clear, so no settling delay is needed."""
        log.info("board rebooted under a live link — resyncing time + state")
        await BoardLink._send_resync(self)

    async def _send_resync(self) -> None:
        """What a board needs after a reboot or a (re)connect, in this order (test_vision pins it): the time,
        a forced heartbeat, a status poll, then listening, the agent's face, the camera and the sound. One
        copy for both paths, so a step added for one is never missing from the other. Called through the
        class: tests run these methods on a stub."""
        await self.ble.send(build_time_sync())
        await self._push_heartbeat(force=True)
        await self.ble.send({"cmd": "status"})
        await self._reset_listen()
        await self._resync_agent()
        await self._send_cam(True)
        await self._send_sound()

    async def _on_ble_connected(self) -> None:
        """On every (re)connect, emit time sync + force a heartbeat + kick
        a status poll so we learn the link's encryption state right away."""
        while not self._shutdown.is_set():
            await self.ble.wait_connected()
            # Guard against a stale connected-event: if we woke but the link is
            # already gone (the event was set but cleared a beat later, or a
            # teardown race), don't fire sends into a dead link and spin. Sleep
            # briefly and re-wait instead of looping with no delay.
            if not self.ble.connected:
                await asyncio.sleep(0.5)
                continue
            await BoardLink._send_resync(self)
            self._apply_mic("the robot connected")
            # Wait for the connection to drop before waiting again.
            while self.ble.connected and not self._shutdown.is_set():
                await asyncio.sleep(1.0)
            self._apply_mic("the robot is not connected")

    async def _status_poller(self) -> None:
        """Poll the stick for status, and use the replies as a TX health check.

        The status ack is the only thing that proves host→board writes are
        landing. A half-dead link — reads fine, writes silently go nowhere —
        keeps RX_SILENCE_SECS happy (the board is still talking) while the board
        shows "No Claude connected" because no heartbeat ever reaches it.
        Missing acks are the only signal, so treat them as one.
        """
        POLL_INTERVAL = 60.0
        health = self._link_health
        while not self._shutdown.is_set():
            try:
                await asyncio.wait_for(self._shutdown.wait(), timeout=POLL_INTERVAL)
                return
            except asyncio.TimeoutError:
                pass
            if not self.ble.connected:
                continue
            if health.overdue():
                why = (f"no status ack for {health.MISSED_LIMIT} polls "
                       f"(~{int(health.MISSED_LIMIT * POLL_INTERVAL)}s) — "
                       "writes are not reaching the board")
                pulse = getattr(self.ble, "pulse_reset", None)
                if health.escalation >= 2 and pulse is not None:
                    health.reset_sent()
                    pulse("reconnect did not restore acks; " + why)
                    continue
                force = getattr(self.ble, "force_reconnect", None)
                if force is not None:
                    force(why)
                continue
            health.polled()
            # Re-sync time with every poll. The board's RTC-valid flag is
            # RAM-only, so any watchdog reset blanks the mini clock; a reboot
            # that slips past silence detection (fast reboot, half-dead link)
            # never refires the on-connect time sync, leaving the clock gone
            # until the next reconnect. Periodic sync makes it self-heal
            # within one poll and corrects RTC drift for free.
            await self.ble.send(build_time_sync())
            await self.ble.send({"cmd": "status"})

    async def _send_cam(self, on: bool) -> None:
        """Ask the board to start/stop streaming frames. Only when a detector
        exists: a board streaming at a host that cannot look is wasted link
        time, and the board keeps its own tracking while no host asks."""
        if not self._vision.enabled or not self.ble.connected:
            return
        try:
            await asyncio.wait_for(self.ble.send(build_cam_cmd(on)), timeout=2.0)
        except asyncio.TimeoutError:
            log.warning("vision: cam %s command timed out", "on" if on else "off")

    async def _send_sound(self) -> None:
        """Tell the board the owner's choice. Its firmware gates every chirp on it."""
        if self.ble.connected:
            await self.ble.send(build_sound_cmd(self._sound.on))

    def _set_sound(self, on: bool) -> None:
        """The owner muted or unmuted eve (by voice or `eve-bridge sound`).
        Persisted, and the board is told at once. Motion and LEDs are untouched."""
        if self._sound.set(on):
            log.info("sound: %s (the head and lights keep moving)", "on" if on else "muted")
        if self.ble.connected:
            spawn(self, self._send_sound())

    async def _vision_stats_loop(self) -> None:
        """One summary line per window, and only when frames arrived. Never per-frame."""
        while not self._shutdown.is_set():
            await asyncio.sleep(VISION_STATS_SECS)
            line = self._vision.stats_line()
            if line is not None:
                log.info(line)

    def _make_identity(self) -> Optional[FaceIdentity]:
        """Load the owner prints and wire the Vision describer. None when
        this host cannot produce feature prints — faces stay 'unknown'."""
        if not self._vision.enabled:
            return None
        describe = make_describer()
        if describe is None:
            return None
        core = OwnerIdentity(path=identity_default_path(), threshold=configured_threshold())
        n = core.load()
        log.info("identity: %d owner print(s) loaded from %s (threshold %.2f)", n, core.path, core.threshold)
        return FaceIdentity(core, describe=describe, listen_down=lambda: self._listen_down)

    def _handle_identity(self, action: str) -> dict[str, Any]:
        """Loop thread. The core is lock-guarded, so this is safe against a
        classify/enrol in flight on the vision executor."""
        if action == "reset":
            if self._identity is None:
                core = OwnerIdentity(path=identity_default_path())
                core.load()
                removed = core.reset()
            else:
                removed = self._identity.core.reset()
                self._identity.last_who = None
            log.info("identity: reset — %d owner print(s) removed", removed)
            return {"ok": True, "removed": removed}
        if self._identity is None:
            core = OwnerIdentity(path=identity_default_path(), threshold=configured_threshold())
            core.load()
            st = FaceIdentity(core, describe=lambda f, r: None).status()
        else:
            st = self._identity.status()
        return {"ok": True, "enabled": self._identity is not None, "identity": st}

    def expect_ack(self, ack_type: str, n: Optional[int] = None) -> asyncio.Future[dict[str, Any]]:
        """Register a waiter for ``ack_type`` before the request goes out (link_health.AckWaiters.expect)."""
        return self._acks.expect(ack_type, n)

    async def wait_for_ack(self, ack_type: str, timeout: float = 5.0, *,
                           waiter: Optional[asyncio.Future[dict[str, Any]]] = None) -> dict[str, Any]:
        """Block until we receive an ack matching ``ack_type``. Used by the
        folder-push flow — the firmware requires a per-chunk ack before we
        send the next chunk, since its UART RX buffer is only ~256 bytes.
        Pass the ``waiter`` from expect_ack to wait on one registered before
        the send; without it the waiter is registered here."""
        return await self._acks.wait(waiter if waiter is not None else self.expect_ack(ack_type), timeout)
