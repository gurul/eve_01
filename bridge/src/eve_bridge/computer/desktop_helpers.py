"""The desk lane's senses and effectors on the real desktop (desk_lane.py, in front of Codex).

`Helpers` holds the backends and runs one request: `lane_first` (lane_router.route, keyword-decided clicks) or
`decisions_first` (the opt-in visual loop, decision_lane.py). `_LaneAdapter` is fast_lane's senses and effectors
protocol over it.

Perception is local, so it costs 0.04–0.31 s instead of a model turn (measured 2026-09-06 on a 3024x1964 display):

- `cg_capture`: CGDisplayCreateImage of the main display, 0.037 s, BGRA →
  a Pillow RGB image pixel-identical to pyautogui.screenshot() (0.114 s).
- `vision_ocr`: VNRecognizeTextRequest on that CGImage, accurate 0.31 s /
  fast 0.042 s (fast merges neighbouring words). Boxes are normalized with a
  bottom-left origin.
- `ax_frontmost`: NSWorkspace frontmost app + the AX focused-window title.

pyobjc is imported lazily inside the backend functions so the tests run anywhere.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)

# Roles an AX hit-test may climb to before clicking (handyman's snap: coordinates
# only need to land INSIDE the control; the control absorbs the model's error).
AX_PRESSABLE_ROLES = frozenset({"AXButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXMenuItem",
                                "AXMenuBarItem", "AXPopUpButton", "AXTab", "AXTextField", "AXTextArea",
                                "AXComboBox", "AXCell", "AXRow", "AXImage", "AXStaticText", "AXDisclosureTriangle",
                                "AXIncrementor", "AXSlider", "AXSearchField"})
AX_MAX_HOPS = 6
MAX_WAIT_SECS = 30.0          # a settle is clamped here
# Change detection on a 1/4-scale grey thumbnail (one thumb pixel = 2x2 points on Retina).
# Measured 2026-09-10 on a 3024x1964 frame: a 14x14-point checkbox toggle is ~63 changed
# thumb pixels here, and was 0.00022 of the old 1/8-scale image — under the 0.003 fraction
# the detector used to need, so it reported "unchanged". A pixel-count floor replaces the
# fraction: a text caret stays under it, a checkbox clears it.
THUMB_DIVISOR = 4
CHANGE_PIXEL_DELTA = 24       # a thumb pixel counts as changed above this grey-level difference
CHANGE_MIN_PIXELS = 24        # noise floor in thumb pixels: a caret is ~8-16, a checkbox ~50-60
MENU_BAR_POINTS = 40          # the menu-bar clock ticks every minute; that strip never counts
EMPTY_FRONT = {"app": "", "bundle": "", "title": "", "pid": 0}


@dataclass
class Frame:
    """One physical-pixel capture of the screen (2x on Retina)."""

    cg: Any                    # CGImageRef, or None in tests
    width: int
    height: int
    _pil: Any = None
    _thumb: Any = None

    @classmethod
    def from_pil(cls, img: Any) -> "Frame":
        return cls(None, int(img.width), int(img.height), img)

    def pil(self) -> Any:
        """The frame as a Pillow RGB image (cached)."""
        if self._pil is None:
            import Quartz
            from PIL import Image

            data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(self.cg))
            bpr = Quartz.CGImageGetBytesPerRow(self.cg)
            self._pil = Image.frombuffer("RGBA", (self.width, self.height), bytes(data), "raw", "BGRA", bpr, 1)
            self._pil = self._pil.convert("RGB")
        return self._pil

    def thumb(self) -> Any:
        """1/4-scale grayscale, for change detection (~5 ms on a 3024x1964 frame)."""
        if self._thumb is None:
            w, h = max(1, self.width // THUMB_DIVISOR), max(1, self.height // THUMB_DIVISOR)
            self._thumb = self.pil().convert("L").resize((w, h))
        return self._thumb


def change_box(a_thumb: Any, b_thumb: Any, skip_top: int = 0,
               min_pixels: int = CHANGE_MIN_PIXELS) -> Optional[tuple[int, int, int, int]]:
    """Where two thumbnails differ: the bounding box (x, y, w, h) in thumb pixels, or None
    when fewer than `min_pixels` changed. Rows above `skip_top` never count. Thumbnails of
    different sizes differ everywhere."""
    from PIL import ImageChops

    if a_thumb.size != b_thumb.size:
        return (0, 0, int(b_thumb.width), int(b_thumb.height))
    diff = ImageChops.difference(a_thumb, b_thumb).point(lambda v: 255 if v > CHANGE_PIXEL_DELTA else 0)
    if skip_top > 0:
        diff.paste(0, (0, 0, diff.width, min(int(skip_top), diff.height)))
    if diff.histogram()[255] < min_pixels:
        return None
    x0, y0, x1, y1 = diff.getbbox()
    return (x0, y0, x1 - x0, y1 - y0)


def app_name_for_pid(pid: int) -> str:
    """The app that owns a process, "" when unknown. AppKit first (0.3 ms), then libproc (0.02 ms)."""
    try:
        from AppKit import NSRunningApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(int(pid))
        if app is not None and app.localizedName():
            return str(app.localizedName())
    except Exception:  # noqa: BLE001
        pass
    try:
        import ctypes
        import ctypes.util

        lib = ctypes.CDLL(ctypes.util.find_library("proc"))
        buf = ctypes.create_string_buffer(256)
        if lib.proc_name(int(pid), buf, 256) > 0:
            return buf.value.decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    return ""


def _what(el: dict[str, Any]) -> str:
    """"AXButton 'Play' in Spotify" — the role, the title when there is one, and the owning app."""
    role, title, app = el.get("role") or "element", el.get("title") or "", el.get("app") or ""
    text = f"{role} {title!r}" if title else role
    return f"{text} in {app}" if app else text


# ---- real backends (macOS only) ------------------------------------------------------


def cg_capture() -> Frame:
    """The main display as a CGImage (physical pixels)."""
    import Quartz

    cg = Quartz.CGDisplayCreateImage(Quartz.CGMainDisplayID())
    if cg is None:
        raise RuntimeError("screen capture failed — Screen Recording is not granted to this python")
    return Frame(cg, int(Quartz.CGImageGetWidth(cg)), int(Quartz.CGImageGetHeight(cg)))


def vision_ocr(frame: Frame, level: str = "accurate") -> list[dict[str, Any]]:
    """Vision text recognition. Boxes are normalized, bottom-left origin: bx, by, bw, bh."""
    import Vision

    if frame.cg is None:
        raise RuntimeError("vision_ocr needs a CGImage frame")
    req = Vision.VNRecognizeTextRequest.alloc().init()
    fast = level == "fast"
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelFast if fast
                             else Vision.VNRequestTextRecognitionLevelAccurate)
    req.setUsesLanguageCorrection_(False)
    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(frame.cg, None)
    ok, err = handler.performRequests_error_([req], None)
    if not ok:
        raise RuntimeError(f"Vision OCR failed: {err}")
    out: list[dict[str, Any]] = []
    for obs in req.results() or []:
        cands = obs.topCandidates_(1)
        if not cands:
            continue
        box = obs.boundingBox()
        out.append({"text": str(cands[0].string()), "bx": float(box.origin.x), "by": float(box.origin.y),
                    "bw": float(box.size.width), "bh": float(box.size.height),
                    "conf": float(cands[0].confidence())})
    return out


def _ax_focused_pid() -> int:
    """The app that has keyboard focus, from AX — where a key press actually goes. 0 on error
    (kAXErrorCannotComplete, -25204, was seen once while a terminal held focus)."""
    try:
        from ApplicationServices import (
            AXUIElementCopyAttributeValue,
            AXUIElementCreateSystemWide,
            AXUIElementGetPid,
        )

        err, app = AXUIElementCopyAttributeValue(AXUIElementCreateSystemWide(), "AXFocusedApplication", None)
        if err != 0 or app is None:
            return 0
        err, pid = AXUIElementGetPid(app, None)
        return int(pid) if err == 0 and pid else 0
    except Exception:  # noqa: BLE001
        return 0


def _window_list_pid() -> int:
    """The owner of the frontmost normal (layer 0) on-screen window. 0 when there is none."""
    try:
        import Quartz

        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
            if w.get("kCGWindowLayer") == 0 and w.get("kCGWindowOwnerPID"):
                return int(w["kCGWindowOwnerPID"])
    except Exception:  # noqa: BLE001
        pass
    return 0


def _workspace_pid() -> int:
    """NSWorkspace's idea of the frontmost app — last resort only, see `_focused_pid`."""
    try:
        from AppKit import NSWorkspace

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return int(app.processIdentifier()) if app is not None else 0
    except Exception:  # noqa: BLE001
        return 0


