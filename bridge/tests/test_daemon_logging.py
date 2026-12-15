"""The daemon's own logging: its file is bounded, chatty libraries are quiet, and no line carries a command's text."""

from __future__ import annotations

import ast
import logging
from pathlib import Path

import pytest

from eve_bridge import host
from eve_bridge.commands import daemon as command
from eve_bridge.core import log_files, service


@pytest.fixture
def root_logging(monkeypatch: pytest.MonkeyPatch) -> logging.Logger:
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    level, levels = root.level, {name: logging.getLogger(name).level for name in command.CHATTY}
    yield root
    root.setLevel(level)
    for name, was in levels.items():
        logging.getLogger(name).setLevel(was)


def test_the_service_log_is_bounded_and_the_chatty_libraries_are_quiet(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root_logging: logging.Logger) -> None:
    monkeypatch.setattr(service, "log_path", lambda: tmp_path / "eve.log")
    root_logging.handlers = []                      # pytest puts its own back for each phase
    command._start_logging("INFO")
    assert [type(h) for h in root_logging.handlers] == [log_files.BoundedStreamHandler]
    assert not any(logging.getLogger(name).isEnabledFor(logging.INFO) for name in command.CHATTY)


def test_a_journald_log_path_is_text_and_gets_a_plain_handler(
        monkeypatch: pytest.MonkeyPatch, root_logging: logging.Logger) -> None:
    monkeypatch.setattr(service, "log_path", lambda: "journalctl --user -u eve")
    root_logging.handlers = []                      # pytest puts its own back for each phase
    command._start_logging("INFO")
    assert [type(h) for h in root_logging.handlers] == [logging.StreamHandler]


def _logs_said_words(source: str) -> list[int]:
    """The lines whose log call is passed (a slice of) a command's, a hint's or a thought's text."""
    return [node.lineno for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "log"
            and any(isinstance(n, ast.Name) and n.id in ("hint", "text", "command") for a in node.args
                    for n in ([a.value] if isinstance(a, ast.Subscript) else [a]))]


def test_no_host_log_line_passes_a_commands_or_a_thoughts_text() -> None:
    assert _logs_said_words('log.info("pretooluse (%s)", hint[:60])') == [1]          # positive control
    found = {p.name: lines for p in Path(host.__file__).parent.glob("*.py")
             if (lines := _logs_said_words(p.read_text("utf-8")))}
    assert found == {}
