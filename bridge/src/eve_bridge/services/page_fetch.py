"""The requests that leave the Mac for a page: the one door the watcher, the web reader and the search services
share (the watcher, watch.py, decides when; page_readings.py reads what came back).

Every reader here refuses a private, loopback, link-local or local-network address, redirects included, and connects
only to an address it checked (``check_url``, ``_connect_public``, ``_pin``; security review, 2026-09-25):

* ``http_request``  the plain GET or POST;
* ``tls_request``   a page GET with Chrome's TLS handshake (curl_cffi), for shops that refuse Python's;
* ``fetch_hosted``  the page as TinyFish's reader saw it;
* ``render``        the page in headless Chromium, in a child process behind the guard proxy;
* ``openrouter``    one chat completion, over ``http_request``.

All of them block (run them off the loop) and raise ``FetchError``. The child process is started as
``python -m eve_bridge.services.watch --render``.
"""

from __future__ import annotations

import base64
import http.client
import importlib.util
import ipaddress
import json
import logging
import os
import re
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from . import tinyfish, websearch

log = logging.getLogger(__name__)

TIMEOUT_SECS = 20.0
MAX_BYTES = 3 * 1024 * 1024
# A browser's user agent: Yahoo answers a bare client with 429 (measured 2026-09-25) and shops refuse one.
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/140.0 Safari/537.36")
OPENROUTER_URL = websearch.URL
OPENROUTER_HOST = "openrouter.ai"


class FetchError(Exception):
    """A request that did not give a usable answer. ``status`` is the HTTP code (0: none reached us)."""

    def __init__(self, reason: str, status: int = 0, retry_after: Optional[float] = None, host: str = "") -> None:
        super().__init__(reason)
        self.reason, self.status, self.retry_after = reason, status, retry_after
        self.host = host                             # who refused, when not the watch's own host (a model call)


# ---- the network, blocking (run off the loop) -------------------------------------------------

_OPEN_SOCKETS = threading.local()                  # the sockets one http_request opened, for its deadline
_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
_V4_COMPAT = ipaddress.ip_network("::/96")


def _ip_public(ip: ipaddress._BaseAddress) -> bool:
    """A public unicast address. An IPv6 form that carries an IPv4 one inside is judged by that IPv4 address:
    mapped (::ffff:a.b.c.d), 6to4 (2002::/16) and Teredo; NAT64 (64:ff9b::/96, where a DNS64 gateway would
    translate it into a private IPv4) and the old IPv4-compatible form (::a.b.c.d) are refused outright, since
    ``ipaddress`` calls both global (security review, 2026-09-25)."""
    if isinstance(ip, ipaddress.IPv6Address):
        if any(ip in net for net in _NAT64) or ip in _V4_COMPAT or ip.teredo is not None:
            return False
        inner = ip.ipv4_mapped or ip.sixtofour
        if inner is not None:
            return _ip_public(inner)
    if not ip.is_global or ip.is_multicast:
        return False
    # A home network's IPv6 devices, this Mac among them, have global addresses: ipaddress calls them public,
    # and a page could reach them (re-verification, 2026-09-25). Every address inside a prefix on one of this
    # Mac's own interfaces is the LAN. When the interfaces cannot be read, no global IPv6 address is trusted.
    nets = _local_networks()
    if nets is None:
        return ip.version == 4
    return not any(ip.version == n.version and ip in n for n in nets)


_LOCAL_NETS: tuple[float, Optional[list[ipaddress._BaseNetwork]]] = (0.0, None)
LOCAL_NETS_SECS = 60.0


