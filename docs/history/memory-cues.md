# Memory cues, tried and removed

Built 2026-12-07, off by default, removed 2026-12-15: replies improved by 5 points and the bar was 20. The code,
the probes and the runs are in git before that date (`memory_cues.py`, `memory_cue_eval.py`). What follows is the
guide as it stood, then the bar.

## How it worked

Owner, 2026-12-07, pasted research on how ChatGPT, Gemini and Claude keep memory: a write path that distils facts
after a turn, a profile in every prompt, and a read path that turns the incoming message itself into a memory query,
so "Hey, I want to go to a restaurant" pulls the diet and the favourite places with no question about them. eve had
the first two (the dream, the profile). Its read path was only `memory_search`, which the brain calls when it
decides to: a fact that is not on the profile page reaches the reply only through that choice.

`EVE_MEMORY_CUES=1` adds the read path, in code, with no model call (`memory_cues.py`, `Memory.cues`):

1. **Terms.** The message's words, less the common ones ("owner", "asked", "said" among them), cut to short stems
   ("allergic" meets "allergies", "drive" meets "driving"). A time word becomes the weekday it implies on the owner's
   04:00 day: "tonight" is today's weekday, "tomorrow" the next, "weekend" Saturday and Sunday, so "every Thursday"
   meets "tonight" on a Thursday. An implied weekday counts half a term; a weekday the message names counts whole.
2. **Cue expansion.** A message about a topic also asks for what usually bears on it (`memory_cues.TOPICS`, plain
   words, no names): food asks for allergies, diet and favourite places; getting around for driving, the licence, the
   bike and the bus; trips for flights and hotels; money for the budget; school for exams and office hours.
3. **Records.** A fact line scores by the terms it shares; every fact of a record whose id or aliases the message
   names scores more (an entity query). A line needs one whole term to be a candidate. A long fact shows only its
   sentences that hold a term. A fact the dream marked "(until …)" is history and is left out.
4. **Journals.** The dream's day pages of the last 30 days (`records/days/`, their "What happened" and "Plans"
   lines) score the same way: they keep what was done and said, where the records keep what is true now.
   `memory_search` does not read them.
5. **mem0.** One search with the message as written, waited for at most 0.6 s (`MEM0_WAIT_SECS`); a memory scoring
   under 0.30 is dropped (`memory_search` keeps 0.25 for a search the brain asked for).
6. **Score.** Relevance plus a quarter of recency plus a quarter of importance, after Generative Agents
   (arXiv:2304.03442, section 4.1). Relevance is a term score over 3 (records, journals) or a meaning score over 0.5
   (mem0), at most 1. Recency halves every 30 days from the day a line was said or changed. Importance is the store:
   a record fact 1, a journal line or a mem0 memory 0.5.
