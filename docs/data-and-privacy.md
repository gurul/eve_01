# What leaves the Mac, and what is kept on it

eve's files are on the Mac. That does not make it offline: models, searches and connected
accounts get the part of a request they need. Each feature's own guide says exactly what it
sends; this page is the overview.

- [What leaves the Mac](#what-leaves-the-mac)
- [eve lite](#eve-lite)
- [What is kept, and where](#what-is-kept-and-where)
- [Controls](#controls)

## What leaves the Mac

| When | What goes, and to whom |
|---|---|
| The wake word is listening | Nothing. It is spotted on the Mac. |
| You chat, call or ask eve to think | The text, pictures and recorded audio of that request, to the model providers ([which model, which provider](openrouter.md)) |
| A desk conversation after "hey eve" | Live audio, to OpenAI |
| The robot looks at something | That camera frame, to a vision model |
| A computer task runs | Screenshots, to OpenAI through Codex. The task's text also goes to Jev (TypeSafe's model, through TypeSafe or OpenRouter) when a TinyFish key is set, to choose where it runs |
| A public-web question | A search, to TinyFish, Firecrawl or Perplexity |
| A chat turn starts | The message, and for the app router the one before it, to Jev, to pick the tools |
| You use Eve Link or the Mini App | Everything between phone and Mac passes through a Cloudflare tunnel over HTTPS |
| Screen live | A picture of the Mac's screen or the browser's window, to your paired phone only, while a task runs. Never stored ([screen live](screen-live.md)) |
| Telegram is on | Your texts and eve's replies also pass through Telegram's servers |
| Memory is on | The nightly dream and the meaning index send transcripts to the model and embedding providers |
| Lights, Fire TV, Pika | Nothing. LAN or Bluetooth only. The Fire TV log keeps the action and its outcome, never typed text or a search |
| Spotify | The command, to Spotify's Web API |
| A lookup in a named source | The query, to that source: ScienceMadeReadable, the New York Times, Ticketmaster, or alphaXiv in a computer task |
| Weather where you are | The place, to Open-Meteo |
| A notification | Its text, to ntfy.sh, a public server where anyone who knows your topic can read it. `EVE_NOTIFY_PREVIEW=0` keeps the words off it ([notifications](notifications.md)) |
| A connected account | The request, to Google, GitHub or Wispr directly, or to Composio for the rest ([connected accounts](apps.md)) |
| Muse is on | Your words, to Meta's Muse through your Raspberry Pi ([Muse](muse.md)) |
| A watch runs | A request for the page you asked it to watch, and for pages it cannot read in code, the page's text or picture to a model ([watches](stackchan/watch.md)) |

**AgentCard.** Shopping requests and the configured delivery address go to AgentCard and its
merchants. eve turns the API's results into cart and order fields; the shopping conversation and
those summaries also reach the chat model and, with memory on, the transcripts. Tool results leave
out payment-card metadata and redact private address text, and keep structured identifiers
([purchase data and approvals](agentcard.md#data-and-approvals)).

**`/america`.** With `EVE_AMERICA=1`, the question and jurisdiction go to Alexandria's government
index on the existing Firecrawl credential. Up to three official pages are read without sharing that
credential or the chat. The retrieved text then passes through the chat model like any other turn, and
the provider's caching and retention apply. Only the explicit `browser` and `api` modes send the
question to America.gov; there, Jev sees the page's labels and roles, not the legal text
([data and provider terms](america.md#data-and-provider-terms)).

Opening the message field in Eve Link sends eve's prompt to the chat's model before you
press Send, so the reply starts sooner: the same instructions, profile and conversation
the message itself would send, and never your draft, which stays on the phone. Turn it off
with `EVE_PREWARM=0` ([how it works](app-chat.md#warm-before-you-send)).

## eve lite

eve lite ([its own list](lite.md#what-leaves-the-mac)) listens on two
ports of its own: 48780, the Mac's page, on loopback only; and 48781, the door for phones
and laptops, from the first "Add a
phone" until it is turned off, on every interface but only for private and on-link
addresses, over TLS with a certificate the Mac makes (each port falls back to the next
free one in 48782–48789 or 48790–48799). The link between a phone and the Mac is WebRTC
with no STUN or TURN server, so it stays on the network. What leaves the Mac is
OpenRouter (every model call, speech, web search and the sign-in), Composio (its sign-in
and every app call), ScienceMadeReadable and Open-Meteo, and the pages you ask it to
watch; nothing goes to Telegram, ntfy, Cloudflare, or Google's or OpenAI's APIs directly.
Its data lives where full eve's does, in `~/.config/eve-bridge/`: `env` holds
`EVE_PROFILE=lite` and the OpenRouter key, and `composio-connect.json`, `web.json`,
`web-devices.json` and `web-tls/` are eve lite's own, all owner-only. The program itself
is in `~/.eve-lite/`.

## What is kept, and where

Persistent data lives under `~/.config/eve-bridge/`:

| Location | Contents |
|---|---|
| `env` | API credentials and runtime settings |
| `notes/` | Diary Markdown, observation JSONL, profiles, highlights and photo records |
| `memory/` | With `EVE_MEMORY=1`: `transcripts/` (every word, and meeting notes), `records/` (profile, stars, records and the dream journal, a sealed local git repository), `mem0/` (the meaning index) and `archive/` (the retired debrief store, moved once). See [memory.md](stackchan/memory.md). |
| `chat/log.json` | The chat's last messages and what it handed to an agent: 300 lines and 7 days at most (mode 600; `EVE_CHAT_LOG=0` turns it off). See [the chat log](stackchan/telegram.md#the-chats-history-the-chat-log). |
| `agent-runs/` | Desktop-task run logs |
| `lights.json` | Your lights: names, rooms, local addresses and Tuya keys (mode 600). See [lights](lights.md). |
| `spotify.json` | The Spotify login: the app's client id and the refresh token (mode 600). See [Spotify](spotify.md). |
| `firetv.json` | The paired Fire TV: its address, port, mDNS name and model (mode 600). See [Fire TV](firetv.md). |
| `agentcard/` | Private purchase attempt journal: conversation references and cart identities/outcomes for duplicate prevention and reconciliation. No access token, delivery address or raw payment-card response. The optional address JSON is a separate private file. See [AgentCard](agentcard.md). |
| `chief/` | Written by nothing since 2026-12-15, when the [chief of staff](history/chief-of-staff.md) was removed; kept on a Mac that had it until you delete the folder. Its cards (each job's title, steps and checks as eve summarised them, with a pointer to where you said it rather than your words), their event and attention logs (ids, numbers and short code words), and the lessons from failed steps. Mode 600. |
| `vault.json` | The vault's index: ids, kinds, labels and sites of saved logins, cards and 2FA secrets, never a value (mode 600). The values are in the macOS Keychain. See [the vault](vault.md). |
| `places.db` | The places history: fixes (30 days), visits (a year, `EVE_PLACES_DAYS`), places, the things you asked eve to remember the place of, and your pins (mode 600). See [places](places.md). |
| `turns/` | The turn ledger (`EVE_TURN_LEDGER`, on by default; `0` turns it off): one JSONL file per local day, one line per turn, model call, cache warm-up, tool call and gate question, holding a trace id, the door, tool and model names, milliseconds, token counts and dollars, never words, arguments or results. `eve-bridge turns` prints p50, p95 and count per tool, model and door; `eve-bridge trace <id>` prints one turn with its spend rows. See [turn ledger](turn-ledger.md). |
| `spend/` | The daily spend ledger (one JSONL file per local day: provider, model, feature, dollars, token counts, never words) and `providers.json`, the providers' own figures. See [what eve spends](stackchan/spending.md). |

## Controls

- `eve-bridge mic off` stops wake-word microphone capture until re-enabled.
  Voice PE push-to-talk separately opens the Mac microphone while its button is held.
- With the login service installed, the menu-bar app and desktop widget have a
  persistent **Turn eve off / on** control.
- `EVE_ROSBRIDGE=1` exposes memory events at `ws://127.0.0.1:9090` (no
  authentication, loopback by default); `EVE_CLAUDE_MEM=1` saves them to a local
  claude-mem worker. Both are off by default. The event bus carries nothing said in
  a conversation.
  See [memory-bus.md](memory-bus.md).
