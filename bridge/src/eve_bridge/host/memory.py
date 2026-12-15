"""The daemon's memory: the store, the nightly dream, the memory bus and its sinks, closing up at shutdown."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any, Optional

from ..memory import dream as dream_mod
from ..memory import mem0_memory
from ..memory import memory as memory_mod
from ..memory import recall as recall_mod
from ..memory import records as records_mod
from ..memory import transcripts as transcripts_mod
from .common import log

# Memory (owner, 2026-09-23). A voice conversation opens with today's lines only when they are built this fast;
# shutdown gives the close markers and then the background work (the dream) this long.
TODAY_BUILD_SECS = 0.05
CLOSE_MARKERS_SECS = 3.0
DRAIN_SECS = 12.0

class MemoryHost:
    """Opens, feeds and closes eve's memory (memory.py, dream.py, memory_bus.py)."""

    def _build_memory(self) -> Optional["memory_mod.Memory"]:
        """The memory stack, or None while memory is off. Synchronous (renames and a few git calls): run()
        calls it on a worker thread.

        The move comes first and only with memory on (owner, 2026-09-23): with memory off nothing under
        ~/.config/eve-bridge is touched. After the move the records folder is a repository of its own
        again (the old one went to the archive), sealed so it can never be pushed."""
        if not memory_mod.enabled():
            log.info("memory: off (EVE_MEMORY) — nothing said is kept, and prompts carry no memory")
            return None
        cfg = self._recall_cfg
        try:
            memory_mod.migrate(cfg, recall_mod.legacy_store(), recall_mod.legacy_mem0())
        except Exception as e:  # noqa: BLE001 - a failed move leaves the old store where it was
            log.warning("memory: the move to the memory folder failed (%s) — the old store is untouched",
                        type(e).__name__)
        records_mod.ensure_repo(cfg.records_dir)
        transcripts = transcripts_mod.Transcripts(transcripts_mod.configured(), archive=cfg.archive_dir)
        index = mem0_memory.shared(cfg)
        log.info("memory: on — transcripts, records%s", ", mem0 index" if index is not None else " (no mem0 index)")
        if index is not None and mem0_memory.embedder_of() == "gemma":
            # the local embedder loads in ~3 s; loaded now, the first search is not the one that waits
            threading.Thread(target=index.warm, name="mem0-warm", daemon=True).start()
        return memory_mod.Memory(cfg, transcripts, index, background=True)   # only the daemon runs the index worker

    async def _open_memory(self) -> None:
        try:
            self._memory = await asyncio.to_thread(MemoryHost._build_memory, self)
        except Exception as e:  # noqa: BLE001 - memory is a nicety: the daemon runs without it
            log.warning("memory: could not open (%s) — running without memory", type(e).__name__)
            self._memory = None

    def _start_dream(self) -> Optional[asyncio.Task[Any]]:
        """The nightly dream, held in `_background` so shutdown drains it instead of cancelling it.
        No memory or no model client (records.make_client logs why): no dream."""
        memory = getattr(self, "_memory", None)
        if memory is None:
            return None
        client = records_mod.make_client()
        if client is None:
            return None
        dreamer = dream_mod.Dreamer(self._recall_cfg, memory.transcripts, client, memory.index)
        task = asyncio.create_task(dreamer.loop(self._shutdown), name="memory-dream")
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    async def _close_open_conversations(self) -> None:
        """A restart must not leave a conversation open in the transcripts: the voice session and the text
        inlet write their own close markers on the way out, and this is the backstop for any that did not
        (a task cancelled before it ran). A conversation that wrote nothing gets nothing."""
        memory = getattr(self, "_memory", None)
        if memory is None:
            return
        inlet = getattr(self, "_telegram", None)
        open_convs = [("voice", getattr(self, "_voice_conv", "")),
                      ("telegram", str(getattr(inlet, "_conv", None) or "") if inlet is not None else "")]
        store = memory.transcripts

        def close_all() -> int:
            closed = 0
            for ch, conv in open_convs:
                if not conv:
                    continue
                lines = store.conv_lines(conv)
                if lines and not any(ln.get("kind") == "close" for ln in lines):
                    closed += bool(store.close(ch, conv))
            return closed

        try:
            closed = await asyncio.wait_for(asyncio.to_thread(close_all), timeout=CLOSE_MARKERS_SECS)
        except Exception as e:  # noqa: BLE001 - shutting down: best effort
            log.warning("memory: close markers not written at shutdown (%s)", type(e).__name__)
            return
        if inlet is not None and getattr(inlet, "_conv", None) is not None:
            inlet._conv = None                   # closed above: a late _close_chat must not close it twice
        self._voice_conv = ""
        if closed:
            log.info("memory: %d open conversation(s) closed at shutdown", closed)

    async def _drain_background(self) -> None:
        """Wait up to DRAIN_SECS for background work (the nightly dream) to finish, then cancel
        whatever is left."""
        pending = [t for t in list(getattr(self, "_background", ()) or ()) if not t.done()]
        if not pending:
            return
        done, still = await asyncio.wait(pending, timeout=DRAIN_SECS)
        for t in still:
            t.cancel()
        if still:
            await asyncio.gather(*still, return_exceptions=True)
            log.warning("shutdown: %d background task(s) cut off after %.0f s", len(still), DRAIN_SECS)

    async def _voice_memory(self, memory: Optional["memory_mod.Memory"]) -> tuple[str, str, str]:
        """(conv, today, backend_today) for a new voice conversation. The two today blocks are built on
        a worker thread within TODAY_BUILD_SECS: a slow disk opens the conversation without them rather
        than holding the owner's first word."""
        if memory is None:
            return "", "", ""
        conv = memory.transcripts.new_conv("voice")

        def build() -> tuple[str, str]:
            return (memory.today(transcripts_mod.VOICE_CHARS, style="voice"),
                    memory.today(transcripts_mod.BACKEND_CHARS))

        try:
            today, backend_today = await asyncio.wait_for(asyncio.to_thread(build), timeout=TODAY_BUILD_SECS)
        except asyncio.TimeoutError:
            log.info("memory: today's lines took over %.0f ms — this conversation opens without them",
                     TODAY_BUILD_SECS * 1000)
            today = backend_today = ""
        except Exception as e:  # noqa: BLE001
            log.warning("memory: today's lines unavailable (%s)", type(e).__name__)
            today = backend_today = ""
        return conv, today, backend_today

    async def _start_memory_sinks(self) -> None:
        """Attach the opt-in sinks (memory_bus.configured). A sink that cannot start is logged and
        skipped: the daemon boots the same with the flags on and the modules absent or the port busy."""
        cfg = self._bus_cfg
        self.bus.register_service("/eve/memory/recall", lambda args: MemoryHost._recall_service(self, args))
        self.bus.subscribe("/eve/memory/remember", lambda topic, msg: MemoryHost._on_remember(self, msg))
        rosbridge_url, claude_url = "off", "off"
        if cfg.rosbridge:
            try:
                from ..memory.rosbridge import RosbridgeServer
                server = RosbridgeServer(self.bus, host=cfg.rosbridge_host, port=cfg.rosbridge_port)
                await server.start()
                self._rosbridge = server
                rosbridge_url = server.url
            except (ImportError, OSError) as e:
                log.warning("memory bus: rosbridge did not start (%s: %s)", type(e).__name__, e)
        if cfg.claude_mem:
            try:
                from ..memory.claude_mem import ClaudeMemMirror, ClaudeMemSink
                sink = ClaudeMemSink(self.bus, project="eve", url=cfg.claude_mem_url)
                sink.start()
                self._claude_mem_sink = sink
                claude_url = cfg.claude_mem_url or getattr(sink, "url", "on")
                if cfg.mirror:
                    mirror = ClaudeMemMirror(self.bus, url=cfg.claude_mem_url)
                    mirror.start()
                    self._claude_mem_mirror = mirror
            except (ImportError, OSError) as e:
                log.warning("memory bus: claude-mem did not start (%s: %s)", type(e).__name__, e)
        log.info("memory bus: rosbridge %s, claude-mem %s, mirror %s", rosbridge_url, claude_url,
                 "on" if self._claude_mem_mirror is not None else "off")

    async def _stop_memory_sinks(self) -> None:
        mirror, self._claude_mem_mirror = self._claude_mem_mirror, None
        if mirror is not None:
            await asyncio.to_thread(mirror.stop)
        sink, self._claude_mem_sink = self._claude_mem_sink, None
        if sink is not None:
            await asyncio.to_thread(sink.stop)
        server, self._rosbridge = self._rosbridge, None
        if server is not None:
            await server.stop()

    def _publish_observation(self, rec: Any) -> None:
        """A diary thought the diary KEPT. Never an unwritten candidate, never a photo."""
        self.bus.publish("/eve/memory/observation", {
            "thought": str(getattr(rec, "thought", "")),
            "observations": list(getattr(rec, "observations", []) or []),
            "changed": list(getattr(rec, "changed", []) or []),
            "tags": list(getattr(rec, "tags", []) or []),
            "importance": int(getattr(rec, "importance", 0) or 0),
            "novelty": int(getattr(rec, "novelty", 0) or 0),
            "time": float(getattr(rec, "ts", 0.0) or time.time()),
        })

    def _on_remember(self, msg: dict[str, Any]) -> None:
        """Someone on the bus asked eve to keep a line. eve never stars for itself, and a bus line is not
        something the owner said: it becomes one transcript line (channel "bus", a tool line) for the nightly
        dream to judge, beside everything else that day. With memory off it is dropped."""
        text = " ".join(str(msg.get("text") or "").split())[:500]
        if not text:
            return
        memory = getattr(self, "_memory", None)
        if memory is None:
            log.info("memory bus: remember dropped — memory is off")
            return
        title = " ".join(str(msg.get("title") or "").split())[:80]
        line = f"{title}: {text}" if title else text
        store = memory.transcripts
        try:
            conv = store.new_conv(transcripts_mod.BUS)
            kept = store.append(transcripts_mod.BUS, conv, "system", "tool", line, tool="remember")
            if kept:
                store.close(transcripts_mod.BUS, conv)
        except Exception as e:  # noqa: BLE001 - a bus line never costs the daemon
            log.warning("memory bus: remember not kept (%s)", type(e).__name__)
            return
        log.info("memory bus: remember -> %s", "a transcript line" if kept else "not written")

    async def _recall_service(self, args: dict[str, Any]) -> dict[str, Any]:
        """/eve/memory/recall: search the owner's claude-mem for eve's memories."""
        if self._claude_mem_sink is None:
            return {"results": [], "error": "claude-mem is off (EVE_CLAUDE_MEM=1)"}
        from ..memory.claude_mem import recall
        query = " ".join(str(args.get("query") or "").split())[:500]
        try:
            limit = max(1, min(int(args.get("limit", 5)), 20))
        except (TypeError, ValueError):
            limit = 5
        results = await asyncio.to_thread(recall, query, limit, self._bus_cfg.claude_mem_url)
        return {"results": list(results or [])}
