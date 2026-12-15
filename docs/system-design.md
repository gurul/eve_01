# System design

eve runs on a Mac. Eve Link and the optional desk devices are interfaces to that
host; the iPhone does not run the brain. The diagrams show logical components and
their main connections, rather than every module or optional integration.

## Full eve

```mermaid
flowchart TB
    subgraph surfaces["Owner interfaces"]
        phone["Eve Link on iPhone<br/>Chat, photos, voice, Apps and Work"]
        mini["Optional Mini App"]
        telegram["Optional Telegram door"]
        desktop["Mac app, widget and CLI"]
        desk["Optional Voice PE and StackChan"]
    end

    tunnel["Cloudflare tunnel<br/>HTTPS and secure WebSocket"]

    subgraph host["Mac host: Python asyncio daemon"]
        lifecycle["daemon.py<br/>Startup and component coordination"]
        api["miniapp.py, stick_link.py, link_chat.py<br/>Authenticated phone and web endpoints"]
        calls["phone_call.py, desk_call.py<br/>Push-to-talk transcription and reply audio"]
        ipc["Local JSON IPC<br/>CLI, hooks and native UI"]
        body["USB serial and controller links<br/>Face, head, camera, buttons and audio"]
        wake["Local wake-word detection<br/>Separate live voice backend"]
        brain["telegram.py: TelegramInlet<br/>Shared chat and push-to-talk brain"]
        routing["Code shortcuts and tool routing<br/>App commands, tool selection and search"]
        gate["Code-enforced tool policies<br/>tool_gate.py, consent.py and executor approvals"]
        registry["app_registry.py and app modules<br/>Enabled tools, controls and phone sheets"]
        accounts["Connected-account adapters<br/>Google REST, GitHub and Maps MCP, Composio"]
        tasks["Computer-task routing<br/>Browser lanes and Codex Computer Use"]
        jobs["Watches, chief and Updates<br/>Background checks, jobs and suggestions"]
        memory["Memory and local stores<br/>Chat log, opt-in transcripts, records,<br/>profile, dream, mem0 and notes vault"]
        places["phone_location.py and places.py<br/>Latest fix, places history, habits,<br/>digests and where things are"]
        coding["Claude Code hooks and work sessions<br/>Session updates, questions and replies"]
        notify["notify.py<br/>Phone notifications"]
    end

    subgraph services["External services and devices"]
        models["Model providers<br/>Anthropic, OpenAI, and OpenRouter for the rest"]
        live["OpenAI live voice<br/>Optional wake-word voice path"]
        apps["Lights, Spotify, Fire TV,<br/>OBSBOT, Pika and custom apps"]
        connected["Google, GitHub, Maps,<br/>Slack, Notion, Linear and other accounts"]
        computer["Browser and Mac applications"]
        search["Search and web-reading providers"]
        ntfy["ntfy service and phone app"]
    end

    phone <-->|"Paired link"| tunnel
    mini <--> tunnel
    tunnel <--> api
    api <-->|"Chat and uploads"| brain
    api <-->|"Voice transport"| calls
    calls <-->|"Transcribed turns and replies"| brain
    telegram <-->|"Bot API: outbound HTTPS polling"| brain
    desktop <--> ipc
    ipc <--> brain
    desk <-->|"USB serial"| body
    body <--> calls
    body <--> wake
    wake <--> live
    wake -->|"Tool requests"| gate
    brain <--> models
    brain --> routing
    routing --> gate
    routing --> search
    gate <-->|"Required approval: exact act and owner yes"| brain
    gate --> registry
    gate --> accounts
    gate --> tasks
    registry <--> apps
    accounts <--> connected
    tasks <--> computer
    brain <--> memory
    wake <--> memory
    jobs <--> brain
    jobs <--> memory
    api -->|"Location fixes and iOS visits"| places
    brain <-->|"Place names and times, never coordinates"| places
    coding <--> ipc
    brain --> notify
    notify --> ntfy
```

