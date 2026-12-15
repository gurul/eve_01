"""anthropic_responses.py: a Responses request answered by Anthropic's Messages API, and which host each maker's
model is sent to (openrouter.py). No network: the SDK client is a stand-in, the request builder is read directly."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from eve_bridge.computer import computer_agent
from eve_bridge.core import pricing, spend
from eve_bridge.models import anthropic_responses as ar
from eve_bridge.models import openrouter

TOOL = {"type": "function", "name": "get_weather", "description": "The weather.", "strict": True,
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}


def msg(role: str, text: str) -> dict[str, Any]:
    kind = "output_text" if role == "assistant" else "input_text"
    return {"type": "message", "role": role, "content": [{"type": kind, "text": text}]}


def req(items: Any, **kw: Any) -> dict[str, Any]:
    return {"model": "claude-sonnet-5-5", "instructions": "Be brief.", "input": items, "tools": [TOOL],
            "tool_choice": "auto", "parallel_tool_calls": False, "reasoning": {"effort": "low"},
            "include": ["reasoning.encrypted_content"], "max_output_tokens": 1200, "truncation": "auto",
            "store": False, "prompt_cache_key": "k", **kw}


THINK = {"type": "thinking", "thinking": "", "signature": "sig=="}
REPLY = {"id": "msg_1", "model": "claude-sonnet-5-5", "stop_reason": "tool_use",
         "content": [THINK, {"type": "text", "text": "Checking."},
                     {"type": "tool_use", "id": "toolu_1", "name": "get_weather", "input": {"city": "Paris"}}],
         "usage": {"input_tokens": 10, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 90,
                   "output_tokens": 30}}


def test_the_request_is_the_messages_api_body() -> None:
    body = ar.body(req([msg("developer", "It is Thursday."), msg("user", "Weather in Paris?")]))
    assert body["model"] == "claude-sonnet-5-5" and body["max_tokens"] == 1200 + ar.THINKING_HEADROOM
    assert body["system"] == [{"type": "text", "text": "Be brief.", "cache_control": {"type": "ephemeral"}},
                              {"type": "text", "text": "It is Thursday."}]
    assert body["messages"] == [{"role": "user", "content": [{"type": "text", "text": "Weather in Paris?"}]}]
    assert body["tools"] == [{"name": "get_weather", "description": "The weather.",
                              "input_schema": TOOL["parameters"]}]
    assert body["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert body["output_config"] == {"effort": "low"}
    assert body["thinking"] == {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
    assert body["fallbacks"] == "default" and body["betas"] == [ar.BINDING_BETA, ar.FALLBACK_BETA]
    # nothing of the Responses API's own is sent on
    assert not {"instructions", "input", "include", "store", "truncation", "prompt_cache_key", "reasoning",
                "parallel_tool_calls", "max_output_tokens"} & set(body)


def test_the_instructions_are_cached_in_two_parts_cut_at_the_chats_today_block() -> None:
    from eve_bridge.chat.telegram import TODAY_HEADER

    assert TODAY_HEADER in ar.CACHE_SPLITS
    blocks = ar.system_blocks("Stable part." + TODAY_HEADER + "10:02 owner: hi", ["It is Thursday."])
    assert blocks == [
        {"type": "text", "text": "Stable part.", "cache_control": {"type": "ephemeral", "ttl": "1h"}},
        {"type": "text", "text": TODAY_HEADER + "10:02 owner: hi", "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "It is Thursday."},
    ]
    assert ar.system_blocks("", []) == []


def test_a_tool_round_goes_back_with_the_models_own_thinking_block() -> None:
    first = ar.response(REPLY, req([]))
    kinds = [o["type"] for o in first["output"]]
    assert kinds == ["reasoning", "message", "function_call"]
    call = first["output"][2]
    assert (call["call_id"], call["name"], json.loads(call["arguments"])) == ("toolu_1", "get_weather",
                                                                              {"city": "Paris"})
    items = [msg("user", "Weather in Paris?"), first["output"][0], call,
             {"type": "function_call_output", "call_id": "toolu_1", "output": "18 C"},
             msg("developer", "One sentence.")]
    messages, notes = ar.messages(items)
    assert notes == []
    assert messages == [
        {"role": "user", "content": [{"type": "text", "text": "Weather in Paris?"}]},
        {"role": "assistant", "content": [THINK, {"type": "tool_use", "id": "toolu_1", "name": "get_weather",
                                                  "input": {"city": "Paris"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "18 C"}]},
        {"role": "system", "content": "One sentence."},          # after the result, in its own place
    ]


def test_another_providers_reasoning_item_is_left_out_and_a_first_assistant_item_gets_a_user_turn() -> None:
    messages, _ = ar.messages([{"type": "reasoning", "id": "rs_x", "encrypted_content": "gAAAA", "summary": []},
                               msg("assistant", "Hello.")])
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["content"] == [{"type": "text", "text": "Hello."}]


def test_pictures_pdfs_and_a_picture_in_a_tools_result() -> None:
    user = msg("user", "Look.")
    user["content"] += [{"type": "input_image", "image_url": "data:image/jpeg;base64,QUJD", "detail": "auto"},
                        {"type": "input_image", "image_url": "https://example.com/a.png"},
                        {"type": "input_file", "filename": "a.pdf", "file_data": "data:application/pdf;base64,UERG"},
                        {"type": "input_file", "filename": "a.zip", "file_data": "data:application/zip;base64,WklQ"}]
    out = [{"type": "input_text", "text": "the screen"}, {"type": "input_image", "image_url": "data:image/png;base64,UE5H"}]
    messages, _ = ar.messages([user, {"type": "function_call", "call_id": "t1", "name": "see", "arguments": "{}"},
                               {"type": "function_call_output", "call_id": "t1", "output": out}])
    blocks = messages[0]["content"]
    assert blocks[1] == {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}}
    assert blocks[2] == {"type": "image", "source": {"type": "url", "url": "https://example.com/a.png"}}
    assert blocks[3] == {"type": "document", "title": "a.pdf",
                         "source": {"type": "base64", "media_type": "application/pdf", "data": "UERG"}}
    assert blocks[4]["type"] == "text" and "a.zip" in blocks[4]["text"]
    result = messages[2]["content"][0]["content"]
    assert [b["type"] for b in result] == ["text", "image"]


def test_no_tools_round_a_schema_and_an_older_model() -> None:
    body = ar.body(req([msg("user", "x")], tool_choice="none", max_output_tokens=16,
                       text={"format": {"type": "json_schema", "name": "a", "strict": True,
                                        "schema": {"type": "object"}}}))
    assert body["tool_choice"] == {"type": "none"} and body["max_tokens"] == 16
    assert body["output_config"] == {"effort": "low", "format": {"type": "json_schema", "schema": {"type": "object"}}}
    forced = ar.body(req([msg("user", "x")], tool_choice={"type": "function", "name": "get_weather"}))
    assert forced["tool_choice"]["type"] == "auto"                # a forced call is refused by the model
    old = ar.body(req([msg("user", "x")], model="anthropic/claude-sonnet-4.6"))
    assert old["model"] == "claude-sonnet-4-6" and "thinking" not in old and "fallbacks" not in old
    assert "betas" not in old and "output_config" not in old


def test_the_reply_in_the_responses_shape_usage_refusal_and_a_cut_reply() -> None:
    r = ar.response(REPLY, req([]))
    assert r["provider"] == "anthropic" and r["status"] == "completed" and r["model"] == "claude-sonnet-5-5"
    assert r["usage"]["input_tokens"] == 1000 and r["usage"]["input_tokens_details"] == {"cached_tokens": 900}
    assert r["usage"]["output_tokens"] == 30 and r["usage"]["anthropic"] == REPLY["usage"]
    refused = ar.response({"id": "m", "stop_reason": "refusal", "content": [], "usage": {}}, req([]))
    assert refused["output"][0]["content"] == [{"type": "refusal", "refusal": ar.REFUSAL_LINE}]
    cut = ar.response({"id": "m", "stop_reason": "max_tokens", "content": [{"type": "text", "text": "a"}],
                       "usage": {}}, req([]))
    assert cut["status"] == "incomplete" and cut["incomplete_details"] == {"reason": "max_output_tokens"}
    from eve_bridge.chat.telegram import parse_response

    calls, text, carry = parse_response(r, allowed={"get_weather"})
    assert calls[0]["args"] == {"city": "Paris"} and text == "Checking."
    assert [c["type"] for c in carry] == ["reasoning", "function_call"]


class FakeStream:
    def __init__(self, message: dict[str, Any]) -> None:
        self._message = message

    async def __aenter__(self) -> "FakeStream":
        return self

    async def __aexit__(self, *a: Any) -> None:
        return None

    @property
    def text_stream(self) -> Any:
        async def gen() -> Any:
            for piece in ("Che", "cking."):
                yield piece
        return gen()

    async def get_final_message(self) -> dict[str, Any]:
        return self._message


class FakeAnthropic:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

        async def create(**kw: Any) -> dict[str, Any]:
            self.sent.append(kw)
            return REPLY

        def stream(**kw: Any) -> FakeStream:
            self.sent.append(kw)
            return FakeStream(REPLY)

        self.beta = SimpleNamespace(messages=SimpleNamespace(create=create, stream=stream))


def test_the_chats_creators_send_claude_to_anthropic_only_with_its_key(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeAnthropic()
    monkeypatch.setattr(openrouter, "anthropic_client", lambda *a, **k: fake)
    class NoResponses:
        def __getattr__(self, name: str) -> Any:
            pytest.fail("the OpenRouter client was used")

    monkeypatch.setattr(computer_agent, "_openai_client", lambda *a, **k: SimpleNamespace(responses=NoResponses()))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    request = req([msg("user", "Weather in Paris?")])
    assert ar.wanted(request) and not ar.wanted({**request, "model": "gpt-6-luna"})
    got = asyncio.run(computer_agent.make_response_creator()(request))
    assert got["provider"] == "anthropic" and fake.sent[0]["model"] == "claude-sonnet-5-5"
    pieces: list[str] = []
    streamed = asyncio.run(computer_agent.make_stream_creator()(request, pieces.append))
    assert pieces == ["Che", "cking."] and streamed["output"][1]["content"][0]["text"] == "Checking."
    monkeypatch.setenv("EVE_ANTHROPIC_DIRECT", "0")
    assert not ar.wanted(request)
    monkeypatch.delenv("EVE_ANTHROPIC_DIRECT")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert not ar.wanted(request)


def test_a_tests_own_client_still_answers_a_claude_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(openrouter, "anthropic_client", lambda *a, **k: pytest.fail("Anthropic was called"))

    class Responses:
        async def create(self, **kw: Any) -> Any:
            return SimpleNamespace(model_dump=lambda exclude_none=True: {"output": [], "model": kw["model"]})

    client = SimpleNamespace(responses=Responses())
    got = asyncio.run(computer_agent.make_response_creator(client=client)(req([msg("user", "x")])))
    assert got == {"output": [], "model": "claude-sonnet-5-5"}


def options(url: str, body: dict[str, Any], extra: Any = None) -> SimpleNamespace:
    return SimpleNamespace(url=url, json_data=body, extra_json=extra, headers=None)


def test_an_openai_model_goes_to_openai_on_its_own_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "oa-key")
    o = options("/responses", {"model": "gpt-6-luna", "reasoning": {"effort": "low"}, "provider": {"x": 1},
                               "input": "hi"})
    openrouter._rewrite(o)
    assert o.url == "https://api.openai.com/v1/responses" and o.headers == {"Authorization": "Bearer oa-key"}
    assert o.json_data == {"model": "gpt-6-luna", "reasoning": {"effort": "low"}, "input": "hi"}
    openrouter._rewrite(o)                                         # a retry builds the same request again
    assert o.url == "https://api.openai.com/v1/responses" and o.json_data["model"] == "gpt-6-luna"
    chat = options("/chat/completions", {"model": "openai/gpt-6-luna", "messages": []},
                   {"usage": {"include": True}, "reasoning": {"enabled": False}, "provider": {"a": 1}})
    openrouter._rewrite(chat)
    assert chat.url == "https://api.openai.com/v1/chat/completions"
    assert chat.json_data == {"model": "gpt-6-luna", "messages": []} and chat.extra_json == {"reasoning_effort": "none"}
    old = options("/chat/completions", {"model": "gpt-4o-mini", "messages": [], "reasoning": {"enabled": False}})
    openrouter._rewrite(old)
    assert old.json_data == {"model": "gpt-4o-mini", "messages": []}
    for path in ("/embeddings", "/audio/transcriptions", "/audio/speech"):
        e = options(path, {"model": "text-embedding-3-small" if path == "/embeddings" else "gpt-4o-transcribe"})
        openrouter._rewrite(e)
        assert e.url == "https://api.openai.com/v1" + path


def test_every_other_model_and_a_missing_key_stay_on_openrouter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "oa-key")
    g = options("/chat/completions", {"model": "google/gemini-3.1-flash-lite", "provider": {"order": ["a"]}})
    openrouter._rewrite(g)
    assert g.url == "/chat/completions" and g.headers is None and g.json_data["provider"] == {"order": ["a"]}
    assert openrouter.provider_for("gpt-6-luna") == "openai" and openrouter.provider_for("google/x") == "openrouter"
    assert openrouter.provider_for("claude-sonnet-5-5") == "openrouter"       # no Anthropic key here
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-key")
    assert openrouter.provider_for("claude-sonnet-5-5") == "anthropic"
    monkeypatch.setenv("EVE_OPENAI_DIRECT", "0")
    o = options("/responses", {"model": "gpt-6-luna"})
    openrouter._rewrite(o)
    assert o.url == "/responses" and o.json_data == {"model": "openai/gpt-6-luna"} and o.headers is None
    monkeypatch.delenv("EVE_OPENAI_DIRECT")
    monkeypatch.delenv("OPENAI_API_KEY")
    o = options("/responses", {"model": "gpt-6-luna"})
    openrouter._rewrite(o)
    assert o.url == "/responses" and o.json_data == {"model": "openai/gpt-6-luna"}


def test_spend_names_the_provider_the_call_went_to_and_prices_claude_at_anthropics_rates(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    rows: list[tuple[Any, ...]] = []
    monkeypatch.setattr(spend, "record", lambda p, m, f, usd, **kw: rows.append((p, m, usd)) or usd)
    spend.record_response("chat", ar.response(REPLY, req([])), model="claude-sonnet-5-5")
    want = (10 * 2.0 + 30 * 10.0 + 900 * 0.10 + 90 * 2.5) / 1e6
    assert rows[0][:2] == ("anthropic", "claude-sonnet-5-5") and rows[0][2] == pytest.approx(want)
    assert pricing.estimate_anthropic_cost("claude-sonnet-5-5", REPLY["usage"]) == pytest.approx(want)
    monkeypatch.setenv("OPENAI_API_KEY", "oa-key")
    spend.record_response("chat", {"output": [], "usage": {"input_tokens": 1_000_000, "output_tokens": 0}},
                          model="gpt-6-luna")
    assert rows[1][0] == "openai" and rows[1][2] == pytest.approx(0.10)
    monkeypatch.delenv("OPENAI_API_KEY")
    spend.record_response("chat", {"output": [], "usage": {"input_tokens": 1, "output_tokens": 0, "cost": 0.5}},
                          model="gpt-6-luna")
    assert rows[2] == ("openrouter", "gpt-6-luna", 0.5)
