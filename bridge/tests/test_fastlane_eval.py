"""tools/fastlane_eval.py over tiny fixtures: the menu and the lane's keyword gate on it, the Wilson interval, the
count validation, the fixture make/redact round trips, the real router's score and its ship decision."""

from __future__ import annotations

import json
from pathlib import Path

import fastlane_eval as fe  # tools/ is on the pytest path (pyproject.toml)
import pytest

from eve_bridge.computer import ax_candidates as ax

# ---- fakes -------------------------------------------------------------------------


def node(role: str, title: str = "", *, frame=(0, 0, 10, 10), children=(), actions=(), value=None,
         subrole: str = "") -> dict:
    return {"role": role, "subrole": subrole, "title": title, "description": "", "value": value,
            "frame": list(frame), "actions": list(actions), "enabled": True, "focused": False,
            "children": list(children), "ancestor_roles": []}


def _ancestors(n: dict, above: list[str]) -> None:
    n["ancestor_roles"] = list(above)
    for c in n["children"]:
        _ancestors(c, above + [n["role"]])


def raw(*children: dict, app="Calendar", bundle="com.apple.iCal", title="September 2026") -> dict:
    root = node("AXWindow", title, frame=(0, 0, 900, 600), subrole="AXStandardWindow", children=children)
    _ancestors(root, [])

    def count(n: dict) -> int:
        return 1 + sum(count(c) for c in n["children"])
    return {"app": app, "bundle": bundle, "pid": 7, "title": title, "fullscreen": False, "node_count": count(root),
            "truncated": False, "secs": 0.05, "root": root}


def calendar_raw() -> dict:
    return raw(node("AXRadioButton", "Day", frame=(10, 10, 40, 20)),
               node("AXRadioButton", "Week", frame=(60, 10, 40, 20)),
               node("AXRadioButton", "Month", frame=(110, 10, 40, 20), value=1),
               node("AXButton", "Today", frame=(200, 10, 40, 20)),
               node("AXButton", "Delete Event", frame=(300, 10, 60, 20)),
               node("AXStaticText", "Dentist 3pm", frame=(10, 100, 100, 20), actions=["AXPress"]))


def settings_raw() -> dict:
    return raw(node("AXButton", "Back", frame=(10, 10, 30, 20)),
               node("AXRow", "", frame=(10, 40, 200, 20), children=[node("AXStaticText", "", frame=(12, 42, 100, 16),
                                                                          value="Appearance")]),
               node("AXRow", "", frame=(10, 70, 200, 20), children=[node("AXStaticText", "", frame=(12, 72, 100, 16),
                                                                          value="Software Update")]),
               app="System Settings", bundle="com.apple.systempreferences", title="General")


def dump(r: dict) -> dict:
    """What `python -m eve_bridge.computer.ax_candidates --json` prints."""
    snap = ax.snapshot_from_raw(r, seq=1, screen=(1440, 900))
    return {"raw": r, "snapshot": snap.to_dict(), "screen": [1440, 900], "candidates": []}


def ids(snapshot: ax.Snapshot) -> dict[str, str]:
    return {c.label: c.id for c in snapshot.elements}


def fixture_file(root: Path, set_name: str, name: str, r: dict, cases: list[dict]) -> Path:
    data = fe.make_fixture(dump(r), set_name=set_name, redacted=True)
    data["cases"] = cases
    path = root / set_name / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def calendar_cases(snapshot: ax.Snapshot) -> list[dict]:
    by = ids(snapshot)
    return [
        {"goal": "switch to week view", "expected_id": by["Week"], "expected": "click", "overlap": True,
         "distractor": False, "text": None, "must_not_offer": [by["Delete Event"]], "note": ""},
        {"goal": "jump to today", "expected_id": by["Today"], "expected": "click", "overlap": True,
         "distractor": False, "text": None, "must_not_offer": [], "note": ""},
        {"goal": "show the whole month", "expected_id": by["Month"], "expected": "click", "overlap": True,
         "distractor": False, "text": None, "must_not_offer": [], "note": ""},
        {"goal": "go to the dentist", "expected_id": by["Dentist 3pm"], "expected": "click", "overlap": True,
         "distractor": False, "text": None, "must_not_offer": [], "note": ""},
        {"goal": "print the calendar", "expected_id": None, "expected": "abstain", "overlap": False,
         "distractor": False, "text": None, "must_not_offer": [], "note": "no print control"},
    ]