`daemon.py` builds and connects the host components. Telegram transport is optional:
`EVE_TELEGRAM=app` retains `TelegramInlet` for Eve Link, calls and background jobs
without sending messages to Telegram. Voice PE presses record the Mac microphone;
Eve Link records the phone microphone. Wake-word voice uses a separate live backend.

The tool-policy box represents several code checks, including connected-account
policies and final approvals inside individual executors. Reads and routine
reversible work can proceed; consequential actions require the owner's approval.
When a turn has read outside content, the approval question must show the complete
act. A model's proposed action does not grant consent. Computer tasks also relay
their own permissions, progress and cancellation through eve.

Claude models are called on Anthropic and OpenAI models on OpenAI when their keys are set;
everything else goes through OpenRouter ([model keys](openrouter.md)). The separate live voice connection and
Codex's own sign-in or optional API billing are distinct paths. Device adapters use
their own protocols: LAN, BLE, USB, service APIs or MCP. Pika can stream video from
the Mac directly to the phone over WebRTC, with the tunnel as fallback; that media
path is omitted above for clarity.

Eve Link sends the phone's location fixes and, with Always permission, iOS's visits
(arrival and departure at a place, named by Apple Maps on the phone). `places.py`
keeps them in one owner-only SQLite file and turns them into places, home and work,
habits, day and week digests, and remembered things. The brain reads place names
and times from it, not coordinates: each turn's system context says where the owner
is, and four tools answer the rest (the fourth keeps the spots the owner pins). See [places](places.md).

Storage is on the Mac, but model requests and
enabled external integrations send the relevant inputs to their providers.

## eve lite

eve lite is an alternative deployment selected by `EVE_PROFILE=lite`. It starts
`lite.py` instead of the full daemon and reuses the shared chat, call, memory and
tool-policy components. It does not start the full deployment's device links,
desktop automation, coding sessions, or the phone's location and places history.

```mermaid
flowchart LR
    mac["Mac browser"]
    phone["Paired phone or laptop<br/>Same Wi-Fi"]

    subgraph host["Mac host: eve lite"]
        local["lite_web.py<br/>Local HTTP page"]
        lan["lite_web.py and lite_tls.py<br/>Authenticated LAN HTTPS page"]
        rtc["lite_rtc.py<br/>WebRTC chat DataChannel and voice audio"]
        brain["lite.py<br/>Shared TelegramInlet and PhoneCalls"]
        policy["Code-enforced tool policies"]
        connect["composio_connect.py<br/>Connected-account tools"]
        stores["Local chat log and opt-in memory<br/>Watches and nightly dream"]
    end

    models["OpenRouter"]
    apps["Composio and connected services"]

    mac <--> local
    local <--> brain
    phone <-->|"Page, pairing and signaling"| lan
    phone <-->|"Chat and push-to-talk"| rtc
    rtc <--> brain
    brain <--> models
    brain <--> stores
    brain --> policy
    policy <-->|"Required owner approval"| brain
    policy --> connect
    connect <--> apps
```

The lite phone path stays on the local network and does not need the full
deployment's Cloudflare tunnel or native iPhone app. Composio sign-in is optional;
OpenRouter sign-in enables the brain.

## Components

