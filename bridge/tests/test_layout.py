"""The package layout (docs/code-layout.md): every module lives in a domain package, and every data file that the code
reads beside itself is packed into the wheel."""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "src" / "eve_bridge"


def test_only_the_entry_points_sit_at_the_top() -> None:
    assert {p.name for p in PKG.glob("*.py")} == {"__init__.py", "__main__.py", "cli.py", "daemon.py"}


def test_every_package_says_what_it_is_for() -> None:
    packages = [p.parent for p in PKG.glob("*/__init__.py")]
    assert len(packages) > 10
    silent = [p.name for p in packages if not ast.get_docstring(ast.parse((p / "__init__.py").read_text("utf-8")))]
    assert silent == []


def test_every_data_file_is_packed_into_the_wheel() -> None:
    globs = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["tool"]["setuptools"]["package-data"]["eve_bridge"]
    packed = {p for g in globs for p in PKG.glob(g)}
    data = {p for p in PKG.rglob("*") if p.is_file() and p.suffix != ".py" and "__pycache__" not in p.parts
            and "web_lite" not in p.parts and not p.name.startswith(".")}
    assert len(data) > 10
    assert sorted(str(p.relative_to(PKG)) for p in data - packed) == []


def test_the_loggers_self_context_silences_are_real_modules() -> None:
    from eve_bridge.chat import self_context

    missing = [n for n in self_context._QUIET if not (PKG / (n.replace(".", "/") + ".py")).is_file()]
    assert self_context._QUIET and missing == []
