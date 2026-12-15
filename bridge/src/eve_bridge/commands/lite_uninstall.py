"""`eve-bridge lite uninstall`."""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Optional

from ..core import profile
from .lite_common import _env_file_profile, _sets_lite, _tilde

LITE_KEPT = ".eve-lite-kept"      # install-lite.sh's marker: the env file's SHA-256, when an uninstall kept the folder
OSADECOMPILE = "/usr/bin/osadecompile"


def _kept_by_lite(kept: Path, env_file: Path) -> bool:
    """install-lite.sh's kept_by_lite: the folder is as eve lite's uninstall kept it, that is the marker names the env
    file's SHA-256 (or none, with no env file) and the env file has not changed since."""
    import hashlib

    try:
        if not kept.is_file():
            return False
        lines = kept.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return False
    want = ""
    for line in lines:
        if line.startswith("env_sha256="):
            want = line[len("env_sha256="):]
    if os.path.lexists(env_file):
        try:
            got = hashlib.sha256(env_file.read_bytes()).hexdigest()
        except OSError:
            return False
    else:
        got = "none"
    return bool(want) and want == got


def _mark_kept(kept: Path, env_file: Path) -> None:
    """install-lite.sh's mark_kept: the marker that lets the install line take the kept folder back, while the env file
    is what this left (its SHA-256), or there is none. Written whole (0600), as the installer writes it."""
    import hashlib

    digest = hashlib.sha256(env_file.read_bytes()).hexdigest() if os.path.lexists(env_file) else "none"
    text = ("# eve lite was uninstalled and kept this folder. Its install line takes the folder back while env is\n"
            "# what the uninstall left: the file with this SHA-256, or none at all.\n"
            f"env_sha256={digest}\n")
    fd, tmp = tempfile.mkstemp(prefix=f"{LITE_KEPT}.", dir=kept.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, kept)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _app_is_ours(app: Path) -> bool:
    """install-lite.sh's app_is_ours: ``app`` is the Eve.app it made, whose script runs an eve lite venv's eve-bridge
    (read with osadecompile, as the installer reads it). Any other Eve.app is someone else's, and stays."""
    if not app.is_dir():
        return False
    try:
        done = subprocess.run([OSADECOMPILE, str(app)], capture_output=True, text=True, timeout=20, check=False,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and "/.eve-lite/venv/bin/eve-bridge" in done.stdout


def _has_content(path: Path) -> bool:
    """Whether the file holds any line that is not blank (a comment counts); an unreadable one does, so it is kept."""
    try:
        return any(line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines())
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True


def _remove(path: Path) -> bool:
    """Remove ``path``, a file, a link (never what it points to) or a folder; True once it is gone. A failure is said
    on stderr."""
    try:
        if path.is_symlink() or not path.is_dir():
            path.unlink(missing_ok=True)
        else:
            shutil.rmtree(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        print(f"eve-bridge: {_tilde(path)} was not removed ({type(e).__name__}); delete it yourself.", file=sys.stderr)
        return False
    return True


def _yes(question: str, ask: Optional[Callable[[str], str]]) -> bool:
    """y or yes typed at the terminal; no terminal means no (as install-lite.sh asks)."""
    if ask is None:
        if sys.stdin is None or not sys.stdin.isatty():
            return False
        ask = input
    try:
        answer = ask(question)
    except EOFError:
        answer = ""
    return answer.strip().lower() in ("y", "yes")


def _lite_uninstall(*, dry_run: bool, ask: Optional[Callable[[str], str]] = None) -> int:
    """``eve-bridge lite uninstall``: what ``install-lite.sh --uninstall`` does, from eve lite itself. It stops eve lite
    and removes its login service, Eve.app (only the one the installer made), ~/.eve-lite and eve lite's log. The env
    file loses its EVE_PROFILE=lite line, so a full eve installed later never starts as eve lite. ~/.config/eve-bridge
    holds eve's memory: when it is eve lite's alone (no full eve beside it) it asks before deleting it, and keeps it
    when there is no terminal to ask; kept, it gets the installer's marker, so the install line takes it back.
    ~/.eve-lite goes last: this program runs from it. A part that cannot be removed is said, the rest still goes, and
    the exit is 1."""
    import codecs

    from ..core import _service_launchd as launchd
    from ..core.envfile import remove_key

    codecs.lookup("utf-8-sig")         # every codec and module used below is loaded before ~/.eve-lite goes
    home = Path.home()
    lite_home, app = home / ".eve-lite", home / "Applications" / "Eve.app"
    env_dir = home / ".config" / "eve-bridge"
    env_file, kept = env_dir / "env", env_dir / LITE_KEPT
    plist, log = launchd.lite_plist_path(), launchd.lite_log_path()
    sets_lite = _sets_lite(_env_file_profile(env_file))
    full = launchd.agent_path(launchd.LABEL).exists()
    ours = not full and (sets_lite or _kept_by_lite(kept, env_file))
    app_ours = _app_is_ours(app)
    removed = [p for p in (plist, lite_home, log) if os.path.lexists(p)] + ([app] if app_ours else [])

    if dry_run:
        head = "eve-bridge lite uninstall, dry run. It would stop eve lite's login service if it is loaded"
        print(head + (", and remove:" if removed else "; nothing else of eve lite's is left to remove."))
        for path in removed:
            print(f"  {_tilde(path)}")
        if ours:
            print("Then it would ask before deleting ~/.config/eve-bridge, which holds eve's memory. If it is kept, "
                  + ("the folder loses only the EVE_PROFILE=lite line (the env file goes when nothing else is in it), "
                     if sets_lite else "the folder stays as an earlier uninstall left it, ")
                  + "and the install line takes it back.")
        elif sets_lite:
            print("It would also take the EVE_PROFILE=lite line out of ~/.config/eve-bridge/env, which full eve keeps.")
        print("Nothing was written.")
        return 0

    forget_all = ours and _yes("Also delete eve's memory, chats and sign-ins in ~/.config/eve-bridge? [y/N] ", ask)
    rc = 0
    try:
        launchd.uninstall_lite()                # the service first, so nothing runs from ~/.eve-lite while it goes
    except OSError as e:
        print(f"eve-bridge: eve lite's login service was not removed ({type(e).__name__}).", file=sys.stderr)
        rc = 1
    for path in ([app] if app_ours else []) + [log]:
        if not _remove(path):
            rc = 1
    if forget_all:
        if not _remove(env_dir):
            rc = 1
        final = "eve lite is uninstalled, with its memory and settings."
    else:
        try:
            if sets_lite:
                remove_key(env_file, profile.PROFILE_ENV)
                if ours and not _has_content(env_file):
                    env_file.unlink(missing_ok=True)    # it held nothing but the profile
            if full:
                kept.unlink(missing_ok=True)            # the folder is full eve's: nothing of eve lite's takes it back
            elif ours:
                _mark_kept(kept, env_file)
        except (OSError, ValueError) as e:
            print(f"eve-bridge: ~/.config/eve-bridge/env could not be changed ({type(e).__name__}): take its "
                  "EVE_PROFILE line out yourself.", file=sys.stderr)
            rc = 1
        if full:
            final = "eve lite is uninstalled. Full eve stays as it is."
        elif ours:
            final = ("eve lite is uninstalled. Its memory and settings stay in ~/.config/eve-bridge; the install "
                     "line takes them back.")
        else:
            final = "eve lite is uninstalled."
    if not _remove(lite_home):
        rc = 1
    print(final)
    return rc