def _focused_pid() -> int:
    """The frontmost app's pid, from sources that stay current in a long-lived process.

    NSWorkspace.frontmostApplication() is updated by notifications that only arrive
    while a run loop spins, and the desktop worker has none. Measured 2026-09-10 in a
    plain python process: after `open -a Finder` it still said Warp, while AX and the
    window list both said Finder. In a real run it said "Finder" for every step after
    Spotify came up, so open_app waited out its full 8 s twice and the model went
    hunting in the Dock.
    """
    for probe in (_ax_focused_pid, _window_list_pid, _workspace_pid):
        pid = probe()
        if pid:
            return pid
    return 0


def ax_frontmost() -> dict[str, Any]:
    """{"app","bundle","title","pid"} of the frontmost app; title "" on any AX error."""
    pid = _focused_pid()
    if not pid:
        return dict(EMPTY_FRONT)
    name, bundle = "", ""
    try:
        from AppKit import NSRunningApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None:
            name, bundle = str(app.localizedName() or ""), str(app.bundleIdentifier() or "")
    except Exception:  # noqa: BLE001
        pass
    info: dict[str, Any] = {"app": name or app_name_for_pid(pid), "bundle": bundle, "title": "", "pid": pid}
    try:
        from ApplicationServices import (
            AXUIElementCopyAttributeValue,
            AXUIElementCreateApplication,
            kAXFocusedWindowAttribute,
            kAXTitleAttribute,
        )

        element = AXUIElementCreateApplication(info["pid"])
        err, window = AXUIElementCopyAttributeValue(element, kAXFocusedWindowAttribute, None)
        if err == 0 and window is not None:
            err, title = AXUIElementCopyAttributeValue(window, kAXTitleAttribute, None)
            if err == 0 and title:
                info["title"] = str(title)
    except Exception:  # noqa: BLE001 — a missing title is not an error for the model
        pass
    return info


