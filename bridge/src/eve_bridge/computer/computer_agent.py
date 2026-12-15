"""The browser lane's planner, and the Responses clients every chat and task call goes through.

`ComputerAgent.run_in_browser(goal)` is one task in eve's browser (browser_lane.py, through chrome_lane.py): one
planner call for a typed plan against the page's controls (plan_contract.py), walked by plan_executor.py, with at
most MAX_BROWSER_REPLANS more calls when a plan stops to look at a new page. A question is answered from the page's
text. A consequential step asks the human first (`ask_user`); with nobody listening the answer is "no". What the
lane cannot finish goes back to the caller with a note, and Codex (codex_computer.py) takes it. Every other desktop
task is Codex's from the start.

`cancel(reason)` interrupts the model call or the step in flight. Every run writes an action log (the plan, its
ledger, questions, the final answer and the bill, never a screenshot) under ~/.config/eve-bridge/agent-runs/.

`make_response_creator` and `make_stream_creator` are the model calls themselves, with the retry on a dropped TLS
connection; the chat, the chief and the evals use them too.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import ssl
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import urlsplit

from ..computer.agent_contract import AgentEvent  # noqa: F401 — defined there, re-exported for importers of this module
from ..core import consent, pricing, spend, turn_ledger
from ..models import anthropic_responses
from ..models import jev as jev_mod
from ..routing import lane_router, task_router

log = logging.getLogger(__name__)

DEFAULT_MODEL = "gpt-6.1-terra"   # owner, 2026-10-26: general computer use moves off astra; EVE_AGENT_MODEL overrides
DEFAULT_BROWSER_MODEL = "gpt-6-luna"
DEFAULT_API_TIMEOUT_SECS = 90.0 # measured max 5.2 s; SDK default 600 s is what made "stop" hang
RETRYABLE_API_ERRORS = frozenset({"APIConnectionError", "APITimeoutError", "RateLimitError", "InternalServerError"})
REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")   # openai 3.13 ReasoningEffort
DEFAULT_RUNS_DIR = "~/.config/eve-bridge/agent-runs"
DEFAULT_PLAN_EXEC_EFFORT = "low"           # the plan is short and typed
MAX_PLAN_CONFIRMS = 3                      # human yes/no questions one plan may ask
# The browser lane asks the planner again, with the new page's controls and what was already done, when a plan
# stops at a checkpoint or a question's page did not hold the answer. Before this every such stop handed the
# task off (tools/browser_model_eval.py, 2026-09-24: every model's tab/filter tasks ended at a checkpoint).
# Two re-plans at most: three plan calls in all, never an open-ended loop.
MAX_BROWSER_REPLANS = 2
GOAL_URL = re.compile(r"https?://[^\s<>\"'),;]+", re.I)


@dataclass(frozen=True)
class AgentConfig:
    enabled: bool = True
    model: str = DEFAULT_MODEL
    runs_dir: Path = Path(DEFAULT_RUNS_DIR).expanduser()
    api_timeout_secs: float = DEFAULT_API_TIMEOUT_SECS
    plan_exec_effort: str = DEFAULT_PLAN_EXEC_EFFORT


def browser_config(config: AgentConfig, environ: Any = None) -> AgentConfig:
    """Measured browser default; retain caller settings and explicit model overrides."""
    env = os.environ if environ is None else environ
    override = (env.get("EVE_BROWSER_MODEL") or "").strip()
    explicit_agent = (env.get("EVE_AGENT_MODEL") or "").strip()
    model = override or explicit_agent or (config.model if config.model != DEFAULT_MODEL else DEFAULT_BROWSER_MODEL)
    return replace(config, model=model)


def _effort(env: Any, key: str, default: str) -> str:
    raw = (env.get(key) or "").strip().lower()
    if not raw:
        return default
    if raw not in REASONING_EFFORTS:
        log.warning("agent: %s=%r is not one of %s; using %s", key, raw, "|".join(REASONING_EFFORTS), default)
        return default
    return raw


def configured(environ: Any = None) -> AgentConfig:
    env = os.environ if environ is None else environ
    raw = (env.get("EVE_COMPUTER_CONTROL") or "").strip().lower()
    return AgentConfig(
        enabled=raw not in ("0", "false", "no", "off"),
        model=(env.get("EVE_AGENT_MODEL") or DEFAULT_MODEL).strip() or DEFAULT_MODEL,
        runs_dir=Path((env.get("EVE_AGENT_RUNS_DIR") or DEFAULT_RUNS_DIR)).expanduser(),
        plan_exec_effort=_effort(env, "EVE_PLAN_EXEC_REASONING", DEFAULT_PLAN_EXEC_EFFORT),
    )


class Cancelled(Exception):
    pass


def _same_page(a: str, b: str) -> bool:
    """Two URLs for the same page: host (without www.) and path (without a trailing slash) and query."""
    pa, pb = urlsplit(a), urlsplit(b)
    host = lambda p: (p.hostname or "").removeprefix("www.")  # noqa: E731
    return bool(host(pa)) and host(pa) == host(pb) and pa.path.rstrip("/") == pb.path.rstrip("/") and pa.query == pb.query


def _nothing_left(raw: Any) -> bool:
    """A browser re-plan that answers with no steps and without declining: the planner saw nothing left to do.
    parse_plan rejects it (a plan the executor could run needs steps), so the lane decides what it means."""
    return isinstance(raw, dict) and raw.get("needs_eyes") is not True and raw.get("steps") == []


def _closing_say(plan: Any, entries: list[dict[str, Any]]) -> str:
    """What the executor would have said had a plan's closing checkpoint been its end: its final_say when every
    applied step was confirmed, the executor's own "couldn't confirm" wording otherwise, "" when nothing ran.
    Measured on tools/browser_model_eval.py (2026-09-24, reservation_form, gpt-6-astra): a booking made and
    confirmed was handed off only because a checkpoint closed the plan."""
    from ..computer.plan_executor import Entry, _say

    ledger = [Entry(int(e.get("index") or 0), str(e.get("step") or ""), str(e.get("effect") or "refused"))
              for e in entries if e.get("effect") != "refused"]
    if not ledger or any(e.effect == "suspected_noop" for e in ledger):
        return ""
    return _say(plan, ledger)


def response_text(response: dict[str, Any]) -> str:
    """The reply's text, checked first. These requests carry no tools, so a function call is an error. A message
    whose `phase` is "commentary" (openai 3.13) counts only when the reply holds nothing else."""
    if response.get("status") != "completed" or response.get("error"):
        err = response.get("error") or {}
        msg = err.get("message", "") if isinstance(err, dict) else str(err)
        raise RuntimeError(f"Responses API did not complete (status {response.get('status')!r}) {msg}".strip())
    if not isinstance(response.get("id"), str) or not isinstance(response.get("output"), list):
        raise RuntimeError("malformed Responses API reply")
    texts: list[str] = []
    finals: list[str] = []
    for item in response["output"]:
        if item.get("type") == "function_call":
            raise RuntimeError(f"unexpected function call {item.get('name')!r}")
        if item.get("type") != "message":
            continue
        final = str(item.get("phase") or "") != "commentary"
        for part in item.get("content") or []:
            if part.get("type") == "output_text" and part.get("text"):
                piece = part["text"]
            elif part.get("type") == "refusal":
                piece = part.get("refusal") or "I can't do that."
                final = True
            else:
                continue
            texts.append(piece)
            if final:
                finals.append(piece)
    return "\n".join(finals).strip() or "\n".join(texts).strip()


# ---- the agent -------------------------------------------------------------------------


class ComputerAgent:
    """One task in the browser. See the module docstring for the contract."""

    def __init__(
        self,
        create_response: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
        config: Optional[AgentConfig] = None,
        on_event: Optional[Callable[[AgentEvent], None]] = None,
        ask_user: Optional[Callable[[str], Awaitable[str]]] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        browser: Any = None,                        # browser_lane.BrowserLane, when EVE_BROWSER_ATTACH is on
    ) -> None:
        self.create_response = create_response
        self.browser = browser
        self.config = config or AgentConfig()
        self.on_event = on_event or (lambda _e: None)
        self.ask_user = ask_user
        self._clock = clock
        self._sleep = sleep
        self._cancel = asyncio.Event()
        self._cancel_reason = ""
        self._t0 = 0.0
        self.running = False
        self.goal = ""
        self.final: Optional[str] = None
        self.run_log: Optional[Path] = None

    # -- the human's handles --
    def steer(self, text: str) -> bool:
        if not self.running:
            return False
        self._log({"steer": text})
        return True

    def cancel(self, reason: str = "") -> None:
        if not self._cancel_reason:
            self._cancel_reason = reason
        self._cancel.set()

    def status(self) -> dict[str, Any]:
        return {"running": self.running, "goal": self.goal, "final": self.final}

    # -- the loop --
    async def run_in_browser(self, goal: str) -> tuple[str, str]:
        """Only the browser lane's turn (``_browser_first``): plan once against the lane's page and execute it,
        asking the human before any sensitive step. Returns (answer,
        "") when the plan finished or the human said no, ("", note) when it did part of the job — the caller
        hands the rest, with the note, to another agent (chrome_lane.py: Codex). Never raises for a lane
        failure; a cancel answers "Stopped"."""
        if self.browser is None:
            return "", ""
        self._t0 = self._clock()
        self.goal, self.running, self.final = goal, True, None
        self._cancel.clear()
        self._cancel_reason = ""
        self._bill_tokens = {"in": 0, "cached": 0, "out": 0}
        self._bill_calls = 0
        self._jev_before = jev_mod.METER.snapshot()
        self._open_log(goal)
        try:
            answer, note = await self._browser_first(goal)
        except Cancelled:
            reason = self._cancel_reason
            answer, note = ("Stopped." if not reason else f"Stopped: {reason}."), ""
            self._log({"cancelled": reason})
        finally:
            self.running = False
        self.final = answer or None
        self._log({"final": answer, "browser_only": True, "handed_on": bool(not answer and note)})
        self._log({"bill": self.bill()})
        return answer, note

    # -- the bill per task (the Jev Engineering article: "track the bill per completed task") --
    def _meter(self, response: Any) -> None:
        """Count one Responses call's usage towards this run's bill. Every model call goes through here."""
        usage = response.get("usage") if isinstance(response, dict) else None
        self._bill_calls += 1
        if isinstance(usage, dict):
            t = pricing.responses_tokens(usage)
            for k in self._bill_tokens:
                self._bill_tokens[k] += t[k]

    def bill(self) -> dict[str, Any]:
        """Model tokens and USD at the grounded rates (pricing.py), Jev calls, tokens and USD since the run
        began, and the wall seconds. `usd` is null for a model the table does not know: never a guess."""
        usd = pricing.estimate_openai_cost(self.config.model, {
            "input_tokens": self._bill_tokens["in"], "output_tokens": self._bill_tokens["out"],
            "input_tokens_details": {"cached_tokens": self._bill_tokens["cached"]}})
        jev_d = jev_mod.Meter.delta(self._jev_before, jev_mod.METER.snapshot())
        jev_usd = pricing.estimate_jev_cost(jev_d["input_tokens"])
        total = None if usd is None else round(usd + jev_usd, 6)
        return {"model": self.config.model, "calls": self._bill_calls, "tokens": dict(self._bill_tokens),
                "usd": None if usd is None else round(usd, 6),
                "jev": {**jev_d, "usd": round(jev_usd, 6)},
                "total_usd": total, "secs": round(self._clock() - self._t0, 2)}

    async def _interruptible(self, aw: Awaitable[Any]) -> Any:
        """Await `aw`, but let cancel() win at once (the SDK's own timeout is long)."""
        task = asyncio.ensure_future(aw)
        waiter = asyncio.ensure_future(self._cancel.wait())
        done, _ = await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
        if task in done:
            waiter.cancel()
            return task.result()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise Cancelled()

    async def _create(self, req: dict[str, Any]) -> dict[str, Any]:
        """responses.create with one retry after 1 s on a transient API error. Every model call of a run goes
        through here (the plans and the page read), so this is where the daily spend meter reads it."""
        try:
            response = await self.create_response(req)
        except Exception as e:  # noqa: BLE001
            name = type(e).__name__
            if name not in RETRYABLE_API_ERRORS:
                raise
            log.warning("agent: %s; retrying once", name)
            self._log({"turn": 0, "retry": name})
            await self._sleep(1.0)
            response = await self.create_response(req)
        spend.record_response(spend.TASKS, response, model=str(req.get("model") or self.config.model))
        return response

    async def _browser_first(self, goal: str) -> tuple[str, str]:
        """One plan, executed against the page. Returns (answer, "") when done, ("", note) otherwise."""
        try:
            return await self._plan_once(goal, self.browser)
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 — a browser that fails hands the task on, it never fails it
            log.warning("agent: browser lane failed (%s: %s); handing the task on", type(e).__name__, e)
            self._log({"turn": 0, "browser": {"error": f"{type(e).__name__}: {e}"[:200]}})
            return "", ""

    async def _plan_once(self, goal: str, worker: Any) -> tuple[str, str]:
        """Plan once, execute without a planner turn between steps or at the end. `worker` is the browser lane.

        Returns (what to say, "") when the plan ran to a code-checked finish or the human said no, and ("", a
        [note] for Codex) otherwise: a plan that cannot be made, parsed or finished costs one short call, and
        Codex starts from the page as the executor left it. A consequential step asks the human directly
        (`_ask`), with no planner turn; nothing in a plan can pre-approve one.

        Three things measured on tools/browser_model_eval.py (2026-09-24): a blank page with a URL in the
        request opens that URL before planning, so the planner sees the site instead of declining an empty
        outline; a checkpoint, or a question whose page did not hold the answer, asks the planner again with the
        new page and the steps already done (MAX_BROWSER_REPLANS); and a question is answered only from the
        page's text, never with the executor's "Done: open url …" sentence."""
        from . import plan_contract as pc

        t0 = self._clock()
        outline = await self._interruptible(worker.outline())
        done: list[str] = []                        # every step applied, across plans, in order
        if not outline.get("lines"):
            outline = await self._open_named_page(goal, worker, outline, done)
        if outline.get("blocked"):
            return str(outline["blocked"]), ""          # a bot check (browser_lane.browser_blocker): say so, no hand-off
        # A question is navigation plus a read of the page's text (browser_lane.page_text), not
        # "needs eyes": plan only the way to the page, then answer from what it says.
        reads = lane_router.is_question(goal) or bool(task_router.TELL_ME.search(goal))
        approved: dict[str, str] = {}
        asked = 0
        again = ""
        closing = ""                                 # what the last plan would have said, had its checkpoint been its end
        result: dict[str, Any] = {}
        for attempt in range(1 + MAX_BROWSER_REPLANS):
            if attempt:
                outline = await self._interruptible(worker.outline())
                if outline.get("blocked"):
                    return str(outline["blocked"]), ""
            req = pc.plan_request(self.config.model, goal,
                                  outline=[str(x) for x in outline.get("lines") or []],
                                  effort=self.config.plan_exec_effort,
                                  timeout=self.config.api_timeout_secs, reads=reads,
                                  site=str(outline.get("site") or "") or urlsplit(str(outline.get("url") or "")).hostname or "",
                                  done=done, again=again, current_url=str(outline.get("url") or ""),
                                  vault=[str(x) for x in outline.get("vault") or []])
            try:
                response = await self._interruptible(self._create(req))
                self._meter(response)
                raw = json.loads(response_text(response))
                plan = None if (reads or attempt or done) and _nothing_left(raw) else pc.parse_plan(raw, goal)
            except Cancelled:
                raise
            except Exception as e:  # noqa: BLE001 — no plan is "Codex does it", never a failed task
                self._log({"turn": 0, "plan": {"error": f"{type(e).__name__}: {e}"[:200], "attempt": attempt,
                                               "secs": round(self._clock() - t0, 2)}})
                return "", self._handoff_note(done, again or "no plan")
            if plan is None:
                # The planner looked at the page (a question's, or one steps were already applied to)
                # and saw nothing left to do.
                self._log({"turn": 0, "plan": {"steps": [], "nothing_left": True, "attempt": attempt,
                                               "secs": round(self._clock() - t0, 2)}})
                if reads:
                    said = await self._read_answer(goal, worker)
                    return (said, "") if said else ("", self._handoff_note(done, "the page now open did not show the answer"))
                if closing:
                    return closing, ""
                return "", self._handoff_note(done, "the planner saw nothing left to do")
            plan_dict = {**pc.plan_to_dict(plan), "app": str(outline.get("app") or "")}
            plan_dict["here"] = pc.bare_host(outline.get("url"))     # the page it was planned on: a search there
                                                                     # counts (plan_contract.url_query_matches)
            self._log({"turn": 0, "plan": {**plan_dict, "secs": round(self._clock() - t0, 2), "attempt": attempt,
                                           "outline_lines": len(outline.get("lines") or [])}})
            if plan.needs_eyes:
                return "", self._handoff_note(done, again or "the planner needs to see the page")
            approved = {}
            start = 0
            ran: list[dict[str, Any]] = []                # this plan's ledger, across the human's yeses
            rejected = False                              # its success check held before step 1 (plan_executor)
            for _ in range(MAX_PLAN_CONFIRMS + 1):
                result = await self._interruptible(worker.run_plan(plan_dict, goal, start=start, approved=approved,
                                                                   success_rejected=rejected))
                rejected = rejected or bool(result.get("success_rejected"))
                self._log({"turn": 0, "ledger": result})
                ran += list(result.get("ledger") or [])
                for entry in result.get("ledger") or []:
                    if entry.get("effect") != "refused":
                        done.append(str(entry.get("step") or ""))
                        self._emit("progress", str(entry.get("step") or ""), 0)
                if result.get("status") != "needs_human":
                    break
                start = int(result.get("next_index") or 0)
                what = str(result.get("confirm") or "this step")
                if asked >= MAX_PLAN_CONFIRMS:
                    break
                question = f"Should I go ahead: {what}?"
                self._emit("ask", question, 0)
                said = await self._ask(question)
                asked += 1
                self._log({"turn": 0, "ask": question, "answer": said})
                if not consent.approves(said):                  # fail-closed: "yeah no" is not a yes
                    return f"Okay, I stopped before that: {what}.", ""
                approved[str(start)] = what
            status = str(result.get("status") or "")
            if status == "blocked":                  # a step landed on a bot check: never clicked, never handed off
                return str(result.get("sentence") or ""), ""
            ran_all = int(result.get("next_index") or 0) >= len(plan.steps)
            # The planner leaves final_say empty exactly when the answer must be read off the page (READ
            # instructions); a plan with its own sentence ("Here is the top headline.") keeps it. A plan whose
            # every step ran is read even when its own `success` guess was not on the page: the read decides.
            if reads and not plan.final_say:
                if status in ("complete", "checkpoint") or (status == "partial" and ran_all):
                    said = await self._read_answer(goal, worker)
                    if said:
                        log.info("agent: plan and page read in %.2f s", self._clock() - t0)
                        return said, ""
                    again = "the page now open did not show the answer"
                    continue
                break                                # a question is never answered with "Done: open url …"
            if status == "complete" and result.get("sentence"):
                log.info("agent: plan ran in %.2f s with %d planner call%s", self._clock() - t0, attempt + 1,
                         "" if attempt == 0 else "s")
                return str(result["sentence"]), ""
            if status == "checkpoint":
                again = "the plan stopped at a checkpoint to look at the new page"
                closing = _closing_say(plan, ran) if ran_all else ""
                continue
            break
        else:                                        # the re-plan budget ran out
            return "", self._handoff_note(done, again)
        return "", self._handoff_note(done, str(result.get("reason") or result.get("status") or ""))

    async def _open_named_page(self, goal: str, worker: Any, outline: dict[str, Any], done: list[str]) -> dict[str, Any]:
        """A blank page and a URL in the request: open it, then plan against the site. Measured on
        tools/browser_model_eval.py (2026-09-24, search_then_link and help_read_after_nav from a blank tab):
        with "none readable" as the outline gpt-6-astra and gpt-6-luna declined as needs_eyes, and the others
        opened the site and stopped at a checkpoint to look. Anything else keeps the blank outline."""
        m = GOAL_URL.search(goal)
        if not m:
            return outline
        url = m.group(0).rstrip(".!?:")
        if _same_page(url, str(outline.get("url") or "")):
            return outline                           # already open: a page with no controls (a table) stays as it is
        try:
            said = await self._interruptible(worker.open_url(url))
            again = await self._interruptible(worker.outline())
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 — the plan's own open_url step is the fallback
            log.info("agent: could not open %s before planning (%s)", url, type(e).__name__)
            return outline
        done.append(f"open url {url}")
        self._emit("progress", str(said), 0)
        self._log({"turn": 0, "browser": {"opened_before_planning": url}})
        return again

    @staticmethod
    def _handoff_note(done: list[str], why: str) -> str:
        """The [note] Codex starts from, "" when nothing was applied at all."""
        if not done:
            return ""
        return ("\n\n[note] Before you started, a plan already did, in order: " + "; ".join(done)
                + f". It stopped there ({why or 'unfinished'}). Start from the screenshot; do not repeat those steps.")

    async def _read_answer(self, goal: str, worker: Any) -> str:
        """Answer a question from the page the plan left on screen: its visible text, one short text-only call.
        "" on any failure (the caller then does what it would have done without the read)."""
        from . import plan_contract as pc

        try:
            page = await self._interruptible(worker.page_text())
            if page.get("blocked"):
                self._log({"turn": 0, "read": {"url": page.get("url"), "blocked": True}})
                return str(page["blocked"])
            if page.get("signed_out"):
                host = urlsplit(str(page.get("url") or "")).hostname or "that site"
                said = f"You're not signed in to {host.removeprefix('www.')} in Chrome, so I couldn't check."
                self._log({"turn": 0, "read": {"url": page.get("url"), "signed_out": True}})
                return said
            req = pc.read_request(self.config.model, goal, page, effort=self.config.plan_exec_effort,
                                  timeout=self.config.api_timeout_secs)
            response = await self._interruptible(self._create(req))
            self._meter(response)
            said = " ".join(response_text(response).split())
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            self._log({"turn": 0, "read": {"error": f"{type(e).__name__}: {e}"[:200]}})
            return ""
        self._log({"turn": 0, "read": {"url": page.get("url"), "chars": len(str(page.get("text") or "")),
                                       "answer": said[:200]}})
        if said.rstrip(".").lower() == pc.READ_NOT_FOUND.rstrip(".").lower():
            return ""                                   # not on the page: not an answer — the caller hands it on
        return said

    async def _ask(self, question: str) -> str:
        if self.ask_user is None:
            return "no (nobody is listening right now — do not proceed with that action)"
        try:
            answer = (await self.ask_user(question)).strip()
        except Exception as e:  # noqa: BLE001
            log.warning("agent: ask_user failed: %s", e)
            return "no (could not reach the human — do not proceed with that action)"
        return answer or "no (no answer — do not proceed with that action)"

    def _emit(self, kind: str, text: str = "", turn: int = 0) -> None:
        try:
            self.on_event(AgentEvent(kind, text, turn))
        except Exception:  # noqa: BLE001
            log.exception("agent: on_event failed")

    # -- action log --
    def _open_log(self, goal: str) -> None:
        try:
            self.config.runs_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
            self.run_log = self.config.runs_dir / f"{stamp}.jsonl"
            # the chat turn that started this run (turn_ledger.py), both ways: its trace id in this header, and
            # this log's name in the turn's ledger rows, so `eve-bridge trace <id>` finds the run
            trace = turn_ledger.current_trace()
            self._log({"goal": goal, "model": self.config.model, **({"trace": trace} if trace else {})})
            turn_ledger.link("agent_run", self.run_log.stem)
        except OSError as e:
            log.warning("agent: cannot write the action log (%s)", e)
            self.run_log = None

    def _log(self, entry: dict[str, Any]) -> None:
        if self.run_log is None:
            return
        try:
            with self.run_log.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"t": round(self._clock(), 3), **entry}, ensure_ascii=False) + "\n")
        except OSError:
            pass


