"""The robot: its body, its eyes, what it keeps, and the checks that need a board."""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
import time
from typing import Any, Optional

from .ask import ask

# Species table order, mirroring firmware src/eve.cpp SPECIES_TABLE. The
# saved index is positional, so this list must move with that one.
SPECIES = [
    "capybara", "duck", "goose", "blob", "cat", "dragon", "octopus", "owl",
    "penguin", "turtle", "snail", "ghost", "axolotl", "cactus", "robot",
    "rabbit", "mushroom", "chonk",
]


def add_celebrate(sub: Any) -> None:
    p = sub.add_parser(
        "celebrate",
        help="Make the pet celebrate — useful to signal a green CI run or a finished job",
    )
    p.add_argument("--secs", type=float, default=5.0,
                   help="How long to celebrate (default 5)")
    p.add_argument("--socket", default=None, help="IPC path or host:port override")
    p.set_defaults(run=_run_celebrate)


def add_species(sub: Any) -> None:
    p = sub.add_parser(
        "species",
        help="Set the pet's character (replaces the retired on-device menu)",
    )
    p.add_argument(
        "name",
        help="Species name (e.g. capybara, bongo, cat) or index; 'gif' selects "
             "an installed GIF character pack",
    )
    p.add_argument("--socket", default=None, help="IPC path or host:port override")
    p.set_defaults(run=lambda args: _run_species(args.name, args.socket))


def add_notes_widget(sub: Any) -> None:
    p = sub.add_parser(
        "notes-widget",
        help="macOS: show the robot's idle-explorer notes in a desktop widget (foreground)",
    )
    p.add_argument("--once", action="store_true",
                   help="Build the window, print what it rendered, and exit (smoke test)")
    p.set_defaults(run=_run_notes_widget)


def add_diag(sub: Any) -> None:
    p = sub.add_parser(
        "diag",
        help="Ask the board why it last reset and what it was doing (crash/hang report)",
    )
    p.add_argument("--socket", default=None, help="IPC path or host:port override")
    p.add_argument("--watch", action="store_true",
                   help="Poll every 2s — leave running to catch the next freeze")
    p.set_defaults(run=lambda args: _run_diag(args.socket, args.watch))


def add_hud(sub: Any) -> None:
    p = sub.add_parser(
        "hud",
        help="Print a one-line stick status summary (stdout; designed for Claude Code's statusLine)",
    )
    p.add_argument("--ascii", action="store_true", help="ASCII-only output (no emoji)")
    p.add_argument("--socket", default=None, help="IPC path or host:port override")
    p.set_defaults(run=_run_hud)


def add_unpair(sub: Any) -> None:
    p = sub.add_parser(
        "unpair",
        help="Clear the stick's stored BLE bond (you must also Forget on the macOS side afterwards)",
    )
    p.set_defaults(run=lambda args: _run_unpair())


def add_vision_test(sub: Any) -> None:
    p = sub.add_parser(
        "vision-test",
        help="Run the host face detector on an image file and print the face cmd it would send",
    )
    p.add_argument("image", help="Path to a JPEG/PNG (anything macOS ImageIO decodes)")
    p.set_defaults(run=_run_vision_test)


def add_scene_test(sub: Any) -> None:
    p = sub.add_parser(
        "scene-test",
        help="Describe one image with the model eve's voice sees through (one real API call)",
    )
    p.add_argument("image", help="Path to a JPEG or PNG")
    p.add_argument("--find", default=None, help="Also look for this thing in the image")
    p.set_defaults(run=_run_scene_test)


def add_move(sub: Any) -> None:
    p = sub.add_parser(
        "move",
        help="Move the head: a named rhythm or gesture the board runs by itself",
    )
    p.add_argument("preset", nargs="?", default="dance",
                   help="sway, dance, nod, shake, bounce, wiggle, fig8, doubletake, "
                        "shrug, tilt, perk, droop, lean_peek, home")
    p.add_argument("--speed", type=float, default=1.0,
                   help="0.5-2.0; above 1 is a quicker beat, and the board narrows the swing to match")
    p.add_argument("--stop", action="store_true", help="stop whatever is running, where it is")
    p.add_argument("--keys", default=None,
                   help="a raw keyframe list instead of a preset, e.g. "
                        "'[[0,127,35,400],[900,127,45,400]]' (127 leaves an axis alone)")
    p.add_argument("--yaw-amp", type=int, default=None)
    p.add_argument("--pitch-amp", type=int, default=None)
    p.add_argument("--period-ms", type=int, default=None)
    p.add_argument("--cycles", type=int, default=None)
    p.add_argument("--socket", default=None, help="IPC path or host:port override")
    p.set_defaults(run=_run_move)


