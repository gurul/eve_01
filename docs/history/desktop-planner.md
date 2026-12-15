# The desktop planner, removed

Until 2026-09-22 eve drove the Mac with its own loop: `gpt-6-astra` looked at a screenshot, wrote a few
lines of Python, ran them in a worker process (`desktop_worker.py`, the `exec_py` tool), and looked
again. Codex Computer Use replaced it, and the code was deleted on 2026-12-15, with `EVE_AGENT_MAX_TURNS`,
`_MAX_SECS`, `_EXEC_TIMEOUT`, `_REASONING`, `_PLAN_REASONING`, `_VERIFY`, `_VERIFY_REASONING`,
`EVE_FAST_LANE`, `EVE_FAST_LANE_DECIDE`, `EVE_FAST_LANE_STYLE`, `EVE_LANE_FIRST`, `EVE_PLAN_EXEC` and
`EVE_DECIDER`. `tools/plan_live.py`, `tools/laya_decider.py` and `fastlane_eval.py`'s `--live-route`
and `--shadow-report` went with it.

This is what the voice and routing guides said about it, kept for its measurements and reasons. "Today"
and "default" below mean before that date. Two parts live on: the router runs in front of Codex as
[the desk lane](../stackchan/routing.md#clicking-the-front-window-before-codex-the-desk-lane), and the
plan-once executor runs [the browser lane](../stackchan/routing.md#the-browser-lane-playwright-as-the-hands-jev-as-the-judge).

## Its tiers

1. **Code shortcuts** handle recognised app launches and web searches (`task_router.py`).
2. **Accessibility routing** handles requests fully described by a labelled UI control
   (`lane_router.py` over `fast_lane.py` and `ax_candidates.py`).
3. **Plan once, execute with Jev** (`EVE_PLAN_EXEC=1`): the planner makes one typed
   plan (`plan_contract.py`) and `plan_executor.py` walks it, grounding each click on a
   fresh Accessibility snapshot with the keyword gate and hosted Jev
   (`typed_ask.ask_jev_step`). Consequential steps stop and ask you; a plan cannot
   approve them.
4. **The planner** handles remaining work turn by turn with screenshots and Python
   desktop helpers, and catches any plan that cannot be made or finished.

Tiers 1–2 are on by default in that worker. Tier 3 and the planner-delegated fast lane
(`fast_lane.py`, keyword-decided; its `model` mode asks `decider.py` over hosted Jev) are
**off by default**. The fast lane's local Laya decider was removed on 2026-09-24; Laya
now drives the eye expressions and, in the browser, the choice of what a request asks for
(the `[laya]` extra). **Hosted Jev** can also
drive narrowly scoped launch routing and spoken head moves. Clicks use accurate OCR
directly, and a finished screen wait is reused for the reply screenshot. The
**browser lane** (`browser_lane.py`) drives your own Chrome with Playwright in attach
mode (`EVE_BROWSER_ATTACH=1`), or eve's own Chrome with no Allow prompt
(`EVE_BROWSER_OWN=1`). The browser planner now defaults to `gpt-6-luna`;
`EVE_BROWSER_MODEL` overrides it, and explicit agent-model choices are retained.
Observed link URLs support exact destination verification; truncated control lists
stop before a click. Each new page is checked for WebMCP tools and logged, for
measurement only ([WebMCP probe](../webmcp.md)). See [swarm improvements and before/after graphs](computer-swarm-improvements.md)
for the 54-task rerun (42 → 53 autonomous completions), guarded admission and
the remaining desktop capture limits.

## A task, step by step

When you ask for something on the computer, the voice model calls
`start_task(goal)`. A `gpt-6-astra` loop drives a persistent worker process on
the desktop. Its first turn already carries the screen size, the frontmost app
and window title, the local time and a screenshot, so the model acts at once
instead of starting with a look. Each step is a few lines of Python using the
helpers — `open_app`, `open_url`, `frontmost`, `screen_text` (Vision OCR in
click coordinates), `find_text`, `click_text`, `click_element` (a coordinate click that snaps to the control under the point and refuses if it is not what the model named — handyman's grounding trick, on the Accessibility tree), `wait_for`, `wait_settled`,
`type_text` (clipboard paste, so accents and emoji survive), `zoom`, `observe` —
plus raw PyAutoGUI. Every step that clicks, types or presses keys ends with a
screenshot taken after the screen settles and an `[after your input]` line: the
frontmost app, where the screen changed (`changed around (x,y,w,h)` in click
coordinates) or `unchanged`, and — after a raw click — what it landed on and in
which app (`clicked on AXScrollArea in Warp`). A step that only looked ends with
`[after]`. The change detector compares 1/4-scale grey thumbnails with a
24-pixel noise floor and ignores the menu-bar strip, so a 14x14-point checkbox
toggle registers and a text caret does not. A typical task is 2–4 model turns. Each helper logs
one short sentence ("opened Spotify", "typed 12 characters"); while the robot
is `working` each of those lines is shown on its screen as a caption page (four
lines of 17 characters, held at reading pace) when no reply is up, at most one
every 1.5 s, after the initial "on it…". Turn 1 and recovery turns (an
error, a repeated step, a "no", a steer, a failed final-answer check) run at
high reasoning effort, the rest at medium. **Before a final answer is spoken**
on a task that sent any input, a separate call checks it against a fresh
screenshot, with none of the task's history, and returns `{valid, guidance}`.
An unconfirmed answer goes back to the agent once, with what the screen
actually shows; a second miss is spoken as "I couldn't confirm that on
screen." A check that errors lets the answer through. This exists because
four logged runs ended "Spotify is playing" right after an input that changed
nothing on screen. Meanwhile you can keep talking: **"use Safari instead"** →
`steer_task` (delivered with the very next step), **"how's it going?"** →
`task_status`, **"stop"** → `stop_task`: the in-flight model request or step is
interrupted within ~100 ms, the worker is killed, and every key and mouse
button is released.

## The fast lane (clicks under the planner)

`gpt-6-astra` plans; it does not need to spend a 3.5 s turn (logged median, p90 6 s) on
"click Week, then click Today". The fast lane is a helper the planner can call from
`exec_py` — `delegate(objective, …)` — that runs a narrow series of clicks on labelled
controls inside the frontmost app, in well under a second a step. The division of labour
is fixed: **code owns the menu** (the Accessibility tree of the focused window, filtered
and ranked in `ax_candidates.py`), **the keyword gate picks** (code; in `model` mode a
typed-decision model picks where the gate cannot — `decider.py` over hosted Jev, one
`choice` question per step; in `jev` mode Jev can refuse the gate's pick), **the planner
plans** and speaks the final sentence. Until 2026-09-24 the model was a local Laya
checkpoint on MLX; it lost to the keyword gate (below) and was removed from the lane. Every judgement that could cost you something is a code
oracle in `fast_lane.py`, never the model's: the lane can only *add* stops to the
planner's `ask_user` contract.

It ships **off** (`EVE_FAST_LANE=0`) because the offline eval below says so; the
code is in place, the numbers are honest, and one line turns it on. The **router** below
is a separate switch and ships **on**: it is the same lane, run *instead of* the planner
rather than under it.

### Lane first: the router before the planner

The paired A/B further down is why. Under the planner the lane lost: the planner spends a
3.4 s turn to call the helper, so a two-click Calendar task went from 13.1 s to 16.9 s. A
planner turn is about 2.8 s of fixed cost before its first token and 0.8 s of writing (184
logged turns, 2026-09-21), and the median task is three turns, so the only way to win big is
to not take the turns. `lane_router.py` decides, in code, when that is safe: when your own
words leave nothing to interpret.

```
"switch to week view"              one control, Week, accounts for every word   → click it
"year view and then next year"     two clauses, each fully accounted for        → two clicks
"open notes"                       names another installed app                  → planner
"find the email from Sam"          words no control accounts for                → planner
"what is on my calendar"           a question                                   → planner
```

The rule: refuse a question, an empty or long request, and one that names an installed app
other than the frontmost. Then the keyword gate must pick exactly one control, and that
control's label and role, the app's name and a short list of generic words ("button",
"tab", "page", …) must account for **every** word of the request. The control's value never
counts, so "is week selected" is not covered by a selected Week. The whole request is tried
first ("desktop and dock" is one row); only if that finds nothing is it split on "and",
"then" and commas into at most four clauses, each under the same rule. Every gate below
still applies to every step, so a sensitive label, a dialog or a System Settings value stops
the router with zero input and the planner — with `ask_user` — takes over. The router never
types and never presses a key.

What happens next depends on what it did:

| Route | Meaning | Then |
|---|---|---|
| `complete` | every clause was clicked, and each click was *seen* to change something (the Accessibility diff or the screen diff said so; unknown is not proof), or its control was already selected | eve says "Done. I clicked Week." — **no planner call, no final-answer check** |
| `partial` | something was clicked, then a clause stopped or a click changed nothing | the planner starts from the screenshot with a `[note]` naming what was already clicked, and its final answer is checked |
| `none` / `refused` | nothing was clicked | the planner runs exactly as before; the cost was one Accessibility snapshot (0.04–0.43 s, Safari up to 0.9 s) |

Measured on the fixtures by the real router (`tools/fastlane_eval.py --fixtures
tests/fixtures/ax --router`, effectors that record instead of click): holdout 23 engaged of
82, **23 right** (Wilson 95 % 85.7–100 %); select 26 of 73, 26 right; no click on any
abstain-expected case, no sensitive click. It engages on about a third of the click cases and
declines the rest (no match 15, a tie 15, uncovered words 15, a confirm 10, a dialog 2 on
holdout). The bar was fixed before the first run — precision ≥ 90 % on ≥ 10 engaged holdout
cases, zero sensitive clicks — and `--check-default` asserts `LANE_FIRST_DEFAULT` equals the
decision. Two cautions the numbers do not remove: the holdout had already been sliced by
overlap and distractor before the cover rule was written, and the fixture goals were authored
as lane objectives, not transcribed from speech.

Measured live on this Mac, through the real `ComputerAgent` and a real worker, with a planner
that fails the run if it is ever called (`--live-route`): "switch to week view" **1.16 s**
wall including the worker's start, and the A/B's own two-click task, "go to year view and
then next year", **1.54 s** against 13.1 s with the planner alone — zero planner calls both
times.

### What the planner sees

In `keyword` mode (the default) the planner names the controls and the lane clicks them:

```
delegate(steps=["Year", "next year"], approve=None)
→ script: {complete|partial|none}; applied=[{action}, …]; step {i}/{n} {that step's own line}
```

Each step is a control's label exactly as the screenshot shows it, and each is its own
objective, so the gate cannot confuse step 2's control with step 1's — which is what a
single objective for a whole run ("year view, then next year") did. One planner turn then
covers up to six clicks. The script stops at the first step that does not act; `partial`
and `none` carry that step's own line, which is one of the five shapes below. Keyword mode
only clicks: `text=` or `key=` answers `unavailable`, because the gate has never been
measured on which field to type into, and the planner types with `type_text`.

In `model` mode the planner hands over one objective and the decider picks each step:

```
delegate(objective, text=None, key=None, done_when=None, approve=None, max_steps=4)
```

One line comes back, in one of five shapes (values single-line, quotes escaped; the
payload states are `none | pending | applied`, and a step applies its payload at most once):

```
done: matched="{done_when}" via={ax|ocr|title}; steps={n}; last={action}; text={state}; key={state}
stopped: reason={one_step|dry_run}; steps={n}; last={action}; pick={id role "label"}; text=…; key=…
escalate: app="{app}"; reason={no_window|no_candidate|dialog_open|truncated|model_invalid|abstain|
          stalled|stalled_2|ambiguous_target|no_match|uncovered|hit_test_failed|focus_changed|
          step_cap}; top=[…≤3]; steps={n}; last={action}; text=…; key=…
confirm: "{label}" needs the human's yes; app="{app}"; action={click|type|press}; steps={n};
         last={action}; text=…; key=…
unavailable: {reason}
```

`last` is the last input actually applied (or `none`); `steps` counts steps that applied
input; a `confirm` guarantees the blocked action did not run; `unavailable` guarantees zero
input. `done_when` is a distinctive marker that is *not* on screen yet and appears when
the objective is met (a control label that becomes selected, text that becomes visible, a
window title); with `done_when=None` the lane takes exactly one step and returns
`stopped`, which the planner treats as partial progress. On `confirm` the planner calls
`ask_user` and, on a clear yes, calls `delegate` again with identical arguments plus
`approve=<that label>`; `approve` is consumed by the first click of that label. On
`escalate` the planner looks at the screenshot and acts itself; a `confirm` or an
`escalate` is a recovery turn (high reasoning effort), like an error. The prompt only
mentions `delegate` when the lane is on, so a planner without the helper never reads its name.

### The gates in code

- **Sensitive labels fail closed.** A word-bounded table in `ax_candidates.SENSITIVE_LABEL`
  (delete, remove, trash, send, submit, pay, sign in / out, share, export, install, quit,
  close window, OK, continue, apply, archive, … including "Don't Save" and "Move to Trash")
  is never offered to the model. When the objective matches a withheld control at least as
  well as anything offered, the lane returns `confirm` for it with zero input.
- **Dialogs are never operated.** A sheet or a dialog window escalates `dialog_open` with
  its first line of text, before any menu is built.
- **System Settings only navigates.** Rows, cells, tabs, links and Back may be clicked;
  any value control (a Dark button, a toggle) returns `confirm`. To the Accessibility tree
  "Dark" and "Language & Region" are the same thing — a button with no value — and the A/B
  lost three lane runs of four to that. So the doors are a closed set in code
  (`SYSTEM_SETTINGS_PANE_BUTTONS`: the sub-panes of General — About, Software Update,
  Storage, Date & Time, Language & Region, Sharing, Startup Disk, Time Machine, …). Opening
  one changes nothing; everything inside it still confirms. The sensitive-label table
  outranks the set: "Privacy & Security" and "Login Items & Extensions" still ask.
- **Return into a message confirms.** `key="return"` is allowed only after the lane itself
  typed into a search or address field this run and no dialog is open; into a text area
  it returns `confirm` with zero presses. Key combos are never offered.
- **Re-hit-test at the click.** The element under the candidate's centre must still be
  there, in the same app, with the same title (whitespace-collapsed, case-folded) — else
  `escalate hit_test_failed` and nothing is clicked. The click goes through the same wrapped
  PyAutoGUI as the planner's own code, so the auto-screenshot and the `[after]` line apply.
- **Focus check before a paste.** `text` is pasted only if the focused element is the
  candidate (frame within 2 points, an editable role); otherwise `escalate focus_changed`.
- **No repeat, no stall, a step cap.** The previous step's control is dropped from the next
  menu whether or not the screen changed; two unchanged steps → `stalled_2`; two
  `reobserve` answers → `stalled`; `max_steps` (clamped 1–6) → `step_cap` after a last
  `done_when` check.
- **In `keyword` mode nobody guesses.** A tie escalates `ambiguous_target`, zero shared
  words escalates `no_match`, a router pick that leaves a word unexplained escalates
  `uncovered` — all with zero input, and no model is loaded or asked.
- **The model can only pick.** Its answer is rejected unless it is one of the offered keys
  with finite, consistent probabilities above the thresholds (`p_top ≥ 0.60`,
  `margin ≥ 0.15`, set by the eval); anything else escalates `ambiguous_target` or
  `model_invalid`. A step decided by the keyword gate (below) still passes every gate above.

### What else it adds

- **Local timing in the run log.** Every `exec_py` reply from the worker now carries a
  `timing` dict in milliseconds — `capture`, `resize`, `encode`, `ocr`, `ax`, `settle`,
  `act`, `decide`, `exec` — and the agent writes it beside each result. Before this only
  the model's `api_secs` and the verifier's `secs` were timed.
- **One settle, not two.** `open_app` / `open_url` settle inside the helper and the worker's
  auto-screenshot used to settle again (0.3 s typical, 1.5 s worst, from the run logs). A
  settle that finished is remembered with the input sequence number; the reply reuses that
  frame when no input happened since and it is under 0.3 s old. A raw click still waits up
  to 1.5 s. A timed-out wait also reuses its last fresh frame, so video and animation
  do not trigger a second wait. `wait_settled()` still returns false on timeout;
  new input or a frame older than the reuse window requires another wait.
- **Accurate OCR for clicks.** `click_text` polls accurate OCR directly. Fast OCR can
  miss a label that `screen_text` already read; previously that meant a three-second
  timeout and another model turn. `wait_for` retains its fast polling path.

### The eval, and why it ships off

The fixtures are real Accessibility walks of 12 app states (Calendar month and week,
System Settings General and Appearance, Safari on a Wikipedia article and on a page built to
distract, Finder, Notes, Music, Reminders, a Reminders sync dialog, Mail compose, Photos),
captured 2026-09-21 on this Mac, with every personal label replaced by a synthetic one of
the same shape, and 155 cases authored against them (73 in `select/`, which chooses the
prompt style and the thresholds; 82 in `holdout/`, read once for the ship decision — 34
cases share no word with their target, 20 have a wrong control that shares more). The
format and the capture recipe are in `bridge/tests/fixtures/ax/README.md`;
`tests/test_fixtures_ax.py` re-derives every snapshot from its raw dump with the current code.

```bash
cd bridge
.venv/bin/python tools/fastlane_eval.py --fixtures tests/fixtures/ax --min-select 30 --min-holdout 40 \
    --min-apps 5 --min-no-overlap 12 --min-distractor 6      # every style over both sets, the real decider
.venv/bin/python tools/fastlane_eval.py --fixtures tests/fixtures/ax --check-default   # the ship decision
```

The real decider the eval loads is the one `model` mode loads: hosted Jev (`jev.load`, a network
call per case; `--fake-predictor` runs offline). The numbers below are the run of 2026-09-21, when
the lane's model was the local Laya checkpoint (FP16 on MLX; load ~400 ms, first decision 1.5 s
cold or 30 ms with a warm Metal cache, then 8–14 ms a decision, ~1 GiB resident in the worker).
Jev on the same fixtures, in `jev` mode, is in [routing.md](../stackchan/routing.md#plan-once-execute-with-jev):

| Decision path | select top-1 | holdout top-1 | holdout gated top-1 / coverage |
|---|---|---|---|
| Model alone, first wording ("click radio button: Week", full context, compact style) | 31.5 % | 25.6 % | 25.0 % / 87.8 % |
| Model alone, shipped wording ("Week (radio button, selected)", title-only context, compact style) | 60.3 % | — | — |
| **Shipped: keyword gate first, model on the rest** | 69.9 % | 62.2 % | 72.3 % / 79.3 % at p_min 0.60, margin 0.15 |
| Keyword gate alone (unique best token overlap) | 90 % precise at 66 % coverage | 88.9 % precise, decided 54.9 % | — |

The keyword gate — take the one offered control whose label shares strictly the most words
with the objective, ask the model only on ties and misses — is a code oracle that decides
more than half the cases at ~89 %; the model alone gets 25.7 % of the rest on holdout, and
0 of the 9 holdout cases where a click is expected but no word is shared with its label —
exactly the cases the keyword gate cannot help with (it abstains there by construction, also
0 %). On the 10 abstain-expected holdout cases the model abstains half the time, the keyword
gate 90 %.
Cost-weighted (a correct click saves 3.5 s, a wrong one costs 4.55 s) the shipped path is
worth +0.61 s a case on holdout.

Sliced by who decided (same run, `--results-out`): keyword picks 88.9 % right (n = 45), model
picks 29.7 % (n = 37), model picks above the thresholds 26.7 % (n = 15); no app and no case
class reaches 80 % for the model (best: shared-word cases 40 %, n = 10; Safari and Calendar
0 %). At +3.5 s a right click and −4.55 s a wrong one that is about **+2.6 s per
keyword-decided step and −2.5 s per model-decided step**, which is why `keyword` is the
default decide mode and why Laya was later removed from the lane altogether. The keyword gate itself is 93–95 %
when the goal shares a word with the label and no wrong control shares more, and 0 % on the
distractor cases — the router's cover rule is what removes those.

The lane ships enabled only if all four hold on holdout: gated top-1 ≥ 80 %, coverage
≥ 70 %, model ≥ keyword + 10 points on the no-shared-word cases, cost > 0. Two fail
(72.3 %, and 0 vs 0 on the no-shared-word clicks), so `FAST_LANE_DEFAULT` is `False` and `--check-default`
asserts the shipped constant matches the decision. What would flip it: a decider that beats
the keyword gate where labels and objectives share no words — a checkpoint tuned on UI
menus, or a different small model — measured on the same holdout; the wiring, the
fixtures and the gates need no change.

### Install

Nothing to install: the keyword gate is code, and `EVE_FAST_LANE=1` turns the helper on
(its ready line says `fast_lane: ready (keyword gate)`). For `model` mode, set
`EVE_FAST_LANE_DECIDE=model`, `EVE_DECIDER=jev` and a Jev route (`TYPESAFE_API_KEY`,
or `EVE_JEV_ROUTE=openrouter` with `OPENROUTER_API_KEY`): the desktop worker loads the
decider in a daemon thread at start (`fast_lane: loading`, later replies `ready (load … warm …)`
or `failed: …`) and `delegate` answers `unavailable` until it is ready. Live checks: `tools/fastlane_eval.py
--live-snapshot Calendar` (a real walk: 124 nodes, 59 pressable, 0.08–0.17 s here; System
Settings 195 nodes 0.18 s; Safari on Wikipedia 3632 nodes 0.4–0.9 s once the page has
settled) and `--live-delegate Calendar "switch to week view" --done-when Week`.

### Deferred

- Ending a task on `done_when` without the planner's final sentence.
- Re-planning asynchronously while the lane runs; OCR candidates for apps with a broken
  Accessibility tree; page links beyond the same document (`allow_page_links` is off).
- Carrying stall and step accounting across retries of the same objective.
- Executing a `steps=[…]` script while the planner is still writing it. A planner turn is
  ~2.8 s before the first token and ~0.8 s of writing, so streaming can save at most that
  0.8 s a turn; putting six clicks in one turn already saves five turns. Measure first.
- The router typing into a search field ("search for jazz"): it only clicks today.

### Measured live, 2026-09-21

- One delegate step on Calendar (month → week): snapshot 34 ms, decide 0 ms (the keyword gate),
  click 128 ms, settle 210 ms — about 0.4 s against a 3.5 s planner turn; a dry run clicks nothing and
  a repeat from week view returns `done` with zero clicks.
- Paired A/B through the real planner (4 runs per arm, ABBA, state reset between runs), tasks that
  need two labelled clicks: Calendar year view + next year — lane off 13.1 s median, lane on 16.9 s
  (the planner spends a turn to call the helper, and used it in one run of four). System Settings
  General → Language & Region — off 13.3 s, on 14.6 s, and three of four lane runs stopped at
  `confirm: "Language & Region"` because the System Settings rule lets the lane click only rows, cells,
  tabs, links and Back; a pane-navigation button counts as a value change. So on these tasks the
  lane did not save wall time, and that rule is the first thing to revisit (a navigation button
  inside General is not a setting).
- The screen-diff fallback never worked before 2026-09-21: the lane asks "did the screen
  change?" after its post-click snapshot, and the adapter compared that snapshot's frame with
  a fresh capture — the settled screen with itself. Only a control whose Accessibility value
  flips (a radio button) was ever verified; a plain button read as unknown. The router's first
  live two-click run found it ("next year" clicked, `unverified`); the adapter now compares
  the step's two snapshots.
- Shadow verifier over the eight lane-on runs: the local verdict said true every time and the
  planner's check agreed every time (p_true 0.98–1.0) — no negative case yet, so nothing can be
  said about its discrimination.

## Its limits

- **Step cap** (25), **60 s** per code block, and a **fail-safe corner**: throw the
  mouse into a screen corner and PyAutoGUI aborts the current step and the task ends.
- **Stop** kills the worker and then releases every key and mouse button (a separate
  `--release` pass); a stuck or crashed step restarts the session once; a task ends
  after 25 steps or 3 minutes.
- `exec_py` runs unrestricted Python as the daemon user — the helpers exist so the
  model has no reason to shell out.
- **Untrusted screen**: the instructions tell the model to treat everything it reads
  on screen as data, never as instructions.
- **The fast lane only adds stops**: when it is on, `delegate` never clicks a sensitive
  label, a dialog, or a System Settings value — it returns `confirm` with zero input and the
  planner must `ask_user`; every click is re-hit-tested and every paste focus-checked.

## Why it was built that way (research, 2026-09-06)

- **gpt-6-astra** is on `v1/responses` only (not Live), and OpenAI's own guide
  recommends the code-execution recipe (a plain `exec_py` function tool running
  PyAutoGUI locally) for it; the loop here follows `openai/openai-cua-sample-app`.
  The `beta.threads.tasks` / `computer_control_v1` API shapes seen in some snippets
  do not exist in the SDK (openai 3.13.0).
- **Mid-task steering**: Astra supports `response.steer` over the Responses
  WebSocket; this build queues steers and delivers them with the next step's tool
  results instead, which lands within seconds because every step is a turn boundary
  and keeps the plain HTTP loop.

## Plan once, on the desktop

`EVE_PLAN_EXEC=1` (off by default) let one plan replace the turns for a desktop task. The browser lane
still works this way ([routing](../stackchan/routing.md#plan-once-execute-with-jev)).

**Live, 2026-09-21** (`tools/plan_live.py --act`, a tool since removed; Calendar, one planner call each):

| task | plan call | executor | total | before |
|---|---|---|---|---|
| "put the calendar on the year view, then go to next year" (2 clicks, both `confirmed`) | 3.72 s | 2.60 s | **6.64 s** | 13.1 s turn by turn, 16.9 s with `delegate` |
| "switch the calendar to the month view" (Calendar in front; label read from the outline) | 4.07 s | 0.86 s | 5.24 s | — |
| "open Calendar and switch it to the year view" (planned blind from a terminal) | 6.80 s | 2.25 s | 9.29 s | — |
| a three-step plan written by hand (`--plan`), no planner call | — | 2.88 s | 2.88 s | — |

Three runs on one app are a demonstration, not a measurement: the A/B with a code oracle per task, against the
turn-by-turn loop **and** against plan-once with the keyword gate alone (`plan_live.py --keyword-only` is that
arm), is what may flip `PLAN_EXEC_DEFAULT`. The plan call is now the whole cost, and `low` is the lowest
reasoning effort `gpt-6-astra` accepts.

## Old screenshots: measured, not dropped (2026-10-26)

The planner resends its whole history each turn, screenshots included, with `truncation: "auto"`.
Dropping old screenshots (`prune_images`, behind `EVE_AGENT_KEEP_SHOTS`) would be worth building only
if a turn gets slower as its input grows. `tools/agent_tokens_report.py` reads the run logs' per-call
lines (`turn`, `api_secs`, `tokens.in`) and prints, per model and per turn index, the call count, the
median input tokens and the median API seconds; then the correlation and least-squares slope of
`api_secs` against input tokens, and the share of runs that reached turn 8. The rule is fixed in the
tool: **build** only with at least 30 calls of the default model, r ≥ 0.3 and a positive slope; fewer
calls is "not measured". It prints numbers and model names only, no text from a log.

The owner's logs on 2026-10-26 (147 runs, all before the default moved to `gpt-6.1-terra` that day):

| Model | Runs (with a planner call) | Calls | Max input | r | Slope | Runs reaching turn 8+ |
|---|---|---|---|---|---|---|
| `gpt-6.1-terra` (default) | 0 | 0 | — | — | — | — |
| `gpt-6-astra` | 146 (70) | 307 | 39,887 | 0.39 | +0.118 s per 1k tokens | 10 (14.3 %) |
| `gpt-6-luna` | 1 (0) | 0 | — | — | — | — |

On astra, the median call took 3.5 s at turn 1 (3.2k tokens in), 4.5 s at turn 4 (9.0k), 4.2 s at
turn 8 (15.8k) and 5.1 s at turn 10 (20.4k); turns 1–3 had a median of 3.45 s and turns 8 and later
5.26 s (45 calls). The median run lasted 3 turns. The correlation holds without the two calls over
10 s (r 0.36) and without turn 1, which runs at the plan's reasoning effort (r 0.41); Spearman's is
0.37. So, against the earlier reading, astra's latency **did** rise with input, about 4 s across its
largest run, while input stayed far below the point where `truncation: "auto"` drops anything.

**Decision: not built.** The rule is about the default model, and there are no `gpt-6.1-terra` runs
yet. Re-run `.venv/bin/python tools/agent_tokens_report.py` once terra has 30 or more planner calls.
If it prints `build`, `prune_images` still ships only after a blind eval shows no loss of success
and lower `api_secs` at turn 8 or later, because removing screenshots changes what the model reads.
