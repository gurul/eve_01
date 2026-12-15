"""Installing, updating and signing in: the hooks, the login service, the browsers eve drives and Codex's home."""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import time
from typing import Any

CONFIG_DIR_HELP = (
    "Claude Code config home to operate on (default: $CLAUDE_CONFIG_DIR, else ~/.claude). "
    "Wrappers such as era-code run sessions against a private home — hooks installed into "
    "the wrong one never fire and never warn."
)


def add_codex_home(sub: Any) -> None:
    p = sub.add_parser("codex-home", help="Prepare Eve's separate Codex API-key home without changing your own sign-in")
    p.set_defaults(run=_run_codex_home)


def add_install(sub: Any) -> None:
    p = sub.add_parser(
        "install", help="Register hooks in Claude Code's settings.json")
    p.add_argument("--config-dir", default=None, help=CONFIG_DIR_HELP)
    p.add_argument(
        "--service", action="store_true",
        help="Install a user-level service so the daemon auto-starts on login "
             "(macOS: launchd agent; Linux: systemd user unit) instead of registering hooks",
    )
    p.add_argument(
        "--serial-port",
        default=os.environ.get("EVE_SERIAL_PORT") or None,
        help="With --service: bake this USB serial port (glob ok, e.g. '/dev/cu.usbmodem*') "
             "into the service so the daemon uses serial instead of BLE.",
    )
    p.add_argument(
        "--hooks-dir", default=None, metavar="DIR",
        help="Register the Rust hook binaries in DIR (rust/target/release, built with "
             "`cargo build --release -p eve-hooks`) instead of this Python; they start about 9x faster",
    )
    p.add_argument(
        "--notes-widget", action="store_true",
        help="macOS: also install a second launchd agent that shows the robot's idle-explorer "
             "notes as a desktop widget at login (com.github.eve-bridge.notes-widget)",
    )
    p.set_defaults(run=_run_install)


def add_uninstall(sub: Any) -> None:
    p = sub.add_parser(
        "uninstall", help="Remove eve-bridge hooks from Claude Code's settings.json")
    p.add_argument("--config-dir", default=None, help=CONFIG_DIR_HELP)
    p.add_argument(
        "--service", action="store_true",
        help="Remove the user-level service (launchd agent / systemd unit) instead of removing hooks",
    )
    p.add_argument(
        "--notes-widget", action="store_true",
        help="macOS: remove the notes-widget launchd agent",
    )
    p.set_defaults(run=_run_uninstall)


def add_status(sub: Any) -> None:
    p = sub.add_parser("status", help="Show install status")
    p.add_argument("--config-dir", default=None, help=CONFIG_DIR_HELP)
    p.set_defaults(run=_run_status)


def add_chrome_profile(sub: Any) -> None:
    p = sub.add_parser(
        "chrome-profile",
        help="Sign in to eve's own Chrome (EVE_BROWSER_OWN): opens it with nothing connected, waits "
             "for you to quit it, then checks the sign-in. "
             "See docs/stackchan/routing.md",
    )
    p.add_argument("url", nargs="?", default="https://accounts.google.com/",
                   help="the page to open in it (default: Google sign-in)")
    p.set_defaults(run=lambda args: _run_chrome_profile(args.url))


def add_steel_profile(sub: Any) -> None:
    p = sub.add_parser(
        "steel-profile",
        help="Sign in to sites in eve's Steel browser (EVE_BROWSER_STEEL): opens a Steel session in a window "
             "on eve's Steel profile, waits for Enter, then closes it. See docs/steel.md",
    )
    p.add_argument("url", nargs="?", default="https://accounts.google.com/",
                   help="the page to open in it (default: Google sign-in)")
    p.set_defaults(run=lambda args: _run_steel_profile(args.url))


def add_audit(sub: Any) -> None:
    p = sub.add_parser(
        "audit",
        help="Show the PreToolUse decision audit log (tail + filter + follow)",
    )
    p.add_argument("-n", "--last", type=int, default=20, help="Show the last N entries (default 20; 0 = all)")
    p.add_argument("-f", "--follow", action="store_true", help="Stream new entries as they're written")
    p.add_argument("--decision", choices=["allow", "deny"], help="Filter by final decision")
    p.add_argument("--source", choices=["auto_allow", "stick", "timeout", "defer", "ble_disconnected"],
                   help="Filter by decision source")
    p.add_argument("--tool", help="Filter by tool name (Bash, Edit, ...)")
    p.add_argument("--ascii", action="store_true", help="ASCII-only output (no colour)")
    p.add_argument("--path", action="store_true", help="Print the audit log path and exit")
    p.set_defaults(run=_run_audit)


def _run_codex_home(args: argparse.Namespace) -> int:
    from ..computer.codex_auth import SetupError, setup
    from ..computer.codex_computer import executable
    try:
        home = setup(binary=executable())
    except (SetupError, OSError, ValueError) as exc:
        # Never echo config/subprocess exceptions: they may contain secrets.
        print(str(exc) if isinstance(exc, SetupError) else "Could not prepare Eve's Codex home.", file=sys.stderr)
        return 1
    print(f"Eve Codex API home ready: {home}")
    print("Your personal Codex sign-in is unchanged. Enable with EVE_CODEX_AUTH=api.")
    return 0


