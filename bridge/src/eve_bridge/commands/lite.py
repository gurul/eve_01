"""eve lite (docs/lite.md, profile.py) is eve for people other than the owner: one install line, two browser
sign-ins and a web app on the Wi-Fi. Under EVE_PROFILE=lite, cli.main hands the command line to main() here, which has
eve lite's commands and no others: its daemon (lite.py), its login service (_service_launchd's lite unit), its web
app's sign-in and devices (`web`), a check of the whole install (`doctor`), its uninstall, and `memory forget`. Full
eve's commands (the robot, BLE, the Mac's lanes, Claude Code's hooks, Telegram, the iPhone app, self-update through
git) cannot be reached from it, and full eve's own command line is as it was."""

from __future__ import annotations

import argparse
import logging
import sys

from .. import __version__
from ..core import profile
from .lite_doctor import _lite_doctor, _lite_status
from .lite_uninstall import _lite_uninstall
from .lite_web import WEB_OPEN_WAIT_SECS, _run_web_devices, _run_web_lan, _run_web_open, _run_web_revoke

LITE_INSTALL_LINE = "curl -fsSL https://github.com/gurul/eve_01/releases/latest/download/install-lite.sh | bash"
LITE_NO_HOOKS = ("eve lite does not use Claude Code's hooks, so there is nothing to install there. "
                 "`eve-bridge install --service` installs eve lite's login service.")
LITE_NO_HOOKS_GONE = ("eve lite installs no Claude Code hooks, so there is nothing to remove there. "
                      "`eve-bridge lite uninstall` removes eve lite.")
LITE_UPDATE = ("eve-bridge: eve lite does not update itself. Run its install line again; it keeps your settings and "
               "memory:\n  " + LITE_INSTALL_LINE)
LITE_MAC_ONLY = "eve-bridge: eve lite runs on a Mac (macOS 14 or later), not on {platform!r}."


def _seconds(text: str) -> float:
    """--wait's value: seconds, from 0 to a day."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number of seconds: {text!r}") from None
    if not 0.0 <= value <= 86400.0:                 # NaN fails here too
        raise argparse.ArgumentTypeError(f"seconds from 0 to 86400, not {text!r}")
    return value


def _lite_parser() -> tuple[argparse.ArgumentParser, dict[str, argparse.ArgumentParser]]:
    """eve lite's commands, and the parsers of those that take a subcommand (for their help)."""
    parser = argparse.ArgumentParser(
        prog="eve-bridge",
        description="eve lite on this Mac: its daemon, its login service and its web app (docs/lite.md).")
    parser.add_argument("--version", action="version", version=f"eve-bridge {__version__} (eve lite)")
    sub = parser.add_subparsers(dest="cmd")

    p_daemon = sub.add_parser("daemon", help="Run eve lite's daemon (its login service runs this)")
    p_daemon.add_argument("--socket", default=None, help="IPC socket path override (a socket file)")
    p_daemon.add_argument("--log-level", default="INFO")

    p_install = sub.add_parser("install", help="With --service: install eve lite's login service")
    p_install.add_argument("--service", action="store_true",
                           help="Start eve lite now and at every login (launchd agent com.github.eve-bridge.lite)")
    p_uninstall = sub.add_parser("uninstall", help="With --service: remove eve lite's login service")
    p_uninstall.add_argument("--service", action="store_true", help="Stop eve lite and remove its launchd agent")
    sub.add_parser("status", help="Whether eve lite is installed, running and signed in: yes or no for each")
    p_update = sub.add_parser("update", help="Say how eve lite updates: by running its install line again")
    p_update.add_argument("-y", "--yes", action="store_true", help=argparse.SUPPRESS)

    p_web = sub.add_parser("web", help="eve's web app: open it on this Mac, and the browsers that can use it")
    web_sub = p_web.add_subparsers(dest="web_cmd")
    p_open = web_sub.add_parser("open", help="Open eve in this Mac's browser, signed in (Eve in Applications runs this)")
    p_open.add_argument("--wait", type=_seconds, default=WEB_OPEN_WAIT_SECS, metavar="SECONDS",
                        help=f"How long to wait for eve to answer (default {WEB_OPEN_WAIT_SECS:.0f})")
    web_sub.add_parser("devices", help="List the browsers that can open eve")
    p_revoke = web_sub.add_parser("revoke", help="Sign a browser out of eve: its id from `web devices`, or all")
    p_revoke.add_argument("id", metavar="ID|all")
    p_lan = web_sub.add_parser("lan", help="Turn phone access on or off: eve's door for phones on this Wi-Fi")
    p_lan.add_argument("state", choices=("on", "off"))

    sub.add_parser("doctor", help="Check eve lite on this Mac, part by part, and say what to fix")

    p_lite = sub.add_parser("lite", help="eve lite itself: uninstall")
    lite_sub = p_lite.add_subparsers(dest="lite_cmd")
    p_remove = lite_sub.add_parser("uninstall", help="Remove eve lite from this Mac; asks before deleting its memory")
    p_remove.add_argument("--dry-run", action="store_true", help="Say what it would remove, and remove nothing")

    p_memory = sub.add_parser("memory", help="eve's memory: forget")
    memory_sub = p_memory.add_subparsers(dest="memory_cmd")
    p_forget = memory_sub.add_parser("forget", help="Count what matches in every store, then forget it on a yes")
    p_forget.add_argument("query", help="The words to forget; a phrase in double quotes matches as written")
    return parser, {"web": p_web, "lite": p_lite, "memory": p_memory}


