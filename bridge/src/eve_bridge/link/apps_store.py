"""The apps eve made, on disk (apps_maker.py builds them, miniapp.py serves them).

One folder an app under ``~/.config/eve-bridge/apps/<slug>/``: ``index.html``, ``data.json`` (what it saved),
``meta.json`` (what was asked, how builds went), ``journeys.json`` (its checks) and ``versions/`` for undo. A deleted
app moves to ``.trash`` and can be restored. ``load_issues`` and ``static_issues`` are the gates on a page's source.
"""

from __future__ import annotations

import datetime as _dt
import html as _html
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ..core import files
from . import app_check, jev_verify

DEFAULT_ROOT = Path.home() / ".config" / "eve-bridge" / "apps"
MAX_DATA_BYTES = 1_000_000
MAX_APP_BYTES = 600_000
MAX_VERSIONS = 10
MAX_REQUESTS = 30                    # the newest requests kept in meta.json
MAX_BUILDS = 30                      # the newest build results kept in meta.json (the app's change chat)
DATA_SAMPLE_CHARS = 6000             # how much of an app's saved data an edit prompt shows
SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
ALLOWED_HOSTS = ("cdn.jsdelivr.net", "telegram.org")
# A library from jsdelivr is an npm package at an exact version: npm never changes a published version, so the
# code an app runs is the code it was tested with. A range, @latest, no version, or GitHub (/gh/, a branch
# anyone can push to) can all change under the app later.
PINNED_LIB_RE = re.compile(r"/npm/(?:@[a-z0-9][\w.-]*/)?[a-z0-9][\w.-]*@\d+\.\d+\.\d+(?:-[\w.]+)?(?:/|$)", re.I)
_JSDELIVR_URL = re.compile(r"(?:https?:)?//cdn\.jsdelivr\.net(/[^\s\"'`)<>\\]*)?", re.I)
_FILLER = frozenset({"the", "my", "a", "an", "app", "apps", "one", "this", "that"})
TRASH = ".trash"
UNDO_REQUEST = "(undo)"              # the request an undo leaves in meta.json
_TRASHED_RE = re.compile(r"^([a-z0-9][a-z0-9-]{0,47})-(\d{8}-\d{6})(?:-\d+)?$")
_DATA_V_RE = re.compile(rb'^\s*\{\s*"v"\s*:\s*(\d{1,9})\b')


# ---- the store ------------------------------------------------------------------------------------

def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def owner_issues(report: Optional[app_check.CheckReport], issues: list[str], limit: int = 300) -> list[str]:
    """``issues`` as the owner reads them (the change chat, the Telegram caption): a journey's problem is its
    short line ("Couldn't tap "Add expense" in "Split a dinner"."), not the repair round's text with its control
    list and screen dump; anything longer than ``limit`` ends in "…"."""
    run = report.journeys if report is not None else None
    plain = run.owner_lines() if run is not None else {}
    return [_cut(plain.get(i, i), limit) for i in issues]


def build_record(*, ok: bool, report: Optional[app_check.CheckReport], issues: list[str], usd: float,
                 secs: float, rounds: int, reason: str = "") -> dict[str, Any]:
    """How one build went, as meta.json keeps it for the app's change chat: whether it saved a page, the phone
    check's line ("passed: 3 fields filled, 9 taps, 4 saves, journeys 3/3"), the journeys Jev walked, what may
    still be wrong, and what it cost. The store adds when, the request and the version number."""
    run = report.journeys if report is not None else None
    return {"ok": ok, "check": report.summary() if report is not None else "not tested",
            "tested": report is not None and not report.skipped,
            "journeys": ({"passed": run.passed, "total": run.total, "not_run": run.not_run}
                         | ({"ran": len(run.results)} if run.not_run and run.results else {})
                         if run is not None and run.total else None),
            "problems": len(issues), "issues": owner_issues(report, issues[:2]), "usd": round(usd, 4),
            "secs": round(secs), "rounds": rounds, "reason": reason}


_RESULT_KEYS = ("ok", "version", "check", "tested", "journeys", "problems", "issues", "usd", "secs", "rounds", "reason")