def _local_networks() -> Optional[list[ipaddress._BaseNetwork]]:
    """The networks on this Mac's interfaces (``ifconfig``: inet with netmask, inet6 with prefixlen), cached for
    a minute; None when they cannot be read."""
    global _LOCAL_NETS
    at, nets = _LOCAL_NETS
    if nets is not None and time.monotonic() - at < LOCAL_NETS_SECS:
        return nets
    try:
        out = subprocess.run(["/sbin/ifconfig"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    found: list[ipaddress._BaseNetwork] = []
    for m in re.finditer(r"\binet6 ([0-9a-fA-F:]+)(?:%\S+)? prefixlen (\d+)", out):
        try:
            found.append(ipaddress.ip_network(f"{m.group(1)}/{m.group(2)}", strict=False))
        except ValueError:
            continue
    for m in re.finditer(r"\binet (\d+\.\d+\.\d+\.\d+) netmask 0x([0-9a-fA-F]{8})", out):
        try:
            found.append(ipaddress.ip_network(f"{m.group(1)}/{bin(int(m.group(2), 16)).count('1')}", strict=False))
        except ValueError:
            continue
    if not found:
        return None
    _LOCAL_NETS = (time.monotonic(), found)
    return found


def _public(host: str) -> bool:
    """True when every address the host resolves to is a public one."""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError):
        return False
    if not infos:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        except ValueError:
            return False
        if not _ip_public(ip):
            return False
    return True


def _connect_public(address: tuple[str, int], timeout: Any = socket._GLOBAL_DEFAULT_TIMEOUT,
                    source_address: Any = None, *args: Any, **kwargs: Any) -> socket.socket:
    """socket.create_connection, but the address connected to is the address checked: one lookup, refused
    unless every answer is public, then a connection to one of those very addresses. check_url's own lookup and
    http.client's were two, so a name answering a public address to the first and 127.0.0.1 to the second (DNS
    rebinding, TTL 0) reached the LAN (security review, 2026-09-25)."""
    host, port = address
    sink = getattr(_OPEN_SOCKETS, "socks", None)
    try:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as e:
        raise OSError(f"no address for the host ({type(e).__name__})") from None
    for *_, sockaddr in infos:
        if not _ip_public(ipaddress.ip_address(str(sockaddr[0]).split("%", 1)[0])):
            raise FetchError("that link goes to a private or unknown address")
    err: Optional[OSError] = None
    for family, socktype, proto, _, sockaddr in infos:
        sock = socket.socket(family, socktype, proto)
        try:
            if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sockaddr)
            if sink is not None:
                sink.append(sock)                    # http_request's deadline shuts it, headers or not
            return sock
        except OSError as e:
            err = e
            sock.close()
    raise err or OSError("no address to connect to")


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._create_connection = _connect_public


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._create_connection = _connect_public


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req: Any) -> Any:
        return self.do_open(_PinnedHTTP, req)


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: Any) -> Any:
        return self.do_open(_PinnedHTTPS, req, context=self._context)


def check_url(url: str, *, resolve: Callable[[str], bool] = _public) -> str:
    """"" when ``url`` may be fetched, else why not: http(s) only, no credentials, and a public host."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return "that is not a web link"
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "only http and https links can be watched"
    if parts.username or parts.password:
        return "a link with a password in it is not watched"
    if not resolve(parts.hostname):
        return "that link goes to a private or unknown address"
    return ""


def _origin(url: str) -> tuple[str, str, int]:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme, (parts.hostname or "").lower(), parts.port or (443 if parts.scheme == "https" else 80)


# The request headers that may follow a redirect to another origin; every other one is dropped (review A7).
_REDIRECT_SAFE_HEADERS = frozenset({"Accept", "Accept-language", "Accept-encoding", "User-agent", "Content-type"})


class _GuardedRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect is checked like the first URL: a public page cannot bounce the fetch onto the LAN."""

    def __init__(self, url_guard: Optional[Callable[[str], str]] = None) -> None:
        super().__init__()
        self.url_guard = url_guard

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if self.url_guard is not None:
            why = self.url_guard(newurl)
            if why:
                raise FetchError(f"redirected somewhere not allowed ({why})")
        why = check_url(newurl)
        if why:
            raise FetchError(f"redirected somewhere not allowed ({why})")
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and _origin(newurl) != _origin(req.full_url):
            # urllib copies every header onto a redirect: no key (OpenRouter's Authorization, TinyFish's X-API-Key,
            # any other a caller sets) may follow one to another host, another port, or down from https to http.
            # Only the plain request headers cross; urllib stores names capitalize()d.
            for hdrs in (new.headers, new.unredirected_hdrs):
                for name in [n for n in hdrs if n.capitalize() not in _REDIRECT_SAFE_HEADERS]:
                    del hdrs[name]
        return new


