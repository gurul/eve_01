"""desktop_helpers.py with fakes for every backend: change detection, the settle, clipboard typing, and the desk
lane's senses and effectors (_LaneAdapter)."""

from __future__ import annotations

from PIL import Image

from eve_bridge.computer import desktop_helpers as dh
from eve_bridge.computer.desktop_helpers import CHANGE_MIN_PIXELS, Frame, Helpers, change_box

# ---- fakes -------------------------------------------------------------------------


class FakeAutoGUI:
    def __init__(self, points=(100, 50)) -> None:
        self._points = points
        self.clicks: list[tuple] = []
        self.hotkeys: list[tuple] = []
        self.presses: list[str] = []

    def size(self):
        return self._points

    def screenshot(self, **kwargs):
        return Image.new("RGB", (self._points[0] * 2, self._points[1] * 2), (10, 20, 30))

    def click(self, x, y, clicks=1):
        self.clicks.append((x, y) if clicks == 1 else (x, y, clicks))

    def hotkey(self, *keys):
        self.hotkeys.append(tuple(keys))

    def press(self, key):
        self.presses.append(key)


class Clock:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.t = round(self.t + s, 6)


class FakeClipboard:
    def __init__(self, initial: str = "") -> None:
        self.value = initial
        self.history: list[str] = []

    def copy(self, text: str) -> None:
        self.value = text
        self.history.append(text)

    def paste(self) -> str:
        return self.value


def scripted(values: list, cycle: bool = False):
    """A zero-arg fake that serves `values` in order; the last repeats (or the list cycles)."""
    calls: list = []

    def fn(*_a):
        i = len(calls)
        calls.append(i)
        if cycle:
            return values[i % len(values)]
        return values[min(i, len(values) - 1)]

    fn.calls = calls  # type: ignore[attr-defined]
    return fn


def front(app: str, title: str = "", bundle: str = "") -> dict:
    return {"app": app, "bundle": bundle, "title": title, "pid": 1}


def img(size=(200, 100), color=(10, 20, 30)):
    return Image.new("RGB", size, color)


def with_block(base, frac: float, size=(200, 100)):
    """A copy of `base` with a block covering `frac` of the area painted white."""
    out = base.copy()
    w, h = size
    bw = max(1, round(w * frac))
    out.paste((255, 255, 255), (0, 0, bw, h))
    return out


def captures(images: list, cycle: bool = False):
    frames = scripted([Frame.from_pil(i) for i in images], cycle=cycle)
    return frames


class Bench:
    """One Helpers with every backend faked, plus the text and images it produced."""

    def __init__(self, *, gui=None, frames=None, ocr=None, fronts=None, clipboard=None) -> None:
        self.gui = gui or FakeAutoGUI()
        self.clock = Clock()
        self.clipboard = clipboard or FakeClipboard("old")
        self.capture = captures(frames or [img()])
        self.ocr = ocr or scripted([[]])
        self.fronts = fronts or scripted([front("Warp", "zsh")])
        self.logs: list[str] = []
        # menu_bar_points=0: these frames are 100x50 points, so a 40-point menu bar would be most of them
        self.h = Helpers(self.gui, capture=self.capture, ocr=self.ocr, frontmost_fn=self.fronts,
                         clipboard=self.clipboard, clock=self.clock.now, sleep=self.clock.sleep,
                         menu_bar_points=0)
        self.h.bind(self.logs.append)


def ocr_line(text: str, bx=0.1, by=0.8, bw=0.2, bh=0.1, conf=0.9) -> dict:
    return {"text": text, "bx": bx, "by": by, "bw": bw, "bh": bh, "conf": conf}


# ---- the settle and change detection ------------------------------------------------


def test_settle_and_change_box() -> None:
    a = img()
    b_ = with_block(a, 0.5)
    c = with_block(a, 0.55)
    bench = Bench(frames=[a, b_, c, c])
    assert bench.h._settle(5.0) is True
    assert bench.clock.sleeps == [0.25, 0.25, 0.25]
    assert bench.h._elapsed == 0.75
    never = Bench(frames=[a, b_], )
    never.capture = captures([a, b_], cycle=True)
    never.h._capture_fn = never.capture
    assert never.h._settle(2.0) is False and never.h._elapsed == 2.0
    # positive / negative control on the noise floor itself
    thumb = Frame.from_pil(a).thumb()
    one_px = a.copy()
    one_px.putpixel((0, 0), (255, 255, 255))
    assert change_box(thumb, Frame.from_pil(one_px).thumb()) is None
    assert change_box(thumb, Frame.from_pil(with_block(a, 0.05)).thumb()) is not None
    assert change_box(thumb, thumb.resize((10, 10))) == (0, 0, 10, 10)     # a size change is a change


