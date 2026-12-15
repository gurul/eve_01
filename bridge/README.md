# eve-bridge: the daemon

`bridge/` is eve's Python daemon and the `eve-bridge` command. The daemon runs on the
Mac at login. It holds the chat brain, voice, computer tasks, memory, the owner's apps
and the links to the phone and the boards. This page is the reference for what has no
guide of its own: the Claude Code hooks and permissions, the audit log, the desk robot's
camera, face prints and diary, and the command line. For everything else:

- [What eve does, and the switch for each feature](../docs/features.md)
- [Set it up](../README.md#get-started)
- [Where the code lives](../docs/code-layout.md), package by package
- [All the guides](../docs/README.md)

The package began as a bridge from Claude Code to a small Bluetooth device, the
[claude-desktop-buddy](https://github.com/anthropics/claude-desktop-buddy) stick, by way of
[SnowWarri0r/eve-bridge](https://github.com/SnowWarri0r/eve-bridge). The Bluetooth link is
still in the code and is used only when the daemon starts without `--serial-port`. eve's
robot and its Voice PE controller are on USB serial. How the stick was set up, its
Chinese and Japanese fonts, its firmware's quirks, and the Linux and Windows notes are in
[the archive](../past-experiments/docs/ble-stick-bridge.md).

## How it works

```
Claude Code ──hooks──▶ Unix socket ──▶ daemon ◀──HTTPS, WebSocket, WebRTC──▶ iPhone
                                        │  ▲
  ~/.claude/projects/*.jsonl ───tail────┘  └──USB serial (newline-delimited JSON)──▶ boards
```

- The **hooks** fire on session start and end, prompts, tool calls, permission requests and
  turn ends. Each one posts its event to the daemon over a local socket. They are
  [Rust binaries](../docs/rust.md) when built, Python scripts (`eve_bridge/hooks/`) otherwise.
- The **transcript tailer** reads the sessions' JSONL files for replies and token counts.
- The daemon keeps one state (sessions running, sessions waiting, tokens, recent lines) and
  sends it to the boards as heartbeats. It answers a permission request only when the matcher
  allows it or you answer on the phone; otherwise Claude Code's own dialog runs. The robot
  cannot approve or deny.

## Install

Follow [Get started](../README.md#get-started). By hand, from the repository root:

```bash
python3.12 -m venv bridge/.venv
bridge/.venv/bin/python -m pip install -e './bridge[dev,miniapp]'
bridge/.venv/bin/eve-bridge install                     # the hooks, into Claude Code's settings.json (a .backup copy is made first)
bridge/.venv/bin/eve-bridge install --service --serial-port '/dev/cu.usbmodem*'   # start at login
bridge/.venv/bin/eve-bridge status                      # hooks and service
```

`--service` writes `~/Library/LaunchAgents/com.github.eve-bridge.daemon.plist`, starts it, and
logs to `~/Library/Logs/eve-bridge.log`. Undo with `eve-bridge uninstall` and
`eve-bridge uninstall --service`. To run the daemon in a terminal instead, use
`eve-bridge daemon --serial-port '/dev/cu.usbmodem*'`.

**Extras** (`pip install -e '.[name]'`): `miniapp` (the phone's door), `tls` (the watcher's
Chrome-like reads), `composio`, `dev` (tests and lint), and `laya` on Apple silicon
(`pip install -e ".[laya]"`), which runs the local Laya checkpoint for
[what a browser request asks for](../docs/browser-intent.md) and, when chosen,
[the eye expressions](../docs/stackchan/laya-expressions/README.md). `install.sh`
installs `laya` by itself on Apple silicon.

**The desk lane.** `EVE_DESK_LANE` (on) lets code click one labelled control that accounts for
the whole request, before Codex starts
([routing](../docs/stackchan/routing.md#clicking-the-front-window-before-codex-the-desk-lane)).

## Commands

`eve-bridge --help` lists every command, and `eve-bridge <command> --help` its options.

| For | Commands |
|---|---|
| Running | `daemon`, `install`, `uninstall`, `status`, `refresh` |
| Claude Code | `audit`, `hud`, `celebrate` |
| The phone | `link`, `notify`, `telegram-check`, `places` |
| Accounts and apps | `apps`, `app`, `lights`, `spotify`, `firetv`, `obsbot`, `codex-home`, `chrome-profile`, `steel-profile` |
| Voice and sound | `ears-check`, `mic`, `sound`, `kokoro-setup`, `take-notes`, `intent-test` |
| The robot | `move`, `head-cal`, `identity`, `explore`, `photos`, `notes`, `notes-test`, `notes-widget`, `vision-test`, `scene-test`, `diag` |
| Memory and lessons | `memory`, `learning`, `lesson` |
| What it cost and how long it took | `turns`, `trace` |
| Permission checks | `key-check` |
| The old stick and pet boards | `species`, `unpair`, `push-character` |

## Working with Claude Code's `permissions` config

Claude Code's own `~/.claude/settings.json` `permissions` block (`allow` /
`ask` / `deny` lists, plus `defaultMode`) and this bridge's smart matcher
*both* decide what happens on a tool call. The interaction is well-defined,
but worth spelling out so you can pick the right combo.

For every `PreToolUse` event:

```
matcher classify_command(hint)
 ├─ "allow"  → bridge returns permissionDecision=allow  (short-circuit)
 ├─ "ask"    → relay on: asked on your phone as a yes/no; no answer or relay off → Claude Code's own flow
 └─ "default"→ relay on: allowed (the relay is bypass); relay off → Claude Code's settings.json + defaultMode run
```

The robot has no approve/deny surface; it never decides a prompt. "Relay on"
means the Telegram door's `claude on`. With it on, Jev can also judge a Bash
command the matcher let through (`EVE_COMMAND_RISK`: `shadow` only logs,
`ask` sends a risky one to your phone, and one Jev could not judge too,
labelled `[Jev: unavailable]`).

**Recommended pairings**

| Claude Code `defaultMode` | Matcher `strict` | Behaviour                                                                                                              |
| ------------------------- | ---------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `ask` (the default)       | `false`          | Trivial bash auto-approved by the matcher; everything else gets Claude Code's prompt (or your phone, with the relay on, for `always_ask` patterns). |
| `bypassPermissions`       | **`true`**       | Trivial bash auto-approved; every other command is an "ask": your phone decides with the relay on. With the relay off nothing asks, so this is the pairing to use only with the relay. |
| `bypassPermissions`       | `false`          | ⚠ Only the matcher's `always_ask` patterns are asked (on your phone, relay on); everything else runs unasked. The daemon logs a warning at startup if it detects this combo. |
| `auto`                    | `false`          | Same as `ask` for our purposes — unmatched commands fall through to Claude Code's flow.                                |

`strict` lives in `~/.config/eve-bridge/matchers.toml`:

```toml
strict = true
```

The daemon logs a one-line summary of both configs at startup so you can
spot misalignments quickly:

```
INFO eve_bridge.daemon: matcher: strict=False auto_allow=46 always_ask=53
INFO eve_bridge.daemon: settings.json: permissions.defaultMode='auto' ask=0
```

## Audit log

Every `PreToolUse` decision is appended to a JSONL file so you can review
later what was let through, denied, or deferred — especially valuable
under `bypassPermissions` where most decisions never reach your eyes.

Default location:

| OS      | Path                                                      |
| ------- | --------------------------------------------------------- |
| macOS   | `~/Library/Logs/eve-bridge-audit.jsonl`              |
| Linux   | `$XDG_DATA_HOME/eve-bridge/audit.jsonl` (or `~/.local/share/...`) |
| Windows | `%LOCALAPPDATA%\eve-bridge\audit.jsonl`              |

Override with the `EVE_BRIDGE_AUDIT` env var.

At 20 MB the file becomes `eve-bridge-audit.jsonl.1`, replacing the one before it, and a new file
starts, so the two hold at most 40 MB. `eve-bridge audit` reads both. With your own `tail`, use
`tail -F`, which follows the new file; `tail -f` stays on the old one.

One line per decision; fields:

```json
{"ts":"2026-05-16T00:15:12.690+08:00","session":"c461b71c","tool":"Bash",
 "hint":"git status -s","matcher":"allow","decision":"allow","source":"auto_allow"}
```

| Field      | Meaning                                                          |
| ---------- | ---------------------------------------------------------------- |
| `ts`       | ISO-8601 local timestamp with offset                             |
| `session`  | First 8 chars of the Claude Code session id                      |
| `tool`     | Tool name (`Bash`, `Edit`, ...)                                  |
| `hint`     | Short summary of what's being run (truncated to 200 chars)       |
| `matcher`  | Matcher classification: `allow` / `ask` / `default`              |
| `decision` | What the bridge returned: `allow` / `deny` / `null` (deferred)   |
| `source`   | `auto_allow` / `telegram` (you answered on the phone) / `telegram_relay` (allowed by the relay) / `jev_safe` / `jev_error_asked` / `jev_error_deferred` / `jev_risky_deferred` / `jev_shadow` / `defer` / `ble_disconnected` |

### Viewing

`eve-bridge audit` is the friendly viewer — coloured, aligned, with
tail / filter / follow:

```bash
eve-bridge audit                       # last 20 entries
eve-bridge audit -n 100                # last 100
eve-bridge audit -f                    # follow new entries (Ctrl+C to stop)
eve-bridge audit --decision deny       # only the things you blocked
eve-bridge audit --source telegram     # only rounds you answered on the phone
eve-bridge audit --tool Edit -n 50     # last 50 Edit calls
eve-bridge audit --path                # print the file path and exit
eve-bridge audit --ascii               # no colour (pipes / dumb terminals)
```

Sample output:

```
# audit log: ~/Library/Logs/eve-bridge-audit.jsonl
00:21:09.029 Bash     —     defer       sleep 8 && gh run list --repo ...
00:30:10.212 Bash     allow auto_allow  cat >> tests/test_audit.py <<'EOF' ...
00:34:55.871 Bash     deny  telegram    git push origin main --force
```

Colours: green for `allow`, red for `deny`, dim for `—` (no decision /
deferred). Source column is yellow for `telegram` (you answered on the phone), dim otherwise.

### Raw jq recipes

If you prefer jq:

```bash
# "What did I deny from the phone today?"
jq 'select(.decision=="deny")' ~/Library/Logs/eve-bridge-audit.jsonl

# "Top auto-allowed commands this week"
jq -r 'select(.source=="auto_allow") | .hint' ~/Library/Logs/eve-bridge-audit.jsonl \
  | awk '{print $1}' | sort | uniq -c | sort -rn | head
```

## Claude Code's status line

`eve-bridge hud` prints a compact one-line summary: battery and
encryption (from a battery board), tokens and cost today. Plug it into your `~/.claude/settings.json`:

```json
{
  "statusLine": {
    "type": "command",
    "command": "/path/to/.venv/bin/eve-bridge hud"
  }
}
```

For an ASCII-only terminal: `eve-bridge hud --ascii`.

Already using [claude-hud](https://github.com/jarrodwatts/claude-hud) or
another statusline plugin? You can compose both — wrap them in a small
shell script and concatenate outputs; statusLine accepts multi-line
responses.

Live in iTerm2 — paw, battery bar, encryption lock, today's tokens, today's cost, running session count:

<p align="center"><img src="docs/img/statusline.png" alt="eve-bridge hud — paw, full green battery bar at 98%, lock, 101K tokens, $106.02 cost, 1 running session" width="580"></p>

Other states the same line goes through:

```
🐾 🔋 96% 🔒                          # healthy, encrypted link
🐾 🔋 96% 🔒 12.3K $0.42              # tokens (≥ 1K) and cost (≥ $0.01) today
🐾 🔋 12% 🔒 1.2M $8.50 2run          # low battery, busy day, sessions running
🐾 ∅                                  # no board connected (but daemon is alive)
🐾 off                                # daemon not running
```

The tokens segment sums today's `usage.output_tokens` across
`~/.claude/projects/*.jsonl`. The cost segment estimates USD from the
same records using `input + output + cache writes/reads × per-model
rates`. Rates table lives in [`pricing.py`](src/eve_bridge/core/pricing.py) —
edit to override or add models. Not a billing source of truth; treat
as a heads-up.

## Customizing the IPC transport

The daemon and hook scripts talk over a local IPC channel. The default
fits 99% of setups, but two knobs are exposed for the rest:

| OS      | Default transport                  | Override via `--socket` or `EVE_BRIDGE_SOCK` |
| ------- | ---------------------------------- | ------------------------------------------------- |
| macOS / Linux | Unix socket `/tmp/eve-bridge.sock` | another path, e.g. `~/eve.sock`        |
| Windows | TCP loopback `127.0.0.1:48765`     | another port, e.g. `:49000` or `127.0.0.1:49000`  |

If port 48765 is already in use on Windows, run
`eve-bridge daemon --socket :49000` and pass the same `--socket` to
`hud` invocations (or `export EVE_BRIDGE_SOCK=:49000` to set it once
for all hook scripts).

## Updating

Run the [install line](../README.md#1-the-mac) again: it pulls `main`, reinstalls the package and restarts the
service, and never overwrites a key. eve does not check for new versions by itself.

## Listen key

Hold the Option key on the Mac and the board turns to face you and shows
its listening pose. Release it and the board goes back to what it was
doing. Option is the usual dictation hotkey, so the board listens while
you dictate. This only *watches* the key — eve never presses it.
(Hold-the-pet push-to-talk, which used to press it, has been removed.)

The daemon watches the key with a listen-only Quartz event tap and sends
`{"cmd":"listen","on":true}` on key down and `{"cmd":"listen","on":false}`
on key up. It sends each transition once, at most one per 150 ms, and only
while the board is connected. It also sends `on:false` every time the board
connects or reboots, so a reboot mid-hold never leaves the pose stuck.

Pick the key with `EVE_LISTEN_KEY`:

| Value    | Watches                          |
| -------- | -------------------------------- |
| `option` | the Option key (default on macOS) |
| `fn`     | the fn key                        |
| `off`    | nothing — the feature is disabled |

The event tap needs macOS **Input Monitoring** for the daemon's python.
Without it the daemon logs one warning at startup, `listen key: could not
create the event tap — grant Input Monitoring to <python> ...`, and runs
without the feature. To grant it: System Settings > Privacy & Security >
Input Monitoring, add the python binary from `bridge/.venv` (the warning
prints the resolved path), turn its toggle on, then restart the daemon.

## Host vision

The board has a camera but a slow, coarse on-board face detector. While the
Mac is attached the daemon does the looking instead: the board streams
small frames, the Mac runs Apple's Vision framework on each one, and the
board gets back where the largest face is so it can turn to look at you.
On-board tracking stays as the fallback for when no host asks.

Once per connect or reboot, after the time sync, the daemon sends
`{"cmd":"cam","on":true,"fps":5,"w":160,"h":120}`; on shutdown it sends
`{"cmd":"cam","on":false}`. The board answers with one line per frame:

```json
{"frame":{"seq":12,"w":160,"h":120,"fmt":"jpeg","b64":"...","yaw":4.0,"pitch":-2.0}}
```

`fmt` is `jpeg` (baseline JPEG) or `gray` (raw 8-bit luma, `w*h` bytes).
For every frame it processes the daemon replies with

```json
{"cmd":"face","seq":12,"bx":-8,"by":48,"size":36,"conf":59,"yaw":4.0,"pitch":-2.0,"who":"unknown"}
{"cmd":"face","seq":13,"conf":0,"who":"unknown"}
```

`bx`/`by` is the face centre relative to the frame centre in -100..100
(+bx = right of frame, +by = down), `size` is the face width as a
percentage of the frame width, `conf` is the detector's confidence, and
`yaw`/`pitch` echo the head pose the frame was taken at. `conf:0` without
`bx`/`by` means "frame seen, no face". `who` is `owner` when the face
matches the enrolled owner (see [Owner identity](#owner-identity)), else
`unknown`. Detection runs on one worker thread; while it is busy the
newest frame waits and older waiting frames are dropped, so the board
always gets an answer for a recent frame instead of a backlog.

The daemon logs the first frame (`vision: first frame 160x120 jpeg 3.1 KB`)
and then one line every 30 s (`vision: 148 frames, 12 dropped, 4.9 fps,
21 ms/detect, faces 87%`), never per frame. Without macOS Vision (Linux,
or `pyobjc-framework-Vision` missing) it logs one warning at startup and
never asks the board to stream.

Bench tools:

```bash
eve-bridge vision-test photo.jpg          # rects + the face cmd it would send
eve-bridge daemon --save-frames ~/frames  # dump received frames (max 1/s)
EVE_SAVE_FRAMES=~/frames                  # same, as an env var for the service
```

Saved frames are written as they arrived: `.jpg` for JPEG, `.png` for gray.

## Owner identity

The robot learns its owner's face and tags every face it sees. To enrol,
hold the Option key (the listen key) while facing the robot for a few
seconds. While the key is down, the daemon takes one print every 2 s of the
single face in the frame, as long as that face is at least 20 % of the
frame width — so a colleague in the background or a face at the far side of
the room never gets enrolled. Each enrolment logs `identity: enrolled owner
print #3 (size=31%, 3/24 held)`. It keeps up to 24 prints; when full, a new
print replaces the enrolled one most like it, so different poses and
lighting survive. Enrol again whenever recognition gets flaky (new glasses,
a beard, a lamp moved).

After that every face cmd carries `"who":"owner"` when the largest face is
within the distance threshold of any enrolled print and `"who":"unknown"`
otherwise. The daemon logs `identity: owner recognised (d=0.42)` and
`identity: unknown face (d=1.13)` when the answer flips, at most once per
30 s.

Prints are Apple Vision image feature prints (revision 2, 768 floats) of
the face crop padded by 25 %; they are not photos and cannot be turned back
into one. They live in `~/.config/eve-bridge/owner_faceprints.json`
(mode 600, written on every enrolment, loaded at daemon start). Vision's
distance is plain Euclidean over the print, which is what the daemon
computes; the default threshold is 0.9 (`EVE_OWNER_THRESHOLD` to
tune it — lower is stricter; the `d=` in the log lines tells you where your
own face and strangers land).

```bash
eve-bridge identity            # prints held, file, threshold, last face seen
eve-bridge identity reset      # forget the owner (in the daemon and on disk)
```

Without macOS Vision every face stays `unknown` and the daemon logs one
warning at startup.

## "hey eve": voice and computer control

Say **hey eve** and the daemon opens a spoken conversation that can run your
Mac. The wake word is spotted on-device (sherpa-onnx keyword spotting on the
Mac microphone, ~1 % of a core, no cloud until you speak). The conversation is an
OpenAI Live session (`gpt-live-1`), so it needs `OPENAI_API_KEY`. A task on the
computer runs through [Codex Computer Use](../docs/codex-computer-use/README.md), which asks
before anything consequential, stops on "stop" and takes corrections mid-task.
The robot mirrors every phase (`{"cmd":"agent","state":..}`).

Full guide, setup (Microphone / Accessibility / Screen Recording grants, the
keyword model download), knobs and safety:
[docs/stackchan/voice.md](../docs/stackchan/voice.md). Quick checks:

```
eve-bridge ears-check          # mic + model, then listen for the phrase
eve-bridge key-check           # Accessibility state (swipe-to-key and the worker)
tail -f ~/Library/Logs/eve-bridge.log | grep -E "ears|voice|agent"
```

Besides running the computer, the conversation knows one more verb: *"hey
eve, go explore"* sends the robot off to look around the room right away
(same as `eve-bridge explore`; see [Idle explorer](#idle-explorer-and-the-diary)).

| Variable | Default | Purpose |
|---|---|---|
| `EVE_VOICE` | on | `0` disables the microphone and the wake word |
| `EVE_MIC_ALWAYS` | off | `1`: keep the microphone open from boot; default: open only while the robot is connected (`eve-bridge mic off` closes it for good) |
| `EVE_WAKE_WORD` | `hey eve` | any short English phrase (tokenised at startup, no training) |
| `EVE_WAKE_THRESHOLD` | `0.25` | lower = more sensitive |
| `EVE_MIC` | default input | input device name substring |
| `EVE_LIVE_MODEL` / `EVE_VOICE_NAME` / `EVE_VOICE_IDLE_SECS` | `gpt-live-1` / `marin` / `20` | the conversation |
| `EVE_COMPUTER_CONTROL` | on | `0` takes computer tasks away |
| `EVE_AGENT_MODEL` | unset | the browser lane's planning model, when `EVE_BROWSER_MODEL` is not set ([routing](../docs/stackchan/routing.md#choosing-the-browser-planner-model)); its run logs are under `~/.config/eve-bridge/agent-runs/` |

## Idle explorer and the diary

When Claude has been quiet for a while the robot stops waiting and looks
around. After `EVE_EXPLORE_AFTER_MIN` minutes (default 10) with no
session running or waiting, no hook event, no board touch, and the listen
key up, the daemon sends `{"cmd":"mode","explore":true}` and walks the head
through a pan plan: yaw -45, -20, 0, 20, 45 at pitch 40, then the same five
at pitch 60, one `{"cmd":"look","yaw":..,"pitch":..,"hold":6000}` every 6 s.
Two seconds after each look — once the head has settled — it keeps one
camera frame. If that frame differs from the last one it noted at that
waypoint (mean luma difference of 32x24 thumbnails above 12, or the first
visit), it spends a note: the frame goes to an OpenAI vision model and the
one-sentence answer is appended to a dated file. After the ten waypoints it
rests `EVE_EXPLORE_CYCLE_MIN` minutes (default 15) before the next
cycle — but it leaves the board in explore mode. Whenever the host is not
holding a `look` (between waypoints and through the whole rest), the
firmware looks around the room on its own: a random glance within yaw ±45,
pitch 35..65, held 2–4 s, then another, every 4–9 s. So an idle eve keeps
looking around; only the camera notes are rationed.

Anything that means the human is back stops it at once with `mode explore
false`: a hook event (a session running or waiting), the
listen key going down, a touch on the board, or the board disconnecting.
The idle clock then has to reach `EVE_EXPLORE_AFTER_MIN` again.

**Sending it off by hand.** You do not have to wait ten minutes:

```
eve-bridge explore            # go look around now
eve-bridge explore status     # off / exploring / resting, which waypoint, cycles, notes
eve-bridge explore stop       # come back
```

or say *"hey eve, go explore"* (also "look around", "go play"): eve answers
with a two-word send-off, the conversation ends, and the explore starts. A
manual explore ignores the idle clock — a running Claude session or a hook
event does not end it — and keeps panning cycle after cycle (with the usual
rest in between) until something says the human wants the robot back: a touch
on the board, the listen key, the next wake word, the board
disconnecting, or `explore stop`. It cannot start while the
listen key is down, or the board is disconnected (the command says why). It
works even with `EVE_EXPLORE=0`, which only turns off the idle start.

Log lines, at most one per event: `explore: start (idle 10 min)` or
`explore: start (requested by cli|voice)`, `explore: look yaw=-45 pitch=40`,
`explore: note -> <file>`, `explore: stop (<reason>)`.

**The env file.** The service runs with a fixed environment, so the API key
lives in `~/.config/eve-bridge/env` (make it `chmod 600`). `OPENROUTER_API_KEY`
is the required one; the optional keys are in
[model keys](../docs/openrouter.md):

```
# KEY=VALUE, one per line; # comments; quotes optional
OPENROUTER_API_KEY=your-openrouter-key
```

Every `eve-bridge` command reads it at startup and fills any variable
that is not already set — a value from the shell always wins. Without a
key the robot still pans but takes no notes (one warning at startup).

**The diary (`diary.py`).** A note is no longer a caption. Each frame that
passes the change detector and the token bucket (`EVE_NOTES_PER_HOUR`,
default 6) becomes one `gpt-6-luna` call (`EVE_NOTES_MODEL`) that gets the
whole memory in context — eve's profile of the room and of you, what you have
starred, the last three thoughts, five older memories retrieved by recency ×
importance × relevance, the same hour on earlier days, today's unwritten
candidates — and returns concrete observations, what changed, three candidate
thoughts with a typicality score each, novelty, importance, tags and a feeling
(valence, arousal, label). The least typical specific candidate is kept; it is
**written to the day's file only if** novelty ≥ 5, importance ≥ 7, or the diary
has been silent for three hours — otherwise it stays in `memory.jsonl` as an
unwritten candidate. The feeling goes to the board as `{"cmd":"emote"}` and
nudges its affect engine. Each evening (or after a busy day) a text-only
**dreams** pass writes insights and ★ candidates under `## Dreams`, and rewrites
`profile.md`; `highlights.md` holds what *you* starred from the widget's diary
window and is always in context. Details and the research behind it:
[docs/stackchan/personality.md](../docs/stackchan/personality.md) § 3. Each call
has a 20 s timeout and no retries; failures are logged once per 10 minutes.

**Photos.** A few views are worth more than a sentence. When one scores high
enough on the *cool factor* — unlike anything in memory, or unlike what this
spot usually looks like, multiplied by how strongly eve felt about it — the
daemon asks the board for one full-resolution frame (`{"cmd":"snap"}`, 320x240)
and keeps it:

```
eve-bridge photos              # what eve has kept, newest first
eve-bridge photos open         # open the newest
```

The picture lands in `photos/YYYY-MM-DD/HHMMSS-<id>.jpg` under the notes
directory, its path goes into `memory.jsonl`, and the day's Markdown gets an
image line under the diary line, which is itself unchanged:

```
- 14:12 yaw=+20 pitch=40 — Someone brought a plant to my desk.
  ![](photos/2026-09-06/141207-118.jpg)
```

When a photo is kept, eve looks at it properly: the full-size picture goes
back at high detail and it works out what is actually in the frame, replacing
the caption, the tags and (when it says so) the sentence it guessed from the
thumbnail. The pan itself stays cheap.

eve also puts its thoughts on its own screen while it explores, but not all
of them — a screen on a desk is a claim on your attention in a way a memory file
is not. A thought reaches it only if it is interesting on its own terms, is not
about the thing eve just talked about, and enough quiet has passed: at most
one every four minutes and six an hour. Pat the robot on the head to call it
back from exploring.

A photo always earns its diary line, even when the write gate would not have.
Habituation stops repeats: the same picture again is refused, each earlier photo
of the same subject is worth less than the last, and a spot goes dull for a few
hours after eve photographs it. The bar moves with how interesting the week has
been, and the budget is 2 an hour and 8 a day. Everything eve has ★-starred in
the diary window tilts what it wants to photograph — the one part of the gate
that grows with its life. `EVE_PHOTOS_MAX` (300) and
`EVE_PHOTOS_MAX_MB` (100) cap the shelf, oldest first; the whole design and
the research behind it is [personality.md](../docs/stackchan/personality.md) § 4.

**Where it lives.** `EVE_NOTES_DIR` (default
`~/.config/eve-bridge/notes`, created mode 700): `YYYY-MM-DD.md` (the
diary, one line per written thought, `## Dreams` at night), `memory.jsonl`
(every record), `profile.md`, `highlights.md`, `photos/`. The dated files:

```
$ eve-bridge notes --last 3
2026-09-05 - 14:07 yaw=+20 pitch=40 — Two mugs on the desk by a window with daylight.
2026-09-05 - 14:13 yaw=+0 pitch=60 — The keyboard is unplugged and pushed aside.
2026-09-05 - 14:31 yaw=-45 pitch=40 — One person walked past the doorway.
```

`eve-bridge notes-test photo.jpg` sends a single image and prints the
sentence — one real call, for checking the key and model.

**Disable the idle start** with `EVE_EXPLORE=0` (in the env file or the
service's environment). The daemon then logs `explore: idle start disabled`
and only explores when told to (`eve-bridge explore`, "go explore").

## Notes widget (macOS)

When Claude has been idle for 10 minutes the robot explores the room and
writes one-line observations to `~/.config/eve-bridge/notes/YYYY-MM-DD.md`
(`- HH:MM yaw=+20 pitch=40 — <sentence>`). `eve-bridge notes-widget`
shows the newest 40 of those lines — today's and yesterday's, newest first,
one header per day — in a borderless dark panel that sits just above the
desktop icons on every Space. It has no Dock icon and no menu-bar entry.
Drag it by its background to move it (the position is saved in
`~/.config/eve-bridge/widget.json`); right-click for **Open notes
folder** and **Quit**. It re-renders when a note file changes (via
`watchfiles`) and polls every 30 s as a backstop.

```bash
.venv/bin/eve-bridge notes-widget            # run in the foreground
.venv/bin/eve-bridge notes-widget --once     # build, print, exit (smoke test)
.venv/bin/eve-bridge install --notes-widget  # start it at login (second launchd agent)
.venv/bin/eve-bridge uninstall --notes-widget
```

`install --notes-widget` writes
`~/Library/LaunchAgents/com.github.eve-bridge.notes-widget.plist`
pointed at the same Python as the daemon agent (`RunAtLoad`, no
`KeepAlive` — a widget you quit stays quit until next login), logging to
`~/Library/Logs/eve-bridge-notes-widget.log`. It is independent of
`--service`; pass both to install daemon and widget in one go. Set
`EVE_NOTES_DIR` to point the widget at another notes folder.

## Signal mapping

| Eve field       | Source                                        |
| ----------------- | --------------------------------------------- |
| `total`           | `SessionStart` / `SessionEnd` hooks           |
| `running`         | `UserPromptSubmit` / deferred `Stop` hooks    |
| `waiting`         | `PreToolUse` hook (while decision pending)    |
| `prompt`          | `PreToolUse` hook payload                     |
| `msg`             | Derived summary of current state              |
| `entries`         | Live JSONL tailer (user prompts / tool calls / assistant text) |
| `tokens`/`today`  | Sum of `usage.output_tokens` in JSONL         |

## Tests

```bash
(cd bridge && .venv/bin/pytest -q -n 8 --dist loadgroup)
(cd bridge && .venv/bin/ruff check src/ tests/)
```

How to run them in a worktree, and what the live tests are, is in
[Development](../README.md#development). The repository has no hosted CI: these runs are the check.

## License

eve is under the [PolyForm Noncommercial License](../LICENSE.md). The portions of this
package that come from software by Snow are under the MIT License and stay under it
([LICENSE](LICENSE)).