def _retry_after(headers: Any) -> Optional[float]:
    """Seconds to hold off: Retry-After (seconds or an HTTP date), else a Rate-Limit-Reset in epoch
    milliseconds (Ticketmaster's quota header; it sends no Retry-After, developer.ticketmaster.com)."""
    raw = (headers.get("Retry-After") if headers is not None else None) or ""
    raw = str(raw).strip()
    if not raw:
        reset = str((headers.get("Rate-Limit-Reset") if headers is not None else None) or "").strip()
        if reset.isascii() and reset.isdigit() and len(reset) <= 16:
            return max(0.0, int(reset) / 1000.0 - time.time())
        return None
    if raw.isascii() and raw.isdigit():               # "²".isdigit() is True, and float("²") raises
        return float(raw) if len(raw) <= 12 else None
    try:
        from email.utils import parsedate_to_datetime

        return max(0.0, parsedate_to_datetime(raw).timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return None


def http_request(url: str, *, data: Optional[bytes] = None, headers: Optional[dict[str, str]] = None,
                 timeout: float = TIMEOUT_SECS,
                 url_guard: Optional[Callable[[str], str]] = None) -> tuple[int, str]:
    """One GET (or POST with ``data``): (status, body as text). Raises FetchError for anything not 2xx, with
    the status and Retry-After, and for a body past MAX_BYTES. The URL is checked here too, so no caller can
    skip the guard. An optional additional URL restriction also applies to every redirect."""
    if url_guard is not None:
        why = url_guard(url)
        if why:
            raise FetchError(why)
    why = check_url(url)
    if why:
        raise FetchError(why)
    hdrs = {"User-Agent": USER_AGENT, "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9"}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data is not None else "GET")
    # No proxy from the environment (a proxy would make the connection, and the pinned check with it, moot);
    # every connection pinned to the address it checked; every redirect checked and stripped of credentials.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _PinnedHTTPHandler(),
                                         _PinnedHTTPSHandler(), _GuardedRedirects(url_guard))
    deadline = time.monotonic() + timeout            # for the whole answer: a socket timeout is per read, and a
    # server trickling a byte a second, in the body or in the headers, never trips it. At the deadline every
    # socket this request opened is shut, which ends whatever read is waiting on it (re-verification, 2026-09-25).
    socks: list[socket.socket] = []
    _OPEN_SOCKETS.socks = socks
    fired = threading.Event()

    def cut() -> None:
        fired.set()
        for sk in list(socks):
            try:
                sk.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    timer = threading.Timer(timeout, cut)
    timer.daemon = True
    timer.start()
    try:
        return _exchange(opener, req, timeout, deadline, fired)
    finally:
        timer.cancel()
        _OPEN_SOCKETS.socks = None


def _exchange(opener: Any, req: Any, timeout: float, deadline: float, fired: threading.Event) -> tuple[int, str]:
    """http_request's exchange, under its deadline."""
    try:
        with opener.open(req, timeout=timeout) as response:
            chunks: list[bytes] = []
            size = 0
            while size <= MAX_BYTES:
                if time.monotonic() > deadline:
                    raise FetchError("the site took too long to answer")
                chunk = response.read1(64 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            body = b"".join(chunks)
            status = getattr(response, "status", 200)
            charset = response.headers.get_content_charset() or "utf-8"
    except FetchError:
        raise
    except urllib.error.HTTPError as e:
        raise FetchError(f"the site answered HTTP {e.code}", e.code, _retry_after(e.headers)) from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, FetchError):
            raise e.reason from None
        raise FetchError("the site could not be reached") from None
    except (TimeoutError, socket.timeout):
        raise FetchError("the site took too long to answer") from None
    except OSError:
        raise FetchError("the site took too long to answer" if fired.is_set() else "the site could not be reached") from None
    except (http.client.HTTPException, ValueError):
        if fired.is_set():
            raise FetchError("the site took too long to answer") from None
        # a malformed status line, a header past its limit: the server's doing, and never the loop's problem
        raise FetchError("the site sent an unreadable answer") from None
    if len(body) > MAX_BYTES:
        raise FetchError("the page is too big to read")
    try:
        return status, body.decode(charset, errors="replace")
    except (LookupError, UnicodeError, TypeError):
        # a charset= Python does not know, or one that names a non-text codec (base64, rot13, zlib): UTF-8
        return status, body.decode("utf-8", errors="replace")


# ---- the Chrome-like read (curl_cffi) ------------------------------------------------------------
# Some shops refuse http_request whatever its headers say: its TLS handshake is Python's, not the Chrome its user
# agent claims (LEGO answers 403; Best Buy never answers, 20 s). curl_cffi is libcurl built to shake hands as
# Chrome does. Measured 2026-09-26 from this Mac: LEGO, Best Buy, Walmart and StubHub product pages all read in
# 1-2 s, where http_request got 403 or a timeout on LEGO and Best Buy (Scrapling, which wraps curl_cffi, blocked
# StubHub and Walmart with its extra headers, so eve uses curl_cffi alone). A page GET only, never an API call.
TLS_IMPERSONATE = "chrome"
TLS_MAX_HOPS = 5                     # redirects followed, each one checked
TLS_REDIRECTS = (301, 302, 303, 307, 308)
TOO_LONG = "the site took too long to answer"


