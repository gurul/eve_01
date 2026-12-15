"""The idle explorer, the thoughts it shows on the robot's screen, and photos."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any, Optional

from ..memory.diary import Emote, Thought, build_emote_cmd
from ..robot import mac_camera, photos
from ..robot.explore import Action, Look, Mode, Note, Rest, append_note, build_look_cmd, build_mode_cmd
from ..robot.vision import Frame, build_snap_cmd, decode_frame
from .common import log, spawn
from .voice import VoiceHost


class ExploreHost:
    """Runs explore.Explorer against the board and keeps what eve saw."""

    SNAP_TIMEOUT_SECS = 3.0

    def _note_activity(self) -> None:
        """Something happened: a hook event, a board touch, the listen key."""
        self._last_activity_at = time.monotonic()

    def _idle_secs(self, now: float) -> float:
        """Seconds since the last activity. A running or waiting session is
        activity in itself, so the clock does not start until it is gone."""
        if self.state.running_count or self.state.waiting_count:
            self._last_activity_at = now
            return 0.0
        return max(0.0, now - self._last_activity_at)

    async def _explore_loop(self) -> None:
        while not self._shutdown.is_set():
            try:
                await asyncio.wait_for(self._shutdown.wait(), timeout=1.0)
                return
            except asyncio.TimeoutError:
                pass
            try:
                await self._explore_step(time.monotonic())
            except Exception:  # noqa: BLE001
                log.exception("explore: step failed")

    async def _explore_step(self, now: float) -> None:
        """One tick: gather the facts, run the schedule, execute its actions."""
        frame = None
        if self._explorer.wants_frame(now) and self._explore_raw_frame is not None:
            try:
                frame = decode_frame(self._explore_raw_frame)
            except ValueError:
                frame = None
            self._explore_raw_frame = None
        actions = self._explorer.tick(
            now,
            idle_secs=self._idle_secs(now),
            listening=bool(self._listen_sent),
            frame=frame,
            connected=self.ble.connected,
        )
        for action in actions:
            await self._run_explore_action(action)

    async def _run_explore_action(self, action: Action) -> None:
        if isinstance(action, Mode):
            if action.explore:
                log.info("explore: start (%s)", action.reason)
            else:
                log.info("explore: stop (%s)", action.reason)
                self._explore_raw_frame = None
            if self.ble.connected:
                await self.ble.send(build_mode_cmd(action.explore))
        elif isinstance(action, Look):
            log.info("explore: look yaw=%+d pitch=%d", action.yaw, action.pitch)
            if self.ble.connected:
                await self.ble.send(build_look_cmd(action.yaw, action.pitch, action.hold_ms))
        elif isinstance(action, Note):
            if self._notes is not None:
                spawn(self, self._notes.take(action))
        elif isinstance(action, Rest):
            # Nothing over the wire: the board stays in explore mode and
            # looks around on its own until the next pan cycle.
            log.info("explore: rest (%s)", action.reason)
            self._explore_raw_frame = None

    async def _request_explore(self, reason: str) -> None:
        """The owner asked (CLI or voice): start a manual explore now.
        Raises ExploreRefused when the listen key or a disconnect stands in
        the way."""
        actions = self._explorer.request(
            time.monotonic(), reason,
            listening=bool(self._listen_sent),
            connected=self.ble.connected,
        )
        for action in actions:
            await self._run_explore_action(action)

    async def _dismiss_explore(self, reason: str) -> None:
        """End an explore now (a touch, a wake word, `explore stop`)."""
        self._clear_thought()
        for action in self._explorer.dismiss(reason):
            await self._run_explore_action(action)

    async def _stop_explore(self, reason: str) -> None:
        """Shutdown path: leave explore mode on the board if we put it there."""
        await self._dismiss_explore(reason)
        if self._notes is not None:
            self._notes.stop()

    def _show_thought(self, thought: Thought) -> None:
        """Put a thought eve just had on its own screen, if it earns it.

        The conversation owns the screen while one is open, and the listen key
        outranks anything eve has to say to itself; in either case the
        thought is skipped rather than queued, because by the time the screen
        frees up eve is looking somewhere else. Everything that gets
        past those is then judged on its own merits by thought_screen.py.
        """
        if not self._explorer.on_board or not self.ble.connected:
            return
        if self._listen_down:
            return
        if self._conversation is not None and not self._conversation.done():
            return
        now = time.monotonic()
        text = " ".join(thought.text.split())
        judged = dict(importance=thought.importance, novelty=thought.novelty,
                      cool=1.0 if thought.photographed else thought.cool)
        why = self._thought_screen.refusal(now, text, thought.tags, **judged)
        if why is not None:
            self._thought_screen.refused += 1
            log.info("explore: thought kept to itself (%s)", why)
            return
        self._thought_screen.record(now, text, thought.tags)          # judged just above; offer() would judge again
        if thought.photographed:
            text = f"{text} [photo]"
        self._thought_pager.begin_reply(now)
        VoiceHost._on_expression_text(self, "diary", text)
        self._thought_pager.update(now, text, True)
        self._flush_thought_pager()
        log.info("explore: thought on screen")

    def _flush_thought_pager(self) -> None:
        for event in self._thought_pager.poll(time.monotonic()):
            self._on_caption(event.to_wire())

    async def _thought_caption_loop(self) -> None:
        """Turn the pages of whatever thought is on screen, and take it down
        the moment eve stops exploring."""
        while not self._shutdown.is_set():
            try:
                await asyncio.wait_for(self._shutdown.wait(), timeout=0.1)
                return
            except asyncio.TimeoutError:
                pass
            try:
                if self._thought_pager.busy and not self._explorer.on_board:
                    self._clear_thought()
                else:
                    self._flush_thought_pager()
            except Exception:  # noqa: BLE001
                log.exception("thought captions: step failed")

    def _clear_thought(self) -> None:
        for event in self._thought_pager.reset(time.monotonic()):
            self._on_caption(event.to_wire())

    async def _send_emote(self, e: Emote) -> None:
        """The diary's appraisal of what the camera saw → the board's mood engine."""
        if self.ble.connected:
            await self.ble.send(build_emote_cmd(e))

    async def _take_snapshot(self) -> Optional[Frame]:
        """The diary wants a photo: ask the board for one full-size frame and
        wait for it. None when the board is away, busy with another snap, or
        silent (older firmware) — the caller then keeps the stream frame."""
        if not self.ble.connected or (self._snap_waiter is not None and not self._snap_waiter.done()):
            return None
        loop = asyncio.get_running_loop()
        self._snap_waiter = loop.create_future()
        try:
            await self.ble.send(build_snap_cmd())
            return await asyncio.wait_for(asyncio.shield(self._snap_waiter), timeout=self.SNAP_TIMEOUT_SECS)
        except asyncio.TimeoutError:
            log.info("diary: snap not answered in %.0f s (older firmware?) — keeping the stream frame",
                     self.SNAP_TIMEOUT_SECS)
            return None
        except ValueError as e:
            log.warning("diary: snap frame undecodable: %s", e)
            return None
        finally:
            self._snap_waiter = None

    async def _photo_for_owner(self, said: str) -> dict[str, Any]:
        """The voice's take_photo: one full-size frame from the board (or the
        newest streamed frame when it cannot snap), kept in the diary as a
        picture the owner asked for. The answer is what the picture shows.
        With no robot connected it is the Mac's own camera (_mac_photo)."""
        if not self.ble.connected:
            return await self._mac_photo(said)
        frame = await self._take_snapshot()
        if frame is None:
            raw = self._scene.newest_frame()
            if raw is not None:
                try:
                    frame = decode_frame(raw)
                except ValueError:
                    frame = None
        if frame is None or frame.fmt != "jpeg":
            return {"ok": False, "reason": "the camera gave no picture just now"}
        yaw, pitch = int(round(self._head.yaw)), int(round(self._head.pitch))
        if self._notes is not None:
            rec = await self._notes.keep(frame, said=said, yaw=yaw, pitch=pitch)
            if rec is None:
                return {"ok": False, "reason": "the picture could not be saved"}
            rel, caption = rec.photo, rec.caption
        else:
            # No diary model (no OPENROUTER_API_KEY for it): keep the file and a plain line.
            when = datetime.now()
            rel = photos.save(self._explore_cfg.notes_dir, when, 0, frame.data)
            if rel is None:
                return {"ok": False, "reason": "the picture could not be saved"}
            caption = said or "a picture you asked for"
            append_note(self._explore_cfg.notes_dir, when, yaw, pitch, f"A picture you asked for: {caption}",
                        extra=photos.photo_line(rel))
        self._note_activity()
        log.info("voice: photo on request -> %s", rel)
        return {"ok": True, "path": str(self._explore_cfg.notes_dir / rel), "caption": caption,
                "answer": f"Kept it: {caption}"}

    async def _mac_photo(self, said: str) -> dict[str, Any]:
        """take_photo without the robot (retired 2026-10-03): one still from the Mac's camera (mac_camera.py),
        kept on the same shelf as the robot's pictures. It is not written into the diary: the diary is the
        robot's notes, posed by its head. The caption is the owner's words; nothing looked at the picture."""
        shot = await mac_camera.snap()
        if not shot.get("ok"):
            return {"ok": False, "reason": str(shot.get("reason") or "the Mac's camera gave no picture just now")}
        rel = photos.save(self._explore_cfg.notes_dir, datetime.now(), 0, shot["jpeg"])
        if rel is None:
            return {"ok": False, "reason": "the picture could not be saved"}
        caption = said or "a picture from the Mac's camera"
        self._note_activity()
        log.info("voice: Mac camera photo on request -> %s", rel)
        return {"ok": True, "path": str(self._explore_cfg.notes_dir / rel), "caption": caption,
                "answer": f"Took it with the Mac's camera: {caption}"}