def add_head_cal(sub: Any) -> None:
    p = sub.add_parser(
        "head-cal",
        help="Open the head calibration page: tap an extreme, confirm the axis or flip it (saved on the robot)",
    )
    p.add_argument("--port", type=int, default=8766)
    p.add_argument("--no-open", action="store_true", help="do not open a browser")
    p.add_argument("--socket", default=None, help="IPC path or host:port override")
    p.set_defaults(run=_run_head_cal)


def add_identity(sub: Any) -> None:
    p = sub.add_parser(
        "identity",
        help="Owner face prints: show what the robot knows, or forget it (enrol by holding Option)",
    )
    p.add_argument("action", choices=("status", "reset"), nargs="?", default="status")
    p.add_argument("--socket", default=None, help="IPC path or host:port override")
    p.set_defaults(run=_run_identity)


def add_explore(sub: Any) -> None:
    p = sub.add_parser(
        "explore",
        help="Send the robot off to look around the room now (or call it back / ask what it is doing)",
    )
    p.add_argument("action", choices=("start", "stop", "status"), nargs="?", default="start",
                   help="start (default): explore now, ignoring the idle timer; "
                        "stop: come back; status: what the explorer is doing")
    p.add_argument("--socket", default=None, help="IPC path or host:port override")
    p.set_defaults(run=lambda args: _run_explore(args.action, args.socket))


def add_notes(sub: Any) -> None:
    p = sub.add_parser(
        "notes",
        help="Print the idle explorer's recent notes (what the robot saw while Claude was quiet)",
    )
    p.add_argument("-n", "--last", type=int, default=20,
                   help="Show the last N notes (default 20; 0 = all)")
    p.set_defaults(run=_run_diary_notes)


def add_photos(sub: Any) -> None:
    p = sub.add_parser(
        "photos",
        help="The pictures eve kept of views it found cool: list them, or open the newest",
    )
    p.add_argument("action", choices=("list", "open"), nargs="?", default="list")
    p.add_argument("-n", "--last", type=int, default=10,
                   help="How many to list, newest first (default 10; 0 = all)")
    p.set_defaults(run=lambda args: _run_photos(args.action, args.last))


def add_notes_test(sub: Any) -> None:
    p = sub.add_parser(
        "notes-test",
        help="Send one image to the notes model and print the sentence (one real API call)",
    )
    p.add_argument("image", help="Path to a JPEG or PNG")
    p.set_defaults(run=_run_notes_test)


def add_push_character(sub: Any) -> None:
    p = sub.add_parser(
        "push-character",
        help="Upload a GIF character pack folder to the stick (manifest.json + *.gif)",
    )
    p.add_argument("path", help="Path to the character folder")
    p.set_defaults(run=lambda args: _run_push_character(args.path))


def _run_celebrate(args: argparse.Namespace) -> int:
    resp = ask({"evt": "celebrate", "secs": args.secs}, args.socket)
    if resp is None:
        return 2
    if not resp.get("connected"):
        print("board not connected — nothing to celebrate on", file=sys.stderr)
        return 2
    print(f"pet celebrating for {args.secs:.0f}s")
    return 0


