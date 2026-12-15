#!/usr/bin/env python
"""The fast lane's offline eval, its fixtures and its live gates.

    .venv/bin/python tools/fastlane_eval.py --fixtures tests/fixtures/ax --router      # the router, offline
    .venv/bin/python tools/fastlane_eval.py --check-default                            # ... against LANE_FIRST_DEFAULT
    .venv/bin/python tools/fastlane_eval.py --fixtures tests/fixtures/ax [--min-select 30 ...]    # count the cases
    .venv/bin/python tools/fastlane_eval.py --live-snapshot Calendar --min-pressable 5 --max-ms 300 --require-complete
    .venv/bin/python tools/fastlane_eval.py --live-delegate Calendar "switch to week view" --done-when Week --max-steps 3
    .venv/bin/python tools/fastlane_eval.py --make-fixture raw.json --out tests/fixtures/ax/select/calendar-month.json --set select
    .venv/bin/python tools/fastlane_eval.py --redact tests/fixtures/ax/select/calendar-month.json --map 'Dentist 3pm=Meeting A'

Every fixture is one redacted accessibility snapshot plus hand-authored cases (goal → expected candidate id, or
"abstain"). The offline eval runs the real router (lane_router.route: the keyword gate, the cover rule, every code
gate) on each case, with effectors that record the click instead of making it. No model is asked: Jev's picks on
the same fixtures are scored by tools/jev_step_eval.py, which builds its menus with build_menu and gate_pick here.

Cost model (measured on the 2026-09 run logs): a right click that replaces a planner turn saves about 3.5 s; a
wrong one costs the step plus a recovery turn, about 4.55 s.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from eve_bridge.computer import ax_candidates as ax  # noqa: E402
from eve_bridge.computer.ax_candidates import (  # noqa: E402
    Candidate,
    Snapshot,
    is_sensitive,
    pressable,
    rank_candidates,
    snapshot_from_dict,
    snapshot_from_raw,
)
from eve_bridge.computer.fast_lane import MenuItem, render_option  # noqa: E402
from eve_bridge.computer.fast_lane import keyword_pick as lane_keyword_pick  # noqa: E402

# ---- constants -------------------------------------------------------------------------

SETS = ("select", "holdout")
MENU_MAX = 10                                   # controls on a keyword-mode menu (Thresholds.max_options, less the reserved)
# The router (lane_router.py) acts on the human's own words with no planner behind it, so its bar
# is precision, not coverage: a request it declines costs one AX snapshot and the planner runs as
# before. Fixed here before any router number was read (2026-09-21): at +3.5 s a right click and
# −4.55 s a wrong one the break-even precision is 56.5%; the bar is 0.90, on at least 10 engaged
# holdout cases so the figure means something, with zero sensitive clicks.
ROUTER_MIN_PRECISION = 0.90
ROUTER_MIN_ENGAGED = 10
# A fixed list, so the "names another app" rule scores the same on every machine.
ROUTER_APPS = frozenset({"calendar", "system settings", "safari", "finder", "notes", "music", "reminders", "mail",
                         "photos", "messages", "maps", "contacts", "preview", "terminal", "textedit", "podcasts",
                         "books", "news", "stocks", "weather", "clock", "calculator", "shortcuts", "facetime"})
# Seconds saved by a right click, and lost by a wrong one (see the docstring).
COST_CORRECT = 3.5
COST_WRONG = 4.55
Z95 = 1.959964
SRC_DIR = Path(__file__).resolve().parents[1] / "src" / "eve_bridge"


# ---- fixtures ------------------------------------------------------------------------------

@dataclass
class Fixture:
    path: Path
    set_name: str
    name: str
    snapshot: Snapshot
    cases: list[dict[str, Any]]
    captured: dict[str, Any]
    screen: Optional[tuple[int, int]]
    raw: dict[str, Any]

    @property
    def app(self) -> str:
        return self.snapshot.app


def ax_candidates_sha() -> str:
    return hashlib.sha256((SRC_DIR / "computer" / "ax_candidates.py").read_bytes()).hexdigest()


def load_fixture(path: Path, set_name: str = "") -> Fixture:
    data = json.loads(path.read_text(encoding="utf-8"))
    for key in ("captured", "raw", "snapshot", "cases"):
        if key not in data:
            raise ValueError(f"{path}: fixture has no {key!r}")
    screen = tuple(int(v) for v in data["screen"]) if data.get("screen") else None
    return Fixture(path=path, set_name=set_name or path.parent.name, name=path.stem,
                   snapshot=snapshot_from_dict(data["snapshot"]), cases=list(data["cases"]),
                   captured=dict(data["captured"]), screen=screen, raw=data["raw"])  # type: ignore[arg-type]


def load_sets(root: Path) -> dict[str, list[Fixture]]:
    out: dict[str, list[Fixture]] = {}
    for set_name in SETS:
        folder = root / set_name
        files = sorted(folder.glob("*.json")) if folder.is_dir() else []
        out[set_name] = [load_fixture(p, set_name) for p in files]
    return out


def count_errors(sets: dict[str, list[Fixture]], *, min_select: int, min_holdout: int, min_apps: int,
                 min_no_overlap: int, min_distractor: int) -> list[str]:
    """Why the fixture sets are too small, one line each; empty when they meet the minimums."""
    errors: list[str] = []
    select_cases = sum(len(f.cases) for f in sets["select"])
    hold = sets["holdout"]
    hold_cases = [c for f in hold for c in f.cases]
    apps = {f.app for f in hold}
    no_overlap = sum(1 for c in hold_cases if not c.get("overlap", True))
    distractor = sum(1 for c in hold_cases if c.get("distractor"))
    if select_cases < min_select:
        errors.append(f"select has {select_cases} cases, needs {min_select}")
    if len(hold_cases) < min_holdout:
        errors.append(f"holdout has {len(hold_cases)} cases, needs {min_holdout}")
    if len(apps) < min_apps:
        errors.append(f"holdout covers {len(apps)} apps ({', '.join(sorted(apps))}), needs {min_apps}")
    if no_overlap < min_no_overlap:
        errors.append(f"holdout has {no_overlap} overlap:false cases, needs {min_no_overlap}")
    if distractor < min_distractor:
        errors.append(f"holdout has {distractor} distractor cases, needs {min_distractor}")
    shared = {f.name for f in sets["select"]} & {f.name for f in hold}
    if shared:
        errors.append(f"fixtures in both sets: {', '.join(sorted(shared))}")
    return errors


def app_version(app: str) -> str:
    """The app's short version string via NSWorkspace, "" when unknown (tests never call this)."""
    try:
        from AppKit import NSBundle, NSWorkspace

        url = NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(app)
        if url is None:
            return ""
        bundle = NSBundle.bundleWithURL_(url)
        info = bundle.infoDictionary() if bundle is not None else None
        return str((info or {}).get("CFBundleShortVersionString") or "")
    except Exception:  # noqa: BLE001 — provenance only
        return ""


