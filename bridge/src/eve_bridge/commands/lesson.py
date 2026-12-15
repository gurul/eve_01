"""The lessons: the whiteboard's own server, and the running daemon's lesson from a terminal."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from ..learning import LESSON_ACTIONS


def add_learning(sub: Any) -> None:
    p = sub.add_parser("learning", help="Open the saved lessons and whiteboard")
    p.add_argument("--demo", action="store_true")
    p.add_argument("--port", type=int, default=48766)
    p.add_argument("--data-dir")
    p.add_argument("--no-open", action="store_true")
    p.add_argument("--env-file", default=None,
                   help="Explicit environment file (default ~/.config/eve-bridge/env)")
    p.set_defaults(run=_run_learning)


def add_lesson(sub: Any) -> None:
    p = sub.add_parser(
        "lesson",
        help="Drive eve's lesson from the terminal (same path as the voice tool)",
        description="Drive eve's lesson on the running daemon, in any subject. "
                    "Actions: open, start, ideas, hint, check, step, status, recap, end, "
                    "listen, stop-listening.",
    )
    p.add_argument("action", choices=LESSON_ACTIONS, metavar="action",
                   help="open: show the whiteboard; start: new lesson (--mode, --topic, --level); "
                        "ideas: save your thinking (--text; empty means stuck); hint: a nudge; "
                        "check: review your work; step: exactly one next step; status: latest "
                        "feedback; recap: summary and a question; end: save and finish; "
                        "listen: eve listens while you think out loud about the open lesson; "
                        "stop-listening: eve stops listening and the microphone closes")
    p.add_argument("--mode", choices=("learn", "help"), default=None,
                   help="start: learn a topic (default) or get help with your own problem")
    p.add_argument("--topic", default=None, help="start: the topic, for example Fractions or Rust ownership")
    p.add_argument("--level", default=None, help="start: the level, free text, for example \"Grade 4\" or \"second-year physics\"")
    p.add_argument("--text", default=None, help="ideas: what you are thinking")
    p.add_argument("--socket", default=None, help="IPC path or host:port override")
    p.set_defaults(run=_run_lesson)


def _run_learning(args: argparse.Namespace) -> int:
    from ..learning.server import main as learning_main
    options = ["--port", str(args.port)]
    if args.demo:
        options.append("--demo")
    if args.no_open:
        options.append("--no-open")
    if args.data_dir:
        options.extend(["--data-dir", args.data_dir])
    if args.env_file:
        options.extend(["--env-file", args.env_file])
    return learning_main(options)


def _run_lesson(args: Any) -> int:
    """``eve-bridge lesson <action>``: the voice tool's lesson path, from a terminal."""
    from ..hooks._client import post
    from ..learning import TUTOR_ACTIONS

    if args.action == "ideas" and args.text is None:
        # The lesson saves ideas as given: a bare `lesson ideas` would overwrite the learner's
        # saved thinking with nothing and mark them stuck. Make "stuck" an explicit choice.
        print('lesson: ideas needs --text "..." (use --text "" to say you are stuck)', file=sys.stderr)
        return 2

    req: dict[str, Any] = {"evt": "lesson", "action": args.action}
    for key in ("mode", "topic", "level", "text"):
        value = getattr(args, key, None)
        if value is not None:
            req[key] = value
    # A tutor reply can take the model's 90 s plus a 15 s search; post() cannot tell a slow
    # reply from a daemon that is not running, so give it room and say so on failure.
    slow = args.action in TUTOR_ACTIONS
    resp = post(req, socket_path=args.socket, timeout=150.0 if slow else 15.0, connect_timeout=3.0)
    if resp is None:
        print("eve-bridge: daemon not reachable. Start it with `eve-bridge daemon` (or the "
              "launchd service). `eve-bridge learning` opens the whiteboard without the robot."
              + (" If the daemon is running, the tutor may still be answering; try `lesson status`."
                 if slow else ""),
              file=sys.stderr)
        return 2
    if not resp.get("ok"):
        print(f"lesson: {resp.get('error') or resp.get('reason') or 'that did not work'}", file=sys.stderr)
        return 1
    if args.action == "status":
        lesson = resp.get("lesson")
        if lesson:
            print(f"{lesson.get('topic')} ({lesson.get('mode')}, {lesson.get('stage')})"
                  + (f": {lesson['problem']}" if lesson.get("problem") else ""))
        else:
            print("no lesson is open")
    answer = str(resp.get("answer") or "").strip()
    if answer:
        print(answer)
    return 0