def tls_available() -> bool:
    return importlib.util.find_spec("curl_cffi") is not None


def _pin(host: str, port: int) -> str:
    """One lookup; every answer public, or the host is refused; the first answer is the address used. The
    connection is then pinned to it (libcurl's RESOLVE), so there is no second lookup to rebind (WatchSsrf)."""
    try:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        raise FetchError("that link goes to a private or unknown address") from None
    addrs = [str(i[4][0]).split("%", 1)[0] for i in infos]
    try:
        if not addrs or not all(_ip_public(ipaddress.ip_address(a)) for a in addrs):
            raise FetchError("that link goes to a private or unknown address")
    except ValueError:
        raise FetchError("that link goes to a private or unknown address") from None
    return addrs[0]


def tls_request(url: str, *, timeout: float = TIMEOUT_SECS) -> tuple[int, str]:
    """One page GET with Chrome's TLS fingerprint: (status, body as text). The same guards as http_request, by
    other means: every hop is check_url'd and pinned to the address its one lookup checked, redirects are
    followed here (never by libcurl) so each is checked the same way, no proxy from the environment, a deadline
    for the whole answer (libcurl's own total timeout), http(s) only, and a body past MAX_BYTES refused. After
    the exchange the address libcurl says it used must be the pinned one. Raises FetchError."""
    try:
        from curl_cffi import CurlOpt
        from curl_cffi import requests as cffi
    except ImportError:
        raise FetchError("the Chrome-like reader is not installed") from None
    deadline = time.monotonic() + timeout
    for hop in range(TLS_MAX_HOPS + 1):
        why = check_url(url)
        if why:
            raise FetchError(why if hop == 0 else f"redirected somewhere not allowed ({why})")
        scheme, host, port = _origin(url)
        ip = _pin(host, port)
        left = deadline - time.monotonic()
        if left <= 0:
            raise FetchError(TOO_LONG)
        opts = {CurlOpt.RESOLVE: [f"{host}:{port}:{ip}".encode()], CurlOpt.NOPROXY: b"*",
                CurlOpt.PROTOCOLS_STR: b"http,https", CurlOpt.REDIR_PROTOCOLS_STR: b"http,https",
                CurlOpt.MAXFILESIZE: MAX_BYTES}
        chunks: list[bytes] = []
        try:
            with cffi.Session(impersonate=TLS_IMPERSONATE, trust_env=False, curl_options=opts) as s:
                r = s.get(url, allow_redirects=False, timeout=left, stream=True, proxy=None,
                          headers={"Accept-Language": "en-US,en;q=0.9"})
                try:
                    size = 0
                    for chunk in r.iter_content():
                        size += len(chunk)
                        if size > MAX_BYTES:
                            raise FetchError("the page is too big to read")
                        if time.monotonic() > deadline:
                            raise FetchError(TOO_LONG)
                        chunks.append(chunk)
                    status, headers, used = r.status_code, r.headers, str(getattr(r, "primary_ip", "") or "")
                finally:
                    r.close()
        except FetchError:
            raise
        except cffi.exceptions.Timeout:
            raise FetchError(TOO_LONG) from None
        except Exception as e:  # noqa: BLE001 — libcurl's errors (refused, reset, too big) are the site's, never ours
            if "curl: (63)" in str(e):               # CURLE_FILESIZE_EXCEEDED: a Content-Length past MAXFILESIZE
                raise FetchError("the page is too big to read") from None
            if time.monotonic() >= deadline:
                raise FetchError(TOO_LONG) from None
            raise FetchError("the site could not be reached") from None
        try:
            same = ipaddress.ip_address(used.strip("[]")) == ipaddress.ip_address(ip)
        except ValueError:
            same = False
        if not same:
            raise FetchError("that link goes to a private or unknown address")
        if status in TLS_REDIRECTS and headers.get("location"):
            url = urllib.parse.urljoin(url, str(headers.get("location")))
            continue
        if not 200 <= status < 300:
            raise FetchError(f"the site answered HTTP {status}", status, _retry_after(headers))
        body = b"".join(chunks)
        charset = "utf-8"
        m = re.search(r"charset=([\w.:-]+)", str(headers.get("content-type") or ""), re.I)
        if m:
            charset = m.group(1)
        try:
            return status, body.decode(charset, errors="replace")
        except (LookupError, UnicodeError, TypeError):
            return status, body.decode("utf-8", errors="replace")
    raise FetchError("the site redirected too many times")


