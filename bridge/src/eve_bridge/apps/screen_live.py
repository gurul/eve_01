"""Screen live: while eve runs a computer task or a browser task on the Mac, the phone shows a live picture of what
the task is doing (docs/screen-live.md; owner, 2026-12-10: "for browser use sessions or computer use sessions can we
show live preview streamed in instead of the screenshot thing").

Frames exist only while a task runs. With no task the stream answers with one line and nothing is captured; when the
task ends the picture stays for END_LINGER_SECS, so its last state is seen, and then ends.

Two sources. A browser task (Polar's agent, polar_lane.py) shows Polar's own window, also when it is behind other
windows (Polar is started in the background). Any other task (Codex's computer use, the desk lane) shows the main
display. A browser task with no Polar window on screen shows the main display too.

Each frame is captured and encoded on a worker thread: Quartz reads the window or the display, the picture is scaled
so its long edge is at most LONG_EDGE px, and ImageIO writes a JPEG that fits one WebRTC message (pika_rtc.MAX_JPEG):
the quality steps down, then the size, until it fits. The target is FPS frames a second (``EVE_SCREEN_FPS``, 1 to
15). A frame equal to the last one is not sent again, except one every KEEPALIVE_SECS so a viewer does not time out.

The viewers are the OBSBOT camera's (live_video.LiveVideo around an obsbot_panel.Capture): WebRTC first
(``POST /api/link/controls/screen`` with ``{"action": "rtc", "sdp"}``), and ``GET /api/link/controls/screen/stream``
through the tunnel as the fallback. The picture goes to the paired phone only, is never stored and never logged.

On by default; ``EVE_SCREEN_LIVE=0`` turns it off. The daemon's Python needs the Screen Recording permission.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Iterable, Mapping, Optional

from ..apps.obsbot_panel import Capture
from ..link.live_video import LiveVideo
from . import pika_rtc

log = logging.getLogger(__name__)

SWITCH = "EVE_SCREEN_LIVE"
FPS_ENV = "EVE_SCREEN_FPS"
FPS = 5                               # frames a second, at most
FPS_RANGE = (1, 15)
LONG_EDGE = 960                       # px: a frame's long edge, at most
MIN_EDGE = 240                        # the fitting loop never goes below this
QUALITIES = (0.6, 0.45, 0.3)          # JPEG quality, tried in this order at each size
SHRINK = 0.75                         # every quality was too big: the long edge times this
KEEPALIVE_SECS = 2.0                  # an unchanged screen still sends a frame this often (a viewer waits 4 s)
END_LINGER_SECS = 3.0                 # the task ended: the picture stays this long
DENIED_RECHECK_SECS = 30.0            # macOS said no: an open WebRTC channel asks again after this
MIN_WINDOW = (200, 150)               # a smaller window is a helper, not the browser

VIEWS = ("browser", "desktop")
NO_TASK_LINE = "No task is running on the Mac."
ENDED_LINE = "The task has ended."
DENIED_LINE = ("The Mac didn't let eve see the screen. Allow eve's Python in System Settings, Privacy & Security, "
               "Screen Recording.")
FAILED_LINE = "The Mac's screen couldn't be read just now."


def enabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    """EVE_SCREEN_LIVE: on unless 0, off, false or no."""
    env = os.environ if environ is None else environ
    return str(env.get(SWITCH, "1")).strip().lower() not in ("0", "off", "false", "no")


def fps(environ: Optional[Mapping[str, str]] = None) -> int:
    """EVE_SCREEN_FPS when it is a whole number from 1 to 15, else FPS."""
    env = os.environ if environ is None else environ
    try:
        n = int(str(env.get(FPS_ENV, "")).strip())
    except ValueError:
        return FPS
    return n if FPS_RANGE[0] <= n <= FPS_RANGE[1] else FPS


def browser_owner(environ: Optional[Mapping[str, str]] = None) -> str:
    """The name the window server gives the browser's windows: Polar's app name (polar_lane's EVE_POLAR_APP)."""
    from ..computer import polar_lane

    return Path(polar_lane.configured(environ).app).stem


# ---- one frame: pick the source, read it, make it fit ---------------------------------------------------------------

def pick_window(windows: Iterable[Mapping[str, Any]], owner: str) -> Optional[int]:
    """The window number of ``owner``'s largest ordinary window (layer 0) in the window server's on-screen list, or
    None. A window behind others is in that list; a minimized one is not."""
    best, best_area = None, 0.0
    for w in windows:
        try:
            if str(w.get("kCGWindowOwnerName") or "") != owner or int(w.get("kCGWindowLayer", 1)) != 0:
                continue
            bounds = w.get("kCGWindowBounds") or {}
            width, height = float(bounds.get("Width", 0)), float(bounds.get("Height", 0))
            number = int(w["kCGWindowNumber"])
        except (KeyError, TypeError, ValueError):
            continue
        if width < MIN_WINDOW[0] or height < MIN_WINDOW[1]:
            continue
        if width * height > best_area:
            best, best_area = number, width * height
    return best


def fit(encode: Callable[[int, float], bytes], edge: int = LONG_EDGE, limit: int = pika_rtc.MAX_JPEG) -> bytes:
    """``encode(long_edge, quality)`` until its JPEG is at most ``limit`` bytes: each quality in QUALITIES at this
    size, then a smaller size. Raises ValueError when MIN_EDGE at the lowest quality is still too big."""
    while True:
        for quality in QUALITIES:
            jpeg = encode(edge, quality)
            if len(jpeg) <= limit:
                return jpeg
        if edge <= MIN_EDGE:
            raise ValueError("the frame does not fit")
        edge = max(MIN_EDGE, int(edge * SHRINK))


def cg_allowed() -> bool:
    """Whether macOS lets this Python read the screen (Screen Recording). Asks nothing and shows no dialog."""
    try:
        import Quartz

        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:  # noqa: BLE001 — not a Mac, or no Quartz: no screen to read
        return False


def cg_windows() -> list[Mapping[str, Any]]:
    import Quartz

    return list(Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
        Quartz.kCGNullWindowID) or [])


