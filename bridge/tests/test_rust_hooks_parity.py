"""Every Rust hook (rust/) against the Python hook it stands in for: the same stdin and the same daemon reply give the
same bytes on the socket, the same stdout and the same exit code. Skipped until the hooks are built
(``cd rust && cargo build --release``); AGENTS.md rule 11."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Iterator, Optional

import pytest

BUILT = Path(__file__).resolve().parents[2] / "rust" / "target" / "release"
HOOKS = ("pretooluse", "posttooluse", "permission_request", "session_start", "session_end", "user_prompt_submit",
         "stop", "notification")
DECIDES = ("pretooluse", "permission_request")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not all((BUILT / f"eve-hook-{h.replace('_', '-')}").exists() for h in HOOKS),
    reason="the Rust hooks are not built")

BASE = {"session_id": "s-1", "tool_use_id": "t1", "tool_name": "Bash", "cwd": "/x y", "permission_mode": "default",
        "transcript_path": "/t.jsonl"}
QUESTION = {"questions": [{"question": " Which? ", "options": [{"label": "A"}, {"label": " "}, {"label": "B"}, 3]},
                          {"question": None}, 7]}
PAYLOADS: list[bytes] = [
    b"", b"nope", b"[]", b'{"session_id": "\xff"}', b'{"session_id": "\\ud800x", "message": "\\ud83d\\ude00"}',
    *(json.dumps({**BASE, **more}, ensure_ascii=False).encode() for more in (
        {"tool_input": {"command": 'ls | grep "é 日本"\n\t\x01'}}, {"tool_input": QUESTION}, {"tool_input": "raw"},
        {"tool_input": {"x": 1, "y": "z"}}, {"tool_input": {"questions": [{"question": "q", "options": 3}]}},
        {"prompt": " \u001c hi  \n"}, {"prompt": 5}, {"message": {"a": [1.5, True, None]}, "type": "idle"},
        {"session_id": 1e22, "notification_type": "n"}))]
REPLIES = [b'{"ok": true, "decision": "%s"}\n' % d for d in (b"allow", b"deny", b"ask", b"other")] + [
    b'{"ok": false, "decision": "allow"}\n', b"bad\n", b""]


class Daemon:
    def __init__(self, path: str) -> None:
        self.path, self.reply, self.got = path, b"", None
        self._sock = socket.socket(socket.AF_UNIX)
        self._sock.bind(path)
        self._sock.listen(8)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            conn, _ = self._sock.accept()
            with conn, conn.makefile("rb") as f:
                self.got = f.readline()
                conn.sendall(self.reply)

    def run(self, argv: list[str], payload: bytes, reply: bytes) -> tuple[Any, ...]:
        self.reply, self.got = reply, None
        done = subprocess.run(argv, input=payload, capture_output=True, timeout=30,
                              env={**os.environ, "EVE_BRIDGE_SOCK": self.path})
        error: Optional[bytes] = done.stderr.strip().splitlines()[-1] if done.returncode else None
        return self.got, done.stdout, done.returncode, error


@pytest.fixture(scope="module")
def daemon() -> Iterator[Daemon]:
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="evp") as folder:      # a socket's path is at most 104 bytes
        yield Daemon(f"{folder}/s")


@pytest.mark.parametrize("hook", HOOKS)
def test_the_rust_hook_does_what_the_python_hook_does(daemon: Daemon, hook: str) -> None:
    python = [sys.executable, "-m", f"eve_bridge.hooks.{hook}"]
    rust = [str(BUILT / f"eve-hook-{hook.replace('_', '-')}")]
    cases = [(p, b'{"ok": true}\n') for p in PAYLOADS]
    if hook in DECIDES:
        cases += [(PAYLOADS[5], reply) for reply in REPLIES]
    sent = 0
    for payload, reply in cases:
        want = daemon.run(python, payload, reply)
        assert daemon.run(rust, payload, reply) == want, (payload, reply)
        sent += want[0] is not None
    assert sent > 5                                                            # the hooks did reach this daemon
