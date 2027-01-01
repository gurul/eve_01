"""prewarm.py: the chat's prompt is cached before the owner sends, never with their draft, never in a turn's way."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from test_link_chat import FakeInlet, http, real_rig, serve, store_at
from test_telegram import NOW, say

from eve_bridge.chat import prewarm
from eve_bridge.core import turn_ledger
from eve_bridge.models import anthropic_responses as ar


@pytest.fixture
def folder(_turn_ledger_in_tmp: Path) -> Path:
    return _turn_ledger_in_tmp


@pytest.fixture
def claude(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "set")


def ledger(folder: Path, ev: str) -> list[dict[str, Any]]:
    return [r for p in sorted(folder.glob("*.jsonl")) for r in map(json.loads, p.read_text().splitlines())
            if r["ev"] == ev]


def clocked(tmp_path: Path, *responses: Any, **kw: Any) -> tuple[Any, dict[str, float]]:
    now = {"t": NOW}
    rig, _ = real_rig(tmp_path, *responses, wall=lambda: now["t"], **kw)
    rig.inlet.app_out = lambda turn, text, kind="say": True
    return rig, now


async def until(done: Any) -> None:
    """The prompt's memory is read on a thread, so a turn of the loop is not enough."""
    async with asyncio.timeout(10):
        while not done():
            await asyncio.sleep(0.002)


async def idle(rig: Any) -> None:
    await until(lambda: not rig.inlet._jobs)


def used(reply: dict[str, Any], tokens: int, cached: int) -> dict[str, Any]:
    return {**reply, "usage": {"input_tokens": tokens, "input_tokens_details": {"cached_tokens": cached},
                               "output_tokens": 5}}


@pytest.mark.parametrize("grade", ["auto", "instant"])
@pytest.mark.parametrize("cards", [None, "json-render"])
def test_the_warm_up_sends_the_next_turns_prefix_to_the_byte(tmp_path: Path, claude: None, grade: str,
                                                             cards: str | None) -> None:
    rig, _ = clocked(tmp_path, say("one"), say(""), say("two"))

    async def go() -> None:
        rig.inlet.hear("first question", on_call=False, app="a" * 8, grade=grade, cards=cards)
        await idle(rig)
        rig.inlet._prewarm = prewarm.Prewarm()                     # as after an hour: nothing is cached
        assert rig.inlet.warm_for_app(grade, cards) == "asked"
        await idle(rig)
        rig.inlet.hear("second question", on_call=False, app="b" * 8, grade=grade, cards=cards)
        await idle(rig)

    asyncio.run(go())
    _, warm, turn = rig.create.requests
    a, b = ar.body(warm), ar.body(turn)
    marked = [s for s in a["system"] if "cache_control" in s]
    assert a["system"] == marked == b["system"][:len(marked)]       # the cached blocks, and nothing uncached
    for key in ("model", "tools", "tool_choice", "thinking", "output_config", "betas"):
        assert a[key] == b[key], key
    assert marked[0]["cache_control"]["ttl"] == "1h"                # as long as CLAUDE_SECS counts on
    assert a["max_tokens"] == 0 and "first question" not in json.dumps(a["messages"])
    # the control: another card engine is another prefix, so the check above can fail
    other = None if cards else "json-render"
    rig2, _ = clocked(tmp_path / "x", say(""))

    async def differs() -> None:
        rig2.inlet.warm_for_app(grade, other)
        await idle(rig2)

    asyncio.run(differs())
    assert ar.body(rig2.create.requests[0])["system"][0] != b["system"][0]


