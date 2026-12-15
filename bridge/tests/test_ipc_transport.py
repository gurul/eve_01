from __future__ import annotations

import asyncio
import json
import logging
import sys
import tempfile
from typing import Any

import pytest

from eve_bridge.core import ipc
from eve_bridge.hooks._client import post


def test_parse_tcp_loopback_spec() -> None:
    transport = ipc.parse_spec("127.0.0.1:48765")

    assert isinstance(transport, ipc.TcpLoopbackTransport)
    assert transport.address == "127.0.0.1:48765"


def test_parse_tcp_empty_host_uses_loopback() -> None:
    transport = ipc.parse_spec(":48765")

    assert isinstance(transport, ipc.TcpLoopbackTransport)
    assert transport.address == "127.0.0.1:48765"


def test_parse_tcp_rejects_non_loopback_host() -> None:
    with pytest.raises(ValueError, match="loopback"):
        ipc.parse_spec("0.0.0.0:48765")


def test_windows_default_is_tcp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ipc.sys, "platform", "win32")

    assert ipc.default_spec() == "127.0.0.1:48765"


def test_windows_rejects_path_spec(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ipc.sys, "platform", "win32")

    with pytest.raises(ValueError, match="Unix socket paths"):
        ipc.parse_spec(r"C:\tmp\eve-bridge.sock")


def test_make_transport_honors_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVE_BRIDGE_SOCK", ":48766")

    transport = ipc.make_transport()

    assert isinstance(transport, ipc.TcpLoopbackTransport)
    assert transport.address == "127.0.0.1:48766"


def test_posix_default_is_unix_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ipc.sys, "platform", "linux")

    assert ipc.default_spec() == "/tmp/eve-bridge.sock"


def test_hook_post_returns_none_for_invalid_transport_spec() -> None:
    assert post({"evt": "session_start"}, socket_path="0.0.0.0:48765") is None


def _ask(line: bytes, handler: Any) -> Any:
    """One raw line to a real server on a socket of its own; its reply."""
    async def go(path: str) -> Any:
        server = ipc.IPCServer(handler, path)
        await server.start()
        try:
            reader, writer = await asyncio.open_unix_connection(path, limit=2 ** 24)
            writer.write(line)
            writer.write_eof()
            reply = await asyncio.wait_for(reader.read(), 10)
            writer.close()
            return json.loads(reply)
        finally:
            await server.stop()

    with tempfile.TemporaryDirectory(dir="/tmp", prefix="ipc") as folder:
        return asyncio.run(go(f"{folder}/s"))


@pytest.mark.skipif(sys.platform == "win32", reason="a Unix socket")
def test_a_long_event_is_answered_and_one_past_the_bound_is_refused(
        monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    async def size(req: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "size": len(req["prompt"])}

    line = json.dumps({"evt": "turn_begin", "prompt": "x" * 200_000}).encode() + b"\n"      # over asyncio's 64 KiB
    assert _ask(line, size) == {"ok": True, "size": 200_000}
    monkeypatch.setattr(ipc, "MAX_REQUEST_BYTES", 1000)
    with caplog.at_level(logging.WARNING, logger=ipc.log.name):
        assert _ask(b"y" * 1500 + b"\n", size) == {"ok": False, "error": "request too long"}
    assert [r.getMessage() for r in caplog.records] == ["ipc: a request over 1000 bytes was refused"]


@pytest.mark.skipif(sys.platform == "win32", reason="a Unix socket")
def test_a_handler_fault_is_logged_by_event_never_with_the_request(caplog: pytest.LogCaptureFixture) -> None:
    async def broken(_req: dict[str, Any]) -> dict[str, Any]:
        raise KeyError("k")

    with caplog.at_level(logging.ERROR, logger=ipc.log.name):
        reply = _ask(b'{"evt": "turn_begin", "prompt": "private words"}\n', broken)
    assert reply == {"ok": False, "error": "KeyError: 'k'"}
    assert "turn_begin" in caplog.text and "private words" not in caplog.text