def _retina(draw=None):
    """A 1512x982-point screen at 2x, optionally with one white rectangle (physical pixels)."""
    from PIL import ImageDraw

    im = Image.new("RGB", (3024, 1964), (40, 40, 40))
    if draw is not None:
        ImageDraw.Draw(im).rectangle(draw, fill=(255, 255, 255))
    return im


def test_change_box_sees_a_checkbox_but_not_a_caret() -> None:
    """The case the old 1/8-scale fraction missed (0.00022 < 0.003, measured 2026-09-10)."""
    base = Frame.from_pil(_retina()).thumb()
    checkbox = Frame.from_pil(_retina((1000, 800, 1028, 828))).thumb()      # 14x14 points
    caret = Frame.from_pil(_retina((1000, 800, 1003, 832))).thumb()         # 2x16 points
    assert change_box(base, checkbox) is not None
    assert change_box(base, caret) is None
    assert CHANGE_MIN_PIXELS > 8                                             # a caret is ~9 thumb pixels


def test_menu_bar_changes_do_not_count() -> None:
    base, clock_tick, block = _retina(), _retina((2800, 10, 2900, 50)), _retina((600, 1000, 700, 1100))
    h = Helpers(FakeAutoGUI(points=(1512, 982)))
    skip = h._skip_rows(Frame.from_pil(base))
    thumb = Frame.from_pil(base).thumb()
    assert change_box(thumb, Frame.from_pil(clock_tick).thumb(), skip) is None
    assert change_box(thumb, Frame.from_pil(block).thumb(), skip) is not None


# ---- type_text -----------------------------------------------------------------------


def test_type_text_pastes_and_restores_clipboard() -> None:
    b = Bench()
    line = b.h.type_text("café ☕")
    assert b.clipboard.history == ["café ☕", "old"]
    assert b.gui.hotkeys == [("command", "v")] and b.gui.presses == []
    assert "café" not in line and line == "typed 6 characters"
    assert b.clock.sleeps == [0.15]


def test_a_settle_is_capped_at_30s() -> None:
    b = Bench()
    b.h._capture_fn = captures([img(), with_block(img(), 0.5)], cycle=True)
    assert b.h._settle(999) is False and b.clock.t <= 30


def test_focused_pid_prefers_ax_then_window_list_then_workspace(monkeypatch) -> None:
    """NSWorkspace goes stale off the main run loop: it must never win over a live source."""
    monkeypatch.setattr(dh, "_ax_focused_pid", lambda: 11)
    monkeypatch.setattr(dh, "_window_list_pid", lambda: 22)
    monkeypatch.setattr(dh, "_workspace_pid", lambda: 33)
    assert dh._focused_pid() == 11
    monkeypatch.setattr(dh, "_ax_focused_pid", lambda: 0)          # AX refused (-25204)
    assert dh._focused_pid() == 22
    monkeypatch.setattr(dh, "_window_list_pid", lambda: 0)
    assert dh._focused_pid() == 33
    monkeypatch.setattr(dh, "_workspace_pid", lambda: 0)
    assert dh._focused_pid() == 0 and dh.ax_frontmost() == dh.EMPTY_FRONT


# ---- the lane's senses and effectors ------------------------------------------------

def _candidate(label: str, role: str = "radio button", frame=(10, 10, 40, 20), app: str = "Calendar", **kw):
    from eve_bridge.computer.ax_candidates import Candidate

    base = dict(id="1", role=role, label=label, value="", frame=frame, actions=("AXPress",), enabled=True, app=app,
                in_content=False, in_dialog=False, secure=False, editable=role in ("text field", "search field"))
    base.update(kw)
    return Candidate(**base)


def test_click_candidate_re_hit_tests_and_refuses_on_every_mismatch() -> None:
    from eve_bridge.computer.desktop_helpers import _LaneAdapter

    table = {(30, 20): {"role": "AXRadioButton", "title": "Week", "frame": (10, 10, 40, 20), "app": "Calendar"}}
    b = Bench()
    b.h._element_at = lambda x, y: table.get((x, y))
    a = _LaneAdapter(b.h, None)
    assert a.click_candidate(_candidate("Week")) == "clicked AXRadioButton 'Week' in Calendar at (30,20)"
    assert b.gui.clicks == [(30, 20)]
    assert a.click_candidate(_candidate("Month")).startswith("refused: under (30,20) is AXRadioButton 'Week'")
    assert a.click_candidate(_candidate("Week", app="Mail")).startswith("refused: (30,20) is in Calendar, not Mail")
    assert a.click_candidate(_candidate("Week", frame=(100, 100, 10, 10))).startswith("refused: nothing under")
    table[(30, 20)] = {"role": "AXButton", "title": "Delete Event", "frame": (10, 10, 40, 20), "app": "Calendar"}
    assert a.click_candidate(_candidate("Delete Event", "button")) == "refused: 'Delete Event' is a sensitive control without approval"
    approved = _LaneAdapter(b.h, "delete event")
    assert approved.click_candidate(_candidate("Delete Event", "button")).startswith("clicked AXButton 'Delete Event'")
    assert b.gui.clicks == [(30, 20), (30, 20)]                            # exactly the two allowed clicks
    b.h._element_at = lambda x, y: (_ for _ in ()).throw(RuntimeError("ax down"))
    assert a.click_candidate(_candidate("Week")) == "refused: hit-test failed (RuntimeError)"


