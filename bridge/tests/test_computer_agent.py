"""computer_agent.py, the browser lane's planner, against a scripted Responses client and a fake lane: the config,
reading a reply, the retry, cancel, a question with no listener, the action log and the bill.
tests/test_agent_browser_lane.py covers what it does with a plan."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from eve_bridge.computer.computer_agent import (
    AgentConfig,
    AgentEvent,
    ComputerAgent,
    configured,
    response_text,
)

# ---- fakes -------------------------------------------------------------------------

def _message(text: str) -> dict:
    return {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}


def _response(rid: str, *items: dict, status: str = "completed", **extra) -> dict:
    return {"id": rid, "status": status, "output": list(items), **extra}


class FakeClient:
    """Serves scripted responses in order; records every request."""

    def __init__(self, responses: list[dict], raise_first: list[BaseException] | None = None) -> None:
        self.responses = list(responses)
        self.raise_first = list(raise_first or [])
        self.requests: list[dict] = []
        self.gate: asyncio.Event | None = None
        self.calls = 0

    async def __call__(self, request: dict) -> dict:
        self.requests.append(request)
        self.calls += 1
        if self.gate is not None:
            await self.gate.wait()
        if self.raise_first:
            raise self.raise_first.pop(0)
        if not self.responses:
            raise AssertionError("client ran out of scripted responses")
        return self.responses.pop(0)


def _plan_response(plan: dict) -> dict:
    return _response("p1", _message(json.dumps(plan)))


def _agent(client: FakeClient, tmp: Path, **kw) -> tuple[ComputerAgent, list[AgentEvent]]:
    events: list[AgentEvent] = []
    cfg = kw.pop("config", AgentConfig(runs_dir=tmp / "runs"))
    clock = kw.pop("clock", lambda: 1.0)
    return ComputerAgent(client, config=cfg, on_event=events.append, clock=clock, **kw), events


async def _no_sleep(_s: float) -> None:
    pass


PLAN = {"needs_eyes": False, "why": "", "final_say": "The page is open.", "success": None, "steps": [
    {"kind": "open_url", "target": "https://news.example.test", "label_hint": "", "text": "", "key": "", "expect": None,
     "consequential": False}]}
DONE = {"status": "complete", "next_index": 1, "reason": "", "confirm": "", "sentence": "The page is open.",
        "ledger": [{"index": 1, "step": "open url https://news.example.test", "effect": "confirmed"}]}


class Lane:
    """A browser lane that serves scripted plan results."""

    def __init__(self, *results: dict) -> None:
        self.results, self.runs = list(results or (DONE,)), 0

    async def outline(self) -> dict[str, Any]:
        return {"app": "browser", "lines": ["link: Top stories"], "title": "", "url": ""}

    async def run_plan(self, plan: dict, request: str, start: int = 0, approved=None, success_rejected=False) -> dict:
        self.runs += 1
        return self.results.pop(0)


def _logged(a: ComputerAgent) -> list[dict]:
    return [json.loads(ln) for ln in a.run_log.read_text().splitlines()]


# ---- config and the reply ----------------------------------------------------------

def test_configured_defaults_and_env(caplog) -> None:
    c = configured({})
    assert c.enabled and c.model == "gpt-6.1-terra" and c.plan_exec_effort == "low" and c.api_timeout_secs == 90.0
    c = configured({"EVE_COMPUTER_CONTROL": "off", "EVE_AGENT_MODEL": "gpt-5.6-sol", "EVE_PLAN_EXEC_REASONING": "xhigh",
                    "EVE_AGENT_RUNS_DIR": "/tmp/runs-elsewhere"})
    assert not c.enabled and c.model == "gpt-5.6-sol" and c.plan_exec_effort == "xhigh"
    assert c.runs_dir == Path("/tmp/runs-elsewhere")
    with caplog.at_level("WARNING"):
        assert configured({"EVE_PLAN_EXEC_REASONING": "turbo"}).plan_exec_effort == "low"
    assert "turbo" in caplog.text


def _phased(text: str, phase: str) -> dict:
    return {**_message(text), "phase": phase}


def test_the_reply_is_its_final_message() -> None:
    assert response_text(_response("r1", {"type": "reasoning"}, _message("done"))) == "done"
    assert response_text(_response("r2", _phased("looking", "commentary"), _phased("It is on.", "final_answer"))) == "It is on."
    assert response_text(_response("r3", _phased("let me check", "commentary"))) == "let me check"    # nothing else to say
    refusal = {"type": "message", "role": "assistant", "content": [{"type": "refusal", "refusal": "I won't."}]}
    assert response_text(_response("r4", refusal)) == "I won't."
    assert response_text(_response("r5")) == ""


def test_a_bad_reply_raises() -> None:
    call = {"type": "function_call", "name": "rm_rf", "call_id": "c1", "arguments": "{}"}
    for bad in (_response("r", _message("cut"), status="incomplete"), _response("r", status="failed"),
                _response("r", call), {"status": "completed", "output": None}):
        with pytest.raises(RuntimeError):
            response_text(bad)


# ---- one run -----------------------------------------------------------------------

def test_transient_api_error_retries_once(tmp_path: Path) -> None:
    class APIConnectionError(Exception):
        pass

    client = FakeClient([_plan_response(PLAN)], raise_first=[APIConnectionError("down")])
    a, _ = _agent(client, tmp_path, sleep=_no_sleep, browser=Lane())
    assert asyncio.run(a.run_in_browser("open the news")) == ("The page is open.", "")
    assert len(client.requests) == 2 and client.requests[0] == client.requests[1]
    assert any(ln.get("retry") == "APIConnectionError" for ln in _logged(a))
    client = FakeClient([_plan_response(PLAN)], raise_first=[APIConnectionError("down"), APIConnectionError("still down")])
    lane = Lane()
    a, _ = _agent(client, tmp_path, sleep=_no_sleep, browser=lane)
    assert asyncio.run(a.run_in_browser("open the news")) == ("", "") and lane.runs == 0    # no plan: handed on whole


def test_cancel_interrupts_an_inflight_request(tmp_path: Path) -> None:
    client, lane = FakeClient([_plan_response(PLAN)]), Lane()
    a, _ = _agent(client, tmp_path, browser=lane)

    async def go() -> tuple[str, str]:
        client.gate = asyncio.Event()                  # never set: the request hangs forever
        task = asyncio.create_task(a.run_in_browser("open the news"))
        for _ in range(20):
            await asyncio.sleep(0)
        assert len(client.requests) == 1 and a.status()["running"] is True
        a.cancel(reason="hushed by a touch")
        return await asyncio.wait_for(task, timeout=1.0)

    assert asyncio.run(go()) == ("Stopped: hushed by a touch.", "") and lane.runs == 0
    assert a.status() == {"running": False, "goal": "open the news", "final": "Stopped: hushed by a touch."}
    assert {"cancelled": "hushed by a touch"}.items() <= _logged(a)[-3].items()      # then final, then the bill


def test_steer_is_refused_when_nothing_runs(tmp_path: Path) -> None:
    a, _ = _agent(FakeClient([]), tmp_path)
    assert a.steer("too early") is False


def test_a_question_without_a_listener_is_a_no(tmp_path: Path) -> None:
    ask = {"status": "needs_human", "next_index": 1, "confirm": "Send", "reason": "", "ledger": []}

    async def boom(_q: str) -> str:
        raise RuntimeError("the call dropped")

    async def silent(_q: str) -> str:
        return "  "

    for listener in (None, boom, silent):
        lane = Lane(ask, DONE)
        a, events = _agent(FakeClient([_plan_response(PLAN)]), tmp_path, browser=lane, ask_user=listener)
        assert asyncio.run(a.run_in_browser("send it")) == ("Okay, I stopped before that: Send.", "") and lane.runs == 1
        assert any(e.kind == "ask" and e.text == "Should I go ahead: Send?" for e in events)


def test_the_action_log_and_the_bill(tmp_path: Path) -> None:
    from eve_bridge.models import jev

    usage = {"input_tokens": 1_000_000, "input_tokens_details": {"cached_tokens": 200_000}, "output_tokens": 100_000}
    client = FakeClient([{**_plan_response(PLAN), "usage": usage}])
    times = iter([1.0] * 2 + [7.5] * 60)
    a, _ = _agent(client, tmp_path, clock=times.__next__, browser=Lane())
    jev.METER.add({"usage": {"input_tokens": 500}}, 230.0)          # a Jev call made before the run: not billed
    asyncio.run(a.run_in_browser("open the news"))
    lines = _logged(a)
    assert a.run_log.parent == tmp_path / "runs" and lines[0]["goal"] == "open the news"
    assert any("plan" in ln for ln in lines) and any("ledger" in ln for ln in lines)
    assert lines[-2]["final"] == "The page is open." and lines[-2]["browser_only"] is True
    bill = lines[-1]["bill"]                                         # the bill closes every log
    assert bill["model"] == "gpt-6.1-terra" and bill["calls"] == 1
    assert bill["tokens"] == {"in": 1_000_000, "cached": 200_000, "out": 100_000}
    assert abs(bill["usd"] - 1.31) < 1e-6 and bill["jev"] == {"calls": 0, "input_tokens": 0, "ms": 0, "errors": 0, "usd": 0.0}
    assert abs(bill["total_usd"] - 1.31) < 1e-6 and bill["secs"] == 6.5
    # a model the table does not know: tokens yes, dollars null, never a guess
    cfg = AgentConfig(runs_dir=tmp_path / "runs2", model="gpt-9-mystery")
    b, _ = _agent(FakeClient([{**_plan_response(PLAN), "usage": usage}]), tmp_path, config=cfg, browser=Lane())
    asyncio.run(b.run_in_browser("open the news"))
    bill = _logged(b)[-1]["bill"]
    assert bill["usd"] is None and bill["total_usd"] is None and bill["tokens"]["in"] == 1_000_000


def test_jev_calls_during_a_run_are_billed(tmp_path: Path) -> None:
    from eve_bridge.models import jev

    class Asking(Lane):
        async def outline(self) -> dict[str, Any]:
            jev.METER.add({"usage": {"input_tokens": 3000}}, 240.0)      # a step asked mid-run
            jev.METER.add({}, 3000.0, error=True)                        # and one that failed
            return await super().outline()

    a, _ = _agent(FakeClient([_plan_response(PLAN)]), tmp_path, browser=Asking())
    asyncio.run(a.run_in_browser("open the news"))
    bill = _logged(a)[-1]["bill"]
    assert bill["jev"]["calls"] == 2 and bill["jev"]["input_tokens"] == 3000 and bill["jev"]["errors"] == 1
    assert abs(bill["jev"]["usd"] - 3000 * 0.042 / 1_000_000) < 1e-12 and bill["jev"]["ms"] == 3240


def test_bill_report_sums_the_runs(tmp_path: Path) -> None:
    import bill_report  # tools/ is on the pytest path (pyproject.toml)

    runs = tmp_path / "runs"
    runs.mkdir()
    (runs / "2026-09-21-100000.jsonl").write_text(
        json.dumps({"goal": "open mail"}) + "\n" + json.dumps({"turn": 1}) + "\n"
        + json.dumps({"bill": {"model": "gpt-6-astra", "calls": 2, "tokens": {"in": 100, "cached": 20, "out": 10},
                               "usd": 0.0013, "jev": {"calls": 3, "input_tokens": 900, "ms": 700, "errors": 0, "usd": 0.0000378},
                               "total_usd": 0.0013378, "secs": 4.2}}) + "\n")
    (runs / "2026-09-21-110000.jsonl").write_text(
        json.dumps({"goal": "old run"}) + "\n" + json.dumps({"final": "done"}) + "\n")          # no bill: older log
    (runs / "2026-09-21-120000.jsonl").write_text(
        json.dumps({"goal": "mystery"}) + "\n" + json.dumps({"bill": {"model": "gpt-9", "calls": 1, "tokens": {"in": 5, "cached": 0, "out": 1},
                                                                       "usd": None, "jev": {"calls": 0, "input_tokens": 0, "ms": 0, "errors": 0, "usd": 0.0},
                                                                       "total_usd": None, "secs": 1.0}}) + "\n"
        + "not json\n")
    rows, without = bill_report.read_bills(runs)
    assert [r["goal"] for r in rows] == ["open mail", "mystery"] and without == 1
    total = bill_report.summarize(rows)
    assert total["runs"] == 2 and total["unpriced"] == 1 and abs(total["usd"] - 0.0013) < 1e-9
    assert total["model_in"] == 105 and total["jev_calls"] == 3 and total["jev_tokens"] == 900 and total["secs"] == 5.2
    assert bill_report.main(["--runs", str(runs)]) == 0
    empty = tmp_path / "empty"
    empty.mkdir()
    assert bill_report.main(["--runs", str(empty)]) == 0                # says "no bill lines", never $0
    assert bill_report.main(["--runs", str(tmp_path / "missing")]) == 1