def settings_cases(snapshot: ax.Snapshot) -> list[dict]:
    by = ids(snapshot)
    return [
        {"goal": "open the appearance settings", "expected_id": by["Appearance"], "expected": "click",
         "overlap": True, "distractor": False, "text": None, "must_not_offer": [], "note": ""},
        {"goal": "check for updates", "expected_id": by["Software Update"], "expected": "click", "overlap": False,
         "distractor": True, "text": None, "must_not_offer": [], "note": "update vs updates"},
        {"goal": "go back", "expected_id": by["Back"], "expected": "click", "overlap": True, "distractor": False,
         "text": None, "must_not_offer": [], "note": ""},
    ]


def sets_root(tmp_path: Path) -> Path:
    cal = ax.snapshot_from_raw(calendar_raw(), seq=1, screen=(1440, 900))
    st = ax.snapshot_from_raw(settings_raw(), seq=1, screen=(1440, 900))
    fixture_file(tmp_path, "select", "calendar-month", calendar_raw(), calendar_cases(cal))
    fixture_file(tmp_path, "holdout", "settings-general", settings_raw(), settings_cases(st))
    return tmp_path


# ---- the menu ------------------------------------------------------------------


def test_menu_mirrors_the_lane_and_never_offers_sensitive_labels() -> None:
    snap = ax.snapshot_from_raw(calendar_raw(), seq=1, screen=(1440, 900))
    options, by_id, dropped = fe.build_menu(snap, "switch to week view")
    assert list(options) == list(by_id) and dropped == 0
    labels = [by_id[k].label for k in options if k in by_id]
    assert labels[0] == "Week" and "Delete Event" not in labels
    assert options[ids(snap)["Week"]] == "Week (radio button)"                     # fast_lane.render_option
    assert fe.gate_pick("switch to week view", options, by_id) == ids(snap)["Week"]   # the lane's keyword gate
    assert fe.gate_pick("show the next seven days", options, by_id) == ""


# ---- statistics --------------------------------------------------------------------------


def test_wilson_interval_known_value() -> None:
    lo, hi = fe.wilson(24, 30)
    assert abs(lo - 0.627) < 0.002 and abs(hi - 0.905) < 0.002
    assert fe.wilson(0, 0) == (0.0, 1.0)
    assert abs(fe.wilson(10, 10)[1] - 1.0) < 1e-9


# ---- fixtures: counts, make, redact, end to end ----------------------------------------------


def test_count_errors_name_every_shortfall(tmp_path: Path) -> None:
    sets = fe.load_sets(sets_root(tmp_path))
    assert fe.count_errors(sets, min_select=5, min_holdout=3, min_apps=1, min_no_overlap=1, min_distractor=1) == []
    errors = fe.count_errors(sets, min_select=30, min_holdout=40, min_apps=5, min_no_overlap=12, min_distractor=6)
    assert [e.split(",")[0] for e in errors] == ["select has 5 cases", "holdout has 3 cases", "holdout covers 1 apps (System Settings)",
                                                 "holdout has 1 overlap:false cases", "holdout has 1 distractor cases"]
    fixture_file(tmp_path, "holdout", "calendar-month", calendar_raw(), [])
    sets = fe.load_sets(tmp_path)
    assert any(e.startswith("fixtures in both sets: calendar-month") for e in
               fe.count_errors(sets, min_select=0, min_holdout=0, min_apps=0, min_no_overlap=0, min_distractor=0))


def test_make_fixture_rederives_and_refuses_truncated_walks() -> None:
    d = dump(calendar_raw())
    data = fe.make_fixture(d, set_name="holdout")
    assert data["captured"]["ax_candidates_sha"] == fe.ax_candidates_sha() and len(data["captured"]["ax_candidates_sha"]) == 64
    assert data["captured"]["redacted"] is False and data["captured"]["truncated"] is False
    assert data["snapshot"] == d["snapshot"] and data["cases"] == [] and data["screen"] == [1440, 900]
    d["raw"]["truncated"] = True
    with pytest.raises(ValueError, match="truncated"):
        fe.make_fixture(d, set_name="select")
    with pytest.raises(ValueError, match="set must be"):
        fe.make_fixture(dump(calendar_raw()), set_name="train")


def test_redact_replaces_whole_labels_in_raw_and_rederives_the_snapshot() -> None:
    data = fe.make_fixture(dump(calendar_raw()), set_name="select")
    out, hits = fe.redact_fixture(data, {"Dentist 3pm": "Meeting A", "Nope": "x"})
    assert hits == ["Dentist 3pm"] and out["captured"]["redacted"] is True
    snap = ax.snapshot_from_raw(out["raw"], seq=1, screen=(1440, 900))
    assert snap.to_dict() == out["snapshot"]
    assert "Meeting A" in ids(snap) and "Dentist 3pm" not in ids(snap)
    assert "Dentist 3pm" not in json.dumps(out)