def _run_notes_widget(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from ..robot.notes_widget import run as widget_run
    return widget_run(once=args.once)


def _run_hud(args: argparse.Namespace) -> int:
    from ..coding.hud import run as hud_run
    return hud_run(ascii_only=args.ascii, socket_path=args.socket)


def _run_vision_test(args: argparse.Namespace) -> int:
    from ..robot.vision import run_vision_test
    return run_vision_test(args.image)


def _run_scene_test(args: argparse.Namespace) -> int:
    from ..robot.scene import run_scene_test
    return run_scene_test(args.image, find=args.find)


def _run_head_cal(args: argparse.Namespace) -> int:
    from ..robot import head_cal
    return head_cal.serve(args.port, args.socket, open_browser=not args.no_open)


def _run_identity(args: argparse.Namespace) -> int:
    from ..robot.identity import run_identity
    return run_identity(args.action, args.socket)


def _run_diary_notes(args: argparse.Namespace) -> int:
    from ..robot.explore import run_notes_cli
    return run_notes_cli(args.last)


def _run_notes_test(args: argparse.Namespace) -> int:
    from ..robot.explore import run_notes_test
    return run_notes_test(args.image)


def _run_push_character(path: str) -> int:
    from ..hooks._client import post

    # Pushing a full 1.8 MB pack at BLE speeds can take 1-2 minutes with the
    # per-chunk ack requirement. Give the IPC call plenty of headroom.
    resp = post({"evt": "push_character", "path": path}, timeout=600.0)
    if resp is None:
        print(
            "eve-bridge: daemon not reachable. Start it first.",
            file=sys.stderr,
        )
        return 2
    if not resp.get("ok"):
        print(f"push failed: {resp.get('error', 'unknown')}", file=sys.stderr)
        return 2

    name = resp.get("name", "?")
    files = resp.get("files", 0)
    size = resp.get("total_bytes", 0)
    print(f"pushed '{name}': {files} files, {size:,} bytes")
    print("the stick has switched to the new character.")
    return 0


def _render_diag(d: dict | None, connected: bool) -> None:
    """Print a board diag report. Abnormal resets get the loud treatment —
    that line is the answer to 'why did it freeze'."""
    print(f"board connected: {connected}")
    if not d:
        print("no diag report yet — the board sends one at boot; if it just\n"
              "reconnected, run this again in a couple of seconds.")
        return
    reset = d.get("reset", "?")
    abnormal = reset in ("PANIC", "TASK-WATCHDOG", "INT-WATCHDOG", "BROWNOUT",
                         "other-watchdog")
    mark = "  <-- ABNORMAL" if abnormal else ""
    print(f"boot #{d.get('boot')}   last reset: {reset}{mark}")
    print(f"uptime {d.get('up')}s   heap {d.get('heap')} (min {d.get('minheap')})"
          f"   psram {d.get('psram')}")
    if d.get("diedIn"):
        # The single most useful line on a hang: the call that never returned.
        print(f"\nDIED IN: {d['diedIn']}   (entered {d.get('diedAtMs')}ms, "
              f"{d.get('loops')} loops)")
    last = d.get("last") or []
    if not last:
        print("no surviving event ring (clean power-on, or first boot on this build)")
        return
    print("\nwhat it was doing before that reset (oldest first):")
    for ev in last:
        ms, _, text = str(ev).partition(":")
        try:
            stamp = f"{int(ms) / 1000:8.2f}s"
        except ValueError:
            stamp = ms
        print(f"  {stamp}  {text}")


def _run_diag(socket_path: str | None, watch: bool) -> int:
    from ..hooks._client import post

    def ask() -> dict | None:
        return post({"evt": "diag"}, socket_path=socket_path, timeout=3.0)

    resp = ask()
    if resp is None:
        print("eve-bridge: daemon not reachable "
              "(start it, or check `launchctl list | grep eve`).",
              file=sys.stderr)
        return 2
    if not watch:
        _render_diag(resp.get("diag"), bool(resp.get("connected")))
        return 0

    # Watch mode: the point is to be running WHEN it freezes, so the
    # post-reset report is caught the moment the board comes back.
    print("watching for board resets — Ctrl-C to stop\n")
    seen: tuple | None = None
    try:
        while True:
            resp = ask()
            d = (resp or {}).get("diag")
            key = ((d or {}).get("boot"), (d or {}).get("reset"))
            if d and key != seen:
                seen = key
                print(f"--- {time.strftime('%H:%M:%S')}")
                _render_diag(d, bool((resp or {}).get("connected")))
                print()
            time.sleep(2.0)
    except KeyboardInterrupt:
        return 0


def _run_photos(action: str, last: int) -> int:
    """``eve-bridge photos [list|open]``: the shelf, straight off disk."""
    from ..robot.explore import configured as explore_configured
    from ..robot.photos import format_usage, iter_recent

    notes_dir = explore_configured().notes_dir
    recent = list(iter_recent(notes_dir, last if action == "list" else 1))
    if not recent:
        print(f"no photos yet in {notes_dir / 'photos'}")
        return 0
    if action == "open":
        newest = recent[0]
        if sys.platform != "darwin":
            print(newest)
            return 0
        subprocess.run(["open", str(newest)], check=False)
        print(f"opened {newest}")
        return 0
    for path in recent:
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        print(f"{path.parent.name} {path.stem.split('-')[0]}  {size / 1024:6.0f} KB  {path}")
    print(f"({format_usage(notes_dir)})")
    return 0


def _run_move(args: Any) -> int:
    """``eve-bridge move [preset]``: the bench path, needing no conversation.

    There was no way to move the head without talking to the robot, which made
    every motion change cost a wake word and a model round trip to look at.
    """
    from ..robot import motion as motion_mod

    req: dict[str, Any] = {"evt": "move"}
    if args.stop:
        req["kind"] = "stop"
    elif args.keys:
        try:
            req["kind"], req["keys"] = "keys", json.loads(args.keys)
        except ValueError as e:
            print(f"eve-bridge: --keys is not JSON ({e})", file=sys.stderr)
            return 2
    elif args.preset in motion_mod.KEYS:
        req["kind"], req["preset"] = "keys", args.preset
    else:
        req["kind"], req["preset"], req["speed"] = "osc", args.preset, args.speed
        for flag in ("yaw_amp", "pitch_amp", "period_ms", "cycles"):
            value = getattr(args, flag, None)
            if value is not None:
                req[flag] = value

    resp = ask(req, args.socket, timeout=10.0)
    if resp is None:
        return 2
    if not resp.get("ok"):
        print(f"eve-bridge: {resp.get('error') or 'the board refused it'}", file=sys.stderr)
        return 1
    if req["kind"] == "stop":
        print("stopped")
        return 0
    asked = resp.get("asked") or {}
    print(f"asked for {motion_mod.describe(resp.get('sent') or {})}")
    print("the board admits it against its own limits, so the delivered swing may be smaller")
    if asked.get("ms"):
        print(f"about {asked['ms'] / 1000:.1f}s of motion")
    return 0


def _run_explore(action: str, socket_path: Optional[str]) -> int:
    """``eve-bridge explore [start|stop|status]``: talk to the daemon."""
    resp = ask({"evt": "explore", "action": action}, socket_path)
    if resp is None:
        return 2
    st = resp.get("explore") or {}
    if not resp.get("ok"):
        print(f"explore: {resp.get('error') or 'refused'}", file=sys.stderr)
        return 1
    state = st.get("state", "?")
    how = "manual" if st.get("manual") else "idle"
    if action == "start":
        print(f"eve is off exploring ({state}, {how}; explore stop brings it back)")
    elif action == "stop":
        print("eve is back" if state == "off" else f"explore: {state}")
    else:
        if state == "off":
            print("eve is not exploring" + ("" if resp.get("connected") else " (board not connected)"))
        else:
            wp = st.get("waypoint")
            where = f" at yaw={wp[0]:+d} pitch={wp[1]}" if wp else ""
            print(f"eve is {state} ({how}: {st.get('reason')}){where}; "
                  f"{st.get('cycles', 0)} cycle(s), {st.get('notes', 0)} note(s) this run")
    return 0


def _run_species(name: str, socket_path: str | None) -> int:
    """Set the pet's character over the serial link.

    The on-device menu that used to do this is gone: customization belongs on
    the host, where it is scriptable and does not suspend the pet's gestures.
    """
    from ..hooks._client import post

    key = name.strip().lower()
    if key in ("gif", "character", "pack"):
        idx = 0xFF          # firmware sentinel: use the installed GIF pack
    elif key.isdigit():
        idx = int(key)
        if idx >= len(SPECIES):
            print(f"index {idx} out of range (0..{len(SPECIES) - 1})", file=sys.stderr)
            return 2
    elif key in SPECIES:
        idx = SPECIES.index(key)
    else:
        print(f"unknown species {name!r}\n\navailable: {', '.join(SPECIES)}\n"
              "or 'gif' for an installed character pack", file=sys.stderr)
        return 2

    resp = post({"evt": "species", "idx": idx}, socket_path=socket_path, timeout=3.0)
    if resp is None:
        print("eve-bridge: daemon not reachable "
              "(check `launchctl list | grep eve`).", file=sys.stderr)
        return 2
    if not resp.get("connected"):
        print("board not connected — the change will not apply until it is.",
              file=sys.stderr)
        return 2
    shown = "GIF pack" if idx == 0xFF else f"{SPECIES[idx]} (index {idx})"
    print(f"species set to {shown}")
    return 0


def _run_unpair() -> int:
    """Tell the running daemon to send cmd:unpair to the stick."""
    from ..hooks._client import post

    resp = post({"evt": "unpair"}, timeout=2.0)
    if resp is None:
        print(
            "eve-bridge: daemon not reachable. Start it with "
            "`eve-bridge daemon` (or via the launchd agent).",
            file=sys.stderr,
        )
        return 2
    if not resp.get("ok"):
        err = resp.get("error", "unknown")
        print(f"eve-bridge: unpair failed ({err})", file=sys.stderr)
        return 2

    print("sent cmd:unpair to the stick; its stored bond is cleared.")
    print("")
    print("Next: open macOS System Settings > Bluetooth > Claude-5C66 > info")
    print("'Forget This Device' to purge the cached LTK. Then the next reconnect")
    print("will prompt for a fresh 6-digit passkey (displayed on the stick).")
    print("")
    print("Watch `tail -f ~/Library/Logs/eve-bridge.log` for the moment of truth:")
    print("  \"stick link: ENCRYPTED (was None)\"")
    return 0
