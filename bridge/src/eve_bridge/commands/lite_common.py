"""What eve lite's commands share: asking its daemon, plain lines for the screen, and its files."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Optional

from ..core import profile

_OPAQUE = re.compile(r"[A-Za-z0-9_\-+/=.%]{24,}")      # a run this long is a key or a code, never a word (lite_web)
LITE_NOT_ANSWERING = ("eve is not answering on this Mac. `eve-bridge status` says whether its login service is "
                      "installed and loaded; its log is ~/Library/Logs/eve-lite.log.")
LITE_REFUSED = "eve did not do that. Try again."


def _lite_socket() -> str:
    """eve lite's IPC socket, as its daemon takes it (lite.ipc_path: a socket file, never a TCP port). Read once per
    command: a TCP address in EVE_BRIDGE_SOCK is said once, not on every poll."""
    from ..lite import lite

    return str(lite.ipc_path())


def _lite_ask(sock: str, event: dict[str, Any], timeout: float = 5.0) -> Optional[dict[str, Any]]:
    """One request to eve lite's daemon on its 0600 socket (lite.py's IPC); None when nothing answers."""
    from ..hooks._client import post

    answer = post(event, socket_path=sock, timeout=timeout, connect_timeout=2.0)
    return answer if isinstance(answer, dict) else None


def _lite_answered(answer: Optional[dict[str, Any]]) -> bool:
    """Whether the daemon answered ``ok``; otherwise why not, on stderr."""
    if answer is None:
        print(f"eve-bridge: {LITE_NOT_ANSWERING}", file=sys.stderr)
        return False
    if answer.get("ok") is not True:
        print(f"eve-bridge: {_plain_line(answer.get('error'), LITE_REFUSED)}", file=sys.stderr)
        return False
    return True


def _shown(text: Any, limit: int = 300) -> str:
    """``text`` without control or format characters (a terminal acts on them), at most ``limit`` characters."""
    import unicodedata

    value = text if isinstance(text, str) else str(text)
    return "".join(ch for ch in value if unicodedata.category(ch)[0] != "C")[:limit]


def _plain_line(text: Any, fallback: str) -> str:
    """``text`` as one printable line; ``fallback`` when there is none, or when it holds a run that reads as a key or a
    code (lite_web's rule: nothing eve shows carries one, whatever said it)."""
    line = " ".join(_shown(text).split()) if isinstance(text, str) else ""
    return fallback if not line or _OPAQUE.search(line) else line


def _is_port(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value < 65536


def _tilde(path: Any) -> str:
    """``path`` with this user's home written ~, for a line on the screen."""
    text, home = str(path), str(Path.home())
    return "~" + text[len(home):] if text == home or text.startswith(home.rstrip("/") + "/") else text


def _env_file_profile(path: Path) -> str:
    """The EVE_PROFILE the env file at ``path`` sets (its last line that sets it, as envfile reads the file); "" when it
    sets none or is not there, "unreadable" when it cannot be read."""
    from ..core.envfile import parse_env_file

    try:
        text = Path(path).expanduser().read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return ""
    except (OSError, ValueError):
        return "unreadable"
    return parse_env_file(text).get(profile.PROFILE_ENV, "")


def _sets_lite(value: str) -> bool:
    try:
        return profile.is_lite({profile.PROFILE_ENV: value})
    except profile.ProfileError:
        return False
