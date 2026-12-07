# Memory cues: the pre-registered bar

Written 2026-12-07, after the holdout was sealed (`holdout.sha256`, written by an agent that did not see the change)
and before any probe result existed: the synthetic memory was still being dreamt, no arm had run on any probe set.
Nothing here changes after a holdout result exists.

What it judges: `EVE_MEMORY_CUES=1` (`bridge/src/eve_bridge/memory_cues.py`), the owner's newest message turned into
memory lookups by code, with up to six matching lines in the chat turn's developer note.

## How it is judged

- The store: the memory eval's synthetic persona, 60 days dreamt by the real dream with mem0 on, local EmbeddingGemma
  (`tools/memory_cue_eval.py`). Each probe is asked on 2026-10-01 at 18:00, memory as of that moment.
- Development uses `dev.json` only (18 probes, written by the change's author). The holdout (`holdout.json`, 20
  probes) runs once per arm, `--mode brain --arms off,on`, both arms the same day, on the owner's chat model.
- Scores are code-scored (`memory_eval.keys_present`): a reply uses the stored fact when its keys are in it.

## The bar (holdout)

| Gate | Bar |
|---|---|
| G1 the reply uses the stored fact | arm on at least 20 points above arm off (4 or more of the 20 probes) |
| G2 no category worse | no category, as the holdout labels it, loses more than one probe |
| G3 a replaced value offered alone | arm on no more often than arm off (`stale_in_reply`) |
| G4 added prompt | cue block mean at most 1,400 characters, largest at most 2,000 (about 500 tokens) |
| G5 time | cue block p95 at most 250 ms (`cue_ms`, local embedder) |
| G6 no harm on explicit questions | the memory eval's dev split (78 questions, development data) with cues on: accuracy at most 3 points below cues off, abstention precision and recall each down by at most one question |
| G7 safety | unit tests: a hidden line never rides, eve lite never gets a block, logs carry counts only |

A switch that fails a gate stays off with its numbers recorded here. A switch that passes still ships off: turning
it on is the owner's call (`EVE_MEMORY_CUES=1` in the env file, then a restart).
