"""The daemon's first log lines: which code it runs, and how its matchers meet Claude Code's permissions."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Optional

from ..coding.claude_home import claude_config_dirs
from ..coding.matchers import MatcherConfig
from .common import log


def code_origin() -> str:
    """Which checkout and commit this daemon loaded: "<repo root> @ <short sha> (<branch>)". Logged at start, so a
    daemon running another worktree's code is visible on its first lines (2026-10-08: worktrees sharing one .venv
    re-pointed the editable install, and the live daemon ran a half-built branch with every /api/link path a 404)."""
    here = Path(__file__).resolve().parents[1]

    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(here), *args], capture_output=True, text=True,
                              timeout=3).stdout.strip() or "?"

    try:
        root, sha, branch = (git("rev-parse", "--show-toplevel"), git("rev-parse", "--short", "HEAD"),
                             git("rev-parse", "--abbrev-ref", "HEAD"))
    except Exception:  # noqa: BLE001 — not a git checkout (an installed wheel): say where the code is
        return str(here)
    return f"{root} @ {sha} ({branch})"


def log_permission_config_summary(matchers: MatcherConfig) -> None:
    """One-shot log at startup: how does the matcher interact with Claude Code's
    own permissions config? Flags the two most confusing misalignments:

    1. defaultMode == 'bypassPermissions' AND matcher is non-strict — only
       always_ask patterns are asked (on the phone, with the relay on); everything
       else is silently bypassed.
    2. matcher.strict but defaultMode unsuitable — strict mode wants
       bypassPermissions, otherwise unmatched commands still go through Claude
       Code's normal prompt UI.
    """
    # The daemon serves every config home it was pointed at, so summarize the
    # first one that actually exists rather than assuming ~/.claude.
    candidates = [d / "settings.json" for d in claude_config_dirs()]
    settings_path = next((p for p in candidates if p.exists()), candidates[0])
    default_mode: Optional[str] = None
    ask_count = 0
    if settings_path.exists():
        try:
            with settings_path.open() as f:
                data = json.load(f)
            perms = data.get("permissions") or {}
            default_mode = perms.get("defaultMode")
            ask_count = len(perms.get("ask") or [])
        except (OSError, ValueError) as e:
            log.debug("could not read settings.json for permission summary: %s", e)

    matcher_summary = (
        f"matcher: strict={matchers.strict} "
        f"auto_allow={len(matchers.auto_allow)} "
        f"always_ask={len(matchers.always_ask)}"
    )
    log.info("%s", matcher_summary)
    log.info("code: %s", code_origin())
    log.info(
        "settings.json (%s): permissions.defaultMode=%r ask=%d",
        settings_path, default_mode or "(unset)", ask_count,
    )

    if default_mode == "bypassPermissions" and not matchers.strict:
        log.warning(
            "permissions.defaultMode='bypassPermissions' + matcher.strict=false: "
            "only always_ask patterns (%d defined) are asked, on the phone with the "
            "Telegram relay on; everything else is auto-approved without any "
            "human-in-the-loop. To ask about every un-vetted command, set "
            "`strict = true` in your matchers.toml.",
            len(matchers.always_ask),
        )
    elif matchers.strict and default_mode not in ("bypassPermissions", None):
        log.warning(
            "matcher.strict=true but permissions.defaultMode=%r: unmatched "
            "commands are asked on the phone (relay on) AND Claude Code may still surface "
            "its own terminal prompt depending on the mode. Strict mode is "
            "designed to pair with defaultMode='bypassPermissions'.",
            default_mode,
        )
