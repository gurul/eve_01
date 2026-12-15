"""Screen live (screen_live.py, docs/screen-live.md): the picture of a running computer or browser task for the phone.
No test here reads the real screen: the task, the permission, the clock, the sleep and the capture are all injected.
The one test that runs the real encoder feeds it an image made of random bytes."""

from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from test_link_chat import FakeInlet, http, serve, store_at

from eve_bridge.apps import app_registry, pika_rtc, screen_live
from eve_bridge.apps.screen_live import ScreenLive
from eve_bridge.link import link_chat, live_video

STREAM = f"{link_chat.CONTROLS_PATH}/screen/stream"
PANEL = f"{link_chat.CONTROLS_PATH}/screen"
ON = {"EVE_SCREEN_LIVE": "1"}


class Time:
    """A clock that moves only when the hub sleeps: no test waits for real."""

    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t

    async def sleep(self, secs: float) -> None:
        self.t += secs
        await asyncio.sleep(0)


class Mac:
    """The task and the screen. ``view`` is what TelegramInlet.task_view would say; each grab is a new frame unless
    ``still`` is set; ``end_after`` ends the task after that many grabs."""

    def __init__(self, view: str = "desktop", *, still: Optional[bytes] = None, allowed: bool = True,
                 end_after: int = 0) -> None:
        self.view, self.still, self.allowed, self.end_after = view, still, allowed, end_after
        self.grabs: list[str] = []
        self.asked = 0

    def running(self) -> str:
        return self.view

    def permission(self) -> bool:
        self.asked += 1
        return self.allowed

    def grab(self, view: str) -> tuple[bytes, str]:
        self.grabs.append(view)
        if self.end_after and len(self.grabs) >= self.end_after:
            self.view = ""
        jpeg = self.still if self.still is not None else b"\xff\xd8frame %d\xff\xd9" % len(self.grabs)
        return jpeg, "window" if view == "browser" else "display"


def hub(mac: Mac, clock: Optional[Time] = None, environ: Any = None) -> tuple[ScreenLive, Time]:
    clock = clock or Time()
    return ScreenLive(mac.running, ON if environ is None else environ, grab=mac.grab, allowed=mac.permission,
                      clock=clock, sleep=clock.sleep), clock


async def collect(frames: Any, n: int) -> list[bytes]:
    return [await anext(frames) for _ in range(n)]


# ---- the switch -----------------------------------------------------------------------------------------------------

def test_the_switch_is_on_by_default_and_four_words_turn_it_off() -> None:
    assert screen_live.enabled({}) and screen_live.enabled({"EVE_SCREEN_LIVE": "1"})
    for word in ("0", "off", "false", "no", " OFF "):
        assert not screen_live.enabled({"EVE_SCREEN_LIVE": word}), word
        assert screen_live.make({"EVE_SCREEN_LIVE": word}) is None
        assert not ScreenLive(environ={"EVE_SCREEN_LIVE": word}).available
    made = screen_live.make({})
    assert isinstance(made, ScreenLive) and made.available and made.view() == ""      # no task until the daemon says


def test_switched_off_both_routes_are_404_with_the_line(tmp_path: Path) -> None:
    async def go() -> None:
        server, port, token = await serve(tmp_path, FakeInlet(store_at(tmp_path)))
        mac = Mac("desktop")
        for target in (None, hub(mac, environ={"EVE_SCREEN_LIVE": "0"})[0]):
            server.screen = target
            for method, path, body in (("GET", STREAM, None), ("POST", PANEL, {"action": "status"})):
                status, _, raw = await http(port, method, path, body, token=token)
                assert status == 404, path
                assert json.loads(raw) == {"ok": False, "line": "Screen live is off on this Mac (EVE_SCREEN_LIVE)."}
        assert mac.grabs == [] and mac.asked == 0
        await server.close()

    asyncio.run(go())