def ax_element_at(x: int, y: int) -> Optional[dict[str, Any]]:
    """The accessibility element under a point (points, top-left origin), climbed to the
    nearest pressable ancestor: {"role","title","frame":(x,y,w,h),"pressable"}. None when
    nothing is there or Accessibility is not granted. Bench 2026-09-06: 1-24 ms."""
    try:
        from ApplicationServices import (
            AXUIElementCopyActionNames,
            AXUIElementCopyAttributeValue,
            AXUIElementCopyElementAtPosition,
            AXUIElementCreateSystemWide,
            AXUIElementGetPid,
            AXValueGetValue,
            kAXValueCGPointType,
            kAXValueCGSizeType,
        )
    except Exception:  # noqa: BLE001
        return None

    def attr(el: Any, name: str) -> Any:
        err, val = AXUIElementCopyAttributeValue(el, name, None)
        return val if err == 0 else None

    def describe(el: Any) -> dict[str, Any]:
        role = str(attr(el, "AXRole") or "")
        title = attr(el, "AXTitle") or attr(el, "AXDescription") or ""
        if not title:
            val = attr(el, "AXValue")
            if isinstance(val, str):
                title = val[:60]
        err, names = AXUIElementCopyActionNames(el, None)
        actions = list(names) if err == 0 and names else []
        frame = None
        pos, size = attr(el, "AXPosition"), attr(el, "AXSize")
        if pos is not None and size is not None:
            ok1, pt = AXValueGetValue(pos, kAXValueCGPointType, None)
            ok2, sz = AXValueGetValue(size, kAXValueCGSizeType, None)
            if ok1 and ok2:
                frame = (int(pt.x), int(pt.y), int(sz.width), int(sz.height))
        return {"role": role, "title": str(title), "frame": frame,
                "pressable": "AXPress" in actions or role in AX_PRESSABLE_ROLES}

    err, el = AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), float(x), float(y), None)
    if err != 0 or el is None:
        return None
    # Which app the point belongs to. A click aimed at Spotify that lands on Warp's
    # scroll area reads "AXScrollArea in Warp" — the wrong-app input the logs showed.
    app = ""
    try:
        perr, pid = AXUIElementGetPid(el, None)
        if perr == 0 and pid:
            app = app_name_for_pid(pid)
    except Exception:  # noqa: BLE001
        pass
    cur, first = el, None
    found = None
    for _ in range(AX_MAX_HOPS):
        d = describe(cur)
        first = first or d
        if d["pressable"] and (d["title"] or d["role"] != "AXGroup"):
            found = d
            break
        cur = attr(cur, "AXParent")
        if cur is None:
            break
    result = found or first
    if result is not None:
        result["app"] = app
    return result


