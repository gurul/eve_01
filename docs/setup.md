# Set up eve

The full setup on a Mac and an iPhone. The [README](../README.md#get-started) has the short version.

## Get started

eve runs on a Mac and is used from an iPhone. The whole setup is about an hour;
every step below ends with a check, because what goes wrong in this project goes
wrong silently. If an agent (Claude Code, Codex) is doing the setup for you, point it
at [AGENTS.md](../AGENTS.md): the same steps with the checks and the house rules.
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
Everything else is in [eve lite](lite.md).

### 1. The Mac

**One line.** On a Mac with [Homebrew](https://brew.sh):

```bash
curl -fsSL https://raw.githubusercontent.com/gurul/eve_01/main/install.sh | bash
```

[`install.sh`](../install.sh) clones eve to `~/eve`, builds the venv, installs
`cloudflared` and `qrencode`, asks for the keys below, and installs the
hooks and the login service (the hooks are the [Rust binaries](rust.md) when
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

[Which model uses which key](openrouter.md).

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
the Rust hook binaries in place of the Python ones ([eve in Rust](rust.md)).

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
`eve-bridge refresh schedule` reminds you every Friday ([the weekly refresh](refresh.md)).

```bash
sh ios/EveLink/build.sh --install            # phone unlocked, same network or a cable
bridge/.venv/bin/eve-bridge link pair     # prints the pairing link and a QR code
```

Scan the code with the iPhone's camera and tap **Open in Eve Link**. The link
holds the pairing token, so it is for your phone only. Open the app, go to voice
mode (top right) and allow the microphone. Then **Settings → Action Button →
Controls → Eve Link → Talk to eve**, and keep Live Activities on for Eve
Link ([the Action Button](action-button.md), [voice mode](voice-mode.md)).

For notifications, install **ntfy** from the App Store, run
`eve-bridge notify topic`, subscribe to that topic in ntfy, then
`eve-bridge notify test` ([notifications](notifications.md)).

**Check:** type "hi" in the app and get an answer; in voice mode, press the Action
Button and ask the time. eve's face looks at you, your words show under it, and
the reply plays with captions.

### 3. Your apps and your devices (optional)

- **Gmail, Calendar, Drive, Contacts:** `EVE_APPS=1`, a Google Cloud OAuth
  client saved as `~/.config/eve-bridge/google-oauth-client.json`, then
  `eve-bridge apps login google` ([connected accounts](apps.md#set-it-up)). Gmail
  sends only after your yes on the whole email; routine private calendar and Drive edits run; consequential changes ask;
  Contacts only looks.
- **GitHub and Maps:** `EVE_GITHUB_MCP_TOKEN` and `EVE_GOOGLE_MAPS_KEY`
  in the env file. eve learns your repositories so "my car repo" is found.
- **Research papers in computer tasks:** `ALPHAXIV_API_KEY` in the env file
  ([alphaxiv](codex-computer-use/README.md#research-papers-alphaxiv)).
- **Slack, Notion, Linear:** through Composio, `EVE_COMPOSIO=1` and
  `COMPOSIO_API_KEY` ([the apps](stackchan/telegram.md#the-apps-composio)).
- **Lights, Spotify, Fire TV:** [lights](lights.md#set-up),
  [Spotify](spotify.md#setup-log-in-once), [Fire TV](firetv.md#setup-on-the-tv).
  Each is on as soon as its one-time setup has run.
- **Pika, the robot car:** `EVE_PIKA=1` and `~/.config/eve-bridge/pika.json`
  ([Pika](pika.md#setting-it-up)).
- **The OBSBOT webcam:** plug it in and run `eve-bridge obsbot setup` (needs Apple's command line tools); OBSBOT
  Center only for tracking and the AI modes ([OBSBOT](obsbot.md#set-up)).
- **A face on the desk:** the M5StackChan robot ([build](stackchan/build.md),
  [voice](stackchan/voice.md); the wake-word voice needs `OPENAI_API_KEY`) and the Home Assistant Voice PE controller
  ([Voice PE](voice-pe.md), `EVE_CONTROLLER_SERIAL=<its USB serial>`).
- **The Mac menu-bar app and widget:** [widget](stackchan/widget.md).

<details>
<summary><b>Troubleshooting</b></summary>

- **The phone says "Pair Eve Link first":** run `eve-bridge link pair` again
  and open the new link on the phone.
- **A call connects but eve never answers:** `grep -E "but off|OPENROUTER" ~/Library/Logs/eve-bridge.log`;
  the brain needs the bot token, the owner id and the OpenRouter key.
- **A Google app answers HTTP 403 "has not been used in project":** enable that API in
  your Cloud project (Gmail, Calendar, Drive, People) and wait a minute.
- **`build.sh --install` fails with CoreDeviceError 4016:** the phone is locked.
- **Wakes but stalls:** [voice troubleshooting](stackchan/voice.md#when-eve-hears-you-and-then-sits-still).
- **Sees camera frames but stops following faces:** [face tracking](stackchan/vision.md#following-whoever-is-talking).
- **Noise between chirps on the robot:** reflash; the [build guide](stackchan/build.md)
  has the timed isolation tests.
- Every silent failure met on a clean machine, with its evidence: [SETUP-ISSUES.md](SETUP-ISSUES.md).

</details>