def test_the_frame_rate_is_five_unless_the_switch_names_one_to_fifteen() -> None:
    assert screen_live.FPS == 5 and screen_live.fps({}) == 5
    assert screen_live.fps({"EVE_SCREEN_FPS": "1"}) == 1 and screen_live.fps({"EVE_SCREEN_FPS": " 15 "}) == 15
    for bad in ("0", "16", "-2", "fast", "2.5", ""):
        assert screen_live.fps({"EVE_SCREEN_FPS": bad}) == 5, bad


# ---- no task, no permission -----------------------------------------------------------------------------------------

def test_no_task_is_a_503_with_the_line_and_status_says_not_running(tmp_path: Path) -> None:
    async def go() -> None:
        server, port, token = await serve(tmp_path, FakeInlet(store_at(tmp_path)))
        mac = Mac("")
        server.screen, _ = hub(mac)
        status, _, raw = await http(port, "GET", STREAM, token=token)
        assert status == 503 and json.loads(raw) == {"ok": False, "line": "No task is running on the Mac."}
        status, _, raw = await http(port, "POST", PANEL, {"action": "status"}, token=token)
        assert status == 200 and json.loads(raw) == {"ok": True, "running": False, "view": "", "line": ""}
        status, _, raw = await http(port, "POST", PANEL, {}, token=token)                    # no action is status
        assert status == 200 and json.loads(raw)["running"] is False
        assert mac.grabs == [] and mac.asked == 0                 # nothing was read, and macOS was not even asked
        await server.screen.close()
        await server.close()

    asyncio.run(go())


def test_without_the_screen_recording_permission_the_line_says_where_to_allow_it(tmp_path: Path) -> None:
    async def go() -> None:
        server, port, token = await serve(tmp_path, FakeInlet(store_at(tmp_path)))
        mac = Mac("desktop", allowed=False)
        server.screen, _ = hub(mac)
        status, _, raw = await http(port, "GET", STREAM, token=token)
        line = json.loads(raw)["line"]
        assert status == 503 and line == screen_live.DENIED_LINE
        assert "System Settings, Privacy & Security, Screen Recording" in line and "eve's Python" in line
        assert mac.grabs == [] and mac.asked == 1
        # an open WebRTC channel is told, and macOS is not asked again for half a minute
        live, clock = server.screen, server.screen._clock
        assert live._live_wait() == screen_live.DENIED_LINE
        clock.t += screen_live.DENIED_RECHECK_SECS
        assert live._live_wait() == ""
        # status stays cheap and true: a task is running, whatever macOS allows
        assert await server.screen.panel({"action": "status"}) == {"ok": True, "running": True, "view": "desktop",
                                                                   "line": ""}
        await server.screen.close()
        await server.close()

    asyncio.run(go())


def test_a_capture_that_fails_ends_the_picture_with_a_line_and_no_detail() -> None:
    async def go() -> None:
        def broken(view: str) -> tuple[bytes, str]:
            raise RuntimeError("secret detail")

        clock = Time()
        live = ScreenLive(lambda: "desktop", ON, grab=broken, allowed=lambda: True, clock=clock, sleep=clock.sleep)
        with pytest.raises(LookupError) as e:
            await anext(live.frames())
        assert str(e.value) == screen_live.FAILED_LINE and "secret" not in str(e.value)

    asyncio.run(go())


# ---- frames ---------------------------------------------------------------------------------------------------------

def test_frames_flow_while_the_task_runs_and_end_after_the_linger() -> None:
    async def go() -> None:
        mac = Mac("desktop")
        live, clock = hub(mac)
        frames = live.frames()
        t0 = clock()
        first = await collect(frames, 5)
        assert len(set(first)) == 5 and mac.grabs == ["desktop"] * 5
        assert clock() - t0 == pytest.approx(4 * 0.2)                           # five frames a second
        mac.view = ""                                                           # the task ends
        ended_at, after = clock(), []
        with pytest.raises(LookupError) as e:
            while True:
                after.append(await anext(frames))
        assert str(e.value) == "The task has ended."
        assert after, "the last state is still shown during the linger"
        assert screen_live.END_LINGER_SECS <= clock() - ended_at <= screen_live.END_LINGER_SECS + 0.5
        assert set(mac.grabs) == {"desktop"}                                    # the linger keeps the task's source

    asyncio.run(go())