def cg_window_image(number: int) -> Any:
    """One window's own picture at one pixel a point, whatever is in front of it; None when it cannot be read."""
    import Quartz

    image = Quartz.CGWindowListCreateImage(
        Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, number,
        Quartz.kCGWindowImageBoundsIgnoreFraming | Quartz.kCGWindowImageNominalResolution)
    if image is None or Quartz.CGImageGetWidth(image) < 2 or Quartz.CGImageGetHeight(image) < 2:
        return None
    return image


def cg_display_image() -> Any:
    """The main display at one pixel a point (a quarter of a Retina display's pixels: less to read and to scale)."""
    import Quartz

    image = Quartz.CGWindowListCreateImage(
        Quartz.CGDisplayBounds(Quartz.CGMainDisplayID()), Quartz.kCGWindowListOptionOnScreenOnly,
        Quartz.kCGNullWindowID, Quartz.kCGWindowImageNominalResolution)
    if image is None:
        raise RuntimeError("the display could not be read")
    return image


def cg_encode(image: Any, edge: int = LONG_EDGE, limit: int = pika_rtc.MAX_JPEG) -> bytes:
    """A CGImage as a JPEG of at most ``limit`` bytes, its long edge at most ``edge`` px (fit)."""
    import Quartz

    width, height = int(Quartz.CGImageGetWidth(image)), int(Quartz.CGImageGetHeight(image))
    scaled: dict[int, Any] = {}

    def at(long_edge: int, quality: float) -> bytes:
        if long_edge not in scaled:
            ratio = min(1.0, long_edge / max(width, height, 1))
            w, h = max(1, round(width * ratio)), max(1, round(height * ratio))
            ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, 0, Quartz.CGColorSpaceCreateDeviceRGB(),
                                               Quartz.kCGImageAlphaNoneSkipLast)
            Quartz.CGContextSetInterpolationQuality(ctx, Quartz.kCGInterpolationMedium)
            Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), image)
            scaled[long_edge] = Quartz.CGBitmapContextCreateImage(ctx)
        data = Quartz.CFDataCreateMutable(None, 0)
        dest = Quartz.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
        Quartz.CGImageDestinationAddImage(dest, scaled[long_edge],
                                          {Quartz.kCGImageDestinationLossyCompressionQuality: quality})
        if not Quartz.CGImageDestinationFinalize(dest):
            raise RuntimeError("the JPEG could not be written")
        return bytes(data)

    return fit(at, edge, limit)


def grab(view: str, *, owner: str = "", windows: Callable[[], Iterable[Mapping[str, Any]]] = cg_windows,
         window_image: Callable[[int], Any] = cg_window_image, display_image: Callable[[], Any] = cg_display_image,
         encode: Callable[[Any], bytes] = cg_encode) -> tuple[bytes, str]:
    """One frame as a JPEG, and where it came from: "window" (the browser's own window, for the browser view) or
    "display" (the main display: the desktop view, and the browser view when no browser window is on screen).
    Blocking: call it from a worker thread."""
    if view == "browser" and owner:
        number = pick_window(windows(), owner)
        image = window_image(number) if number is not None else None
        if image is not None:
            return encode(image), "window"
    return encode(display_image()), "display"


def _cg_grab(view: str, owner: str) -> tuple[bytes, str]:
    import objc

    with objc.autorelease_pool():                       # a worker thread has no pool of its own
        return grab(view, owner=owner)


# ---- the hub --------------------------------------------------------------------------------------------------------