def test_focus_and_type_pastes_only_into_the_focused_matching_field() -> None:
    from eve_bridge.computer.desktop_helpers import _LaneAdapter

    field = _candidate("Search", "search field", frame=(200, 10, 120, 22))
    b = Bench()
    b.h._element_at = lambda x, y: {"role": "AXSearchField", "title": "Search", "frame": (200, 10, 120, 22), "app": "Calendar"}
    b.h._focused_element = lambda: {"role": "AXSearchField", "title": "Search", "frame": (201, 10, 120, 22),
                                     "app": "Calendar", "editable": True}
    a = _LaneAdapter(b.h, None)
    assert a.focus_and_type(field, "cats") == "typed 4 characters"
    assert b.gui.hotkeys == [("command", "v")] and b.clipboard.history[0] == "cats"
    b.h._focused_element = lambda: {"role": "AXTextArea", "title": "Message", "frame": (0, 300, 400, 100),
                                     "app": "Calendar", "editable": True}
    assert a.focus_and_type(field, "cats").startswith("refused: focus moved to text area 'Message'")
    b.h._focused_element = lambda: None
    assert a.focus_and_type(field, "cats").startswith("refused: focus is on nothing")
    assert b.gui.hotkeys == [("command", "v")]                              # no second paste


def test_lane_senses_read_the_screen_and_the_snapshot() -> None:
    from eve_bridge.computer.desktop_helpers import _LaneAdapter

    a = img()
    b = Bench(frames=[a, a, a, with_block(a, 0.3)], ocr=scripted([[ocr_line("Week view")]]),   # two OCR captures first
              fronts=scripted([front("Calendar", "September", "com.apple.iCal")]))
    ad = _LaneAdapter(b.h, None)
    assert ad.frontmost_pid() == 1
    assert ad.text_visible("week") is True and ad.text_visible("year") is False and ad.text_visible("") is False
    assert ad.screen_changed() is None                                       # no baseline before a snapshot
    ad._thumb0 = Frame.from_pil(a).thumb()
    assert ad.screen_changed() is False                                      # one snapshot: against a fresh capture
    assert ad.screen_changed() is True
    # The lane asks AFTER its post-click snapshot. The step began at the snapshot before that, so the
    # two snapshots' frames are compared — not the settled screen with itself, which can never differ.
    ad._thumb_before = Frame.from_pil(a).thumb()
    ad._thumb0 = Frame.from_pil(with_block(a, 0.3)).thumb()
    assert ad.screen_changed() is True
    ad._thumb0 = Frame.from_pil(a).thumb()
    assert ad.screen_changed() is False
    assert ad.press("return") == "pressed return" and b.gui.presses == ["return"]
    assert ad.settle(0.5) >= 0.0


def test_click_candidate_accepts_a_hit_inside_a_row_labelled_by_its_static_text() -> None:
    from eve_bridge.computer.desktop_helpers import _LaneAdapter

    row = _candidate("Recently Added", "row", frame=(20, 100, 200, 24), app="Music")
    b = Bench()
    hits = {(120, 112): {"role": "AXStaticText", "title": "Recently Added", "frame": (60, 104, 120, 16), "app": "Music"}}
    b.h._element_at = lambda x, y: hits.get((x, y))
    a = _LaneAdapter(b.h, None)
    assert a.click_candidate(row).startswith("clicked AXStaticText 'Recently Added' in Music")
    hits[(120, 112)] = {"role": "AXImage", "title": "clock", "frame": (24, 104, 16, 16), "app": "Music"}   # the row's icon
    assert a.click_candidate(row).startswith("refused: under (120,112) is AXImage 'clock'")            # not in the label
    hits[(120, 112)] = {"role": "AXRow", "title": "", "frame": (20, 100, 200, 24), "app": "Music"}       # the row itself
    assert a.click_candidate(row).startswith("clicked AXRow in Music")
    hits[(120, 112)] = {"role": "AXStaticText", "title": "Albums", "frame": (60, 130, 120, 16), "app": "Music"}  # outside
    assert a.click_candidate(row).startswith("refused: under (120,112) is AXStaticText 'Albums'")
    hits[(120, 112)] = {"role": "AXStaticText", "title": "Trash", "frame": (60, 104, 120, 16), "app": "Music"}
    trash = _candidate("Move to Trash", "row", frame=(20, 100, 200, 24), app="Music")   # matches, but sensitive
    assert a.click_candidate(trash).startswith("refused: 'Trash' is a sensitive control without approval")
    assert b.gui.clicks == [(120, 112), (120, 112)]
