#!/usr/bin/env python3
"""A stand-in for eve's link door, for looking at the chat in the simulator (docs/app-chat.md, "The design hook").

    python3 ios/EveLink/tools/fake_link.py [port] [lines]     # 127.0.0.1:8765, the whole conversation
    SIMCTL_CHILD_EVE_PAIR_URL='evelink://pair?u=http://127.0.0.1:8765&t=design-design-design-design-design' \\
      xcrun simctl launch booted com.github.eve-bridge.EveLink -eveScreen chat

It answers the chat's requests with a made-up conversation: prose, every example card from the daemon's own
reference (bridge/src/eve_bridge/link/json_render_prompt.txt), a picture, a file, sources, a reaction, a card in the older
format, an older page for infinite scroll, topics, and a turn that streams a reply with a card a few characters at a
time. Nothing here is real, nothing is stored, and it listens on this Mac only. Any token is accepted.

A sent message picks the reply: "card" streams a card, "photo" sends a picture mid-turn, "slow" waits before the
first word, "fail" refuses the turn, and anything else gets a short plain answer.

It also lists one app, Movement, and answers its sheet with a made-up day: a walk round the reservoir in New York's
Central Park, a ten-minute hole in it, and two places (-eveScreen apps -eveControl movement, docs/movement.md).
"""

from __future__ import annotations

import base64
import json
import math
import re
import struct
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

REFERENCE = Path(__file__).resolve().parents[3] / "bridge" / "src" / "eve_bridge" / "json_render_prompt.txt"
DAY, OLD_DAY = "2026-01-05", "2026-01-04"
ID1, ID2 = "0123456789abcdef0123456789abcdef", "fedcba9876543210fedcba9876543210"


