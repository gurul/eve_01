# Where the code lives

eve is one Python daemon, a small Rust crate for the Claude Code hooks, an iPhone app, a Mac
widget and two boards' firmware.

| Folder | What it is |
|---|---|
| `bridge/src/eve_bridge/` | the daemon (the packages below) |
| `bridge/tests/`, `bridge/tools/` | its tests; its evals and one-off checks |
| `rust/` | the Claude Code hooks, where start-up time is the whole cost ([eve in Rust](rust.md)) |
| `ios/EveLink/` | the iPhone app, its widget and its web sources |
| `widget/` | the Mac menu-bar app and desktop widget |
| `firmware/` | the StackChan and Voice PE firmware |
| `pi/` | what runs on the Raspberry Pi |
| `past-experiments/` | retired hardware and its firmware; nothing here is built or imported |

The rest: `docs/` ([the guides](README.md)), `tools/` (flashing, demos, nightly updaters), and at the
top `install.sh` (full eve) and `install-lite.sh` (eve lite's one-line installer: uv, its own Python and
hash-pinned wheels into `~/.eve-lite`).

## The daemon's packages

Only the entry points sit at the top: `cli.py` (the `eve-bridge` command) and `daemon.py` (the
process that wires everything together). Every other module is in the package for its job:

| Package | Its job |
|---|---|
| `host` | the daemon's parts, one module each, that `daemon.py` puts together |
| `commands` | the `eve-bridge` subcommands that `cli.py` starts |
| `core` | settings, the local socket, spending, the turn ledger, the tool gate, the login service |
| `models` | the model providers: OpenRouter, OpenAI, Anthropic, the typed-decision models |
| `routing` | which engine, toolset or app a request belongs to |
| `chat` | the chat brain every door shares. `telegram.py` starts and stops it and runs a turn; the `inlet_*.py` files hold the rest of its methods by job (a message in, replies, questions, Mac tasks, the relay, history, tools, calls, the chief); `prompts.py` and `tool_offer.py` are what the model reads, `model_call.py` is the request, `bot_api.py` is Telegram's API. The map is in `telegram.py`'s docstring |
| `link` | what Eve Link and the Mini App talk to |
| `voice` | the wake word, calls, live voice, room notes, Meet |
| `memory` | transcripts, records, the dream, the search indexes, the diary, the notes vault |
| `computer` | computer tasks: Codex, the browser lanes, the click lanes, the vault |
| `coding` | Claude Code and Codex sessions on this Mac |
| `robot` | the boards: links, face, head, camera, sound, idle life |
| `apps` | the owner's apps, one module and one registry line each ([adding an app](adding-an-app.md)) |
| `services` | connected accounts, web search, watches, other lookups |
| `chief` | the chief of staff |
| `lite` | [eve lite](lite.md) |
| `learning`, `hooks`, `app_template` | the lesson workspace; the Python hooks; what `eve-bridge app new` writes |

## Rules

- A new module goes into the package for its job. `bridge/tests/test_layout.py` fails when one is
  left at the top level, when a package has no docstring, or when a data file is not packed into the wheel.
- A data file sits beside the module that reads it.
- The names `eve_bridge.cli`, `eve_bridge.daemon` and `eve_bridge.hooks.*` are fixed: the login
  service and Claude Code's settings start them by name.
