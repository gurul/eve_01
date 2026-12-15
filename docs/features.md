# What eve does, feature by feature

Every feature, its switch, whether it is on by default, and the guide that has the detail.
A switch goes in `~/.config/eve-bridge/env`, then the daemon is restarted
(`launchctl kickstart -k gui/$(id -u)/com.github.eve-bridge.daemon`).

- [Chat, voice and calls](#chat-voice-and-calls)
- [Computer tasks and the web](#computer-tasks-and-the-web)
- [Your accounts](#your-accounts)
- [Apps and devices](#apps-and-devices)
- [Knowing where, when and what](#knowing-where-when-and-what)
- [Coding sessions](#coding-sessions)
- [Looking things up](#looking-things-up)
- [Background work](#background-work)
- [Safety and routing](#safety-and-routing)
- [Records of eve's own work](#records-of-eves-own-work)
- [How each device connects](#how-each-device-connects)

## Chat, voice and calls

One chat brain answers Eve Link, Telegram, the Mini App and every push-to-talk call. Calls can do
everything a text can; replies are spoken, and what you need in writing (links, codes, alerts,
screenshots) is also texted.

| Feature | Switch | Default | What it does |
|---|---|---|---|
| The chat brain | `EVE_TELEGRAM` | off | `app` serves Eve Link and calls and sends nothing to Telegram. `1` also answers in Telegram, from one allowlisted owner. Both need a bot token and an owner id. [Telegram](stackchan/telegram.md) |
| The phone's door | `EVE_MINIAPP=1` | off | Serves Eve Link and the Mini App through a Cloudflare quick tunnel. [Pairing](action-button.md#setting-it-up) |
| Chat in Eve Link | | on with the door | Native text, tables, code, cards, charts and [pictures](app-chat.md#pictures-in-cards); a text view; photos and files. The phone always uses the json-render [card engine](app-chat.md#the-card-engine). [Horizontal History](app-chat.md#horizontal-history) slides up your important past topics. |
| Voice mode, the Action Button | | on with the door | Hold to talk, also when the phone is locked. The call stays open 15 seconds after an answer (a setting in the app). [Action Button](action-button.md), [voice mode](voice-mode.md) |
| eve's voice on calls | `EVE_CALL_OR_TTS_MODEL`, `EVE_CALL_TTS` | Deepgram aura-2 | Any OpenRouter speech model, or `kokoro` for [a local voice](stackchan/voice.md#eves-voice-kokoro). eve speaks and hears English only. |
| Small talk | `EVE_SMALL_TALK` | on | A message that is exactly a phrase from a fixed list ("hi", "thanks", "good night") is answered by one Haiku call in about 1.5 s. Anything else goes to the full brain. [Small talk](small-talk.md) |
| Images | | on | JPEG, PNG, WebP and still GIF up to 10 MB, with captions. [Receiving images](stackchan/telegram.md#receiving-images) |
| The wake word, "hey eve" | `EVE_VOICE`, `OPENAI_API_KEY` | on with the key | A live spoken conversation at the Mac, with captions on the robot. Without a connected board it needs `EVE_MIC_ALWAYS=1`. [Voice](stackchan/voice.md) |
| Room notes | | by command | `eve-bridge take-notes start` records; stopping writes the transcript and notes: summary, topics, decisions, actions, open questions, checked quotes. No speaker labels since 2026-10-08. [Notes](stackchan/voice.md#taking-notes-on-the-room) |
| Google Meet | `EVE_MEET` | on | `/meet <link>` or "join my 3pm": eve joins with microphone and camera off, never speaks, reads the captions, and sends the notes after. [Meet](stackchan/meet.md) |
| Muse | `EVE_MUSE_PI` | off | `muse on` hands the chat to Meta's Muse on your Raspberry Pi, with answers titled **Muse** within 15 minutes. `eve:` still reaches eve. `EVE_MUSE_CARDS=0` stops eve drawing its lists and tables as cards. [Muse](muse.md) |
| The Mac chat window | | with the chat brain | Needs one message from the owner first. Its shown history comes from conversation memory. [Widget and app](stackchan/widget.md) |
| A second message joins the running answer | `EVE_CHAT_STEER=1` | off | Off because its blind eval missed its bar ([verdict](evals/chat-steer-VERDICT.md)). [How it works](stackchan/telegram.md#a-second-message-steers-the-running-turn) |

## Computer tasks and the web

| Feature | Switch | Default | What it does |
|---|---|---|---|
| Computer tasks | `EVE_COMPUTER_CONTROL` | on | Codex Computer Use drives the Mac's apps; progress, questions and "stop" go through eve. [How a task is routed](stackchan/routing.md#how-a-computer-task-is-routed-now) |
| The desk lane | `EVE_DESK_LANE` | on | A request that is one or two clicks on the window in front is clicked in about a second, before Codex starts. [Desk lane](stackchan/routing.md#clicking-the-front-window-before-codex-the-desk-lane) |
| The web reader | `TINYFISH_API_KEY` | on with the key | A task that only reads public pages is answered from the top pages with links, in seconds, without a browser. [Web reader](stackchan/routing.md#public-web-reading-tasks-go-to-the-web-reader) |
| eve's browser | `EVE_BROWSER_POLAR`, `_STEEL`, `_OWN`, `_ATTACH` | off | One of four browsers for web tasks: [Polar's agent](polar.md), [Steel on this Mac](steel.md), [eve's own Chrome](stackchan/routing.md#eves-own-chrome-no-allow-to-press), [your Chrome](stackchan/routing.md#controlling-your-logged-in-chrome-attach-mode). With none, web tasks go to Codex. |
| The vault | | on with an item saved | Logins, cards and 2FA secrets in the Keychain. Code fills the page; no model sees the value. Logins and codes fill only on their own site. [The vault](vault.md) |
| Screen live | `EVE_SCREEN_LIVE` | on | Eve Link shows the Mac's screen while a task runs, up to 5 frames a second (`EVE_SCREEN_FPS`, 1 to 15). Needs Screen Recording. [Screen live](screen-live.md) |
| Web search | `EVE_WEB_SEARCH` | on | Jev sends each search to TinyFish, Firecrawl's data tools or Perplexity. [Search routing](stackchan/routing.md#web-searches-go-to-the-provider-that-fits) |

## Your accounts

| Feature | Switch | Default | What it does |
|---|---|---|---|
| Google, GitHub, Maps, Wispr Flow | `EVE_APPS=1` | off | Gmail (reads; sends after your yes to the whole email), Calendar (events, invites, free time), Drive, Contacts (read only), GitHub, Maps, and Wispr Flow's recorded meetings (read only). Each is called directly, with no broker. [Connected accounts](apps.md) |
| Slack, Notion, Linear and others | `EVE_COMPOSIO=1` | off | Through Composio. Changes ask first. [The apps](stackchan/telegram.md#the-apps-composio) |
| Sharing a file with someone | `EVE_SHARE=1` | off | "Send the report to Ana": iMessage, or email with a Drive link, after you allow the file and the recipient. [Sharing](share.md) |
| Canvas | `CANVAS_BASE_URL`, `CANVAS_API_TOKEN` | on when set | What is due, announcements and links from your school's Canvas. Read only. [Canvas](stackchan/canvas.md) |
| AgentCard shopping | `EVE_AGENTCARD=1`, `AGENTCARD_ACCESS_TOKEN` | off | Finds merchants, builds a cart, and buys exactly the cart you approve. A timeout is checked, never retried. [AgentCard](agentcard.md) |
| OpenTable | `EVE_OPENTABLE=1` | off | `/opentable Seattle tomorrow at 7 pm for 2 people` finds open tables through your signed-in Chrome. It books nothing. [OpenTable](opentable.md) |
| `rundown` | | on | Today's email, calendar, Slack and to-dos, read only, naming any source that is not connected. "Plan my day" adds a short plan. [Rundown](stackchan/telegram.md#rundown) |

## Apps and devices

eve's apps are the owner's picks. Each is one module and one registry line; switching one off removes
it everywhere. [Adding an app](adding-an-app.md).

| App | Switch | Default | What it does |
|---|---|---|---|
| Lights | `EVE_LIGHTS` | on once set up | On, off, colour and brightness by name or room. "Lights blue" is done by code in about a second. [Lights](lights.md) |
| Spotify | `EVE_SPOTIFY` | on once logged in | Play, pause, skip, volume, transfer and search. "Spotify mode" turns the Voice PE into the knob. [Spotify](spotify.md) |
| Fire TV | `EVE_FIRETV` | on once paired | Power, volume, the d-pad, apps, YouTube search, typing, screenshots. It puts Projectivy Launcher back when Amazon's home screen appears. [Fire TV](firetv.md) |
| Camera (OBSBOT webcam) | `EVE_OBSBOT` | on while plugged in | Turn, zoom, track, and a live picture in Eve Link. [OBSBOT](obsbot.md) |
| Pika, the robot car | `EVE_PIKA=1` | off | Live video and hold-to-drive in Eve Link. [Pika](pika.md) |
| Movement | `EVE_MOVEMENT` | on | The day's path on a map in Eve Link, with distance, stops and pins. **Light** tracking by default, **Precise** for GPS throughout. No model reads it. [Movement](movement.md) |
| Debrief | `EVE_DEBRIEF=1` | off | Searches the debrief notes your Claude Code sessions keep. Read only. [Debrief](debrief.md) |
| Repos | `EVE_REPOS=1` | off | Asks a read-only Claude Code about the code in one of your repositories. Chat only. [Repos](repos.md) |

## Knowing where, when and what

| Feature | Switch | Default | What it does |
|---|---|---|---|
| Conversation memory | `EVE_MEMORY=1` | off | Every line kept on the Mac, records and a profile rewritten by a nightly dream, and a mem0 index (`EVE_MEM0=0` turns that part off). "Remember that" stars a fact; "forget that" shows the counts and asks. [Memory](stackchan/memory.md) |
| Memory cues | `EVE_MEMORY_CUES=1` | off | Puts the memory lines a message matches into the turn. [Cues](stackchan/memory.md#memory-cues-eve_memory_cues-off-by-default) |
| The chat log | `EVE_CHAT_LOG` | on | The last 300 lines, 7 days at most, so a restart does not wipe the chat. [Chat log](stackchan/telegram.md#the-chats-history-the-chat-log) |
| The notes vault | `EVE_SECOND_BRAIN=1` | off | A text saves a note, updates a list or checks off a to-do in a Markdown vault Obsidian opens. Eve Link's Notes shows it. [Second brain](stackchan/second-brain.md) |
| Phone location | `EVE_PHONE_LOCATION` | on | "Where am I", and weather for where you are. Shared from Eve Link's Settings. [Phone location](phone-location.md) |
| Places | `EVE_PLACES` | on | Visits, habits, digests, pins, and where you left things. [Places](places.md) |
| The room diary | `EVE_EXPLORE` | on with a robot | The idle robot looks around and writes a diary, with photos and nightly reflections. [Diary](../bridge/README.md#idle-explorer-and-the-diary), [personality](stackchan/personality.md) |

## Coding sessions

| Feature | Switch | Default | What it does |
|---|---|---|---|
| Claude Code hooks | `eve-bridge install` | installed by you | The robot and the widget show whether sessions work, wait or sleep. [Integration](stackchan/claude-code-integration.md) |
| Work sessions | `EVE_WORK_SESSIONS` | on | Eve Link's Work tab lists every Claude Code session on the Mac, sends your words into a live one, starts one in a folder you tap (`EVE_WORK_ROOT`), and resumes an ended one as itself. Sessions eve starts run with `--dangerously-skip-permissions`. [Work sessions](work-sessions.md) |
| `claude on`, `new claude` | | with the chat | Relays a session's visible text to the chat and types your replies in; opens a new one in Warp. Permission prompts and questions get buttons. [The relay](stackchan/telegram.md#questions-and-permission-prompts-from-claude-code) |
| Jev's command risk check | `EVE_COMMAND_RISK` | `shadow` | Judges each relayed shell command; `ask` sends a risky one to your phone. [The gate](stackchan/telegram.md#the-auto-mode-gate-jev-judges-a-relayed-command) |
| `codex on`, `codex <folder>` | | with the chat | A Codex chat in a saved folder, with approvals in the chat. `stop` interrupts, `codex off` ends it. [Telegram](stackchan/telegram.md#what-you-can-text) |

## Looking things up

| Feature | Switch | Default | What it does |
|---|---|---|---|
| Research papers | `EVE_SCIENCE_SEARCH` | on | Searches about 200 million papers and cites title, year and link. [Ask science](science-search.md) |
| Papers in computer tasks | `ALPHAXIV_API_KEY` | off | alphaXiv's reading tools for Codex. [alphaxiv](codex-computer-use/README.md#research-papers-alphaxiv) |
| The New York Times | `EVE_NYT` | on | Headlines without a key; search, archive, best sellers and most popular with `NYT_API_KEY`. [NYT](nyt.md) |
| U.S. legal and government sources | `EVE_AMERICA=1` | off | `/america <question>`: one index lookup and up to three official pages, cited. Not a statement of current law. [America](america.md) |
| Events | `TICKETMASTER_API_KEY` | on with the key | "Any concerts near me this weekend". [Events](events.md) |
| The `/` menu in plain words | `EVE_MENU_TOOLS` | on | "What did you spend today", "go quiet for a while", and reading a file on the Mac. [Events and menu tools](events.md) |

## Background work

| Feature | Switch | Default | What it does |
|---|---|---|---|
| Watches | `EVE_WATCH` | on | Prices, stocks and ticket releases, checked on a schedule; a text when it happens. `/watch` lists them. [Watches](stackchan/watch.md) |
| Chief of staff | `EVE_CHIEF` | on | Work with more than one step becomes a card with a stated outcome, a budget, your Go before anything consequential, and checks that read evidence. The [replanner](stackchan/chief.md#replanning) runs in shadow. [Chief](stackchan/chief.md) |
| Updates | `EVE_UPDATES` | on | Up to eight one-sentence suggestions from your mail, calendar, to-dos, memory and connected apps, every 120 minutes in day time (`EVE_UPDATES_EVERY_MIN`). It never acts. [Updates](updates.md) |
| Notifications | `EVE_NOTIFY` | on | Through the free ntfy app. [Notifications](notifications.md) |
| Apps eve builds for you | `EVE_MINIAPP=1` | off | "Make me a habit tracker": Claude writes it, a headless phone-sized browser and Jev try it, and it opens from the chat. Ten versions are kept. `EVE_MINIAPP_DAILY_USD` sets a cap; there is none by default. [The Mini App](stackchan/miniapp.md) |
| The weekly refresh | `eve-bridge refresh schedule` | by command | A Friday reminder for sign-ins and app signing that expire after 7 days. [Refresh](refresh.md) |

## Safety and routing

| Feature | Switch | Default | What it does |
|---|---|---|---|
| Consent | | always on | Sending, deleting, buying, publishing and permission changes ask. Reads and routine private edits run. [The rules](stackchan/telegram.md#the-rules-and-why-they-are-code) |
| A typed correction withdraws the question | `EVE_GATE_WITHDRAW=1` | off | Off because its blind eval failed ([verdict](evals/gate-withdraw-VERDICT.md)). [Details](stackchan/telegram.md#a-typed-correction-withdraws-the-question) |
| Toolset router | `EVE_TOOLSET_ROUTER` | on | Starts each turn with the apps its message needs. [Toolset router](toolset-router.md) |
| App router | `EVE_APP_ROUTER=on` | off | Keeps a request for the TV, lights, music or camera on that device. Say "on my computer" for the Mac. [App router](app-router.md) |
| Browser intent | `EVE_BROWSER_INTENT` | `laya` | A local model decides what a browser request asks for, so "done" can be checked. [Browser intent](browser-intent.md) |
| Codex's routine access | `EVE_CODEX_ROUTINE_ACCESS`, `EVE_CODEX_SITE_ACCESS` | `allow` | `ask` brings back a question for each app or site. [Codex](codex-computer-use/README.md) |

## Records of eve's own work

| Feature | Switch | Default | What it does |
|---|---|---|---|
| Spending | | always on | Every paid call is recorded and priced. `/spend` answers today, yesterday and this month. [Spending](stackchan/spending.md) |
| Turn timings | `EVE_TURN_LEDGER` | on | `eve-bridge turns` shows where the seconds go; `eve-bridge trace <id>` shows one turn. [Turn ledger](turn-ledger.md) |
| Live expressions | `EVE_EXPRESSION_BACKEND`, `EVE_PHONE_EXPRESSIONS` | `jev`, on | Eighteen short eye expressions on Eve Link's face, picked from the conversation. Laya, the local option, scored 15 to 20 points lower. [Controls and measurements](stackchan/laya-expressions/README.md), [the tuning study](stackchan/laya-emotion/README.md) |

## How each device connects

| Device | Connection |
|---|---|
| **The Mac** | Runs everything. Its microphone hears the wake word and Voice PE button presses. |
| **iPhone with Eve Link** | HTTPS and a secure WebSocket through a tunnel to the Mac. The phone needs internet, and the Mac's daemon must be running. It opens on Chat; Updates is to the left, Apps and Work to the right. The [home-screen widget](widget.md) shows what needs you, what is going, today and now. |
| **M5StackChan K151 / CoreS3** | USB serial. Face, moving head, camera, captions and chirps; its firmware keeps it moving between the Mac's messages. [Build](stackchan/build.md) |
| **Home Assistant Voice PE** | A second USB serial link (`EVE_CONTROLLER_SERIAL`). Button, dial, light ring and speaker, on eve's own firmware. It records through the **Mac's** microphone, not its own. [Voice PE](voice-pe.md) |
| **Mac app and desktop widget** | Local IPC and shared files. Chat, diary, photos, memories, and the microphone and power controls. [Widget](stackchan/widget.md) |
| **Lights** | Govee and WiZ over LAN, HappyLighting over Bluetooth, Sylvania/Tuya over LAN. No cloud after setup. |
| **Spotify Connect devices** | Spotify's Web API from the Mac. Playback control needs [Premium](https://developer.spotify.com/documentation/web-api/reference/start-a-users-playback). |
| **OBSBOT Tiny 3** | USB for moving (a small C helper built with clang); OBSBOT Center, while it runs, for tracking, AI modes, presets and sleep; AVFoundation and ffmpeg for the picture. |
| **Fire TV** | Network ADB on port 5555, on the same network, with ADB Debugging on. |
| **Pika** | TCP commands from the Mac to the car's camera board. Video goes Mac to phone over WebRTC, or through the tunnel when that cannot connect. The car stops when you lift your finger, when the phone's beats stop, or 450 ms after the last move. |
