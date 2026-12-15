"""Eve Link and the owner's accounts: pairing, notifications, sign-ins, the weekly refresh, the places history."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from typing import Any


def add_apps(sub: Any) -> None:
    p = sub.add_parser(
        "apps",
        help="The owner's direct apps (Gmail, Calendar, Drive, GitHub, Maps, Wispr Flow): sign in, or show what is up",
        description="login google: browser sign-in with the Desktop OAuth client in "
                    "~/.config/eve-bridge/google-oauth-client.json. login wispr: browser sign-in to Wispr "
                    "Flow's meetings. GitHub and Maps read "
                    "EVE_GITHUB_MCP_TOKEN and EVE_GOOGLE_MAPS_KEY from the env file. status: each app's "
                    "sign-in, path (mcp or rest) and tool count. See docs/apps.md.")
    apps_sub = p.add_subparsers(dest="apps_cmd")
    p_apps_login = apps_sub.add_parser("login", help="One-time browser sign-in for Google or Wispr Flow")
    p_apps_login.add_argument("service", choices=("google", "wispr"))
    apps_sub.add_parser("status", help="Which apps are signed in and answering")

    def run(args: argparse.Namespace) -> int:
        if args.apps_cmd is None:
            p.print_help()
            return 1
        return _run_apps(args)

    p.set_defaults(run=run)


def add_link(sub: Any) -> None:
    p = sub.add_parser(
        "link",
        help="Eve Link: the pairing link for a phone, without Telegram",
        description="pair: print the link that pairs Eve Link with this Mac (eve's current address, read from "
                    "the rendezvous, plus the link token in the fragment). Open it on the iPhone. The link holds "
                    "the token: anyone with it can use eve, so send it only to your own phone.")
    link_sub = p.add_subparsers(dest="link_cmd")
    link_sub.add_parser("pair", help="Print the pairing link (and a QR code when qrencode is installed)")

    def run(args: argparse.Namespace) -> int:
        if args.link_cmd is None:
            p.print_help()
            return 1
        return _run_link(args)

    p.set_defaults(run=run)


def add_notify(sub: Any) -> None:
    p = sub.add_parser(
        "notify",
        help="Notifications on the phone through ntfy: the topic to subscribe to, or one test notification",
        description="topic: the ntfy topic (derived from Eve Link's link token) and how to subscribe on the "
                    "iPhone. test: post one notification on it. See docs/notifications.md.")
    notify_sub = p.add_subparsers(dest="notify_cmd")
    notify_sub.add_parser("topic", help="Print the ntfy topic and how to subscribe")
    notify_sub.add_parser("test", help="Post one test notification")

    def run(args: argparse.Namespace) -> int:
        if args.notify_cmd is None:
            p.print_help()
            return 1
        return _run_notify(args)

    p.set_defaults(run=run)


def add_places(sub: Any) -> None:
    p = sub.add_parser(
        "places",
        help="The places history: a day's digest, the week, habits, or forget it all",
        description="day [YYYY-MM-DD]: that day's places and times (today by default). week [YYYY-MM-DD]: the week "
                    "holding it. habits: the usual places, days and times. summary: what is kept. forget: wipe the "
                    "history, the places, the things and the latest fix, after a yes. See docs/places.md.")
    p.add_argument("places_cmd", choices=("day", "week", "habits", "summary", "forget"))
    p.add_argument("day", nargs="?", default="")
    p.add_argument("--yes", action="store_true", help="forget without asking")
    p.set_defaults(run=_run_places)


def add_refresh(sub: Any) -> None:
    p = sub.add_parser(
        "refresh",
        help="The weekly refresh reminder: when Eve Link's signing and the Google sign-in lapse",
        description="status: print both dates and the steps. remind: post them on the phone and the Mac. "
                    "schedule / unschedule: run remind every Friday at 09:00. See docs/refresh.md.")
    refresh_sub = p.add_subparsers(dest="refresh_cmd")
    for name, text in (("status", "Print when each lapses and what to run"),
                       ("remind", "Post the reminder on the phone (ntfy) and the Mac"),
                       ("schedule", "Run remind every Friday at 09:00 (a LaunchAgent)"),
                       ("unschedule", "Stop the weekly reminder")):
        refresh_sub.add_parser(name, help=text)

    def run(args: argparse.Namespace) -> int:
        if args.refresh_cmd is None:
            p.print_help()
            return 1
        return _run_refresh(args)

    p.set_defaults(run=run)


def add_telegram_check(sub: Any) -> None:
    p = sub.add_parser(
        "telegram-check",
        help="Text door: check EVE_TELEGRAM_TOKEN and print the numeric id of whoever messaged the bot",
        description="Run with the daemon's text door off (one poller per bot). Prints ids and first names "
                    "only, never message text. See docs/stackchan/telegram.md.")
    p.set_defaults(run=_run_telegram_check)


def _run_apps(args: argparse.Namespace) -> int:
    """``apps login google|wispr`` and ``apps status`` (apps_mcp.py). Prints no token, ever."""
    import webbrowser

    from ..services import apps_mcp

    cfg = apps_mcp.configured()
    if args.apps_cmd == "login" and args.service == "wispr":
        try:
            apps_mcp.wispr_login(cfg, webbrowser.open)
        except Exception as e:  # noqa: BLE001 — the reason, for the owner at the terminal
            print(f"Sign-in failed: {e}")
            return 1
        print("Signed in to Wispr Flow. Restart the daemon so eve loads it "
              "(launchctl kickstart -k gui/$(id -u)/com.github.eve-bridge.daemon).")
        return 0
    if args.apps_cmd == "login":
        try:
            print("Signed in to Google. Scopes:", apps_mcp.google_login(cfg, webbrowser.open))
        except Exception as e:  # noqa: BLE001 — the reason, for the owner at the terminal
            print(f"Sign-in failed: {e}")
            return 1
        # eve reads the token file on every call, so a sign-in again is used at once (seen 2026-10-26); only a first
        # sign-in needs a restart, since the Google apps come up at start when a sign-in is there
        print("If eve already used Google, it uses this now. On a first sign-in, restart the daemon "
              "(launchctl kickstart -k gui/$(id -u)/com.github.eve-bridge.daemon).")
        return 0
    bridge = apps_mcp.AppsBridge(cfg)
    signed = set(bridge.available())
    bridge.start()
    counts: dict[str, int] = {}
    for t in bridge.tools():
        app = apps_mcp.split_name(t["name"])[0]
        counts[app] = counts.get(app, 0) + 1
    print(f"EVE_APPS={'on' if cfg.enabled else 'off'}")
    for app, server in apps_mcp.SERVERS.items():
        if app in bridge.paths:
            state = f"up via {bridge.paths[app]}, {counts.get(app, 0)} tools, {bridge.policy.get(app)}"
        elif app in signed:
            state = "signed in, but not answering (see the log above)"
        else:
            state = "not signed in"
        print(f"  {server.label:16} {state}")
    return 0


def _run_link(args: argparse.Namespace) -> int:
    """``link pair``: Eve Link's pairing link without Telegram's /stick (Telegram is app-only since 2026-10-08)."""
    from ..core import notify
    from ..link import stick_link

    token = stick_link.LinkToken(notify.token_path()).ensure()
    base = stick_link.rendezvous_base() or stick_link.RENDEZVOUS_URL
    address = stick_link.latest_address(token, base)
    if not address:
        print("eve's address isn't posted yet. Is the daemon running with the Mini App's tunnel up? "
              "(It posts within a minute of starting.)")
        return 1
    link = stick_link.pair_url(address, token)
    print("Open this on your iPhone (AirDrop it to yourself, or scan the QR code), then tap Open in Eve Link:")
    print(link)
    qr = shutil.which("qrencode")
    if qr:
        subprocess.run([qr, "-t", "ansiutf8", link], check=False)
    else:
        print("(For a QR code here: brew install qrencode)")
    print("The link holds the token: send it only to your own phone.")
    return 0


def _run_notify(args: argparse.Namespace) -> int:
    """``notify topic`` and ``notify test`` (notify.py). Prints the topic, never the link token."""
    from ..core import notify

    cfg = notify.configured()
    token = notify.read_token()
    if not token:
        print("Eve Link is not paired yet, so there is no topic. Pair the app first (docs/action-button.md).")
        return 1
    if args.notify_cmd == "topic":
        for line in notify.setup_lines(token, cfg.base):
            print(line)
        if not cfg.enabled:
            print("Notifications are off (EVE_NOTIFY=0).")
        return 0
    if notify.post_once(token, notify.TEST_LINE, cfg.base):
        print("Posted a test notification. If the phone is subscribed, it shows now.")
        return 0
    print("Could not post the test notification (see the log line above).")
    return 1


def _run_places(args: argparse.Namespace) -> int:
    """``eve-bridge places``: the places history in the terminal (places.py)."""
    from ..apps import places

    if not places.enabled():
        print(places.OFF_REASON)
        return 1
    store = places.Places()
    if args.places_cmd == "forget":
        summary = store.summary()
        if not args.yes:
            answer = input(f"Forget {summary['places']} places, {summary['visits']} visits and {summary['things']} "
                           "things, and the phone's latest location? [y/N] ")
            if answer.strip().lower() not in ("y", "yes"):
                print("Nothing forgotten.")
                return 0
        print(json.dumps(store.forget()))
        return 0
    if args.places_cmd == "summary":
        print(json.dumps(store.summary(), indent=2))
        return 0
    what = {"day": "day", "week": "week", "habits": "habits"}[args.places_cmd]
    out = places.call(places.RECALL, {"what": what, "start_date": args.day, "end_date": ""}, store)
    print(out.get("text") or json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out.get("ok") else 1


def _run_refresh(args: argparse.Namespace) -> int:
    """``refresh status|remind|schedule|unschedule`` (refresh.py)."""
    from ..core import refresh
    from ..services import apps_mcp

    if args.refresh_cmd == "schedule":
        return refresh.schedule()
    if args.refresh_cmd == "unschedule":
        return refresh.unschedule()
    text = refresh.current(apps_mcp.configured().google_token_path)
    print(text)
    if args.refresh_cmd == "remind" and not refresh.remind(text):
        print("Shown on the Mac; the phone notification did not go out (notifications off or not paired).")
    return 0


def _run_telegram_check(args: argparse.Namespace) -> int:
    from ..chat.telegram import diagnose as telegram_diagnose
    return telegram_diagnose()