# ---- the real Responses client --------------------------------------------------------


def _openai_client(api_key: Optional[str], client: Any) -> Any:
    """The Responses client: ``client`` (tests), else the openai SDK on OpenRouter with OPENROUTER_API_KEY
    (openrouter.py; owner, 2026-10-08: one key for every model). ``api_key`` overrides the OpenRouter key."""
    if client is not None:
        return client
    from ..models import openrouter

    return openrouter.async_client(api_key)


# The SDK retries its own connection errors, but a TLS read that fails AFTER the handshake comes out of anyio
# as a bare ssl.SSLError (anyio/streams/tls.py re-raises everything but an EOF), which httpcore2 leaves unmapped
# and the SDK neither wraps nor retries (openai/_httpx2.py request_exceptions: httpx2.RequestError only). Live,
# 2026-09-28: three phone-call turns in one morning died on one each, "telegram: turn failed: SSLError".
#
# One immediate retry on the same client was not enough. Live, 2026-09-30 11:11:31: "TLS dropped mid-request
# (SSLV3_ALERT_BAD_RECORD_MAC); once more", then 120 ms later "turn failed: SSLError". The retry went back into
# the same AsyncOpenAI client, so the same httpx connection pool, with no pause. httpcore2 closes only the one
# connection that raised (http11.py _response_closed); any other keep-alive connection in that pool is handed
# out first, and one opened in the same window is as stale as the one that just failed. The cure: each retry
# waits a moment and goes out on a NEW client (a new pool, so a new TCP and TLS connection), and the old
# client is closed once nothing is using it.
TLS_BACKOFF: tuple[float, ...] = (0.3, 1.0)     # the wait before each retry, one entry per retry
TLS_RETRIES = len(TLS_BACKOFF)                  # so at most three tries


