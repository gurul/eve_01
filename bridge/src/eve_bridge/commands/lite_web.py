"""`eve-bridge web` in eve lite: open eve in this Mac's browser, and the browsers that can use it."""

from __future__ import annotations

import contextlib
import json
import os
import plistlib
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Iterator, Optional

from .lite_common import _is_port, _lite_answered, _lite_ask, _lite_socket, _shown

WEB_OPEN_WAIT_SECS = 20.0         # `web open` waits this long for eve to answer; a restart after a sign-in takes ~5 s
IPC_POLL_SECS = 0.5
OPEN = "/usr/bin/open"
LAUNCH_SERVICES = Path("Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist")
_CS_DARWIN_USER_TEMP_DIR = 65537  # <unistd.h>: confstr's name for this user's own temporary folder (os has no name)
_BUNDLE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,254}")
LITE_NOT_LOADED = ("eve-bridge: eve lite is not running on this Mac, and its login service is not loaded. "
                   "`eve-bridge install --service` starts it.")
LITE_NO_CODE = "eve-bridge: eve answered without a sign-in code. Try again."
LITE_NO_BROWSER = ("eve-bridge: no browser opened. Run this in a Terminal on the Mac itself, signed in at its screen, "
                   "or open Eve from Applications.")
LITE_LOGIN_UNUSED = ("eve-bridge: the browser did not sign in to eve within two minutes, so that sign-in is gone. Run "
                     "`eve-bridge web open` again, or open Eve from Applications.")


def _run_web_open(wait: float) -> int:
    """``eve-bridge web open`` (spec M4, the Mac's sign-in): this Mac's browser, signed in to eve. A one-time code comes
    over the 0600 IPC socket and goes into a page in this user's own temporary folder (0600, mkstemp) that sends the
    browser on to ``http://localhost:<port>/#login=<code>``; ``open`` opens that page. So the code is never printed,
    logged or in a command line. The page is deleted once the browser signed in with it, once the code ran out (two
    minutes), and on Ctrl-C, SIGTERM or SIGHUP. ``wait``: how long eve may take to answer, as it may be starting, or
    restarting into a sign-in; when nothing answers and launchd has no eve lite loaded, nothing is coming, so it does not
    wait. One line on stdout names the page's address (install-lite.sh reads its port)."""
    from ..core import _service_launchd as launchd
    from ..lite import web_auth

    sock = _lite_socket()
    deadline = time.monotonic() + wait
    asked_launchd = False
    while True:
        answer = _lite_ask(sock, {"evt": "web_login"})
        if answer is not None and answer.get("ok") is True:
            break
        if answer is None and not asked_launchd:
            asked_launchd = True
            if not launchd.lite_loaded():
                print(LITE_NOT_LOADED, file=sys.stderr)
                return 1
        if time.monotonic() >= deadline:
            _lite_answered(answer)
            return 1
        time.sleep(IPC_POLL_SECS)
    issued = time.monotonic()
    code, port = answer.get("code"), answer.get("port")
    if not (isinstance(code, str) and web_auth.TOKEN.fullmatch(code) and _is_port(port)):
        print(LITE_NO_CODE, file=sys.stderr)
        return 1
    url = f"http://localhost:{port}"
    try:
        fd, page = tempfile.mkstemp(prefix="eve-open-", suffix=".html", dir=_user_tmp())
    except OSError as e:
        print(f"eve-bridge: the sign-in page could not be written ({type(e).__name__}).", file=sys.stderr)
        return 1
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(_login_page(f"{url}/#login={code}"))
        with _stop_on_signals():
            if not _open_in_browser(page):
                print(LITE_NO_BROWSER, file=sys.stderr)
                return 1
            print(f"eve is open in your browser: {url}", flush=True)
            if not _login_used(sock, code, issued + web_auth.LOGIN_SECS):
                print(LITE_LOGIN_UNUSED, file=sys.stderr)
        return 0
    finally:
        with contextlib.suppress(OSError):
            os.unlink(page)


def _login_used(sock: str, code: str, until: float) -> bool:
    """Wait until the browser signed in with ``code`` (lite.py's web_login_used), or until the monotonic ``until``."""
    while True:
        answer = _lite_ask(sock, {"evt": "web_login_used", "code": code})
        if answer is not None and answer.get("used") is True:
            return True
        if time.monotonic() >= until:
            return False
        time.sleep(IPC_POLL_SECS)


def _login_page(url: str) -> bytes:
    """A page that sends the browser on to ``url`` at once and leaves no history entry (location.replace), with a meta
    refresh where scripts are off. ``url`` was checked (a port, and a code of URL-safe characters), so it needs no
    escaping in either place."""
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"referrer\" content=\"no-referrer\">"
            f"<meta http-equiv=\"refresh\" content=\"0; url={url}\">"
            "<title>Opening eve</title></head><body>"
            f"<script>location.replace({json.dumps(url)})</script>"
            "<p>Opening eve…</p></body></html>").encode("utf-8")


def _user_tmp() -> Optional[str]:
    """This user's own temporary folder: $TMPDIR, else the one macOS keeps for the user (a start from launchd or
    AppleScript may have no TMPDIR, or one that is gone, and /tmp is every account's); None, tempfile's own choice,
    where neither is a folder."""
    folder = os.environ.get("TMPDIR") or ""
    if os.path.isdir(folder):
        return folder
    if sys.platform == "darwin":
        try:
            mine = os.confstr(_CS_DARWIN_USER_TEMP_DIR) or ""
        except (OSError, ValueError):
            mine = ""
        if os.path.isdir(mine):
            return mine
    return None


