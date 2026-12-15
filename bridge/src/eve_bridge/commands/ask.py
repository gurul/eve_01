"""One request to the running daemon, for the commands that talk to it."""

from __future__ import annotations

import sys
from typing import Any, Optional


def ask(event: dict[str, Any], socket_path: Optional[str], timeout: float = 3.0) -> Optional[dict[str, Any]]:
    """The daemon's answer; None, with a line on stderr, when it is not running (the command then exits 2)."""
    from ..hooks._client import post

    resp = post(event, socket_path=socket_path, timeout=timeout)
    if resp is None:
        print("eve-bridge: daemon not reachable", file=sys.stderr)
    return resp