def _result(build: dict[str, Any]) -> dict[str, Any]:
    return {k: build.get(k) for k in _RESULT_KEYS}


@dataclass
class AppInfo:
    slug: str
    title: str
    created: str
    updated: str
    icon: str = ""
    description: str = ""
    versions: int = 0                 # how many earlier versions undo can restore
    # The saved data has a newer shape (its "v") than the version undo would restore was written for: that
    # page would show its "can't read this data" banner, so an undo says so before it runs.
    undo_warning: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"slug": self.slug, "title": self.title, "created": self.created, "updated": self.updated,
                "icon": self.icon, "description": self.description, "versions": self.versions,
                "undo_warning": self.undo_warning}


def slugify(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())[:6]
    return ("-".join(words) or "app")[:40].strip("-") or "app"


def _clean(text: str, limit: int) -> str:
    return re.sub(r"\s+", " ", _html.unescape(text or "")).strip()[:limit]


def title_of(html: str, fallback: str = "App") -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    return _clean(m.group(1) if m else "", 60) or fallback[:60]


def _meta(html: str, name: str) -> str:
    """The content of ``<meta name="<name>" content="…">``, whatever the attribute order."""
    for tag in re.findall(r"<meta\b[^>]*>", html, re.I):
        attrs = {k.lower(): v1 or v2 for k, v1, v2 in re.findall(r"([\w-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", tag)}
        if attrs.get("name", "").lower() == name:
            return attrs.get("content", "")
    return ""


def icon_of(html: str) -> str:
    """The app's emoji (``<meta name="eve-icon">``): a short run of non-ASCII symbols, else nothing."""
    icon = _clean(_meta(html, "eve-icon"), 16).replace(" ", "")
    return icon if icon and len(icon) <= 8 and not re.search(r"[\x00-\x7f]", icon.replace("‍", "")) else ""


def description_of(html: str) -> str:
    return _clean(_meta(html, "description"), 120)


def extract_html(text: str) -> Optional[str]:
    """The HTML document in Claude's answer: the ```html block, else the whole answer if it is a document."""
    m = re.search(r"```html\s*\n(.*?)```", text, re.S | re.I) or re.search(r"```\s*\n(<!doctype.*?)```", text, re.S | re.I)
    html = (m.group(1) if m else text).strip()
    low = html.lower()
    if ("<!doctype html" in low or "<html" in low) and "</html>" in low and len(html.encode()) <= MAX_APP_BYTES:
        return html
    return None


# Where a page actually loads something from: a src/href on a loading tag, CSS url()/@import, fetch/import/
# WebSocket/EventSource/sendBeacon. Plain links and namespace strings (the SVG xmlns) are not loads.
_LOADS = [
    re.compile(r"<(?:script|link|img|iframe|audio|video|source|embed|object|track)\b[^>]*?\b(?:src|href|data)\s*=\s*"
               r"[\"']?\s*(?:https?:)?//([a-z0-9.-]+)", re.I),
    re.compile(r"(?:url\(|@import)\s*[\"']?\s*(?:https?:)?//([a-z0-9.-]+)", re.I),
    re.compile(r"\b(?:fetch|import|WebSocket|EventSource|sendBeacon)\s*\(\s*[\"'`](?:(?:https?|wss?):)?//([a-z0-9.-]+)",
               re.I),
    re.compile(r"\.open\s*\(\s*[\"'](?:GET|POST|PUT|PATCH|DELETE)[\"']\s*,\s*[\"'`](?:https?:)?//([a-z0-9.-]+)", re.I),
    re.compile(r"\bfrom\s*[\"'](?:https?:)?//([a-z0-9.-]+)", re.I),
]


