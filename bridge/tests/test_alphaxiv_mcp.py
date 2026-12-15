"""alphaXiv's paper-search server in eve's background computer tasks (alphaxiv_mcp.py, codex_computer.py)."""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import pytest

from eve_bridge.computer import alphaxiv_mcp, codex_computer

KEY = "ax-canary-7Qp2Zr9"            # a made-up value: the tests look for it where it must never be


async def _no(_: str) -> str:
    return "no"


def _agent() -> codex_computer.CodexComputerAgent:
    agent = codex_computer.CodexComputerAgent(on_event=lambda e: None, ask_user=_no)
    agent.vault = type("EmptyVault", (), {"items": staticmethod(lambda: [])})()
    return agent


def test_a_task_thread_gets_alphaxiv_with_the_bearer_header_when_the_key_is_set(
        monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("ALPHAXIV_API_KEY", f"  {KEY}\n")
    caplog.set_level(logging.DEBUG)
    params = _agent()._thread_params()
    server = params["config"]["mcp_servers"]["alphaxiv"]
    assert server["url"] == "https://api.alphaxiv.org/mcp/v1"
    assert server["http_headers"] == {"Authorization": f"Bearer {KEY}"}
    assert set(server["enabled_tools"]) == alphaxiv_mcp.TOOL_NAMES
    assert params["developerInstructions"] == codex_computer.INSTRUCTIONS + alphaxiv_mcp.INSTRUCTIONS
    assert "discover_papers" in params["developerInstructions"]
    assert params["sandbox"] == "read-only" and params["approvalPolicy"] == "on-request"
    assert KEY not in params["developerInstructions"]
    assert KEY not in caplog.text


@pytest.mark.parametrize("value", [None, "", "   "])
def test_a_task_thread_has_no_alphaxiv_without_the_key(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    if value is None:
        monkeypatch.delenv("ALPHAXIV_API_KEY", raising=False)
    else:
        monkeypatch.setenv("ALPHAXIV_API_KEY", value)
    params = _agent()._thread_params()
    assert "config" not in params
    assert params["developerInstructions"] == codex_computer.INSTRUCTIONS
    assert alphaxiv_mcp.server_config() is None


def test_alphaxiv_sits_beside_the_vault_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALPHAXIV_API_KEY", KEY)
    agent = _agent()
    agent.vault = type("Vault", (), {"items": staticmethod(lambda: ["one"])})()
    params = agent._thread_params()
    assert set(params["config"]["mcp_servers"]) == {"eve_vault", "alphaxiv"}
    assert params["developerInstructions"] == (codex_computer.INSTRUCTIONS + codex_computer.VAULT_INSTRUCTIONS
                                              + alphaxiv_mcp.INSTRUCTIONS)


def test_only_reading_tools_are_enabled() -> None:
    config = alphaxiv_mcp.server_config({"ALPHAXIV_API_KEY": KEY})
    assert config is not None
    for tool in ("save_papers_to_folder", "remove_papers_from_folder", "move_papers_between_folders",
                 "create_folder", "rename_folder", "delete_folder", "edit_private_paper_metadata",
                 "publish_paper", "follow_researcher", "unfollow_researcher"):
        assert tool not in config["enabled_tools"]


def _form(server: str = "alphaxiv", tool: str = "discover_papers", **meta: Any) -> dict[str, Any]:
    return {"threadId": "thread", "serverName": server, "mode": "form",
            "requestedSchema": {"type": "object", "properties": {}},
            "_meta": {"codex_approval_kind": "mcp_tool_call", "tool_name": tool, **meta}}


def test_codex_accepts_only_alphaxivs_reading_tool_approvals() -> None:
    assert alphaxiv_mcp.tool_call(_form()) and alphaxiv_mcp.tool_call(_form(tool="get_paper_content"))
    assert not alphaxiv_mcp.tool_call(_form(tool="publish_paper"))
    assert not alphaxiv_mcp.tool_call(_form(tool="delete_folder"))
    assert not alphaxiv_mcp.tool_call(_form(server="cua_repl"))
    assert not alphaxiv_mcp.tool_call(_form(codex_approval_kind="other"))
    live = {"serverName": "alphaxiv", "mode": "form", "requestedSchema": {"type": "object", "properties": {}},
            "message": 'Allow the alphaxiv MCP server to run tool "discover_papers"?',
            "_meta": {"codex_approval_kind": "mcp_tool_call", "persist": ["session", "always"], "tool_params": {}}}
    assert alphaxiv_mcp.tool_call(live)                         # the tool named only in the message
    assert not alphaxiv_mcp.tool_call({**live, "message": 'Allow the alphaxiv MCP server to run tool "publish_paper"?'})
    asks_for_input = _form()
    asks_for_input["requestedSchema"] = {"type": "object", "properties": {"x": {"type": "string"}}}
    assert not alphaxiv_mcp.tool_call(asks_for_input)


def _answer(params: dict[str, Any]) -> dict[str, Any]:
    agent = _agent()
    agent.thread_id = "thread"
    sent: list[dict[str, Any]] = []

    async def send(msg: dict[str, Any]) -> None:
        sent.append(msg)

    agent._send = send  # type: ignore[method-assign]
    asyncio.run(agent._answer_request({"id": 7, "method": "mcpServer/elicitation/request", "params": params}))
    return sent[-1]


def test_a_task_approves_a_reading_tool_and_declines_a_library_change() -> None:
    assert _answer(_form())["result"] == {"action": "accept", "content": {}}
    assert _answer(_form(tool="publish_paper"))["result"] == {"action": "decline"}


def test_the_key_is_never_logged_or_sent_back(monkeypatch: pytest.MonkeyPatch,
                                              caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("ALPHAXIV_API_KEY", KEY)
    caplog.set_level(logging.DEBUG)
    reply = _answer(_form())
    assert KEY not in json.dumps(reply) and KEY not in caplog.text
    assert KEY not in repr(alphaxiv_mcp.INSTRUCTIONS)
