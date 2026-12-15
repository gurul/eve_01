# The move to one OpenRouter key, 2026-10-08

On that day the owner asked: "make everything use my openrouter key, remove open ai and claude key".
This is the record of what moved. It is not how eve works now: since 2026-11-09 Claude models, and since
2026-12-10 OpenAI models, go to their makers on the makers' own keys ([model keys and models](../openrouter.md)).
"After" below means after 2026-10-08 unless a later date is given.

## What changed, feature by feature

| Feature | Before | After |
|---|---|---|
| Telegram brain, app chat, calls (`telegram.py`, `computer_agent.make_response_creator`) | `AsyncOpenAI()` on `OPENAI_API_KEY` | `openrouter.async_client()`; the chat door opens only with `OPENROUTER_API_KEY` |
| Chief of staff, replanner (`chief.py`, `chief_replan.py`) | the door's OpenAI creator | the same creator, now on OpenRouter |
| Browser lane planner (`computer_agent.ComputerAgent`) | turns chained by `previous_response_id` | stateless: each turn resends the full history with `store: False` and the encrypted reasoning, because OpenRouter rejects `previous_response_id` |
| think_hard (`think.py`) | OpenAI | OpenRouter |
| Voice intent, camera scene, exploring notes, diary (`intent.py`, `scene.py`, `explore.py`, `diary.py`) | OpenAI | OpenRouter |
| Memory dream (`records.py`, `eve-bridge memory dream`) | OpenAI | OpenRouter |
| mem0 (`mem0_memory.py`) | both clients pinned to `api.openai.com` | both clients replaced with OpenRouter clients; the same `text-embedding-3-small` at 1536 dimensions |
| Hybrid memory search embeddings (`memory_index.py`) | `api.openai.com` | OpenRouter, the same model and dimensions |
| Meet summary, room-notes transcription and summary (`meet.py`, `notes.py`) | OpenAI | OpenRouter (`openai/gpt-4o-mini-transcribe` for the notes) |
| Room-notes speaker labels (`notes.py` diarization) | `gpt-4o-transcribe-diarize` | **off**: OpenRouter has no diarizing transcriber; notes are a plain transcript |
| Call ears (`phone_call.py`) | OpenAI realtime transcription (live ears), upload as fallback | each press is uploaded to OpenRouter (`openai/gpt-4o-transcribe`, `language=en`); the live ears are opt-in (`EVE_CALL_LIVE_STT=1` and an `OPENAI_API_KEY`) |
| Call voice (`phone_call.py`) | `deepgram/aura-2` on OpenRouter, OpenAI `gpt-4o-mini-tts` as fallback | `deepgram/aura-2` only (Kokoro, on the Mac, was the default on 2026-11-06 and is opt-in since 2026-11-07, [voice](../stackchan/voice.md#eves-voice-kokoro)); a failed sentence is not spoken, and the chat still has it |
| Tutor (`learning/tutor.py`) | OpenAI by default, OpenRouter opt-in | OpenRouter only (`openai/gpt-6-astra`) |
| App builder (`apps_maker.py`, `miniapp.py`) | `AsyncAnthropic()` on `ANTHROPIC_API_KEY` | `openrouter.anthropic_client()`, `anthropic/claude-opus-5.5`; the Mini App turns on with `OPENROUTER_API_KEY` |
| Web search answer model, watch model (`websearch.py`, `watch.py`) | `openai/*` ids refused | `openai/*` ids allowed; without an OpenRouter key, search is `off` |
| Desk lane visual judge (`decisions.py`, `desk_lane.py`) | OpenAI's Decisions beta when `EVE_DECISIONS=1` | **off**, with one log line. OpenRouter has no Decisions API, and Jev is not a drop-in replacement (see below). Keyword clicks still work; the rest goes to Codex. |
| Desk voice (`voice_agent.py`) | OpenAI Live API | unchanged until wave 2; off without `OPENAI_API_KEY` |

## Why the desk lane judge is off, and not on Jev

The judge sends screenshots and asks predicate questions such as "is this click
risky?". Jev (`jev.py`, on OpenRouter's `/api/alpha/decisions`) takes a text
state and choice questions. Moving the judge to Jev would mean writing a new
safety judgement, so the judge is off instead. The tools
`tools/decisions_eval.py` and `tools/decisions_live_demo.py` still call OpenAI's
Decisions beta with an OpenAI key, for development only.

## What you will notice

- **No speaker labels in room notes.** Notes still have the full transcript and
  the write-up.
- **Calls take a little longer to hear you.** Uploading a press adds about
  0.2 to 0.3 s compared with the live ears, which returned text 0.39 to 0.50 s
  after release.
- **No second call voice.** If Deepgram on OpenRouter fails for a sentence,
  that sentence is not spoken, and the chat has it.
- **The desk voice needs `OPENAI_API_KEY`** until wave 2.