def load_issues(html: str) -> list[str]:
    """Code or data the file would load from anywhere but a pinned npm package on jsdelivr. Not a repair hint
    but a gate: a version with one of these is never saved (AppMaker._run), because a script from outside runs
    with the app's access to the owner's data."""
    issues = []
    hosts = {h.lower() for rx in _LOADS for h in rx.findall(html)}
    for host in sorted(h for h in hosts if not any(h == a or h.endswith("." + a) for a in ALLOWED_HOSTS)):
        issues.append(f"The app loads from {host}; the only address it may load from is cdn.jsdelivr.net "
                      "(everything else inline).")
    for path in sorted({(m.group(1) or "/") for m in _JSDELIVR_URL.finditer(html)}):
        if not PINNED_LIB_RE.match(path):
            issues.append(f"The app loads https://cdn.jsdelivr.net{path[:80]}, which is not an npm package at an "
                          "exact version, so the code behind it can change after the app was tested. Load "
                          "https://cdn.jsdelivr.net/npm/<package>@<exact version>/<file>, or do it inline.")
    return issues


def static_issues(html: str) -> list[str]:
    """What is wrong with a file before it is even run: the storage contract, its name, where it loads from."""
    issues = []
    if not re.search(r"<title[^>]*>\s*\S", html, re.I):
        issues.append("The file has no <title>, so the app has no name in the owner's list.")
    if not re.search(r"\beve\s*\.\s*load\s*\(", html):
        issues.append("The app never calls eve.load(), so it cannot show anything it saved before.")
    if not re.search(r"\beve\s*\.\s*save\s*\(", html):
        issues.append("The app never calls eve.save(), so nothing the owner enters survives closing it.")
    return issues + load_issues(html)


def _sample(value: Any, depth: int = 0) -> Any:
    """``value`` with long lists and strings shortened, keeping its shape readable for a migration."""
    if depth > 8:
        return "…"
    if isinstance(value, list):
        if len(value) > 8:
            return ([_sample(v, depth + 1) for v in value[:4]] + [f"… {len(value) - 6} more items …"]
                    + [_sample(v, depth + 1) for v in value[-2:]])
        return [_sample(v, depth + 1) for v in value]
    if isinstance(value, dict):
        items = list(value.items())
        out = {str(k): _sample(v, depth + 1) for k, v in items[:40]}
        if len(items) > 40:
            out["…"] = f"{len(items) - 40} more keys, e.g. {', '.join(repr(k) for k, _ in items[-3:])}"
        return out
    if isinstance(value, str) and len(value) > 200:
        return value[:200] + "…"
    return value


