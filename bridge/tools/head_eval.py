#!/usr/bin/env python3
"""Could a typed-decision model (or plain code) pick eve's head pose, instead of the backend?

Today "hey eve, look left" goes voice → gpt-6-astra backend → `move_head(yaw, pitch, relative)`:
about 3.2 s from the end of the words to the head moving (daemon log, 2026-09-20 16:42). The pose
is a closed set, so this scores two cheaper ways to pick it on the same utterances
(tests/fixtures/routes/head_moves.json, written by an author who saw no code):

    rule   a keyword parser, microseconds, nothing leaves the Mac
    jev    TypeSafe's hosted model, 200–400 ms, the utterance leaves the Mac

    .venv/bin/python tools/head_eval.py                 # the rule
    .venv/bin/python tools/head_eval.py --model jev      # asked in its own idiom (typed_ask.py), cut-offs fitted

Jev is scored honestly: the utterances are split in two by position (even = calibration, odd =
test); the model's cut-offs are fitted on the calibration half (typed_ask.fit_gates, zero false moves
allowed) and every number printed as "test" comes from the half the cut-offs never saw.

Two numbers matter. `false moves`: a "none" utterance ("scroll down", "look up the weather", "I feel
down today") that got a pose — the head twitching at ordinary speech is the failure nobody forgives.
`pose accuracy`: of the real pose commands, how many got exactly the right pose. Below its cut-offs
Jev abstains, and an abstention is "none" (the backend then decides as today).
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

DATA = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "routes" / "head_moves.json"

HEAD_VERB = re.compile(r"\b(look|turn|face|tilt|pan|swivel|rotate|point|nod|head|eyes|gaze|glance|peek|swing)\b")
NOT_HEAD = re.compile(
    r"\b(scroll|volume|window|tab|tabs|swipe|page|brightness|maps|street|list|click|menu|screen|cursor|arrow|song|track|"
    r"music|video|file|folder|app|browser|zoom|slide|line|column|row|feel|feeling|looking up|things are)\b|"
    r"\blook(?:ing)? (?:at|for|around|into|through|like|up (?:the|that|this|a|an|how|what|who|where|my|some)\b)|"
    r"\b(?:what|where|who|why|how|which|do you|can you see|did you)\b.*\b(?:see|is|are)\b|\bfind\b|\bscan\b|\bstop\b|\bcancel\b")
BIT = re.compile(r"\b(a bit|a little|little|slightly|a touch|a hair|a tad|a smidge|tiny bit|just a|bit more|nudge)\b")
FAR = re.compile(r"\b(all the way|as far as|fully|hard|far|max|maximum|completely|extreme)\b")


def rule(text: str) -> str:
    """A pose from keywords, or "none". Untuned: written before the dataset was seen."""
    t = " " + " ".join(re.findall(r"[a-z']+", text.casefold())) + " "
    if NOT_HEAD.search(t):
        return "none"
    words = t.split()
    if not HEAD_VERB.search(t) and len(words) > 4:
        return "none"
    if re.search(r"\b(ceiling|straight up)\b", t):
        return "ceiling"
    if re.search(r"\b(desk|table)\b", t):
        return "desk"
    if re.search(r"\b(at me|face me|facing me|eyes front|straight ahead|cent(?:er|re)|come back|forward|front|back here)\b", t):
        return "center"
    found = [d for d in ("left", "right", "up", "down") if re.search(rf"\b{d}(?:wards?)?\b", t)]
    if len(found) != 1:
        return "none"
    d = found[0]
    if BIT.search(t):
        return f"bit_{d}"
    if FAR.search(t) and d in ("left", "right"):
        return f"far_{d}"
    return d


def raw_predict():
    """The model's own predict(state, questions), with nothing of ours wrapped round it."""
    from eve_bridge.core.envfile import load_env_file

    load_env_file()
    import os

    from eve_bridge.models import jev

    url, key, model = jev.route_config(os.environ)
    return jev.make_predict(url, key, model, timeout_s=8.0)


def report(title: str, cases: list[dict], got: list[str], ms: list[float], show: bool, conf: Optional[list[float]] = None) -> None:
    poses = [(c, g) for c, g in zip(cases, got, strict=True) if c["label"] != "none"]
    nones = [(c, g) for c, g in zip(cases, got, strict=True) if c["label"] == "none"]
    right = sum(1 for c, g in poses if g == c["label"])
    wrong = sum(1 for c, g in poses if g not in (c["label"], "none"))
    messy = [(c, g) for c, g in poses if c.get("messy")]
    false_moves = [c["text"] for c, g in nones if g != "none"]
    print(f"== head pose / {title}: n={len(cases)} ({len(poses)} pose commands, {len(nones)} none)")
    print(f"   pose accuracy {100 * right / max(1, len(poses)):5.1f}%  (right {right}, wrong pose {wrong}, "
          f"left to the backend {len(poses) - right - wrong})")
    print(f"   messy speech  {100 * sum(1 for c, g in messy if g == c['label']) / max(1, len(messy)):5.1f}%  (n={len(messy)})")
    print(f"   false moves   {len(false_moves)} of {len(nones)} none utterances "
          f"({100 * len(false_moves) / max(1, len(nones)):.1f}%)")
    if ms:
        print(f"   latency ms    p50 {statistics.median(ms):.1f}  p95 {sorted(ms)[int(0.95 * (len(ms) - 1))]:.1f}")
    for text in false_moves[:8]:
        print(f"   FALSE MOVE {text!r}")
    if show:
        for c, g in zip(cases, got, strict=True):
            if g != c["label"]:
                print(f"   miss  {c['text']!r}: said {g}, truth {c['label']}")


def main(argv: Optional[list[str]] = None) -> int:
    from eve_bridge.models import typed_ask as ta

    p = argparse.ArgumentParser(prog="head_eval", description=__doc__.split("\n\n")[0])
    p.add_argument("--model", choices=("jev",))
    p.add_argument("--data", default=str(DATA))
    p.add_argument("--show", action="store_true", help="print every miss")
    args = p.parse_args(argv)
    cases = json.loads(Path(args.data).read_text(encoding="utf-8"))["cases"]
    if not args.model:
        t0 = time.perf_counter()
        got = [rule(c["text"]) for c in cases]
        each = (time.perf_counter() - t0) * 1000.0 / len(cases)
        report("rule (keywords, untuned)", cases, got, [each] * len(cases), args.show)
    else:
        predict = raw_predict()
        answers = [ta.ask_jev_head(predict, c["text"], time.perf_counter) for c in cases]
        errors = sum(1 for a in answers if a.error)
        calib = list(range(0, len(cases), 2))
        test = list(range(1, len(cases), 2))
        gates = ta.fit_gates([answers[i] for i in calib], [cases[i]["label"] for i in calib])
        print(f"protocol for {args.model}: {ta.describe(ta.JEV_HEAD_QUESTIONS)}")
        print(f"cut-offs fitted on the {len(calib)} calibration utterances (zero false moves allowed): "
              f"gate ≥ {gates.gate:.2f}, direction ≥ {gates.direction:.2f}; model errors {errors}")
        report(f"{args.model}, NATIVE protocol / calibration half", [cases[i] for i in calib],
               [gates.decide(answers[i]) for i in calib], [], False)
        report(f"{args.model}, NATIVE protocol / TEST half (unseen by the cut-offs)", [cases[i] for i in test],
               [gates.decide(answers[i]) for i in test], [answers[i].ms for i in test], args.show)
    print("HEAD_EVAL_COMPLETE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
