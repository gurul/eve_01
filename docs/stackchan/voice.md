# "hey eve" — voice and computer control

**Computer tasks** go to Codex Computer Use: `start_task`, in voice and text, runs
`codex_computer.py` over the Codex app-server protocol and its installed `cua_repl.js`
plugin ([integration and limits](../codex-computer-use/README.md),
[how a task is routed](routing.md#how-a-computer-task-is-routed-now)).

**Wake word (2026-10-10):** the owner does not use one. Since the rename the
default phrase is "hey eve", and the shipped spotter does not hear it in the
real-model tests (`bridge/tests/test_ears.py`, marked strict xfail). Talk
through Eve Link or the Voice PE button instead.

Say **"hey eve"** and the robot listens. Ask it to do something on your Mac and
it does it — opens the mail, finds a file, fills a form — talking back while it
works, taking corrections mid-task, stopping on "stop". The robot is not the one
pressing the keys; the bridge daemon on the Mac is. The robot acts the part.

```
Mac microphone ─24 kHz─▶ ears.py ─── sherpa-onnx keyword spotter ("hey eve")
                            │                       │ wake
                            │ subscribe()           ▼
                            └──────▶ voice_agent.py ── gpt-live-1 (full duplex, Live API WebSocket)
                                          │ delegates every decision needing a tool to
                                          ▼
                                    Responses backend (gpt-6-astra) ── tools: start_task / steer_task /
                                          │   stop_task / task_status / answer_question / go_explore /
                                          │   end_conversation
                                          ▼
                                    codex_computer.py ── Codex app-server, installed cua_repl.js

daemon ─{"cmd":"agent","state":…}─▶ robot: wake · listening · thinking · speaking · working · asking · done · error
```

## What happens, step by step

1. **Wake.** While the robot is connected the daemon keeps one microphone stream open
   and runs every 100 ms block through a streaming keyword spotter. The mic closes
   when the robot drops off the cable and opens again when it is back
   (`EVE_MIC_ALWAYS=1` keeps it open from boot). `eve-bridge mic off`, or
   the *Microphone* switch in the menu-bar app, closes it for good until you turn it
   back on; `eve-bridge mic` says what it is doing right now. On "hey eve" the robot's head comes up
   with a chirp (`wake`) and a conversation opens. A wake is ignored while a
   conversation is already open.
2. **Talk.** A Live session (`gpt-live-1`) hears the same microphone. The model is
   full duplex — it listens while it speaks and does its own turn-taking, so there is
   no VAD to configure. It answers chit-chat itself and delegates anything needing a
   tool to a Responses backend (`gpt-6-astra`) that owns the tools: the seven for tasks,
   exploring and ending, plus `look`, `move_head`, `look_around`, `find`, `take_photo` and
   `set_sound` ([vision.md](vision.md)), `web_search` (Perplexity through OpenRouter, off without an OpenRouter key), and `think_hard`. The voice is
   the receptionist: a question that needs today's facts (weather, a score, a price) is
   delegated and the backend searches the web itself, server-side; a genuinely hard
   question (maths, code, logic, a plan) goes through `think_hard` to `think.py` — one
   Responses call at `high` effort with web search, up to 90 s — while the voice says
   "let me check" and keeps listening. The backend picks the cheapest thing that answers,
   in order: itself, web search, `think_hard`, and only then `start_task` — computer use
   is the last resort, for a request the Mac itself must carry out or show, never for a
   question (owner request 2026-09-10; a six-phrase routing probe against the real backend
   put every question on the cheap path and every Mac request on `start_task`).
   gpt-live-1 takes no images, so a small image model
   (`gpt-6-luna`) describes the camera and keeps the newest view; nothing is pushed to
   the voice, which reads a view only through `look` when you ask what it sees. Every
   finished turn of yours is also checked for
   "go away" and "mute" in any words (`intent.py`): a goodbye closes the conversation once
   eve's own goodbye has been said, and mute silences every sound while the head and
   lights keep moving.
   **eve does not speak through the Mac**: gpt-live-1 has no text-only mode, so the
   daemon reads `session.output_transcript.delta` and never plays the audio it is
   sent. Each reply is shown as pages of 4 lines x 17 characters in
   large type under its eyes (the eyes move up to make room); page 0 fills word by
   word as the model writes, every page stays up for its character count at
   12 characters/second (2 s minimum), the last page 6-10 s, and the robot
   beep-boops once per page (`CHIRP_TALK`). Pages are timed by the bridge
   (`caption_pager.py`), not by the model's writing speed; a follow-up reply queues
   behind the page on screen; talking over it clears it. The robot faces you while
   `listening`, glances aside for `thinking`, bobs while `speaking` (until the last
   page has been held). `EVE_VOICE_OUTPUT=audio` brings back a
   spoken voice through the Mac speaker; that path is **half-duplex** (the mic is
   not forwarded while eve talks plus 0.4 s, because the Mac mic hears the Mac
   speaker and eve answered its own greeting in a loop on the bench).
3. **Work.** When you ask for something on the computer, the voice model calls
   `start_task(goal)`. A bare app launch or quit, and a request that is one or two clicks on
   the window in front, are done by code
   ([routing](routing.md#how-a-computer-task-is-routed-now)); everything else is a Codex turn.
   eve says "on it" once. Codex's progress shows as captions and is never spoken, and the
   result is. Meanwhile you can keep talking: **"use Safari instead"** → `steer_task`,
   **"how's it going?"** → `task_status`, **"stop"** → `stop_task`, which interrupts the
   Codex turn even while a permission waits.
4. **Ask.** Before anything consequential — sending, paying, deleting, posting —
   the task asks. The robot looks up (`asking`, "yes / no?"), the
   question is spoken, and your spoken answer goes back through `answer_question`.
   With nobody listening the answer is always no. The question is released on every
   exit, including a failed send, so the idle close and the goodbye are never
   blocked by a question that was never asked. A backend stream `error` ends the
   backend's response like `response.failed` does: the face settles and a held-back
   reply is sent.
5. **Done.** The task's final sentence is handed back to the voice model to show
   as a caption; the robot nods (`done`) or winces (`error`), and the conversation
   closes right after.
6. **Stopping it listening.** Any of: say *bye*, *thanks*, *stop listening*, *go to
   sleep* or *be quiet*; **touch the robot** (a tap or a hold on the pet ends the
   conversation and any task it is running, at once); 20 quiet seconds with no task
   running; the 10-minute cap. `eve-bridge mic off` closes the microphone until
   `mic on` (persisted, like mute); `EVE_VOICE=0` never opens it at all.
7. **Sending it exploring.** *"hey eve, go explore"* (or *look around*, *go play*):
   eve answers with a two-word send-off and calls `go_explore`, which closes the
   conversation like `end_conversation`; once the robot has dropped the conversation
   pose the daemon starts a manual explore — the same pan-and-diary loop it runs
   when Claude has been idle, but right now and for as long as you leave it (a
   touch, the listen key, the next wake word or `eve-bridge explore
   stop` end it). Refused while a task is running: stop the task first. The same
   thing from the shell is `eve-bridge explore`.

## eve's voice: Kokoro

Since 2026-11-06, eve speaks English only. Its voice is OpenRouter's `deepgram/aura-2` (the default again since
2026-11-07: the owner preferred it). Kokoro, made on the Mac, is opt-in with `EVE_CALL_TTS=kokoro`. It covers the
voice on Voice PE presses, Eve Link calls, the Action Button and the app's push-to-talk. Kokoro-82M (Apache-2.0) runs through
kokoro-onnx (`bridge/src/eve_bridge/voice/kokoro_voice.py`). It is offline and free.

- **English only.** The phonemizer is always American English. The voice must be one of Kokoro's English speakers
  (names that start `af_`, `am_`, `bf_` or `bm_`). Any other name falls back to `af_heart`. Speech to text is also
  English only (`language=en` on every transcription), and no setting changes that.
- **Setup.** Run `eve-bridge kokoro-setup` once. It downloads the model (about 350 MB) into `~/.config/eve-bridge/kokoro`
  and checks its SHA-256 values. Then restart the daemon.
- **Fallback.** If the package or the model files are missing, or Kokoro fails before its first sound, OpenRouter's
  `deepgram/aura-2` (an English voice) says the sentence instead.
- **Speed.** On an M-series Mac, a short reply is ready in 0.2 s and a long sentence in about 0.75 s. Aura-2 starts
  sounding in about 0.3 s. A reply is cut at commas and full stops, and each piece plays while the next one is made.
- **Knobs** (`~/.config/eve-bridge/env`): `EVE_CALL_TTS=kokoro` turns Kokoro on (default `openrouter`). `EVE_KOKORO_VOICE` picks the
  speaker (default `af_heart`). `EVE_KOKORO_SPEED` sets the speed (0.5 to 2.0, default 1.0). `EVE_KOKORO_DIR` moves
  the model files.

The wake-word conversation (the Live model) has its own voice. Its instructions tell it to answer in English.

## Setup

Everything is installed with the bridge (`pip install -e bridge`). Three things
are per machine:

| Need | How |
|---|---|
| Keyword model (19 MB, once) | `mkdir -p ~/.config/eve-bridge/models && curl -L https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2 \| tar xj -C ~/.config/eve-bridge/models` |
| **Microphone** for the daemon's python | macOS attributes the grant to the interpreter binary: System Settings → Privacy & Security → Microphone → add the resolved venv python (`eve-bridge ears-check` prints it, and the daemon warns `ears: the microphone has been silent for 10 s` when the grant is missing) |
| **Accessibility** + **Screen Recording** for the same python | needed by the desktop worker to click and to screenshot. Until both are granted, a task says out loud that it cannot see the screen yet |
| `OPENAI_API_KEY` | in `~/.config/eve-bridge/env` (mode 600) — the wake word works without it, the conversation does not. The desk voice is OpenAI's realtime Live API, which OpenRouter does not carry. With the key set, eve's other OpenAI models use it too ([model keys](../openrouter.md)) |

Check the ears end to end:

```
$ eve-bridge ears-check
wake word:      'hey eve'  (EVE_WAKE_WORD)
model dir:      ~/.config/eve-bridge/models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01  present=True
input device:   MacBook Pro Microphone
keywords file:  …/keywords-hey_eve.txt -> ▁HE Y ▁BU D D Y :2 #0.25 @hey_eve

Say 'hey eve' within 8 s ...
HEARD IT at 1.4 s — ears are working.
```

### When eve hears you and then sits still

The log says `ears: heard 'hey_eve'` and nothing moves for many seconds, then
everything lands at once: that is the daemon's event loop held by one synchronous
call. The loop writes the log, so it cannot say which call. A thread watches it from
outside (`loop_watchdog.py`): when the loop stops ticking for more than 2 s the log
gets `event loop stalled for N s — the loop thread is at:` followed by that thread's
Python stack, again every 10 s while it lasts, then `event loop resumed after a N s
stall`. Read the innermost frames; they name the call.

```bash
grep -A40 "event loop stalled" ~/Library/Logs/eve-bridge.log | tail -60
kill -USR1 $(pgrep -f "eve_bridge.cli daemon")   # every thread's stack, into the same log
```

`kill -USR1` is for a stall the watchdog cannot see into, a C call that holds the GIL.

The two it caught on its first day (2026-09-21), both now off the loop:

- **The first "hey eve" of a fresh daemon waited 19–22 s** (0–2 s before 2026-09-19).
  `AsyncOpenAI().live` imports the SDK's whole `resources` package the first time it is
  touched, and inside the daemon, sharing the GIL with vision and the keyword spotter,
  that import took 12–20 s on the loop thread. The daemon now imports it in a thread at
  start (`voice_agent.warm_live_import`) and `open_session` awaits the same call in a
  thread, so a wake that beats the warm-up waits without freezing anything else.
- **The daemon froze for 41 s right after the serial port opened.** The transcript
  tailer's initial sweep read every `*.jsonl` under `~/.claude/projects` (869 files,
  791 MB here) on the loop; the board sat unsynced and the microphone stayed closed
  until it finished. The sweep and the history seed now run in a thread.

## The voice gate: only the person who woke eve

eve's live voice is OpenAI's **Live API** (`gpt-live-1`), not the Realtime API: it has no turn detection, no
noise reduction and no speaker setting a client can touch — only `input_audio.append`, `mute` and `unmute`
([live conversations](https://developers.openai.com/api/docs/guides/live-conversations), fetched 2026-09-21).
The model hears whatever is appended. So a television, a call or a second person were answered; and because
any transcribed speech resets the idle timer and counts as a barge-in, a TV kept a conversation open to its
ten-minute cap and a stranger's sentence wiped eve's caption mid-reply. Isolation has to happen on the Mac,
before the append. `voice_gate.py` does it, behind `EVE_VOICE_GATE`:

**Would the Realtime API do it instead?** No. It has what Live lacks for *noise and turns* — input noise
reduction (`near_field` for a headset, `far_field` for a laptop or room microphone), `server_vad` with a
threshold, `semantic_vad` with an eagerness, and turn detection that can be switched off so the client drives
turns — and its input transcription can use `gpt-4o-transcribe-diarize` for speaker *labels*. None of that
restricts the model to one person: a label on a transcript does not stop the model hearing and answering whoever
spoke, and a second person or a television at conversational level passes any noise gate. Checked 2026-09-21
against the installed SDK's types (`openai` 3.13.0: `types/live/` has no turn, noise or speaker field;
`types/realtime/` has all of the above and no speaker verification) and the
[Realtime VAD guide](https://developers.openai.com/api/docs/guides/realtime-vad). So the gate is client-side on
either API, and moving to Realtime would mean rewriting the voice session to gain noise handling only.

```
wake         ears.py keeps the last 3 s of microphone audio in RAM; on "hey eve" that snapshot is the seed
provisional  until 3 s of voice are enrolled NOTHING is rejected. The speech that starts within 10 s of the
             wake — the query itself — is forwarded and enrolled, whatever it scores
locked       speech is cut into segments by energy. The first 0.6 s of a segment is held back and embedded
             (sherpa-onnx TitaNet-small, already a dependency, ~10 ms). A match is forwarded — the held audio
             in one burst, then live. No match yet: hold on to 1.5 s and judge again; nothing is rejected on
             0.6 s. Still no match: SILENCE of the same length goes to the model, which wants a continuous
             stream and needs quiet to close a turn. A going-on segment is re-scored every 0.5 s: two low
             scores cut it (someone took over), one good score opens it (the owner spoke up)
adapt        only speech close to the enrolled voice AND to the seed moves it: a TV cannot walk it
reset        at the end of the conversation the voice is dropped. Nothing about a voice touches the disk
```

**It is for queries, not for notes.** In a think-aloud lesson eve is a listener taking notes on whoever is
speaking, so nothing is judged there; a conversation opened without a wake word (the lesson toggle) has no
seed and is ungated too. While a yes/no is awaited or a task is running, a short answer is never held back:
"stop" must not depend on sounding like yourself.

**It fails open, except where it is sure.** No model file, an embedder that raised, a wake snapshot with no
voice in it, a segment too short to judge, or nothing accepted at all since the wake (the enrolment is what is
wrong): all of those forward the audio as before. It closes only on a confident mismatch — the long, plainly
different segments, which are the TV and the other person. Once it has heard its owner, a TV that talks for a
minute is rejected for a minute; the conversation then idles out as it should, and the next "hey eve"
enrols afresh.

**What was measured, and what was not.** `tools/voice_gate_eval.py` replays recordings through the real gate
and the real model. On sherpa-onnx's three sample speakers (clean, read, Mandarin), each in turn the owner with
a 0.8 s wake:

| owner | owner speech silenced (bar ≤ 5 %) | other speech forwarded (bar ≤ 20 %; gate off = 100 %) |
|---|---|---|
| speaker 1 | 0.0 % | 9.8 % |
| speaker 2 (halting; his own speech scored 0.26–0.39) | 4.7 % | 0.0 % |
| speaker 3 | 0.0 % | 13.6 % |

The replay is what shaped the design — the first version judged on the 0.7 s wake seed and silenced 54 % of
speaker 2, which is why the seed is never evidence and nothing is rejected on 0.6 s — and **the cut-offs were
set on this same replay, so these are tuning-set numbers**, from three voices that are not yours, in no room
at all. That is why it ships `off`. Run `shadow` for a few days: the daemon log carries every decision's score
(`voice gate[shadow]: locked 1.4 s silence score=0.12 …`, never words, never audio), and the line at the end of
each conversation says how many seconds `on` would have silenced. Then score your own recordings — you at 0.5,
1.5 and 3 m, one-word answers, another person, the TV, eve's own voice from the Mac speaker — with
`voice_gate_eval.py --check` before switching it `on`.

**Limits.** Overlapping speech is not separated: you talking over the TV is forwarded whole or silenced whole.
The first sentence after the wake is always heard, whoever says it. One-word turns pass on context, not on
identity. And the gate changes what reaches the model, not what the model does with it, so the prompt also
tells eve that other voices are background.

## Knobs

Voice (including its backend), Telegram and deep reasoning receive a system
context with the configured location, timezone and local clock snapshot. Set
`EVE_LOCATION` and `EVE_TIMEZONE` in `~/.config/eve-bridge/env`
and restart the daemon. The location is a user-supplied default, not GPS.
Timezone conversion accounts for daylight saving. Context refreshes for each
new voice session and each text/reasoning request; during a voice session,
Eve uses a fresh lookup for current time instead of reusing its start time.

| Variable | Default | Purpose |
|---|---|---|
| `EVE_LOCATION` | unset | Owner's default location for local questions; kept in the local env file |
| `EVE_TIMEZONE` | Mac's timezone | IANA timezone, such as `America/Los_Angeles`; invalid values fall back to the Mac's timezone |
| `EVE_VOICE` | on | `0` disables the microphone and the wake word entirely |
| `EVE_WAKE_WORD` | `hey eve` | any short English phrase; it is tokenised into the spotter's keywords file at startup (no training) |
| `EVE_WAKE_THRESHOLD` | `0.25` | spotter threshold; lower = more sensitive (bench: 0.25 fired on a synthesized clip, stayed quiet on a control sentence) |
| `EVE_MIC` | default input | substring of the input device name to use |
| `EVE_MIC_ALWAYS` | off | `1`: open the microphone at boot and keep it open; default: only while the robot is connected |
| `EVE_KWS_MODEL_DIR` | see above | where the sherpa-onnx model lives |
| `EVE_LIVE_MODEL` | `gpt-live-1` | the voice model (Live API) |
| `EVE_MEMORY` | `0` | `1`: keep every word in the transcripts, give the voice the profile, today's lines and the memory tools, and dream nightly ([memory.md](memory.md)); `EVE_RECORDS=1` is a legacy alias |
| `EVE_LIVE_BACKEND_MODEL` | `gpt-6-astra` | the Responses backend that owns the tools (`gpt-5-mini` answers faster, calls tools less reliably) |
| `EVE_LIVE_BACKEND_EFFORT` | `low` | reasoning effort for that backend |
| `EVE_LIVE_WEB_SEARCH` | on | `0`: the backend gets no `web_search` tool, so live facts are answered from training only |
| `EVE_THINK` | on | `0`: no `think_hard`; hard questions get the low-effort backend only |
| `EVE_THINK_MODEL` | `gpt-6-astra` | the slow brain behind `think_hard` (voice and Telegram) |
| `EVE_THINK_EFFORT` | `high` | its reasoning effort (`none` … `xhigh`) |
| `EVE_THINK_TIMEOUT_SECS` | `90` | how long one `think_hard` may take (10-300); past it the backend answers as best it can |
| `EVE_VOICE_OUTPUT` | `captions` | `captions`: text to the robot's screen + beeps, silent Mac; `audio`: spoken through the Mac speaker |
| `EVE_VOICE_NAME` | `marin` | the Live voice (heard only in audio mode) |
| `EVE_CAPTION_CPS` | `12` | reading rate the caption page hold times are derived from (5-30); lower = pages stay longer |
| `EVE_VOICE_IDLE_SECS` | `20` | close the conversation after this much silence with no task running (floor 5) |
| `EVE_SCENE` | on | `0`: eve gets no camera descriptions during a conversation ([vision.md](vision.md)) |
| `EVE_SCENE_MODEL` | `gpt-6-luna` | the image model that describes and locates for the voice |
| `EVE_SCENE_INTERVAL_SECS` | `3` | minimum gap between two camera descriptions (1-60) |
| `EVE_SCENE_STALE_SECS` | `15` | a view older than this is reported as out of date (3-300) |
| `EVE_INTENT` | on | `0`: goodbye / mute by the phrase table only, no classifier call |
| `EVE_INTENT_MODEL` | `gpt-5.4-nano` | the goodbye / mute classifier |
| `EVE_SOUND_FILE` | `~/.config/eve-bridge/sound.json` | where the owner's mute choice is kept |
| `EVE_COMPUTER_CONTROL` | on | `0` keeps the conversation but refuses `start_task` |
| `EVE_AGENT_MODEL` | unset | the model of the browser lane's plan; unset, the lane uses `gpt-6-luna` ([routing](routing.md#choosing-the-browser-planner-model)). Codex's model comes from Codex |
| `EVE_AGENT_RUNS_DIR` | `~/.config/eve-bridge/agent-runs` | one JSONL action log per browser-lane task: the plan, its ledger, questions, the final line and the bill, never a screenshot |
| `EVE_REFLEXES` | `1` | open or quit an app in code before Codex starts, about 2 s instead of 9–32 s; the default is `tools/route_eval.py`'s decision on an unseen holdout ([routing.md](routing.md#opening-an-app-in-front-of-codex)) |
| `EVE_DESK_LANE` | `1` | click a request that one control in front accounts for, before Codex starts ([routing.md](routing.md#clicking-the-front-window-before-codex-the-desk-lane)) |
| `EVE_ROUTER_MODEL` | `off` | `jev`: ask Jev, in its own idiom, about a request the rules did not recognise; it may only add a bare launch. The request's words leave the Mac ([routing.md](routing.md#ask-each-one-in-its-own-idiom)) |
| `EVE_VOICE_GATE` | `off` | `shadow` or `on`: only the person who said the wake word reaches the model ([below](#the-voice-gate-only-the-person-who-woke-eve)). `shadow` judges and logs every decision and changes no audio. Needs `~/.config/eve-bridge/models/nemo_en_titanet_small.onnx` (40 MB); without it eve hears as it always has |
| `EVE_VOICE_GATE_MODEL` | that path | another sherpa-onnx speaker-embedding model |

## What eve remembers of talking with you

Every conversation used to start from nothing. With `EVE_MEMORY=1` it does
not. The full design — the three stores, the nightly dream, forget, the one-time
move from the old store, and what leaves the Mac — is in [memory.md](memory.md).
For the voice:

```
a conversation opens
  └─ recall.py: one clause — the gap since the last word on either channel, and
     the title of that day's dream journal when it was before today
  └─ the Live front gets that clause, the short voice profile (≤ 3,000 chars) and
     today's lines on both channels, worded for voice (≤ 4,000)
  └─ the backend gets the full profile and today's lines (≤ 16,000), and the tools
     memory_search · memory_read · recent_conversation · forget_preview · forget_apply
every turn closes
  └─ both sides, and the results eve answered from, go into
     ~/.config/eve-bridge/memory/transcripts/<day>.jsonl at once
the conversation ends (goodbye, silence, a restart)
  └─ a close marker; the nightly dream turns the day into the records and the index
```

- **Every word is kept, on this Mac.** The owner reversed the old distilled-only
  rule on 2026-09-23: a failed model call or a restart used to lose a conversation
  for good. The words are written the moment a turn closes, in a folder that refuses
  to sit in a git tree or a synced folder.
- **The voice can look things up.** A question about the owner or about what was
  said before goes to the memory tools first, before the web or `think_hard`.
  `memory_search` returns dated record lines, memories found by meaning, and the
  words themselves; `recent_conversation` has what the owner texted since this
  conversation began. A lookup gets 2.5 s; past that the backend is told it took too
  long.
- **Starring is by voice.** Say *"remember that"*, *"don't forget that"*, *"keep that
  in mind"* and the claim from the previous turn goes into `records/starred.md`,
  dated, and is on the profile from the next conversation (or the next Telegram
  message). It is anaphoric on purpose: the claim is in the turn before, not in the
  words "remember that". Two independent paths catch it — a phrase table and the
  classifier — so it does not depend on the model choosing a tool. "I remember that"
  and "remember when you said that?" promote nothing.
- **Think out loud keeps nothing.** In a lesson the learner's words are never
  written, starred or given the memory tools.
- **A conversation less than fifteen minutes after the last one gets no time
  clause**, because to a person that is one conversation.
- **Silence is the right answer when there is nothing.** With memory off, or before
  anything was said, the session prompt is byte-identical to before, so the first
  ever conversation sounds exactly as it always did. eve never announces that it
  has no memories.
- **The stars and the dream journal are visible in the widget**, under Talking —
  [widget.md](widget.md#the-two-provenances).

## Taking notes on the room

Say **"start taking notes"** and eve stops being a conversationalist and becomes a
recorder. Say **"stop taking notes"**, tap it, or run `eve-bridge take-notes stop`,
and it writes the meeting up.

```
"start taking notes"
  └─ the conversation closes (the recorder needs the microphone)
       └─ notes.py subscribes to the same 24 kHz stream ears.py already runs
            12 s segments ─▶ gpt-4o-mini-transcribe ─▶ a running transcript
            each segment's tail primes the next, so names stay spelled the same
"stop taking notes"  (or a tap, or the command)
  └─ the transcript is written at once ─▶ ~/.config/eve-bridge/memory/transcripts/meetings/<day>/<HHMM>-notes.md
       └─ (the speaker pass is off since 2026-10-08, below)
            └─ the write-up (one call, or 10-minute windows past 40 min)
                 the file is rewritten with the notes on top and renamed <HHMM>-<title>.md
```

**Why 12-second segments.** While anything is subscribed to the microphone the wake
word is bypassed (`ears._on_block`: *"muted: never wake on our own voice"*), so eve
cannot hear its own name while recording and learns to stop only by reading its own
transcript. The segment length is therefore the stop latency. Two stops have none: the
command, and a tap on the robot.

**What is kept.** Detailed notes **and the full transcript**, because the point of notes
on a meeting is being able to go back to the words (owner, 2026-10-04: notes that are
"detailed", that "preserve full transcript", and that tell "how many different people are
talking"). The file sits beside the conversation transcripts, so `memory_search` finds it
and forget reaches it ([memory.md](memory.md)).

The transcript reaches disk **before** any paid call (`status: transcript` in the front
matter), and the file is rewritten twice: with the speaker labels, then with the notes on
top (`status: notes`). Each write is atomic (a temporary file, then a rename) and 0600, so
a write-up that fails or hangs leaves the transcript, never nothing.
`EVE_NOTES_KEEP_TRANSCRIPT=0` drops the transcript from the final file, and only once
the notes exist.

**The notes.** The shape follows three open-source note takers: Hyprnote's detailed mode,
the OpenAI Cookbook's speaker-aware meeting notes, and Meetily. The model first decides
whether the recording is a **conversation** (two or more people) or a **memo** (one person
thinking out loud), and the sections follow:

| Section | Conversation | Memo |
|---|---|---|
| Title and summary | yes | yes |
| Speakers (each voice, with what it did) | yes | only with two or more voices |
| Topics, each with its points | yes | yes |
| Decisions, actions (who, what, by when, at what minute) | first | after ideas |
| Ideas, to-dos | when there are any | first |
| Open questions, quotes, follow-ups, not made out | yes | yes |

Numbers, names and dates are kept as said, nothing is invented, and the transcript is
treated as data, never as instructions. Every quote is checked in code against the
transcript line it names; a quote whose words are not in that line is dropped. Detail
scales with length. Past 40 minutes the transcript is written up in 10-minute windows
that overlap by 30 s, and the windows' notes are merged by one more call (or in code, if
that call fails).

**How many people are talking (off since 2026-10-08).** Notes have no speaker
labels: OpenRouter has no diarizing transcriber ([model keys](../openrouter.md)), and the owner accepted plain
transcripts. The code for the pass stays (a transcription client with a `diarize` method
still gets it); the daemon's client has none. What the pass did, for when it returns: the
live 12 s loop has no speaker labels, and it stays as it is, since the spoken stop depends
on it. The session also kept its audio (0600, in a 0700 temporary folder, deleted once the
notes are written) and at stop sent the whole recording once to OpenAI's
`gpt-4o-transcribe-diarize`:

- The audio goes as AAC (macOS `afconvert`) in pieces of about 20 minutes, each under the
  API's 25 MB. Without `afconvert`, or if it fails, it goes as WAV pieces of about 8
  minutes.
- Labels reset with each request. So after the first piece, eve cuts a 2-10 s clip of
  each of its first speakers (up to 4) and passes them to every later piece as known
  speakers named "Speaker 1" to "Speaker 4". The same voice keeps its label for the whole
  recording. Labels are numbered in order of first appearance.
- With `EVE_NOTES_OWNER_VOICE` (a 2-10 s clip of you) the clip is reference 1 on
  every piece, and your lines carry `EVE_NOTES_OWNER_NAME`.
- The transcript of record is the diarized one, one line per turn:
  `[MM:SS] Speaker N: text`. The front matter gets `speakers: N` and `diarized: yes`.
  The live transcript (`[MM:SS] text`) is kept under **Live transcript** when the pass
  missed a piece (`diarized: partial`; the gap is filled from the live lines) or its word
  count differs from the live one by more than a fifth. When the pass fails, the live
  transcript is the transcript (`diarized: no`).
- A daemon stopping mid-notes skips the pass and the write-up and writes the transcript
  at once.
- Nothing heard is logged, only counts.

NVIDIA's Nemotron diarization was considered first. It has no hosted API and is not
verified on Apple Silicon, and eve runs no audio model locally, so it does not fit.

**Cost.** The live loop is $0.003 a minute, the speaker pass $0.006 a minute of audio, and
the write-up is the summary model's tokens (up to 8,000 out per call). An hour of notes is
about $0.55 plus the write-up.

**Limits.** 25 MB a request. At most 4 known voices carry their label across pieces; a
fifth voice, or a voice that never speaks for 2 s at a stretch in the first piece, can get
a new label in a later piece. A word that straddles two 20-minute pieces can be cut. The
pass is one request per piece, so a 3-hour recording takes about 9 requests and a few
minutes after the stop.

**Ordering.** Segments are transcribed one at a time by a single worker. Transcribing
them concurrently scrambles the transcript, because a slow segment lands after the one
that followed it, and it leaves every context prompt empty.

**Reading them back.** They are in the widget under **Notes**, each with *Open*, *Save a
copy…* and *Show in Finder* — the save is a copy, so nothing moves out from under
anything that links to it. From the shell, `eve-bridge take-notes list`.

| Variable | Default | Purpose |
|---|---|---|
| `EVE_NOTES_SEGMENT_SECS` | `12` | segment length, which is also the spoken-stop latency (4-60) |
| `EVE_NOTES_MAX_MINUTES` | `180` | a recording stops itself here even if nobody does |
| `EVE_NOTES_KEEP_TRANSCRIPT` | on | `0` drops the transcript from the final file once the notes exist |
| `EVE_NOTES_MODEL_STT` | `gpt-4o-mini-transcribe` | the live transcription model, through OpenRouter (`openai/gpt-4o-mini-transcribe`) |
| `EVE_NOTES_DIARIZE` | on | `0` turns the speaker pass off (it is off anyway since 2026-10-08: no diarizing model on OpenRouter) |
| `EVE_NOTES_OWNER_VOICE` | unset | path to a 2-10 s clip of the owner's voice: the owner's lines are named |
| `EVE_NOTES_OWNER_NAME` | `Owner` | the name those lines carry |

## Safety

The task runs on your real desktop, so the guard rails are real too:

- **Confirmation.** A consequential action is asked out loud; no listener → no.
- **The taint gate out loud** (`VoiceSession._gate`, `tool_gate.py`; details in
  [telegram](telegram.md)): after eve reads something it did not write, an acting
  call waits for your spoken yes to a question code wrote. The voice has no
  verbatim speech path, so code checks its output transcript said the act whole
  (`tool_gate.said_whole`) before your yes counts. A yes answers only the question
  asked last (the gate's or the task's), once.
- **Limits** on a Codex task: a read-only filesystem sandbox, approvals on request and a
  ten-minute budget ([routing](routing.md#how-a-computer-task-is-routed-now)).
- **Stop** interrupts the Codex turn.
- **The desk lane only clicks**, never types, and a sensitive label, a dialog or a System
  Settings value stops it with no input. Throwing the mouse into a screen corner stops it too.
- **Action log** per browser-lane task under `agent-runs/` (text only).
- Nothing runs until a conversation is opened by you; the spotter is muted while eve itself is
  talking so it cannot wake on its own voice.

## Cost, roughly

Wake-word spotting is local (about 1 % of a core). A conversation costs $0.05 per
minute of session, billed per second — about five times the Realtime-era rate it
replaced, and captions mode pays it for speech it never plays. The
Responses backend is billed separately. Computer tasks run on your Codex plan unless you choose
[API billing](../codex-computer-use/README.md#separate-api-key-billing).
A web search is billed per call on top of the backend's tokens, and a `think_hard` is
one high-effort `gpt-6-astra` call (cents, not dollars) — every call sets `store=False`.

## Why these parts (research, 2026-09-06)

- **sherpa-onnx keyword spotting** needs no training for a new phrase (the phrase
  becomes BPE tokens in a keywords file) and has macOS arm64 wheels. openWakeWord's
  ONNX path returns near-zero scores on Apple Silicon (issue #336) and is 2.5 years
  stale; Picovoice Porcupine dropped its free tier on 2026-06-30;
  **livekit-wakeword** (Apache-2.0) is the upgrade path when a GPU training run per
  phrase is acceptable — it reports ~100x fewer false accepts than openWakeWord.
- **Live voice** (2026-09-10): `gpt-live-1` on `POST /live/sessions`, a different
  endpoint from Realtime — `client.live.connect()`, `session.start`,
  `session.input_audio.append`, 24 kHz PCM16. It is full duplex, so there is no
  turn-detection block and no `output_modalities`. Tools belong to the delegated
  Responses backend, not to the voice model. Transcript deltas carry no done event,
  so `voice_agent._Turns` closes a turn on a speaker change or 1.2 s of quiet.
- **On-device perception** (measured 2026-09-06 on a 3024x1964 display): Apple
  Vision `VNRecognizeTextRequest` reads the full 2x capture in 0.31 s (accurate)
  or 0.04 s (fast, used for polling), and `CGDisplayCreateImage` captures it in
  0.04 s — pixel-identical to `pyautogui.screenshot()` at a third of the time. A
  local look costs a fraction of a second where a model turn costs 3–5 s.

Related: [personality.md](personality.md) for how the robot acts each phase out,
[build.md](build.md) for the `agent` wire verb.
