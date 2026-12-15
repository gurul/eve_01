"""Running a tool the model called: one dispatcher, and a handler for each tool that has no module of its own.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from ..apps import app_registry, canvas, events, find_image, nyt, phone_location
from ..chief import chief as chief_mod
from ..core import consent, spend, tool_gate, turn_ledger
from ..link import apps_maker
from ..memory import second_brain
from ..routing import menu_tools, toolset_router
from ..services import agentcard as agentcard_mod
from ..services import america, apps_mcp, composio_tools, opentable, science_search, watch, websearch
from ..voice import meet
from . import share
from .choices import ALLOW_DENY, YES_NO
from .config import _lite
from .inbound import Inbound
from .inlet_chief import CHIEF_OFF_REASON
from .inlet_history import HistoryMixin
from .inlet_questions import QUESTION_WAITING_REASON, _QuestionWaiting
from .inlet_tasks import TasksMixin
from .lines import (
    APP_ASKS_TITLE,
    APPS_OFF_LINE,
    APPS_TEXT,
    CODEX_IN_USE_LINE,
    LITE_TOOL_OFF,
    MEET_LEAVE_WORDS,
    MEET_OFF_LINE,
    MEET_TITLE,
    NOTES_LINE,
    STAR_REACTION,
    STARRED_LINE,
    VAULT_REACTION,
)
from .owner_files import list_files, read_file
from .tool_offer import _lite_has
from .turn_state import _FROM_APP
from .work_signs import TYPING_THINK_SECS

# One logger for the whole door, under the name its log lines have always had.
log = logging.getLogger("eve_bridge.chat.telegram")

# The text brain's tools whose success is a receipt, not news: a round of only these, all ok, ends the turn
# with the reaction and no second model call (the round that only said "Saved." cost a model call).
CANVAS_RUNDOWN_SECS = 12.0          # the rundown waits this long for Canvas's deadlines, then goes without them
RECEIPT_TOOLS = {"capture_note": VAULT_REACTION, "remember": STAR_REACTION}
# In the Eve Link app (owner, 2026-10-09: reactions "like telegram" for an image, a note, text it sees), a note
# taker that starts is a receipt too: ✍ on the owner's message, and no second model call to say "Taking notes."
# Telegram keeps its own set above, unchanged.
APP_RECEIPT_TOOLS = {**RECEIPT_TOOLS, "take_notes": VAULT_REACTION}


def receipt_line(name: str, result: dict[str, Any]) -> str:
    """The short line a receipt reaction stands for, sent only when the reaction cannot be set: where a
    capture went (second_brain's own "Saved to …" line), or that a fact was starred."""
    if name == "remember":
        return STARRED_LINE
    if name == "take_notes":
        return "Already taking notes." if result.get("already") else NOTES_LINE
    return str(result.get("line") or "Saved.")


class ToolsMixin:
    """What each tool call does.

    Part of TelegramInlet (telegram.py), whose ``__init__`` sets every attribute read here."""

    @staticmethod
    def _receipt_of(call: dict[str, Any], result: Any = None) -> Optional[str]:
        """The reaction a tool call's success stands for, or None when it is news the model should word. Telegram:
        RECEIPT_TOOLS. An Eve Link app turn (``_FROM_APP``): APP_RECEIPT_TOOLS, where take_notes counts only
        when it starts the note taker (a stop has a file to tell about, a status is an answer) and only when it was
        not already running: "already taking notes" is news, so the model says it, as it does in Telegram
        (review, 2026-10-09)."""
        name = call.get("name")
        if _FROM_APP.get() is None:
            return RECEIPT_TOOLS.get(name)
        if name == "take_notes":
            args = call.get("args")
            if isinstance(result, dict) and result.get("already"):
                return None
            return VAULT_REACTION if isinstance(args, dict) and args.get("action") == "start" else None
        return APP_RECEIPT_TOOLS.get(name)

    async def _canvas_rundown(self) -> Optional[dict[str, Any]]:
        """The rundown's Canvas part (canvas.Canvas.rundown: the next three days' unsubmitted deadlines), read by code
        before the turn so the rundown's tools stay what they were; None without Canvas. Never raises."""
        if self._canvas is None:
            return None
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._canvas.rundown), CANVAS_RUNDOWN_SECS)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — a slow Canvas costs the rundown its deadlines, nothing more
            log.info("telegram: canvas for the rundown failed (%s)", type(e).__name__)
            return {"available": False, "reason": "Canvas did not answer in time"}

    # -- tools --
    async def _tool(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        """One tool call from the text brain (_dispatch_tool), timed in the turn ledger by its name alone: never
        its arguments, never its result. A cancelled call writes no row."""
        started = time.perf_counter()
        result = await self._dispatch_tool(name, args, chat_id)
        turn_ledger.call(name, turn_ledger.ok_of(result), (time.perf_counter() - started) * 1000)
        return result

    async def _dispatch_tool(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        """One tool call from the text brain. The fixed tools are a table (TOOL_HANDLERS, below the class);
        then, in this order, the owner's apps (known only at run time), the second brain, and think_hard for
        anything else. A handler that raises is reported, never raised.

        eve lite refuses every tool it does not have before any handler runs (LITE_TOOL_OFF): parse_response takes
        any of eve's own names, offered this turn or not, and the screen, the camera, the Mac's files and its
        tasks are not eve lite's."""
        if _lite() and not _lite_has(name):
            log.info("telegram: lite: refused a tool eve lite does not have")
            return {"ok": False, "reason": LITE_TOOL_OFF}
        try:
            handler = TOOL_HANDLERS.get(name)
            if handler is not None:
                return await handler(self, name, args, chat_id)
            if self._maker is not None and name in apps_maker.MAKER_TOOL_NAMES:
                return await self._maker.handle(name, args, chat_id, self.api.send_web_apps,
                                                lambda chat, text: self._say(chat, text),
                                                self._send_app_photo)
            if self._memory is not None and name in {t["name"] for t in self._memory_tools()}:
                return await self._memory_tool(name, args)
            if self._routed and name == apps_mcp.OPEN_TOOL:
                return self._open_toolsets(args)
            if self._direct is not None and (name in self._direct.names or self._direct.owns(name)):
                return await self._direct_tool(name, args, chat_id)
            if self._apps is not None and name in self._apps.names:
                self._lend(toolset_router.WORKSPACE)
                return await self._app_tool(name, args, chat_id)
            if name in meet.TOOL_NAMES:
                if self._meeter is None:
                    return {"ok": False, "reason": meet.OFF_REASON}
                return await self._meeter.handle(name, args)
            if name == "firetv_screenshot" and self._firetv is not None:
                # the picture goes to the owner's chat; the model can't see it, so it is told in words what
                # the TV reports at the same moment ("shows"), never the path. The file is only needed until
                # it is sent, so it is deleted then: shots would otherwise pile up in the cache
                shot = await self._firetv.screenshot_for_model()
                if not shot.get("ok") or not shot.get("path"):
                    return {"ok": False, "reason": str(shot.get("reason") or "the TV sent no picture")}
                path = Path(shot["path"])
                try:
                    await self._send_media(chat_id, path, "The TV right now")   # the app keeps its own copy
                finally:
                    path.unlink(missing_ok=True)
                return {"ok": True, "sent": "photo", "shows": str(shot.get("shows") or "")}
            app = app_registry.owner(name)
            if app is not None:
                # eve's apps (app_registry.APPS): the hub's own handle, or the app's off reason
                hub = getattr(self, "_" + app.slot, None)
                if hub is None:
                    return {"ok": False, "reason": app.mod().OFF_REASON}
                return await hub.handle(name, args)
            if name in phone_location.TOOL_NAMES:
                # the phone's latest fix (phone_location.py): a file read, no device, nothing sent anywhere
                return await phone_location.handle(name, args)
            if name in find_image.TOOL_NAMES:
                # a picture's URL and its Wikipedia page title (find_image.py): outside words, like web_search's
                return await find_image.handle(name, args)
            if name in science_search.TOOL_NAMES:
                # papers' titles and abstracts (science_search.py): outside words, so the result taints the turn
                # as web_search's does (tool_gate); off, the reason and no request
                return await science_search.handle(name, args)
            if name in nyt.TOOL_NAMES:
                # The New York Times (nyt.py): outside words, so the result taints the turn as web_search's does;
                # off, or a key tool without NYT_API_KEY, the reason and no request
                return await nyt.handle(name, args)
            if name in canvas.TOOL_NAMES:
                if self._canvas is None:
                    return {"ok": False, "reason": canvas.OFF_REASON}
                return await self._canvas.handle(name, args)
            if name in share.TOOL_NAMES:
                self._lend(toolset_router.SHARE)
                return await self._share_tool(name, args, chat_id)
            if name in america.TOOL_NAMES:
                if self._america is None:
                    return {"ok": False, "status": "unavailable", "reason": america.OFF_REASON,
                            "america_url": america.AMERICA_URL}
                if chat_id not in self.config.owner_ids:
                    return {"ok": False, "status": "unavailable",
                            "reason": "Only a configured owner can use /america.",
                            "america_url": america.AMERICA_URL}
                return await self._america.handle(name, args)
            if name in agentcard_mod.TOOL_NAMES:
                if self._purchases is None:
                    return {"ok": False, "reason": agentcard_mod.OFF_REASON}
                if chat_id not in self.config.owner_ids:
                    return {"ok": False, "reason": "Only a configured owner can use AgentCard."}
                return await self._purchases.handle(
                    name, args, chat_id,
                    lambda question, about: self._ask_user(question, chat_id, title="Confirm purchase",
                                                          choices=YES_NO, firm=True, about=about, read_all=True))
            if name in watch.TOOL_NAMES:
                if self._watcher is None:
                    return {"ok": False, "reason": watch.OFF_REASON}
                return await self._watcher.handle(name, args)
            if name in chief_mod.TOOL_NAMES:
                if self.chief is None:                  # a stray call never falls through to think_hard
                    return {"ok": False, "reason": CHIEF_OFF_REASON}
                return await self._chief_tool(name, args)
            if name in second_brain.SECOND_BRAIN_TOOL_NAMES:
                if self._vault is None:
                    return {"ok": False, "reason": "the second brain is off on this computer (EVE_SECOND_BRAIN)"}
                return await asyncio.to_thread(second_brain.dispatch, self._vault.root, name, args)
            return await self._think_hard(str(args.get("question") or "").strip(), chat_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            if name in opentable.TOOL_NAMES:
                log.warning("telegram: OpenTable search could not start (%s)", type(exc).__name__)
                return {"ok": False, "status": "unavailable", "reservation_submitted": False,
                        "reason": "The OpenTable browser task could not start. Please try again or use OpenTable directly.",
                        "opentable_url": opentable.OPENTABLE_URL}
            if name in america.TOOL_NAMES:
                log.warning("telegram: /america failed (%s)", type(exc).__name__)
                return {"ok": False, "status": "upstream_unavailable",
                        "reason": "The /america lookup failed. Please try official-source research or the source website.",
                        "america_url": america.AMERICA_URL}
            log.exception("telegram: %s failed", name)
            return {"ok": False, "reason": f"{name} failed"}

    async def _tool_start_coding_session(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        flow = self._new_launch()
        step = flow.request(str(args.get("area") or ""), str(args.get("folder") or ""),
                            str(args.get("harness") or ""))
        self._launch = None if step.done else flow
        self._spawn(self._launch_step(chat_id, step), "telegram-launch")
        return {"ok": True, "sent": "the question or the result is already in the chat; add nothing "
                                    "more than a word or two"}

    async def _tool_menu(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        """A / menu command from plain words (menu_tools.py): the command's own handler, as _handle runs it for the
        typed word. A hand-off's handler sends its own message, so its result ends the turn (``end_turn``)."""
        done = {"ok": True, "end_turn": True,
                "sent": "the command's own message is already in the chat; add nothing more"}
        if name == menu_tools.SPEND:
            text = await self._spend_text()
            if text is None:
                return {"ok": False, "reason": "the spend ledger could not be read just now"}
            return {"ok": True, "report": text}
        if name == menu_tools.RUNDOWN:
            self._rundown_handoff(chat_id)
            return done
        if name == menu_tools.CLAUDE:
            on = str(args.get("action") or "on").strip().lower() != "off"
            inbound = Inbound(chat_id, 0, "claude on" if on else "claude off",
                              message_id=self._turn_request or 0)
            self._chat_id = chat_id
            # tell=False: the reason goes back as the result, said once by the brain, not also as a line here.
            # ask_to_start: a session that is not running is the owner's tap to start, never a silent launch.
            if not self._claude_switch(inbound, on, str(args.get("session") or "").strip(), tell=False,
                                       ask_to_start=True):
                return {"ok": False, "reason": CODEX_IN_USE_LINE}
            return done
        if name == menu_tools.CODEX:
            action = str(args.get("action") or "on").strip().lower()
            folder = str(args.get("folder") or "").strip() or None
            if action not in ("on", "off", "status"):
                action = "on"
            if action == "on" and folder:
                action = "use"                          # as "codex <folder>" typed in the chat
            if not self._codex_switch(chat_id, action, folder if action == "use" else None):
                return {"ok": False, "reason": CODEX_IN_USE_LINE}
            return done
        if name == menu_tools.STEALTH:
            self._set_stealth(chat_id, bool(args.get("on")))
            return done
        if name == menu_tools.APPS:
            await self._open_apps(chat_id)
            return done
        if name == menu_tools.LINK:
            await self._stick_link(chat_id, bool(args.get("new_link")))
            return done
        return {"ok": False, "reason": "not a menu tool"}

    def _rundown_handoff(self, chat_id: int) -> None:
        """daily_rundown: the owner's message goes to a rundown turn of its own, as the typed /rundown does
        (_answer_turn, daily): its own instructions and sources, and only its read tools (rundown.allows), so no
        word of the mail or Slack it reads can reach an acting tool. It runs once this turn ends (the turn lock);
        this turn ends with the call (menu_tools.HANDS_OFF)."""
        said = self._turn_said or "rundown"
        log.info("telegram: daily_rundown hands the message to a rundown turn")
        self._spawn(self._turn(Inbound(chat_id, 0, said, message_id=self._turn_request or 0), handoff=True),
                    "telegram-rundown")

    async def _tool_events(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        return await self._events.handle(name, args)

    async def _tool_take_photo(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        return await self._take_photo(str(args.get("note") or ""), chat_id)

    async def _tool_screenshot(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        return await self._send_screen(chat_id, str(args.get("caption") or ""))

    async def _tool_send_file(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        return await self._send_file(chat_id, str(args.get("path") or ""), str(args.get("caption") or ""))

    async def _tool_list_files(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        return await asyncio.to_thread(list_files, str(args.get("path") or ""))

    async def _tool_read_file(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        return await asyncio.to_thread(read_file, str(args.get("path") or ""))

    async def _tool_robot(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        return await self._robot_tool(name, args)

    async def _tool_web_search(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        # websearch.search (the engine, or routed by Jev), off the loop: a second or two of network
        return await asyncio.to_thread(websearch.search, str(args.get("query") or ""), self.config.search)

    async def _meet_command(self, chat_id: int, rest: str) -> None:
        """/meet by code: bare (or "status") says where eve is, "leave" takes it out, anything else is a link or
        the owner's words for a meeting on their calendar."""
        m = self._meeter
        if m is None:
            await self._say(chat_id, MEET_OFF_LINE, title=MEET_TITLE)
            return
        if not rest or rest.lower() == "status":
            await self._say(chat_id, m.status_line(), title=MEET_TITLE)
            return
        if rest.lower().rstrip(".!") in MEET_LEAVE_WORDS:
            r = m.leave()
            await self._say(chat_id, f"Leaving {r['leaving']}; the notes follow." if r.get("ok") else "I'm not in a meeting.",
                            title=MEET_TITLE)
            return
        r = await m.join(rest)
        if r.get("ok"):
            text = (f"Joining {r['joining']} with the microphone and camera off. I'll text you when I'm in, "
                    "and send the notes when it ends.")
        else:
            text = f"I can't join that: {r.get('reason')}."
        # the label (and a reason naming it) can be an invite's title: the history keeps code's own line
        from ..voice.meet import ABOUT_JOINING, ABOUT_NOT_JOINING

        self._note("eve", ABOUT_JOINING if r.get("ok") else ABOUT_NOT_JOINING)
        await self._say(chat_id, text, title=MEET_TITLE)

    async def _spend_text(self) -> Optional[str]:
        """The spend brief (spend.py, spend_sync.py): today, yesterday, this month, the top features and OpenRouter's
        own figure, read off the loop; None when a ledger cannot be read. /spend and spend_report share it."""
        from ..core import spend_sync

        try:
            return await asyncio.to_thread(lambda: spend.brief(spend.summary(), spend_sync.reported()))
        except Exception as e:  # noqa: BLE001 — a ledger that cannot be read is said, never a silence
            log.warning("telegram: the spend brief failed (%s)", type(e).__name__)
            return None

    async def _spend_now(self, chat_id: int) -> None:
        """/spend: the spend brief as a line. No model call."""
        text = await self._spend_text()
        await self._say(chat_id, text if text is not None else "I couldn't read the spend ledger just now.")

    async def _stick_link(self, chat_id: int, rotate: bool) -> None:
        """/stick: Eve Link's pairing link, a URL button (it opens a page that hands off to the app)."""
        from ..link.stick_link import NEW_LINE, OFF_LINE, PAIR_LINE, UPDATE_TEXT

        try:
            url = await self._maker.stick_link(rotate) if self._maker is not None else ""
        except Exception as e:  # noqa: BLE001 — a token that cannot be written is a line, not a silence
            log.warning("telegram: /stick failed (%s)", type(e).__name__)
            url = ""
        if not url:
            await self._say(chat_id, OFF_LINE)
            return
        await self.api.send_url_buttons(chat_id, NEW_LINE if rotate else PAIR_LINE, [(UPDATE_TEXT, url)])

    async def _open_apps(self, chat_id: int) -> None:
        """/apps: the Mini App's Open button, at its address right now."""
        url = self._maker.home_url() if self._maker is not None else ""
        if not url:
            await self._say(chat_id, APPS_OFF_LINE)
            return
        await self.api.send_web_apps(chat_id, APPS_TEXT, [("Open eve", url)])

    async def _direct_tool(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        """One direct app call under the owner's policy (apps_mcp.AppsBridge.decide): open_app loads an app for
        the turn; reads run, explicit read policies refuse writes, and args-aware policy permits routine
        private edits while consequential or unknown writes require a whole-action approval."""
        if name == apps_mcp.OPEN_TOOL:
            return self._direct.open(args, self._direct_open)
        # The model named an up app's tool without opening it: the app opens now, so its real tools are offered
        # from the next round (_think re-offers when _direct_open changes). A tool the app lacks is refused below
        # with the app's real tool names, as a result the next round repairs from, never a failed turn.
        self._direct.ensure_open(name, self._direct_open)
        prepare = getattr(self._direct, "prepare", None)
        if prepare is not None:
            # Code may verify a private calendar target and pin guest delivery off. Judge and execute
            # exactly those prepared arguments; an unsuccessful read leaves the approval requirement intact.
            args = await asyncio.to_thread(prepare, name, args)
        decision = self._direct.decide(name, args)
        if decision.action == "refuse":
            log.info("telegram: apps: refused %s", name)
            return {"ok": False, "reason": decision.why}
        # The action policy distinguishes routine changes from consequential ones, with or without outside text.
        if decision.action == "ask":
            # Firm, and only a bare allow runs it (review, 2026-10-05): a strict ask took "ok, and what's the
            # weather tomorrow?" as its answer with no relay on, and consent.approves read the "ok" as a yes.
            question = self._write_question(apps_mcp, name, args)
            if question is None:
                log.info("telegram: apps: %s refused unasked (too long to show whole)", name)
                return dict(tool_gate.TOO_LONG)
            answer = await self._ask_user(question, chat_id, title=APP_ASKS_TITLE, choices=ALLOW_DENY, firm=True,
                                          outside=bool(self._read_now()), withdrawable=True)
            if isinstance(answer, consent.Withdrawn):
                log.info("telegram: apps: %s withdrawn by a typed message", name)
                return tool_gate.withdrawn(answer.text)
            if consent.bare_decision(answer) != "allow":
                return {"ok": False, "reason": "the owner said no; do not retry it"}
        return await asyncio.to_thread(self._direct.execute, name, args)

    async def _share_tool(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        """share_file / find_contact (share.py): owner only. share_file sends nothing until the owner taps Allow on
        the exact file and recipient; the approval token never reaches the model (Share.ask_and_share)."""
        if self._share is None:
            return {"ok": False, "reason": share.OFF_REASON}
        if chat_id not in self.config.owner_ids:
            return {"ok": False, "reason": "Only a configured owner can share files."}
        if name == "share_file":
            # any live question, not the slot: the slot names a settled future until its done callback runs, while
            # an older question still waits (Lean ShareGate P3, 2026-10-05)
            if self._live_question() is not None:
                return {"ok": False, "reason": QUESTION_WAITING_REASON}
            try:
                return await self._share.ask_and_share(
                    args, lambda question: self._ask_alone(question, chat_id, title="Share a file"))
            except _QuestionWaiting:                       # ask_and_share dropped the pending share on the way out
                return {"ok": False, "reason": QUESTION_WAITING_REASON}
        return await self._share.handle(name, args)

    async def _app_tool(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        """One Composio call under args-aware policy: reads and permitted routine edits run; explicit
        read policy refuses writes, and consequential or unknown writes need the owner's whole-action yes."""
        web = composio_tools.web_toolkit_slugs(name, args)
        if web:
            # The public web is eve's own web_search, one round; through Composio it cost the office-hours
            # turns of 2026-09-30 every round they had (composio_tools.TOOLKITS, WEB_TOOLKITS).
            log.info("telegram: apps: refused web toolkit %s; web_search instead", ", ".join(web))
            return {"ok": False, "reason": f"{', '.join(web)} is not used here: look the web up with "
                                           f"{websearch.TOOL_NAME}, which answers in one step."}
        lite = _lite()
        if lite:
            # eve lite: the owner's own Gmail and Calendar are reached here, and a connection change asks first
            decision = composio_tools.decide_lite(name, args, self._app_policy)
        else:
            decision = composio_tools.decide(name, args, self._app_policy)
        if decision.action == "refuse":
            log.info("telegram: apps: refused %s (%s)", name, ", ".join(decision.slugs))
            return {"ok": False, "reason": decision.why}
        # The action policy owns confirmation; outside text does not add another question for routine edits.
        if decision.action == "ask":
            # Firm, and only a bare allow runs it, as the direct apps' ask (review, 2026-10-05). eve lite's email
            # goes only through here, so a send is shown whole with Gmail's own allowance.
            question = self._write_question(composio_tools, name, args,
                                            mail=lite and composio_tools.sends_mail(name, args))
            if question is None:
                log.info("telegram: apps: %s refused unasked (too long to show whole)", name)
                return dict(tool_gate.TOO_LONG)
            answer = await self._ask_user(question, chat_id, title=APP_ASKS_TITLE, choices=ALLOW_DENY, firm=True,
                                          outside=bool(self._read_now()), withdrawable=True)
            if isinstance(answer, consent.Withdrawn):
                log.info("telegram: apps: %s withdrawn by a typed message", name)
                return tool_gate.withdrawn(answer.text)
            if consent.bare_decision(answer) != "allow":
                return {"ok": False, "reason": "the owner said no; do not retry it"}
        return await asyncio.to_thread(self._apps.execute, name, args)

    async def _robot_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """The robot's own tools, as the voice has them (voice_agent._slow_tool / _tool). In stealth the
        robot stays asleep: the camera may still look (it moves nothing), the head and the explorer may not."""
        from ..robot import head as head_mod

        if name == "look":
            if self._scene is None:
                return {"ok": False, "reason": "vision is not set up on this computer"}
            return await self._scene.look()
        if name in ("look_around", "find", "move_head", "go_explore") and self.stealth:
            return {"ok": False, "reason": "stealth mode: the robot is playing asleep and will not move"}
        if name == "look_around":
            if self._head is None or self._scene is None:
                return {"ok": False, "reason": "head control or vision is not set up on this computer"}
            return await head_mod.look_around(self._head, self._scene)
        if name == "find":
            if self._head is None or self._scene is None:
                return {"ok": False, "reason": "head control or vision is not set up on this computer"}
            return await head_mod.find(self._head, self._scene, str(args.get("target") or ""))
        if name == "move_head":
            if self._head is None:
                return {"ok": False, "reason": "head control is not set up on this computer"}

            def num(key: str) -> Optional[float]:
                v = args.get(key)
                return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

            hold = num("hold_secs")
            return await self._head.move(num("yaw"), num("pitch"), relative=args.get("relative") is True,
                                         hold_secs=head_mod.DEFAULT_HOLD_SECS if hold is None else hold)
        if name == "go_explore":
            if self._on_explore is None:
                return {"ok": False, "reason": "exploring is not set up on this computer"}
            if self.task_running:
                return {"ok": False, "reason": "a task is running; stop it first"}
            try:
                await self._on_explore()
            except Exception as e:  # noqa: BLE001 — ExploreRefused and friends carry a reason
                return {"ok": False, "reason": str(e) or type(e).__name__}
            return {"ok": True}
        if name == "take_notes":
            action = str(args.get("action") or "status")
            if self._phone_notes is not None:
                # The phone's when it was said on its Eve Link call, or while its notes are on; None otherwise.
                phone = await self._phone_notes(action, self._call_reader(), later=self._after_turn.append)
                if phone is not None:
                    return phone
            if self._notes is None:
                return {"ok": False, "reason": "note taking is not set up on this computer"}
            taker = self._notes()
            if action == "start":
                return taker.start()
            if action == "stop":
                return await taker.stop("asked from Telegram")
            return {"ok": True, **taker.status()}
        if name == "set_sound":
            on = args.get("on")
            if not isinstance(on, bool):
                return {"ok": False, "reason": "on must be true or false"}
            if self._on_sound is None:
                return {"ok": False, "reason": "sound control is not set up on this computer"}
            self._on_sound(on)
            return {"ok": True, "sound": "on" if on else "off"}
        claim = " ".join(str(args.get("claim") or "").split())
        if not claim:
            return {"ok": False, "reason": "nothing to remember"}
        if self._memory is None:
            return {"ok": False, "reason": "permanent memory is not set up on this computer"}
        kept = await asyncio.to_thread(self._memory.star, claim)      # records.star: starred.md, for good
        return {"ok": True, "kept": kept} if kept else {"ok": False, "reason": "could not write it down"}

    async def _think_hard(self, question: str, chat_id: Optional[int] = None) -> dict[str, Any]:
        if not question:
            return {"ok": False, "reason": "empty question"}
        if self._thinker is None:
            return {"ok": False, "reason": "deep reasoning is off on this computer; answer as best you can"}
        # The slow brain can outlast a turn's "typing…": it keeps its own for as long as it may take.
        self._signs.keep_typing(chat_id, "think", TYPING_THINK_SECS)
        try:
            # The slow brain gets who the owner is and what was said today (owner, 2026-09-23): "given what I
            # told you this morning" needs it. With no memory it is asked exactly as before.
            context = await asyncio.to_thread(self._think_context) if self._memory is not None else ""
            if context:
                return await self._thinker(question, context=context)
            return await self._thinker(question)
        finally:
            self._signs.stop_typing(chat_id, "think")


# TelegramInlet._tool's fixed tools: name -> handler, called as handler(inlet, name, args, chat_id). Checked
# before the owner's apps and the second brain, exactly as the if-chain it replaced (2026-09-23).
ROBOT_TOOLS = ("look", "look_around", "find", "move_head", "go_explore", "set_sound", "remember", "take_notes")
TOOL_HANDLERS: dict[str, Callable[..., Awaitable[dict[str, Any]]]] = {
    "start_task": TasksMixin._tool_start_task,
    "opentable_search": TasksMixin._tool_opentable_search,
    "steer_task": TasksMixin._tool_steer_task,
    "stop_task": TasksMixin._tool_stop_task,
    "recent_messages": HistoryMixin._tool_recent_messages,
    "start_coding_session": ToolsMixin._tool_start_coding_session,
    "take_photo": ToolsMixin._tool_take_photo,
    "screenshot": ToolsMixin._tool_screenshot,
    "send_file": ToolsMixin._tool_send_file,
    "list_files": ToolsMixin._tool_list_files,
    menu_tools.READ_FILE: ToolsMixin._tool_read_file,
    **{robot: ToolsMixin._tool_robot for robot in ROBOT_TOOLS},
    websearch.TOOL_NAME: ToolsMixin._tool_web_search,
    **{menu: ToolsMixin._tool_menu for menu in menu_tools.TOOL_NAMES},
    events.TOOL_NAME: ToolsMixin._tool_events,
}