def tls_worth(e: FetchError) -> bool:
    """A plain read the Chrome-like read may get past: the site's own refusal (401/403) or a site that never
    answered. Never a rate limit (429 is honoured, not dodged), a missing page, or OpenRouter's refusal."""
    return not e.host and (e.status in (401, 403) or (e.status == 0 and e.reason == TOO_LONG))


def fetch_hosted(url: str, *, timeout: float = 70.0) -> tuple[int, str]:
    """The page as TinyFish Fetch read it on its side (its own network): (200, cleaned HTML). For pages that refuse
    every local reader. Fresh every time (``ttl`` 0): a watch is about now. The HTML has its scripts stripped, so
    structured data in a script tag is gone and the page's text answers instead. TinyFish's own refusals (a bad
    key, its rate limit) carry ``host`` and so never move a watch down the ladder, while the page's own refusal,
    which Fetch reports per URL (tinyfish.PAGE_REFUSALS, or an HTTP error with its status), does. Raises
    FetchError."""
    why = check_url(url)
    if why:
        raise FetchError(why)
    results, errors = tinyfish.fetch([url], fmt="html", ttl=0, timeout=timeout)
    page = results.get(url) or (next(iter(results.values())) if len(results) == 1 else None)
    if page is None:
        err = errors.get(url) or (next(iter(errors.values())) if len(errors) == 1 else {})
        code = str(err.get("error") or "")
        try:
            status = int(err.get("status") or 0)
        except (TypeError, ValueError):
            status = 0
        status = status or tinyfish.PAGE_REFUSALS.get(code, 0)
        if status and not 200 <= status < 300:
            raise FetchError(f"the site answered HTTP {status}", status)
        raise FetchError(f"TinyFish could not read the page ({code or 'no answer'})", host=tinyfish.FETCH_HOST)
    html = page.get("text")
    if not isinstance(html, str) or not html.strip():
        raise FetchError("TinyFish returned an empty page", host=tinyfish.FETCH_HOST)
    return 200, html


# An overlay between the browser and the item (LEGO's "You are about to enter LEGO.com  [Continue]", 2026-09-25).
# The render is a throwaway, signed-out context, so a button that only closes or continues is safe to press;
# one that agrees, signs up, subscribes or pays never is. Cookie notices go through browser_lane's own rule
# (a refusing or closing button only).
OVERLAY_OK = re.compile(r"^\s*(continue|continue (to|shopping|to site)|close|dismiss|×|✕|x|no,? thanks|not now|"
                        r"maybe later|skip|stay here|stay on .{1,30}|enter( site)?)\s*$", re.I)
OVERLAY_NEVER = re.compile(r"accept|agree|allow|sign ?(up|in)|subscribe|join|buy|pay|order|log ?in|register|"
                           r"start playing|download|install", re.I)
_OVERLAY_JS = r"""() => {
  const vis = (e) => { const r = e.getBoundingClientRect(); if (r.width < 2 || r.height < 2) return false;
    const cs = getComputedStyle(e); return cs.visibility !== 'hidden' && cs.display !== 'none' && cs.opacity !== '0'; };
  const W = innerWidth, H = innerHeight;
  const boxes = Array.from(document.querySelectorAll('dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true],' +
    '[class*=modal i],[class*=overlay i],[class*=popup i],[id*=modal i],[id*=overlay i]')).filter(vis).filter(b => {
      const r = b.getBoundingClientRect(); return r.width * r.height > 0.15 * W * H; });
  for (const e of document.querySelectorAll('[data-watch-overlay]')) e.removeAttribute('data-watch-overlay');
  const out = [];
  const nav = (e) => e.tagName === 'A' && /^(https?:|\/[^#]|[^#:]+\.)/i.test(e.getAttribute('href') || '');
  boxes.forEach((b, bi) => Array.from(b.querySelectorAll('button,[role=button],a')).filter(vis).filter(e => !nav(e)).forEach((e, i) => {
    const id = bi + '-' + i; e.setAttribute('data-watch-overlay', id);
    out.push({id, name: (e.getAttribute('aria-label') || e.innerText || e.title || '').trim().replace(/\s+/g, ' ').slice(0, 60)});
  }));
  return out; }"""