def test_a_new_task_during_the_linger_keeps_the_picture_and_takes_its_source() -> None:
    async def go() -> None:
        mac = Mac("desktop")
        live, clock = hub(mac)
        frames = live.frames()
        await collect(frames, 2)
        mac.view = ""
        await collect(frames, 5)                                                # one second into the linger
        mac.view = "browser"
        await collect(frames, 30)                                               # six more seconds: it never ended
        assert mac.grabs[-1] == "browser"

    asyncio.run(go())


def test_an_unchanged_screen_is_not_sent_again_but_a_frame_still_comes_every_two_seconds() -> None:
    async def go() -> None:
        mac = Mac("desktop", still=b"\xff\xd8same\xff\xd9")
        live, clock = hub(mac)
        frames = live.frames()
        times = []
        for _ in range(4):
            assert await anext(frames) == mac.still
            times.append(clock())
        gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
        assert all(1.9 <= g <= screen_live.KEEPALIVE_SECS + 0.21 for g in gaps), gaps      # under the viewer's 4 s
        assert len(mac.grabs) >= 30                                             # it looked 5 times a second
        mac.still = b"\xff\xd8changed\xff\xd9"
        before = clock()
        assert await anext(frames) == mac.still and clock() - before <= 0.21    # a change goes out at once

    asyncio.run(go())


def test_the_stream_through_the_tunnel_carries_frames_then_ends_with_the_task(tmp_path: Path) -> None:
    async def go() -> None:
        server, port, token = await serve(tmp_path, FakeInlet(store_at(tmp_path)))
        mac = Mac("browser", end_after=4)
        server.screen, _ = hub(mac)
        status, headers, raw = await http(port, "GET", STREAM, token=token)     # dechunked: it ended with the 0 chunk
        assert status == 200 and headers["content-type"].startswith("multipart/x-mixed-replace")
        assert raw.count(b"--frame\r\nContent-Type: image/jpeg") >= 1 and b"X-Stamp: " in raw
        assert b"\xff\xd8frame " in raw and set(mac.grabs) == {"browser"}
        assert server.screen._capture.viewers == 0 and not server.screen._capture.running
        assert await server.screen.panel({"action": "status"}) == {"ok": True, "running": False, "view": "",
                                                                   "line": ""}
        await server.screen.close()
        await server.close()

    asyncio.run(go())


# ---- the source -----------------------------------------------------------------------------------------------------

def window(owner: str, number: int, width: float, height: float, layer: int = 0) -> dict[str, Any]:
    return {"kCGWindowOwnerName": owner, "kCGWindowNumber": number, "kCGWindowLayer": layer,
            "kCGWindowBounds": {"X": 0, "Y": 0, "Width": width, "Height": height}}


WINDOWS = [window("Notes", 1, 2000, 1200), window("Polar", 2, 900, 700), window("Polar", 3, 1400, 900),
           window("Polar", 4, 3000, 40, layer=25), window("Polar", 5, 150, 100), {"kCGWindowOwnerName": "Polar"}]


def test_the_browsers_largest_ordinary_window_is_picked() -> None:
    assert screen_live.pick_window(WINDOWS, "Polar") == 3
    assert screen_live.pick_window(WINDOWS, "Notes") == 1
    assert screen_live.pick_window(WINDOWS, "Safari") is None and screen_live.pick_window([], "Polar") is None
    assert screen_live.pick_window([window("Polar", 4, 3000, 40, layer=25), window("Polar", 5, 150, 100)],
                                   "Polar") is None                             # a menu-bar item, a tiny helper
    assert screen_live.browser_owner({}) == "Polar"
    assert screen_live.browser_owner({"EVE_POLAR_APP": "/Applications/Polar Beta.app"}) == "Polar Beta"