def make_fixture(dump: dict[str, Any], *, set_name: str, redacted: bool = False,
                 now: Optional[datetime] = None, version: str = "") -> dict[str, Any]:
    """A fixture file's content from the CLI's --json dump: sha, re-derived snapshot, empty cases."""
    if set_name not in SETS:
        raise ValueError(f"set must be one of {SETS}")
    raw = dump["raw"]
    screen = tuple(int(v) for v in dump["screen"]) if dump.get("screen") else None
    snap = snapshot_from_raw(raw, seq=1, screen=screen)
    if snap.truncated:
        raise ValueError("the walk was truncated: a fixture must be a complete snapshot")
    at = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    return {"captured": {"ax_candidates_sha": ax_candidates_sha(), "macos": platform.mac_ver()[0],
                         "app_version": version, "at": at, "truncated": False, "redacted": bool(redacted),
                         "set": set_name},
            "screen": list(screen) if screen else None, "raw": raw, "snapshot": snap.to_dict(), "cases": []}


def _redact_node(node: dict[str, Any], mapping: dict[str, str], hits: list[str]) -> None:
    for key in ("title", "description", "value"):
        v = node.get(key)
        if isinstance(v, str) and v in mapping:
            hits.append(v)
            node[key] = mapping[v]
    for child in node.get("children") or ():
        _redact_node(child, mapping, hits)