def overlay_choice(buttons: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """The button that only gets an overlay out of the way, or None."""
    for b in buttons:
        name = str(b.get("name") or "")
        if name and OVERLAY_OK.match(name) and not OVERLAY_NEVER.search(name):
            return b
    return None


OVERLAY_SETTLE_MS = 1200
OVERLAY_LOOKS = 7                    # at most: presses and quiet looks together


def _page_of(url: str) -> tuple[str, str, str]:
    """A page as scheme, host and path: a query or a fragment added by a reload is the same page."""
    parts = urllib.parse.urlsplit(url)
    return parts.scheme, (parts.hostname or "").lower(), parts.path.rstrip("/") or "/"


def _clear_overlays(page: Any) -> list[str]:
    """Overlays pressed away until two looks in a row, a moment apart, find nothing (a modal can open just after
    the network settles: LEGO's did in one render in three). Escape first, then a cookie notice's refusing button
    (browser_lane), then a continue/close button on a modal covering the page, never a link that navigates. A
    click that navigated anyway is undone with Back, and pressing stops. What was pressed, for the log. Never
    raises."""
    from ..computer import browser_lane

    pressed: list[str] = []
    quiet = 0
    for _ in range(OVERLAY_LOOKS):
        try:
            page.keyboard.press("Escape")
            here = page.url
            found = page.evaluate(browser_lane._CONSENT_JS, browser_lane.CONSENT_TEXT.pattern)
            choice = browser_lane.consent_choice(list(found.get("buttons") or [])) if isinstance(found, dict) else None
            if choice is not None:
                page.locator(f'[data-eve-consent="{choice["id"]}"]').first.click(timeout=2000)
                pressed.append(str(choice["name"]))
            else:
                pick = overlay_choice(list(page.evaluate(_OVERLAY_JS) or []))
                if pick is None:
                    quiet += 1
                    if quiet >= 2:
                        break
                    page.wait_for_timeout(OVERLAY_SETTLE_MS)
                    continue
                page.locator(f'[data-watch-overlay="{pick["id"]}"]').first.click(timeout=2000)
                pressed.append(str(pick["name"]))
            quiet = 0
            page.wait_for_timeout(600)
            if _page_of(page.url) != _page_of(here):
                # the button went to another page, whose price is not the item's: the item's page again, and no
                # more pressing. A reload of the same page (a query or a hash added, LEGO's "Continue") is not
                # another page; Back from there landed on about:blank (2026-09-25).
                log.info("watch: an overlay button went to another page; loading the item's page again")
                page.goto(here, wait_until="domcontentloaded", timeout=15_000)
                break
        except Exception:  # noqa: BLE001 — a page mid-navigation, a detached button: read the page as it is
            break
    return pressed


RENDER_TIMEOUT_SECS = 30.0
RENDER_SETTLE_SECS = 6.0
RENDER_VIEWPORT = {"width": 1280, "height": 1600}


RENDER_DEADLINE_PAD_SECS = 30.0      # past the page's own timeout: overlays, the screenshot, Chromium's start and exit
PROXY_IDLE_SECS = 30.0


def render(url: str, *, timeout: float = RENDER_TIMEOUT_SECS, deadline: Optional[float] = None,
           argv: Optional[list[str]] = None) -> tuple[str, bytes]:
    """The page as a browser sees it: the rendered HTML and a JPEG of the first screen. Raises FetchError.

    The browser runs in a child process (``python -m eve_bridge.services.watch --render``) with a hard deadline, and
    its whole process group is killed past it: a page whose script spins after load held Playwright's calls
    (evaluate, keyboard) forever, and with them the watcher's one lock (security review, 2026-09-25). Blocking,
    so run it off the loop. ``argv`` replaces the child's command line, for tests."""
    why = check_url(url)
    if why:
        raise FetchError(why)
    cmd = argv or [sys.executable, "-m", "eve_bridge.services.watch", "--render", url, str(timeout)]
    env = dict(os.environ)
    here = str(Path(__file__).resolve().parents[2])
    env["PYTHONPATH"] = here + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=deadline if deadline is not None else timeout + RENDER_DEADLINE_PAD_SECS)
    except subprocess.TimeoutExpired:
        _kill_tree(proc.pid)                             # the child, its driver, and the Chromium they started
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.communicate()
        raise FetchError("the page took too long to render") from None
    try:
        answer = json.loads(out.decode("utf-8", "replace"))
    except ValueError:
        raise FetchError("the browser could not load the page") from None
    if not isinstance(answer, dict) or not answer.get("ok"):
        reason = str(answer.get("reason") or "") if isinstance(answer, dict) else ""
        status = answer.get("status") if isinstance(answer, dict) else 0
        raise FetchError(reason or "the browser could not load the page", status if isinstance(status, int) else 0)
    try:
        return str(answer["html"]), base64.b64decode(str(answer["shot"]))
    except (KeyError, ValueError):
        raise FetchError("the browser could not load the page") from None


