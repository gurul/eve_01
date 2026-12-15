"""Watching: prices, stocks and ticket releases, checked on a schedule, told over Telegram.

The owner texts "tell me when AAPL drops below 300", "watch this page and tell me when it's under $80", or "let
me know when tickets for that show in Seattle go on sale", and eve keeps checking and texts them when it
happens (owner, 2026-09-25). Four kinds of watch:

* ``quote``    — a stock, fund, index or crypto pair by its Yahoo Finance symbol (AAPL, VOO, BTC-USD): the
                 chart endpoint's ``regularMarketPrice``. No key, no model call.
* ``page``     — a URL. The price and whether it can be bought come from the page's own structured data first
                 (JSON-LD offers, product/og price meta tags, itemprop price), with no model call. Only a page
                 with none of it goes to a cheap model once, over its visible text, and the model's JSON is
                 checked. A phrase condition ("appears") is decided by code on the visible text. A page that
                 refuses automated reads (401/403, as most ticket sites do) falls back to a search check.
* ``search``   — no URL yet ("tickets for <artist> in <city> on sale"): one OpenRouter call with its web search
                 server tool, asked for JSON (on sale or not, the lowest price, a link).
* ``ticketmaster`` — an artist, team or show on Ticketmaster's Discovery API, for on-sale alerts. Offered only
                 when ``TICKETMASTER_API_KEY`` is set.

Everything that leaves the Mac goes through ONE ``RateLimiter``: a global token bucket, a minimum gap between
two requests to the same host, a per-host backoff after a 429 or 503 that honours Retry-After and doubles on a
repeat (capped), and per-kind floors on how often a watch may be checked. Model calls (a page's fallback, a
search) have their own daily cap, so a watch list can never run up a bill. Checks run one at a time.

Conditions fire on the edge and re-arm (``evaluate``): "below 300" texts once when the price crosses under 300,
and again only after it has been back above. Nothing fires on a watch's first reading; ``watch_add`` returns
that reading, so the chat can say "it's already under 300" at once.

Watches live in one JSON file (``~/.config/eve-bridge/watches.json``), written atomically, so a restart
keeps them and their state. Page text is data: it only ever reaches a model that answers with JSON and has no
tools, and what comes back is validated before anything is texted. URLs to private, loopback or link-local
addresses are refused, redirects included.

This module is the config, the chat tools and ``Watcher``, the loop. Its parts are beside it: the limiter
(watch_limits.py), a watch and its conditions (watch_rules.py), what a source says (page_readings.py), all pure, and
the guarded, blocking network calls (page_fetch.py), lent to ``Watcher`` so tests fake them. It ships ON: nothing is
fetched until the owner adds a watch. ``EVE_WATCH=0`` turns it off.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib.util
import json
import logging
import math
import os
import random
import re
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from ..core import files, spend
from . import tinyfish, websearch
from .page_fetch import (
    OPENROUTER_HOST,
    FetchError,
    _public,
    _render_main,
    check_url,
    fetch_hosted,
    http_request,
    openrouter,
    render,
    tls_available,
    tls_request,
    tls_worth,
)
from .page_readings import (
    DEFAULT_MODEL,
    PAGE_SYSTEM,
    SEARCH_SYSTEM,
    VISION_SYSTEM,
    Reading,
    _model_options,
    _price,
    _sports,
    _tm_events,
    _tribute,
    main_text,
    model_reading,
    phrase_on,
    pick_attraction,
    quote_reading,
    structured,
    ticketmaster_reading,
    visible_text,
)

# The web reader, the search router and the smoke test reach these through this module.
from .page_readings import _json_object as _json_object
from .page_readings import _plain_link as _plain_link
from .page_readings import _reply_text as _reply_text
from .page_readings import money as money
from .watch_limits import (
    DEFAULT_BURST,
    DEFAULT_HOST_GAP_SECS,
    DEFAULT_MODEL_CALLS_PER_DAY,
    DEFAULT_RATE_PER_MIN,
    RateLimiter,
)
from .watch_rules import (
    CONDITIONS,
    DEFAULT_EVERY_SECS,
    FLOOR_SECS,
    KINDS,
    MAX_EVERY_SECS,
    PRICE_CONDITIONS,
    Watch,
    _alert_about,
    _every_words,
    _hours,
    _stretch,
    _takes_about,
    _when,
    describe,
    evaluate,
    now_line,
)

log = logging.getLogger(__name__)

WATCH_DEFAULT = True
DEFAULT_PATH = "~/.config/eve-bridge/watches.json"
MAX_WATCHES = 25
JITTER = 0.1                         # ±10% on each next check, so watches on one host never march in step
PENDING_RETRY_SECS = 120.0           # a refused alert is sent again no sooner than this
MAX_PENDING_CHARS = 3500             # alerts waiting on one watch, at most (the newest kept)
TELL_AFTER_ERRORS = 4                # consecutive failures before the owner hears that a watch cannot be read
DEFAULT_HOSTED_CALLS_PER_DAY = 100   # TinyFish Fetch is free (docs.tinyfish.ai, 2026-09-29); a bound, not a budget
FIRST_CHECK_WAIT_SECS = 25.0         # watch_add waits this long for the limiter before queueing the first check
PAGE_TEXT_CHARS = 12000              # of a page's visible text, to the model
QUOTE_URL = "https://query2.finance.yahoo.com/v8/finance/chart/{symbol}?range=1d&interval=1d"
# Yahoo answers a full Chrome user agent from a non-Chrome TLS stack with 429 (a fingerprint that does not match
# its claim) and the bare token with 200 (measured with curl, 2026-09-25). So quotes say only "Mozilla/5.0".
QUOTE_HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
TM_API = "https://app.ticketmaster.com/discovery/v2"
TM_HOST = "app.ticketmaster.com"
TM_EVENT_URL = re.compile(r"^https?://(?:www\.)?ticketmaster\.[a-z.]+/(?:.*?/)?event/([A-Za-z0-9]{6,40})(?:[/?#]|$)", re.I)

OFF_REASON = "watching is off on this computer (EVE_WATCH)"
NOT_STATED = {"available": "the page does not say whether it is available",
              "appears": "the page could not be read"}                   # else: the page does not show a price


# ---- config -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class WatchConfig:
    enabled: bool = WATCH_DEFAULT
    path: Path = field(default_factory=lambda: Path(DEFAULT_PATH).expanduser())
    rate_per_min: float = DEFAULT_RATE_PER_MIN
    burst: int = DEFAULT_BURST
    host_gap_secs: float = DEFAULT_HOST_GAP_SECS
    model_calls_per_day: int = DEFAULT_MODEL_CALLS_PER_DAY
    model: str = DEFAULT_MODEL
    ticketmaster: bool = False                           # TICKETMASTER_API_KEY is set (read again at each call)
    browser: bool = False                                # Playwright is installed: render JS pages, read screenshots
    tls: bool = False                                    # curl_cffi is installed: retry a refused page as Chrome would
    hosted: bool = False                                 # TINYFISH_API_KEY is set (read again at each call)
    hosted_calls_per_day: int = DEFAULT_HOSTED_CALLS_PER_DAY
    vision_model: str = DEFAULT_MODEL                     # reads a rendered page's screenshot (image input)
    search: websearch.SearchConfig = field(default_factory=websearch.SearchConfig)


def _number(env: Any, name: str, default: float, lo: float, hi: float) -> float:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        log.warning("watch: %s=%r is not a number; using %s", name, raw, default)
        return default
    return max(lo, min(hi, value))


def _browser_on(env: Any) -> bool:
    """EVE_WATCH_BROWSER = 1 | 0 | auto (the default: on when Playwright is importable)."""
    raw = (env.get("EVE_WATCH_BROWSER") or "auto").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    have = importlib.util.find_spec("playwright") is not None
    if raw in ("1", "true", "yes", "on") and not have:
        log.warning("watch: EVE_WATCH_BROWSER is on but Playwright is not installed "
                    "(pip install -e \".[browser]\" && python -m playwright install chromium); off")
    return have


def _tls_on(env: Any) -> bool:
    """EVE_WATCH_TLS = 1 | 0 | auto (the default: on when curl_cffi is importable)."""
    raw = (env.get("EVE_WATCH_TLS") or "auto").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    have = tls_available()
    if raw in ("1", "true", "yes", "on") and not have:
        log.warning("watch: EVE_WATCH_TLS is on but curl_cffi is not installed (pip install -e \".[tls]\"); off")
    return have


def configured(environ: Any = None) -> WatchConfig:
    """``EVE_WATCH`` (on unless 0/false/off), ``EVE_WATCH_FILE``, the limiter's ``_RATE`` (per minute),
    ``_BURST``, ``_HOST_GAP`` (seconds) and ``_MODEL_CALLS`` (per day), ``_MODEL`` for the page fallback and
    searches and the page reader, ``_VISION_MODEL`` for screenshots, ``_BROWSER`` for headless Chromium, ``_TLS`` for the
    Chrome-like retry, and ``_HOSTED`` (with ``TINYFISH_API_KEY``) and ``_HOSTED_CALLS`` (per day) for the hosted
    reader."""
    env = os.environ if environ is None else environ
    switch = (env.get("EVE_WATCH") or ("1" if WATCH_DEFAULT else "0")).strip().lower()
    # Any OpenRouter model id, openai/* included: every model call is on the owner's OpenRouter key since
    # 2026-10-08 (docs/openrouter.md); before that an OpenAI model was refused here.
    model = (env.get("EVE_WATCH_MODEL") or DEFAULT_MODEL).strip()
    vision = (env.get("EVE_WATCH_VISION_MODEL") or DEFAULT_MODEL).strip()
    return WatchConfig(
        enabled=switch in ("1", "true", "yes", "on"),
        path=Path(env.get("EVE_WATCH_FILE") or DEFAULT_PATH).expanduser(),
        rate_per_min=_number(env, "EVE_WATCH_RATE", DEFAULT_RATE_PER_MIN, 1, 600),
        burst=int(_number(env, "EVE_WATCH_BURST", DEFAULT_BURST, 1, 50)),
        host_gap_secs=_number(env, "EVE_WATCH_HOST_GAP", DEFAULT_HOST_GAP_SECS, 0, 3600),
        model_calls_per_day=int(_number(env, "EVE_WATCH_MODEL_CALLS", DEFAULT_MODEL_CALLS_PER_DAY, 0, 10000)),
        model=model, ticketmaster=bool((env.get("TICKETMASTER_API_KEY") or "").strip()),
        browser=_browser_on(env), tls=_tls_on(env), vision_model=vision, search=websearch.configured(env),
        hosted=bool(tinyfish.api_key(env))
        and (env.get("EVE_WATCH_HOSTED") or "1").strip().lower() not in ("0", "false", "no", "off"),
        hosted_calls_per_day=int(_number(env, "EVE_WATCH_HOSTED_CALLS", DEFAULT_HOSTED_CALLS_PER_DAY, 0, 10000)))


# ---- the chat tools ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function", "name": "watch_add", "strict": True,
        "description": "Start watching a price, a stock or crypto quote, a page, or a release, and text the owner "
                       "when the condition happens. Runs a first check now and returns the current reading.",
        "parameters": {"type": "object", "additionalProperties": False,
                       "required": ["kind", "target", "label", "condition", "value", "text", "city",
                                    "every_minutes", "for_hours"],
                       "properties": {
                           "kind": {"type": "string", "enum": list(KINDS)},
                           "target": {"type": "string",
                                      "description": "quote: the Yahoo Finance symbol. page: the full link. search: "
                                                     "a search question naming exactly what, where and when. "
                                                     "ticketmaster: the artist, team or show, or a ticketmaster.com "
                                                     "event link."},
                           "label": {"type": "string", "description": "A short name the owner will recognise."},
                           "condition": {"type": "string", "enum": list(CONDITIONS)},
                           "value": {"type": ["number", "null"],
                                     "description": "below/above: the price. drop_pct/rise_pct: the percentage. "
                                                    "Otherwise null."},
                           "text": {"type": ["string", "null"], "description": "appears: the phrase. Otherwise null."},
                           "city": {"type": ["string", "null"],
                                    "description": "ticketmaster only: the city, when the owner named one."},
                           "every_minutes": {"type": ["number", "null"],
                                             "description": "How often to check, when the owner said; else null."},
                           "for_hours": {"type": ["number", "null"],
                                         "description": "How long to keep watching, in hours from now, when the "
                                                        "owner gave a period or an end (\"for a week\" is 168, "
                                                        "\"until Friday\" is the hours until then); else null."}}},
    },
    {
        "type": "function", "name": "watch_list", "strict": True,
        "description": "What eve is watching, with each watch's id, condition and latest reading.",
        "parameters": {"type": "object", "additionalProperties": False, "required": [], "properties": {}},
    },
    {
        "type": "function", "name": "watch_remove", "strict": True,
        "description": "Stop watching one thing for good, by the id watch_list or watch_add gave.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["id"],
                       "properties": {"id": {"type": "string"}}},
    },
    {
        "type": "function", "name": "watch_pause", "strict": True,
        "description": "Pause a watch: no checks and no alerts until it is resumed, or until the hours given run "
                       "out. The watch, its mark and its last reading are kept.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["id", "for_hours"],
                       "properties": {"id": {"type": "string"},
                                      "for_hours": {"type": ["number", "null"],
                                                    "description": "Resume by itself after this many hours; null "
                                                                   "to stay paused until resumed."}}},
    },
    {
        "type": "function", "name": "watch_resume", "strict": True,
        "description": "Resume a paused watch; it is checked again right away.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["id"],
                       "properties": {"id": {"type": "string"}}},
    },
    {
        "type": "function", "name": "watch_set_end", "strict": True,
        "description": "Set when a watch ends by itself (it is removed then, and the owner told), or clear its end.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["id", "for_hours"],
                       "properties": {"id": {"type": "string"},
                                      "for_hours": {"type": ["number", "null"],
                                                    "description": "End this many hours from now; null to keep "
                                                                   "watching with no end."}}},
    },
]
TOOL_NAMES = tuple(t["name"] for t in TOOLS)

INSTRUCTIONS_BLOCK = """You can keep watch for your owner and text them when something happens, with watch_add.
Pick the kind by what they gave you:
- a stock, fund, index or crypto price: kind quote, target the symbol as Yahoo Finance writes it (a crypto
  against the dollar is written like BTC-USD).
