"""log_files: the daemon's log and the audit file are bounded, and no line is lost when one turns over."""

from __future__ import annotations

import io
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from eve_bridge.core import audit, log_files

# Started as launchd starts the daemon: the log opened for appending is already its stdout and stderr. It logs N
# numbered lines from several threads, with a child holding the old descriptor.
DAEMON = """
import logging, subprocess, sys, threading
from pathlib import Path
from eve_bridge.core import log_files
log_files.CHECK_EVERY = 10
h = log_files.BoundedStreamHandler(Path(sys.argv[1]), max_bytes=int(sys.argv[2]))
logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[h])
child = subprocess.Popen(["/bin/sh", "-c", "read x; echo from-the-child >&2"], stdin=subprocess.PIPE)
def work(k):
    for n in range(500):
        logging.info("line %d-%d %s", k, n, "x" * 40)
ts = [threading.Thread(target=work, args=(k,)) for k in range(4)]
[t.start() for t in ts]; [t.join() for t in ts]
child.communicate(b"go\\n")
print("stdout too", flush=True)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="an open file cannot be renamed there")
def test_the_daemons_log_turns_over_under_its_own_descriptors(tmp_path: Path) -> None:
    log = tmp_path / "eve.log"
    with log.open("ab") as f:
        done = subprocess.run([sys.executable, "-c", DAEMON, str(log), "70000"], stdout=f, stderr=f, timeout=60)
    assert done.returncode == 0, log.read_text()
    old, new = log_files.older(log).read_text().splitlines(), log.read_text().splitlines()
    assert 70_000 <= log_files.older(log).stat().st_size < 70_000 + 11 * 60     # one look in ten lines
    assert "log: a new file; the one before it is eve.log.1" in new
    both = old + new
    assert {f"line {k}-{n} {'x' * 40}" for k in range(4) for n in range(500)} <= set(both)      # not one lost
    assert "stdout too" in new and "from-the-child" in both
    assert new[-1] == "stdout too"


def test_nothing_turns_over_below_the_bound_or_when_stderr_is_something_else(tmp_path: Path) -> None:
    log = tmp_path / "eve.log"
    log.write_bytes(b"x" * 100)
    fd = os.open(log, os.O_WRONLY | os.O_APPEND)
    other = os.open(tmp_path / "other", os.O_WRONLY | os.O_CREAT)
    try:
        assert not log_files.turn_over_fds(log, (fd,), max_bytes=101)
        assert not log_files.turn_over_fds(log, (other,), max_bytes=10)           # a terminal, a pipe, another file
        assert not log_files.turn_over_fds(tmp_path / "missing", (fd,), max_bytes=10)
        assert [p.name for p in sorted(tmp_path.iterdir())] == ["eve.log", "other"]
        assert log_files.turn_over_fds(log, (other, fd), max_bytes=100)           # positive control
        os.write(fd, b"new")
        os.write(other, b"still mine")
    finally:
        os.close(fd)
        os.close(other)
    assert log.read_bytes() == b"new" and (tmp_path / "other").read_bytes() == b"still mine"
    assert log_files.older(log).stat().st_size == 100


def test_a_log_that_cannot_turn_over_says_so_once_and_goes_on(tmp_path: Path, monkeypatch) -> None:
    def refuse(*_a, **_k):
        raise PermissionError("no")

    monkeypatch.setattr(log_files, "turn_over_fds", refuse)
    monkeypatch.setattr(log_files, "CHECK_EVERY", 1)
    out = io.StringIO()
    handler = log_files.BoundedStreamHandler(tmp_path / "x.log", out)
    for n in range(5):
        handler.emit(logging.LogRecord("t", logging.INFO, "", 0, f"line {n}", None, None))
    said = out.getvalue().splitlines()
    assert [s for s in said if s.startswith("line")] == [f"line {n}" for n in range(5)]
    assert [s for s in said if s.startswith("log:")] == ["log: could not start a new file (PermissionError); it goes on growing"]


def record(log: audit.AuditLog, hint: str) -> None:
    log.record(session_id="s", tool_name="Bash", hint=hint, matcher="default", decision=None, source="defer")


def test_the_audit_file_turns_over_and_the_viewer_reads_across(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(log_files, "turn_over", lambda p, n=2000, real=log_files.turn_over: real(p, n))
    log = audit.AuditLog(tmp_path / "audit.jsonl")
    for n in range(100):
        record(log, f"cmd-{n}")
    older = log_files.older(log.path)
    assert log.path.stat().st_size < 2300 and 2000 <= older.stat().st_size < 2300
    assert sorted(p.name for p in tmp_path.iterdir()) == ["audit.jsonl", "audit.jsonl.1"]       # two files, not more
    hints = [e["hint"] for e in audit.iter_entries(log.path)]
    assert hints == [f"cmd-{n}" for n in range(100 - len(hints), 100)] and len(hints) > 10       # in order, no gap
    out = io.StringIO()
    in_new = len(log.path.read_text().splitlines())
    audit.render(path=log.path, last=in_new + 2, ascii_only=True, out=out)
    assert len(out.getvalue().splitlines()) == in_new + 3                                        # the header too


def test_following_the_audit_goes_on_in_the_new_file_without_repeating(tmp_path: Path, monkeypatch) -> None:
    log = audit.AuditLog(tmp_path / "audit.jsonl")
    record(log, "before")
    real_sleep, stop = time.sleep, threading.Event()

    def nap(_secs: float) -> None:
        if stop.is_set():
            raise KeyboardInterrupt
        real_sleep(0.005)

    monkeypatch.setattr(audit.time, "sleep", nap)
    out = io.StringIO()
    viewer = threading.Thread(target=lambda: audit.render(path=log.path, last=1, ascii_only=True, follow=True, out=out))
    viewer.start()

    def wait(text: str) -> None:
        end = time.monotonic() + 5
        while text not in out.getvalue() and time.monotonic() < end:
            real_sleep(0.005)
        assert text in out.getvalue()

    wait("before")
    real_sleep(0.05)
    record(log, "first")
    log_files.turn_over(log.path, 1)
    record(log, "second")
    wait("second")
    stop.set()
    viewer.join(5)
    assert [line.split()[-1] for line in out.getvalue().splitlines()[1:]] == ["before", "first", "second"]