def test_a_browser_task_shows_the_window_and_falls_back_to_the_display() -> None:
    asked: list[Any] = []

    def source(windows: list[dict[str, Any]], image: Any = "window-image") -> dict[str, Any]:
        def window_image(number: int) -> Any:
            asked.append(("window", number))
            return image

        def display_image() -> Any:
            asked.append(("display",))
            return "display-image"

        def list_windows() -> list[dict[str, Any]]:
            asked.append(("list",))
            return windows

        return {"windows": list_windows, "window_image": window_image, "display_image": display_image,
                "encode": lambda img: str(img).encode()}

    assert screen_live.grab("browser", owner="Polar", **source(WINDOWS)) == (b"window-image", "window")
    assert asked == [("list",), ("window", 3)]
    asked.clear()
    assert screen_live.grab("browser", owner="Polar", **source([window("Notes", 1, 2000, 1200)])) \
        == (b"display-image", "display")                                        # no browser window on screen
    assert asked == [("list",), ("display",)]
    asked.clear()
    assert screen_live.grab("browser", owner="Polar", **source(WINDOWS, image=None)) == (b"display-image", "display")
    assert asked == [("list",), ("window", 3), ("display",)]                    # the window could not be read
    asked.clear()
    assert screen_live.grab("desktop", owner="Polar", **source(WINDOWS)) == (b"display-image", "display")
    assert asked == [("display",)]                                              # a desktop task never lists windows


# ---- the size -------------------------------------------------------------------------------------------------------

def test_the_fitting_loop_lowers_the_quality_then_the_size_until_the_frame_fits() -> None:
    tried: list[tuple[int, float]] = []

    def encode(edge: int, quality: float) -> bytes:
        tried.append((edge, quality))
        return b"x" * int(edge * 200 * quality)                                 # 960 px at 0.6: 115,200 bytes

    out = screen_live.fit(encode)
    assert len(out) <= pika_rtc.MAX_JPEG
    assert tried == [(960, 0.6), (960, 0.45), (960, 0.3)] and len(out) == 57600
    tried.clear()
    out = screen_live.fit(lambda edge, q: encode(edge, q) * 2)                  # twice as heavy: it has to shrink
    assert len(out) <= pika_rtc.MAX_JPEG and tried[:4] == [(960, 0.6), (960, 0.45), (960, 0.3), (720, 0.6)]
    assert tried[-1][0] < 960
    assert len(screen_live.fit(lambda edge, q: b"small")) == 5                  # a frame that fits is not touched
    with pytest.raises(ValueError):
        screen_live.fit(lambda edge, q: b"x" * (pika_rtc.MAX_JPEG + 1))         # never: the caller ends the picture
    assert screen_live.LONG_EDGE == 960 and pika_rtc.MAX_JPEG < 65536


def test_the_real_encoder_keeps_a_frame_of_noise_under_one_webrtc_message() -> None:
    quartz = pytest.importorskip("Quartz")
    image_mod = pytest.importorskip("PIL.Image")
    width, height = 2560, 1600                                                  # noise: the worst case for a JPEG
    provider = quartz.CGDataProviderCreateWithData(None, os.urandom(width * height * 4), width * height * 4, None)
    noise = quartz.CGImageCreate(width, height, 8, 32, width * 4, quartz.CGColorSpaceCreateDeviceRGB(),
                                 quartz.kCGImageAlphaNoneSkipLast, provider, None, False,
                                 quartz.kCGRenderingIntentDefault)
    assert noise is not None
    jpeg = screen_live.cg_encode(noise)
    assert jpeg[:2] == b"\xff\xd8" and len(jpeg) <= pika_rtc.MAX_JPEG
    assert max(image_mod.open(io.BytesIO(jpeg)).size) <= screen_live.LONG_EDGE
    # the same through grab, as a frame is made: the display source, encoded by the real encoder
    out, source = screen_live.grab("desktop", display_image=lambda: noise)
    assert source == "display" and len(out) <= pika_rtc.MAX_JPEG
    # a small flat picture is not scaled up, and fits at the first try
    ctx = quartz.CGBitmapContextCreate(None, 400, 300, 8, 0, quartz.CGColorSpaceCreateDeviceRGB(),
                                       quartz.kCGImageAlphaNoneSkipLast)
    flat = screen_live.cg_encode(quartz.CGBitmapContextCreateImage(ctx))
    assert image_mod.open(io.BytesIO(flat)).size == (400, 300) and len(flat) < 8000


