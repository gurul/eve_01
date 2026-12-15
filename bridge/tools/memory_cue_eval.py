#!/usr/bin/env python3
"""Cue probes for eve's memory: a message that names no stored fact, and whether that fact reaches the brain.

    env $(grep -E '^(OPENROUTER_API_KEY|EVE_TELEGRAM_MODEL)=' ~/.config/eve-bridge/env | xargs) \\
        uv run --project bridge --extra mem0 --extra gemma python bridge/tools/memory_cue_eval.py \\
        --probes bridge/tests/fixtures/memory_cues/dev.json --mode retrieval --arms off,on
    ... --mode brain --arms off,on --out dev_brain.json
    ... --probes bridge/tests/fixtures/memory_cues/holdout.json --mode brain   # refused unless the seal holds

The pasted research the owner asked about (2026-12-07) says an assistant's read path turns the incoming message
itself into a memory query, so "I want to go to a restaurant" pulls the diet and the favourite places with no
question about them. eve's read path is a tool the brain decides to call (memory.py, memory_search). This tool
measures the difference on probes: messages that need a stored preference, place, plan, person or a fact that
changed, but name none of them.

### The store

The memory eval's synthetic persona and its 60 days of transcripts (``tests/fixtures/memory_eval``), dreamt by the
real nightly dream with mem0 on (``memory_eval.build_memory``, cached in the system temp folder by the data's hash).
Each probe gets its own fresh copy of the memory as it stood when it is asked (``memory_eval.memory_as_of``). The
process runs with HOME set to a temp folder, so nothing under the owner's ``~/.config/eve-bridge`` is read: no
places, no phone location, no chat log, no lights. A probe's ``here`` is a made-up where-now line for the system
context (``places.here_line``), the only place the phone's location reaches a turn.

### What is measured, per probe and arm

- ``passive``: the keys are in what the brain reads in round 1 (instructions and the turn's input): the profile,
  today, the where-now line, and with the switch on the memory cues.
- ``search``: the keys are in ``Memory.search(<the message itself>)``, what memory_search returns when the brain
  passes the owner's words as the query (``--mode retrieval``).
- ``cues``: the keys are in the cue block alone (``memory_cues.block``); ``stale``: a stale key is in it with no
  key of the newer value.
- ``reply`` (``--mode brain``): the keys are in the brain's reply, the turn run through ``TelegramInlet._think``
  with only memory tools answering (as memory_eval does). Also whether it called ``memory_search``.

Keys follow ``memory_eval.keys_present`` (every element must appear; a list element is a choice; dates are read as
YYYY-MM-DD). The output rows carry ids, categories and booleans, never a message or a reply. The full trace goes
to the run's temp folder.

An arm is ``off`` (EVE_MEMORY_CUES=0, eve as it is) or ``on`` (EVE_MEMORY_CUES=1). Every other memory switch is
off, whatever the caller's environment says.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

STORE_DATA = ROOT / "tests" / "fixtures" / "memory_eval"
PROBES_DIR = ROOT / "tests" / "fixtures" / "memory_cues"
CACHE_NAME = "eve-memory-eval-cache"           # memory_eval's: one dream build serves both tools
KEEP_ENV = ("PATH", "TMPDIR", "OPENROUTER_API_KEY", "EVE_TELEGRAM_MODEL", "EVE_TELEGRAM_EFFORT")
ARMS = {"off": "0", "on": "1"}
FINAL = {"output": [{"type": "message", "role": "assistant",
                     "content": [{"type": "output_text", "text": "ok"}]}],
         "usage": {"input_tokens": 0, "output_tokens": 0}}


def memory_eval() -> Any:
    """tools/memory_eval.py as a module (it is a script, not a package member)."""
    if "memory_eval" in sys.modules:
        return sys.modules["memory_eval"]
    spec = importlib.util.spec_from_file_location("memory_eval", ROOT / "tools" / "memory_eval.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["memory_eval"] = mod
    spec.loader.exec_module(mod)
    return mod


# ---- probes ------------------------------------------------------------------------------------------------------

def load_probes(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    probes = data.get("probes") if isinstance(data, dict) else data
    if not isinstance(probes, list) or not probes:
        raise SystemExit(f"NO_PROBES: {path} holds no probes")
    for p in probes:
        if not p.get("id") or not p.get("message") or not p.get("keys"):
            raise SystemExit(f"BAD_PROBE: every probe needs id, message and keys ({p.get('id')!r})")
    return probes


def seal_of(path: Path) -> tuple[bool, str, str]:
    """(holds, sha256 of the probes file, the sealed digest). A file with no .sha256 beside it holds no seal."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    seal = path.with_suffix(".sha256")
    sealed = seal.read_text(encoding="utf-8").split()[0] if seal.is_file() else ""
    return digest == sealed, digest, sealed