class _GuardProxy(socketserver.ThreadingTCPServer):
    """The browser's only way out: a local HTTP proxy on loopback that opens every connection through
    ``_connect_public``, so the address connected to is checked, whatever asked for it. Playwright's page.route
    never sees a redirect's next hop, a WebSocket, or a popup's requests; a proxy sees every connection."""
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _ProxyHandler)


def _pipe(a: socket.socket, b: socket.socket) -> None:
    """Bytes both ways until either side closes or goes quiet for PROXY_IDLE_SECS."""
    import select

    socks = [a, b]
    try:
        while True:
            ready, _, _ = select.select(socks, [], [], PROXY_IDLE_SECS)
            if not ready:
                return
            for src in ready:
                data = src.recv(65536)
                if not data:
                    return
                (b if src is a else a).sendall(data)
    except OSError:
        return
    finally:
        for x in socks:
            try:
                x.close()
            except OSError:
                pass


class _ProxyHandler(socketserver.BaseRequestHandler):
    DENIED = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"

    def handle(self) -> None:
        client: socket.socket = self.request
        client.settimeout(PROXY_IDLE_SECS)
        head = b""
        try:
            while b"\r\n\r\n" not in head:
                chunk = client.recv(65536)
                if not chunk or len(head) > 65536:
                    return
                head += chunk
        except OSError:
            return
        top, rest = head.split(b"\r\n\r\n", 1)
        lines = top.split(b"\r\n")
        try:
            method, target, version = lines[0].split(b" ", 2)
        except ValueError:
            return
        try:
            if method.upper() == b"CONNECT":                 # https, wss: a tunnel to host:port
                host, _, port = target.decode("latin-1").rpartition(":")
                upstream = _connect_public((host.strip("[]"), int(port)), 20)
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                if rest:
                    upstream.sendall(rest)
            else:                                            # plain http: an absolute URI, one request
                parts = urllib.parse.urlsplit(target.decode("latin-1"))
                if parts.scheme != "http" or not parts.hostname:
                    client.sendall(self.DENIED)
                    return
                upstream = _connect_public((parts.hostname, parts.port or 80), 20)
                path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
                kept = [h for h in lines[1:] if not h.lower().startswith((b"proxy-", b"connection:", b"keep-alive:"))]
                length = next((int(h.split(b":", 1)[1].strip() or b"0") for h in kept
                               if h.lower().startswith(b"content-length:")), 0)
                if any(h.lower().startswith(b"transfer-encoding:") for h in kept) or not 0 <= length <= 10**7:
                    client.sendall(self.DENIED)          # a chunked or huge upload: not needed to read a page
                    return
                upstream.sendall(b" ".join([method, path.encode("latin-1"), version]) + b"\r\n"
                                 + b"\r\n".join(kept + [b"Connection: close"]) + b"\r\n\r\n")
                body = rest[:length]
                while len(body) < length:
                    chunk = client.recv(min(65536, length - len(body)))
                    if not chunk:
                        break
                    body += chunk
                upstream.sendall(body)
                # One request per connection: the answer goes back, and nothing more the client sends is carried
                # to this host (a second request on a kept-alive connection went to the first server; re-verification)
                _relay_one_way(upstream, client)
                return
        except (FetchError, OSError, ValueError, UnicodeError):
            try:
                client.sendall(self.DENIED)
            except OSError:
                pass
            return
        _pipe(client, upstream)


def _relay_one_way(src: socket.socket, dst: socket.socket) -> None:
    """src's bytes to dst until src closes or goes quiet, then both closed."""
    try:
        src.settimeout(PROXY_IDLE_SECS)
        while data := src.recv(65536):
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for x in (src, dst):
            try:
                x.close()
            except OSError:
                pass


def _descendants(pid: int) -> list[int]:
    """Every process under ``pid`` (Playwright's driver, and Chromium, which runs in a process group of its own,
    so killing the child's group misses it; seen with ps, 2026-09-25)."""
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    kids: dict[int, list[int]] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            kids.setdefault(int(parts[1]), []).append(int(parts[0]))
    found, todo = [], [pid]
    while todo:
        for child in kids.get(todo.pop(), []):
            if child not in found:
                found.append(child)
                todo.append(child)
    return found