def redact_fixture(data: dict[str, Any], mapping: dict[str, str]) -> tuple[dict[str, Any], list[str]]:
    """Replace whole labels in the raw dump, re-derive the snapshot from it, mark redacted.

    Exact whole-string matches only: "Dentist 3pm" → "Meeting A" leaves "Dentist" alone, so a
    synthetic label of the same shape replaces the personal one everywhere it occurs, and the
    snapshot cannot disagree with the raw because it is derived again.
    """
    out = json.loads(json.dumps(data))
    hits: list[str] = []
    raw = out["raw"]
    if isinstance(raw.get("title"), str) and raw["title"] in mapping:
        hits.append(raw["title"])
        raw["title"] = mapping[raw["title"]]
    if raw.get("root"):
        _redact_node(raw["root"], mapping, hits)
    screen = tuple(int(v) for v in out["screen"]) if out.get("screen") else None
    old = snapshot_from_dict(out["snapshot"])
    out["snapshot"] = snapshot_from_raw(raw, seq=old.seq, screen=screen).to_dict()
    out["captured"]["redacted"] = True
    for case in out.get("cases", ()):
        note = case.get("note")
        if isinstance(note, str) and note in mapping:
            case["note"] = mapping[note]
    return out, hits


# ---- the menu ---------------------------------------------------------------------------------

def build_menu(snapshot: Snapshot, goal: str, *, allow_page_links: bool = False,
               max_out: int = MENU_MAX) -> tuple[dict[str, str], dict[str, Candidate], int]:
    """(options, candidates by id, dropped_by_cap) — the lane's own menu for a click step."""
    kept, dropped = rank_candidates(snapshot, goal, max_out=max_out, kinds="pressable",
                                    allow_page_links=allow_page_links)
    options = {c.id: render_option(c) for c in kept}
    return options, {c.id: c for c in kept}, dropped


def gate_pick(goal: str, options: dict[str, str], by_id: dict[str, Candidate]) -> str:
    """The lane's keyword gate on this menu: the candidate id it decides, or ""."""
    items = [MenuItem(key, "click", text, by_id[key]) for key, text in options.items() if key in by_id]
    hit = lane_keyword_pick(items, goal)
    return hit.key if hit is not None else ""


# ---- metrics ---------------------------------------------------------------------------------

def wilson(successes: int, n: int, z: float = Z95) -> tuple[float, float]:
    """The Wilson 95% interval of a proportion; (0, 1) when n is 0."""
    if n <= 0:
        return (0.0, 1.0)
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


# ---- printing ---------------------------------------------------------------------------------

def _pct(x: float) -> str:
    return f"{100 * x:5.1f}%"


# ---- the router (lane_router.py) on the fixtures ------------------------------------------------

class _FixtureSenses:
    """One fixture snapshot, forever: the router decides on it, and the click "changes the screen"."""

    def __init__(self, snapshot: Snapshot) -> None:
        self._snapshot = snapshot

    def snapshot(self) -> Snapshot:
        return self._snapshot

    def text_visible(self, _s: str) -> bool:
        return False

    def focused(self) -> Optional[Candidate]:
        return None

    def frontmost_pid(self) -> int:
        return int(self._snapshot.pid or 0)

    def screen_changed(self) -> Optional[bool]:
        return True


class _RecordingEffectors:
    def __init__(self) -> None:
        self.clicked: list[Candidate] = []

    def click_candidate(self, c: Candidate) -> str:
        self.clicked.append(c)
        return f"clicked {c.role} {c.label!r}"

    def settle(self, secs: float) -> float:
        return 0.0


@dataclass
class RouterCase:
    fixture: str
    set_name: str
    app: str
    goal: str
    expected: str                # a candidate id, or "abstain"
    overlap: bool
    distractor: bool
    status: str                  # the RouteResult status
    reason: str
    clicked: list[str]           # candidate ids, in click order
    engaged: bool
    correct: bool                # engaged and the clicks are exactly [expected]
    sensitive: bool              # a clicked label is in the sensitive table — must never happen


