"""`eve-bridge daemon`: full eve's daemon in the foreground (the login service runs this)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
from pathlib import Path
from typing import Any

from ..core import log_files, service
from ..core.ipc import make_transport


def add_daemon(sub: Any) -> None:
    p = sub.add_parser("daemon", help="Run the bridge daemon (connects to BLE device, serves hooks)")
    p.add_argument("--socket", default=None, help="IPC path or host:port override")
    p.add_argument("--device-name", default="Claude", help="BLE name prefix to match (default: Claude)")
    p.add_argument("--device-address", default=None, help="BLE address to connect to (skips scan)")
    p.add_argument(
        "--serial-port",
        default=os.environ.get("EVE_SERIAL_PORT") or None,
        help="USB serial port of the eve (e.g. /dev/cu.usbmodem*). Uses serial instead of BLE.",
    )
    p.add_argument("--log-level", default="INFO")
    p.add_argument(
        "--save-frames",
        default=os.environ.get("EVE_SAVE_FRAMES") or None,
        metavar="DIR",
        help="Bench debugging: write received camera frames here (at most one per second)",
    )
    p.set_defaults(run=_run_daemon)


# Libraries that log a line for every request or file change at INFO.
CHATTY = ("httpx", "httpx2", "watchfiles.main")


def _start_logging(level: str) -> None:
    """The daemon's log on stderr, its file kept under a size (log_files.py) when the login service gave it one."""
    path = service.log_path()             # a Path to the service's log file; on Linux, journald's command as text
    handler = log_files.BoundedStreamHandler(path) if isinstance(path, Path) else logging.StreamHandler()
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), handlers=[handler],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for name in CHATTY:
        logging.getLogger(name).setLevel(logging.WARNING)


def _run_daemon(args: argparse.Namespace) -> int:
    # Here, not at the top: daemon.py brings BLE (bleak) and the rest of full eve's Mac with it, which no other command
    # needs, and which eve lite's command line never loads (its daemon is lite.py).
    from ..daemon import Daemon

    _start_logging(args.log_level)

    # Refuse to start if another daemon is already listening on this IPC
    # address. A stale Unix socket is safe to remove and proceed.
    try:
        transport = make_transport(args.socket)
    except ValueError as e:
        print(f"eve-bridge: invalid IPC address: {e}", file=sys.stderr)
        return 2
    if transport.is_in_use():
        print(
            f"eve-bridge: another daemon is already listening at {transport.address}.\n"
            f"  Stop it first, or pass --socket to use a different path.",
            file=sys.stderr,
        )
        return 2

    daemon = Daemon(
        socket_path=args.socket,
        device_name_prefix=args.device_name,
        device_address=args.device_address,
        serial_port=args.serial_port,
        save_frames=args.save_frames,
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def _sigterm(*_: object) -> None:
        asyncio.ensure_future(daemon.shutdown(), loop=loop)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _sigterm)
        except NotImplementedError:
            pass

    # A stalled loop cannot log why it stalled; this thread does it from outside
    # (loop_watchdog.py), and SIGUSR1 dumps every thread for the cases it cannot see.
    from ..core.loop_watchdog import LoopWatchdog, register_dump_signal

    watchdog = LoopWatchdog(loop).start()
    register_dump_signal()

    try:
        loop.run_until_complete(daemon.run())
    except KeyboardInterrupt:
        pass
    finally:
        watchdog.stop()
        loop.close()
    return 0
