<p align="center">
  <img src="docs/assets/eve-eyes.png" alt="eve: two white eyes on black" width="100%">
</p>

# eve

**A personal companion that runs on your Mac.** You talk to eve from **Eve Link**, its iPhone
app, by text or with the Action Button. It answers questions, does tasks on the Mac, controls
your lights, music and TV, watches prices and tickets, and remembers what you tell it. On the
desk it can have a face (an M5StackChan robot) and a button and dial (a Home Assistant Voice PE).

The Mac does the work: a Python daemon holds the chat, the tools and the memory. The phone and
the desk devices are ways to reach it, and each is optional.

**Contents:** [What eve does](#what-eve-does) · [Get started](#get-started) ·
[How it works](#how-it-works) · [Data and controls](#data-and-controls) ·
[Development](#development) · [Maintainers](#maintainers) · [Credits](#credits) ·
[License](#license) · [All the guides](docs/README.md)

## What eve does

Every feature, its switch and its default are in [the feature list](docs/features.md).

**Talk to it**

- **Text and voice on the iPhone.** [Chat](docs/app-chat.md) with tables, charts and pictures,
  [voice mode](docs/voice-mode.md), the [Action Button](docs/action-button.md) and a
  [home-screen widget](docs/widget.md).
- **On the desk.** Say "hey eve" ([voice](docs/stackchan/voice.md)), or hold the
  [Voice PE](docs/voice-pe.md)'s button. The robot [sees and turns to you](docs/stackchan/vision.md)
  and has [moods and a diary](docs/stackchan/personality.md).
- **In Telegram**, if you turn it on ([Telegram](docs/stackchan/telegram.md)).

**Get things done**

- **Tasks on the Mac** through Codex Computer Use: ask, follow the progress, say "stop"
  ([how a task is routed](docs/stackchan/routing.md#how-a-computer-task-is-routed-now)). Saved
  logins and cards are filled by code, and no model sees them ([the vault](docs/vault.md)).
- **Work with several steps** becomes a card with a stated outcome, done only when its checks
  find evidence ([chief of staff](docs/stackchan/chief.md)).
- **Mail, calendar, files and contacts** ([connected accounts](docs/apps.md)), and
  [sharing a file with someone](docs/share.md).
- **Claude Code sessions** on the Mac, watched and answered from the phone
  ([work sessions](docs/work-sessions.md)).
- **Shopping, restaurants and events**: [AgentCard](docs/agentcard.md),
  [OpenTable](docs/opentable.md), [Ticketmaster](docs/events.md).

**Know things**

- **What you told it.** Opt-in [memory](docs/stackchan/memory.md) keeps conversations on the Mac
  in files you can read, correct and forget, and a [notes vault](docs/stackchan/second-brain.md).
- **Where you have been**, in words and on a map ([places](docs/places.md), [movement](docs/movement.md)).
- **What to act on.** [Updates](docs/updates.md) suggests; it never acts.
- **When a price, stock or ticket changes** ([watches](docs/stackchan/watch.md)).
- **The web, [research papers](docs/science-search.md), [the Times](docs/nyt.md) and
  [U.S. government sources](docs/america.md)**, and your Google Meet calls ([Meet](docs/stackchan/meet.md)).

**Control your devices**

- [Lights](docs/lights.md), [Spotify](docs/spotify.md), [Fire TV](docs/firetv.md), an
  [OBSBOT camera](docs/obsbot.md) and [Pika, a robot car](docs/pika.md). These are the owner's
  picks; `eve-bridge app new <name>` adds [your own](docs/adding-an-app.md).
- Hand the chat to Meta's [Muse](docs/muse.md) on a Raspberry Pi.

**What it will not do by itself.** Sending, deleting, buying, publishing and changing permissions
wait for your yes, and code enforces that, not a model
([the rules](docs/stackchan/telegram.md#the-rules-and-why-they-are-code)).

## Get started

eve runs on a Mac and is used from an iPhone. The whole setup is about an hour;
every step below ends with a check, because what goes wrong in this project goes
wrong silently. If an agent (Claude Code, Codex) is doing the setup for you, point it
at [AGENTS.md](AGENTS.md): the same steps with the checks and the house rules.
Step 0 is the other way in: eve lite, one command and no iPhone app.

### 0. One command: eve lite (no iPhone app, no Xcode)

On an Apple-silicon Mac with macOS 14 or later:

```bash
curl -fsSL https://github.com/gurul/eve_01/releases/latest/download/install-lite.sh | bash
```

eve lite needs no Xcode tools, Homebrew or git, and you paste no key. Setup is two sign-ins in
the browser: OpenRouter for the models, and Composio for the apps (optional). eve is then a web
page at `http://localhost:48780`, and a phone or laptop on the same Wi-Fi pairs by QR code. It
has the chat, memory, web search, watches, push-to-talk voice and Composio's apps. It has no Mac
tasks, devices, Telegram or iPhone app. One macOS user has full eve or eve lite, not both.
Everything else is in [eve lite](docs/lite.md).

### 1. The Mac

**One line.** On a Mac with [Homebrew](https://brew.sh):

```bash
curl -fsSL https://raw.githubusercontent.com/gurul/eve_01/main/install.sh | bash
```

[`install.sh`](install.sh) clones eve to `~/eve`, builds the venv, installs
`cloudflared` and `qrencode`, asks for the keys below, and installs the
hooks and the login service (the hooks are the [Rust binaries](docs/rust.md) when
`cargo` is installed, else Python). It never overwrites a key you already set. Run it
again to update. Options go after `bash -s --`: `--dir PATH`, `--no-service`,
`--yes` (ask nothing). It ends with the steps it cannot do for you: the macOS
permissions and the check. Then go to [2. The iPhone](#2-the-iphone).

**By hand**, the same steps:

You need macOS 14 or later, Python 3.12, Homebrew, and these keys in
`~/.config/eve-bridge/env` (mode 600, one `KEY=VALUE` per line):

| Key | Where it comes from |
|---|---|
| `OPENROUTER_API_KEY` | [openrouter.ai](https://openrouter.ai). Required: eve's brain starts only with it. |
| `EVE_TELEGRAM_TOKEN`, `EVE_TELEGRAM_OWNER` | A bot token from **@BotFather** (`/newbot`) and your numeric user id from **@userinfobot**. eve's brain needs them even when Telegram is muted. |
| `ANTHROPIC_API_KEY` (optional) | [console.anthropic.com](https://console.anthropic.com). Claude models are then called on Anthropic instead of through OpenRouter. |
| `OPENAI_API_KEY` (optional) | [platform.openai.com](https://platform.openai.com). OpenAI's models are then called on OpenAI. The wake-word voice needs it. |

[Which model uses which key](docs/openrouter.md).

```bash
git clone https://github.com/gurul/eve_01 eve && cd eve
python3.12 -m venv bridge/.venv
bridge/.venv/bin/python -m pip install -e './bridge[dev,miniapp]'
brew install cloudflared qrencode               # the phone's tunnel, and pairing by QR code
mkdir -p ~/.config/eve-bridge && touch ~/.config/eve-bridge/env && chmod 600 ~/.config/eve-bridge/env
```

```dotenv
# ~/.config/eve-bridge/env (a comment needs its own line: after a value it becomes part of the value)
OPENROUTER_API_KEY=...
EVE_TELEGRAM_TOKEN=...
EVE_TELEGRAM_OWNER=123456789
# the iPhone app and calls only; 1 also answers on Telegram
EVE_TELEGRAM=app
# the phone's door, a Cloudflare quick tunnel
EVE_MINIAPP=1
# transcripts and the nightly dream; off without this line
EVE_MEMORY=1
# send your files to people by iMessage or email, on your yes
EVE_SHARE=1
```

Install the Claude Code hooks and the login service (both commands; `--service`
installs only the service):

```bash
bridge/.venv/bin/eve-bridge install
bridge/.venv/bin/eve-bridge install --service --serial-port '/dev/cu.usbmodem*'
```

Optional, faster hooks: `(cd rust && cargo build --release -p eve-hooks)`, then
`bridge/.venv/bin/eve-bridge install --hooks-dir rust/target/release` registers
the Rust hook binaries in place of the Python ones ([eve in Rust](docs/rust.md)).

In **System Settings → Privacy & Security**, give the venv's Python (the exact
binary `eve-bridge ears-check` prints) **Microphone**, **Accessibility** and
**Screen Recording**. macOS grants these to the interpreter, not to a terminal.

**Check:** `bridge/.venv/bin/eve-bridge status` lists the hooks and
`Service (launchd): loaded`; `tail -40 ~/Library/Logs/eve-bridge.log` shows a
`code: … @ <commit>` line and `miniapp: live at https://….trycloudflare.com`.
After any change to the env file:
`launchctl kickstart -k gui/$(id -u)/com.github.eve-bridge.daemon`.

### 2. The iPhone

Eve Link needs Xcode 26 and `brew install xcodegen`. The project is signed with
the owner's team (`DEVELOPMENT_TEAM` in `ios/EveLink/project.yml`); set your own
team id there for both targets. A free Apple ID works, with a reinstall every 7 days;
`eve-bridge refresh schedule` reminds you every Friday ([the weekly refresh](docs/refresh.md)).

```bash
sh ios/EveLink/build.sh --install            # phone unlocked, same network or a cable
bridge/.venv/bin/eve-bridge link pair     # prints the pairing link and a QR code
```

Scan the code with the iPhone's camera and tap **Open in Eve Link**. The link
holds the pairing token, so it is for your phone only. Open the app, go to voice
mode (top right) and allow the microphone. Then **Settings → Action Button →
Controls → Eve Link → Talk to eve**, and keep Live Activities on for Eve
Link ([the Action Button](docs/action-button.md), [voice mode](docs/voice-mode.md)).

For notifications, install **ntfy** from the App Store, run
`eve-bridge notify topic`, subscribe to that topic in ntfy, then
`eve-bridge notify test` ([notifications](docs/notifications.md)).

**Check:** type "hi" in the app and get an answer; in voice mode, press the Action
Button and ask the time. eve's face looks at you, your words show under it, and
the reply plays with captions.

### 3. Your apps and your devices (optional)

- **Gmail, Calendar, Drive, Contacts:** `EVE_APPS=1`, a Google Cloud OAuth
  client saved as `~/.config/eve-bridge/google-oauth-client.json`, then
  `eve-bridge apps login google` ([connected accounts](docs/apps.md#set-it-up)). Gmail
  sends only after your yes on the whole email; routine private calendar and Drive edits run; consequential changes ask;
  Contacts only looks.
- **GitHub and Maps:** `EVE_GITHUB_MCP_TOKEN` and `EVE_GOOGLE_MAPS_KEY`
  in the env file. eve learns your repositories so "my car repo" is found.
- **Research papers in computer tasks:** `ALPHAXIV_API_KEY` in the env file
  ([alphaxiv](docs/codex-computer-use/README.md#research-papers-alphaxiv)).
- **Slack, Notion, Linear:** through Composio, `EVE_COMPOSIO=1` and
  `COMPOSIO_API_KEY` ([the apps](docs/stackchan/telegram.md#the-apps-composio)).
- **Lights, Spotify, Fire TV:** [lights](docs/lights.md#set-up),
  [Spotify](docs/spotify.md#setup-log-in-once), [Fire TV](docs/firetv.md#setup-on-the-tv).
  Each is on as soon as its one-time setup has run.
- **Pika, the robot car:** `EVE_PIKA=1` and `~/.config/eve-bridge/pika.json`
  ([Pika](docs/pika.md#setting-it-up)).
- **The OBSBOT webcam:** plug it in and run `eve-bridge obsbot setup` (needs Apple's command line tools); OBSBOT
  Center only for tracking and the AI modes ([OBSBOT](docs/obsbot.md#set-up)).
- **A face on the desk:** the M5StackChan robot ([build](docs/stackchan/build.md),
  [voice](docs/stackchan/voice.md); the wake-word voice needs `OPENAI_API_KEY`) and the Home Assistant Voice PE controller
  ([Voice PE](docs/voice-pe.md), `EVE_CONTROLLER_SERIAL=<its USB serial>`).
- **The Mac menu-bar app and widget:** [widget](docs/stackchan/widget.md).

<details>
<summary><b>Troubleshooting</b></summary>

- **The phone says "Pair Eve Link first":** run `eve-bridge link pair` again
  and open the new link on the phone.
- **A call connects but eve never answers:** `grep -E "but off|OPENROUTER" ~/Library/Logs/eve-bridge.log`;
  the brain needs the bot token, the owner id and the OpenRouter key.
- **A Google app answers HTTP 403 "has not been used in project":** enable that API in
  your Cloud project (Gmail, Calendar, Drive, People) and wait a minute.
- **`build.sh --install` fails with CoreDeviceError 4016:** the phone is locked.
- **Wakes but stalls:** [voice troubleshooting](docs/stackchan/voice.md#when-eve-hears-you-and-then-sits-still).
- **Sees camera frames but stops following faces:** [face tracking](docs/stackchan/vision.md#following-whoever-is-talking).
- **Noise between chirps on the robot:** reflash; the [build guide](docs/stackchan/build.md)
  has the timed isolation tests.
- Every silent failure met on a clean machine, with its evidence: [SETUP-ISSUES.md](docs/SETUP-ISSUES.md).

</details>

## How it works

<p align="center">
  <img src="docs/assets/eve-architecture.svg" alt="eve, the daemon on the Mac, in the middle. On the left: Eve Link, the widget and the Action Button in your pocket; StackChan and Voice PE on the desk (optional). On the right: lights, Spotify, the Fire TV and Pika, the robot car, in the room; Codex, Claude Code and the diary and memory on the Mac; the model providers. Telegram is optional." width="100%">
</p>

- **One brain, several doors.** Eve Link, push-to-talk calls, the Mini App and Telegram all use
  the same chat brain (the `chat/` package), so they share its tools and its history. The phone
  reaches the Mac through a Cloudflare tunnel. The wake word has its own live voice.
- **Claude answers the chat.** Smaller and larger models do other jobs, each called on its own
  maker's key when you have one, else through OpenRouter ([models and keys](docs/openrouter.md)).
- **Code decides what is allowed.** Every tool has a policy, and code asks you before a
  consequential one runs. Simple commands such as "lights off" run with no model at all.
- **Memory is files.** Transcripts stay on the Mac, and a nightly "dream" (`memory/records.py`)
  turns them into records you can edit.
- **Boards move by themselves.** The robot's firmware runs its eyes, head and chirps between
  the Mac's messages ([firmware design](DESIGN.md)).

Why it is built this way: [ethos](docs/ethos.md).

More: [system design](docs/system-design.md) (diagrams and components),
[where the code lives](docs/code-layout.md), and
[what carries a request](docs/stackchan/routing.md).

## Data and controls

eve's files live on the Mac, in `~/.config/eve-bridge/`. Requests still go out: chat, calls,
searches and computer tasks send the text, audio or screenshots they need to the model
providers, and each connected service gets its own requests. The wake word is detected on the
Mac, and lights, the TV and the car stay on your local network.
[What leaves the Mac, and what is kept](docs/data-and-privacy.md) has the full tables.

- Memory, Telegram, connected accounts and file sharing are off until you turn them on.
- `eve-bridge mic off` stops the wake word's microphone until you turn it back on. The Voice PE's
  button still opens the Mac's microphone while you hold it.
- **Turn eve off / on** is in the menu-bar app and the desktop widget.
- "Stop" ends a computer task. "Forget that" shows what would be removed, then asks.

## Development

Read [AGENTS.md](AGENTS.md) first: it has the rules of the repository, for people and agents. Then,
from the repository root:

```bash
bridge/.venv/bin/python -m pip install -e './bridge[dev]'
(cd bridge && .venv/bin/pytest -q -n 8 --dist loadgroup)     # ~2.5 min on 8 workers; ~13 min without -n
(cd bridge && .venv/bin/ruff check src/ tests/)
(cd rust && cargo test --release)                              # the Rust hooks (docs/rust.md)
```

- **Live tests.** A plain run never touches this Mac's real services. Tests marked
  `live` write to the real claude-mem worker or launch a real Chromium, so they run only
  when asked: `(cd bridge && EVE_LIVE=1 .venv/bin/pytest -q -m live)`.
- **Routing evals.** These call Jev, which receives the request text, and print their
  ship decision: `(cd bridge && .venv/bin/python tools/route_eval.py [--quit | --browser | --model jev --native])`.
  The app router's is `tools/app_route_eval.py [--fit | --holdout | --holdout2 | --report]`
  ([app router](docs/app-router.md#commands)).
- **Firmware.** Host tests live in `firmware/claude_pet_stackchan/host/`; the
  [build guide](docs/stackchan/build.md) covers hardware setup and bench conventions.
- **iPhone and widget logic, on the Mac.** `sh ios/EveLink/Tests/run.sh` and
  `sh widget/Tests/run.sh`.
- **The docs.** `(cd bridge && .venv/bin/pytest -q tests/test_docs_links.py)` fails on a link
  that does not resolve.

Hardware, live APIs and macOS-specific integrations need their own setup.

## Maintainers

- Gurucharan Lingamallu
- Saharsh Maloo

## Credits

The firmware began as [anthropics/claude-desktop-buddy](https://github.com/anthropics/claude-desktop-buddy)
and the bridge as [SnowWarri0r/eve-bridge](https://github.com/SnowWarri0r/eve-bridge).
Other foundations include FluxGarage RoboEyes, sherpa-onnx, M5Stack's libraries,
and OpenAI's computer-use sample; the chirps draw on Marcelo Larios' R2D2 sound
generator. Practice references and web lookups use TinyFish. Research behind the affect engine and diary
is cited in [personality.md](docs/stackchan/personality.md).

## License

eve is copyright 2026 its two [maintainers](#maintainers), Gurucharan Lingamallu and Saharsh Maloo, and both
license it under the [PolyForm Noncommercial License 1.0.0](LICENSE.md): use it, study it, change it and share it for
personal, research, hobby and other noncommercial purposes, and for charities, schools and public bodies. No
commercial use. Portions of `bridge/` come from software by Snow under the MIT License and stay under it
([bridge license](bridge/LICENSE)).

See also the [canvas attribution](bridge/web-canvas/LICENSE.md),
[tldraw license](bridge/web-canvas/TLDRAW-LICENSE.md), and bundled font license
notices for the respective components.