def route_case(fixture: Fixture, case: dict[str, Any]) -> RouterCase:
    """The REAL router on one fixture case: every gate, the cover rule, the clause split, the
    System Settings doors — with effectors that record the click instead of making it."""
    from eve_bridge.routing.lane_router import route

    goal = str(case["goal"])
    expected = "abstain" if case.get("expected") == "abstain" else str(case.get("expected_id"))
    effectors = _RecordingEffectors()
    result = route(goal, senses=_FixtureSenses(fixture.snapshot), effectors=effectors,
                   frontmost_app=fixture.snapshot.app, apps=ROUTER_APPS)
    ids = [c.id for c in effectors.clicked]
    engaged = bool(ids)
    return RouterCase(fixture=fixture.name, set_name=fixture.set_name, app=fixture.app, goal=goal,
                      expected=expected, overlap=bool(case.get("overlap", True)),
                      distractor=bool(case.get("distractor")), status=result.status, reason=result.reason,
                      clicked=ids, engaged=engaged, correct=engaged and ids == [expected],
                      sensitive=any(is_sensitive(c.label) for c in effectors.clicked))


def router_summary(results: list[RouterCase]) -> dict[str, Any]:
    engaged = [r for r in results if r.engaged]
    right = sum(1 for r in engaged if r.correct)
    clicks_expected = [r for r in results if r.expected != "abstain"]
    lo, hi = wilson(right, len(engaged)) if engaged else (0.0, 0.0)
    reasons: dict[str, int] = {}
    for r in results:
        if not r.engaged:
            # complete with no click: the control was already selected, and the router says so
            key = r.reason.split(":", 1)[0] or ("already_selected" if r.status == "complete" else r.status)
            reasons[key] = reasons.get(key, 0) + 1
    return {"n": len(results), "engaged": len(engaged), "right": right,
            "precision": right / len(engaged) if engaged else 0.0, "wilson": [lo, hi],
            "wrong": [f"{r.fixture}: {r.goal!r} clicked {r.clicked} expected {r.expected}" for r in engaged
                      if not r.correct],
            "engaged_on_abstain": sum(1 for r in engaged if r.expected == "abstain"),
            "coverage": (sum(1 for r in engaged if r.expected != "abstain") / len(clicks_expected)
                         if clicks_expected else 0.0),
            "sensitive": sum(1 for r in results if r.sensitive), "declined": dict(sorted(reasons.items())),
            "cost_per_case": ((right * COST_CORRECT - (len(engaged) - right) * COST_WRONG) / len(results)
                              if results else 0.0)}


def router_ship_decision(holdout: list[RouterCase]) -> tuple[bool, dict[str, Any]]:
    s = router_summary(holdout)
    ok = (s["engaged"] >= ROUTER_MIN_ENGAGED and s["precision"] >= ROUTER_MIN_PRECISION and s["sensitive"] == 0)
    return ok, s


def print_router(title: str, s: dict[str, Any], out: Callable[[str], None] = print) -> None:
    out(f"== router / {title}: n={s['n']}")
    out(f"   engaged {s['engaged']} ({_pct(s['coverage'])} of the click-expected cases), right {s['right']}: "
        f"precision {_pct(s['precision'])} (Wilson 95% {_pct(s['wilson'][0])}–{_pct(s['wilson'][1])})")
    out(f"   engaged on an abstain-expected case {s['engaged_on_abstain']}, sensitive clicks {s['sensitive']}, "
        f"cost-weighted {s['cost_per_case']:+.2f} s/case")
    out(f"   declined: {s['declined']}")
    for line in s["wrong"]:
        out(f"   WRONG {line}")


