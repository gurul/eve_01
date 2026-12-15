"""The owner's apps and accounts, each made once and shared by every door."""

from __future__ import annotations

import asyncio
import os
import threading
from typing import Any, Optional

from ..apps import app_registry
from .common import log


class AppsHost:
    """Every maker returns None when its app is off, not set up, or cannot load: an app never costs the daemon."""

    def _app_hub(self, app: app_registry.App) -> Any:
        """One of eve's apps (app_registry.APPS), made once and shared by the chat, the voice, the Mini App and Eve
        Link; None when it is switched off or not set up (no lights file, no login, never paired, no camera). The
        module's factory reads its own switch and files at the first ask, so a restart picks up a new scan. Making
        one sends nothing to its device: the first command connects."""
        attr = "_" + app.slot
        if not hasattr(self, attr):
            try:
                hub = getattr(app.mod(), app.make)()
            except Exception:  # noqa: BLE001 — an app that cannot load costs that app, never the daemon
                log.exception("%s: could not load; it is off this run", app.slot)
                hub = None
            setattr(self, attr, hub)
            ctl = getattr(self, "_controller", None)
            if app.slot == "spotify" and hub is not None and ctl is not None:
                # Spotify mode on the Voice PE: its ring green, its dial the volume, its clicks the transport
                from ..robot.music_mode import MusicMode

                self._music_mode = MusicMode(hub, ctl.show, say=AppsHost._board_say(self))
                hub.mode = self._music_mode
            if app.slot == "screen" and hub is not None:
                # Screen live (screen_live.py): what the running task is, read from the chat at each ask
                hub.running = lambda: AppsHost._task_view(self)
        return getattr(self, attr)

    def _app_hubs(self, tools_only: bool = False) -> dict[str, Any]:
        """Every app's hub by slot, in tool order (app_registry.APPS); ``tools_only``: the apps that give the models
        tools (the chat's and the voice's kwargs)."""
        apps = app_registry.with_tools() if tools_only else app_registry.APPS
        return {app.slot: AppsHost._app_hub(self, app) for app in apps}

    def _task_view(self) -> str:
        """Screen live's source right now (TelegramInlet.task_view): "" when no task runs or the chat is not up."""
        inlet = getattr(self, "_telegram", None)
        view = getattr(inlet, "task_view", None)
        return str(view() or "") if callable(view) else ""

    def _board_say(self) -> Any:
        """A few words on the Voice PE's speaker (the device picker's names), with the call voice; None without
        one (no OPENROUTER_API_KEY): the picker then shows the ring alone."""
        from ..voice.phone_call import make_voice

        voice = make_voice()
        if voice is None:
            return None

        async def say(text: str) -> None:
            ctl = getattr(self, "_controller", None)
            if not text or ctl is None or not ctl.connected:
                return
            from ..voice.desk_call import BoardSpeaker

            pcm = await asyncio.to_thread(lambda: b"".join(voice.speak_stream(text)))
            speaker = BoardSpeaker(ctl.send_audio)
            await speaker.flush()                         # a name not yet finished gives way to the next
            await speaker.play(pcm)
        return say

    def _make_apps(self, owner_ids: frozenset[int]) -> Optional[Any]:
        """EVE_COMPOSIO=1 with a key: the owner's Composio session (composio_tools.py), started on a
        thread so a slow or down Composio never holds the daemon; the text brain offers its tools once it is
        up. None otherwise. Gmail read only, the calendar writable, the rest asked first (the module)."""
        from ..services import composio_tools

        cfg = composio_tools.configured(os.environ, owner_ids)
        if not cfg.enabled:
            log.info("apps: off (EVE_COMPOSIO)")
            return None
        bridge = composio_tools.ComposioBridge(cfg)

        def start() -> None:
            try:
                bridge.start()
                log.info("apps: Composio session up for %s; policy %s", cfg.user_id, composio_tools.toolkit_policy())
            except Exception as e:  # noqa: BLE001 — the text brain simply has no app tools this run
                log.warning("apps: Composio did not start (%s: %s)", type(e).__name__, e)

        threading.Thread(target=start, name="composio-start", daemon=True).start()
        return bridge

    def _make_direct(self) -> Optional[Any]:
        """EVE_APPS=1: the owner's direct apps (apps_mcp.py): Gmail, Calendar and Drive through Google's
        APIs, GitHub and Maps through their MCP servers, each up only when signed in (``apps login google``, the
        env file's tokens). Started on a thread so a slow or down server never holds the daemon; the text brain
        offers them once up. None otherwise. Composio (``_make_apps``) keeps Slack, Notion and Linear."""
        from ..services import apps_mcp

        cfg = apps_mcp.configured(os.environ)
        if not cfg.enabled:
            log.info("apps: direct off (EVE_APPS)")
            return None
        bridge = apps_mcp.AppsBridge(cfg)
        if not bridge.available():
            log.info("apps: direct on, but nothing is signed in (eve-bridge apps login google)")

        def start() -> None:
            try:
                bridge.start()
                log.info("apps: direct up: %s; policy %s", ", ".join(bridge.apps) or "none", bridge.policy)
            except Exception as e:  # noqa: BLE001 — the text brain simply has no direct app tools this run
                log.warning("apps: direct did not start (%s)", type(e).__name__)

        threading.Thread(target=start, name="apps-direct-start", daemon=True).start()
        return bridge

    def _make_canvas(self) -> Any:
        """The owner's Canvas (canvas.py), read only, for the Telegram brain; None when CANVAS_BASE_URL or
        CANVAS_API_TOKEN is unset. Made once per daemon."""
        if not hasattr(self, "_canvas"):
            from ..apps import canvas as canvas_mod

            try:
                self._canvas = canvas_mod.make_canvas()
            except Exception:  # noqa: BLE001 — a Canvas that cannot load costs Canvas, never the daemon
                log.exception("canvas: could not load; Canvas is off this run")
                self._canvas = None
        return self._canvas

    def _make_share(self) -> Any:
        """Sharing the owner's files with someone (share.py): iMessage on this Mac, and email as a Drive link when
        the direct apps' Google sign-in can write to Drive (share.google_token, a file check, no network). None
        unless EVE_SHARE=1. Made once per daemon (2026-10-04)."""
        if not hasattr(self, "_share"):
            from ..chat import share as share_mod

            try:
                self._share = share_mod.make_share(token=share_mod.google_token())
            except Exception:  # noqa: BLE001 — sharing that cannot load costs sharing, never the daemon
                log.exception("share: could not load; sharing is off this run")
                self._share = None
        return self._share

    def _make_agentcard(self) -> Any:
        """Optional user-scoped purchasing for the shared chat/call brain. No live request at startup."""
        from ..services import agentcard

        try:
            return agentcard.make_agentcard()
        except Exception as exc:  # noqa: BLE001 — credentials and provider bodies must never enter logs
            log.warning("agentcard: could not load (%s); purchasing is off this run", type(exc).__name__)
            return None

    def _make_america(self) -> Any:
        """Optional America.gov legal information for the shared chat/call brain; no startup request."""
        if not hasattr(self, "_america"):
            from ..services import america

            try:
                self._america = america.make_america()
            except Exception as exc:  # noqa: BLE001 — keep provider data and credentials out of logs
                log.warning("america: could not load (%s); legal information is off this run", type(exc).__name__)
                self._america = None
        return self._america