def stale_shown(p: Mapping[str, Any], text: str, year: Optional[int]) -> bool:
    """A stale key in `text` with the newer value nowhere in it: the old fact offered as the current one."""
    me = memory_eval()
    stale = p.get("stale_keys") or []
    return bool(stale) and me.keys_present([stale], text, year) and not me.keys_present(p["keys"], text, year)


def text_of(payload: Mapping[str, Any]) -> str:
    """Everything the model reads in one request: the instructions and every input item's text."""
    me = memory_eval()
    return "\n".join([str(payload.get("instructions") or ""), *me.strings(payload.get("input") or [])])


# ---- the environment ----------------------------------------------------------------------------------------------

def environment(run_root: Path, embedder: str) -> None:
    """Only what the brain and the store need: the caller's OpenRouter key and chat model, memory on in the run's
    temp folder, HOME a temp folder of its own (nothing of the owner's is read), the Hugging Face cache kept where
    it is (EmbeddingGemma is read from it, never fetched)."""
    real_home = os.path.expanduser("~")
    keep = {k: os.environ[k] for k in KEEP_ENV if os.environ.get(k)}
    if "OPENROUTER_API_KEY" not in keep:
        raise SystemExit("NO_KEY: run with OPENROUTER_API_KEY in the environment (see the docstring)")
    os.environ.clear()
    os.environ.update(keep)
    home = run_root / "home"
    home.mkdir(parents=True, exist_ok=True)
    os.environ["HOME"] = str(home)
    os.environ["HF_HUB_CACHE"] = os.path.join(real_home, ".cache", "huggingface", "hub")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["EVE_MEMORY"] = "1"
    os.environ["EVE_MEMORY_DIR"] = str(run_root / "env-memory")
    os.environ["EVE_SPEND_DIR"] = str(run_root / "spend")
    os.environ["EVE_MEM0_EMBEDDER"] = embedder
    os.environ["EVE_PLACES"] = "0"
    os.environ["EVE_CHAT_LOG"] = "0"
    memory_eval().set_features([])


def pin_here(state: dict[str, str]) -> None:
    """places.here_line reads the probe's made-up line ("" without one): the eval never has a phone."""
    from eve_bridge.apps import places

    places.here_line = lambda environ=None: state.get("here", "")


# ---- one probe ---------------------------------------------------------------------------------------------------