def png(width: int, height: int, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> bytes:
    """A small gradient picture, made here so no image file is needed."""
    rows = b""
    for y in range(height):
        f = y / max(1, height - 1)
        rows += b"\x00" + bytes(int(a + (b - a) * f) for a, b in zip(top, bottom)) * width

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


PICTURE = png(320, 220, (255, 170, 90), (70, 60, 140))
THUMB = "data:image/png;base64," + base64.b64encode(png(96, 66, (255, 170, 90), (70, 60, 140))).decode()


def examples() -> list[str]:
    """Every example block in the daemon's reference, as the fenced text a reply holds."""
    text = REFERENCE.read_text(encoding="utf-8") if REFERENCE.exists() else ""
    return re.findall(r"```json-render\n.*?\n```", text, re.DOTALL)


CARDS = examples()
LEGACY = '```openui-lang\nroot = Card([t])\nt = TextContent("An older card")\n```'
MARKDOWN = """Here is **everything markdown** in one reply, with a [link](https://example.com/a) and `inline code`.

## A heading

- A bullet with *emphasis*
- Another, with a nested list:
  1. First
  2. Second

> A quote, for good measure.

| Train | Time | Cost |
|:--|--:|--:|
| Morning | 4 h 10 min | $89 |
| Evening | 4 h 25 min | $64 |

```swift
let answer = 6 * 7
print(answer)
```

That is all of it."""


class Chat:
    """The made-up conversation, and the lines added while this runs."""

    def __init__(self) -> None:
        self.lock = threading.Condition()
        self.old: list[dict[str, Any]] = []
        self.rows: list[dict[str, Any]] = []
        self.reactions: dict[str, str] = {"turn-0001": "🏆"}
        self.bookmarked: set[str] = set()
        self.busy = False
        now = time.time()
        for i in range(60):
            who = "owner" if i % 2 == 0 else "eve"
            words = f"An older question, number {i // 2 + 1}?" if who == "owner" else f"An older answer, number {i // 2 + 1}."
            self.old.append(self.row(OLD_DAY, i + 1, who, words, now - 90000 + i * 30))
        say = lambda who, text, **extra: self.rows.append(  # noqa: E731
            self.row(DAY, len(self.rows) + 1, who, text, now - 4000 + len(self.rows) * 150, **extra))
        say("owner", "Show me what a reply can hold.", rid="turn-0001")
        say("eve", MARKDOWN)
        for n, card in enumerate(CARDS):
            say("owner", f"And card number {n + 1}?")
            say("eve", f"Here it is.\n\n{card}\n\nAnything else?")
        say("owner", "Take a photo of the desk.", attachments=[
            {"id": ID2, "name": "notes.pdf", "kind": "pdf"}])
        say("eve", "", kind="media", attachments=[{"id": ID1, "name": "desk.png", "kind": "image", "thumb": THUMB}])
        say("eve", "That is the desk. You like the lamp on the left.", sources=[
            {"kind": "fact", "text": "Likes the lamp on the left side of the desk.", "when": "Jan 2"},
            {"kind": "said", "text": "You: move the lamp back to the left.", "when": "Mon 9:00"}])
        say("eve", f"An older card:\n\n{LEGACY}")

    @staticmethod
    def row(day: str, index: int, role: str, text: str, t: float, **extra: Any) -> dict[str, Any]:
        return {"id": f"{day}:{index}", "role": role, "text": text, "t": t, "via": "app", "kind": "say", **extra}

    def add(self, role: str, text: str, **extra: Any) -> None:
        with self.lock:
            self.rows.append(self.row(DAY, len(self.rows) + 1, role, text, time.time(), **extra))
            self.lock.notify_all()

    def cursor(self) -> str:
        return f"c{len(self.rows)}"

    def after(self, cursor: str, wait: float) -> dict[str, Any]:
        seen = int(cursor[1:]) if re.fullmatch(r"c\d+", cursor) else len(self.rows)
        with self.lock:
            if len(self.rows) <= seen and wait > 0:
                self.lock.wait(timeout=wait)
            return {"ok": True, "messages": self.rows[seen:], "cursor": self.cursor(), "busy": self.busy,
                    "reactions": dict(self.reactions)}

    def topics(self) -> dict[str, Any]:
        def topic(first: str, last: str, title: str, preview: str, count: int, ago: float) -> dict[str, Any]:
            return {"id": first, "first_id": first, "last_id": last, "started_at": time.time() - ago - 600,
                    "ended_at": time.time() - ago, "count": count, "title": title, "preview": preview,
                    "bookmarked": first in self.bookmarked}

        topics = [topic(f"{DAY}:1", f"{DAY}:{len(self.rows)}", "What a reply can hold", "Cards, a photo, sources.",
                        len(self.rows), 60),
                  topic(f"{OLD_DAY}:1", f"{OLD_DAY}:60", "Older questions", "An older answer, number 30.", 60, 90000),
                  topic("2025-12-20:1", "2025-12-20:9", "Planning the spring trip", "Two routes compared.", 9, 1.4e6)]
        return {"ok": True, "topics": topics, "bookmarked": [t for t in topics if t["bookmarked"]]}


CHAT = Chat()


# The Movement sheet's pins (made-up spots by the walk), newest first; "pin" and "unpin" change them until the stand-in stops.
PINS: list[dict[str, Any]] = [
    {"id": 2, "name": "Rowboat dock", "note": "bring coffee", "address": "East Dr", "lat": 40.78412, "lon": -73.96035,
     "at": int(time.time()) - 1500},
    {"id": 1, "name": "W 86th St", "note": None, "address": "W 86th St", "lat": 40.78795, "lon": -73.96655,
     "at": int(time.time()) - 2 * 86400},
]


def movement_act(body: dict[str, Any]) -> dict[str, Any]:
    """The sheet's pin and unpin (bridge movement.py's shape): today, with ``pinned`` or ``unpinned``."""
    extra: dict[str, Any] = {}
    if body.get("action") == "pin":
        fix = body.get("fix") if isinstance(body.get("fix"), dict) else {}
        if not isinstance(fix.get("lat"), (int, float)) or not isinstance(fix.get("lon"), (int, float)):
            return {"ok": False, "ui": 1, "line": "The pin was not kept: lat must be a number."}
        pin = {"id": max((p["id"] for p in PINS), default=0) + 1,
               "name": str(body.get("name") or fix.get("place") or time.strftime("Pin, %b %d %H:%M"))[:60],
               "note": None, "address": fix.get("place"), "lat": fix["lat"], "lon": fix["lon"], "at": int(time.time())}
        PINS.insert(0, pin)
        extra["pinned"] = {"id": pin["id"], "name": pin["name"]}
    else:
        before = len(PINS)
        PINS[:] = [p for p in PINS if p["id"] != body.get("id")]
        extra["unpinned"] = len(PINS) < before
    return {**movement(None), **extra}


def movement(day: str | None) -> dict[str, Any]:
    """The Movement sheet's answer for one day (bridge movement.py's shape). Today has the walk; other days are empty.
    Every day carries the pins."""
    today = time.strftime("%Y-%m-%d")
    earlier = [time.strftime("%Y-%m-%d", time.localtime(time.time() - d * 86400)) for d in (1, 3)]
    day = day if day and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else today
    out: dict[str, Any] = {"day": day, "today": today, "days": [today, *earlier], "distance_m": 0, "moving_s": 0,
                           "fixes": 0, "points": [], "stays": [], "last_fix_age_s": None, "pins": list(PINS)}
    if day != today:
        return {"ok": True, "ui": 1, "status": "No movement recorded", "line": "", "controls": [], "movement": out}
    start = int(time.time()) - 3600
    points = []
    for i in range(90):                             # the loop, one point every 20 s
        t = 2 * math.pi * i / 96 - math.pi / 2
        points.append([40.7858 + 0.0041 * math.sin(t) + 0.0012 * math.cos(t),
                       -73.9624 + 0.0046 * math.cos(t), start + i * 20, 6])
    for i in range(12):                             # ten minutes unseen, then a straight leg east
        points.append([40.7821 - 0.00012 * i, -73.9588 + 0.00035 * i, start + 90 * 20 + 600 + i * 15, 9])
    points = [[round(a, 5), round(b, 5), at, acc] for a, b, at, acc in points]
    flat = [(lat * 111_320, lon * 84_300) for lat, lon, _, _ in points]      # metres, near enough at this latitude
    meters = sum(math.dist(flat[i - 1], flat[i]) for i in range(1, len(points)) if points[i][2] - points[i - 1][2] <= 300)
    out.update(distance_m=round(meters), moving_s=89 * 20 + 11 * 15, fixes=len(points), points=points,
               stays=[{"name": "Home", "lat": points[0][0], "lon": points[0][1], "from": start - 3 * 3600,
                       "to": start, "label": "home"},
                      {"name": "Reservoir Cafe", "lat": points[-1][0], "lon": points[-1][1],
                       "from": points[-1][2], "to": None, "label": None}],
               last_fix_age_s=int(time.time()) - points[-1][2])
    return {"ok": True, "ui": 1, "status": f"{meters / 1000:.1f} km",
            "line": f"Moving {round(out['moving_s'] / 60)} min · 2 places", "controls": [], "movement": out}


class Door(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("fake link: " + fmt % args + "\n")

    def answer(self, status: int, body: Any, kind: str = "application/json") -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/api/link/messages":
            if "before" in query:
                first_new = query["before"].startswith(DAY)
                self.answer(200, {"ok": True, "messages": CHAT.old if first_new else [], "more": False,
                                  "cursor": "", "busy": False})
            elif "after" in query:
                self.answer(200, CHAT.after(query["after"], min(25.0, float(query.get("wait", "0") or 0))))
            else:
                self.answer(200, {"ok": True, "messages": CHAT.rows, "cursor": CHAT.cursor(), "busy": CHAT.busy,
                                  "reactions": dict(CHAT.reactions)})
        elif url.path == "/api/link/topics":
            self.answer(200, CHAT.topics())
        elif url.path == f"/api/link/file/{ID1}":
            self.answer(200, PICTURE, "image/png")
        elif url.path == "/api/link/muse":
            self.answer(200, {"ok": True, "available": False, "on": False})
        elif url.path == "/api/link/controls":
            self.answer(200, {"ok": True, "lights": [], "spotify": False, "firetv": False,
                              "apps": [{"id": "movement", "title": "Movement", "symbol": "figure.walk",
                                        "detail": "Where you moved", "sheet": "native"}]})
        else:
            self.answer(404, {"ok": False, "error": "not in the stand-in"})

    def do_POST(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = {}
        if url.path == "/api/link/turn":
            self.turn(body if isinstance(body, dict) else {})
        elif url.path == "/api/link/topics/bookmark":
            topic, on = str(body.get("topic")), body.get("on") is True
            (CHAT.bookmarked.add if on else CHAT.bookmarked.discard)(topic)
            self.answer(200, {"ok": True})
        elif url.path == "/api/link/track":         # a tracking session's batch: counted, not kept
            points = body.get("points") if isinstance(body, dict) else None
            self.answer(200, {"ok": True, "kept": len(points) if isinstance(points, list) else 0})
        elif url.path == "/api/link/controls/movement":
            if isinstance(body, dict) and body.get("action") in ("pin", "unpin"):
                self.answer(200, movement_act(body))
                return
            asked = body.get("day") if isinstance(body, dict) and body.get("action") == "day" else None
            self.answer(200, movement(asked if isinstance(asked, str) else None))
        else:
            self.answer(404, {"ok": False, "error": "not in the stand-in"})

    def turn(self, body: dict[str, Any]) -> None:
        text, rid = str(body.get("text") or ""), str(body.get("client_id") or "")
        low = text.lower()
        if "fail" in low:
            self.answer(503, {"ok": False, "error": "eve's chat isn't running"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        CHAT.busy = True
        CHAT.add("owner", text, rid=rid)
        if rid:
            CHAT.reactions[rid] = "👀"
        if "card" in low and CARDS:
            reply = f"Here is one.\n\n{CARDS[len(CHAT.rows) % len(CARDS)]}\n\nTap a choice, or ask for another."
        elif "photo" in low:
            reply = "Here it is."
            CHAT.add("eve", "", kind="media", attachments=[{"id": ID1, "name": "desk.png", "kind": "image", "thumb": THUMB}])
        else:
            reply = f"You said: {text.splitlines()[0][:200]}. This is the stand-in, so that is all I know."
        try:
            self.wfile.write(b": ping\n\n")
            self.wfile.flush()
            time.sleep(4 if "slow" in low else 0.6)
            for i in range(0, len(reply), 12):
                event = {"choices": [{"index": 0, "delta": {"content": reply[i:i + 12]}}]}
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.05)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except OSError:
            pass                                    # the app stopped reading (Stop, or the background)
        finally:
            CHAT.busy = False
            CHAT.add("eve", reply)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    if len(sys.argv) > 2:                           # show only the first N lines, to look at a card further up
        del CHAT.rows[int(sys.argv[2]):]
    print(f"fake link: http://127.0.0.1:{port} with {len(CARDS)} example cards", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Door).serve_forever()