class ScreenLive(LiveVideo):
    """``panel(body)`` and ``stream(writer)`` for the ``screen`` slot (app_registry.py). ``running`` says what to
    show right now: "" when no task runs, "browser" for a browser task, "desktop" for any other. The daemon sets it
    (TelegramInlet.task_view); everything that touches the Mac can be replaced for a test."""

    LIVE_NAME = "screen live"
    LIVE_RETRY_SECS = 1.0                               # an open channel between tasks: a new task shows this soon

    def __init__(self, running: Callable[[], str] = lambda: "", environ: Optional[Mapping[str, str]] = None, *,
                 grab: Optional[Callable[[str], tuple[bytes, str]]] = None,
                 allowed: Callable[[], bool] = cg_allowed, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self.running = running
        self._environ = environ
        self._grab = grab
        self._allowed = allowed
        self._clock = clock
        self._sleep = sleep
        self._owner: Optional[str] = None
        self._denied_until: Optional[float] = None
        self._capture = Capture(self.frames, FAILED_LINE)
        self._peers: dict[Any, Optional[asyncio.Task[None]]] = {}

    @property
    def available(self) -> bool:
        return enabled(self._environ)

    def view(self) -> str:
        """What a viewer would see now: "browser", "desktop", or "" when no task runs. Reads no screen."""
        try:
            view = self.running()
        except Exception as e:  # noqa: BLE001 — the chat is not up yet, or went away: no task
            log.info("screen live: could not read the task (%s)", type(e).__name__)
            return ""
        return view if view in VIEWS else ""

    def _one(self, view: str) -> tuple[bytes, str]:
        if self._grab is not None:
            return self._grab(view)
        if self._owner is None:
            self._owner = browser_owner(self._environ)
        return _cg_grab(view, self._owner)

    async def frames(self) -> AsyncIterator[bytes]:
        """The task's picture as JPEGs, each at most pika_rtc.MAX_JPEG bytes, while a task runs and for
        END_LINGER_SECS after. Raises LookupError with the owner's line when there is no task, when macOS refuses
        the screen, when the screen cannot be read, and when the task has ended."""
        view = self.view()
        if not view:
            raise LookupError(NO_TASK_LINE)
        if not await asyncio.to_thread(self._allowed):
            log.info("screen live: no Screen Recording permission")
            self._denied_until = self._clock() + DENIED_RECHECK_SECS
            raise LookupError(DENIED_LINE)
        every = 1.0 / fps(self._environ)
        last: Optional[bytes] = None
        sent_at = 0.0
        ended_at: Optional[float] = None
        shown = ""
        while True:
            start = self._clock()
            now = self.view()
            if now:
                view, ended_at = now, None
            elif ended_at is None:
                ended_at = start
            elif start - ended_at >= END_LINGER_SECS:
                raise LookupError(ENDED_LINE)
            try:
                jpeg, source = await asyncio.to_thread(self._one, view)
            except Exception as e:  # noqa: BLE001 — the type only; a frame is never logged
                log.info("screen live: a frame failed (%s)", type(e).__name__)
                raise LookupError(FAILED_LINE) from None
            if source != shown:
                shown = source
                log.info("screen live: showing the %s (a %s task)", source, view)
            if jpeg != last or start - sent_at >= KEEPALIVE_SECS:
                last, sent_at = jpeg, start
                yield jpeg
            await self._sleep(max(0.0, every - (self._clock() - start)))

    def _live_wait(self) -> str:
        """Between tasks an open WebRTC channel starts no capture: it is told once, and looks again. The same after
        macOS refused the screen, for DENIED_RECHECK_SECS, so a task without the permission is not asked (and
        logged) every second."""
        if self._capture.running:
            return ""
        if self._denied_until is not None and self._clock() < self._denied_until:
            return DENIED_LINE
        return "" if self.view() else NO_TASK_LINE

    async def panel(self, body: dict[str, Any]) -> dict[str, Any]:
        action = str(body.get("action") or "status")
        if action == "status":                          # cheap: no capture
            view = self.view()
            return {"ok": True, "running": bool(view), "view": view, "line": ""}
        if action == "rtc":
            return await self._rtc(body.get("sdp"))
        if action == "close":                           # the picture ends with each viewer's own connection
            return {"ok": True, "line": ""}
        return {"ok": False, "line": "That isn't something screen live does."}

    async def close(self) -> None:
        await self._close_peers()
        await self._capture.stop()


def make(environ: Optional[Mapping[str, str]] = None) -> Optional[ScreenLive]:
    """The hub, or None when EVE_SCREEN_LIVE is off. Making it reads no screen; the daemon sets its ``running``."""
    if not enabled(environ):
        log.info("screen live: off (%s)", SWITCH)
        return None
    return ScreenLive(environ=environ)