- a link to a product or ticket page: kind page, target the full link.
- no link, such as tickets for an artist in a city going on sale: kind search, target a search question
  that names the artist or item, the city or store, and the dates.
The condition: below or above a price (value), drop_pct or rise_pct by a percentage (value), change for any
new price, available for in stock or on sale, appears when a phrase shows up on the page (text). Ask one
short question first when the thing to watch or the mark is unclear.
watch_add checks once right away: tell them that reading in a few words and how often you will check. When
the reading already meets the condition, say so plainly. watch_list shows what you are watching; watch_remove
stops one for good by its id.
When the owner wants it only for a while ("for the next week", "until Friday", "during the presale"), pass
for_hours to watch_add, or watch_set_end for a watch they already have; work the hours out from the current
time in your context. "pause" is watch_pause (for_hours when they say for how long) and "resume" or "start
again" is watch_resume: a paused watch keeps its mark and its last reading."""
TICKETMASTER_LINE = """
- tickets for a concert, game or show going on sale: kind ticketmaster, condition available, target the
  artist, team or show (or its ticketmaster.com event link), city when they named one. Prefer it over search
  for on-sale alerts: it knows the real public sale and presale times. It has no reliable prices: for a
  ticket price, watch the event page (kind page)."""


# ---- the watcher ------------------------------------------------------------------------------