# ---- WebRTC ---------------------------------------------------------------------------------------------------------

class Channel:
    label = "video"
    readyState = "open"
    bufferedAmount = 0

    def __init__(self) -> None:
        self.sent: list[Any] = []

    def send(self, message: Any) -> None:
        self.sent.append(message)


def test_an_open_webrtc_channel_waits_between_tasks_and_shows_the_next_one() -> None:
    async def go() -> None:
        mac = Mac("")
        live, _ = hub(mac)
        live.LIVE_RETRY_SECS = 0.01
        channel, pc = Channel(), object()
        live._peers[pc] = None
        sender = asyncio.ensure_future(live._send(pc, channel))
        await asyncio.sleep(0.08)
        assert channel.sent == ["No task is running on the Mac."]              # said once, not every retry
        assert mac.grabs == [] and mac.asked == 0 and not live._capture.running
        mac.end_after = 3
        mac.view = "desktop"                                                    # a task starts, runs, and ends
        for _ in range(200):
            if channel.sent[-1] == "No task is running on the Mac." and len(channel.sent) > 2:
                break
            await asyncio.sleep(0.01)
        frames = [m for m in channel.sent if isinstance(m, bytes)]
        assert frames and all(pika_rtc.parse_message(m)[1].startswith(b"\xff\xd8frame ") for m in frames)
        assert [m for m in channel.sent if isinstance(m, str)] == [
            "No task is running on the Mac.", "The task has ended.", "No task is running on the Mac."]
        channel.readyState = "closed"
        await asyncio.wait_for(sender, 2)
        await live.close()

    asyncio.run(go())


def test_the_rtc_action_keeps_the_cameras_contract() -> None:
    async def go() -> None:
        live, _ = hub(Mac("desktop"))
        for sdp in (None, "", 7, "x" * (pika_rtc.MAX_SDP_CHARS + 1)):
            assert await live.panel({"action": "rtc", "sdp": sdp}) == {"ok": False, "rtc": False, "line": ""}
        assert await live.panel({"action": "close"}) == {"ok": True, "line": ""}
        assert await live.panel({"action": "drive"}) == {"ok": False, "line": "That isn't something screen live does."}
        assert isinstance(live, live_video.LiveVideo) and live.LIVE_NAME == "screen live"
        await live.close()

    asyncio.run(go())


# ---- the routes and the registry ------------------------------------------------------------------------------------

def test_both_routes_need_the_link_token_and_refuse_any_origin(tmp_path: Path) -> None:
    async def go() -> None:
        server, port, token = await serve(tmp_path, FakeInlet(store_at(tmp_path)))
        mac = Mac("desktop", end_after=2)
        server.screen, _ = hub(mac)
        doors = (("GET", STREAM, None), ("POST", PANEL, {"action": "status"}),
                 ("POST", PANEL, {"action": "rtc", "sdp": "v=0"}))
        for method, path, body in doors:
            assert (await http(port, method, path, body))[0] == 401, path
            assert (await http(port, method, path, body, token=token[:-1]))[0] == 401, path
            assert (await http(port, method, path, body, token=token, origin="https://evil.example"))[0] == 403, path
            assert (await http(port, method, path, body, token=token, origin="null"))[0] == 403, path
        assert mac.grabs == [] and mac.asked == 0                               # nothing was read for any of them
        status, _, raw = await http(port, "POST", PANEL, {"action": "status"}, token=token)   # positive controls
        assert status == 200 and json.loads(raw) == {"ok": True, "running": True, "view": "desktop", "line": ""}
        status, _, raw = await http(port, "GET", STREAM, token=token)
        assert status == 200 and b"--frame" in raw and mac.grabs
        await server.screen.close()
        await server.close()

    asyncio.run(go())