def _kill_tree(pid: int) -> None:
    for p in [*_descendants(pid), pid]:
        try:
            os.kill(p, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _render_here(url: str, timeout: float = RENDER_TIMEOUT_SECS) -> tuple[str, bytes]:
    """The render itself, in this process: headless Chromium behind the guard proxy (loopback included:
    ``<-loopback>`` takes loopback off Chromium's built-in bypass list), no service workers, popups closed
    unread. Waits for the network to settle and presses safe overlays away. Raises FetchError."""
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise FetchError("no browser for pages that need one (Playwright is not installed)") from None
    proxy = _GuardProxy()
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True,
                proxy={"server": f"http://127.0.0.1:{proxy.server_address[1]}", "bypass": "<-loopback>"},
                args=["--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
            try:
                context = browser.new_context(user_agent=USER_AGENT, viewport=RENDER_VIEWPORT, locale="en-US",
                                              service_workers="block")
                page = context.new_page()
                context.on("page", lambda popup: popup.close())    # any page after this one is a popup: unread
                response = page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
                if response is not None and response.status >= 400:
                    raise FetchError(f"the site answered HTTP {response.status}", response.status)
                try:
                    page.wait_for_load_state("networkidle", timeout=RENDER_SETTLE_SECS * 1000)
                except PlaywrightError:
                    pass                                   # a page that never goes quiet is read as it is
                pressed = _clear_overlays(page)
                if pressed:
                    log.info("watch: pressed %d overlay button(s) away before reading the page", len(pressed))
                return page.content(), page.screenshot(type="jpeg", quality=70)
            finally:
                browser.close()
    except FetchError:
        raise
    except PlaywrightError as e:
        raise FetchError("the browser could not load the page" + (" in time" if "timeout" in str(e).lower() else "")) from None
    finally:
        proxy.shutdown()
        proxy.server_close()


def _render_watchdog(parent: int, deadline: float, poll: float = 1.0) -> None:
    """The render child's own deadline: when it passes, or the parent is gone (the daemon died mid-render and
    nothing would ever kill this child; re-verification, 2026-09-25), everything under this process is killed
    and the process exits."""
    while time.monotonic() < deadline and os.getppid() == parent:
        time.sleep(poll)
    _kill_tree_below(os.getpid())
    os._exit(3)


def _kill_tree_below(pid: int) -> None:
    for p in _descendants(pid):
        try:
            os.kill(p, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _render_main(argv: list[str]) -> int:
    """``python -m eve_bridge.services.watch --render URL [TIMEOUT]``: one render, its answer as one JSON line."""
    url = argv[1] if len(argv) > 1 else ""
    timeout = float(argv[2]) if len(argv) > 2 else RENDER_TIMEOUT_SECS
    threading.Thread(target=_render_watchdog, args=(os.getppid(), time.monotonic() + timeout + RENDER_DEADLINE_PAD_SECS),
                     daemon=True).start()
    try:
        page, shot = _render_here(url, timeout)
        answer: dict[str, Any] = {"ok": True, "html": page, "shot": base64.b64encode(shot).decode("ascii")}
    except FetchError as e:
        answer = {"ok": False, "reason": e.reason, "status": e.status}
    except Exception as e:  # noqa: BLE001 — the parent reads one JSON line whatever happened here
        answer = {"ok": False, "reason": f"the browser failed ({type(e).__name__})", "status": 0}
    sys.stdout.write(json.dumps(answer))
    sys.stdout.flush()
    return 0


def openrouter(body: dict[str, Any], *, timeout: float = TIMEOUT_SECS + 10) -> dict[str, Any]:
    """One OpenRouter chat completion, blocking. Raises FetchError (with 429/5xx status for the limiter)."""
    key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if not key:
        raise FetchError("no OpenRouter key on this computer (OPENROUTER_API_KEY)")
    try:
        if "provider" not in body:
            from ..models.openrouter import provider_prefs

            prefs = provider_prefs(str(body.get("model") or ""))
            if prefs:
                body = {**body, "provider": prefs}
        _, text = http_request(OPENROUTER_URL, data=json.dumps(body).encode("utf-8"), timeout=timeout, headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json",
            "HTTP-Referer": "https://github.com/gurul/eve_01", "X-Title": "eve watch"})
    except FetchError as e:
        # OpenRouter's 429 is OpenRouter's: charged to the page's host, it held the wrong site and left the model
        # service unthrottled for every other watch (Lean verifier, 2026-09-25)
        e.host = OPENROUTER_HOST
        raise
    try:
        payload = json.loads(text)
    except ValueError:
        raise FetchError("the model service sent an unreadable reply") from None
    if not isinstance(payload, dict):
        raise FetchError("the model service sent an unreadable reply")
    return payload
