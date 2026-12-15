"""`eve-bridge memory`: the memory folder (forget, dream, reindex) and the memory bus (tail, recall)."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from datetime import datetime
from typing import Any, Callable, Optional

NOT_REACHABLE = ("eve-bridge: the memory bus is not reachable at {url}. Start the daemon with "
                 "EVE_ROSBRIDGE=1 (see docs/memory-bus.md).")


def add_memory(sub: Any) -> None:
    p = sub.add_parser(
        "memory",
        help="eve's memory: forget, dream, reindex; or watch the memory bus (EVE_ROSBRIDGE=1)",
        description="forget: remove words from every memory store, after a preview and a yes. dream: run the "
                    "nightly dream now. reindex: rebuild the mem0 index from the transcripts. tail: print every "
                    "event on the memory bus. recall: search the owner's claude-mem for eve's memories "
                    "(EVE_CLAUDE_MEM=1). forget, dream and reindex need EVE_MEMORY=1; run dream and "
                    "reindex with the daemon stopped (the mem0 index takes one opener at a time).")
    memory_sub = p.add_subparsers(dest="memory_cmd")
    p_tail = memory_sub.add_parser("tail", help="Print one line per event until Ctrl-C")
    p_tail.add_argument("--url", default="ws://127.0.0.1:9090", help="rosbridge WebSocket URL")
    p_tail.add_argument("--topic", default="/eve/*", help="Topic, or a prefix ending in * (default /eve/*)")
    p_recall = memory_sub.add_parser("recall", help="Call /eve/memory/recall and print the results")
    p_recall.add_argument("query")
    p_recall.add_argument("--limit", type=int, default=5)
    p_recall.add_argument("--url", default="ws://127.0.0.1:9090", help="rosbridge WebSocket URL")
    p_forget = memory_sub.add_parser("forget", help="Count what matches in every store, then forget it on a yes")
    p_forget.add_argument("query", help="The words to forget; a phrase in double quotes matches as written")
    p_dream = memory_sub.add_parser("dream", help="Dream the due nights now, or one day with --day")
    p_dream.add_argument("--day", default=None, help="A transcript day, YYYY-MM-DD, dreamt again even if done")
    memory_sub.add_parser("reindex", help="Rebuild the mem0 index from every transcript day")

    def run(args: argparse.Namespace) -> int:
        if args.memory_cmd is None:
            p.print_help()
            return 1
        if args.memory_cmd in ("forget", "dream", "reindex"):
            return _run_memory_store(args)
        return _run_memory(args)

    p.set_defaults(run=run)


def _run_memory(args: Any) -> int:
    """``eve-bridge memory tail|recall``: a rosbridge client on the daemon's memory bus."""
    from ..memory.memory_bus import TOPICS

    async def tail() -> int:
        from websockets.asyncio.client import connect
        topics = ([args.topic] if not args.topic.endswith("*")
                  else [t for t in TOPICS if t.startswith(args.topic[:-1])] or [args.topic])
        try:
            async with connect(args.url, open_timeout=3) as ws:
                for i, topic in enumerate(topics):
                    await ws.send(json.dumps({"op": "subscribe", "id": f"tail-{i}", "topic": topic,
                                              "type": TOPICS.get(topic, "")}))
                print(f"memory: listening on {', '.join(topics)} (Ctrl-C to stop)", file=sys.stderr)
                async for raw in ws:
                    try:
                        msg = json.loads(raw)
                    except ValueError:
                        continue
                    if msg.get("op") != "publish":
                        continue
                    body = msg.get("msg") or {}
                    stamp = time.strftime("%H:%M:%S", time.localtime(float(body.get("time") or time.time())))
                    print(f"{stamp} {msg.get('topic')} {json.dumps(body, ensure_ascii=False)}", flush=True)
        except (OSError, asyncio.TimeoutError, ConnectionError) as e:
            print(NOT_REACHABLE.format(url=args.url) + f" ({type(e).__name__})", file=sys.stderr)
            return 2
        return 0

    async def recall() -> int:
        from websockets.asyncio.client import connect
        try:
            async with connect(args.url, open_timeout=3) as ws:
                await ws.send(json.dumps({"op": "call_service", "id": "recall-1", "service": "/eve/memory/recall",
                                          "args": {"query": args.query, "limit": args.limit}}))
                async with asyncio.timeout(20):
                    async for raw in ws:
                        msg = json.loads(raw)
                        if msg.get("op") != "service_response" or msg.get("id") != "recall-1":
                            continue
                        values = msg.get("values") or {}
                        if not msg.get("result", True) or values.get("error"):
                            print(f"recall: {values.get('error') or 'the service refused'}", file=sys.stderr)
                            return 1
                        results = values.get("results") or []
                        if not results:
                            print("recall: nothing found")
                        for r in results:
                            print(f"#{r.get('id', '?')} {r.get('time', '')} {r.get('title', '')}".rstrip())
                            if r.get("text"):
                                print(f"    {r['text']}")
                        return 0
        except (OSError, asyncio.TimeoutError, ConnectionError) as e:
            print(NOT_REACHABLE.format(url=args.url) + f" ({type(e).__name__})", file=sys.stderr)
            return 2
        print("recall: no answer from the service", file=sys.stderr)
        return 2

    try:
        return asyncio.run(tail() if args.memory_cmd == "tail" else recall())
    except KeyboardInterrupt:
        return 0