def test_the_slot_has_routes_but_no_row_in_the_phones_apps_list(tmp_path: Path) -> None:
    app = app_registry.get("screen")
    assert app is not None and app.hidden and app.stream and app.controls and not app.tools
    assert app.switch == "EVE_SCREEN_LIVE" and app.default_on and app_registry.check(app) == []
    assert "screen" not in [a.slot for a in app_registry.for_phone()]
    assert [a.slot for a in app_registry.APPS if a.hidden] == ["screen"]        # every other app is listed as before
    assert link_chat.STREAM_PATHS[STREAM] == "screen" and "screen" in link_chat.CONTROLS

    async def go() -> None:
        server, port, token = await serve(tmp_path, FakeInlet(store_at(tmp_path)))
        server.screen, _ = hub(Mac("desktop"))
        status, _, raw = await http(port, "GET", link_chat.CONTROLS_PATH, token=token)
        listing = json.loads(raw)
        assert status == 200 and "screen" not in listing
        assert "screen" not in [row["id"] for row in listing["apps"]]
        await server.close()

    asyncio.run(go())


# ---- what the task is -----------------------------------------------------------------------------------------------

def test_the_chat_says_browser_for_polar_desktop_for_any_other_body_and_nothing_with_no_task() -> None:
    from eve_bridge.chat.telegram import TelegramInlet
    from eve_bridge.computer.app_reflex import ReflexFirstAgent

    def view(agent: Any, running: bool = True) -> str:
        return TelegramInlet.task_view(SimpleNamespace(task_running=running, _agent=agent))

    polar, codex = SimpleNamespace(provider="polar"), SimpleNamespace(provider="codex")
    assert view(polar, running=False) == "" and view(None, running=False) == ""
    assert view(polar) == "browser" and view(codex) == "desktop" and view(None) == "desktop"
    assert view(SimpleNamespace(provider="desk lane")) == "desktop"
    assert view(SimpleNamespace(provider="chrome-lane")) == "desktop"           # the owner's Chrome: the display
    reflex = ReflexFirstAgent(lambda: codex, lambda ev: None)                   # before a body is chosen
    assert view(reflex) == "desktop"
    reflex._inner = polar                                                       # Polar as the web body
    assert view(reflex) == "browser"
    reader = SimpleNamespace(provider="web-reader", _current=None)              # the web reader, reading
    reflex._inner = reader
    assert view(reflex) == "desktop"
    reader._current = polar                                                     # ... handed on to Polar
    assert view(reflex) == "browser"
    reader._current = codex
    assert view(reflex) == "desktop"


def test_the_daemon_gives_the_hub_the_chats_task_and_no_chat_is_no_task(monkeypatch: pytest.MonkeyPatch) -> None:
    from eve_bridge.daemon import Daemon

    monkeypatch.setenv("EVE_SCREEN_LIVE", "1")
    app = app_registry.get("screen")
    said = {"view": "browser"}
    daemon = SimpleNamespace(_telegram=SimpleNamespace(task_view=lambda: said["view"]))
    live = Daemon._app_hub(daemon, app)
    assert isinstance(live, ScreenLive) and daemon._screen is live and Daemon._app_hub(daemon, app) is live
    assert live.view() == "browser"
    said["view"] = ""
    assert live.view() == ""
    said["view"] = "something else"
    assert live.view() == ""                                                    # only the two views are a task
    daemon._telegram = None                                                     # the chat is not up
    assert live.view() == ""
    assert Daemon._task_view(SimpleNamespace()) == ""
    monkeypatch.setenv("EVE_SCREEN_LIVE", "0")
    assert Daemon._app_hub(SimpleNamespace(), app) is None