# ---- AXPress on the element a snapshot saw (computah's fallback, 2026-10-06) ----------------------------
#
# The lane clicks with the mouse after a hit-test says the candidate is under its centre. When the hit-test
# misses (an overlay, a tooltip, a label drawn by a child the hit-test climbs past) it refused, and the step
# escalated to the planner. computah (github.com/musubipapi/computah, MIT, AXActor.swift) presses the SAME
# native element its observation read, through its AXPress action, under the same target checks; a run never
# sends both for one action and never repeats an input whose effect is unknown. Here: the element comes from
# the snapshot's walk (ax_candidates.Snapshot.ref), and is re-read now: same pid, enabled, AXPress offered,
# frame within 2 pt of the candidate's, and its own title, when it has one, the candidate's label.

AX_PRESS_ENV = "EVE_AX_PRESS"
AX_PRESS_DEFAULT = True              # it acts only where the lane would have refused; the lane itself ships off
AX_PRESS_SLACK = 2                   # points the element may have moved and still be the same control


def ax_press_on(environ: Any = None) -> bool:
    raw = str((os.environ if environ is None else environ).get(AX_PRESS_ENV, "") or "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    return AX_PRESS_DEFAULT


def ax_read(el: Any) -> Optional[dict[str, Any]]:
    """{"role","title","frame","enabled","pid","actions"} of a live element now, or None when it is gone."""
    try:
        from ApplicationServices import (
            AXUIElementCopyActionNames,
            AXUIElementCopyAttributeValue,
            AXUIElementGetPid,
            AXValueGetValue,
            kAXValueCGPointType,
            kAXValueCGSizeType,
        )
    except Exception:  # noqa: BLE001
        return None

    def attr(name: str) -> Any:
        err, val = AXUIElementCopyAttributeValue(el, name, None)
        return val if err == 0 else None

    role = attr("AXRole")
    if role is None:
        return None
    frame = None
    pos, size = attr("AXPosition"), attr("AXSize")
    if pos is not None and size is not None:
        ok1, pt = AXValueGetValue(pos, kAXValueCGPointType, None)
        ok2, sz = AXValueGetValue(size, kAXValueCGSizeType, None)
        if ok1 and ok2:
            frame = (int(pt.x), int(pt.y), int(sz.width), int(sz.height))
    err, names = AXUIElementCopyActionNames(el, None)
    perr, pid = AXUIElementGetPid(el, None)
    enabled = attr("AXEnabled")
    return {"role": str(role), "title": str(attr("AXTitle") or attr("AXDescription") or ""), "frame": frame,
            "enabled": True if enabled is None else bool(enabled), "pid": int(pid) if perr == 0 else 0,
            "actions": [str(n) for n in names] if err == 0 and names else []}


def ax_press(el: Any) -> int:
    """AXUIElementPerformAction(el, AXPress): the AXError code, 0 on success."""
    from ApplicationServices import AXUIElementPerformAction

    return int(AXUIElementPerformAction(el, "AXPress"))


# ---- the helpers ----------------------------------------------------------------------


class Helpers:
    """The desktop behind the desk lane. Every backend is injectable for the tests."""

    def __init__(
        self,
        pyautogui: Any,
        *,
        capture: Callable[[], Frame] = cg_capture,
        ocr: Callable[[Frame, str], list[dict[str, Any]]] = vision_ocr,
        frontmost_fn: Callable[[], dict[str, Any]] = ax_frontmost,
        element_at: Callable[[int, int], Optional[dict[str, Any]]] = ax_element_at,
        focused_element: Callable[[], Optional[dict[str, Any]]] = None,  # type: ignore[assignment]
        element_read: Callable[[Any], Optional[dict[str, Any]]] = ax_read,
        element_press: Callable[[Any], int] = ax_press,
        clipboard: Any = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        menu_bar_points: int = MENU_BAR_POINTS,
    ) -> None:
        self.gui = pyautogui
        self._menu_bar_points = menu_bar_points
        self._capture_fn = capture
        self._ocr = ocr
        self._front = frontmost_fn
        self._element_at = element_at
        self._focused_element = focused_element or ax_focused_element
        self._element_read = element_read
        self._element_press = element_press
        self._clipboard = clipboard
        self._clock = clock
        self._sleep = sleep
        self.log: Callable[..., None] = lambda *_a: None
        self._frame: Optional[Frame] = None
        self._elapsed = 0.0

    def bind(self, log: Callable[..., None]) -> None:
        self.log = log

    def _lines(self, level: str) -> list[str]:
        """The text on screen, one string per OCR line."""
        return [str(r["text"]) for r in self._ocr(self._capture(), level)]

    def _settle(self, timeout: float, interval: float = 0.25) -> bool:
        """Two captures `interval` apart that look the same; False past `timeout`."""
        timeout = min(float(timeout), MAX_WAIT_SECS)
        t0 = self._clock()
        frame = self._capture()
        a = frame.thumb()
        skip = self._skip_rows(frame)
        if timeout <= 0:
            self._elapsed = 0.0
            return True
        while True:
            self._sleep(interval)
            b = self._capture().thumb()
            self._elapsed = self._clock() - t0
            if change_box(a, b, skip) is None:
                return True
            a = b
            if self._clock() - t0 >= timeout:
                return False

    def type_text(self, text: str) -> str:
        """Type any text (clipboard paste: emoji and accents survive)."""
        clipboard = self._clipboard
        if clipboard is None:
            import pyperclip

            clipboard = self._clipboard = pyperclip
        try:
            old = clipboard.paste()
        except Exception:  # noqa: BLE001 — a non-text clipboard is not worth failing over
            old = ""
        clipboard.copy(text)
        self.gui.hotkey("command", "v")
        self._sleep(0.15)
        clipboard.copy(old if isinstance(old, str) else "")
        line = f"typed {len(text)} characters"
        self.log(line)
        return line

    def lane_first(self, goal: str, dry_run: bool = False) -> dict[str, Any]:
        """The router (lane_router.route) over this desktop: try to finish `goal` with keyword-decided
        clicks before any planner call. Returns RouteResult.to_dict(); never raises."""
        from ..routing.lane_router import RouteResult, route

        t0 = self._clock()
        try:
            adapter = _LaneAdapter(self, None)
            front = str(self._front().get("app") or "")
            result = route(str(goal or "")[:400], senses=adapter, effectors=adapter, frontmost_app=front,
                           dry_run=bool(dry_run), clock=self._clock)
        except Exception as e:  # noqa: BLE001 — a router that fails is "Codex does it", never a dead task
            result = RouteResult("none", reason=f"error:{type(e).__name__}", ms=(self._clock() - t0) * 1000.0)
        for line in result.log_lines:
            self.log(line)
        return result.to_dict()

    def decisions_first(self, goal: str, client: Any, dry_run: bool = False) -> dict[str, Any]:
        """The opt-in visual loop, using the same hit-test and AXPress effectors as the keyword lane."""
        from ..computer.decision_lane import route

        adapter = _LaneAdapter(self, None)
        result = route(goal, senses=adapter, effectors=adapter, client=client, dry_run=dry_run)
        for line in result.log_lines:
            self.log(line)
        return result.to_dict()

    # -- internals --
    def _thumb_scale(self, frame: Frame) -> float:
        """Points per thumb pixel (2.0 on a 2x Retina frame)."""
        w_pts, _ = self._size()
        return w_pts * THUMB_DIVISOR / float(frame.width) if frame.width else 1.0

    def _skip_rows(self, frame: Frame) -> int:
        """Thumb rows covered by the menu bar, which never count as a change."""
        if self._menu_bar_points <= 0:
            return 0
        return int(self._menu_bar_points / self._thumb_scale(frame)) + 1

    def _capture(self) -> Frame:
        self._frame = self._capture_fn()
        return self._frame

    def _size(self) -> tuple[int, int]:
        w, h = self.gui.size()
        return int(w), int(h)

    def _points(self, frame: Frame) -> Any:
        from PIL import Image

        img = frame.pil()
        size = self._size()
        if tuple(img.size) != size:
            img = img.resize(size, Image.Resampling.LANCZOS)
        return img


# ---- the fast lane's senses and effectors ---------------------------------------------------


def ax_focused_element() -> Optional[dict[str, Any]]:
    """The element that has keyboard focus right now: {"role","title","frame","app","editable"},
    or None. Read fresh every call — the lane checks it right after a click, before pasting."""
    try:
        from ApplicationServices import (
            AXUIElementCopyAttributeValue,
            AXUIElementCreateSystemWide,
            AXUIElementGetPid,
            AXValueGetValue,
            kAXValueCGPointType,
            kAXValueCGSizeType,
        )
    except Exception:  # noqa: BLE001 — no pyobjc, no focus check (the effector then refuses)
        return None

    def attr(el: Any, name: str) -> Any:
        err, val = AXUIElementCopyAttributeValue(el, name, None)
        return val if err == 0 else None

    err, el = AXUIElementCopyAttributeValue(AXUIElementCreateSystemWide(), "AXFocusedUIElement", None)
    if err != 0 or el is None:
        return None
    role = str(attr(el, "AXRole") or "")
    title = attr(el, "AXTitle") or attr(el, "AXDescription") or ""
    frame = None
    pos, size = attr(el, "AXPosition"), attr(el, "AXSize")
    if pos is not None and size is not None:
        ok1, pt = AXValueGetValue(pos, kAXValueCGPointType, None)
        ok2, sz = AXValueGetValue(size, kAXValueCGSizeType, None)
        if ok1 and ok2:
            frame = (int(pt.x), int(pt.y), int(sz.width), int(sz.height))
    app = ""
    try:
        perr, pid = AXUIElementGetPid(el, None)
        if perr == 0 and pid:
            app = app_name_for_pid(pid)
    except Exception:  # noqa: BLE001
        pass
    editable = role in ("AXTextField", "AXTextArea", "AXComboBox", "AXSearchField")
    return {"role": role, "title": str(title), "frame": frame, "app": app, "editable": editable}


def _norm(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


class _LaneAdapter:
    """fast_lane's senses and effectors over one Helpers (see fast_lane's module docstring for
    the protocol)."""

    def __init__(self, helpers: "Helpers", approve: Optional[str]) -> None:
        self.h = helpers
        self.approve = _norm(approve) if approve else ""
        self._thumb0: Any = None                    # the screen at the latest snapshot
        self._thumb_before: Any = None              # the screen at the snapshot before that: the step's start
        self._snapshot: Any = None

    # -- senses --
    def observe(self) -> tuple[Any, Any]:
        """Capture AX and screen together, returning a detached image in screen points.

        The loop reobserves both before acting: neither half is assumed atomic with the other.
        """
        snap = self.snapshot()
        frame = self.h._frame
        if frame is None:
            raise RuntimeError("no screen frame")
        return snap, self.h._points(frame).copy()

    @staticmethod
    def image_matches(before: Any, after: Any) -> bool:
        """Any pixel change below the macOS menu bar invalidates a pending visual decision."""
        from PIL import ImageChops

        if before.size != after.size or before.height <= 32:
            return False
        box = (0, 32, before.width, before.height)
        return ImageChops.difference(before.convert("RGB").crop(box), after.convert("RGB").crop(box)).getbbox() is None

    def snapshot(self) -> Any:
        from ..computer.ax_candidates import ax_snapshot

        snap = ax_snapshot(None, screen=self.h._size())
        self._snapshot = snap
        self._thumb_before = self._thumb0
        try:
            self._thumb0 = self.h._capture().thumb()
        except Exception:  # noqa: BLE001 — no baseline means screen_changed() answers None
            self._thumb0 = None
            self.h._frame = None
        return snap

    def text_visible(self, s: str) -> bool:
        needle = _norm(s)
        if not needle:
            return False
        snap = self._snapshot
        if snap is not None:
            for c in snap.elements:
                if needle in _norm(c.label) or needle in _norm(c.value):
                    return True
            if needle in _norm(snap.title):
                return True
        try:
            lines = self.h._lines("fast")
        except Exception:  # noqa: BLE001 — no OCR, no sighting
            return False
        return any(needle in _norm(line) for line in lines)

    def focused(self) -> Optional[Any]:
        el = self.h._focused_element()
        if not el:
            return None
        from ..computer.ax_candidates import Candidate, _role_name

        frame = el.get("frame") or (0, 0, 0, 0)
        role = _role_name(el.get("role") or "", "")
        return Candidate(id="focused", role=role, label=el.get("title") or "", value="", frame=tuple(frame),
                         actions=(), enabled=True, app=el.get("app") or "", in_content=False, in_dialog=False,
                         secure=False, editable=bool(el.get("editable")))

    def frontmost_pid(self) -> int:
        try:
            return int(self.h._front().get("pid") or 0)
        except Exception:  # noqa: BLE001
            return 0

    def screen_changed(self) -> Optional[bool]:
        """Did the screen change since the step began? The lane asks this AFTER its post-click
        snapshot, so the step's start is the snapshot before the latest one. Until 2026-09-21 this
        compared the latest snapshot's frame with a fresh capture — the settled screen with itself —
        and so could never see a change: only a control whose AX value flips (a radio button) was
        ever verified, and a plain button ("next year") always read as unknown."""
        if self._thumb0 is None:
            return None
        try:
            if self._thumb_before is not None:
                frame = self.h._frame or self.h._capture()
                return change_box(self._thumb_before, self._thumb0, self.h._skip_rows(frame)) is not None
            frame = self.h._capture()
            return change_box(self._thumb0, frame.thumb(), self.h._skip_rows(frame)) is not None
        except Exception:  # noqa: BLE001
            return None

    # -- effectors --
    def _centre(self, c: Any) -> tuple[int, int]:
        x, y, w, h = c.frame
        return int(x + w / 2), int(y + h / 2)

    @staticmethod
    def _same_control(el: dict[str, Any], c: Any) -> bool:
        """Is the hit-tested element the candidate? Equal titles, or — for a row / cell / link whose
        label came from a descendant static text (System Settings, Finder, Music, Photos, Notes
        sidebars) — an element inside the candidate's frame (± 2 pt) whose own title is empty or
        part of that label."""
        title = _norm(el.get("title") or "")
        label = _norm(c.label)
        if title and title == label:
            return True
        frame = el.get("frame")
        if not frame or not c.frame:
            return False
        fx, fy, fw, fh = frame
        x, y, w, h = c.frame
        inside = fx >= x - 2 and fy >= y - 2 and fx + fw <= x + w + 2 and fy + fh <= y + h + 2
        return inside and (not title or title in label or label in title)

    def click_candidate(self, c: Any) -> str:
        from ..computer.ax_candidates import is_sensitive

        cx, cy = self._centre(c)
        try:
            el = self.h._element_at(cx, cy)
        except Exception as e:  # noqa: BLE001 — a failed hit-test is a refusal, never a click
            return self._press_instead(c, f"refused: hit-test failed ({type(e).__name__})")
        if not el:
            return self._press_instead(c, f"refused: nothing under ({cx},{cy}) any more")
        title = str(el.get("title") or "")
        if el.get("app") and c.app and el["app"].casefold() != c.app.casefold():
            # Another app's window is over the point: the owner sees that window, so nothing is pressed under it.
            return f"refused: ({cx},{cy}) is in {el['app']}, not {c.app}"
        if not self._same_control(el, c):
            return self._press_instead(c, f"refused: under ({cx},{cy}) is {_what(el)}, not {c.label!r}")
        if (is_sensitive(title) or is_sensitive(c.label)) and self.approve not in (_norm(title), _norm(c.label)):
            return f"refused: {title or c.label!r} is a sensitive control without approval"
        self.h.gui.click(cx, cy)
        return f"clicked {_what(el)} at ({cx},{cy})"

    def _press_instead(self, c: Any, refusal: str) -> str:
        """The hit-test missed: AXPress the element the snapshot read for `c`, after checking it is still that
        control, or return `refusal` unchanged. No mouse input was sent before this, and none is sent here."""
        from ..computer.ax_candidates import is_sensitive

        snap = self._snapshot
        if not ax_press_on() or snap is None or snap.get(c.id) != c:
            return refusal                                   # off, or `c` is not from the snapshot just taken
        ref = snap.ref(c.id)
        if ref is None:
            return refusal
        if is_sensitive(c.label) and self.approve != _norm(c.label):
            return f"refused: {c.label!r} is a sensitive control without approval"
        try:
            live = self.h._element_read(ref)
        except Exception:  # noqa: BLE001 — an element that cannot be read is gone
            live = None
        if not live:
            return refusal
        frame = live.get("frame")
        title = _norm(live.get("title") or "")
        if (live.get("pid") != snap.pid or not live.get("enabled", True) or "AXPress" not in live.get("actions", ())
                or not frame or any(abs(a - b) > AX_PRESS_SLACK for a, b in zip(frame, c.frame, strict=True))
                or (title and title != _norm(c.label))):
            return refusal
        what = f"{live.get('role') or c.role} {c.label!r}"
        try:
            err = int(self.h._element_press(ref))
        except Exception as e:  # noqa: BLE001
            err = -1
            log.warning("desk lane: AXPress raised %s", type(e).__name__)
        if err != 0:
            # Sent, and the app answered an error: some apps do that after acting. The effect is unknown, so this
            # is not a refusal (that would let the lane try again); the lane's own check after it decides.
            return f"pressed {what} with AXPress, which answered error {err}; the effect is unknown"
        return f"pressed {what} with AXPress (the hit-test missed: {refusal[len('refused: '):]})"

    def focus_and_type(self, c: Any, text: str) -> str:
        line = self.click_candidate(c)
        if line.startswith("refused:"):
            return line
        self.h._sleep(0.1)
        fe = self.focused()
        if fe is None or not fe.editable or fe.frame == (0, 0, 0, 0):
            what = f"{fe.role} {fe.label!r}" if fe is not None else "nothing"
            return f"refused: focus is on {what}, not the {c.role} {c.label!r}"
        if any(abs(a - b) > 2 for a, b in zip(fe.frame, c.frame, strict=True)):
            return f"refused: focus moved to {fe.role} {fe.label!r} at {fe.frame}, not the {c.role} {c.label!r}"
        return self.h.type_text(text)

    def press(self, key: str) -> str:
        self.h.gui.press(str(key))
        return f"pressed {key}"

    def settle(self, secs: float) -> float:
        self.h._settle(float(secs))
        return float(self.h._elapsed)
