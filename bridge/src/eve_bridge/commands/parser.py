"""Full eve's whole command line: every command's parser, in the order `eve-bridge --help` lists them."""

from __future__ import annotations

import argparse
from typing import Any

from .. import __version__
from ..apps import app_registry
from . import daemon, lesson, memory, phone, robot, setup, voice


def build() -> argparse.ArgumentParser:
    """Each command's own function adds its parser and sets ``run``, what runs it: ``run(args) -> exit code``."""
    parser = argparse.ArgumentParser(prog="eve-bridge")
    parser.add_argument("--version", action="version", version=f"eve-bridge {__version__}")
    sub = parser.add_subparsers(dest="cmd")
    for add in (
        setup.add_codex_home, voice.add_kokoro_setup, daemon.add_daemon,
        setup.add_install, setup.add_uninstall, setup.add_status,
        robot.add_celebrate, robot.add_species, robot.add_notes_widget,
        voice.add_key_check, voice.add_ears_check,
        robot.add_diag, robot.add_hud, robot.add_unpair, robot.add_vision_test, robot.add_scene_test,
        voice.add_intent_test, voice.add_take_notes,
        robot.add_move, robot.add_head_cal,
        _add_apps,
        setup.add_chrome_profile, setup.add_steel_profile,
        voice.add_sound, voice.add_mic,
        robot.add_identity, robot.add_explore, robot.add_notes, robot.add_photos, robot.add_notes_test,
        robot.add_push_character,
        setup.add_audit,
        lesson.add_learning, lesson.add_lesson,
        memory.add_memory,
        phone.add_apps, phone.add_link, phone.add_notify, phone.add_places, phone.add_refresh,
        _add_turn_ledger,
        phone.add_telegram_check,
    ):
        add(sub)
    return parser


def _add_apps(sub: Any) -> None:
    """eve's apps' own words, and `app`. Help only: cli.main hands these words to the app before this parser runs."""
    for app in app_registry.APPS:
        if app.cli:
            p_app = sub.add_parser(app.cli[0], aliases=list(app.cli[1:]), help=app.cli_help, add_help=False)
            p_app.add_argument(f"{app.slot}_args", nargs=argparse.REMAINDER)
    p_new = sub.add_parser("app", help="Your own apps: new <name> [--dry-run] writes one (a module, its test, its doc "
                           "and its registry line); list shows them. See docs/adding-an-app.md",
               add_help=False)
    p_new.add_argument("app_args", nargs=argparse.REMAINDER)


def _add_turn_ledger(sub: Any) -> None:
    """Help only: cli.main hands both words to turn_ledger.cli before this parser runs."""
    sub.add_parser("turns", help="Turn timings for a day: p50, p95 and count per tool, model and door "
                   "(--day D, --tool T; see docs/turn-ledger.md)")
    sub.add_parser("trace", help="One turn's ledger rows and its spend rows, by trace id")