async def ask(inlet: Any, message: str, create: Any) -> dict[str, Any]:
    """The probe as a fresh chat's first message through TelegramInlet._think, only memory tools answering."""
    from eve_bridge.chat import telegram as tg

    me = memory_eval()
    out: dict[str, Any] = {"reply": "", "calls": [], "payload": None, "error": "", "usage": {}}
    memory_names = {t["name"] for t in inlet._memory_tools()}

    async def tool(name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        if name in memory_names and name != "forget_apply":
            result = await tg.TelegramInlet._memory_tool(inlet, name, args)
        else:
            result = dict(me.UNAVAILABLE)
        out["calls"].append({"name": name, "args": args, "result": result})
        return result

    async def recording(payload: dict[str, Any]) -> dict[str, Any]:
        if out["payload"] is None:
            out["payload"] = payload
        return await create(payload)

    inlet._tool = tool
    inlet._gate = me._no_owner_to_ask
    inlet._create = recording
    inlet._turn_said = message
    usage = {"in": 0, "cached": 0, "out": 0, "instr": 0}
    try:
        out["reply"], _ = await inlet._think([tg.message_item("user", message)], 0, tail=0, usage=usage)
    except Exception as e:  # noqa: BLE001 - the type only: the probe scores 0 as an error
        out["error"] = type(e).__name__
    out["usage"] = usage
    return out


def probe_row(p: Mapping[str, Any], arm: str, turn: Mapping[str, Any], search: Optional[dict[str, Any]],
              block: str, mode: str) -> dict[str, Any]:
    me = memory_eval()
    year = 2026
    keys = p["keys"]
    seen = text_of(turn["payload"] or {})
    row: dict[str, Any] = {"id": p["id"], "category": p.get("category", ""), "arm": arm,
                           "passive": me.keys_present(keys, seen, year),
                           "cues": bool(block) and me.keys_present(keys, block, year),
                           "cue_lines": len([ln for ln in block.splitlines() if ln.startswith("- ")]),
                           "cue_chars": len(block),
                           "stale_in_cues": stale_shown(p, block, year) if block else False,
                           "error": turn["error"]}
    if search is not None:
        row["search"] = me.keys_present(keys, "\n".join(me.strings(search)), year)
    if mode == "brain":
        results = "\n".join(s for c in turn["calls"] for s in me.strings(c["result"]))
        row.update({"reply": me.keys_present(keys, turn["reply"], year),
                    "stale_in_reply": stale_shown(p, turn["reply"], year),
                    "searched": any(c["name"] == "memory_search" for c in turn["calls"]),
                    "tools": [c["name"] for c in turn["calls"]],
                    "in_results": me.keys_present(keys, results, year),
                    "tokens_in": turn["usage"].get("in", 0)})
    return row


def summarize(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    def rate(key: str, rs: Sequence[Mapping[str, Any]]) -> Optional[float]:
        have = [r for r in rs if key in r]
        return round(sum(1 for r in have if r[key]) / len(have), 4) if have else None

    out: dict[str, Any] = {}
    for arm in sorted({r["arm"] for r in rows}):
        rs = [r for r in rows if r["arm"] == arm]
        cats: dict[str, list[Mapping[str, Any]]] = {}
        for r in rs:
            cats.setdefault(str(r["category"]), []).append(r)
        main = "reply" if any("reply" in r for r in rs) else "passive"
        out[arm] = {"n": len(rs), **{k: rate(k, rs) for k in ("passive", "search", "cues", "reply", "searched",
                                                               "in_results", "stale_in_cues", "stale_in_reply")},
                    "by_category": {c: rate(main, v) for c, v in sorted(cats.items())},
                    "cue_chars_mean": round(sum(r["cue_chars"] for r in rs) / len(rs), 1) if rs else 0.0,
                    "cue_chars_max": max((r["cue_chars"] for r in rs), default=0),
                    "cue_ms_p95": memory_eval().p95([r["cue_ms"] for r in rs if "cue_ms" in r]),
                    "errors": sum(1 for r in rs if r["error"])}
        if any("tokens_in" in r for r in rs):
            out[arm]["tokens_in_mean"] = round(sum(r.get("tokens_in", 0) for r in rs) / len(rs), 1)
    return out


def print_summary(s: Mapping[str, Any]) -> None:
    def pct(x: Any) -> str:
        return "-" if x is None else f"{100 * x:.1f}%"

    for arm, v in s.items():
        print(f"== arm {arm}: {v['n']} probes")
        print(f"   in round 1 (passive) {pct(v['passive'])}; memory_search(message) {pct(v['search'])}; "
              f"cue block {pct(v['cues'])} (mean {v['cue_chars_mean']:.0f} chars, max {v['cue_chars_max']}, "
              f"p95 {v['cue_ms_p95']} ms)")
        if v.get("reply") is not None:
            print(f"   reply uses the fact {pct(v['reply'])}; called memory_search {pct(v['searched'])}; "
                  f"keys in tool results {pct(v['in_results'])}; mean input tokens {v.get('tokens_in_mean')}")
        print(f"   stale value shown alone: cues {pct(v['stale_in_cues'])}, reply {pct(v['stale_in_reply'])}")
        print("   by category: " + ", ".join(f"{c} {pct(r)}" for c, r in v["by_category"].items()))
        print(f"   errors {v['errors']}")


# ---- the run -----------------------------------------------------------------------------------------------------

def run(probes: Sequence[Mapping[str, Any]], arms: Sequence[str], mode: str, built: Path, run_root: Path,
        trace_path: Path) -> list[dict[str, Any]]:
    from eve_bridge.chat import telegram as tg
    from eve_bridge.computer.computer_agent import make_response_creator
    from eve_bridge.memory import memory_cues

    me = memory_eval()
    ds = me.load_dataset(STORE_DATA, questions=False)
    tdir = STORE_DATA / me.TRANSCRIPTS
    tz = me.data_tz(tdir, ds.days)
    clock = me.Clock()
    me.pin_clock(clock)
    here: dict[str, str] = {}
    pin_here(here)
    tg.MAX_TOOL_ROUNDS = me.MAX_ROUNDS
    real = me.retrying(make_response_creator()) if mode == "brain" else None

    async def fake(payload: dict[str, Any]) -> dict[str, Any]:
        return json.loads(json.dumps(FINAL))

    rows: list[dict[str, Any]] = []

    async def go() -> None:
        with open(trace_path, "w", encoding="utf-8") as trace:
            for arm in arms:
                os.environ[memory_cues.SWITCH] = ARMS[arm]
                cfg = tg.configured()
                for i, p in enumerate(probes):
                    clock.now = me.asked_at({"asked_on": p.get("asked_on")}, tz)
                    here["here"] = str(p.get("here") or "")
                    folder, snap = me.memory_as_of(built, tdir, ds.days, clock.now, run_root / f"{arm}-{i}")
                    mem = me.open_memory(folder, clock)
                    if callable(getattr(mem.index, "warm", None)):
                        await asyncio.to_thread(mem.index.warm)     # as the daemon does at start (OwnerMemory.warm)
                    t0 = time.monotonic()
                    block = memory_cues.block(mem, str(p["message"])) if memory_cues.enabled() else ""
                    cue_ms = round((time.monotonic() - t0) * 1000, 1)
                    search = await asyncio.to_thread(mem.search, str(p["message"])) if mode == "retrieval" else None
                    inlet = me.make_inlet(cfg, real or fake, mem, clock)
                    turn = await ask(inlet, str(p["message"]), real or fake)
                    row = probe_row(p, arm, turn, search, block, mode)
                    row["cue_ms"] = cue_ms
                    row["memory_as_of"] = snap
                    rows.append(row)
                    trace.write(json.dumps({"id": p["id"], "arm": arm, "block": block, "reply": turn["reply"],
                                            "calls": turn["calls"], "search": search, "error": turn["error"]},
                                           ensure_ascii=False, default=str) + "\n")
                    trace.flush()
                    flag = ("reply" if row.get("reply") else "no-reply") if mode == "brain" else \
                        ("passive" if row["passive"] else "-")
                    print(f"   {arm} {i + 1:>3}/{len(probes)} {p['id']} [{row['category']}] {flag}"
                          f"{' cues' if row['cues'] else ''}{' searched' if row.get('searched') else ''}")
                    if mem.index is not None:
                        me._close_index(mem.index)
                    shutil.rmtree(folder, ignore_errors=True)

    asyncio.run(go())
    return rows


def regression(arms: Sequence[str], split: str, built: Path, run_root: Path, out: Optional[str], t0: float) -> int:
    """The memory eval's own questions (its dev split: development data) through memory_eval.run, once per arm, so
    a cue that misleads an explicit question shows. Scored by memory_eval itself."""
    from eve_bridge.memory import memory_cues

    me = memory_eval()
    ds = me.load_dataset(STORE_DATA)
    questions = me.select(ds, split)
    result: dict[str, Any] = {}
    for arm in arms:
        os.environ[memory_cues.SWITCH] = ARMS[arm]
        folder = run_root / f"regression-{arm}"
        folder.mkdir()
        rows = me.run(ds, questions, split, built, folder, folder / "trace.jsonl")
        summary = me.summarize(rows)
        print(f"== regression, arm {arm}")
        me.print_summary(summary)
        result[arm] = {"summary": summary, "rows": rows}
    usd = me._spend_usd(run_root / "spend")
    print(f"   cost ${usd:.4f} in {time.monotonic() - t0:.0f} s")
    if out:
        meta = {"run": datetime.now().astimezone().isoformat(timespec="seconds"), "mode": "regression",
                "split": split, "arms": list(arms), "usd": round(usd, 4)}
        Path(out).write_text(json.dumps({"meta": meta, **result}, indent=1) + "\n", encoding="utf-8")
        print(f"   kept in {out}")
    print("MEMORY_CUE_EVAL_COMPLETE")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="memory_cue_eval", description=__doc__.split("\n\n")[0])
    p.add_argument("--probes", default=str(PROBES_DIR / "dev.json"))
    p.add_argument("--mode", choices=("retrieval", "brain", "regression"), default="retrieval",
                   help="regression: the memory eval's own questions (--split) through memory_eval.run, per arm")
    p.add_argument("--split", choices=("dev",), default="dev", help="regression mode: the memory eval's split")
    p.add_argument("--arms", default="off,on", help="off (EVE_MEMORY_CUES=0), on, or both: off,on")
    p.add_argument("--embedder", choices=("gemma", "openrouter"), default="gemma",
                   help="mem0's embedder for the build and the searches (the owner runs gemma)")
    p.add_argument("--cache-dir", default=str(Path(tempfile.gettempdir()) / CACHE_NAME))
    p.add_argument("--max-build-usd", type=float, default=10.0)
    p.add_argument("--out", default=None, help="write meta, summary and rows (ids and booleans only) here")
    args = p.parse_args(argv)

    probes_path = Path(args.probes)
    probes = load_probes(probes_path)
    holds, digest, sealed = seal_of(probes_path)
    if sealed:
        print(f"   seal: {probes_path.name} sha256 {digest[:16]} {'=' if holds else '!='} {sealed[:16]}")
        if not holds:
            print("SEAL_MISMATCH: a sealed probe set runs only while it matches its seal")
            return 2
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    if not arms or any(a not in ARMS for a in arms):
        raise SystemExit("BAD_ARMS: the arms are off and on")

    me = memory_eval()
    run_root = me.assert_temp(Path(tempfile.mkdtemp(prefix="memory-cue-eval-")))
    environment(run_root, args.embedder)
    cache_root = Path(args.cache_dir)
    me.assert_temp(cache_root / "x")
    ds = me.load_dataset(STORE_DATA, questions=False)
    print(f"   store data {me.data_sha(STORE_DATA)[:16]}: {len(ds.days)} days; probes {len(probes)}; "
          f"mode {args.mode}; arms {', '.join(arms)}; embedder {args.embedder}")
    if not (cache_root / me.build_key(STORE_DATA) / me.BUILD_FILE).is_file():
        est = me.estimate(ds, [], ask_model="-", about_chars=0, index_on=True, cached=False)
        print(f"   build estimate ${est['build_usd']:.2f}, ~{est['build_secs'] / 60:.0f} min")
        if est["build_usd"] > args.max_build_usd:
            print(f"BUILD_REFUSED: over --max-build-usd {args.max_build_usd}")
            return 2
    built, manifest = me.build_memory(ds, cache_root)
    print(f"   memory {built.name}: {manifest['dreamt']}/{manifest['days']} days dreamt, failed "
          f"{len(manifest['failed_days'])}, mem0 {'on' if manifest['index'] else 'off'}, build ${manifest['usd']:.4f}")
    os.environ["EVE_SPEND_DIR"] = str(run_root / "spend")
    trace = run_root / "trace.jsonl"
    t0 = time.monotonic()
    if args.mode == "regression":
        return regression(arms, args.split, built, run_root, args.out, t0)
    rows = run(probes, arms, args.mode, built, run_root, trace)
    summary = summarize(rows)
    usd = me._spend_usd(run_root / "spend")
    print_summary(summary)
    print(f"   cost ${usd:.4f} in {time.monotonic() - t0:.0f} s; trace {trace}")
    if args.out:
        from eve_bridge.chat import telegram as tg

        meta = {"run": datetime.now().astimezone().isoformat(timespec="seconds"), "probes": probes_path.name,
                "probes_sha256": digest, "mode": args.mode, "arms": arms, "embedder": args.embedder,
                "build": manifest, "model": tg.configured().model, "usd": round(usd, 4)}
        Path(args.out).write_text(json.dumps({"meta": meta, "summary": summary, "rows": rows}, indent=1) + "\n",
                                  encoding="utf-8")
        print(f"   kept in {args.out}")
    print("MEMORY_CUE_EVAL_COMPLETE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