def _open_memory_store() -> Optional[tuple[Any, Any]]:
    """(RecallConfig, Memory) over the memory folder, for the offline memory commands. None (with a line on
    stderr) while memory is off or before the daemon has made the folder: the one-time move is the daemon's."""
    from ..memory import mem0_memory, recall, transcripts
    from ..memory import memory as memory_mod

    if not memory_mod.enabled():
        print("memory: off — set EVE_MEMORY=1 (as the daemon has it) to use this", file=sys.stderr)
        return None
    cfg = recall.configured()
    if not (cfg.store / memory_mod.MIGRATED_FILE).exists():
        print(f"memory: {cfg.store} is not set up yet — start the daemon once with EVE_MEMORY=1",
              file=sys.stderr)
        return None
    store = transcripts.Transcripts(transcripts.configured(), archive=cfg.archive_dir)
    memory = memory_mod.Memory(cfg, store, mem0_memory.shared(cfg))
    # The Telegram chat log, as the daemon keeps it: forget reaches it here too. The daemon reads the file again
    # before its next write when this process rewrote it (chat_log.ChatLog._refresh), so the forget holds.
    from ..chat import chat_log
    try:
        memory.chat_log = chat_log.open_configured()
    except Exception as e:  # noqa: BLE001 — without it, forget names the chat log as not covered
        print(f"memory: the Telegram chat log could not be opened ({type(e).__name__})", file=sys.stderr)
    return cfg, memory


def _run_memory_store(args: Any, ask: Optional[Callable[[str], str]] = None) -> int:
    """``eve-bridge memory forget|dream|reindex``: the memory folder itself, no daemon needed.
    Prints counts, never the matched words."""
    opened = _open_memory_store()
    if opened is None:
        return 1
    cfg, memory = opened

    if args.memory_cmd == "forget":
        preview = memory.forget_preview(args.query)
        if not preview.get("ok"):
            print(f"forget: {preview.get('reason') or 'refused'}", file=sys.stderr)
            return 1
        total = int(preview.get("total") or 0)
        if not total:
            print("forget: nothing in memory matches")
            return 0
        layers = ", ".join(f"{k} {v}" for k, v in (preview.get("layers") or {}).items())
        print(f"forget: {total} matching lines ({layers})")
        print(f"        not covered: {', '.join(preview.get('not_covered') or [])}")
        try:
            answer = (ask or input)("Forget them everywhere, for good? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("forget: nothing changed")
            return 0
        done = memory.forget_apply(str(preview.get("token") or ""))
        if not done.get("ok"):
            print(f"forget: {done.get('reason') or 'failed'}", file=sys.stderr)
            return 1
        layers = ", ".join(f"{k} {v}" for k, v in (done.get("layers") or {}).items())
        squashed = ", ".join(done.get("history_squashed") or []) or "none"
        print(f"forget: {done.get('total', 0)} lines forgotten ({layers}); history squashed: {squashed}")
        return 0

    if args.memory_cmd == "dream":
        from ..memory import dream, records

        if args.day is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.day):
            print("dream: --day takes YYYY-MM-DD", file=sys.stderr)
            return 2
        client = records.make_client()
        if client is None:
            print("dream: no model client (OPENROUTER_API_KEY and the openai SDK are needed)", file=sys.stderr)
            return 1
        if args.day is not None and args.day >= memory.transcripts.day_of(datetime.now()):
            # due_nights holds the current day back; --day must too. Dreamt now, it is marked dreamt, and
            # tonight's dream skips everything said after this.
            print(f"dream: {args.day} is not over yet; it is dreamt the night after", file=sys.stderr)
            return 2
        dreamer = dream.Dreamer(cfg, memory.transcripts, client, memory.index)
        days = [args.day] if args.day else dreamer.due_nights(datetime.now())
        if not days:
            print("dream: no night is due")
            return 0
        failed = 0
        for day in days:
            report = asyncio.run(dreamer.dream(day))
            if report.empty:
                print(f"dream: {day} — nothing said")
            elif report.dreamt:
                print(f"dream: {day} — {dreamer._summary(report)}")
            else:
                failed += 1
                print(f"dream: {day} — not dreamt (failed: {', '.join(report.failed)})", file=sys.stderr)
        return 1 if failed else 0

    # reindex
    from ..memory.mem0_memory import INGESTED_CONVS

    index = memory.index
    if index is None:
        print("reindex: the mem0 index is off (EVE_MEM0=0, or mem0ai is not installed)", file=sys.stderr)
        return 1
    try:
        (getattr(index, "home", None) or cfg.mem0_dir).joinpath(INGESTED_CONVS).unlink()  # this store's ledger
    except FileNotFoundError:
        pass
    except OSError as e:
        print(f"reindex: could not reset the index ledger ({type(e).__name__})", file=sys.stderr)
        return 1
    days = memory.transcripts.days()
    added = sum(int(index.ingest_day(memory.transcripts, day) or 0) for day in days)
    tidied = int(index.tidy() or 0)
    if getattr(index, "_mem", None) is None:
        print("reindex: the index did not open — stop the daemon first (one opener at a time)", file=sys.stderr)
        return 1
    print(f"reindex: {len(days)} days read, {added} memories added, {tidied} duplicates removed")
    return 0
