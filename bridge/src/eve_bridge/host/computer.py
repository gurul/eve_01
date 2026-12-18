"""Tasks on this Mac: the agent for one, the lanes it may take, and asking the owner about Chrome."""

from __future__ import annotations

import asyncio
import os
from typing import Any, Optional

from ..computer.codex_computer import CodexComputerAgent
from ..models import openrouter
from .common import log


class ComputerHost:
    """Builds the agent for a computer task and stops a running one."""

    @staticmethod
    def _warn_removed_computer(environ: Optional[Any] = None) -> bool:
        """EVE_COMPUTER once chose the desktop executor (Codex or Holo). Holo was removed on 2026-09-30, so
        Codex is the only one: a leftover EVE_COMPUTER=holo logs one warning and tasks run on Codex."""
        env = os.environ if environ is None else environ
        if (env.get("EVE_COMPUTER") or "").strip().lower() != "holo":
            return False
        log.warning("agent: EVE_COMPUTER=holo is set, but Holo was removed (2026-09-30); tasks run on Codex")
        return True

    def _make_agent(self, on_event: Any, ask_user: Any, *, floor: Optional[str] = None) -> Any:
        """Codex computer use, behind the launch reflex (app_reflex.py): "open Spotify" is `open -a`,
        with Jev for wording the rules do not know; everything else is Codex's.

        ``floor="codex"`` (OpenTable's browser search): Codex and nothing else: no reflex and no other
        body (the web reader, the Chrome lane), so the act the owner approved goes whole to the agent that asks
        before a consequential step."""
        from ..computer import app_reflex

        warm = getattr(self, "_codex_warm", None)       # codex_warm.py: a Codex agent already started
        make_inner = ((lambda: warm.take(on_event, ask_user)) if warm is not None
                      else (lambda: CodexComputerAgent(on_event=on_event, ask_user=ask_user)))
        if floor == "codex":
            agent = app_reflex.ReflexFirstAgent(make_inner, on_event, enabled=False,
                                                on_done=warm.kick if warm is not None else (lambda: None))
            self._active_agent = agent
            return agent
        agent = app_reflex.ReflexFirstAgent(make_inner, on_event, asker=app_reflex.jev_asker(),
                                            quit_asker=app_reflex.jev_quit_asker(),
                                            enabled=app_reflex.reflexes_on(),
                                            on_done=warm.kick if warm is not None else (lambda: None),
                                            desk=ComputerHost._desk(self),
                                            **ComputerHost._bodies(self, make_inner, on_event, ask_user))
        self._active_agent = agent
        return agent

    def _desk(self) -> Any:
        """desk_lane.DeskLane.attempt, made once for the daemon's life, or None with EVE_DESK_LANE=0."""
        from ..computer import desk_lane

        if not desk_lane.enabled():
            return None
        if getattr(self, "_desk_lane", None) is None:
            self._desk_lane = desk_lane.DeskLane()
            log.info("desk lane: on — keyword-decided clicks on the frontmost window before Codex")
        return self._desk_lane.attempt

    def _bodies(self, make_inner: Any, on_event: Any, ask_user: Any) -> dict[str, Any]:
        """ReflexFirstAgent's bodies beside Codex, and the one router that picks between them: Jev first
        (browser_router.py: the web reader for a public-web reading task, web_reader.py), then the Chrome lane's rule
        for a web goal, else Codex. {} when neither extra body is on: every task stays Codex's.

        With EVE_BROWSER_POLAR=1 the browser is the last resort (owner, 2026-10-24: "only browser for when it
        can't use anything else"): a reading task the web reader cannot answer goes to Polar's agent, not to
        Codex in the owner's Chrome."""
        from ..computer import polar_lane, web_reader

        chrome = ComputerHost._chrome_body(self, make_inner, on_event, ask_user)
        reader_on = web_reader.configured().enabled
        reader_route = ComputerHost._reader_route(self) if reader_on else None
        if reader_route is None:
            return chrome
        chrome_route = chrome.get("route_body")
        polar = polar_lane.configured()

        async def route_body(goal: str) -> str:
            if polar.enabled and polar_lane.named(goal, polar):
                return "polar"                   # the owner named the browser: not the web reader's to try first
            try:
                body = await asyncio.to_thread(reader_route, goal)
            except Exception as e:  # noqa: BLE001 — a router that fails keeps the task on the owner's computer
                log.warning("web reader: the Jev router failed (%s)", type(e).__name__)
                body = "codex"
            if body == "web":
                return body
            return await chrome_route(goal) if chrome_route is not None else "codex"

        reader_fallback = (lambda: polar_lane.PolarAgent(polar, on_event, ask_user)) if polar.enabled else make_inner
        return {**chrome, "route_body": route_body,
                "bodies": {"web": lambda: web_reader.WebReaderAgent(reader_fallback, on_event, ask_user)}}

    def _reader_route(self) -> Any:
        """browser_router's Jev router, made once (None without a Jev route: every task stays where it was)."""
        if not hasattr(self, "_reader_router"):
            from ..routing import browser_router

            self._reader_router = browser_router.jev_router()
            if self._reader_router is None:
                log.info("web reader: no Jev route (EVE_JEV_ROUTE); the web reader takes no tasks")
        return self._reader_router

    def _chrome_body(self, make_inner: Any, on_event: Any, ask_user: Any) -> dict[str, Any]:
        """The Chrome lane as ReflexFirstAgent's second body, for web goals (browser_lane.is_web_goal: a URL, a
        site, the browser). {} when the lane is off: every task stays Codex's. With EVE_BROWSER_POLAR=1 the body
        is Polar's agent instead (polar_lane.py), and a browser-only goal never falls back to Codex."""
        from ..computer import polar_lane

        polar = polar_lane.configured()
        if polar.enabled:
            from ..computer import browser_lane

            async def polar_route(goal: str) -> str:
                from ..routing.task_router import installed_apps

                if polar_lane.named(goal, polar):      # "…using Polar": the owner chose the body
                    return "polar"
                return "polar" if browser_lane.is_browser_only_goal(goal, installed_apps()) else "codex"

            log.info("polar: on — browser-only web tasks go to Polar's agent (%s)", polar.data_dir)
            return {"make_auto": lambda: polar_lane.PolarAgent(polar, on_event, ask_user),
                    "route_body": polar_route}
        lane = getattr(self, "_chrome_lane", None)
        if lane is None:
            return {}
        from ..computer import browser_lane, chrome_consent, chrome_lane

        if getattr(self, "_planner_create", None) is None and not openrouter.available():
            log.warning("chrome lane: OPENROUTER_API_KEY is not set; web tasks go to Codex")
            return {}
        from ..computer.computer_agent import ComputerAgent, browser_config, make_response_creator

        telegram_on = getattr(self, "_telegram", None) is not None
        broker = chrome_consent.ConsentBroker(
            (lambda q: ComputerHost._ask_owner_on_phone(self, q)) if telegram_on else None,
            tell_owner=(lambda text: ComputerHost._tell_owner_on_phone(self, text)) if telegram_on else None,
            auto_allow=chrome_consent.access_preference() == "allow")   # EVE_CHROME_ACCESS=allow
        if getattr(self, "_planner_create", None) is None:
            self._planner_create = make_response_creator()
        create, cfg = self._planner_create, self._agent_cfg

        async def prepare(goal: str) -> None:
            await lane.connect(broker.answer_own_connection)
            await lane.use_profile(goal)

        def make_planner(ev: Any, ask: Any) -> Any:
            return ComputerAgent(create, config=browser_config(cfg), on_event=ev, ask_user=ask, browser=lane)

        async def route_body(goal: str) -> str:
            from ..routing.task_router import installed_apps

            return "chrome" if browser_lane.is_browser_only_goal(goal, installed_apps()) else "codex"

        return {"make_auto": lambda: chrome_lane.ChromeLaneAgent(make_planner, make_inner, on_event, ask_user,
                                                                  prepare=prepare, lane_screenshot=lane.screenshot,
                                                                  before_fallback=lambda: asyncio.to_thread(
                                                                      browser_lane.ensure_owner_chrome)),
                "route_body": route_body}

    def _make_chrome_lane(self) -> Any:
        """EVE_BROWSER_ATTACH=1: the browser lane attached to the owner's own Chrome, kept for the daemon's
        life (connected on the first web task, not now). EVE_BROWSER_OWN=1: the same lane on eve's own
        Chrome instead (browser_lane.py, EVE'S OWN CHROME). None otherwise, or without Playwright."""
        from ..computer import browser_lane, polar_lane

        if polar_lane.configured().enabled:
            log.info("chrome lane: off — EVE_BROWSER_POLAR hands browser-only web tasks to Polar's agent")
            return None
        cfg = browser_lane.configured()
        if not cfg.attach:
            return None
        try:
            import playwright  # noqa: F401 — the import is the check
        except ImportError:
            log.warning("chrome lane: EVE_BROWSER_ATTACH is on but Playwright is not installed; off")
            return None
        # Jev grounds each click unless the owner turned it off (EVE_JEV_STEP=0).
        env = {**os.environ, "EVE_JEV_STEP": os.environ.get("EVE_JEV_STEP", "1")}
        lane = browser_lane.BrowserLane(cfg, step_asker=browser_lane.make_step_asker(env))
        from ..computer import chrome_consent

        if cfg.own:
            log.info("chrome lane: on — web tasks try eve's own Chrome first (%s, signed in with "
                     "`eve-bridge chrome-profile`); Codex is the floor; no Allow to press", cfg.own_dir)
            return lane
        log.info("chrome lane: on — web tasks try the owner's logged-in Chrome first (profile: %s); Codex is the "
                 "floor; Chrome's Allow: %s", cfg.chrome_profile or "the first open",
                 "pressed by eve (EVE_CHROME_ACCESS=allow)" if chrome_consent.access_preference() == "allow"
                 else "asked on the phone")
        return lane

    async def _cancel_active_task(self, reason: str) -> None:
        """Stop a running desktop task with a reason the owner can read (log + caption),
        instead of letting a restart or a touch kill it silently (bench 2026-09-06 09:45)."""
        agent = getattr(self, "_active_agent", None)
        if agent is None or not agent.running:
            return
        log.warning("agent: cancelling the running task — %s", reason)
        agent.cancel(reason=reason)
        if self.ble.connected:
            await self.ble.send({"cmd": "caption", "lines": [f"stopped: {reason}"[:17]], "page": 0, "of": 1,
                                 "hold_ms": 4000, "final": True, "chirp": False})

    async def _ask_owner_on_phone(self, question: str) -> str:
        """A yes/no for the owner over Telegram (chrome_consent.py). Raises when there is no way to ask."""
        inlet = getattr(self, "_telegram", None)
        chat = getattr(inlet, "_chat_id", None) if inlet is not None else None
        if inlet is None or chat is None:
            raise RuntimeError("no Telegram chat to ask the owner in")
        if getattr(inlet, "_awaiting_answer", False):
            # Another question is waiting (a task's, a Claude permission): asking now would take its answer.
            raise RuntimeError("another question is already waiting for the owner")
        return await inlet._ask_user(question, chat, title="Chrome access")

    async def _tell_owner_on_phone(self, text: str) -> None:
        inlet = getattr(self, "_telegram", None)
        chat = getattr(inlet, "_chat_id", None) if inlet is not None else None
        if inlet is not None and chat is not None:
            await inlet._say(chat, text)
