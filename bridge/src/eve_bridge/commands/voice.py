"""The desk's ears and voice: the wake word, the microphone, the sound switch, notes on the room."""

from __future__ import annotations

import argparse
import sys
from typing import Any, Optional

from .ask import ask


def add_kokoro_setup(sub: Any) -> None:
    p = sub.add_parser("kokoro-setup", help="Download eve's local English voice (Kokoro-82M) into ~/.config/eve-bridge/kokoro")
    p.set_defaults(run=_run_kokoro_setup)


def add_key_check(sub: Any) -> None:
    p = sub.add_parser(
        "key-check",
        help="Diagnose swipe-to-key (Accessibility grant, signing, pyobjc)",
    )
    p.set_defaults(run=_run_key_check)


def add_ears_check(sub: Any) -> None:
    p = sub.add_parser(
        "ears-check",
        help="Diagnose the \"hey eve\" wake word (mic, model, then listen for the phrase)",
    )
    p.add_argument("--seconds", type=float, default=8.0, help="How long to listen (default 8)")
    p.set_defaults(run=_run_ears_check)


def add_intent_test(sub: Any) -> None:
    p = sub.add_parser(
        "intent-test",
        help="Check the goodbye / mute classifier on phrases (one real API call each)",
    )
    p.add_argument("--expect", nargs=2, action="append", required=True, metavar=("LABEL", "TEXT"),
                   help="leave | mute | unmute | look | stay, then a phrase; repeat for more")
    p.set_defaults(run=_run_intent_test)


def add_take_notes(sub: Any) -> None:
    # "notes" is already the diary's own listing (what eve SAW). This records
    # the room, so it takes the name the owner says out loud.
    p = sub.add_parser(
        "take-notes",
        help="Take notes on the room: eve transcribes what is said until you stop it",
    )
    p.add_argument("action", choices=("start", "stop", "status", "list"), nargs="?",
                   default="status")
    p.add_argument("--socket", default=None, help="IPC path or host:port override")
    p.set_defaults(run=_run_notes)


def add_sound(sub: Any) -> None:
    p = sub.add_parser(
        "sound",
        help="Mute or unmute eve (the head and lights keep moving), or show which it is",
    )
    p.add_argument("action", choices=("on", "off", "status"), nargs="?", default="status")
    p.add_argument("--socket", default=None, help="IPC path or host:port override")
    p.set_defaults(run=lambda args: _run_sound(args.action, args.socket))


def add_mic(sub: Any) -> None:
    p = sub.add_parser(
        "mic",
        help="Turn the Mac microphone (the wake word) off or on for good, or show whether eve is listening",
    )
    p.add_argument("action", choices=("on", "off", "status"), nargs="?", default="status")
    p.add_argument("--socket", default=None, help="IPC path or host:port override")
    p.set_defaults(run=lambda args: _run_mic(args.action, args.socket))


def _run_kokoro_setup(args: argparse.Namespace) -> int:
    from ..voice import kokoro_voice
    return kokoro_voice.setup()


def _run_key_check(args: argparse.Namespace) -> int:
    from ..computer.key_tap import KeyTapper
    return KeyTapper().diagnose()


def _run_ears_check(args: argparse.Namespace) -> int:
    from ..voice.ears import diagnose as ears_diagnose
    return ears_diagnose(args.seconds)


def _run_intent_test(args: argparse.Namespace) -> int:
    pairs = [(label, text) for label, text in args.expect]
    bad = [label for label, _ in pairs if label not in ("leave", "mute", "unmute", "look", "stay")]
    if bad:
        print(f"intent-test: unknown label(s) {bad}; use leave, mute, unmute, look or stay", file=sys.stderr)
        return 2
    from ..routing.intent import run_intent_test
    return run_intent_test(pairs)


def _run_notes(args: Any) -> int:
    """``eve-bridge notes start|stop|status|list``.

    `stop` here is the one with no latency: every other way of stopping has to
    wait for a segment to come back from the transcriber.
    """
    from ..memory.recall import configured as recall_configured
    from ..voice.notes import recent

    if args.action == "list":
        files = recent(recall_configured())
        if not files:
            print("no notes yet — say \u201cstart taking notes\u201d, or run `notes start`")
            return 0
        for f in files:
            first = ""
            try:
                for line in f.read_text(encoding="utf-8").splitlines():
                    if line.startswith("# "):
                        first = line[2:].strip()
                        break
            except OSError:
                pass
            print(f"{f.parent.name} {f.stem[:4]}  {first or f.stem}")
            print(f"    {f}")
        return 0

    resp = ask({"evt": "notes", "action": args.action}, args.socket, timeout=180.0)
    if resp is None:
        return 2
    if not resp.get("ok"):
        print(f"eve-bridge: {resp.get('error') or 'that did not work'}", file=sys.stderr)
        return 1
    if args.action == "start":
        if resp.get("already"):
            print(f"already taking notes, {resp.get('minutes', 0)} min in")
        else:
            print("taking notes — say \u201cstop taking notes\u201d, tap the robot, or run `notes stop`")
            print("eve cannot hear its own name while it does this")
        return 0
    if args.action == "stop":
        path = resp.get("path")
        print(f"stopped after {resp.get('minutes', 0)} min, {resp.get('words', 0)} words")
        print(path if path else "nothing was said, so nothing was written")
        return 0
    if resp.get("active"):
        print(f"taking notes: {resp.get('minutes', 0)} min, {resp.get('segments', 0)} segments, "
              f"{resp.get('words', 0)} words")
        last = (resp.get("last") or "").strip()
        if last:
            print(f"  last heard: …{last[-100:]}")
    else:
        print("not taking notes")
    return 0


def describe_mic(resp: dict) -> str:
    """One line for `eve-bridge mic` and the menu-bar app: what the mic is doing and why."""
    if not resp.get("available", True):
        return "eve has no microphone (EVE_VOICE=0, or no input device or wake-word model)"
    if resp.get("mic") == "off":
        return "microphone off (your choice) — `eve-bridge mic on` turns it back on"
    if resp.get("listening"):
        return "microphone on: listening for the wake word" + (" (EVE_MIC_ALWAYS=1)" if resp.get("always") else "")
    if not resp.get("connected"):
        return "microphone closed: it opens when the robot connects"
    return "microphone closed: it could not be opened (see the daemon log)"


def _run_mic(action: str, socket_path: Optional[str]) -> int:
    """``eve-bridge mic [on|off|status]``: the owner's switch, and what the mic is doing now."""
    resp = ask({"evt": "mic", "action": action}, socket_path)
    if resp is None:
        return 2
    print(describe_mic(resp))
    return 0


def _run_sound(action: str, socket_path: Optional[str]) -> int:
    """``eve-bridge sound [on|off|status]``: the daemon owns the port and the choice."""
    resp = ask({"evt": "sound", "action": action}, socket_path)
    if resp is None:
        return 2
    sound = resp.get("sound", "?")
    note = "" if resp.get("connected") else " (board not connected: it gets the setting when it connects)"
    print(("eve is muted — it still moves and lights up" if sound == "off" else "eve's sound is on") + note)
    return 0
