"""A live picture's viewers, shared by every app that has one: the OBSBOT camera (obsbot_panel.py) and screen live
(screen_live.py).

``LiveVideo`` is a mixin. The class that uses it keeps ``self._capture`` (an obsbot_panel.Capture: one source for
every viewer, the newest frame only) and ``self._peers`` (``{}`` at the start), and names itself in ``LIVE_NAME``
(the word its log lines begin with). It gets:

* ``stream(writer)``: the picture as multipart JPEGs through the tunnel (pika.py's format), WebRTC's fallback;
  503 with the owner's line when the source cannot start.
* ``_rtc(sdp)``: the app's WebRTC offer answered (pika_rtc.py's wire: one data channel "video", a stamp and one JPEG
  per message, a text message for the owner's line). ``{"ok", "rtc", "sdp", "line"}``.
* ``_close_peers()``: every WebRTC viewer closed (the class's own ``close`` calls it).

Logs carry the way (tunnel or webrtc) and how many are watching, never a frame.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any, Optional

from ..apps import pika_rtc
from ..apps.pika import DEFAULT_STUN as STUN
from ..apps.pika import VIDEO_HEAD, _chunk, _json, stamp_ms, video_part

MAX_PEERS = 4                         # WebRTC viewers at once; past this the oldest is closed


class LiveVideo:
    """The viewers of one ``Capture``: the tunnel stream and the WebRTC peers."""

    LIVE_NAME = "live"                               # the log lines' first word
    LIVE_RETRY_SECS = pika_rtc.RETRY_SECS            # an open channel whose picture ended: look again after this
    _capture: Any
    _peers: dict[Any, Optional["asyncio.Task[None]"]]   # WebRTC peers -> their frame senders

    def _live_log(self) -> logging.Logger:
        return logging.getLogger(type(self).__module__)   # the app's own logger, as before the plumbing was shared

    def _live_wait(self) -> str:
        """A line when there is nothing to show right now and no source should start (an open WebRTC channel then
        gets the line once and waits); "" to start watching. A camera is always worth trying."""
        return ""

    async def stream(self, writer: asyncio.StreamWriter) -> None:
        """The picture to the app as multipart JPEGs (pika.py's format) through the tunnel: WebRTC's fallback. Any
        number of viewers share one capture."""
        name = self.LIVE_NAME
        watch = self._capture.watch()
        try:
            try:
                first = await anext(watch)
            except LookupError as e:
                await _json(writer, 503, {"ok": False, "line": str(e)})
                return
            writer.write(VIDEO_HEAD)
            await writer.drain()
            self._live_log().info("%s: picture on (tunnel; %d watching)", name, self._capture.viewers)
            await _chunk(writer, video_part(first))
            async for jpeg in watch:
                await _chunk(writer, video_part(jpeg))
        except LookupError:
            with contextlib.suppress(Exception):
                await _chunk(writer, b"")
        except (OSError, ConnectionError):
            pass                                        # the app hung up
        finally:
            await watch.aclose()
            self._live_log().info("%s: picture off (tunnel; %d watching)", name, self._capture.viewers)

    # -- the picture over WebRTC (pika_rtc.py's wire: one data channel "video", stamp + JPEG per message) --
    async def _rtc(self, sdp: Any) -> dict[str, Any]:
        if not isinstance(sdp, str) or not sdp or len(sdp) > pika_rtc.MAX_SDP_CHARS or not pika_rtc.available():
            return {"ok": False, "rtc": False, "line": ""}
        try:
            answer = await asyncio.wait_for(self._answer(sdp), 8.0)
        except Exception as e:                          # aiortc raises its own kinds; the tunnel still works
            self._live_log().info("%s: webrtc answer failed (%s)", self.LIVE_NAME, type(e).__name__)
            return {"ok": False, "rtc": False, "line": ""}
        return {"ok": True, "rtc": True, "sdp": answer, "line": ""}

    async def _answer(self, offer_sdp: str) -> str:
        from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription

        while len(self._peers) >= MAX_PEERS:            # the oldest goes: a phone that vanished without closing
            await self._close_peer(next(iter(self._peers)))
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[RTCIceServer(urls=STUN)]))
        self._peers[pc] = None

        @pc.on("datachannel")
        def _channel(channel: Any) -> None:
            if channel.label != "video" or pc not in self._peers:
                channel.close()
                return
            old = self._peers.get(pc)
            if old is not None:
                old.cancel()
            self._peers[pc] = asyncio.ensure_future(self._send(pc, channel))

        @pc.on("connectionstatechange")
        async def _state() -> None:
            if pc.connectionState in ("failed", "closed"):
                await self._close_peer(pc)

        try:
            await pc.setRemoteDescription(RTCSessionDescription(sdp=offer_sdp, type="offer"))
            await pc.setLocalDescription(await pc.createAnswer())     # gathers every candidate first
        except Exception:
            await self._close_peer(pc)
            raise
        return pc.localDescription.sdp

    async def _send(self, pc: Any, channel: Any) -> None:
        """The shared capture's frames into one peer's channel until it closes; a lost frame is skipped."""
        name = self.LIVE_NAME
        if channel.readyState != "open":
            opened = asyncio.Event()
            channel.on("open", opened.set)
            try:
                await asyncio.wait_for(opened.wait(), pika_rtc.OPEN_SECS)
            except asyncio.TimeoutError:
                return
        told = ""
        while channel.readyState == "open" and pc in self._peers:
            wait = self._live_wait()
            if wait:                                    # nothing to show: say so once, start nothing, look again
                if wait != told:
                    channel.send(wait)
                    told = wait
                await asyncio.sleep(self.LIVE_RETRY_SECS)
                continue
            told = ""
            watch = self._capture.watch()
            self._live_log().info("%s: picture on (webrtc; %d watching)", name, self._capture.viewers + 1)
            try:
                async for jpeg in watch:
                    if channel.readyState != "open":
                        break
                    if len(jpeg) > pika_rtc.MAX_JPEG or channel.bufferedAmount > pika_rtc.BUFFER_LIMIT:
                        continue
                    channel.send(pika_rtc.frame_message(stamp_ms(), jpeg))
            except LookupError as e:
                if channel.readyState == "open":
                    channel.send(str(e))
                    told = str(e)
            finally:
                await watch.aclose()
                self._live_log().info("%s: picture off (webrtc; %d watching)", name, self._capture.viewers)
            if channel.readyState == "open":
                await asyncio.sleep(self.LIVE_RETRY_SECS)

    async def _close_peer(self, pc: Any) -> None:
        if pc not in self._peers:
            return
        task = self._peers.pop(pc)
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
        with contextlib.suppress(Exception):
            await pc.close()

    async def _close_peers(self) -> None:
        for pc in list(self._peers):
            await self._close_peer(pc)