def is_connection_drop(e: BaseException) -> bool:
    """The connection to the model broke before its answer arrived: a TLS drop, a reset socket, or the SDK's
    own connection error after its retries. Not an API refusal, not a bug in eve."""
    if isinstance(e, (ssl.SSLError, ConnectionError)):
        return True
    try:
        from openai import APIConnectionError
    except ImportError:  # pragma: no cover — openai is a dependency
        return False
    return isinstance(e, APIConnectionError)


class _ClientSlot:
    """The client the next call uses, and a way to swap it for a fresh one after a TLS drop.

    A swapped-out client is closed as soon as no call is still using it (a concurrent turn that is mid-request
    on the old client finishes there first). With a fixed ``client`` (tests) and no factory, a swap hands back
    the same object, as before."""

    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory
        self.client = factory()
        self._busy: dict[int, int] = {}
        self._retired: dict[int, Any] = {}

    def lease(self) -> Any:
        c = self.client
        self._busy[id(c)] = self._busy.get(id(c), 0) + 1
        return c

    async def release(self, c: Any) -> None:
        n = self._busy.get(id(c), 1) - 1
        if n > 0:
            self._busy[id(c)] = n
            return
        self._busy.pop(id(c), None)
        old = self._retired.pop(id(c), None)
        if old is not None:
            await _close_quietly(old)

    def replace(self, bad: Any) -> None:
        """Called by a call whose request on ``bad`` dropped: the next lease is a new client. A second call
        that dropped on the same ``bad`` finds it already replaced and shares the new one."""
        if self.client is not bad:
            return
        fresh = self._factory()
        if fresh is bad:
            return
        self.client = fresh
        self._retired[id(bad)] = bad            # closed by the release of its last lease


