"""Every relative link in the repository's Markdown names a file that is there, and a heading that is there.

Offline: web links are not fetched. A link into docs/plans counts as broken: that folder is git-ignored, so the link
works on the owner's Mac and nowhere else.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIPPED_FOLDERS = {"node_modules", "vendor", "build", "debrief", "__pycache__", "out", "dist"}
PRIVATE = "docs/plans"
COPIED = "docs/reference/telegram"          # Telegram's own pages, fetched as they are; their links are Telegram's

_FENCE = re.compile(r"^ {0,3}(```+|~~~+).*?^ {0,3}\1[`~]*\s*$", re.S | re.M)
_LINK = re.compile(r"\]\(<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\)|\b(?:src|href)=\"([^\"]+)\"")


def _pages(root: Path) -> list[Path]:
    found = []
    for folder, names, files in os.walk(root):
        here = Path(folder).relative_to(root).as_posix()
        names[:] = [n for n in names if not n.startswith(".") and n not in SKIPPED_FOLDERS
                    and f"{here}/{n}" not in (PRIVATE, COPIED)]
        found += [Path(folder) / f for f in files if f.endswith(".md")]
    return sorted(found)


def _prose(page: Path) -> str:
    """The page with its code blocks blanked, line for line, so line numbers hold."""
    return _FENCE.sub(lambda m: "\n" * m.group(0).count("\n"), page.read_text(encoding="utf-8"))


def _anchors(page: Path) -> set[str]:
    """The ids GitHub gives a page's headings, and any id written by hand."""
    text, seen, out = _prose(page), {}, set()
    for heading in re.findall(r"^ {0,3}#{1,6}\s+(.*?)\s*#*\s*$", text, re.M):
        plain = re.sub(r"\[([^\]]*)\]\([^)]*\)|<[^>]+>", r"\1", heading).replace("`", "").strip().lower()
        slug = re.sub(r"[^\w\- ]", "", plain).replace(" ", "-")
        n = seen.get(slug, 0)
        seen[slug] = n + 1
        out.add(f"{slug}-{n}" if n else slug)
    return out | set(re.findall(r"\b(?:id|name)=\"([^\"]+)\"", text))


def broken_links(root: Path) -> list[str]:
    bad, anchors = [], {}
    for page in _pages(root):
        text = re.sub(r"`[^`\n]+`", lambda m: " " * len(m.group(0)), _prose(page))      # `[a](b)` in code is no link
        for m in _LINK.finditer(text):
            link = m.group(1) or m.group(2)
            if re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:|//", link):
                continue
            name, _, anchor = link.partition("#")
            target = Path(os.path.normpath(page.parent / name)) if name else page
            where = f"{page.relative_to(root).as_posix()}:{text.count(chr(10), 0, m.start()) + 1} {link}"
            if not target.exists() or target.is_relative_to(root / PRIVATE):
                bad.append(f"{where} (no such file)")
            elif anchor and target.suffix == ".md":
                if target not in anchors:
                    anchors[target] = _anchors(target)
                if anchor not in anchors[target]:
                    bad.append(f"{where} (no such heading)")
    return bad


def test_every_relative_link_resolves() -> None:
    pages = {p.relative_to(ROOT).as_posix() for p in _pages(ROOT)}
    assert {"README.md", "AGENTS.md", "docs/README.md", "bridge/README.md"} <= pages      # the walk reaches them
    assert broken_links(ROOT) == []


def test_the_check_catches_a_broken_link(tmp_path: Path) -> None:
    """The positive control: one of each kind of broken link is reported, and nothing else on the page is."""
    (tmp_path / "docs" / "plans").mkdir(parents=True)
    (tmp_path / "docs" / "plans" / "spec.md").write_text("# Spec\n")
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n\n## Set it `up`\n\n## Twice\n\n## Twice\n")
    (tmp_path / "README.md").write_text(
        "[ok](docs/guide.md) [ok](docs/guide.md#set-it-up) [ok](docs/guide.md#twice-1) [web](https://example.com/x)\n"
        "`[code](nowhere.md)`\n```\n[fenced](nowhere.md)\n```\n"
        "[gone](docs/gone.md)\n[heading](docs/guide.md#not-there)\n[private](docs/plans/spec.md)\n"
        "<img src=\"docs/gone.png\">\n")
    assert broken_links(tmp_path) == [
        "README.md:6 docs/gone.md (no such file)",
        "README.md:7 docs/guide.md#not-there (no such heading)",
        "README.md:8 docs/plans/spec.md (no such file)",
        "README.md:9 docs/gone.png (no such file)",
    ]