def main(argv: list[str], applied: list[str]) -> int:
    """eve lite's command line. ``applied``: what profile.apply changed in this process, for
    the daemon's log."""
    parser, parents = _lite_parser()
    args = parser.parse_args(argv)
    if args.cmd is None:
        parser.print_help()
        return 1
    if args.cmd == "daemon":
        from ..lite import lite

        lite.setup_logging(args.log_level)
        _say_profile(applied)
        return lite.run_daemon(args)
    if args.cmd in ("install", "uninstall"):
        if not args.service:
            print(LITE_NO_HOOKS if args.cmd == "install" else LITE_NO_HOOKS_GONE)
            return 0
        if sys.platform != "darwin":
            print(LITE_MAC_ONLY.format(platform=sys.platform), file=sys.stderr)
            return 2
        from ..core import _service_launchd

        return _service_launchd.install_lite() if args.cmd == "install" else _service_launchd.uninstall_lite()
    if args.cmd == "update":
        print(LITE_UPDATE, file=sys.stderr)
        return 2
    if args.cmd == "status":
        return _lite_status()
    if args.cmd == "doctor":
        return _lite_doctor()
    if getattr(args, f"{args.cmd}_cmd") is None:    # web, lite and memory take a subcommand
        parents[args.cmd].print_help()
        return 1
    if args.cmd == "web":
        if args.web_cmd == "open":
            return _run_web_open(args.wait)
        if args.web_cmd == "devices":
            return _run_web_devices()
        if args.web_cmd == "revoke":
            return _run_web_revoke(args.id)
        return _run_web_lan(args.state == "on")
    if args.cmd == "lite":
        return _lite_uninstall(dry_run=args.dry_run)
    from .memory import _run_memory_store

    return _run_memory_store(args)


def _say_profile(applied: list[str]) -> None:
    """profile.apply ran before logging was set up, so its own line went nowhere: the daemon's log gets one now, with
    names and a count only. A secret it removed is named, so the log says why a key in the env file does nothing."""
    removed = [name for name in applied if profile.is_secret_name(name)
               and name not in profile.LITE_FORCED and name not in profile.LITE_DEFAULTS]
    logging.getLogger("eve_bridge.cli").info("profile: eve lite: %d switches set; removed %s", len(applied) - len(removed),
                                     ", ".join(removed) or "nothing")
