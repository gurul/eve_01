# Model keys and models

eve calls models from many makers. Each call goes to one of three places:

- a **Claude** model goes to Anthropic on `ANTHROPIC_API_KEY`;
- an **OpenAI** model goes to OpenAI on `OPENAI_API_KEY`;
- **every other** model goes to OpenRouter on `OPENROUTER_API_KEY`.

`OPENROUTER_API_KEY` is the one key eve cannot run without: the chat, the Mini App, memory and
the notes start only with it. The other two are optional. When one is missing, that maker's models go
through OpenRouter instead ([the rule and its switches](#each-makers-models-on-its-own-key)).

Put the keys in `~/.config/eve-bridge/env`:

```dotenv
OPENROUTER_API_KEY=your-openrouter-key
ANTHROPIC_API_KEY=optional
OPENAI_API_KEY=optional
```

In eve lite nobody pastes a key: its setup page signs in to OpenRouter in the browser and
gets one made for it ([below](#eve-lite-the-key-from-a-browser-sign-in)).

**Calls that stay on OpenRouter whatever the maker.** Two modules post to OpenRouter themselves, so
their model goes there even when its maker's key is set: the web search's answer step
(`websearch.py`; the search tool it uses is OpenRouter's own) and the lesson tutor
(`learning/tutor.py`).

**Features that need `OPENAI_API_KEY`:**

- The **desk voice**, the wake-word conversation. It uses OpenAI's realtime Live API, which OpenRouter
  does not carry. Without the key the desk voice is off and the daemon logs one line saying so.
- The call's **live ears** (`EVE_CALL_LIVE_STT=1`, off by default). Without them each press is
  uploaded for transcription after you let go.

**Two tools keep their own sign-ins:**

- **Codex** (computer tasks, Codex chat) uses its ChatGPT plan login (`EVE_CODEX_AUTH=plan`, the
  default). `EVE_CODEX_AUTH=api` bills it to an `OPENAI_API_KEY` instead.
- **Claude Code** sessions use the Claude Code login.

## Models by role

Except for the chat's model, these were chosen on 2026-10-09 for quality per dollar. The
[model comparison](evals/model-routing-confirmation-2026-10-09/VERDICT.md) records the
benchmark shortlist, synthetic checks, measured cost and limits of the evidence.
These are role defaults; existing environment overrides still apply.

| Role | Default model | Reasoning |
|---|---|---|
| Chat and generated UI cards | `claude-sonnet-5-5` (`gpt-6-luna` until 2026-12-10; `EVE_TELEGRAM_MODEL`) | low |
| App Think | `gpt-6.1-sol` | medium |
| Think hard | `gpt-6-astra` | high |
| Auto/tool/search routing | `typesafe/jev-1.13` on the OpenRouter route | typed decisions |
| Chief task assessment and replanning | `gpt-6-luna` | low |
| Web answer synthesis | `openai/gpt-6-luna` | low |
| Watches: page text, screenshots and search answers | `deepseek/deepseek-v4.1-flash` | disabled |
| Task and diary reflection | `gpt-6-luna` | medium |
| Autonomous app building | `claude-opus-5-5` | high |
| Memory extraction and record compaction | `gpt-6-luna` | low |
| Meeting and room-note summaries, including map/reduce | `gpt-6-luna` | low |
| Camera descriptions, locating and exploration notes | `gpt-6-luna` | low |
| Embeddings | local Gemma for mem0 with `EVE_MEM0_EMBEDDER=gemma`; `text-embedding-3-small` for the hybrid index and by default for mem0 | none |

**Inception's Mercury (tried 2026-10-19, not adopted).** Mercury is a diffusion
model on OpenRouter (`inception/mercury-3`, `inception/mercury-2.5`): its whole
reply lands in one burst, about twice as fast as the models above. A blind A/B
(`bridge/tools/mercury_ab_eval.py`, judge `gpt-6.1-sol`, bar fixed before the
run) kept both defaults. Web answers: Mercury won or tied 6 of 45 against luna
and stated more facts its own sources did not hold (35 flags against 24), at
p50 2.5 s against 4.9 s. Small talk: won or tied 11 of 30 against Haiku, at p50
0.39 s against 0.99 s. Its replies run longer than asked. To try it anyway, set
`EVE_WEB_SEARCH_MODEL` or `EVE_SMALL_TALK_MODEL` to an `inception/` id; the web
answer step then asks it for low reasoning effort.

The phone retains `gpt-4o-transcribe` and `deepgram/aura-2`.
`EVE_CALL_OR_TTS_MODEL` names another OpenRouter speech model for the call's
voice and `EVE_CALL_OR_VOICE` one of its voices. With a model set and no voice
(or `EVE_CALL_OR_VOICE=none`) no voice is named. Fish Audio's models take a
voice id from Fish's voice library as the voice; with none they pick a voice
per request, so each sentence of a reply sounds like someone else. Name one. A model that answers at another sample rate
(it names the rate in its `Content-Type`) is brought to the phone's 24 kHz.
Measured from the owner's Mac on 2026-12-15, median of five, time to the first
sound of one two-sentence reply: `fish-audio/s2.1-pro-free:free` 0.27 s,
`fish-audio/s3-pro:free` 0.29 s, `fish-audio/drama-3` 0.31 s, ElevenLabs'
flash and turbo models 0.46 s, `deepgram/aura-2` 0.52 s. Set
`EVE_VOICE=0` to disable desk real-time voice and
`EVE_CALL_LIVE_STT=0` to keep phone transcription on the upload path.
Neither switch disables phone calls. The local Gemma embedder is an
experiment, on with `EVE_MEM0_EMBEDDER=gemma`; the default is `openrouter`. This model update does not rebuild or erase either vector store.

Web synthesis, watch checks and reflection have independent defaults. Changing
one no longer silently changes the others. Reasoning-capable calls reserve
room for internal tokens: web synthesis, chief reflection and scene requests
allow 2,048 total output tokens; exploration notes allow 1,024. Their prompts
still bound the visible answer. Watch replies keep the 200/300-token limits
with reasoning disabled. mem0 sends low effort explicitly and preserves its
2,000-token extraction cap even when the SDK recognizes a reasoning model.

The role-model changes preserve prompt wording. The separate confirmation-policy
update has its own [blind evaluation](evals/routine-confirmations-2026-10-09/VERDICT.md).
This model screen does not establish
an optimum for long documents, open-ended reasoning, live retrieval or coding;
Think, Think hard and app-building models retain their existing roles.

## The helper

`bridge/src/eve_bridge/models/openrouter.py` builds every model client:

| Function | What it returns |
|---|---|
| `available(env)` | Whether `OPENROUTER_API_KEY` is set. Every feature checks this before it starts. |
| `key(env)` | The key, stripped, or `""`. |
| `model(name)` | The OpenRouter id for a model name (table below). |
| `client()` / `async_client()` | The `openai` SDK client, with base URL `https://openrouter.ai/api/v1`, the key, and eve's `HTTP-Referer` and `X-Title` headers. |
| `anthropic_client()` | The `anthropic` SDK `AsyncAnthropic` client, with base URL `https://openrouter.ai/api` and the same key; on Anthropic's own API instead while `ANTHROPIC_API_KEY` is set (below). |
| `anthropic_key(env)`, `openai_key(env)` | That maker's key when its models go to it directly, else `""`. |
| `provider_for(name, env)` | Where a call on this model goes: `anthropic`, `openai` or `openrouter`. |

The clients choose the provider and rewrite the `model` field of each request when they send it.
Call sites use one name (`gpt-6-luna`): OpenAI receives `gpt-6-luna`, and OpenRouter, without
`OPENAI_API_KEY`, receives `openai/gpt-6-luna`. The rewrite happens in the SDK's request builder,
so it covers the Responses API, streaming, Chat Completions, embeddings,
transcription and speech.

### Model ids on OpenRouter

| Call site name | Sent to OpenRouter as |
|---|---|
| `gpt-6-luna`, `gpt-6-astra`, `gpt-6.1-sol`, `gpt-5.4-nano`, `gpt-5-mini` | `openai/<name>` |
| `o3`, `o4-mini` (the o-series) | `openai/<name>` |
| `text-embedding-3-small` | `openai/text-embedding-3-small` (the `dimensions` you ask for: 512 for the search index, 1536 for mem0) |
| `gpt-4o-transcribe`, `gpt-4o-mini-transcribe` | `openai/<name>` |
| `claude-opus-5-5` | `anthropic/claude-opus-5.5` (with a dot, not a dash) |
| an id with a `/` (`deepgram/aura-2`, `google/gemini-3.1-flash-lite`) | unchanged |

### Each maker's models on its own key

Owner, 2026-12-10: *"all anthropic and open ai go directly to their respective keys,
hard rule"*. OpenRouter is for the models of everyone else (Google, Deepgram,
Perplexity, …). The routing is in `openrouter.py`, so no call site changed.

| Model | Key in `~/.config/eve-bridge/env` | Goes to | Off switch |
|---|---|---|---|
| a Claude model | `ANTHROPIC_API_KEY` | `api.anthropic.com` | `EVE_ANTHROPIC_DIRECT=0` |
| an OpenAI model (`gpt-…`, embeddings, transcribers, speech) | `OPENAI_API_KEY` | `api.openai.com/v1` | `EVE_OPENAI_DIRECT=0` |
| any other model | `OPENROUTER_API_KEY` | `openrouter.ai` | |

With a maker's key missing, its models go through OpenRouter as before.

**OpenAI.** Every call from `client()` / `async_client()` on an OpenAI model
(Responses, Chat Completions, embeddings, transcription, speech) is sent to OpenAI
with OpenAI's own model name (`gpt-6-luna`) and without OpenRouter's body fields
(`provider`, `usage`, `transforms`, `plugins`, `models`, `route`). On Chat
Completions, OpenRouter's `reasoning: {"enabled": false}` becomes
`reasoning_effort: "none"` for the gpt-6 family, and `reasoning: {"effort": …}`
becomes `reasoning_effort`. OpenAI's reply carries no cost, so the spending row is
priced from its tokens at `pricing.OPENAI_RATES`.

**The chat on Claude.** The chat's model is `claude-sonnet-5-5` (owner, 2026-12-10).
The chat is written against the Responses API, which Anthropic does not have, so
`anthropic_responses.py` translates: the request the chat builds becomes a Messages
API call through the anthropic SDK, and the reply comes back in the shape the chat
reads. It asks for adaptive thinking at the chat's effort, caches the instructions
(the part before the day's transcript for an hour, the transcript for five minutes),
sends the model's own thinking blocks back within a turn, and asks Anthropic to drop
such a block rather than refuse the request when the chat changed its prompt or tools
mid-turn. A policy decline is retried once by Anthropic on its fallback model
(`fallbacks: "default"`); a decline that stays reaches the chat as a refusal.

Checked live on 2026-12-10 (hosts read from the requests themselves): a two-round
tool turn on `claude-sonnet-5-5` called only `api.anthropic.com/v1/messages`; the
same turn on `gpt-6-luna` only `api.openai.com/v1/responses`; a Gemini call only
`openrouter.ai`. Sonnet on Anthropic's API scored 10 of 10 on the card cases
(`tools/openui_eval.py --engine json-render`) and 13 of 15 on the tool-routing cases
(`tools/intent_eval.py tests/fixtures/intent_dev.json`); `gpt-6-luna` scored 9 of 10
and 14 of 15 the same day.

What it costs: Sonnet's input is $2 a million tokens where `gpt-6-luna`'s is $0.10.
The chat's prompt was 42,467 tokens on 2026-12-10: the first live turn cost $0.105
(it wrote the cache), the next one, seven seconds later, $0.009 (39,971 tokens read
from the cache).

### Claude on Anthropic directly

Owner, 2026-11-09: *"replace anthropic use cases with this instead of open router for
eve ... anthropic models"*. With `ANTHROPIC_API_KEY` in `~/.config/eve-bridge/env`,
every Claude model goes to Anthropic's own API on that key.

| Call | Where it goes with `ANTHROPIC_API_KEY` |
|---|---|
| `anthropic_client()` (the app builder's Opus) | `https://api.anthropic.com/v1/messages`, model `claude-opus-5-5` |
| A Chat Completions call on a Claude model (small talk's Haiku) | Anthropic's OpenAI-compatible `https://api.anthropic.com/v1/chat/completions`, model `claude-haiku-5-5`, without OpenRouter's own fields (`provider`, `usage`, `reasoning`, …) |
| A Responses API call on a Claude model (the chat) | `https://api.anthropic.com/v1/messages`, translated by `anthropic_responses.py` (from `computer_agent.make_response_creator` and `make_stream_creator`). One made straight on an SDK client still reaches OpenRouter and is logged once; no feature does that today. |

`EVE_ANTHROPIC_DIRECT=0` sends Claude to OpenRouter again without removing the key.
Spending rows for these calls have the provider `anthropic`; a model without a row in
`pricing.ANTHROPIC_RATES` is recorded unpriced rather than guessed (Haiku 5.5 today). Rows for
OpenAI models sent to OpenAI have the provider `openai`.
eve lite removes the key, so lite stays on OpenRouter.

### Spending

`spend.py` records each call at the call site, with the provider the call went to. When the reply
includes a cost (OpenRouter's `usage.cost`), the row uses that figure (`src: reported`). Otherwise
`pricing.py` prices it from its tokens ([what eve spends](stackchan/spending.md)).

## What OpenRouter does not carry

- **Chained replies.** It refuses `previous_response_id`, so each turn resends its history with
  `store: False` and the encrypted reasoning.
- **Realtime speech.** See the desk voice and the live ears above.
- **A transcriber that tells speakers apart.** Room notes are a plain transcript with no speaker
  labels. The daemon's notes client has no such pass, with or without `OPENAI_API_KEY`.
- **OpenAI's Decisions beta.** The desk lane's visual judge is off. `EVE_DECISIONS=1` logs one line
  and changes nothing: keyword clicks still work and the rest goes to Codex
  ([the record](history/decisions-computer-use.md)). Jev takes a text state and choice questions, not
  screenshots, so using it there would be a new safety judgement. `tools/decisions_eval.py` and
  `tools/decisions_live_demo.py` still call the beta with an OpenAI key, for development only.

If `deepgram/aura-2` fails for a sentence of a call, that sentence is not spoken, and the chat has it.

The move to OpenRouter on 2026-10-08 is recorded feature by feature in
[history](history/openrouter-move.md).

## How to verify

1. Send eve a message. `eve-bridge trace <id>` shows the turn with its spend rows, and each row names
   the provider the call went to.
2. Run the guard test. It fails if a module reads an OpenAI or Anthropic key, or talks to either
   maker, outside the allowed list:

   ```bash
   cd bridge && .venv/bin/python -m pytest -q tests/test_openrouter.py
   ```

   The allowed list: `models/openrouter.py` (the routing above), `computer/codex_auth.py` (the
   optional `api` mode), `voice/voice_agent.py` (the desk voice), `voice/phone_call.py` (the opt-in
   live ears), `core/spend_sync.py` (optional admin keys for the providers' own cost figures, never a
   model call) and `models/decisions.py` (development tools only).

## eve lite: the key from a browser sign-in

In [eve lite](lite.md) nobody types or pastes a key. Its setup page has OpenRouter make one,
with OpenRouter's OAuth flow and PKCE (`onboarding.OpenRouterLogin`):

1. **Sign in with OpenRouter** sends the browser to `https://openrouter.ai/auth` with a
   `callback_url` of `http://localhost:<port>/onboard/openrouter/callback`, an S256
   `code_challenge`, a single-use `state`, and `key_label` "eve lite on <this Mac>", the name the
   key gets in the person's OpenRouter account. OpenRouter takes a localhost callback on any port.
2. OpenRouter's consent page names the app by its callback's address, `localhost:48780`. The setup
   page tells the person beforehand that this is eve.
3. The callback is checked by its `state` alone: 128 random bits, good once, for 10 minutes. The
   page's own cookie is `SameSite=Strict`, so the browser does not send it on OpenRouter's redirect
   back, and it cannot be required. A missing, used or expired `state` is refused before anything
   leaves the Mac.
4. eve trades the code for the key at `https://openrouter.ai/api/v1/auth/keys`, with the JSON body
   `{code, code_verifier, code_challenge_method: "S256"}`. The key is hidden from every log line at
   once, written to `~/.config/eve-bridge/env` as `OPENROUTER_API_KEY` (atomically, mode 600, the
   file's other lines kept), and the daemon restarts into it.
5. The setup page, and **Settings → OpenRouter** after it, show what the key can spend: the smaller
   of the account's balance (`/api/v1/credits`) and the key's own remaining limit (`/api/v1/key`).
   A key made this way has no limit, and `/credits` may refuse a key that is not a management key,
   so often there is no figure. The page then says the key has no credit only for an account that
   has never bought any, and offers **Add credits** and **Check again**.

- **No spend limit.** A key made by this sign-in has no spend limit, and eve lite sets no daily cap
  of its own (open question 11 in [eve lite](lite.md#the-owners-open-questions)). Set a limit on the
  key at openrouter.ai if you want one.
- **No credit.** In eve lite, a turn that gets HTTP 402 from OpenRouter answers "OpenRouter has no
  credit on this key. Add credits at openrouter.ai, then send that again." instead of the general
  failure line. Full eve's line is unchanged.
- **Everything else runs on that one key**, as above: the chat brain and its roles, speech to text
  (`gpt-4o-transcribe`) and the call's voice (`deepgram/aura-2`), web search, the watches' model and
  memory, with mem0 on OpenRouter's embedder (`EVE_MEM0_EMBEDDER=openrouter`, which eve lite forces).
  eve lite has no desk voice, so it never needs `OPENAI_API_KEY`: at start it removes that key, and
  every other secret but `OPENROUTER_API_KEY`, from its own environment.