def _run_install(args: argparse.Namespace) -> int:
    # --notes-widget is additive: on its own it installs only the widget
    # unit; combined with --service it installs both. Without it the
    # install path is exactly what it was.
    if args.notes_widget:
        from ..core.service import install_notes_widget
        rc = install_notes_widget()
        if rc or not args.service:
            return rc
    if args.service:
        from ..core.service import install_service
        return install_service(
            serial_port=args.serial_port,
        )
    from ..core.installer import install_hooks
    return install_hooks(config_dir=args.config_dir,
                         hooks_dir=args.hooks_dir)


def _run_uninstall(args: argparse.Namespace) -> int:
    if args.notes_widget:
        from ..core.service import uninstall_notes_widget
        rc = uninstall_notes_widget()
        if rc or not args.service:
            return rc
    if args.service:
        from ..core.service import uninstall_service
        return uninstall_service()
    from ..core.installer import uninstall_hooks
    return uninstall_hooks(config_dir=args.config_dir)


def _run_status(args: argparse.Namespace) -> int:
    from ..core.installer import show_status
    return show_status(config_dir=args.config_dir)


def _run_audit(args: argparse.Namespace) -> int:
    from ..core.audit import default_path, render
    if args.path:
        print(default_path())
        return 0
    return render(
        last=args.last,
        decision=args.decision,
        source=args.source,
        tool=args.tool,
        ascii_only=args.ascii,
        follow=args.follow,
    )


def _run_chrome_profile(url: str) -> int:
    """Sign in to eve's own Chrome (browser_lane.py, EVE'S OWN CHROME). It opens with no debugging port,
    because Google's sign-in may refuse a Chrome another program can drive. When the owner quits it, it starts
    again with the port and this says which Google accounts eve now sees."""
    from ..computer import browser_lane

    cfg = browser_lane.configured()
    if not browser_lane.quit_own_chrome(cfg.own_dir):
        print("eve-bridge: eve's own Chrome did not quit; quit it (⌘Q in that Chrome) and run this again",
              file=sys.stderr)
        return 2
    subprocess.run(browser_lane.sign_in_command(cfg.own_dir, url), capture_output=True, text=True, timeout=15)
    print(f"eve's own Chrome is open for signing in ({cfg.own_dir}), with nothing connected to it.")
    print("Sign in to each site eve may use, then quit that Chrome (⌘Q). This waits; Ctrl-C to stop waiting.")
    try:
        time.sleep(3)
        while browser_lane.own_chrome_running(cfg.own_dir):
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopped waiting. Quit eve's Chrome when you're done; the next web task starts it again.")
        return 0
    try:
        signed_in = asyncio.run(_own_chrome_signed_in(cfg))
    except browser_lane.AttachError as e:
        print(f"eve-bridge: {e}", file=sys.stderr)
        return 2
    print("Google in eve's Chrome: " + ("signed in (Gmail opened the inbox)" if signed_in
                                           else "NOT signed in (Gmail went to a sign-in page)"))
    if not cfg.own:
        print("Not in use yet: set EVE_BROWSER_OWN=1 in ~/.config/eve-bridge/env and restart the daemon.")
    return 0 if signed_in else 1


async def _own_chrome_signed_in(cfg: Any) -> bool:
    """Start eve's own Chrome with its port, open Gmail in eve's tab, and say whether it stayed signed in.
    Google's account list (ListAccounts) answers 400 to a request from outside a page, and Chrome 154's
    cookies may not work when copied out, so a real page load is the check. Leaves that Chrome running."""
    import dataclasses

    from ..computer import browser_lane

    lane = browser_lane.BrowserLane(dataclasses.replace(cfg, own=True, attach=True))
    try:
        await lane.connect()
        await lane.open_url("https://mail.google.com/")
        return not (await lane.page_text(limit=200))["signed_out"]
    finally:
        await lane.close()


def _run_steel_profile(url: str) -> int:
    """Open eve's Steel browser in a window, on the page given, for the owner to sign in. Sign-ins are kept in
    eve's Steel profile (steel_local.DEFAULT_PROFILE); Enter closes the window and saves them."""
    from ..computer import steel_local

    cfg = steel_local.configured()
    try:
        endpoint = steel_local.start_session(cfg, visible=True)
    except steel_local.SteelError as e:
        print(f"eve-bridge: {e}", file=sys.stderr)
        return 2
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        steel_local.release(cfg)
        print("eve-bridge: Playwright is not installed (pip install -e '.[browser]')", file=sys.stderr)
        return 2
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(endpoint, timeout=30000)
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(url if "://" in url else "https://" + url, wait_until="domcontentloaded", timeout=30000)
            print(f"eve's Steel browser is open for signing in (profile {cfg.profile}).")
            try:
                input("Sign in to each site eve may use, then press Enter here to save and close it. ")
            except (EOFError, KeyboardInterrupt):
                print()
    finally:
        steel_local.release(cfg)
    print("Saved. Web tasks use this profile when EVE_BROWSER_STEEL=1.")
    return 0