async def _close_quietly(client: Any) -> None:
    close = getattr(client, "close", None)
    if close is None:
        return
    try:
        result = close()
        if asyncio.iscoroutine(result):
            await result
    except Exception as e:  # noqa: BLE001 — a broken pool failing to close is not the caller's problem
        log.debug("responses: closing a dropped client failed: %s", type(e).__name__)


def _slot(api_key: Optional[str], client: Any, client_factory: Optional[Callable[[], Any]]) -> _ClientSlot:
    if client_factory is not None:
        return _ClientSlot(client_factory)
    if client is not None:
        return _ClientSlot(lambda: client)
    return _ClientSlot(lambda: _openai_client(api_key, None))


def make_response_creator(api_key: Optional[str] = None, client: Any = None, *,
                          client_factory: Optional[Callable[[], Any]] = None,
                          sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                          ) -> Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]:
    """responses.create as a dict-in/dict-out coroutine (the seam tests fake). ``client``, ``client_factory``
    and ``sleep`` are for tests. A TLS drop is retried after TLS_BACKOFF on a fresh client. That is safe: the
    request is a model call with no side effect of its own, and a tool call it asks for runs only after its
    answer has arrived, which a dropped request never did."""
    slot = _slot(api_key, client, client_factory)
    seamed = client is not None or client_factory is not None     # a test's own client answers every model
    claude = anthropic_responses.Client()

    async def create(request: dict[str, Any]) -> dict[str, Any]:
        if not seamed and anthropic_responses.wanted(request):
            # a Claude model: Anthropic's own API on the owner's Anthropic key (the SDK retries a dropped connection)
            return await anthropic_responses.create(request, claude.get())
        for attempt in range(TLS_RETRIES + 1):
            c = slot.lease()
            try:
                r = await c.responses.create(**request)
            except ssl.SSLError as e:
                if attempt == TLS_RETRIES:
                    raise
                slot.replace(c)
                log.warning("responses: TLS dropped mid-request (%s); retrying in %.1f s on a new connection",
                            e.reason or type(e).__name__, TLS_BACKOFF[attempt])
            else:
                return r.model_dump(exclude_none=True)
            finally:
                await slot.release(c)
            await sleep(TLS_BACKOFF[attempt])
        raise AssertionError("unreachable")

    return create