def test_an_openai_models_warm_up_keeps_the_history_and_the_least_answer(tmp_path: Path,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    rig, _ = clocked(tmp_path, say("one"), say(""))
    rig.inlet.config = rig.inlet.config.__class__(**{**rig.inlet.config.__dict__, "model": "gpt-6-luna"})

    async def go() -> None:
        rig.inlet.hear("first question", on_call=False, app="a" * 8)
        await idle(rig)
        rig.inlet._prewarm = prewarm.Prewarm()
        assert rig.inlet.warm_for_app() == "asked"
        await idle(rig)

    asyncio.run(go())
    warm = rig.create.requests[1]
    assert warm["max_output_tokens"] == prewarm.FEWEST_TOKENS and "first question" in json.dumps(warm["input"])


def test_it_is_sent_once_while_the_prompt_stays_cached(tmp_path: Path, claude: None) -> None:
    rig, now = clocked(tmp_path, say(""), say("hi"), say(""))

    async def go() -> None:
        for _ in range(3):
            rig.inlet.warm_for_app()
            await idle(rig)
        assert len(rig.create.requests) == 1
        now["t"] += 50 * 60
        rig.inlet.hear("a question", on_call=False, app="a" * 8)    # a turn reads the cache: an hour from here
        await idle(rig)
        now["t"] += 50 * 60
        rig.inlet.warm_for_app()
        await idle(rig)
        assert len(rig.create.requests) == 2
        now["t"] += 10 * 60
        rig.inlet.warm_for_app()
        await idle(rig)
        assert len(rig.create.requests) == 3

    asyncio.run(go())


def test_when_nothing_is_started(tmp_path: Path, claude: None, monkeypatch: pytest.MonkeyPatch) -> None:
    rig, _ = clocked(tmp_path)
    inlet = rig.inlet
    assert inlet.warm_for_app("think") == "no_cache"
    inlet.muse = True
    assert inlet.warm_for_app() == "relay"
    inlet.muse = False
    inlet._open_turns[1] = (1, 1)
    assert inlet.warm_for_app() == "busy"
    inlet._open_turns.clear()
    monkeypatch.delenv("ANTHROPIC_API_KEY")                          # Claude through OpenRouter: nothing is cached
    assert prewarm.lifetime("claude-sonnet-5-5") == 0
    monkeypatch.setenv(prewarm.ENV, "0")
    assert inlet.warm_for_app() == "off"
    assert rig.create.requests == []


def test_a_warm_up_never_holds_or_fails_a_turn_and_backs_off(tmp_path: Path, claude: None) -> None:
    gate = asyncio.Event()

    async def go() -> None:
        rig, now = clocked(tmp_path, say("the answer"))
        real, seen = rig.inlet._create, []

        async def create(payload: dict[str, Any]) -> dict[str, Any]:
            if payload["max_output_tokens"] in (0, 16):
                seen.append(payload["max_output_tokens"])
                await gate.wait()
                raise RuntimeError("down")
            return await real(payload)

        rig.inlet._create = create
        said: list[str] = []
        rig.inlet.app_out = lambda turn, text, kind="say": said.append(text) or True
        assert rig.inlet.warm_for_app() == "asked"
        await until(lambda: seen)
        assert not rig.inlet.owner_busy() and rig.inlet.warm_for_app() == "wait"
        rig.inlet.hear("a question", on_call=False, app="a" * 8)
        await until(lambda: said)
        assert said == ["the answer"] and seen == [0]                # answered while the warm-up still hangs
        gate.set()
        await idle(rig)
        assert rig.inlet.warm_for_app() == "wait"                    # failed: not tried again at once
        now["t"] += prewarm.RETRY_SECS
        assert rig.inlet.warm_for_app() == "asked"
        await idle(rig)

    asyncio.run(go())


def test_a_refused_zero_token_request_is_asked_again_with_the_least(tmp_path: Path, claude: None) -> None:
    class Refused(Exception):
        status_code = 400

    rig, now = clocked(tmp_path)
    asked: list[int] = []

    async def create(payload: dict[str, Any]) -> dict[str, Any]:
        asked.append(payload["max_output_tokens"])
        if payload["max_output_tokens"] == 0:
            raise Refused
        return say("")

    rig.inlet._create = create

    async def go() -> None:
        for _ in range(2):
            rig.inlet.warm_for_app()
            await idle(rig)
            now["t"] += 3600

    asyncio.run(go())
    assert asked == [0, 16, 16]


def test_a_tool_the_warm_up_asks_for_is_never_run(tmp_path: Path, claude: None) -> None:
    from test_telegram import call

    rig, _ = clocked(tmp_path, call("remember", {"text": "x"}))
    ran: list[str] = []

    async def tool(name: str, *a: Any, **k: Any) -> dict[str, Any]:
        ran.append(name)
        return {"ok": True}

    rig.inlet._tool = tool

    async def go() -> None:
        rig.inlet.warm_for_app()
        await idle(rig)

    asyncio.run(go())
    assert len(rig.create.requests) == 1 and ran == [] and rig.inlet.turns == [] and rig.api.sent == []


def test_the_ledger_counts_warm_ups_used_and_not_and_times_the_first_words(
        tmp_path: Path, claude: None, folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rig, now = clocked(tmp_path, used(say(""), 40000, 0), used(say("hi"), 41000, 40000),
                       used(say("again"), 42000, 1000), used(say(""), 40000, 0))

    async def go() -> None:
        rig.inlet.warm_for_app()
        await idle(rig)
        for turn in ("a" * 8, "b" * 8):
            rig.inlet.hear("a question", on_call=False, app=turn)
            await idle(rig)
        now["t"] += 7200
        rig.inlet.warm_for_app()
        await idle(rig)

    asyncio.run(go())
    warm, model, settled = (ledger(folder, e) for e in ("warm", "model", "turn.settled"))
    assert [(w["door"], w["in"], w["cached"]) for w in warm] == [("app", 40000, 0)] * 2
    assert [m.get("warmed") for m in model] == [True, None]
    assert all(0 <= s["first_ms"] <= s["total_ms"] for s in settled)
    rows = warm + model + settled
    assert turn_ledger.warm_ups(rows)[:2] == (2, 1)
    assert {line.name: line.count for line in turn_ledger.first_replies(rows)} == {
        "app": 2, "app, cached": 1, "app, not cached": 1}
    assert turn_ledger.cli(["turns"]) == 0
    out = capsys.readouterr().out
    assert "First words" in out and "2 made, 1 used by a turn, 1 not used (50%)" in out


def test_the_door_passes_the_settings_and_never_a_draft(tmp_path: Path) -> None:
    async def go() -> None:
        inlet = FakeInlet(store_at(tmp_path))
        got: list[tuple[Any, ...]] = []
        inlet.warm_for_app = lambda *a: got.append(a) or "asked"           # type: ignore[attr-defined]
        server, port, token = await serve(tmp_path, inlet)
        try:
            status, _, raw = await http(port, "POST", "/api/link/warm", {"grade": "instant", "cards": "json-render",
                                                                         "text": "my draft"}, token=token)
            assert status == 200 and json.loads(raw) == {"ok": True, "warm": "asked"}
            assert got == [("instant", "json-render")]
            assert (await http(port, "POST", "/api/link/warm", {"grade": "fast"}, token=token))[0] == 400
            assert (await http(port, "GET", "/api/link/warm", token=token))[0] == 405
            assert (await http(port, "POST", "/api/link/warm", {}, token="wrong"))[0] == 401
            assert len(got) == 1
        finally:
            await server.close()

    asyncio.run(go())


def test_the_tools_ahead_of_a_toolset_opened_for_one_turn_are_cached_by_themselves() -> None:
    def tool(name: str) -> dict[str, Any]:
        return {"type": "function", "name": name, "parameters": {"type": "object", "properties": {}}}

    plain = ar.tools([tool("look"), tool("remember"), tool("open_app")])
    opened = ar.tools([tool("look"), tool("remember"), tool("calendar__list_events"), tool("open_app")])
    assert plain[:2] == opened[:2] and plain[1]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert [("cache_control" in t) for t in opened] == [False, True, False, False]
    assert not any("cache_control" in t for t in ar.tools([tool("look"), tool("remember")]))
    assert not any("cache_control" in t for t in ar.tools([tool("open_app")]))


def test_before_anything_is_said_today_the_prompt_is_cached_for_the_hour_too(tmp_path: Path, claude: None) -> None:
    rig, _ = clocked(tmp_path, say(""))

    async def go() -> None:
        rig.inlet.warm_for_app()
        await idle(rig)

    asyncio.run(go())
    warm = rig.create.requests[0]
    assert ar.stable_end(warm["instructions"]) < 0                   # no "today" block yet
    assert [b["cache_control"] for b in ar.body(warm)["system"]] == [{"type": "ephemeral", "ttl": "1h"}]
    other = ar.body({**warm, "prompt_cache_key": "another caller"})
    assert other["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_a_warm_up_a_whole_turn_overtook_is_not_counted_as_used(tmp_path: Path, claude: None, folder: Path) -> None:
    async def go() -> None:
        rig, _ = clocked(tmp_path, say("one"), say("two"))
        real, gate, waiting = rig.inlet._create, asyncio.Event(), []

        async def create(payload: dict[str, Any]) -> dict[str, Any]:
            if payload["max_output_tokens"] == 0:
                waiting.append(1)
                await gate.wait()
                return say("")
            return await real(payload)

        rig.inlet._create = create
        rig.inlet.warm_for_app()
        await until(lambda: waiting)
        assert rig.inlet.warm_for_app() == "wait" and rig.inlet.warm_for_app("instant") == "asked"
        await until(lambda: len(waiting) == 2)
        rig.inlet.hear("first", on_call=False, app="a" * 8)
        await until(lambda: len(rig.create.requests) == 1 and not rig.inlet.owner_busy())
        gate.set()
        await idle(rig)
        rig.inlet.hear("second", on_call=False, app="b" * 8)
        await idle(rig)

    asyncio.run(go())
    assert [m.get("warmed") for m in ledger(folder, "model")] == [None, None]