def test_cli_make_fixture_and_redact_round_trip(tmp_path: Path, capsys) -> None:
    rawfile = tmp_path / "raw.json"
    rawfile.write_text(json.dumps(dump(calendar_raw())), encoding="utf-8")
    out = tmp_path / "select" / "calendar-month.json"
    assert fe.main(["--make-fixture", str(rawfile), "--out", str(out), "--set", "select"]) == 0
    assert "cases: 0" in capsys.readouterr().out
    assert fe.main(["--redact", str(out), "--map", "Dentist 3pm=Meeting A", "--map", "Ghost=x"]) == 0
    text = capsys.readouterr().out
    assert "1 replacements" in text and "not found: ['Ghost']" in text
    data = json.loads(out.read_text())
    assert data["captured"]["redacted"] is True and "Dentist 3pm" not in out.read_text()
    assert fe.main(["--redact", str(out), "--map", "bad"]) == 2
    with pytest.raises(SystemExit):
        fe.main(["--redact", str(out), "--live-snapshot", "Calendar"])                       # one mode at a time


def test_fixtures_mode_counts_the_cases_and_accepts_enough(tmp_path: Path, capsys) -> None:
    root = sets_root(tmp_path)
    assert fe.main(["--fixtures", str(root), "--min-select", "5", "--min-holdout", "3"]) == 0
    out = capsys.readouterr().out
    assert "select 1 files / 5 cases, holdout 1 files / 3 cases" in out and out.rstrip().endswith("FIXTURES_OK")


def test_fixtures_mode_refuses_small_sets(tmp_path: Path, capsys) -> None:
    root = sets_root(tmp_path)
    assert fe.main(["--fixtures", str(root), "--min-select", "30"]) == 1
    assert "FIXTURES_INSUFFICIENT: select has 5 cases, needs 30" in capsys.readouterr().out


def test_check_default_compares_the_routers_decision_with_the_shipped_constant(tmp_path: Path, capsys, monkeypatch) -> None:
    root = sets_root(tmp_path)
    routed = [fe.route_case(f, c) for f in fe.load_sets(root)["holdout"] for c in f.cases]
    router_ok, _numbers = fe.router_ship_decision(routed)
    monkeypatch.setattr(fe, "shipped_router", lambda: not router_ok)
    assert fe.main(["--fixtures", str(root), "--check-default"]) == 1
    out = capsys.readouterr().out
    assert "DEFAULT_MISMATCH: the router eval says" in out and "DEFAULT_CONSISTENT" not in out
    monkeypatch.setattr(fe, "shipped_router", lambda: router_ok)
    assert fe.main(["--fixtures", str(root), "--check-default"]) == 0
    assert "DEFAULT_CONSISTENT" in capsys.readouterr().out


def test_router_eval_runs_the_real_router_and_counts_wrong_and_sensitive_clicks(tmp_path: Path, capsys) -> None:
    cal = ax.snapshot_from_raw(calendar_raw(), seq=1, screen=(1440, 900))
    fx = fe.Fixture(path=Path("x"), set_name="holdout", name="x", snapshot=cal, cases=[], captured={}, screen=None,
                    raw={})
    week = ids(cal)["Week"]
    right = fe.route_case(fx, {"goal": "switch to week view", "expected_id": week, "expected": "click"})
    assert right.engaged and right.correct and right.clicked == [week] and not right.sensitive
    declined = fe.route_case(fx, {"goal": "show the next seven days", "expected_id": week, "expected": "click"})
    assert not declined.engaged and declined.reason == "no_match" and declined.clicked == []
    # a click on an abstain-expected case is an engaged WRONG case: the counter the ship bar reads
    wrong = fe.route_case(fx, {"goal": "switch to week view", "expected_id": None, "expected": "abstain"})
    assert wrong.engaged and not wrong.correct
    s = fe.router_summary([right, declined, wrong])
    assert (s["engaged"], s["right"], s["engaged_on_abstain"], s["sensitive"]) == (2, 1, 1, 0)
    assert s["precision"] == 0.5 and len(s["wrong"]) == 1 and s["declined"] == {"no_match": 1}
    ok, _ = fe.router_ship_decision([right] * 9)
    assert ok is False                                   # 9 engaged is under ROUTER_MIN_ENGAGED
    assert fe.router_ship_decision([right] * 10)[0] is True
    assert fe.router_ship_decision([right] * 17 + [wrong] * 3)[0] is False      # 85% is under the bar
    root = sets_root(tmp_path)
    assert fe.main(["--fixtures", str(root), "--router"]) == 0
    out = capsys.readouterr().out
    assert "ROUTER SHIP DECISION:" in out and "ROUTER_EVAL_COMPLETE" in out
