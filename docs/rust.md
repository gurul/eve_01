# eve in Rust: the hooks

eve's daemon is Python (`bridge/`). Rust runs one part of eve: the Claude Code hooks.

A hook is a process Claude Code starts for every event it reports: each tool call
starts two (PreToolUse and PostToolUse), each prompt one, each session two more.
The hook reads one JSON object on stdin, sends one message to the daemon's socket
(`/tmp/eve-bridge.sock`), and prints Claude Code's answer. Most of its time is
starting up, and starting up is what Rust is fast at.

Measured on the owner's Mac (2026-12-15, the same input against a test socket,
identical output and exit code):

| Process | Median start to exit |
|---|---|
| Python (`python -I -m eve_bridge.hooks.posttooluse`) | 29 ms |
| Rust (`eve-hook-posttooluse`) | 2.0 ms |
| `/usr/bin/true`, the floor for any process | 1.4 ms |

That is about 50 ms saved on every tool call, and about a minute a day at the
2,300 hook events a day of 2026-12-01 to 14. The daemon itself stays Python: it is
long-running, so start-up time does not matter there, and the Python daemon is the one
that is tested live every day.

## What is in `rust/`

| Crate | What it is |
|---|---|
| `crates/eve-hooks` | the eight hook binaries, `eve-hook-<name>`: `pretooluse`, `posttooluse`, `permission-request`, `session-start`, `session-end`, `user-prompt-submit`, `stop`, `notification`. Each one is the Python hook of the same name in `bridge/src/eve_bridge/hooks/`. |
| `crates/eve-ipc` | the socket client the hooks use: the same newline-delimited JSON messages as `bridge/src/eve_bridge/core/ipc.py`, the same `EVE_BRIDGE_SOCK` override. The client side only: the server is the Python daemon. |

Each crate's `PARITY.md` lists where it matches the Python code and the few
places where it cannot, with the test that covers each one.

## Install

`install.sh` builds the hooks and registers them when `cargo` is installed, and
registers the Python hooks when it is not. By hand, from a checkout:

```bash
brew install rust                                   # or rustup; any current stable toolchain
(cd rust && cargo build --release --locked -p eve-hooks)
bridge/.venv/bin/eve-bridge install --hooks-dir rust/target/release
```

`--hooks-dir` writes each hook into `~/.claude/settings.json` as the binary's path
followed by a comment naming the Python module (`'…/eve-hook-posttooluse' #
eve_bridge.hooks.posttooluse`). The comment is how `install` and `uninstall` know the
entry is eve's. Any later install replaces it: run `eve-bridge install` without
`--hooks-dir` to go back to the Python hooks. If any of the eight binaries is missing,
`install --hooks-dir` writes nothing and says how to build them.

After pulling a change to `rust/`, build again: `(cd rust && cargo build --release
-p eve-hooks)`. Claude Code starts the new binaries on the next event, so nothing
needs to restart.

## Changing eve

A change to `bridge/src/eve_bridge/hooks/` or to the request side of `ipc.py` lands
in the matching crate in the same commit (AGENTS.md rule 11). Check both:

```bash
(cd rust && cargo test --release)
bridge/.venv/bin/python -m pytest -q -c bridge/pyproject.toml --rootdir bridge \
  bridge/tests/test_installer.py bridge/tests/test_rust_hooks_parity.py
```

`test_installer.py` runs a registered Rust hook against a test socket and checks that
the daemon side receives the event. `test_rust_hooks_parity.py` runs every Python hook
and its built Rust binary on the same inputs and replies and compares the socket bytes,
stdout and exit code; it is skipped while the hooks are not built.

## What else could be Rust

Looked at on 2026-12-15. Only a process started for every event has a start-up cost
worth removing. Times are medians on the owner's Mac; counts are from the log of
2026-12-01 to 14 or from the code.

| Candidate | Now | How often | Most Rust could save | Verdict |
|---|---|---|---|---|
| The Claude Code hooks | 2.0 ms (29 in Python) | 2,300 a day | done: 60 s a day | Rust |
| The hooks, smaller (`lto`, one codegen unit, `panic = "abort"`) | 2.0 ms, 499 kB | 2,300 a day | nothing measurable; 403 kB | no |
| Transcript sweep when the daemon starts (502 files, 5.9 GB) | 7.1 s of CPU on a worker thread | 2 starts a day | at most 10 s a day: 2.6 s of it is reading | no |
| `vault_mcp`, the tool server of a Codex task | 24 ms | once per task | 22 ms of a task that takes minutes | no |
| The debrief app's script | 49 ms | under 1 a day | under 50 ms a day | no |
| The browser helper of a watch | 42 ms | per rendered page | nothing beside starting a browser | no |
| `eve-bridge` commands | 24 to 37 ms | typed by a person | not felt | no |
| `ps`, `pmset`, `osascript`, `adb` | 5 to 32 ms | on request | already native | no |
| The daemon | 0.7% CPU over 11.9 h | always on | see [the review](optimization-review.md#daemon-footprint-and-the-zig-question-2026-10-13) | no |

## The full port

On 2026-10-19 and 20 the whole daemon was ported to Rust (158 crates, one per Python
module) and ran as the owner's daemon for an afternoon. It passed its parity checks,
but live use found problems the checks did not: macOS privacy prompts that block a
launchd process without any message, a missing Bluetooth usage string that aborted
the process, and a relay that stayed silent. The Python daemon had none of these, so
it stays the daemon. The full port is kept under the git tag `rust-port-full`:

```bash
git checkout rust-port-full -- rust/      # to look at it or pick a crate from it
```
