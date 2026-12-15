"""Append-only JSONL log of every PreToolUse decision, plus a CLI viewer.

Useful for "what did I let through last week?" forensics — especially when
running with ``defaultMode: bypassPermissions`` + ``strict = false`` where the
matcher silently auto-approves a lot of things.

One line per decision::

    {"ts":"2026-05-16T01:23:45.123+0800","session":"abc12345","tool":"Bash",
     "hint":"git push origin main","matcher":"ask","decision":"allow",
     "source":"stick","elapsed_s":2.3}

Fields:
  ts        ISO-8601 local timestamp with offset
  session   first 8 chars of the session id (full id is noisy)
  tool      tool name (Bash / Edit / Read / ...)
  hint      short summary of what's being run (command, file path, ...)
  matcher   matcher classification: "allow" / "ask" / "default"
  decision  what the bridge actually returned: "allow" / "deny" / null
  source    how we arrived at the decision:
              "auto_allow" — matcher short-circuited to allow
              "telegram"   — the owner answered the yes/no on the phone
              "defer"      — bridge returned no opinion (Claude Code's flow ran)
              "telegram_relay" — the Claude relay is on: allowed without asking
              "jev_shadow" — a second line: Jev's risk verdict for a relayed command, logged only
              "jev_safe" — the relay allowed after Jev judged the command safe
              "jev_error_asked" / "jev_error_deferred" — Jev could not judge it (error, timeout): the phone
                           was asked "[Jev: unavailable]" and answered / did not answer (Claude Code's flow ran)
              "jev_error"  — older logs only: a failed verdict was allowed (before 2026-10-26)
              "jev_risky_deferred" — Jev judged it risky, the phone did not answer: Claude Code's flow ran
  elapsed_s elapsed seconds for the round-trip (older entries only)
  Older logs also hold "stick" (A/B on the eve) and "timeout": the robot no longer decides prompts.
  jev       {"verdict","why","destroys","escapes","publishes","secrets","ms"} when Jev judged the command

Append failures are logged once and don't propagate; the daemon must never
crash because of audit IO.

The file is bounded (log_files.py): past ``log_files.MAX_BYTES`` it becomes ``<name>.1``, replacing the one
before it, and a new one starts. The viewer reads both, so a turn-over never empties its tail.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Optional

from ..core import log_files

log = logging.getLogger(__name__)


def default_path() -> Path:
    """Per-platform audit log location, matching the daemon log conventions."""
    override = os.environ.get("EVE_BRIDGE_AUDIT")
    if override:
        return Path(override).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "eve-bridge-audit.jsonl"
    if sys.platform == "win32":
        return Path.home() / "AppData" / "Local" / "eve-bridge" / "audit.jsonl"
    # Linux / other Unix: XDG_DATA_HOME convention.
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "eve-bridge" / "audit.jsonl"


class AuditLog:
    """Append-only JSONL recorder.

    Stateless beyond the cached path and a "ever failed?" sticky flag so we
    don't spam logs with the same IOError on every PreToolUse.
    """

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or default_path()
        self._failure_logged = False

    def record(
        self,
        *,
        session_id: str,
        tool_name: str,
        hint: str,
        matcher: str,
        decision: Optional[str],
        source: str,
        elapsed_s: Optional[float] = None,
        jev: Optional[dict[str, Any]] = None,
    ) -> None:
        entry: dict[str, Any] = {
            "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "session": (session_id or "")[:8],
            "tool": tool_name or "",
            "hint": (hint or "")[:200],
            "matcher": matcher,
            "decision": decision,
            "source": source,
        }
        if elapsed_s is not None:
            entry["elapsed_s"] = round(elapsed_s, 3)
        if jev:
            entry["jev"] = jev              # the command-risk verdict beside the regex class (typed_ask.py)
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            log_files.turn_over(self.path)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line)
        except OSError as e:
            if not self._failure_logged:
                log.warning("audit log write failed (will not retry-log): %s: %s", self.path, e)
                self._failure_logged = True


# ---- viewer (powers `eve-bridge audit` subcommand) ----

# ANSI colour escapes; suppressed by `--ascii` or when stdout isn't a tty.
_ANSI_RESET = "\033[0m"
_ANSI_DIM = "\033[2m"
_ANSI_RED = "\033[31m"
_ANSI_GREEN = "\033[32m"
_ANSI_YELLOW = "\033[33m"


def iter_entries(
    path: Optional[Path] = None,
    *,
    decision: Optional[str] = None,
    source: Optional[str] = None,
    tool: Optional[str] = None,
) -> Iterator[dict[str, Any]]:
    """Stream parsed entries from the audit file in chronological order.

    Bad lines (JSONDecodeError) are silently skipped — never crash the viewer
    on a partially-written record at the tail.
    """
    target = path or default_path()
    for part in (log_files.older(target), target):
        try:
            f = part.open(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            continue
        with f:
            for raw in f:
                entry = _parse(raw, decision=decision, source=source, tool=tool)
                if entry is not None:
                    yield entry


def _parse(raw: str, *, decision: Optional[str], source: Optional[str], tool: Optional[str]) -> Optional[dict[str, Any]]:
    """One line as an entry that passes the filters, else None."""
    raw = raw.strip()
    if not raw:
        return None
    try:
        entry = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(entry, dict):
        return None
    if decision is not None and entry.get("decision") != decision:
        return None
    if source is not None and entry.get("source") != source:
        return None
    if tool is not None and entry.get("tool") != tool:
        return None
    return entry


def _fmt_decision(dec: Optional[str], *, ascii_only: bool) -> str:
    label = (dec or "—")[:5]
    pad = f"{label:<5}"
    if ascii_only:
        return pad
    if dec == "allow":
        return f"{_ANSI_GREEN}{pad}{_ANSI_RESET}"
    if dec == "deny":
        return f"{_ANSI_RED}{pad}{_ANSI_RESET}"
    return f"{_ANSI_DIM}{pad}{_ANSI_RESET}"


def _fmt_source(src: str, *, ascii_only: bool) -> str:
    pad = f"{src[:11]:<11}"
    if ascii_only:
        return pad
    if src in ("telegram", "stick"):                  # a person decided ("stick": older logs)
        return f"{_ANSI_YELLOW}{pad}{_ANSI_RESET}"
    if src == "timeout":
        return f"{_ANSI_RED}{pad}{_ANSI_RESET}"
    return f"{_ANSI_DIM}{pad}{_ANSI_RESET}"


def format_entry(entry: dict[str, Any], *, ascii_only: bool = False, width: int = 120) -> str:
    """One-line aligned rendering. Hint truncates to fill the remaining width."""
    ts = entry.get("ts") or ""
    # ts is "YYYY-MM-DDTHH:MM:SS.mmm±HH:MM" — slice out the HH:MM:SS.mmm part.
    time_str = ts.split("T", 1)[1][:12] if "T" in ts else ts[:12]
    tool = (entry.get("tool") or "")[:8]
    dec_segment = _fmt_decision(entry.get("decision"), ascii_only=ascii_only)
    src_segment = _fmt_source(entry.get("source") or "", ascii_only=ascii_only)
    hint = (entry.get("hint") or "").replace("\n", " ")

    # Available width for the hint = total - fixed columns - separators.
    # Columns: time(12) tool(8) decision(5) source(11) = 36 + 4 spaces = 40 chars.
    avail = max(20, width - 40)
    if len(hint) > avail:
        hint = hint[: avail - 1] + "…"

    return f"{time_str:<12} {tool:<8} {dec_segment} {src_segment} {hint}"


def _terminal_width(default: int = 120) -> int:
    try:
        return os.get_terminal_size().columns
    except OSError:
        return default


def render(
    *,
    path: Optional[Path] = None,
    last: int = 20,
    decision: Optional[str] = None,
    source: Optional[str] = None,
    tool: Optional[str] = None,
    ascii_only: bool = False,
    follow: bool = False,
    out=sys.stdout,
) -> int:
    """Power for the ``eve-bridge audit`` subcommand."""
    target = path or default_path()
    use_color = (not ascii_only) and out.isatty()
    width = _terminal_width()

    # Header.
    if use_color:
        out.write(f"{_ANSI_DIM}# audit log: {target}{_ANSI_RESET}\n")
    else:
        out.write(f"# audit log: {target}\n")

    if not target.exists() and not log_files.older(target).exists():
        out.write("# (empty — no PreToolUse decisions recorded yet)\n")
        return 0

    # Keep only the requested tail of matching records. The log is append-only
    # across daemon restarts, so collecting the entire history grows without
    # bound even when the viewer prints its default 20 lines.
    matching = iter_entries(target, decision=decision, source=source, tool=tool)
    entries = deque(matching, maxlen=last) if last > 0 else matching
    for e in entries:
        out.write(format_entry(e, ascii_only=not use_color, width=width) + "\n")

    if not follow:
        return 0

    # Follow mode: poll the file for new bytes. Cross-platform (no inotify dep).
    out.flush()
    f = None
    try:
        while f is None:                                 # just turned over: the next decision makes the file
            try:
                f = target.open(encoding="utf-8", errors="replace")
            except FileNotFoundError:
                time.sleep(0.5)
        f.seek(0, os.SEEK_END)
        while True:
            line = f.readline()
            if not line:
                time.sleep(0.5)
                f = _reopened(f, target)
                continue
            entry = _parse(line, decision=decision, source=source, tool=tool)
            if entry is not None:
                out.write(format_entry(entry, ascii_only=not use_color, width=width) + "\n")
                out.flush()
    except KeyboardInterrupt:
        return 0
    finally:
        if f is not None:
            f.close()


def _reopened(f: Any, target: Path) -> Any:
    """At the end of ``f``: the file to read on from. The new one at ``target`` once the file was turned over, ``f``
    from its start when it was truncated, else ``f`` as it is."""
    try:
        now = target.stat()
    except OSError:
        return f
    if not os.path.samestat(os.fstat(f.fileno()), now):
        at = f.tell()
        if f.readline():                                 # written between the last read and the turn-over: read it first
            f.seek(at)
            return f
        with f:
            return target.open(encoding="utf-8", errors="replace")
    if now.st_size < f.tell():
        f.seek(0)
    return f
