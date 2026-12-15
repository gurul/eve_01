"""Entry point. `eve-bridge [daemon|install|uninstall|status|notes-widget|...]`.

It loads the environment, picks the edition and hands the words on; the commands themselves are in commands/. Under
EVE_PROFILE=lite (profile.py) the command line is eve lite's own, smaller one (commands/lite.py): `eve-bridge
[daemon|install|uninstall|status|update|web|doctor|lite|memory]`. Each import waits until its command needs it: a hook,
the status line or `web open` never loads the daemon, BLE or the other edition's commands."""

from __future__ import annotations

import os
import sys

from .core import profile
from .core.envfile import load_env_file

EX_CONFIG = 78                    # sysexits.h: EVE_PROFILE is neither full nor lite (profile.ProfileError)


def main(argv: list[str] | None = None) -> int:
    rest = sys.argv[1:] if argv is None else list(argv)
    if rest[:1] == ["mcp"]:
        # eve's tools for a Work session (eve_mcp.py): before the env file, so the server holds none of its keys
        from .coding import eve_mcp
        return eve_mcp.main(rest[1:])
    if rest[:1] == ["vault-mcp"]:
        # the vault's fill tool for Codex tasks (vault_mcp.py): no env file either, it needs none of its keys
        from .computer import vault_mcp
        return vault_mcp.main(rest[1:])
    # Secrets and knobs the service cannot inherit from a shell
    # (OPENAI_API_KEY, EVE_*) — read before any subcommand looks at
    # os.environ. Existing variables win; the file only fills gaps.
    load_env_file()
    # eve lite (EVE_PROFILE=lite, profile.py): its switches forced, its defaults filled and every other secret removed
    # before any command reads the environment, then its own commands. Unset or "full" changes nothing here.
    try:
        applied = profile.apply(os.environ)
    except profile.ProfileError as e:
        print(f"eve-bridge: {e}", file=sys.stderr)
        return EX_CONFIG
    if rest[:1] in (["turns"], ["trace"]):
        # the turn ledger's two readers (turn_ledger.py, docs/turn-ledger.md): files only, in either edition
        from .core import turn_ledger
        return turn_ledger.cli(rest)
    if profile.is_lite():
        from .commands import lite
        return lite.main(rest, applied)
    return _full_main(rest)


def _full_main(rest: list[str]) -> int:
    """Full eve's command line."""
    # eve's apps' own CLIs (app_registry.APPS: lights, spotify, firetv, obsbot/cam, ...): everything after the word
    # is the app's own (argparse's REMAINDER drops a leading --help)
    from .apps import app_registry
    for app in app_registry.APPS:
        if rest[:1] and rest[0] in app.cli:
            return app.cli_mod().cli(rest[1:] or ["--help"])
    if rest[:1] == ["app"]:
        from . import app_template
        return app_template.cli(rest[1:])
    if rest[:1] == ["vault"]:
        from .computer import vault
        return vault.cli(rest[1:] or ["--help"])
    from .commands.parser import build
    parser = build()
    args = parser.parse_args(rest)
    if args.cmd is None:
        parser.print_help()
        return 1
    run = getattr(args, "run", None)          # none: a word listed for --help only
    return run(args) if run is not None else 1


if __name__ == "__main__":
    sys.exit(main())
