"""An app's page as it is served (miniapp.py): ``EVE_JS``, the ``window.eve`` every app keeps its data with, put into the
page by ``serve_app_html``.
"""

from __future__ import annotations

import re

# ---- window.eve, injected into every app --------------------------------------------------------

# Saves go out one at a time and the newest value wins: three quick taps are at most one request in flight plus
# one waiting (holding the latest value), so a slow earlier save can never land after a newer one. Each is sent
# with keepalive when small enough (the browser's limit is 64 KB), so a save started just before Telegram
# closes the app still arrives.
#
# The page is sandboxed (miniapp.APP_CSP): its requests come from an opaque origin, so they are sent as
# text/plain, which keeps them CORS-simple (no preflight, which keepalive requests cannot always make). They
# carry the app token the page was opened with (``?t=``, miniapp.app_token), read once before the app's own
# code runs; it answers for this app's load and save and nothing else. The app never has the owner's initData.
#
# Telegram's Back button also leads home: on the app's own first view (where the app hides the button) it is
# kept showing and goes back to eve's list of apps, so the owner can reach Change, Undo and the other apps
# without closing the Mini App. On any other view the app's own handlers run, as the app registered them.
EVE_JS = """(() => {
  const slug = location.pathname.split("/").filter(Boolean)[1] || "";
  const token = new URLSearchParams(location.search).get("t") || "";
  const body = (rest) => '{"t":' + JSON.stringify(token) + rest + "}";
  async function post(path, raw) {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "text/plain" }, body: raw,
      keepalive: raw.length < 60000 });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || ("HTTP " + r.status));
    return j;
  }
  let busy = false, next = null;       // next: { data, waiting: [[resolve, reject], ...] }, the newest value
  function pump() {
    if (busy || !next) return;
    const job = next; next = null; busy = true;
    post("/api/apps/" + slug + "/save", body(',"data":' + job.data))
      .then(() => job.waiting.forEach((w) => w[0](true)), (e) => job.waiting.forEach((w) => w[1](e)))
      .finally(() => { busy = false; pump(); });
  }
  window.eve = {
    slug,
    load: async () => (await post("/api/apps/" + slug + "/load", body(""))).data ?? null,
    save: (value) => new Promise((resolve, reject) => {
      const data = JSON.stringify(value);  // a snapshot now: later changes to the object are the next save's
      if (data === undefined) { reject(new Error("eve.save needs a JSON value")); return; }
      next = next || { waiting: [] };
      next.data = data; next.waiting.push([resolve, reject]);
      pump();
    }),
  };
  // What this page does on the real phone, sent once when it has settled and again after a new error (at most 3
  // reports): the Telegram it runs in, whether Telegram's native bridge is here (without it the MainButton and
  // BackButton do nothing), the MainButton's state, and the page's errors. The server logs it (phone_report).
  const errors = [];
  let reports = 0, timer = null;
  function report() {
    timer = null;
    if (reports >= 3) return;
    reports++;
    const w = window.Telegram && window.Telegram.WebApp, mb = w && w.MainButton;
    const bridge = window.TelegramWebviewProxy ? "proxy" : (window.external && window.external.notify) ? "external"
      : (window.parent !== window) ? "iframe" : "none";
    const info = { platform: w ? w.platform : "", version: w ? w.version : "", bridge,
      main_button: mb ? (mb.isVisible ? "shown " + JSON.stringify(mb.text || "") : "hidden") : "", errors: errors.slice(-5) };
    post("/api/apps/" + slug + "/report", body("," + JSON.stringify(info).slice(1, -1))).catch(() => {});
  }
  const later = (ms) => { if (!timer) timer = setTimeout(report, ms); };
  window.addEventListener("error", (e) => { errors.push(String(e.message || e.error || "error") + (e.lineno ? " @" + e.lineno : "")); later(1000); });
  window.addEventListener("unhandledrejection", (e) => { errors.push("promise: " + String((e.reason && e.reason.message) || e.reason)); later(1000); });
  window.addEventListener("load", () => later(3000));
  const tg = window.Telegram && window.Telegram.WebApp, bb = tg && tg.BackButton;
  if (bb && tg.isVersionAtLeast && tg.isVersionAtLeast("6.1")) {
    const show = bb.show, on = bb.onClick, own = [];
    let appShows = false;              // the app wants Back (a view below its first): its handlers run
    on.call(bb, () => { if (appShows) own.slice().forEach((f) => f()); else location.href = "/"; });
    show.call(bb);
    bb.show = () => { appShows = true; return bb; };
    bb.hide = () => { appShows = false; return bb; };
    bb.onClick = (f) => { if (typeof f === "function" && !own.includes(f)) own.push(f); return bb; };
    bb.offClick = (f) => { const i = own.indexOf(f); if (i >= 0) own.splice(i, 1); return bb; };
  }
  // The way to change this app: its chat on eve's home page (/?chat=<slug>), where the owner's signed
  // initData lives. The app only navigates there; it is never given the power to change apps or spend.
  // Telegram's Settings item in the Mini App's "..." menu (7.0+) goes there, and so does a small pencil in the
  // page's top right corner, beside the app's title, that scrolls away with the page (the maker is told to
  // keep that corner free, and app_check reports a control under it). The pencil lives in a
  // closed shadow root on <html>, with its host's position set inline and !important, so the app's own CSS
  // (a "button { ... }" rule, a body that is re-rendered) cannot restyle or remove it by accident.
  const toChat = () => { location.href = "/?chat=" + encodeURIComponent(slug); };
  const sb = tg && tg.SettingsButton;
  if (sb && tg.isVersionAtLeast && tg.isVersionAtLeast("7.0")) {
    try { sb.onClick(toChat); sb.show(); } catch (e) {}
  }
  function pencil() {
    if (!slug || document.querySelector("eve-change")) return;
    const host = document.createElement("eve-change");
    host.setAttribute("style", "all: initial !important; position: absolute !important; z-index: 2147483647 !important; "
      + "display: block !important; width: 44px !important; height: 44px !important; "
      + "top: calc(6px + var(--tg-safe-area-inset-top, 0px) + var(--tg-content-safe-area-inset-top, 0px)) !important; "
      + "right: calc(6px + var(--tg-safe-area-inset-right, 0px) + var(--tg-content-safe-area-inset-right, 0px)) !important;");
    const root = host.attachShadow({ mode: "closed" });
    root.innerHTML = '<style>button { all: initial; box-sizing: border-box; width: 44px; height: 44px; display: grid; '
      + 'place-items: center; cursor: pointer; border-radius: 22px; -webkit-tap-highlight-color: transparent; } '
      + 'span { width: 32px; height: 32px; border-radius: 16px; display: grid; place-items: center; '
      + 'font: 17px/1 -apple-system, system-ui, sans-serif; opacity: .8; '
      + 'background: var(--tg-theme-secondary-bg-color, rgba(127, 127, 127, .16)); '
      + 'color: var(--tg-theme-link-color, #2481cc); } '
      + 'button:focus-visible span { outline: 2px solid var(--tg-theme-link-color, #2481cc); outline-offset: 2px; } '
      + '</style><button type="button" aria-label="Change this app" title="Change this app">'
      + '<span aria-hidden="true">\u270e</span></button>';
    const btn = root.querySelector("button");
    btn.addEventListener("click", toChat);
    document.documentElement.appendChild(host);
    // The corner belongs to the app first: while one of its own controls is under the pencil (a header's
    // Settings button, a dialog's close), the pencil is hidden, so a tap there reaches the app. Checked again
    // after every change to the page, a scroll or a resize, at most once a frame.
    const TAP = "button,a[href],input,select,textarea,label,summary,[role=button],[role=tab],[role=link],"
      + "[role=checkbox],[role=switch],[role=radio],[role=menuitem],[role=option],[onclick]";
    let queued = false, hidden = false;
    const under = () => {
      const r = host.getBoundingClientRect();
      if (r.bottom <= 0 || r.top >= innerHeight) return hidden;      // scrolled away: nothing to decide
      const pts = [[r.left + r.width / 2, r.top + r.height / 2], [r.left + 8, r.top + 8], [r.right - 8, r.top + 8],
        [r.left + 8, r.bottom - 8], [r.right - 8, r.bottom - 8]];
      return pts.some(([x, y]) => {
        const el = document.elementsFromPoint(x, y).find((e) => e !== host);
        return !!(el && el !== document.documentElement && el !== document.body && el.closest(TAP));
      });
    };
    const settle = () => {
      queued = false;
      const now = under();
      if (now === hidden) return;
      hidden = now;                    // the host and its button both: the button's "all: initial" is visible
      [host, btn].forEach((e) => e.style.setProperty("visibility", now ? "hidden" : "visible", "important"));
    };
    const later = () => { if (!queued) { queued = true; requestAnimationFrame(settle); } };
    new MutationObserver(later).observe(document.documentElement, { subtree: true, childList: true, attributes: true,
      characterData: true });
    addEventListener("scroll", later, { passive: true, capture: true });
    addEventListener("resize", later);
    settle();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", pencil); else pencil();
})();
"""


def serve_app_html(html: str) -> str:
    """The app as served: Telegram's script and window.eve put in the head, ahead of the app's own code."""
    inject = ""
    if "telegram-web-app.js" not in html:
        inject += '<script src="https://telegram.org/js/telegram-web-app.js"></script>'
    inject += '<script src="/eve.js"></script>'
    m = re.search(r"<head[^>]*>", html, re.I)
    return html[:m.end()] + inject + html[m.end():] if m else inject + html