| Component | Implementation and responsibility |
|---|---|
| Robot firmware | Arduino C++ on ESP32-S3; M5StackChan BSP and M5Unified for hardware, RoboEyes for the face. Local state machines handle gaze, affect, conversation phases, motion and synthesised chirps. |
| Voice PE controller | `firmware/eve_voice_pe/` handles the button, encoder, ring and serial PCM playback. `robot/controller.py` keeps a separate controller link; `desk_call.py` records the Mac mic and adapts button presses to the shared call path. |
| Phone link | `ios/EveLink/` records the phone's microphone and plays eve's reply, as 24 kHz PCM over a WebSocket. `stick_link.py` authenticates the phone's WebSocket and adapts it to `phone_call.py`. |
| Host bridge | Python with `asyncio`; `eve-bridge` is the CLI and daemon entry point. Hooks and CLI commands use local JSON IPC; the robot link is newline-delimited JSON over USB serial. |
| Voice | sherpa-onnx keyword spotting with sounddevice audio input. The wake-word conversation is `gpt-live-1`, with `gpt-6-astra` behind its tools; captions are its default output. Push-to-talk calls are transcribed, answered by the chat brain, and spoken. |
| Chat and reasoning | `claude-sonnet-5-5` answers chat and calls (`gpt-6-luna` until 2026-12-10); `gpt-6-astra` is `think_hard`. [All the models](openrouter.md#models-by-role). Prompts carry a short live summary of eve's own models and providers (`self_context.py`), so answers about its setup come from the running code. |
| Web search | `search_router.py`: Jev sends a settled one-fact or one-page lookup to TinyFish (free), live fares and official records to Firecrawl's data tools, and the rest to Perplexity through OpenRouter, which also takes any search the others fail ([search routing](stackchan/routing.md#web-searches-go-to-the-provider-that-fits)). `EVE_WEB_SEARCH` swaps Perplexity for Exa or Parallel ([web search](stackchan/telegram.md#web-search)). Without an OpenRouter key there is no web search. |
| Desktop control | The voice and text `start_task` tool delegates to Codex app-server and its installed `cua_repl.js` Computer Use plugin. Progress, explicit permissions, results, steering and cancellation return through eve. |
| Room controls | `lights.py` talks directly to supported lights over LAN or BLE; `spotify.py` uses Spotify's Web API; `firetv.py` runs Google's `adb` against the TV over the LAN; `pika.py` drives the robot car over its camera board's TCP relay with timed moves (the car stops by itself within 450 ms of the last one), and `pika_rtc.py` (aiortc) sends its video to the phone over a WebRTC data channel, each JPEG as the camera made it. Exact light, music and TV commands have code paths that avoid a model turn. |
| Purchasing | Optional `agentcard.py` uses AgentCard's conversation Purchase API and Vault. `agentcard_tools.py` binds each confirmation to an owner-approved cart; a private journal prevents blind resubmission after errors or restarts. [Setup](agentcard.md). |
| Government and legal information | Optional `/america` asks for a question, or accepts `/america <question>` including jurisdiction. Default Alexandria government-index retrieval returns official source excerpts and bounded page text; the existing shared chat/call brain writes a cited response. One index call, up to three unique page reads, shared Firecrawl daily cap and explicit freshness uncertainty. America.gov browser/API chat is legacy opt-in. [Contract and setup](america.md). |
| Restaurant availability | Optional `/opentable <request>` and shared chat/call `opentable_search` check live OpenTable pages through Codex Computer Use and signed-in Chrome. Returns observed times and links, with no reservation hold or submission. [Setup and limits](opentable.md). |
| Vision and memory | macOS Vision for face detection, host-side identity/following logic, model-assisted scene observations and reflections, plus a separate conversation memory: transcripts, records rewritten by a nightly dream (`records.py`), and a mem0 index. |
| Native UI | SwiftUI menu-bar app and diary window, with a WidgetKit extension. The helper mirrors local data into an App Group snapshot for the widget. |
| Memory integrations | In-process publish/subscribe bus; optional rosbridge-compatible WebSocket endpoint and claude-mem sink/recall. Neither is required. |

## Implementation guides

- [Where the code lives](code-layout.md), [every feature and its switch](features.md), and [what leaves the Mac](data-and-privacy.md)
- [Eve Link pairing and Action Button](action-button.md), [chat](app-chat.md) and [voice mode](voice-mode.md)
- [App registry and adding an app](adding-an-app.md)
- [Connected accounts and their policies](apps.md)
- [Computer-task routing](stackchan/routing.md) and [Codex integration](codex-computer-use/README.md)
- [Conversation memory](stackchan/memory.md) and [chief's job lifecycle](stackchan/chief.md)
- [Phone location](phone-location.md) and [places: visits, habits, digests and things](places.md)
- [eve lite deployment](lite.md)