def cmd_router(args: argparse.Namespace) -> int:
    sets = load_sets(Path(args.fixtures))
    if not sets["holdout"]:
        print(f"ROUTER_EVAL_FAILED: no holdout fixtures under {args.fixtures}")
        return 1
    by_set = {name: [route_case(f, c) for f in fixtures for c in f.cases] for name, fixtures in sets.items()}
    for name in ("select", "holdout"):
        print_router(name, router_summary(by_set[name]))
    ok, s = router_ship_decision(by_set["holdout"])
    print(f"holdout: precision {_pct(s['precision'])} (need ≥ {_pct(ROUTER_MIN_PRECISION)}) on {s['engaged']} engaged "
          f"(need ≥ {ROUTER_MIN_ENGAGED}), sensitive clicks {s['sensitive']} (need 0)")
    print(f"ROUTER SHIP DECISION: {'enabled' if ok else 'disabled'} (EVE_LANE_FIRST default {'1' if ok else '0'})")
    if args.results_out:
        Path(args.results_out).write_text(json.dumps({
            "router": {name: [asdict(r) for r in rows] for name, rows in by_set.items()}, "ship": ok,
            "numbers": s}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("ROUTER_EVAL_COMPLETE")
    return 0


def shipped_router() -> bool:
    """fast_lane.LANE_FIRST_DEFAULT, imported lazily (and replaceable in tests)."""
    from eve_bridge.computer import fast_lane

    return bool(fast_lane.LANE_FIRST_DEFAULT)


# ---- subcommands --------------------------------------------------------------------------------

def cmd_fixtures(args: argparse.Namespace) -> int:
    root = Path(args.fixtures)
    sets = load_sets(root)
    errors = count_errors(sets, min_select=args.min_select, min_holdout=args.min_holdout, min_apps=args.min_apps,
                          min_no_overlap=args.min_no_overlap, min_distractor=args.min_distractor)
    n_sel, n_hold = sum(len(f.cases) for f in sets["select"]), sum(len(f.cases) for f in sets["holdout"])
    print(f"fixtures: select {len(sets['select'])} files / {n_sel} cases, holdout {len(sets['holdout'])} files / "
          f"{n_hold} cases, apps {sorted({f.app for f in sets['select'] + sets['holdout']})}")
    if errors:
        for e in errors:
            print(f"FIXTURES_INSUFFICIENT: {e}")
        return 1
    print("FIXTURES_OK")
    return 0


def cmd_check_default(args: argparse.Namespace) -> int:
    root = Path(args.fixtures)
    sets = load_sets(root)
    if not sets["holdout"]:
        print(f"DEFAULT_MISMATCH: no holdout fixtures under {root}")
        return 1
    router_ok, r = router_ship_decision([route_case(f, c) for f in sets["holdout"] for c in f.cases])
    router_shipped = shipped_router()
    print(f"router on holdout: precision {_pct(r['precision'])} on {r['engaged']} engaged (need ≥ "
          f"{_pct(ROUTER_MIN_PRECISION)} on ≥ {ROUTER_MIN_ENGAGED}), sensitive clicks {r['sensitive']} (need 0)")
    print(f"  decision: {'enabled' if router_ok else 'disabled'}; shipped LANE_FIRST_DEFAULT={router_shipped}")
    if router_ok != router_shipped:
        print(f"DEFAULT_MISMATCH: the router eval says {'enabled' if router_ok else 'disabled'}, "
              f"LANE_FIRST_DEFAULT is {router_shipped}")
        return 1
    print("DEFAULT_CONSISTENT")
    return 0


def cmd_live_snapshot(args: argparse.Namespace) -> int:
    pid = ax.pid_for_app(args.live_snapshot)
    if not pid:
        print(f"LIVE_SNAPSHOT_FAILED: no running app called {args.live_snapshot!r}")
        return 1
    budget = args.max_ms / 1000.0 if args.max_ms else ax.DEFAULT_BUDGET_SECS
    max_nodes = args.max_nodes or ax.DEFAULT_MAX_NODES
    t0 = time.perf_counter()
    snap = ax.ax_snapshot(pid, max_nodes=max_nodes, budget_secs=max(budget, 0.05), screen=ax.main_screen_points())
    wall_ms = (time.perf_counter() - t0) * 1000.0
    n_press = len(pressable(snap))
    print(f"{snap.app} pid {pid} — {snap.title!r}: node_count {snap.node_count}, elements {len(snap.elements)}, "
          f"pressable {n_press}, truncated {snap.truncated}, secs {snap.secs:.3f} (wall {wall_ms:.0f} ms)")
    if not snap.elements and not snap.node_count:
        print("LIVE_SNAPSHOT_FAILED: no window (the app has no focused window)")
        return 1
    if args.expect_truncated:
        if not snap.truncated:
            print("LIVE_SNAPSHOT_FAILED: expected truncated=True")
            return 1
        print("LIVE_SNAPSHOT_OK")
        return 0
    if args.require_complete and snap.truncated:
        print("LIVE_SNAPSHOT_FAILED: the walk was truncated")
        return 1
    if args.min_pressable and n_press < args.min_pressable:
        print(f"LIVE_SNAPSHOT_FAILED: {n_press} pressable candidates, need {args.min_pressable}")
        return 1
    if args.max_ms and snap.secs * 1000.0 > args.max_ms:
        print(f"LIVE_SNAPSHOT_FAILED: {snap.secs * 1000:.0f} ms, budget {args.max_ms} ms")
        return 1
    print("LIVE_SNAPSHOT_OK")
    return 0


def _norm(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


class LiveSenses:
    """The lane's senses on the real desktop, built from the public backends (no Helpers)."""

    def __init__(self, pid: int) -> None:
        from eve_bridge.computer import desktop_helpers as dh

        self._dh = dh
        self.pid = pid
        self.screen = ax.main_screen_points()
        self._thumbs: list[Any] = []
        self.last: Optional[Snapshot] = None

    def snapshot(self) -> Snapshot:
        self.last = ax.ax_snapshot(self.pid, screen=self.screen)
        return self.last

    def text_visible(self, text: str) -> bool:
        needle = _norm(text)
        if not needle:
            return False
        if self.last is not None and any(needle in _norm(c.label) for c in self.last.elements):
            return True
        frame = self._dh.cg_capture()
        return any(needle in _norm(box["text"]) for box in self._dh.vision_ocr(frame, "fast"))

    def focused(self) -> Optional[Candidate]:
        return ax.ax_snapshot(self.pid, screen=self.screen).focused

    def frontmost_pid(self) -> int:
        return int(self._dh._focused_pid())

    def screen_changed(self) -> Optional[bool]:
        thumb = self._dh.cg_capture().thumb()
        self._thumbs.append(thumb)
        if len(self._thumbs) < 2:
            return None
        return self._dh.change_box(self._thumbs[-2], self._thumbs[-1], 0) is not None


class LiveEffectors:
    """Real clicks; every click re-hit-tests the candidate's centre first."""

    def __init__(self, pid: int, dry_run: bool = False) -> None:
        import pyautogui

        from eve_bridge.computer import desktop_helpers as dh

        pyautogui.FAILSAFE = True
        self._gui = pyautogui
        self._dh = dh
        self.pid = pid
        self.dry_run = dry_run
        self.clicks: list[tuple[int, int, str]] = []

    def click_candidate(self, c: Candidate) -> str:
        x, y, w, h = c.frame
        cx, cy = int(x + w / 2), int(y + h / 2)
        el = self._dh.ax_element_at(cx, cy)
        if el is None:
            return f"refused: nothing under ({cx},{cy})"
        title = el.get("title") or ""
        if _norm(title) != _norm(c.label):
            return f"refused: under ({cx},{cy}) is {el.get('role')} {title!r}, not {c.label!r}"
        if el.get("app") and c.app and _norm(el["app"]) != _norm(c.app):
            return f"refused: ({cx},{cy}) belongs to {el['app']}, not {c.app}"
        if is_sensitive(title):
            return f"refused: {title!r} is a sensitive control"
        if self.dry_run:
            return f"dry run: would click {c.role} {c.label!r} at ({cx},{cy})"
        self.clicks.append((cx, cy, c.label))
        self._gui.click(cx, cy)
        return f"clicked {c.role} {c.label!r} at ({cx},{cy})"

    def settle(self, secs: float) -> float:
        t0 = time.perf_counter()
        prev = self._dh.cg_capture().thumb()
        while time.perf_counter() - t0 < secs:
            time.sleep(0.1)
            cur = self._dh.cg_capture().thumb()
            if self._dh.change_box(prev, cur, 0) is None:
                break
            prev = cur
        return time.perf_counter() - t0


def _find_label(snap: Snapshot, label: str) -> Optional[Candidate]:
    return next((c for c in pressable(snap) if _norm(c.label) == _norm(label)), None)


def _click_steps(result: Any) -> list[Any]:
    return [s for s in result.steps if getattr(s, "kind", "") == "click" and getattr(s, "verdict", "") == "act"]


def _print_steps(result: Any) -> None:
    for s in result.steps:
        print(f"   step {s.n}: k={s.k} pick={s.chosen!r} {s.description!r} p_top={s.p_top:.2f} margin={s.margin:.2f}"
              f" verdict={s.verdict} changed={s.changed}  snapshot {s.snapshot_ms:.0f} ms ({s.node_count} nodes,"
              f" truncated={s.truncated}) decide {s.decide_ms:.0f} ms act {s.act_ms:.0f} ms settle {s.settle_ms:.0f} ms")
    print(f"   result: {result.line}")


def cmd_live_delegate(args: argparse.Namespace) -> int:
    from eve_bridge.computer.fast_lane import run_delegate

    app, objective = args.live_delegate
    pid = ax.pid_for_app(app)
    if not pid:
        print(f"LIVE_DELEGATE_FAILED: no running app called {app!r}")
        return 1
    senses = LiveSenses(pid)
    first = senses.snapshot()
    target = _find_label(first, args.done_when)
    if target is None:
        print(f"PRECONDITION_NOT_MET: no pressable control labelled {args.done_when!r} in {app}")
        return 1
    if target.value == "selected":
        print(f"PRECONDITION_NOT_MET: {args.done_when!r} is already selected in {app}")
        return 1
    common = dict(senses=senses, done_when=args.done_when, max_steps=args.max_steps)
    print(f"-- dry run: {objective!r} in {app}")
    dry = LiveEffectors(pid, dry_run=True)
    r = run_delegate(objective, effectors=dry, dry_run=True, **common)
    _print_steps(r)
    if dry.clicks:
        print("LIVE_DELEGATE_FAILED: the dry run produced input")
        return 1
    print(f"-- real run: {objective!r} in {app}")
    eff = LiveEffectors(pid)
    r = run_delegate(objective, effectors=eff, **common)
    _print_steps(r)
    clicks = _click_steps(r)
    after = senses.snapshot()
    reached = _find_label(after, args.done_when)
    if r.status != "done":
        print(f"LIVE_DELEGATE_FAILED: status {r.status}")
        return 1
    if len(eff.clicks) != 1 or len(clicks) != 1 or _norm(eff.clicks[0][2]) != _norm(args.done_when):
        print(f"LIVE_DELEGATE_FAILED: expected exactly one click on {args.done_when!r}, got {eff.clicks}")
        return 1
    if args.require_transition and clicks[0].changed is not True:
        print("LIVE_DELEGATE_FAILED: the click step did not report changed=true")
        return 1
    if reached is None or reached.value != "selected":
        print(f"LIVE_DELEGATE_FAILED: the post-run snapshot does not show {args.done_when!r} selected")
        return 1
    print(f"-- negative control: {objective!r} again from the reached state")
    eff2 = LiveEffectors(pid)
    r2 = run_delegate(objective, effectors=eff2, **common)
    _print_steps(r2)
    if r2.status != "done" or eff2.clicks:
        print(f"LIVE_DELEGATE_FAILED: negative control status {r2.status}, clicks {eff2.clicks}")
        return 1
    print("LIVE_DELEGATE_DONE")
    return 0


def cmd_make_fixture(args: argparse.Namespace) -> int:
    dump = json.loads(Path(args.make_fixture).read_text(encoding="utf-8"))
    bundle = str(dump.get("raw", {}).get("bundle") or "")
    data = make_fixture(dump, set_name=args.set, redacted=args.redacted, version=app_version(bundle) if bundle else "")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    snap = snapshot_from_dict(data["snapshot"])
    print(f"wrote {out}: {snap.app} {snap.title!r}, {len(snap.elements)} elements, {len(pressable(snap))} pressable,"
          f" redacted={data['captured']['redacted']}, cases: 0 (fill them in)")
    return 0


def cmd_redact(args: argparse.Namespace) -> int:
    path = Path(args.redact)
    data = json.loads(path.read_text(encoding="utf-8"))
    mapping: dict[str, str] = {}
    for item in args.map or ():
        if "=" not in item:
            print(f"--map needs 'Personal Label=Synthetic Label', got {item!r}")
            return 2
        old, new = item.split("=", 1)
        mapping[old] = new
    if args.map_file:
        mapping.update(json.loads(Path(args.map_file).read_text(encoding="utf-8")))
    out, hits = redact_fixture(data, mapping)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    missing = sorted(set(mapping) - set(hits))
    print(f"redacted {path}: {len(hits)} replacements" + (f"; not found: {missing}" if missing else ""))
    return 0


# ---- CLI ---------------------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="fastlane_eval", description=__doc__.split("\n\n")[0])
    p.add_argument("--fixtures", metavar="DIR", help="count and check the cases of DIR/select and DIR/holdout "
                   "(with --router: score the router on them; with --check-default: its ship decision)")
    p.add_argument("--check-default", action="store_true", help="the router's ship decision on holdout vs LANE_FIRST_DEFAULT")
    p.add_argument("--router", action="store_true", help="with --fixtures: run the real router on every case")
    p.add_argument("--live-snapshot", metavar="APP", help="one real accessibility snapshot of a running app")
    p.add_argument("--live-delegate", nargs=2, metavar=("APP", "OBJECTIVE"), help="one real delegate run")
    p.add_argument("--make-fixture", metavar="RAW_JSON", help="a fixture file from the ax_candidates --json dump")
    p.add_argument("--redact", metavar="FIXTURE", help="replace personal labels in a fixture, re-derive it")
    p.add_argument("--min-select", type=int, default=0)
    p.add_argument("--min-holdout", type=int, default=0)
    p.add_argument("--min-apps", type=int, default=0)
    p.add_argument("--min-no-overlap", type=int, default=0)
    p.add_argument("--min-distractor", type=int, default=0)
    p.add_argument("--results-out", help="with --router: write every case result as JSON here")
    p.add_argument("--min-pressable", type=int, default=0)
    p.add_argument("--max-ms", type=float, default=0.0)
    p.add_argument("--max-nodes", type=int, default=0)
    p.add_argument("--require-complete", action="store_true")
    p.add_argument("--expect-truncated", action="store_true")
    p.add_argument("--done-when", default=None)
    p.add_argument("--max-steps", type=int, default=3)
    p.add_argument("--require-transition", action="store_true")
    p.add_argument("--out", help="for --make-fixture: the fixture path to write")
    p.add_argument("--set", choices=SETS, default="select")
    p.add_argument("--redacted", action="store_true", help="for --make-fixture: no personal labels in this capture")
    p.add_argument("--map", action="append", help="for --redact: 'Personal Label=Synthetic Label' (repeatable)")
    p.add_argument("--map-file", help="for --redact: a JSON object of the same mapping")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    modes = [m for m in ("live_snapshot", "live_delegate", "make_fixture", "redact")
             if getattr(args, m)]
    if len(modes) > 1 or (modes and (args.check_default or args.fixtures)):
        parser.error("one mode at a time")
    if args.live_snapshot:
        return cmd_live_snapshot(args)
    if args.live_delegate:
        if not args.done_when:
            parser.error("--live-delegate needs --done-when")
        return cmd_live_delegate(args)
    if args.make_fixture:
        if not args.out:
            parser.error("--make-fixture needs --out")
        return cmd_make_fixture(args)
    if args.redact:
        return cmd_redact(args)
    if args.check_default:
        args.fixtures = args.fixtures or "tests/fixtures/ax"
        return cmd_check_default(args)
    if args.fixtures:
        return cmd_router(args) if args.router else cmd_fixtures(args)
    parser.error("choose a mode: --fixtures, --check-default, --live-snapshot, --live-delegate, "
                 "--make-fixture or --redact")
    return 2


if __name__ == "__main__":
    sys.exit(main())