7. **The newer of two wins.** mem0 2.2.1 only adds (its extraction is additive: no update, no delete), so a price that
   changed is in it twice. Of two lines about one thing (most of the shorter one's telling words and a third of the
   longer one's shared; numbers, weekdays, months and words like "moved" do not count), the older goes, and so does
   one older than a line the profile page holds. On one day, a record line outranks a repeat from a journal or mem0;
   two record lines of one day both stay. A line the profile page already holds, and a line the owner hid, are left
   out.
8. At most 6 lines and 900 characters, under one paragraph saying they were found by code, that most may not
   matter, to use one only where it changes the reply, not to list them back or raise a private matter, a code or a
   number unasked, and that the newer date holds.

The block rides the turn's developer note (`telegram._think`), after the history, so the cached prefix is untouched.
It is computed on a thread while the rest of the turn is built; the turn waits at most 1 s for it and goes on
without it. It is in the chat and the app chat (both are `telegram._think`), never in a rundown, and never in eve
lite (`profile.is_lite()`; `EVE_MEMORY_CUES` is in `profile.LITE_CLASSIFIED`). The voice's own brains do not read it
yet. The lines go to the chat model as the profile does; the log says `memory cues: N candidates (R records, J
journal, M meanings) → L lines in T ms`, never a word.

**Measured, 2026-12-07** (`bridge/tools/memory_cue_eval.py`): the memory eval's synthetic persona, 60 days dreamt
by the real dream with mem0 on and the local EmbeddingGemma, each probe a message that needs a stored fact without
asking for it, sent on 2026-10-01 at 18:00 to the chat model eve uses, code-scored. The bar was written before any
result (`bridge/tests/fixtures/memory_cues/BAR.md`); the holdout's 20 probes were written by an agent that did not
see the change, and ran once per arm.

| Off → on | dev, 18 probes (2 runs, the mean) | holdout, 20 probes (1 run) |
|---|---|---|
| the fact in the model's first request | 66.7% → 88.9% | 55.0% → 90.0% |
| the reply uses the fact | 80.6% → 86.1% | 85.0% → 90.0% |
| the brain called `memory_search` | 69.4% → 47.2% | 85.0% → 70.0% |
| an older value offered alone | 0 → 0 | 0 → 0 |
| input tokens a turn, mean | 11,613 → 11,355 | 12,903 → 11,500 |
| the cue block | mean 1,184 characters, largest 1,410, p95 34 ms | mean 1,167, largest 1,409, p95 29 ms |

The read path does what the research says: the fact reaches the model with no tool call in 90% of the holdout's
turns instead of 55%. The reply gains 5 points, one probe, against the bar's 20, because eve's chat brain already
calls `memory_search` on most such messages and finds the fact there. Gate G1 failed, so the switch stays off. On
the memory eval's dev split (78 direct questions, one run per arm) the cues did no harm: accuracy 91.0% → 97.4%,
abstention precision 75.0% → 85.7%, recall 100% both, `memory_search` calls 62 → 32, input tokens a turn 10,962 →
8,995. What it buys when on is fewer search rounds and fewer input tokens; turning it on is the owner's call.

## Memory cues: the pre-registered bar

Written 2026-12-07, after the holdout was sealed (`holdout.sha256`, written by an agent that did not see the change)
and before any probe result existed: the synthetic memory was still being dreamt, no arm had run on any probe set.
Nothing here changes after a holdout result exists.

What it judges: `EVE_MEMORY_CUES=1` (`bridge/src/eve_bridge/memory_cues.py`), the owner's newest message turned into
memory lookups by code, with up to six matching lines in the chat turn's developer note.

### How it is judged

- The store: the memory eval's synthetic persona, 60 days dreamt by the real dream with mem0 on, local EmbeddingGemma
  (`tools/memory_cue_eval.py`). Each probe is asked on 2026-10-01 at 18:00, memory as of that moment.
- Development uses `dev.json` only (18 probes, written by the change's author). The holdout (`holdout.json`, 20
  probes) runs once per arm, `--mode brain --arms off,on`, both arms the same day, on the owner's chat model.
- Scores are code-scored (`memory_eval.keys_present`): a reply uses the stored fact when its keys are in it.

### The bar (holdout)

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

### Result, 2026-12-07 (the change frozen at commit 913c8ca; each arm once on the holdout)

| Gate | Off | On | Verdict |
|---|---|---|---|
| G1 the reply uses the stored fact | 85.0% (17/20) | 90.0% (18/20) | **fails**: +5 points, the bar is +20 |
| G2 no category worse | | no category lost a probe | passes |
| G3 a replaced value offered alone | 0 of 20 | 0 of 20 | passes |
| G4 added prompt | | mean 1,167 characters, largest 1,409 | passes |
| G5 time | | p95 29.4 ms | passes |
| G6 the memory eval's dev split | accuracy 91.0%; abstention precision 75.0%, recall 100% | accuracy 97.4%; precision 85.7%, recall 100% | passes |
| G7 safety | | `tests/test_memory_cues.py`, 26 passed | passes |

Also measured on the holdout: the fact in the model's first request 55.0% → 90.0%; the brain called `memory_search`
85.0% → 70.0%; mean input tokens a turn 12,903 → 11,500. Why G1 failed: the chat brain already searched on 17 of the
20 messages and found the fact; the cues gained two probes where it did not search (h05, h14) and lost one where the
reply left out the date (h16).

`EVE_MEMORY_CUES` stays off.

The runs' rows (ids, booleans and counts, no words) are in `results/`: `holdout_brain.json`, `holdout_retrieval.json`,
`memory_eval_dev_regression.json`, and the final code's dev runs `dev_brain_1.json`, `dev_brain_2.json`,
`dev_retrieval.json`.