@contextlib.contextmanager
def _stop_on_signals() -> Iterator[None]:
    """SIGTERM and SIGHUP (a closed Terminal) end the command through Python's own exit, so its ``finally`` runs: the
    page holding a sign-in code is deleted whatever stops ``web open``."""
    def stop(signum: int, _frame: Any) -> None:
        raise SystemExit(128 + signum)

    saved: dict[int, Any] = {}
    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            saved[sig] = signal.signal(sig, stop)
        except (ValueError, OSError):               # not the main thread: the default stays
            pass
    try:
        yield
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)


def _default_browser() -> Optional[str]:
    """The bundle id of the app LaunchServices opens http links with, the default browser; None when its record names
    none (Safari, the default) or cannot be read."""
    try:
        with open(Path.home() / LAUNCH_SERVICES, "rb") as f:
            data = plistlib.load(f)
    except Exception:  # noqa: BLE001 — no record, or one that does not parse: the default browser is Safari
        return None
    handlers = data.get("LSHandlers") if isinstance(data, dict) else None
    for scheme in ("http", "https"):
        for handler in handlers if isinstance(handlers, list) else []:
            if not isinstance(handler, dict) or str(handler.get("LSHandlerURLScheme", "")).lower() != scheme:
                continue
            bundle = handler.get("LSHandlerRoleAll")
            if isinstance(bundle, str) and "." in bundle and _BUNDLE_ID.fullmatch(bundle):
                return bundle
    return None


def _open_in_browser(path: str) -> bool:
    """Open the page at ``path`` in the default browser, by the browser's bundle id: the app that opens .html files may
    be an editor, which would show the page instead of following it. Plain ``open`` when no browser is named, or that
    one does not start."""
    browser = _default_browser()
    for argv in ([OPEN, "-b", browser, path], [OPEN, path]) if browser else ([OPEN, path],):
        try:
            done = subprocess.run(argv, capture_output=True, timeout=30, check=False, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            continue
        if done.returncode == 0:
            return True
    return False


def _when(stamp: Any) -> str:
    if not isinstance(stamp, (int, float)) or isinstance(stamp, bool) or stamp <= 0:
        return "?"
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp))
    except (OverflowError, OSError, ValueError):
        return "?"


def _run_web_devices() -> int:
    """``eve-bridge web devices``: the browsers that can open eve, oldest first, by id, kind and browser."""
    answer = _lite_ask(_lite_socket(), {"evt": "devices"})
    if not _lite_answered(answer):
        return 1
    listed = answer.get("devices")
    devices = [d for d in listed if isinstance(d, dict)] if isinstance(listed, list) else []
    if not devices:
        print("No browser can open eve yet. On this Mac, `eve-bridge web open`; for a phone, on eve's page: Settings, "
              "Phone access, Add a phone.")
        return 0
    print(f"{len(devices)} browser{'s' if len(devices) != 1 else ''} can open eve:")
    for d in devices:
        print(f"  {_shown(d.get('id'), 8):8}  {_shown(d.get('label'), 64):24}  {_shown(d.get('host'), 64)}  "
              f"paired {_when(d.get('created'))}, last seen {_when(d.get('last_seen'))}")
    print("`eve-bridge web revoke <id>` signs one out; `eve-bridge web revoke all` signs them all out.")
    return 0


def _run_web_revoke(target: str) -> int:
    """``eve-bridge web revoke <id|all>``: sign browsers out; their open links close (lite.py's revoke)."""
    from ..lite import web_auth

    wanted = target.strip().lower()
    if not (wanted == "all" or web_auth.DEVICE_ID.fullmatch(wanted)):
        print("eve-bridge: give a browser's id from `eve-bridge web devices`, or all.", file=sys.stderr)
        return 2
    answer = _lite_ask(_lite_socket(), {"evt": "revoke", "id": wanted}, timeout=30.0)
    if not _lite_answered(answer):
        return 1
    revoked = answer.get("revoked")
    gone = [_shown(i, 8) for i in revoked if isinstance(i, str)] if isinstance(revoked, list) else []
    if gone:
        print("Signed out of eve: " + ", ".join(gone))
        return 0
    if wanted == "all":
        print("No browser was signed in; nothing changed.")
        return 0
    print(f"No browser has the id {wanted}; nothing changed. `eve-bridge web devices` lists them.")
    return 1


def _run_web_lan(on: bool) -> int:
    """``eve-bridge web lan on|off``: eve's door for phones and laptops on the Wi-Fi, remembered across restarts."""
    answer = _lite_ask(_lite_socket(), {"evt": "lan", "on": on}, timeout=30.0)
    if not _lite_answered(answer):
        return 1
    if answer.get("lan") is True:
        print("Phone access is on: a phone or laptop on this Wi-Fi can open eve once it is paired (on eve's page: "
              "Settings, Phone access, Add a phone).")
    else:
        print("Phone access is off: only this Mac's browser can open eve.")
    return 0 if (answer.get("lan") is True) == on else 1