def data_sample(value: Any, limit: int = DATA_SAMPLE_CHARS) -> str:
    raw = json.dumps(value, ensure_ascii=False)
    if len(raw) <= limit:
        return raw
    text = json.dumps(_sample(value), ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + " …(cut)"


class AppStore:
    """The owner's apps on disk: ``<root>/<slug>/index.html``, ``meta.json``, ``data.json``, ``journeys.json`` and
    ``versions/``. A page's journeys (jev_verify.py) are versioned with it: ``versions/<n>.html`` keeps its
    ``versions/<n>.journeys.json`` beside it, so an undo restores both. An app built before journeys has none.

    Every path is built from a slug that matches SLUG_RE in full and is not a symlink, so nothing a request or
    a URL carries can reach outside ``root``."""

    def __init__(self, root: Path = DEFAULT_ROOT) -> None:
        self.root = Path(root)

    def _dir(self, slug: str) -> Optional[Path]:
        if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
            return None
        d = self.root / slug
        return None if d.is_symlink() else d

    def _app_dir(self, slug: str) -> Path:
        """The folder of an app that exists, else KeyError."""
        d = self._dir(slug)
        if d is None or not (d / "index.html").is_file():
            raise KeyError(slug)
        return d

    def _meta(self, d: Path) -> dict[str, Any]:
        m = files.read_dict(d / "meta.json")
        if "requests" not in m and m.get("request"):                              # meta written before requests
            m["requests"] = [{"at": m.get("created", ""), "text": str(m["request"])}]
        return m

    def _write_meta(self, d: Path, meta: dict[str, Any]) -> None:
        meta.pop("request", None)
        files.write_text(d / "meta.json", json.dumps(meta, ensure_ascii=False))

    def _versions(self, d: Path) -> list[Path]:
        """Earlier versions, oldest first. The single ``index.prev.html`` of the first builds becomes version 1."""
        vdir = d / "versions"
        prev = d / "index.prev.html"
        if prev.is_file():
            vdir.mkdir(exist_ok=True)
            n = max((int(p.stem) for p in vdir.glob("*.html") if p.stem.isdigit()), default=0)
            if n == 0:
                prev.replace(vdir / "1.html")
            else:
                prev.unlink()
        return sorted((p for p in vdir.glob("*.html") if p.stem.isdigit()), key=lambda p: int(p.stem))

    def list(self) -> list[AppInfo]:
        apps = []
        for meta in self.root.glob("*/meta.json"):
            info = self.info(meta.parent.name)
            if info is not None:
                apps.append(info)
        return sorted(apps, key=lambda a: a.updated, reverse=True)

    @staticmethod
    def _data_v(d: Path) -> Optional[int]:
        """The ``v`` of the app's saved data, read from the start of data.json only (every app keeps one root
        object that starts with it, as the prompt asks): cheap enough for every listing. None when unknown."""
        try:
            with (d / "data.json").open("rb") as f:
                m = _DATA_V_RE.match(f.read(256))
        except OSError:
            return None
        return int(m.group(1)) if m else None

    def info(self, slug: str) -> Optional[AppInfo]:
        d = self._dir(slug)
        if d is None or not (d / "index.html").is_file():
            return None
        m = self._meta(d)
        versions = self._versions(d)
        warn = False
        if versions:
            seen = m.get("data_v")
            then = seen.get(versions[-1].stem) if isinstance(seen, dict) else None
            now = self._data_v(d) if isinstance(then, int) else None
            warn = now is not None and now > then
        try:
            return AppInfo(slug, str(m["title"]), str(m["created"]), str(m["updated"]), icon=str(m.get("icon", "")),
                           description=str(m.get("description", "")), versions=len(versions), undo_warning=warn)
        except KeyError:
            return None

    def html(self, slug: str) -> Optional[str]:
        d = self._dir(slug)
        try:
            return (d / "index.html").read_text() if d is not None else None
        except OSError:
            return None

    def journeys(self, slug: str) -> Optional[list[jev_verify.Journey]]:
        """The journeys of the app's current page, or None when it has none (an app built before them)."""
        d = self._dir(slug)
        raw = files.read_json(d / "journeys.json") if d is not None else None
        if raw is None:
            return None
        found, _ = jev_verify.parse_journeys(raw)
        return found or None

    @staticmethod
    def _journeys_of(version: Path) -> Path:
        return version.with_name(f"{version.stem}.journeys.json")

    def requests(self, slug: str) -> list[dict[str, str]]:
        """What the owner asked of this app, oldest first."""
        d = self._dir(slug)
        return list(self._meta(d).get("requests", [])) if d is not None else []

    @staticmethod
    def _exact(apps: list[AppInfo], name: str) -> list[AppInfo]:
        """The apps ``name`` names exactly. A slug is checked across every app before any title: two builds of
        "Notes" are ``notes`` and ``notes-2``, both titled Notes, and "notes" is the first one."""
        wanted = (name or "").strip().lower()
        s = slugify(name or "")
        for test in (lambda a: a.slug == wanted, lambda a: a.title.lower() == wanted, lambda a: a.slug == s):
            hits = [a for a in apps if test(a)]
            if hits:
                return hits
        return []

    @staticmethod
    def _words(text: str) -> set[str]:
        """The words that tell apps apart ("my habit trackers" -> {habit, tracker})."""
        return {w[:-1] if len(w) > 3 and w.endswith("s") else w
                for w in re.findall(r"[a-z0-9]+", (text or "").lower())} - _FILLER

    def find(self, name: str) -> Optional[AppInfo]:
        """The app a request names ("the habit tracker", "habit-tracker"): exact slug, then exact title, else the
        best word overlap (a tie goes to the newest). For a change, which keeps the old page as a version; a
        delete or an undo goes through ``resolve``."""
        apps = self.list()
        exact = self._exact(apps, name)
        if exact:
            return exact[0]
        words = self._words(name)
        scored = [(len(words & self._words(a.title + " " + a.slug)), a) for a in apps]
        scored = [x for x in scored if x[0] > 0]
        return max(scored, key=lambda x: x[0])[1] if scored else None

    def resolve(self, name: str) -> tuple[Optional[AppInfo], list[AppInfo]]:
        """The one app ``name`` surely means, for a delete, undo or rename: an exact slug or title, or the only
        app whose name holds every word asked for. Else (None, the apps it might mean), so the owner is asked
        which; nothing is picked by a guess."""
        return self.pick(self.list(), name)

    @classmethod
    def pick(cls, apps: list[AppInfo], name: str) -> tuple[Optional[AppInfo], list[AppInfo]]:
        """``resolve`` over any list of apps (the trash's, for a restore)."""
        exact = cls._exact(apps, name)
        if len(exact) == 1:
            return exact[0], []
        if exact:
            return None, exact
        words = cls._words(name)
        if not words:
            return None, []
        full = [a for a in apps if words <= cls._words(a.title + " " + a.slug)]
        if len(full) == 1:
            return full[0], []
        return None, full or [a for a in apps if words & cls._words(a.title + " " + a.slug)]

    def save(self, html: str, request: str, slug: str = "",
             journeys: Optional[list[jev_verify.Journey]] = None,
             build: Optional[dict[str, Any]] = None) -> AppInfo:
        """Keep ``html`` as the app ``slug`` (a new app when empty), with its ``journeys`` (None: this page has
        none). The page it replaces becomes the newest version with its journeys (at most MAX_VERSIONS are
        kept); the title follows the page's <title> unless the owner renamed the app. Each save is the app's
        next version number (``meta["version"]``); ``build`` is how the build that made the page went
        (``build_record``), kept with that number for the app's change chat (``thread``)."""
        now = _dt.datetime.now().isoformat(timespec="seconds")
        if not slug:
            base = slugify(title_of(html, fallback=request[:40] or "App"))
            slug, n = base, 2
            while (self.root / slug).exists():
                slug, n = f"{base}-{n}"[:48], n + 1
        d = self._dir(slug)
        if d is None:
            raise ValueError("bad app name")
        d.mkdir(parents=True, exist_ok=True)
        meta = self._meta(d)
        # The new page is written in full before the live one moves: a disk that fills up, or any other failed
        # write, leaves the app as it was instead of an app with no page (which would vanish from the list).
        # Not files.write_text: the old page is put away between the write and the rename, and comes back if it fails.
        tmp, live = d / "index.tmp", d / "index.html"
        try:
            tmp.write_text(html)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        kept: Optional[Path] = None
        if live.is_file():
            versions = self._versions(d)
            (d / "versions").mkdir(exist_ok=True)
            n = int(versions[-1].stem) + 1 if versions else 1
            kept = d / "versions" / f"{n}.html"
            live.replace(kept)
            if (d / "journeys.json").is_file():
                (d / "journeys.json").replace(self._journeys_of(kept))
            # which shape of data that page was written for: an undo to it can then warn (AppInfo.undo_warning)
            seen = meta.get("data_v") if isinstance(meta.get("data_v"), dict) else {}
            meta["data_v"] = {**seen, str(n): self._data_v(d)}
        try:
            tmp.replace(live)
        except BaseException:
            if kept is not None:
                kept.replace(live)                         # the page that was there comes back
                if self._journeys_of(kept).is_file():
                    self._journeys_of(kept).replace(d / "journeys.json")
            tmp.unlink(missing_ok=True)
            raise
        if journeys:
            files.write_text(d / "journeys.json",
                             json.dumps(jev_verify.journeys_json(journeys), ensure_ascii=False, indent=1))
        else:
            (d / "journeys.json").unlink(missing_ok=True)
        for old in self._versions(d)[:-MAX_VERSIONS]:
            old.unlink()
            self._journeys_of(old).unlink(missing_ok=True)
        if isinstance(meta.get("data_v"), dict):
            names = {p.stem for p in self._versions(d)}
            meta["data_v"] = {k: v for k, v in meta["data_v"].items() if k in names and isinstance(v, int)}
        before = list(meta.get("requests", []))
        # An app from before version numbers counts its earlier builds (every request but an undo) as versions.
        version = (meta["version"] if isinstance(meta.get("version"), int)
                   else sum(1 for r in before if isinstance(r, dict) and r.get("text") != UNDO_REQUEST)) + 1
        n = self._next(meta)
        requests = before + [{"at": now, "text": request[:500], "n": n}]
        meta.update({"created": meta.get("created", now), "updated": now, "requests": requests[-MAX_REQUESTS:],
                     "version": version})
        if build is not None:
            self._add_build(meta, {**build, "at": now, "request": request[:500], "version": version, "n": n})
        self._describe(meta, html, request)
        self._write_meta(d, meta)
        info = self.info(slug)
        assert info is not None
        return info

    @staticmethod
    def _next(meta: dict[str, Any]) -> int:
        """The next number in the app's own order of events (``meta["seq"]``): two builds in the same second (a
        change that failed at once, then its retry) still show in the order they happened."""
        seq = meta.get("seq") if isinstance(meta.get("seq"), int) else 0
        meta["seq"] = seq + 1
        return seq + 1

    @staticmethod
    def _add_build(meta: dict[str, Any], record: dict[str, Any]) -> None:
        builds = [b for b in meta.get("builds", []) if isinstance(b, dict)]
        meta["builds"] = (builds + [record])[-MAX_BUILDS:]

    def record_build(self, slug: str, request: str, build: dict[str, Any]) -> None:
        """A build of an existing app that did not save a page (Claude failed, or nothing it wrote was usable):
        kept for the app's change chat, so a change that cost money and did nothing still shows there. It is
        not added to the requests, which tell the next build what the app was asked to do. KeyError when the
        app is gone."""
        d = self._app_dir(slug)
        meta = self._meta(d)
        self._add_build(meta, {**build, "at": _dt.datetime.now().isoformat(timespec="seconds"),
                               "request": request[:500], "n": self._next(meta)})
        self._write_meta(d, meta)

    def thread(self, slug: str) -> list[dict[str, Any]]:
        """The app's change chat, oldest first: every request (``kind`` "request", or "undo"), each with how its
        build went (``result``: build_record's fields plus ``version``) when that was recorded, and the builds
        that saved nothing. A request from before results were recorded has ``result`` None. KeyError when the
        app is gone."""
        meta = self._meta(self._app_dir(slug))
        builds = [b for b in meta.get("builds", []) if isinstance(b, dict)]
        order = lambda x: x.get("n") if isinstance(x.get("n"), int) else 0      # noqa: E731 — 0: from before "n"
        # a saved build and its request carry the same number (AppStore.save writes both at once)
        saved = {order(b): b for b in builds if b.get("ok") and order(b)}
        items: list[tuple[tuple[str, int], dict[str, Any]]] = []
        for r in meta.get("requests", []):
            if not isinstance(r, dict):
                continue
            at, text = str(r.get("at", "")), str(r.get("text", ""))
            b = saved.pop(order(r), None) if order(r) else None
            items.append(((at, order(r)), {"at": at, "text": text,
                                           "kind": "undo" if text == UNDO_REQUEST else "request",
                                           "result": _result(b) if b is not None else None}))
        for b in builds:
            # a failed build, or a saved one whose request was trimmed off the (shorter-lived) request list
            if not b.get("ok") or order(b) in saved:
                at = str(b.get("at", ""))
                items.append(((at, order(b)), {"at": at, "text": str(b.get("request", "")), "kind": "request",
                                               "result": _result(b)}))
        return [item for _, item in sorted(items, key=lambda x: x[0])]

    def _describe(self, meta: dict[str, Any], html: str, request: str = "") -> None:
        if not meta.get("renamed"):
            meta["title"] = title_of(html, fallback=meta.get("title") or request[:40] or "App")
        meta["icon"] = icon_of(html) or meta.get("icon", "")
        meta["description"] = description_of(html) or meta.get("description", "")

    def rename(self, slug: str, title: str) -> AppInfo:
        """The owner's name for the app: kept through later changes. The slug (its address) stays."""
        d = self._app_dir(slug)
        title = _clean(title, 60)
        if not title:
            raise ValueError("an app needs a name")
        meta = self._meta(d)
        meta.update({"title": title, "renamed": True})
        self._write_meta(d, meta)
        info = self.info(slug)
        assert info is not None
        return info

    def revert(self, slug: str) -> AppInfo:
        """Undo the last change: the newest earlier version becomes the app again, and leaves the versions. The
        page it replaces is not kept (undo is a pop). KeyError when there is nothing to go back to."""
        d = self._app_dir(slug)
        versions = self._versions(d)
        if not versions:
            raise KeyError(f"{slug} has no earlier version")
        versions[-1].replace(d / "index.html")
        if self._journeys_of(versions[-1]).is_file():
            self._journeys_of(versions[-1]).replace(d / "journeys.json")
        else:
            (d / "journeys.json").unlink(missing_ok=True)       # that page was built before journeys
        html = (d / "index.html").read_text()
        meta = self._meta(d)
        if isinstance(meta.get("data_v"), dict):
            meta["data_v"].pop(versions[-1].stem, None)
        meta["updated"] = _dt.datetime.now().isoformat(timespec="seconds")
        meta["icon"] = meta["description"] = ""
        self._describe(meta, html)
        meta["requests"] = list(meta.get("requests", [])) + [{"at": meta["updated"], "text": UNDO_REQUEST,
                                                               "n": self._next(meta)}]
        self._write_meta(d, meta)
        info = self.info(slug)
        assert info is not None
        return info

    def delete(self, slug: str) -> None:
        """Move the whole app (page, data, versions) to ``<root>/.trash/<slug>-<stamp>/``: out of the list, never
        erased, so a regretted delete can be undone (``restore``)."""
        d = self._app_dir(slug)
        trash = self.root / TRASH
        trash.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        target, n = trash / f"{slug}-{stamp}", 2
        while target.exists():
            target, n = trash / f"{slug}-{stamp}-{n}", n + 1
        shutil.move(str(d), str(target))

    def trashed(self) -> list[AppInfo]:
        """Deleted apps that can come back, the most recently deleted first; one per slug (its newest delete)."""
        trash = self.root / TRASH
        found: dict[str, tuple[str, AppInfo]] = {}
        for d in (trash.iterdir() if trash.is_dir() else ()):
            m = _TRASHED_RE.match(d.name)
            if not m or d.is_symlink() or not (d / "index.html").is_file():
                continue
            meta = self._meta(d)
            info = AppInfo(m.group(1), str(meta.get("title") or m.group(1)), str(meta.get("created", "")),
                           str(meta.get("updated", "")), icon=str(meta.get("icon", "")),
                           description=str(meta.get("description", "")))
            key = m.group(2) + d.name                  # when it was deleted, then the -2 of a second delete
            if m.group(1) not in found or key > found[m.group(1)][0]:
                found[m.group(1)] = (key, info)
        return [info for _, info in sorted(found.values(), key=lambda x: x[0], reverse=True)]

    def restore(self, slug: str) -> AppInfo:
        """Bring the newest deleted copy of ``slug`` back from the trash. KeyError when there is none,
        FileExistsError when a live app has that address now (a new app took the name)."""
        if self._dir(slug) is None:
            raise KeyError(slug)
        trash = self.root / TRASH
        copies = sorted((d for d in (trash.iterdir() if trash.is_dir() else ())
                         if (m := _TRASHED_RE.match(d.name)) and m.group(1) == slug and not d.is_symlink()
                         and (d / "index.html").is_file()), key=lambda d: d.name)
        if not copies:
            raise KeyError(slug)
        if (self.root / slug).exists():
            raise FileExistsError(slug)
        shutil.move(str(copies[-1]), str(self.root / slug))
        info = self.info(slug)
        if info is None:
            raise KeyError(slug)
        return info

    def load_data(self, slug: str) -> Any:
        d = self._app_dir(slug)
        return files.read_json(d / "data.json")

    def save_data(self, slug: str, value: Any) -> int:
        d = self._app_dir(slug)
        raw = json.dumps(value)
        if len(raw.encode()) > MAX_DATA_BYTES:
            raise ValueError("too large")
        files.write_text(d / "data.json", raw)
        return len(raw)