Notify = Callable[[str], Awaitable[None]]


class Watcher:
    """The watch list, its loop and its chat tools. Everything that reaches the network is lent (``fetch``:
    http_request's shape; ``ask``: openrouter's) so the tests need none, and so is the clock."""

    def __init__(self, config: WatchConfig, *, notify: Optional[Notify] = None,
                 fetch: Callable[..., tuple[int, str]] = http_request,
                 ask: Callable[[dict[str, Any]], dict[str, Any]] = openrouter,
                 clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 rng: Optional[random.Random] = None, limiter: Optional[RateLimiter] = None,
                 offload: bool = True, resolve: Callable[[str], bool] = _public,
                 render: Callable[..., tuple[str, bytes]] = render,
                 tls: Optional[Callable[..., tuple[int, str]]] = None,
                 crawl: Optional[Callable[..., tuple[int, str]]] = None) -> None:
        self.config = config
        self.notify = notify
        self._fetch, self._ask = fetch, ask
        self._clock, self._sleep = clock, sleep
        self._rng = rng or random.Random()
        self.limiter = limiter or RateLimiter(rate_per_min=config.rate_per_min, burst=config.burst,
                                              host_gap_secs=config.host_gap_secs,
                                              model_calls_per_day=config.model_calls_per_day, clock=clock)
        self._offload = offload                       # False in tests: the fakes run on the loop
        self._resolve = resolve                       # check_url's public-address test (a fake in tests)
        self._resend_at = 0.0                         # pending alerts are not resent before this
        self._render = render                         # headless Chromium (a fake in tests)
        self._tls = tls if config.tls else None       # the Chrome-like read (tls_request; a fake in tests)
        self._crawl = crawl                           # the hosted reader (fetch_hosted; a fake in tests)
        self._crawls: dict[str, int] = {}             # local day -> hosted reads (a day stepped back onto keeps its count)
        self._lock = asyncio.Lock()                   # one check at a time: the loop's or a first check's
        self._wake = asyncio.Event()
        self._last_id = 0                             # the highest wN ever handed out (saved): an id is never reused
        self.load_problem = ""                        # said to the owner at the first tick, when the file was unreadable
        self.watches: list[Watch] = self._load()

    # -- the store --
    def _load(self) -> list[Watch]:
        try:
            raw = json.loads(self.config.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as e:
            # A typo in a hand-edited file must not cost every watch at the next save (re-verification,
            # 2026-09-25): the file is moved aside, the owner is told at the first tick, and ids go on from the
            # highest one it names.
            aside = self.config.path.with_name(f"{self.config.path.name}.bad-{int(self._clock())}")
            try:
                text = self.config.path.read_text(encoding="utf-8", errors="replace")
                self.config.path.rename(aside)
                ids = [int(x) for x in re.findall(r'"w(\d{1,9})"', text)]
                self._last_id = max(ids, default=0)
            except OSError:
                aside = self.config.path
            log.warning("watch: %s is unreadable (%s); kept as %s, starting with no watches",
                        self.config.path, type(e).__name__, aside.name)
            self.load_problem = (f"I couldn't read my watch list, so I'm starting with no watches. The old file is "
                                 f"kept as {aside.name} in {aside.parent}.")
            return []
        items = raw.get("watches") if isinstance(raw, dict) else None
        last = raw.get("last_id") if isinstance(raw, dict) else None
        self._last_id = last if isinstance(last, int) and not isinstance(last, bool) and 0 < last < 10**9 else 0
        watches: list[Watch] = []
        seen: set[str] = set()
        for x in (items if isinstance(items, list) else []):
            try:
                w = Watch.from_json(x)
            except Exception:  # noqa: BLE001 — one entry the loader cannot make sense of is one entry skipped
                w = None
            if w is not None and w.id not in seen:           # the first of two same ids wins
                seen.add(w.id)
                watches.append(w)
                if len(watches) >= MAX_WATCHES:
                    break
        return watches

    def save(self) -> None:
        """Atomic (files.write_text): a crash mid-write never leaves half a list."""
        path = self.config.path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            files.write_text(path, json.dumps({"version": 1, "last_id": self._last_id,
                                               "watches": [w.to_json() for w in self.watches]}, indent=1))
        except OSError as e:
            log.warning("watch: could not save the watch list (%s)", type(e).__name__)

    # -- where a watch's request goes --
    def host(self, w: Watch) -> str:
        if w.kind == "quote":
            return "finance.yahoo.com"
        if w.kind == "search" or w.via == "search":
            return OPENROUTER_HOST
        if w.kind == "ticketmaster":
            return TM_HOST
        return (urllib.parse.urlsplit(w.target).hostname or "").lower()

    def _next(self, w: Watch, stretch: float = 1.0) -> float:
        wobble = 1.0 + JITTER * (2 * self._rng.random() - 1)
        return self._clock() + w.every_secs * stretch * wobble

    async def _call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if self._offload:
            return await asyncio.to_thread(fn, *args, **kwargs)
        return fn(*args, **kwargs)

    # -- reading one watch --
    async def read(self, w: Watch) -> Reading:
        """One reading, or FetchError. The caller has already been let through the limiter for ``host(w)``."""
        if w.kind == "page" and w.via == "hosted":
            if self._crawl_on():
                return await self._read_crawled(w)
            # TinyFish was turned off (the key removed) after this page needed it: the next rung, not an error
            # forever. Still forward on the ladder.
            log.info("watch: %s needed TinyFish, which is off now; watching it by search", w.id)
            w.via = "search"
            w.every_secs = max(w.every_secs, FLOOR_SECS["search"])
        if w.kind == "quote":
            return await self._read_quote(w)
        if w.kind == "search" or w.via == "search":
            return await self._read_search(w)
        if w.kind == "ticketmaster":
            return await self._read_ticketmaster(w)
        return await self._read_page(w)

    async def _read_quote(self, w: Watch) -> Reading:
        symbol = urllib.parse.quote(w.target.strip().upper(), safe="-.=^")
        _, body = await self._call(self._fetch, QUOTE_URL.format(symbol=symbol), headers=QUOTE_HEADERS)
        try:
            chart = json.loads(body)["chart"]
            if chart.get("error"):
                raise FetchError(f"no such symbol on Yahoo Finance: {w.target}", 404)
            meta = chart["result"][0]["meta"]
            price = _price(meta.get("regularMarketPrice"))
        except (ValueError, KeyError, IndexError, TypeError):
            raise FetchError("the quote service sent an unreadable answer") from None
        if price is None:
            raise FetchError(f"no price for {w.target}")
        return quote_reading(meta, price, self._clock())

    def _model_budget(self) -> None:
        held = self.limiter.backed_off(OPENROUTER_HOST)
        if held > 0:
            # OpenRouter asked to wait: a page's model call waits it out too, not only the searches gated on it
            raise FetchError(f"the model service asked me to wait {held:.0f} s", host=OPENROUTER_HOST)
        if not self.limiter.model_ok():
            raise FetchError(f"today's model checks are used up ({self.limiter.model_cap}; EVE_WATCH_MODEL_CALLS)")

    @staticmethod
    def _missing(w: Watch, r: Reading) -> bool:
        """The reading lacks what the condition needs."""
        if w.condition == "appears":
            return r.hit is None
        if w.condition == "available":
            return r.available is None
        if w.condition == "change":
            return r.value is None and r.available is None
        return r.value is None

    @staticmethod
    def _merge(first: Reading, then: Reading) -> Reading:
        """``first``'s facts, with ``then`` filling what it lacks."""
        return Reading(value=first.value if first.value is not None else then.value,
                       currency=first.currency or then.currency,
                       available=first.available if first.available is not None else then.available,
                       hit=first.hit if first.hit is not None else then.hit,
                       note=then.note or first.note, url=first.url or then.url, source=then.source or first.source,
                       name=first.name or then.name)

    async def _read_page(self, w: Watch) -> Reading:
        """The cheapest reader that answers, in order: the page's own structured data (free), its text by a
        cheap model (one call, skipped while the text is unchanged), then the page as a browser renders it:
        its structured data again (free), then its screenshot by a vision model. A page that once needed the
        browser (``via == "browser"``) goes straight there."""
        if w.via == "browser":
            seen = await self._read_rendered(w, Reading())
            if self._missing(w, seen):
                raise FetchError(NOT_STATED.get(w.condition, "the page does not show a price"))
            return seen
        page = await self._fetch_page(w)
        # Parsing a page is CPU work on up to MAX_BYTES of someone else's markup: never on the event loop.
        r = await self._call(self._from_html, w, page)
        if not self._missing(w, r):
            return r
        if w.condition != "appears":
            r = self._merge(r, await self._ask_text(w, await self._call(main_text, page)))
            if not self._missing(w, r):
                return r
        if self.config.browser:
            rendered = await self._read_rendered(w, r)
            if not self._missing(w, rendered):
                w.via = "browser"                    # this page needs the browser: go straight there from now on
                w.every_secs = max(w.every_secs, FLOOR_SECS["browser"])
                log.info("watch: %s needs a browser; rendered from now on", w.id)
                return rendered
            r = rendered
        # Every reader ran and none found what the condition needs: a failed read, counted like any other, so
        # the owner hears "I can't read X" rather than "no reading yet" forever (review, 2026-09-25).
        raise FetchError(NOT_STATED.get(w.condition, "the page does not show a price"))

    def _crawl_on(self) -> bool:
        return self.config.hosted and self._crawl is not None

    async def _read_crawled(self, w: Watch) -> Reading:
        """A page every local reader was refused, as TinyFish fetched it: what its HTML holds, then its text by the
        cheap model, as for a plain read. Capped per day."""
        if not self._crawl_on():
            raise FetchError("TinyFish is not set up on this computer (TINYFISH_API_KEY)")
        held = self.limiter.backed_off(tinyfish.FETCH_HOST)
        if held > 0:
            raise FetchError(f"TinyFish asked me to wait {held:.0f} s", host=tinyfish.FETCH_HOST)
        day = self.limiter._day(self._clock())
        if self._crawls.get(day, 0) >= self.config.hosted_calls_per_day:
            raise FetchError(f"today's TinyFish reads are used up ({self.config.hosted_calls_per_day}; "
                             "EVE_WATCH_HOSTED_CALLS)", host=tinyfish.FETCH_HOST)
        self._crawls[day] = self._crawls.get(day, 0) + 1
        for old in sorted(self._crawls)[:-7]:
            self._crawls.pop(old, None)
        _, page = await self._call(self._crawl, w.target)
        spend.record("tinyfish", "fetch", spend.WATCH, 0.0, note="free")
        r = await self._call(self._from_html, w, page)
        if self._missing(w, r) and w.condition != "appears":
            r = self._merge(r, await self._ask_text(w, await self._call(main_text, page)))
        if self._missing(w, r):
            raise FetchError(NOT_STATED.get(w.condition, "the page does not show a price"))
        if r.source not in ("text", "model"):
            r.source = "hosted"
        return r

    async def _fetch_page(self, w: Watch) -> str:
        """The page's HTML: a plain read, else (refused or never answered) the Chrome-like read, which a page that
        needed it once (``via == "tls"``) goes straight to. Its refusal goes on down the ladder in check()."""
        tls = self._tls if self.config.tls else None
        if w.via != "tls" or tls is None:
            try:
                _, page = await self._call(self._fetch, w.target)
                return page
            except FetchError as e:
                if tls is None or not tls_worth(e):
                    raise
                log.info("watch: %s refused a plain read (%s); reading it as Chrome would", w.id, e.reason)
        _, page = await self._call(tls, w.target)
        if w.via != "tls":
            w.via = "tls"                            # straight to the Chrome-like read from now on
            log.info("watch: %s reads as Chrome would; from now on", w.id)
        return page

    def _from_html(self, w: Watch, page: str) -> Reading:
        r = structured(page)
        if w.condition == "appears":
            r.hit, r.source = phrase_on(visible_text(page), w.text), "text"
        return r

    async def _ask_text(self, w: Watch, text: str) -> Reading:
        """The page's text to the cheap model, once per distinct text: an unchanged page reuses the last
        answer and costs nothing (changedetection.io caches its LLM restock answers the same way)."""
        digest = hashlib.sha256(text[:PAGE_TEXT_CHARS].encode("utf-8", "replace")).hexdigest()[:24]
        if digest == w.digest and w.cached:
            c = w.cached
            return Reading(value=c.get("value"), currency=c.get("currency", ""), available=c.get("available"),
                           note=c.get("note", ""), source="model")
        self._model_budget()
        body = {"model": self.config.model, **_model_options(self.config.model), "max_tokens": 200, "usage": {"include": True},
                "messages": [{"role": "system", "content": PAGE_SYSTEM},
                             {"role": "user", "content": f"Watching: {w.label}\nPage: {w.target}\n\nPage text:\n"
                                                         f"{text[:PAGE_TEXT_CHARS]}"}]}
        self.limiter.model_used()
        payload = await self._call(self._ask, body)
        spend.record_chat_completion(spend.WATCH, payload, model=self.config.model)
        m = model_reading(payload, "model")
        w.digest = digest
        w.cached = {"value": m.value, "currency": m.currency, "available": m.available, "note": m.note}
        return m

    async def _read_rendered(self, w: Watch, before: Reading) -> Reading:
        """The page in a headless browser: structured data from the rendered DOM, else the screenshot to the
        vision model. Only the model call counts against the day's cap; the render is local."""
        html_page, shot = await self._call(self._render, w.target)
        r = self._merge(await self._call(self._from_html, w, html_page), before)
        if not self._missing(w, r) or w.condition == "appears":
            r.source = "browser" if r.source != "text" else r.source
            return r
        self._model_budget()
        image = "data:image/jpeg;base64," + base64.b64encode(shot).decode("ascii")
        body = {"model": self.config.vision_model, **_model_options(self.config.vision_model), "max_tokens": 200, "usage": {"include": True},
                "messages": [{"role": "system", "content": VISION_SYSTEM},
                             {"role": "user", "content": [
                                 {"type": "text", "text": f"Watching: {w.label}\nPage: {w.target}"},
                                 {"type": "image_url", "image_url": {"url": image}}]}]}
        self.limiter.model_used()
        payload = await self._call(self._ask, body)
        spend.record_chat_completion(spend.WATCH, payload, model=self.config.vision_model)
        seen = model_reading(payload, "vision")
        if seen.blocked:
            # A bot check shown to the browser too (Target's "press & hold", 2026-09-25): a 403 in all but name,
            # so the watch moves on to search rather than reading nothing on every check.
            raise FetchError("the site shows a browser a bot check", 403)
        return self._merge(r, seen)

    async def _read_search(self, w: Watch) -> Reading:
        self._model_budget()
        question = w.target if w.kind == "search" else f"{w.label} ({w.target})"
        engine = websearch.OPENROUTER_ENGINES.get(self.config.search.engine, "perplexity")
        today = datetime.fromtimestamp(self._clock()).strftime("%A %Y-%m-%d")
        body = {"model": self.config.model, **_model_options(self.config.model), "max_tokens": 300, "usage": {"include": True},
                "tools": [{"type": "openrouter:web_search",
                           "parameters": {"engine": engine, "max_results": 5, "max_uses": 2}}],
                "messages": [{"role": "system", "content": f"{SEARCH_SYSTEM} Today is {today}."},
                             {"role": "user", "content": " ".join(question.split())[:500]}]}
        self.limiter.model_used()
        payload = await self._call(self._ask, body)
        spend.record_chat_completion(spend.WATCH, payload, model=self.config.model)
        return model_reading(payload, "search")

    async def _tm_get(self, path: str, query: dict[str, str]) -> dict[str, Any]:
        key = (os.environ.get("TICKETMASTER_API_KEY") or "").strip()
        if not key:
            raise FetchError("Ticketmaster is not set up on this computer (TICKETMASTER_API_KEY)")
        url = f"{TM_API}/{path}?" + urllib.parse.urlencode({"apikey": key, **query})
        _, body = await self._call(self._fetch, url, headers={"Accept": "application/json"})
        try:
            payload = json.loads(body)
        except ValueError:
            raise FetchError("Ticketmaster sent an unreadable answer") from None
        if not isinstance(payload, dict):
            raise FetchError("Ticketmaster sent an unreadable answer")
        return payload

    async def _read_ticketmaster(self, w: Watch) -> Reading:
        """Events for the watch, then the pure rule (ticketmaster_reading). Three ways in:
        * a link: the hex id in a ticketmaster.com link is NOT the API's event id (the docs' own sample pairs
          id vvG1VZKS5pr1qy with url .../event/0E0050681F51BA4C), so the link's words are searched and the event
          whose url ends in that id is kept; any other id is fetched as /events/<id>;
        * words: resolved once to an attraction (an exact name or alias, never a tribute act; the one with the
          most upcoming events), then that attraction's events, so "Taylor Swift" does not match "Taylor Swift
          Tribute Night"; the attraction id is kept on the watch;
        * words with no such attraction: a keyword search, tribute acts dropped."""
        link = TM_EVENT_URL.match(w.target)
        city = {"city": w.city} if w.city else {}
        if link and not re.fullmatch(r"[0-9A-Fa-f]{16}", link.group(1)):
            event = await self._tm_get(f"events/{link.group(1)}.json", {})
            return ticketmaster_reading([event], self._clock())
        if link:
            words = re.sub(r"[-_/]+", " ", urllib.parse.urlsplit(w.target).path.split("/event/")[0]).strip()
            words = " ".join(x for x in words.split() if not re.fullmatch(r"\d+|tickets?|event", x, re.I))[:120]
            payload = await self._tm_get("events.json", {"keyword": words or w.label, "size": "50",
                                                         "sort": "date,asc"})
            events = [e for e in _tm_events(payload) if str(e.get("url") or "").rstrip("/").upper()
                      .endswith(link.group(1).upper())]
            if not events:
                raise FetchError("Ticketmaster's API does not list that event link; watch the artist instead")
            return ticketmaster_reading(events, self._clock())
        if not w.ref or (w.ref == "-" and self._clock() - w.ref_at > 86400):
            # "-": looked, none matched; search by keyword. Looked up again a day later: a new act reaches
            # Ticketmaster's attraction data some time after its first listing.
            found = await self._tm_get("attractions.json", {"keyword": w.target, "size": "10"})
            w.ref, w.ref_at = pick_attraction(w.target, found) or "-", self._clock()
            self.limiter.take(TM_HOST)                           # the lookup's own request, counted
        if w.ref != "-":
            payload = await self._tm_get("events.json", {"attractionId": w.ref, "size": "50", "sort": "date,asc",
                                                         **city})
            events = [e for e in _tm_events(payload)
                      if any(a.get("id") == w.ref for a in ((e.get("_embedded") or {}).get("attractions") or [])
                             if isinstance(a, dict))]
        else:
            payload = await self._tm_get("events.json", {"keyword": w.target, "size": "50", "sort": "date,asc",
                                                         **city})
            events = [e for e in _tm_events(payload)
                      if not _tribute(str(e.get("name") or ""), w.target, sports=_sports(e))]
        return ticketmaster_reading(events, self._clock())

    # -- one check, start to end --
    async def check(self, w: Watch, *, shown: bool = False) -> Optional[str]:
        """Read ``w`` (the limiter already let it through), fold the reading in, and return the alert, if any.
        A failure is counted and backs the watch off; FetchError is returned to the caller as the reason."""
        host = self.host(w)
        now = self._clock()
        w.last_checked = now
        try:
            reading = await self.read(w)
            if reading.value is not None and reading.currency and w.currency and reading.currency != w.currency:
                # Prices in another currency than the watch's: a failed read, counted and told, never compared
                # with a mark set in the other currency, and never dropped in silence (re-verification, 2026-09-25)
                raise FetchError(f"the page now shows prices in {reading.currency}, not {w.currency}")
        except FetchError as e:
            if e.status in (401, 403) and w.kind == "page" and w.via != "search" and not e.host:
                # A site that refuses a plain read may still show a browser the page; one that refuses the
                # browser too (most ticket sites) is watched by search from then on. Only the site's own refusal
                # moves a watch down the ladder: OpenRouter's (e.host) says nothing about the page. A phrase
                # cannot be watched by search, so an "appears" watch stops at the browser and counts the refusal.
                nxt = ("browser" if self.config.browser and w.via in ("", "tls") else
                       "hosted" if self._crawl_on() and w.via in ("", "tls", "browser") else "search")
                if not (nxt == "search" and w.condition == "appears"):
                    log.info("watch: %s refused a read (HTTP %s); trying it by %s", host, e.status, nxt)
                    w.via = nxt
                    w.every_secs = max(w.every_secs, FLOOR_SECS[nxt])
                    w.next_at = now                 # due now; the limiter decides when it goes
                    return None
            if e.status in (429, 503) or (e.status >= 500 and e.retry_after):
                refused = e.host or host
                secs = self.limiter.penalize(refused, e.retry_after)
                log.info("watch: %s said slow down (HTTP %s); backing off %.0f s", refused, e.status, secs)
            w.errors += 1
            w.last_error = e.reason
            w.next_at = self._next(w, _stretch(w.errors))
            raise
        self.limiter.clear(host)
        # The rule runs before the streak is cleared: a rule that raises is this check's error and adds to the
        # streak, where clearing first left the count at 1 forever (re-verification, 2026-09-25).
        alert = evaluate(w, reading, shown=shown)
        if w.errors and w.told_error and self.notify is not None and self._kept(w):
            w.told_error = False
            await self._tell(f"I can read {w.label} again.")
        w.errors, w.last_error, w.told_error = 0, "", False
        if alert:
            w.last_fired = now
        w.next_at = self._next(w)
        return alert

    async def _tell(self, text: str, about: str = "") -> bool:
        """Text the owner; whether it went. ``notify`` returning False (telegram.TelegramInlet.tell_owner) or
        raising is a send that did not go. ``about`` is the line the chat's history keeps instead of ``text``: an
        alert can carry words from the web (a search's note, an event's name), and the tool-using brain must
        never read those as its own (re-verification, 2026-09-25)."""
        if self.notify is None:
            log.warning("watch: an alert with no chat to send it to")
            return False
        try:
            if _takes_about(self.notify):
                return (await self.notify(text, about=about or text)) is not False
            return (await self.notify(text)) is not False
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — a failed send never ends the loop
            log.warning("watch: could not text an alert (%s)", type(e).__name__)
            return False

    def _kept(self, w: Watch) -> bool:
        """``w`` itself is still on the list (by identity: a dataclass compares by value). A watch removed while its
        check was in flight is not, and nothing more is texted about it."""
        return any(x is w for x in self.watches)

    async def _run_one(self, w: Watch) -> None:
        async with self._lock:
            if not self._kept(w) or w.paused:
                return
            held = self.limiter.backed_off(self.host(w))
            if held > 0:                # a refusal landed on this host while the check waited for the lock
                w.next_at = self._clock() + held + 0.5
                return
            try:
                alert = await self.check(w)
            except Exception as e:  # noqa: BLE001 — CancelledError is a BaseException: it still goes through
                if not isinstance(e, FetchError):
                    # A reader or a rule tripped on an answer shaped as it did not expect. It is this watch's error,
                    # never the tick's: raised out of tick, next_at never moved, and the same watch was first in line
                    # on every tick while the watches after it were never checked.
                    log.exception("watch: %s: the check raised", w.id)
                    w.errors += 1
                    w.last_error = "an answer I could not make sense of"
                    w.next_at = self._next(w, _stretch(w.errors))
                reason = e.reason if isinstance(e, FetchError) else w.last_error
                log.info("watch: %s could not be read (%s); error %d", w.id, reason, w.errors)
                if w.errors >= TELL_AFTER_ERRORS and not w.told_error and self._kept(w):
                    # told only once it went: a notice Telegram refused is tried again on the next failure
                    w.told_error = await self._tell(f"I can't read {w.label} right now ({reason}). "
                                                    "I'll keep trying, less often.")
                alert = None
            self.save()
        if alert and self._kept(w):
            log.info("watch: %s fired (%s)", w.id, w.condition)
            if not await self._tell(alert, about=_alert_about(w)):
                # evaluate has disarmed the watch: a lost send would lose this alert for good (Lean verifier,
                # 2026-09-25). It is kept on the watch, after any alert still waiting (never over it), and sent
                # again once Telegram takes messages.
                w.pending = (w.pending + "\n\n" + alert if w.pending else alert)[-MAX_PENDING_CHARS:]
                self.save()

    async def tick(self) -> float:
        """Check every due watch the limiter lets through; push the rest back. Returns seconds until the next
        watch is due (the loop sleeps that long, or until woken)."""
        if self.load_problem and await self._tell(self.load_problem):
            self.load_problem = ""
        if self._clock() >= self._resend_at:
            for w in [x for x in self.watches if x.pending]:
                if not self._kept(w):                # removed while an earlier resend was in flight
                    continue
                if await self._tell(w.pending, about=_alert_about(w)):
                    w.pending = ""
                    self.save()
                else:
                    self._resend_at = self._clock() + PENDING_RETRY_SECS    # Telegram is still refusing
                    break
        now = self._clock()
        for w in [x for x in self.watches if x.ends_at and now >= x.ends_at]:
            # the time the owner gave it is up: removed, and said once (a lost send is not retried: it is gone)
            self.watches.remove(w)
            self.save()
            await self._tell(f"I've stopped watching {w.label}: the time you gave it is up.",
                             about=f"(I texted that watch {w.id}, {w.label}, ended: its time was up.)")
        for w in [x for x in self.watches if x.paused and x.paused_until and now >= x.paused_until]:
            w.paused, w.paused_until, w.next_at = False, 0.0, now       # the pause ran out: checked right away
            self.save()
        for w in sorted(self.watches, key=lambda x: x.next_at):
            if w.next_at > now or w.paused:
                continue
            wait = self.limiter.ready_in(self.host(w))
            if wait > 0:
                w.next_at = now + wait + 0.5
                continue
            self.limiter.take(self.host(w))
            await self._run_one(w)
            now = self._clock()
        times = [t for w in self.watches for t in (
            (w.paused_until,) if w.paused else (w.next_at,)) if t] + [w.ends_at for w in self.watches if w.ends_at]
        if not times:
            return 300.0
        return max(1.0, min(times) - self._clock())

    async def run(self) -> None:
        log.info("watch: %d watch(es); %g requests/min, burst %d, %g s per host, %d model checks/day",
                 len(self.watches), self.config.rate_per_min, self.config.burst, self.config.host_gap_secs,
                 self.config.model_calls_per_day)
        while True:
            try:
                wait = await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — one bad tick never ends the watching
                log.exception("watch: a tick failed")
                wait = 60.0
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=min(wait, 300.0))
            except asyncio.TimeoutError:
                pass

    # -- the chat tools --
    def kinds(self) -> tuple[str, ...]:
        """The kinds this computer can watch: ticketmaster needs its key."""
        return tuple(k for k in KINDS if k != "ticketmaster" or self.config.ticketmaster)

    def instructions(self) -> str:
        extra = TICKETMASTER_LINE if "ticketmaster" in self.kinds() else ""
        return INSTRUCTIONS_BLOCK.replace("\nThe condition:", extra + "\nThe condition:", 1)

    def tools(self) -> list[dict[str, Any]]:
        """The schemas, naming only the kinds on offer, so the model never picks one this computer lacks."""
        out = json.loads(json.dumps(TOOLS))
        props = out[0]["parameters"]["properties"]
        kinds = self.kinds()
        props["kind"]["enum"] = list(kinds)
        target = props["target"]["description"]
        if "ticketmaster" not in kinds:
            target = re.sub(r" ticketmaster: [^.]*(?:\.com [^.]*)?\.", "", target)
        props["target"]["description"] = target
        return out

    async def handle(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "watch_add":
            return await self.add(args)
        if name == "watch_list":
            return {"ok": True, "watches": [self._summary(w) for w in self.watches]}
        if name == "watch_remove":
            return self.remove(str(args.get("id") or ""))
        if name == "watch_pause":
            return self.pause(str(args.get("id") or ""), args.get("for_hours"))
        if name == "watch_resume":
            return self.resume(str(args.get("id") or ""))
        if name == "watch_set_end":
            return self.set_end(str(args.get("id") or ""), args.get("for_hours"))
        return {"ok": False, "reason": f"unknown watch tool {name}"}

    def _find(self, wid: str) -> Optional[Watch]:
        wid = wid.strip().lower()
        return next((w for w in self.watches if w.id == wid), None)

    def _no_such(self, wid: str) -> dict[str, Any]:
        return {"ok": False, "reason": f"no watch with id {wid.strip().lower()!r}; watch_list shows the ids"}

    def pause(self, wid: str, for_hours: Any = None) -> dict[str, Any]:
        """No checks and no alerts until resumed, or until ``for_hours`` run out; the watch keeps its state."""
        w = self._find(wid)
        if w is None:
            return self._no_such(wid)
        hours, why = _hours(for_hours)
        if why:
            return {"ok": False, "reason": why}
        w.paused, w.paused_until = True, (self._clock() + hours * 3600 if hours else 0.0)
        self.save()
        self._wake.set()
        return {"ok": True, "paused": w.label,
                "until": _when(w.paused_until) if w.paused_until else "until you resume it"}

    def resume(self, wid: str) -> dict[str, Any]:
        w = self._find(wid)
        if w is None:
            return self._no_such(wid)
        if not w.paused:
            return {"ok": True, "resumed": w.label, "note": "it was not paused"}
        w.paused, w.paused_until, w.next_at = False, 0.0, self._clock()
        self.save()
        self._wake.set()
        return {"ok": True, "resumed": w.label, "note": "checked again right away"}

    def set_end(self, wid: str, for_hours: Any = None) -> dict[str, Any]:
        w = self._find(wid)
        if w is None:
            return self._no_such(wid)
        hours, why = _hours(for_hours)
        if why:
            return {"ok": False, "reason": why}
        w.ends_at = self._clock() + hours * 3600 if hours else 0.0
        self.save()
        self._wake.set()
        return {"ok": True, "label": w.label, "ends": _when(w.ends_at) if w.ends_at else "no end"}

    def _summary(self, w: Watch) -> dict[str, Any]:
        return {"id": w.id, "label": w.label, "kind": w.kind, "watching_for": describe(w), "now": now_line(w),
                "every": _every_words(w.every_secs), "alerts_sent": w.fired,
                **({"via": "search (the site refuses automated reads)"} if w.via == "search" else
           {"via": "browser (rendered and looked at)"} if w.via == "browser" else
           {"via": "TinyFish (a hosted reader; the site refuses this Mac)"} if w.via == "hosted" else {}),
                **({"problem": w.last_error} if w.errors else {}),
                **({"paused": _when(w.paused_until) if w.paused_until else "until resumed"} if w.paused else {}),
                **({"ends": _when(w.ends_at)} if w.ends_at else {})}

    def remove(self, wid: str) -> dict[str, Any]:
        wid = wid.strip().lower()
        for w in self.watches:
            if w.id == wid:
                self.watches.remove(w)
                self.save()
                return {"ok": True, "removed": w.label}
        return {"ok": False, "reason": f"no watch with id {wid!r}; watch_list shows the ids"}

    def _new_id(self) -> str:
        used = {w.id for w in self.watches}
        n = 1 + max([self._last_id, *(int(w.id[1:]) for w in self.watches if re.fullmatch(r"w\d{1,9}", w.id))])
        while f"w{n}" in used:
            n += 1
        self._last_id = n
        return f"w{n}"

    def validate(self, args: dict[str, Any]) -> tuple[Optional[Watch], str]:
        kind = str(args.get("kind") or "").strip().lower()
        target = " ".join(str(args.get("target") or "").split())
        label = " ".join(str(args.get("label") or "").split())[:80] or target[:80]
        condition = str(args.get("condition") or "").strip().lower()
        raw_value = args.get("value")
        value = float(raw_value) if isinstance(raw_value, (int, float)) and not isinstance(raw_value, bool) else None
        text = " ".join(str(args.get("text") or "").split())[:200]
        city = " ".join(str(args.get("city") or "").split())[:60]
        if kind not in KINDS:
            return None, f"kind must be one of {', '.join(self.kinds())}"
        if kind == "ticketmaster" and not self.config.ticketmaster:
            return None, "Ticketmaster is not set up on this computer (TICKETMASTER_API_KEY); use kind search"
        if condition not in CONDITIONS:
            return None, f"condition must be one of {', '.join(CONDITIONS)}"
        if not target:
            return None, "nothing to watch: the target is empty"
        if len(self.watches) >= MAX_WATCHES:
            return None, f"already watching {MAX_WATCHES} things; remove one first"
        if condition in PRICE_CONDITIONS and (value is None or not math.isfinite(value) or value <= 0):
            return None, f"{condition} needs a positive value"
        if condition == "drop_pct" and value is not None and value >= 100:
            return None, "a drop of 100% or more cannot happen"
        if condition == "appears" and not text:
            return None, "appears needs the phrase to look for"
        if condition == "appears" and kind != "page":
            return None, "a phrase can only be watched on a page"
        if kind == "quote" and condition in ("available", "appears"):
            return None, "a quote has a price only: use below, above, drop_pct, rise_pct or change"
        if kind == "quote" and not re.fullmatch(r"[A-Za-z0-9.^=\-]{1,20}", target):
            return None, "a quote target is a symbol like AAPL or BTC-USD"
        if kind == "page":
            why = check_url(target, resolve=self._resolve)
            if why:
                return None, why
        if kind == "ticketmaster" and condition in PRICE_CONDITIONS:
            return None, ("Ticketmaster's API no longer publishes ticket prices reliably; watch availability here, "
                          "or the event page (kind page) for its price")
        if kind == "ticketmaster" and len(target) > 200:
            return None, "a ticketmaster target is an artist, team or show, or an event link"
        if kind in ("search", "ticketmaster") and condition in ("appears",):
            return None, "a search cannot watch for a phrase"
        minutes = args.get("every_minutes")
        every = (int(float(minutes) * 60) if isinstance(minutes, (int, float)) and not isinstance(minutes, bool)
                 and math.isfinite(minutes) and minutes > 0 else DEFAULT_EVERY_SECS[kind])
        every = max(FLOOR_SECS[kind], min(MAX_EVERY_SECS, every))
        hours, why = _hours(args.get("for_hours"))
        if why:
            return None, why
        w = Watch(id=self._new_id(), kind=kind, target=target, label=label, condition=condition, value=value,
                  text=text, city=city if kind == "ticketmaster" else "", every_secs=every, created=self._clock(),
                  next_at=self._clock(), ends_at=self._clock() + hours * 3600 if hours else 0.0)
        return w, ""

    async def add(self, args: dict[str, Any]) -> dict[str, Any]:
        """Validate, check once (waiting up to FIRST_CHECK_WAIT_SECS for the limiter), then keep it. A first
        check that fails for a reason that will not go away (an unknown symbol, a bad link) keeps nothing."""
        w, why = self.validate(args)
        if w is None:
            return {"ok": False, "reason": why}
        host = self.host(w)
        waited = 0.0
        while (wait := self.limiter.ready_in(host)) > 0 and waited + wait <= FIRST_CHECK_WAIT_SECS:
            await self._sleep(wait)
            waited += wait
        out: dict[str, Any] = {"ok": True, "id": w.id, "label": w.label, "watching_for": describe(w),
                               "every": _every_words(w.every_secs)}
        if self.limiter.ready_in(host) > 0:
            self.watches.append(w)
            self.save()
            self._wake.set()
            out["now"] = "the first check is queued behind other requests to that site"
            return out
        self.limiter.take(host)
        async with self._lock:
            if self.limiter.backed_off(host) > 0:
                # a refusal landed on this host while the first check waited for the lock: keep it, queued
                out["now"] = "the first check is queued behind other requests to that site"
                self.watches.append(w)
                self.save()
                self._wake.set()
                return out
            try:
                await self.check(w, shown=True)
                for _ in range(3):
                    if w.checks or not w.via or self.limiter.ready_in(self.host(w)) > 0:
                        break
                    # the page refused a plain read: its first reading comes from the browser, TinyFish or the
                    # search, now (one re-check per rung moved down: tls -> browser -> hosted -> search)
                    self.limiter.take(self.host(w))
                    await self.check(w, shown=True)
            except FetchError as e:
                if w.kind == "quote" and (e.status == 404 or e.reason.startswith("no price")):
                    return {"ok": False, "reason": f"no such symbol on Yahoo Finance: {w.target}"}
                if e.status in (400, 404, 410) and not e.host:
                    return {"ok": False, "reason": e.reason}     # a link that is wrong now will stay wrong
                out["now"] = f"the first check failed ({e.reason}); I'll keep trying"
            except Exception:  # noqa: BLE001 — an answer shaped as no reader expected: kept, and retried later
                log.exception("watch: the first check of %s raised", w.id)
                w.errors += 1
                w.last_error = "an answer I could not make sense of"
                w.next_at = self._next(w, _stretch(w.errors))
                out["now"] = "the first check failed (an answer I could not make sense of); I'll keep trying"
            self.watches.append(w)
            self.save()
        self._wake.set()
        if "now" not in out:
            out["now"] = now_line(w)
            if w.via == "search":
                out["note"] = "that site refuses automated reads, so it is watched by web search instead"
            elif w.via == "browser":
                out["note"] = "that page only shows its price in a browser, so eve renders it and looks at it"
            elif w.via == "hosted":
                out["note"] = ("that site refuses reads from this Mac, so eve reads it through TinyFish "
                               "(a hosted reader, at most hourly)")
            if w.last_note:
                out["detail"] = w.last_note
            met = (w.condition in ("below", "above", "available", "appears") and not w.armed)
            if met:
                out["already"] = "the condition already holds now; the next alert comes after it stops and happens again"
        return out

    def listing(self) -> str:
        """/watches, by code: one line per watch."""
        if not self.watches:
            return "I'm not watching anything. Text me something like \"tell me when AAPL drops below 300\"."
        lines = []
        for w in self.watches:
            extra = {"search": " (by search)", "browser": " (seen in a browser)",
                     "hosted": " (through TinyFish)"}.get(w.via, "")
            problem = f" (can't read it: {w.last_error})" if w.errors >= TELL_AFTER_ERRORS else ""
            state = (f" · paused until {_when(w.paused_until)}" if w.paused and w.paused_until
                     else " · paused" if w.paused else "")
            end = f" · until {_when(w.ends_at)}" if w.ends_at else ""
            lines.append(f"{w.id} · {w.label}: {describe(w)} · now {now_line(w)} · every "
                         f"{_every_words(w.every_secs)}{extra}{problem}{state}{end}")
        lines.append("Say \"stop watching w1\" to drop one, \"pause w1\" or \"resume w1\".")
        return "\n".join(lines)


def make_watcher(config: Optional[WatchConfig] = None) -> Optional[Watcher]:
    cfg = config or configured()
    if not cfg.enabled:
        log.info("watch: off (EVE_WATCH)")
        return None
    return Watcher(cfg, tls=tls_request, crawl=fetch_hosted)


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "--render":
    sys.exit(_render_main(sys.argv[1:]))
