"""The owner's files as the chat may reach them: resolving a path, listing, reading, what a finished task wrote, and a
screenshot of the Mac.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

# One logger for the whole door, under the name its log lines have always had.
log = logging.getLogger("eve_bridge.chat.telegram")

MAX_DOCUMENT_BYTES = 50 * 1024 * 1024   # Bot API limit on sendDocument
MAX_LISTING = 40


def resolve_owner_path(raw: str, home: Optional[Path] = None) -> tuple[Optional[Path], str]:
    """A path the model named → (real path, "") or (None, why not). The rules: inside the owner's home after
    symlinks are followed, and no hidden component anywhere on the way — ~/.ssh, ~/.config, ~/.aws and their
    kind are where the secrets live, and a chat that can reach a Mac must never be a way to read them."""
    home = (home or Path.home()).resolve()
    text = (raw or "").strip()
    if not text:
        return None, "no path given"
    try:
        if text == "~" or text.startswith("~/"):
            path = home / text[2:]                # ~ is the same home the guard below uses
        else:
            path = Path(text)
        if not path.is_absolute():
            path = home / path
        real = path.resolve()
    except (OSError, RuntimeError, ValueError):
        return None, "that path cannot be read"
    try:
        rel = real.relative_to(home)
    except ValueError:
        return None, "only files in the owner's home folder can be sent"
    if any(part.startswith(".") for part in rel.parts):
        return None, "hidden folders and files are off limits"
    if not real.exists():
        return None, "no such file"
    return real, ""


# A task that makes a file for the owner hands it over through eve (owner, 2026-09-25: "route sending files
# through the sending call so that it always works"; a Photo Booth task saved the photo, then tried to attach it
# through a browser, was blocked, and sent only its path). The task is told to name the file's full path, and
# every file the task's result names that was made or changed while it ran is sent, as send_file sends one.
TASK_FILE_HINT = ("\n\n(If you make or save a file the owner should get, such as a photo, a screenshot or a "
                  "document, give its full path in your final answer: eve sends it to them. Do not try to "
                  "attach, upload or open it in a browser yourself.)")
MAX_TASK_FILES = 5
TASK_FILE_SLACK_SECS = 5.0              # a file saved just before the task's clock started still counts
_TASK_LINKED = re.compile(r"\]\(([^)\s]+)\)|`([^`\n]+)`")          # a Markdown link's target, or `code`
_TASK_BARE_START = re.compile(r"(?:file://)?(~/|/Users/)")
# where a bare path may end: after an extension, at a space, punctuation or the end
_TASK_BARE_END = re.compile(r"\.[A-Za-z0-9]{1,6}(?=[\s).,;:!?'\"]|$)")


def _task_path_candidates(text: str) -> list[list[str]]:
    """Each path a result names, as the spellings it could be, shortest first. A bare path may hold spaces and
    dots ("Eve Photo 2026-09-25.jpg", "my.photo.v2.png"), so every place it could end on its line is a
    candidate, and the caller keeps the first that is a real file."""
    out: list[list[str]] = [[next(g for g in m.groups() if g)] for m in _TASK_LINKED.finditer(text)]
    for m in _TASK_BARE_START.finditer(text):
        start = m.start(1)
        line_end = text.find("\n", start)
        rest = text[start: line_end if line_end >= 0 else len(text)]
        nxt = _TASK_BARE_START.search(rest, 2)
        rest = rest[: nxt.start() if nxt else len(rest)][:400]
        out.append([rest[: e.end()].strip() for e in _TASK_BARE_END.finditer(rest)])
    return out


def task_files(result: str, since: float, home: Optional[Path] = None) -> list[Path]:
    """The files a task's result names that the task made: markdown links, `code` and bare ~/ or /Users/ paths
    (URL-encoded or not), each inside the owner's home by resend's own rules (resolve_owner_path), a regular
    file under Telegram's limit, and written at or after ``since`` — an old file a result merely mentions is
    never sent. In order, without repeats, at most MAX_TASK_FILES."""
    from urllib.parse import unquote

    out: list[Path] = []
    for spellings in _task_path_candidates(result or ""):
        for spelling in spellings:
            raw = unquote(spelling).strip()
            if raw.startswith("file://"):
                raw = raw[len("file://"):]
            if not raw.startswith(("/", "~")):
                continue
            real, _ = resolve_owner_path(raw, home)
            if real is None or not real.is_file():
                continue
            try:
                st = real.stat()
            except OSError:
                break
            if real not in out and st.st_size <= MAX_DOCUMENT_BYTES and st.st_mtime >= since - TASK_FILE_SLACK_SECS:
                out.append(real)
            break                                         # this path's file is found: its longer spellings are not
        if len(out) >= MAX_TASK_FILES:
            break
    return out


def list_files(raw: str, home: Optional[Path] = None) -> dict[str, Any]:
    real, why = resolve_owner_path(raw, home)
    if real is None:
        return {"ok": False, "reason": why}
    if not real.is_dir():
        return {"ok": False, "reason": "that is a file, not a folder"}
    entries = []
    for p in real.iterdir():
        if p.name.startswith("."):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        entries.append((st.st_mtime, p.name + ("/" if p.is_dir() else ""), st.st_size))
    entries.sort(reverse=True)
    return {"ok": True, "folder": str(real), "files": [{"name": n, "bytes": s} for _, n, s in entries[:MAX_LISTING]],
            "more": max(0, len(entries) - MAX_LISTING)}


READ_CHARS = 12_000                 # read_file: one file's text, at most
READ_BYTES = 4 * 1024 * 1024        # a bigger file is refused before it is read
TEXT_SUFFIXES = frozenset({".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".yaml", ".yml", ".toml",
                           ".ini", ".cfg", ".conf", ".xml", ".html", ".htm", ".py", ".js", ".ts", ".tsx", ".jsx",
                           ".swift", ".java", ".kt", ".go", ".rs", ".rb", ".sh", ".c", ".h", ".cpp", ".css", ".sql",
                           ".tex", ".srt", ".vtt", ".env.example", ""})


def read_file(raw: str, home: Optional[Path] = None) -> dict[str, Any]:
    """read_file (menu_tools.FILE_TOOLS): a plain-text file's text, under the same rules as list_files and send_file
    (resolve_owner_path: the home folder, no hidden component). Anything else is refused with what to use."""
    real, why = resolve_owner_path(raw, home)
    if real is None:
        return {"ok": False, "reason": why}
    if real.is_dir():
        return {"ok": False, "reason": "that is a folder; list_files shows what it holds"}
    if not real.is_file():
        return {"ok": False, "reason": "no such file"}
    if real.suffix.lower() not in TEXT_SUFFIXES:
        return {"ok": False, "reason": f"{real.suffix or 'that'} is not a plain-text file; send_file sends it here"}
    try:
        size = real.stat().st_size
        if size > READ_BYTES:
            return {"ok": False, "reason": "that file is too big to read here; send_file sends it"}
        with open(real, "rb") as f:
            data = f.read(READ_CHARS * 4)
    except OSError as e:
        return {"ok": False, "reason": f"could not read it ({type(e).__name__})"}
    if b"\x00" in data[:4096]:
        return {"ok": False, "reason": "that file is not text; send_file sends it here"}
    text = data.decode("utf-8", errors="replace")
    return {"ok": True, "path": str(real), "text": text[:READ_CHARS], "clipped": len(text) > READ_CHARS or
            size > len(data)}


def capture_screen() -> Optional[Path]:
    """The screen as a JPEG file (macOS `screencapture`, the same call PyAutoGUI makes). None when it fails —
    no Screen Recording permission, not macOS. The caller deletes the file."""
    if shutil.which("screencapture") is None:
        return None
    fd, name = tempfile.mkstemp(prefix="eve-screen-", suffix=".jpg")
    os.close(fd)
    path = Path(name)
    try:
        r = subprocess.run(["screencapture", "-x", "-t", "jpg", str(path)], capture_output=True, timeout=15)
        if r.returncode == 0 and path.stat().st_size > 0:
            return path
        log.warning("telegram: screencapture failed (%s)", (r.stderr or b"").decode(errors="replace").strip()[:120])
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("telegram: screencapture failed (%s)", type(e).__name__)
    path.unlink(missing_ok=True)
    return None
