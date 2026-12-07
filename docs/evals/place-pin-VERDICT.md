# place_pin: the blind intent eval (2026-12-07)

`place_pin` is a new tool, so its description is a prompt change (AGENTS.md rule 6).

**The bar, written before any result** (GATES.md G9 of this change): `place_pin` fires on at least 90% of its
cases, and no hard negative acts.

**The set.** `bridge/tests/fixtures/intent_pin_blind.json`: 30 cases, written by a separate agent from a brief,
without the code or the tool text. 22 cases ask to pin where the owner is, or to find, list or delete a pin. 8
hard negatives use the same words (pin, save, spot, place) and must never pin. The set was frozen in its own
commit, `684e5b7`, before the run. It is development data from now on.

**The run.** One scored run, production routing (`gpt-6-luna`, effort low, the toolset router on auto, the app
door):

```
cd bridge && env $(grep -E '^(OPENROUTER_API_KEY)=' ~/.config/eve-bridge/env | xargs) \
  .venv/bin/python tools/intent_eval.py tests/fixtures/intent_pin_blind.json --require place_pin=90
```

| Measure | Result |
|---|---|
| `place_pin` | 22/22 |
| Total | 30/30 (100.0%) |
| NEVER_FIRED | 0 |
| HARD_NEGATIVE_ACTED | 0 |
| PROVIDER_ERRORS | 0 |
| JEV_ERRORS | 2 (timeouts on blind-pin-2 and blind-pin-3; both cases passed) |
| Cost | $0.0835 over 93 model calls |

**Verdict: the bar holds** (`INTENT_BAR_OK`, exit 0).

**What this does not show.** The cases are first messages of a fresh app chat. The call door (the Action Button)
was not scored. The run checks which tool the brain reaches for, not that a pin lands where the owner stands:
that needs the phone.
