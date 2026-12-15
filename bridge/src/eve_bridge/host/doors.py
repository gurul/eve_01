"""The doors to the chat brain: Telegram's inlet, the Mini App and Eve Link, with the chief and the notetaker."""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from ..chat import telegram as telegram_mod
from ..coding import claude_live
from ..memory import recall as recall_mod
from ..models import openrouter
from ..robot.live_expressions import LiveExpressions, phone_expressions_on
from ..voice.notes import RoomNotes, make_notes_client
from ..voice.notes import configured as notes_configured
from .apps import AppsHost
from .common import log
from .computer import ComputerHost


class DoorsHost:
    """Wires each door to the parts of the daemon it borrows."""

    def _make_telegram(self) -> Optional["telegram_mod.TelegramInlet"]:
        """EVE_TELEGRAM=1 with a token and an owner id: the inlet, lent the same agent factory, camera,
        slow brain and memory (the same Memory, None while memory is off) the voice session gets, the owner's
        apps (direct: Google, GitHub, Maps; Composio: Slack, Notion, Linear) and their second brain (the vault).
        None — today's behaviour — otherwise."""
        from ..memory import second_brain
        from ..services import opentable

        memory = getattr(self, "_memory", None)

        tg = telegram_mod.configured()
        if tg.enabled:
            log.info("telegram: web search %s", tg.search.engine)
        vault = second_brain.configured()
        if tg.enabled:
            log.info("second brain: %s", f"on at {vault.root}" if vault.enabled else "off (EVE_SECOND_BRAIN)")
        # The watcher texts through this door, so it exists only with it. Made here, started beside the door.
        from ..services import watch as watch_mod

        try:
            watcher = watch_mod.make_watcher() if tg.enabled else None
        except Exception:  # noqa: BLE001 — a watcher that cannot start costs the watching, never the daemon
            log.exception("watch: could not start; watching is off this run")
            watcher = None
        self._watcher = watcher
        apps = AppsHost._make_apps(self, tg.owner_ids) if tg.enabled else None
        direct = AppsHost._make_direct(self) if tg.enabled else None
        self._meeter = DoorsHost._make_meeter(self, direct) if tg.enabled else None
        self._agentcard = (AppsHost._make_agentcard(self)
                           if tg.enabled and openrouter.available() else None)
        # The chat log (chat_log.py): on for every install unless EVE_CHAT_LOG=0, memory on or off, so a quiet
        # spell or a restart never empties the chat's history. Forget reaches it through the Memory, when one is lent.
        from ..chat import chat_log as chat_log_mod

        chat_log = chat_log_mod.open_configured() if tg.enabled else None
        if chat_log is not None and memory is not None:
            memory.chat_log = chat_log
        inlet = telegram_mod.make_inlet(
            tg, watcher=watcher, meeter=self._meeter, **AppsHost._app_hubs(self, tools_only=True),
            canvas=AppsHost._make_canvas(self),
            share=AppsHost._make_share(self) if tg.enabled else None,
            agentcard=self._agentcard,
            america=(AppsHost._make_america(self)
                     if tg.enabled and openrouter.available() else None),
            opentable_enabled=opentable.configured(),
            apps=apps, direct=direct,
            vault=vault if tg.enabled and vault.enabled else None,
            agent_factory=self._make_agent, agent_enabled=self._agent_cfg.enabled,
            busy=lambda: DoorsHost._desk_has_the_mac(self),
            brief=lambda: recall_mod.opening_brief(self._recall_cfg, memory.transcripts if memory is not None else None),
            memory=memory, chat_log=chat_log,
            on_photo=self._photo_for_owner, thinker=self._thinker,
            on_state=self._on_agent_state,
            scene=self._scene, head=self._head, on_explore=lambda: self._request_explore("requested from Telegram"),
            on_sound=self._set_sound, on_caption=self._on_caption,
            notes=lambda: self._room_notes_taker(), terminal=DoorsHost._type_into_terminal,
            # Live sessions only: one whose terminal died without a SessionEnd is dropped (claude_live).
            # Awaited by the inlet: the ps/lsof probe runs on a worker thread, never on this loop.
            claude_sessions=lambda: claude_live.picker_sessions_off_loop(self.state))
        if inlet is not None:
            inlet.chief = DoorsHost._make_chief(self, inlet, watcher)
        elif self._agentcard is not None:
            self._agentcard.close()
            self._agentcard = None
        return inlet

    def _make_chief(self, inlet: Any, watcher: Any) -> Any:
        """The chief of staff (chief.py) when EVE_CHIEF has it on, else None (today's behaviour: the door is
        byte for byte what it was). It is built from the door itself: a Mac step runs through the door's task slot
        (chief_start, chief_stop, chief_mac_free), a Go is the door's question (chief_ask), a message goes through
        tell_owner (chief_notify), and the options call through the door's own Responses creator. A chief that
        cannot be built costs the chief, never the door."""
        from ..chief import chief as chief_mod

        if not chief_mod.enabled():
            log.info("chief: off (EVE_CHIEF=%s)", chief_mod.mode())
            return None
        try:
            chief = chief_mod.make_chief(start_task=inlet.chief_start, stop_task=inlet.chief_stop,
                                         mac_free=inlet.chief_mac_free, watcher=watcher, create=inlet._create,
                                         ask=inlet.chief_ask, notify=inlet.chief_notify)
        except Exception:  # noqa: BLE001
            log.exception("chief: could not start; it is off this run")
            return None
        if chief is not None:
            log.info("chief: on (EVE_CHIEF=%s); %d open card(s)", chief_mod.mode(), len(chief.ledger.open()))
        return chief

    def _make_meeter(self, apps: Any) -> Any:
        """The Meet notetaker (meet.py): joins from the owner's Chrome (attach mode) on a browser lane of its own,
        reads the owner's calendar through the direct Calendar (apps_mcp, Google's API) for "join my 3pm", and writes the notes beside
        the room notes. Chrome's "Allow remote debugging?" for its connection goes through the same broker as the
        Chrome lane's. None when it is off or cannot run."""
        from ..computer import chrome_consent
        from ..voice import meet as meet_mod
        from ..voice.notes import notes_dir

        broker = chrome_consent.ConsentBroker(
            lambda q: ComputerHost._ask_owner_on_phone(self, q),
            tell_owner=lambda text: ComputerHost._tell_owner_on_phone(self, text),
            auto_allow=chrome_consent.access_preference() == "allow")
        try:
            return meet_mod.make_meeter(None, notes_dir(self._recall_cfg), answer=broker.answer_own_connection,
                                        apps=apps)
        except Exception:  # noqa: BLE001 — a notetaker that cannot start costs the meetings, never the daemon
            log.exception("meet: could not start; joining meetings is off this run")
            return None

    def _start_miniapp(self, tasks: list) -> None:
        from ..link import miniapp

        cfg = miniapp.configured()
        if not cfg.enabled:
            return
        try:
            import anthropic  # noqa: F401 — the import is the check
        except ImportError:
            log.warning("miniapp: EVE_MINIAPP is on but the anthropic SDK is not installed "
                        "(pip install -e \".[miniapp]\"); off")
            return
        self._miniapp = miniapp.MiniApp(cfg)
        # "Call eve" in the Mini App (phone_call.py): push to talk into the Telegram chat's own brain, every
        # reply read back. It needs the chat (the brain) and the OpenRouter key (the ears and the voice).
        from ..voice.phone_call import PhoneCalls, make_voice

        server = getattr(self._miniapp, "server", None)
        if server is not None:
            # eve's apps (app_registry.APPS): the Mini App's Lights, Music and TV cards and Eve Link's Apps, each
            # the hub the chat and the voice share, or None when it is off or not set up on this Mac
            for slot, hub in AppsHost._app_hubs(self).items():
                setattr(server, slot, hub)
            from ..link.link_memory import MemoryPanel

            # the Memory card (link_memory.py): the memory is built after this, on a thread, so it is read per call
            server.memory = MemoryPanel(lambda: getattr(self, "_memory", None))
            from ..link.link_notes import NotesPanel

            server.notes = NotesPanel()                      # Notes, the owner's vault (link_notes.py, second_brain.py)
            server.calls = PhoneCalls(
                lambda init_data: miniapp.check_init_data(init_data, cfg.token, cfg.owner_ids),
                getattr(self, "_telegram", None), make_voice())
            # Eve Link's chat (link_chat.py): the owner texts the chat's brain from the app, with the link token.
            # The Work tab: every Claude Code session on the Mac, talked to through its own messaging socket, and new
            # ones in ~/Documents/personal/work (work_sessions.py, docs/work-sessions.md); EVE_WORK_SESSIONS=0 leaves
            # them off and the routes answer 503. eve's inbox (claude_peer.Inbox) lets a session answer the owner.
            from ..coding import work_sessions
            from ..link.link_chat import LinkChat

            if work_sessions.enabled():
                self._work = work_sessions.WorkSessions(state=lambda: self.state)
                tasks.append(asyncio.create_task(DoorsHost._work_inbox(self), name="work-inbox"))
            server.link = LinkChat(lambda: getattr(self, "_telegram", None),
                                   work=lambda: getattr(self, "_work", None))
            # Notes on the phone (owner, 2026-10-04: "the phone should hold the port until i click action button
            # to turn it off, this allows me to take notes on the go"): take_notes said on an Eve Link call records
            # the phone through the room's own note-taker, and the notes are texted through the chat's door.
            inlet = getattr(self, "_telegram", None)
            if inlet is not None:
                # eve's own pictures and files are kept in the app door's store and shown in its chat, from the
                # start, not only once the app has called (TelegramInlet._send_media)
                inlet.link_uploads = server.link.uploads
                server.calls.notes = DoorsHost._phone_notes(self, inlet)
                inlet._phone_notes = server.calls.notes_action
            DoorsHost._start_phone_expressions(self, server.calls, tasks)
        tasks.append(asyncio.create_task(self._miniapp.run(), name="miniapp"))
        if getattr(self, "_telegram", None) is not None:
            # "make me a habit tracker" texted to eve builds an app (apps_maker.ChatMaker); its Open button
            # is sent to the chat when the build is done.
            from ..link import apps_maker

            inlet = self._telegram
            door = apps_maker.ChatMaker(self._miniapp, lambda coro, name: inlet._spawn(coro, name))
            # One set of apps-being-changed for both doors, so a delete, rename or undo from either one waits
            # for a build started from the other.
            door.building = self._miniapp.changing
            self._telegram._maker = door

    def _phone_notes(self, inlet: Any) -> Any:
        """Notes on the phone (phone_call.PhoneNotes): each session is a RoomNotes of its own, never the desk's, so
        the two never share a recording, fed from the call and written beside the desk's as ``source:
        eve-link``. The notes are texted to the owner the way the Meet notetaker's are: the history gets
        ``about``, never the words heard (the transcript is anyone's, and the chat reading it as its own would
        be a stored prompt injection)."""
        from ..voice.phone_call import PhoneNotes

        async def notify(text: str, about: str = "") -> None:
            await inlet.tell_owner(text, about=about, title=telegram_mod.NOTES_TITLE)

        return PhoneNotes(lambda mic: RoomNotes(self._recall_cfg, notes_configured(), make_notes_client(), mic,
                                                source="eve-link"),
                          notify)

    def _start_phone_expressions(self, calls: Any, tasks: list) -> None:
        """eve's expressions in the phone's eyes (owner, 2026-10-12: "route the expressions into the eyes"): a
        picker of its own for Eve Link's voice mode, fed by the call's turns and sending only to a live call whose
        app can draw them. On unless EVE_PHONE_EXPRESSIONS=0; the board's switch file is not involved."""
        if not phone_expressions_on():
            log.info("expressions: the phone's eyes are off (EVE_PHONE_EXPRESSIONS)")
            return
        service = LiveExpressions(calls.send_expression, connected=calls.eyes_live, enabled=True, lazy=True,
                                  phase=lambda: "speaking" if getattr(calls.active, "speaking", False) else "idle")
        self._phone_expressions = service
        calls.on_text = service.offer
        tasks.append(asyncio.create_task(service.run(), name="phone-expressions"))

    async def _work_inbox(self) -> None:
        """eve's own Claude Code messaging socket (claude_peer.Inbox), for the daemon's life. A session that answers
        the owner's words with SendMessage reaches eve instead of failing, and a session that holds or refuses a message
        says so here (claude_peer.send waits for that answer; a later approval on the Mac goes to WorkSessions.receipt).
        eve never acts on a message: it is logged by size (WorkSessions.heard) and shows in that session's sheet, from
        the session's transcript. If the inbox does not start, Work carries on without it: the owner's words still
        reach sessions, but a hold is not reported back."""
        work = getattr(self, "_work", None)
        if work is None:
            return
        from ..coding import claude_peer

        inbox = claude_peer.Inbox(work.heard, on_receipt=work.receipt)
        try:
            await inbox.start()
        except Exception as e:  # noqa: BLE001 — Work runs without the inbox; one line says so
            log.warning("work sessions: eve's inbox did not start (%s); sessions' answers to eve will not arrive",
                        type(e).__name__)
            return
        if inbox.address:
            work.eve_addresses.add(inbox.address)
        log.info("work sessions: eve's inbox is listening")
        try:
            shutdown = getattr(self, "_shutdown", None)
            if shutdown is not None:
                await shutdown.wait()
        finally:
            try:
                await inbox.close()
            except Exception as e:  # noqa: BLE001 — shutting down: best effort
                log.warning("work sessions: eve's inbox did not close cleanly (%s)", type(e).__name__)

    @staticmethod
    async def _type_into_terminal(cwd: str, text: str) -> str:
        """"claude: <text>" from the phone: raise the session's terminal (focus_terminal.py) and type the
        line with Return, through System Events. Real keystrokes into whatever is then frontmost — which is
        why it only runs while the owner has said "claude on"."""
        from ..coding.focus_terminal import _osascript, focus_session_terminal

        await focus_session_terminal(cwd or "")
        await asyncio.sleep(0.3)
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        script = f'tell application "System Events" to keystroke "{escaped}"\ntell application "System Events" to keystroke return'
        if await _osascript(script) is None:
            return "I couldn't type into the terminal (System Events refused — check Automation permissions)."
        return ""                                         # typed: the phone reacts to the owner's message

    def _texted_task_running(self) -> bool:
        inlet = getattr(self, "_telegram", None)
        return inlet is not None and inlet.task_running

    def _desk_has_the_mac(self) -> bool:
        """For the text door: a spoken conversation is open, or a task it started is still running. One
        agent on the mouse at a time, and the person at the desk wins."""
        conversation = getattr(self, "_conversation", None)
        agent = getattr(self, "_active_agent", None)
        inlet = getattr(self, "_telegram", None)
        spoken_task = agent is not None and agent.running and not (inlet is not None and inlet.task_running)
        return (conversation is not None and not conversation.done()) or spoken_task
