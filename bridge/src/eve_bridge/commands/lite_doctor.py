"""`eve-bridge status` and `eve-bridge doctor` in eve lite."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from ..core import profile
from .lite_common import _env_file_profile, _is_port, _lite_ask, _lite_socket, _sets_lite, _shown, _tilde

OK, INFO, FIX = "ok", "--", "!!"  # doctor's marks: fine; nothing to do (or optional); to fix


def _is_file(path: Any) -> bool:
    try:
        return Path(path).expanduser().is_file()
    except OSError:
        return False


def _lite_status() -> int:
    """``eve-bridge status`` in eve lite: yes or no for each part, and nothing besides (no key, path, port or address).
    The daemon's own answer when it runs; the sign-ins are read from this Mac's files when it does not."""
    from ..core import _service_launchd as launchd
    from ..lite import onboarding
    from ..models import openrouter

    answer = _lite_ask(_lite_socket(), {"evt": "status"})
    live = answer is not None and answer.get("ok") is True
    st: dict[str, Any] = answer if live and answer is not None else {}

    def flag(name: str) -> bool:
        return st.get(name) is True

    rows = [
        ("login service installed", launchd.lite_installed()),
        ("login service loaded", launchd.lite_loaded()),
        ("eve answering", live),
        ("OpenRouter signed in", flag("openrouter") if live else openrouter.available()),
        ("Composio signed in", flag("composio") if live else _is_file(onboarding.CONNECT_TOKEN_FILE)),
        ("chat on", flag("chat")),
        ("voice ready", flag("voice")),
        ("phone access on", flag("lan")),
    ]
    width = max(len(name) for name, _ in rows)
    print("eve lite on this Mac:")
    for name, value in rows:
        print(f"  {name:<{width}}  {'yes' if value else 'no'}")
    return 0


def _loose(path: Path) -> bool:
    """Whether ``path``, when it is there, lets another account in: a group or other bit set (a private file is 0600,
    a private folder 0700)."""
    try:
        return bool(path.stat().st_mode & 0o077)
    except OSError:
        return False


def _lite_doctor() -> int:
    """``eve-bridge doctor``: eve lite on this Mac, part by part, each with what to do about it, marked ok, -- (nothing
    to do, or optional) or !! (to fix); exit 1 while anything is to fix. It prints no key, code or token: the daemon's
    status holds words, booleans, ports and counts (lite.py), and files are checked by their mode only."""
    from ..core import _service_launchd as launchd
    from ..core import envfile, toolchain
    from ..lite import lite, lite_web, onboarding
    from ..models import openrouter

    rows: list[tuple[str, str]] = []

    def say(mark: str, line: str) -> None:
        rows.append((mark, line))

    # the profile: the env file is what makes `eve-bridge` in a Terminal eve lite's
    env_file = envfile.env_path()
    if _sets_lite(_env_file_profile(env_file)):
        say(OK, f"profile: {_tilde(env_file)} sets EVE_PROFILE=lite")
    else:
        say(FIX, f"profile: {_tilde(env_file)} does not set EVE_PROFILE=lite, so `eve-bridge` in a Terminal runs full "
                 "eve's commands. Run eve lite's install line again.")

    # the login service, and full eve beside it
    plist = launchd.installed_lite_plist()
    loaded = launchd.lite_loaded()
    if plist is None:
        say(FIX, "login service: not installed. `eve-bridge install --service` installs it.")
    else:
        env, argv = plist.get("EnvironmentVariables"), plist.get("ProgramArguments")
        program = argv[0] if isinstance(argv, list) and argv else None
        if not (isinstance(env, dict) and _sets_lite(str(env.get(profile.PROFILE_ENV) or ""))):
            say(FIX, "login service: it does not pin EVE_PROFILE=lite. `eve-bridge install --service` writes it "
                     "again.")
        elif not (isinstance(program, str) and os.path.isfile(program) and os.access(program, os.X_OK)):
            say(FIX, "login service: the Python it starts is gone. Run eve lite's install line again.")
        elif not loaded:
            say(FIX, "login service: installed, not loaded. `eve-bridge install --service` loads it.")
        else:
            say(OK, "login service: installed and loaded")
    if lite.full_eve_installed():
        say(FIX, f"full eve's login service is installed for this user ({lite.FULL_LABEL}), so eve lite stays down: "
                 "a Mac account has one of them.")

    # the daemon, by its own status
    answer = _lite_ask(_lite_socket(), {"evt": "status"})
    live = answer is not None and answer.get("ok") is True
    st: dict[str, Any] = answer if live and answer is not None else {}
    if not live:
        say(FIX, "eve: not answering on this Mac. Its log is ~/Library/Logs/eve-lite.log"
                 + ("" if loaded else "; `eve-bridge install --service` starts it") + ".")
    elif st.get("restarting") is True:
        say(INFO, "eve: restarting into a new sign-in; run this again in a few seconds")
    elif st.get("state") == lite.READY:
        say(OK if st.get("chat") is True else FIX,
            "eve: running and set up" if st.get("chat") is True
            else "eve: running, but its chat did not start. Its log is ~/Library/Logs/eve-lite.log.")
    else:
        say(INFO, "eve: running, waiting for the OpenRouter sign-in")
    if not ((st.get("openrouter") is True) if live else openrouter.available()):
        say(FIX, "OpenRouter: not signed in. `eve-bridge web open`, then Sign in with OpenRouter.")
    elif live and st.get("openrouter_rejected") is True:
        say(FIX, "OpenRouter: the key was turned down (it was deleted or revoked). `eve-bridge web open`, then "
                 "Sign in with OpenRouter again.")
    else:
        say(OK, "OpenRouter: signed in")
    if (st.get("composio") is True) if live else _is_file(onboarding.CONNECT_TOKEN_FILE):
        say(OK, "Composio: signed in")
    else:
        say(INFO, "Composio: not signed in (optional: on eve's page, Settings, Apps)")
    if live:
        port, lan_port = st.get("port"), st.get("lan_port")
        if st.get("page") is True and _is_port(port):
            say(OK, f"the Mac's page: http://localhost:{port}")
        else:
            say(FIX, "the Mac's page: not up. If this stays so, every port it may use is taken: restart the Mac.")
        if st.get("lan") is True:
            say(OK, "phone access: on" + (f", port {lan_port}" if _is_port(lan_port) else ""))
        else:
            say(INFO, "phone access: off (on eve's page: Settings, Phone access, Add a phone)")
        network = st.get("local_network")
        if network == "ok":
            say(OK, "Local Network: allowed")
        elif network == "blocked":
            say(FIX, "Local Network: blocked, so voice cannot reach a phone (chat still works over HTTPS). System "
                     "Settings, Privacy & Security, Local Network: turn on python3.13.")
        else:
            say(INFO, "Local Network: not known yet (eve checks it when a phone pairs)")
        if st.get("voice") is True:
            say(OK, "voice: ready")
        else:
            say(INFO, "voice: off (it needs the OpenRouter sign-in; see ~/Library/Logs/eve-lite.log)")
        refused = st.get("firewall") if isinstance(st.get("firewall"), dict) else {}
        named = [f"{_shown(str(k).split(':', 1)[-1], 64)} ({int(v)})" for k, v in sorted(refused.items())
                 if isinstance(v, int) and not isinstance(v, bool)]
        if named:
            say(INFO, "firewall: refused " + ", ".join(named) + ". eve lite starts no other program and stays out of "
                      "private folders; nothing to do unless something you use stopped working.")
        else:
            say(OK, "firewall: nothing refused")

    # the files: the page, and the private ones
    web_root = Path(str(os.environ.get(lite_web.WEB_DIR_ENV) or "").strip() or lite_web.PACKAGED_WEB_DIR).expanduser()
    if (web_root / "index.html").is_file():
        say(OK, "web page: installed")
    else:
        say(FIX, "web page: not installed. Run eve lite's install line again.")
    tls = lite.TLS_DIR.expanduser()
    private = [env_file, Path(onboarding.CONNECT_TOKEN_FILE).expanduser(), lite.DEVICES_FILE.expanduser(),
               Path(lite_web.WEB_FILE).expanduser(), tls, tls / "ca.key", tls / "leaf.key"]
    loose = [_tilde(path) for path in private if _loose(path)]
    if loose:
        say(FIX, "private files: other accounts on this Mac can read " + ", ".join(loose)
                 + ". `chmod 600` each file (700 a folder).")
    else:
        say(OK, "private files: this account's alone")
    say(INFO, f"Python {sys.version.split()[0]}: {_tilde(sys.executable)}")
    say(INFO, "Xcode's command line tools: " + ("installed" if toolchain.dev_tools_present() else "not installed")
              + " (eve lite does not use them)")

    print("eve lite on this Mac:")
    for mark, line in rows:
        print(f"  {mark}  {line}")
    fixes = sum(1 for mark, _ in rows if mark == FIX)
    print("Nothing to fix." if not fixes else f"{fixes} to fix, marked {FIX}.")
    return 1 if fixes else 0
