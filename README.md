<p align="center">
  <img src="docs/assets/eve-eyes.png" alt="eve: two white eyes on black" width="100%">
</p>

<h1 align="center">eve</h1>

<p align="center">
  <b>A personal AI companion that runs on your Mac and answers from your iPhone.</b><br>
  It chats, does tasks on the computer, runs the lights and music, watches prices and tickets, and asks before it acts.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python%203.12-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/Swift-F05138?style=flat-square&logo=swift&logoColor=white" alt="Swift">
  <img src="https://img.shields.io/badge/Rust-000000?style=flat-square&logo=rust&logoColor=white" alt="Rust">
  <img src="https://img.shields.io/badge/C%2B%2B-00599C?style=flat-square&logo=cplusplus&logoColor=white" alt="C++">
  <img src="https://img.shields.io/badge/TypeScript-3178C6?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript">
  <br>
  <img src="https://img.shields.io/badge/macOS%2014%2B-000000?style=flat-square&logo=apple&logoColor=white" alt="macOS 14+">
  <img src="https://img.shields.io/badge/iOS%20app-000000?style=flat-square&logo=apple&logoColor=white" alt="iOS app">
  <img src="https://img.shields.io/badge/Claude-D97757?style=flat-square&logo=claude&logoColor=white" alt="Claude">
  <img src="https://img.shields.io/badge/OpenAI-412991?style=flat-square" alt="OpenAI">
  <img src="https://img.shields.io/badge/OpenRouter-6467F2?style=flat-square" alt="OpenRouter">
  <img src="https://img.shields.io/badge/MCP-000000?style=flat-square&logo=modelcontextprotocol&logoColor=white" alt="MCP">
  <img src="https://img.shields.io/badge/Cloudflare%20Tunnel-F38020?style=flat-square&logo=cloudflare&logoColor=white" alt="Cloudflare Tunnel">
  <img src="https://img.shields.io/badge/ESP32--S3-E7352C?style=flat-square&logo=espressif&logoColor=white" alt="ESP32-S3">
</p>

<p align="center">
  <a href="docs/assets/eve-launch.mp4">Launch video</a> ·
  <a href="#get-started">Get started</a> ·
  <a href="docs/system-design.md">System design</a> ·
  <a href="docs/README.md">All the guides</a>
</p>

## Overview

A Python daemon on the Mac holds the chat, the tools and the memory. You reach it from **Eve Link**, its
iPhone app, by text, by voice or with the Action Button. On the desk it can also have a face (an
M5StackChan robot) and a button and dial (a Home Assistant Voice PE). Each of these is optional.

Two ideas shape the design:

- **Code decides what is allowed, not a model.** Sending, deleting, buying, publishing and changing
  permissions wait for your yes ([the rules](docs/stackchan/telegram.md#the-rules-and-why-they-are-code)).
- **Memory is files you own.** Transcripts stay on the Mac in files you can read, correct and forget
  ([memory](docs/stackchan/memory.md)).

## Features

| Area | What eve can do |
|---|---|
| **Talk to it** | [Chat](docs/app-chat.md) with tables, charts and pictures, [voice mode](docs/voice-mode.md), the [Action Button](docs/action-button.md), a [home-screen widget](docs/widget.md), "hey eve" [on the desk](docs/stackchan/voice.md), or [Telegram](docs/stackchan/telegram.md) |
| **Get things done** | [Tasks on the Mac](docs/stackchan/routing.md#how-a-computer-task-is-routed-now) through computer use, [mail, calendar and files](docs/apps.md), [Claude Code sessions](docs/work-sessions.md) answered from the phone, [OpenTable](docs/opentable.md) and [Ticketmaster](docs/events.md) |
| **Know things** | [Memory](docs/stackchan/memory.md) and a [notes vault](docs/stackchan/second-brain.md), [places](docs/places.md), [price and ticket watches](docs/stackchan/watch.md), [research papers](docs/science-search.md), [suggestions](docs/updates.md) |
| **Control devices** | [Lights](docs/lights.md), [Spotify](docs/spotify.md), [Fire TV](docs/firetv.md), an [OBSBOT camera](docs/obsbot.md), [Pika the robot car](docs/pika.md), and Meta's [Muse](docs/muse.md) on a Raspberry Pi |
| **Stay safe** | A [vault](docs/vault.md) fills saved logins and cards by code, so no model sees them |

Every feature, its switch and its default are in [the feature list](docs/features.md).

## Tech stack

| Area | Built with |
|---|---|
| Mac daemon (`bridge/`) | Python 3.12, asyncio, Playwright, PyObjC, pytest, Ruff |
| iPhone app (`ios/`) and Mac widget (`widget/`) | Swift, SwiftUI, XcodeGen |
| Claude Code hooks (`rust/`) | Rust, for a 2 ms median start to exit instead of 29 ms ([measurements](docs/rust.md)) |
| Robot and desk firmware (`firmware/`) | C++ on ESP32-S3 |
| Models | Claude, OpenAI models, and others through OpenRouter ([which model uses which key](docs/openrouter.md)) |
| Connectivity | Cloudflare Tunnel, MCP, Composio, Google APIs |

## How it works

<p align="center">
  <img src="docs/assets/eve-architecture.svg" alt="eve, the daemon on the Mac, in the middle. On the left: Eve Link, the widget and the Action Button in your pocket; StackChan and Voice PE on the desk (optional). On the right: lights, Spotify, the Fire TV and Pika, the robot car, in the room; Codex, Claude Code and the diary and memory on the Mac; the model providers. Telegram is optional." width="100%">
</p>

- **One brain, several doors.** Eve Link, push-to-talk calls, the Mini App and Telegram share one chat
  brain, its tools and its history. The phone reaches the Mac through a Cloudflare tunnel.
- **The right amount of model.** Claude answers the chat, smaller and larger models do other jobs, and
  simple commands such as "lights off" run with no model at all.
- **Every tool has a policy.** Code asks you before a consequential one runs.
- **A nightly "dream"** turns transcripts into records you can edit.

Read more: [system design](docs/system-design.md), [where the code lives](docs/code-layout.md),
[what carries a request](docs/stackchan/routing.md) and [why it is built this way](docs/ethos.md).

## Get started

### The quick way: eve lite

No Xcode, Homebrew, git or pasted keys. On an Apple silicon Mac with macOS 14 or later:

```bash
curl -fsSL https://github.com/gurul/eve_01/releases/latest/download/install-lite.sh | bash
```

eve lite is a web page on your Mac with the chat, memory, web search, watches and push-to-talk voice. It
has no Mac tasks, devices, Telegram or iPhone app. Details: [eve lite](docs/lite.md).

### 1. The Mac

Full eve needs macOS 14 or later, [Homebrew](https://brew.sh), an
[OpenRouter](https://openrouter.ai) key and a Telegram bot token:

```bash
curl -fsSL https://raw.githubusercontent.com/gurul/eve_01/main/install.sh | bash
```

[`install.sh`](install.sh) asks for the keys, installs the login service, and ends with the macOS
permissions it cannot grant for you. It never overwrites a key, so run it again to update.

### 2. The iPhone

Eve Link needs Xcode 26 and your own team id in `ios/EveLink/project.yml`:

```bash
sh ios/EveLink/build.sh --install            # phone unlocked, same network or a cable
bridge/.venv/bin/eve-bridge link pair        # prints the pairing link and a QR code
```

### 3. Everything else

The [setup guide](docs/setup.md) has the install by hand, the check after each step, every optional app
and device, and [troubleshooting](docs/SETUP-ISSUES.md). If an agent is doing the setup, point it at
[AGENTS.md](AGENTS.md).

## Data and controls

eve's files live on the Mac, in `~/.config/eve-bridge/`. Chat, calls, searches and computer tasks send the
text, audio or screenshots they need to the model providers, and each connected service gets its own
requests. The wake word is detected on the Mac. Memory, Telegram, connected accounts and file sharing are
off until you turn them on. [What leaves the Mac, and what is kept](docs/data-and-privacy.md) has the full
tables.

## Development

Read [AGENTS.md](AGENTS.md) first: it has the rules of the repository, for people and agents.

```bash
bridge/.venv/bin/python -m pip install -e './bridge[dev]'
(cd bridge && .venv/bin/pytest -q -n 8 --dist loadgroup)     # ~2.5 min on 8 workers
(cd bridge && .venv/bin/ruff check src/ tests/)
(cd rust && cargo test --release)
```

A plain run never touches the Mac's real services. Live tests, routing evals, firmware and iPhone tests
are in [the development guide](docs/development.md).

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

Copyright 2026 Gurucharan Lingamallu and Saharsh Maloo, under the
[PolyForm Noncommercial License 1.0.0](LICENSE.md): free to use, study, change and share for noncommercial
purposes. No commercial use. Portions of `bridge/` come from software by Snow under the MIT License and
stay under it ([bridge license](bridge/LICENSE)). See also the
[canvas attribution](bridge/web-canvas/LICENSE.md), the
[tldraw license](bridge/web-canvas/TLDRAW-LICENSE.md) and the bundled font license notices.