def make_stream_creator(api_key: Optional[str] = None, client: Any = None, *,
                        client_factory: Optional[Callable[[], Any]] = None,
                        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                        ) -> Callable[[dict[str, Any], Callable[[str], None]], Awaitable[dict[str, Any]]]:
    """responses.create, streamed: ``on_text`` gets each piece of the reply's text as it is written, and the
    finished response comes back as the same dict ``make_response_creator`` returns (the Telegram call reads a
    reply out a sentence at a time, telegram.SentenceStream). A TLS drop is retried as there, but only while
    nothing has been handed to ``on_text``: once a sentence is being read out, a retry would read it out twice."""
    slot = _slot(api_key, client, client_factory)
    seamed = client is not None or client_factory is not None
    claude = anthropic_responses.Client()

    async def create(request: dict[str, Any], on_text: Callable[[str], None]) -> dict[str, Any]:
        if not seamed and anthropic_responses.wanted(request):
            return await anthropic_responses.stream(request, on_text, claude.get())
        for attempt in range(TLS_RETRIES + 1):
            spoke = False
            c = slot.lease()
            try:
                async with c.responses.stream(**request) as stream:
                    async for event in stream:
                        if getattr(event, "type", "") == "response.output_text.delta":
                            spoke = True
                            on_text(event.delta)
                    final = await stream.get_final_response()
            except ssl.SSLError as e:
                if attempt == TLS_RETRIES or spoke:
                    raise
                slot.replace(c)
                log.warning("responses: TLS dropped mid-stream (%s); retrying in %.1f s on a new connection",
                            e.reason or type(e).__name__, TLS_BACKOFF[attempt])
            else:
                return plain_response(final.model_dump(exclude_none=True))
            finally:
                await slot.release(c)
            await sleep(TLS_BACKOFF[attempt])
        raise AssertionError("unreachable")

    return create


def plain_response(response: dict[str, Any]) -> dict[str, Any]:
    """A streamed response as ``responses.create`` returns it. The SDK's stream helper adds what it parsed
    (``parsed_arguments`` on a strict tool's call, ``parsed`` on text), and the API refuses those fields when the
    call is sent back as input in the next round: live, 2026-09-25, a rundown on a phone call failed with
    "Unknown parameter: 'input[2].parsed_arguments'" (the Composio tools are strict)."""
    for item in response.get("output") or []:
        if isinstance(item, dict):
            item.pop("parsed_arguments", None)
            for part in item.get("content") or []:
                if isinstance(part, dict):
                    part.pop("parsed", None)
    return response
