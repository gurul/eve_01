# Gates: pins and a lighter tracker in Movement

OWNS: bridge/tools/intent_eval.py, bridge/tests/fixtures/intent_pin_blind.json, bridge/src/eve_bridge/apps/places.py, bridge/src/eve_bridge/apps/movement.py, bridge/src/eve_bridge/apps/phone_location.py, bridge/src/eve_bridge/core/tool_gate.py, bridge/tests/**, ios/EveLink/App/**, ios/EveLink/Shared/**, ios/EveLink/Tests/**, ios/EveLink/tools/fake_link.py, docs/**, README.md, GATES.md

Scope: the owner, 2026-12-07: "can u make it so that location is tracked when app is opened or when i ask a location to be saved", then "maybe I'm at a cool place, and I don't really know the location. I don't want to go through Google Maps and save it to Notes ... this entire system of pinning locations and also a lightweight form of tracking, so it's not very battery-intensive and it still kind of does the job when it needs to." So: (1) pins. The owner saves where they are with one press in Movement or by asking eve; the phone takes one sharp fix for it; the Mac keeps the pin with a name, an address and a map link; Movement draws the pins; eve lists, finds and forgets them. (2) Light tracking, the default, records the path only while Eve Link is open. With the app closed it takes only the moves and visits iOS reports, and runs no location session. Precise keeps the continuous path. The ledger this replaces (Updates) is at 51fcf2c.

- [x] G1: The pins store, the tool and the Movement sheet's pin actions pass their tests, with the rest of places, movement, phone location and the tool gate.
  CHECK: cd bridge && .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_places.py tests/test_movement.py tests/test_phone_location.py tests/test_tool_gate_coverage.py tests/test_app_registry.py tests/test_link_chat.py && echo PIN_TESTS_OK
  EXPECT: PIN_TESTS_OK
  EVIDENCE: exit=0; shell=/bin/sh; cwd=<repo>; path=0f6284dab85b/18 entries; output=422 passed in 7.41s | PIN_TESTS_OK

- [x] G2: The pin tests exist and each one runs (a count, measured, not a constant: at least 8 tests whose name has "pin").
  CHECK: cd bridge && .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_places.py tests/test_movement.py -k pin | python3 -c "import re,sys; t=sys.stdin.read(); m=re.search(r'(\d+) passed', t); n=int(m.group(1)) if m else 0; print(t[-200:]); sys.exit(0 if n >= 8 and 'failed' not in t else 1)" && echo PIN_COUNT_OK
  EXPECT: PIN_COUNT_OK
  EVIDENCE: exit=0; shell=/bin/sh; cwd=<repo>; path=0f6284dab85b/18 entries; output=15 passed, 58 deselected in 0.11s | PIN_COUNT_OK

- [x] G3: The bridge's full test suite passes. Two files are left out: test_computer_protocol_eval.py and test_computer_swarm_verify.py cannot be imported in this worktree's venv (no matplotlib), and this change touches neither.
  CHECK: bridge/.venv/bin/python -m pytest -q -p no:cacheprovider -n auto bridge/tests --ignore=bridge/tests/test_computer_protocol_eval.py --ignore=bridge/tests/test_computer_swarm_verify.py && echo BRIDGE_TESTS_OK
  EXPECT: BRIDGE_TESTS_OK
  EVIDENCE: exit=0; shell=/bin/sh; cwd=<repo>; path=0f6284dab85b/18 entries; output=9777 passed, 40 skipped, 2 xfailed in 203.79s (0:03:23) | BRIDGE_TESTS_OK

- [x] G4: Lint is clean on every Python file this change touches. (The whole tree has 11 errors in files this change does not touch, on origin/main too: learning/store.py, obsbot.py and 9 test files. ios/EveLink/tools/fake_link.py has one more, on a line this change does not touch.)
  CHECK: cd bridge && uv run ruff check src/eve_bridge/apps/places.py src/eve_bridge/apps/movement.py src/eve_bridge/apps/phone_location.py src/eve_bridge/core/tool_gate.py tests/test_places.py tests/test_movement.py tests/test_app_registry.py tests/test_tool_gate_coverage.py tools/intent_eval.py && echo LINT_OK
  EXPECT: LINT_OK
  EVIDENCE: exit=0; shell=/bin/sh; cwd=<repo>; path=0f6284dab85b/18 entries; output=All checks passed! | LINT_OK

- [x] G5: The app's logic tests pass on the Mac, including the light plan (no session with the app closed), the sharp-fix choice, the pin queue and the pins in the sheet's answer.
  CHECK: sh ios/EveLink/Tests/run.sh && echo APP_TESTS_OK
  EXPECT: APP_TESTS_OK
  EVIDENCE: exit=0; shell=/bin/sh; cwd=<repo>; path=0f6284dab85b/18 entries; output=FACE_OK | APP_TESTS_OK

- [x] G6: The app builds for the iPhone.
  CHECK: sh ios/EveLink/build.sh && echo APP_BUILD_OK
  EXPECT: APP_BUILD_OK
  EVIDENCE: exit=0; shell=/bin/sh; cwd=<repo>; path=0f6284dab85b/18 entries; output=2026-12-07 15:29:18.010 xcodebuild[13631:33065249] [MT] IDERunDestination: Supported platforms for the buildables in the current scheme is empty. | 2026-12-07 15:29:18.019 xcodebuild[13631:33065249] [MT] IDESchemeActionsInvocationRecord: De

- [x] G7: The docs and the README say what the code does: the pin tool, the sheet's pin actions and the light mode. Every name the check looks for is in the doc that owns it.
  CHECK: python3 -c "import sys; need={'docs/places.md':['place_pin','pins'],'docs/movement.md':['\"pin\"','\"unpin\"','Pin this spot'],'docs/phone-location.md':['place_pin','while Eve Link is open'],'README.md':['pin']}; bad=[(f,w) for f,ws in need.items() for w in ws if w not in open(f).read()]; print(bad or 'DOCS_OK'); sys.exit(1 if bad else 0)"
  EXPECT: DOCS_OK
  EVIDENCE: exit=0; shell=/bin/sh; cwd=<repo>; path=0f6284dab85b/18 entries; output=DOCS_OK

- [x] G8: No personal data or token-shaped strings in the diff (the repo is public). Positive control: the same patterns find a planted address in a string.
  CHECK: git diff origin/main | python3 -c "import re,sys; pats=[r'@gmail\.com', r'/Users/[a-z]', r'Bearer [A-Za-z0-9_-]{20,}', r'[a-z0-9]+(-[a-z0-9]+){2,}\.trycloudflare\.com', r'sk-[A-Za-z0-9]{20,}', r'ghp_[A-Za-z0-9]{20,}']; assert any(re.search(p, 'x@gmail' + '.com') for p in pats); d=sys.stdin.read(); bad=[p for p in pats if re.search(p, d)]; print(bad or 'DIFF_CLEAN'); sys.exit(1 if bad else 0)"
  EXPECT: DIFF_CLEAN
  EVIDENCE: exit=0; shell=/bin/sh; cwd=<repo>; run by hand on the staged diff after the checker's own evidence lines (they carried the working directory) were cut to <repo>; before that cut the check failed on that path, which is the positive control on real data; output=DIFF_CLEAN

- [x] G9: place_pin is a prompt change (AGENTS.md rule 6): the intent eval, real chat model and production routing, on a BLIND set written by a separate agent from a brief, without the code or the tool text (frozen in 684e5b7 before the run). Bar, written before any result: place_pin fires on at least 90% of its cases, and no hard negative acts. Manual, because an arm is scored once: a second run of the command would be a second score.
  EVIDENCE: manual, 2026-12-07, one scored run (docs/evals/place-pin-VERDICT.md): place_pin 22/22; TOTAL 30/30 (100.0%); NEVER_FIRED 0; HARD_NEGATIVE_ACTED 0; PROVIDER_ERRORS 0; JEV_ERRORS 2 (timeouts, both cases passed); $0.0835 over 93 model calls; INTENT_BAR_OK, exit 0. The call door was not scored.

- [x] G10: In the simulator, the Movement sheet shows the Pin button, a pin on the map and the pin's row, with nothing cut off or overlapping. Screenshots before and after.
  EVIDENCE: manual, 2026-12-07, iPhone 18 Pro simulator against tools/fake_link.py, three screenshots read: before (51fcf2c: Pause tracking as the main button, no pins), after (Pin this spot, two pin marks with names on the map, the pins menu, Light / Precise with the pause button, the Light line), after with -evePin YES (the pin's row: name, time and address, note, Open in Maps, Delete). Nothing is cut off or overlaps. Not seen: the name question, the delete confirmation, a real pin from the simulator's location.

- [ ] G11: On the owner's iPhone: Pin this spot saves where the phone is, "save this place" to eve makes a pin, and with the app closed in Light mode iOS shows no location session.
  EVIDENCE: pending
