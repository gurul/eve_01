"""What a turn is offered: its prompt parts and tool lists, the toolsets the router opens, and the tools a Work session may
borrow.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Collection, Optional

from ..apps import canvas, events, find_image, nyt, phone_location
from ..core import tool_gate
from ..memory import second_brain
from ..models import anthropic_responses
from ..routing import app_router, menu_tools, toolset_router
from ..services import agentcard as agentcard_mod
from ..services import america, apps_mcp, opentable, science_search, watch, websearch
from ..voice import meet
from . import rundown, share
from .inlet_questions import SESSION_READ
from .model_call import AllowedNames
from .prompts import recall_line
from .tool_offer import RECENT_MESSAGES_TOOL, intent_block, own_tools, tools_for
from .turn_state import _FROM_APP, _SESSION


def _comes_and_goes(name: str) -> bool:
    """Whether a tool belongs to a toolset opened for one turn (a direct app's, the workspace's, Share's), or is
    open_app, whose list of closed toolsets changes with them. _app_tools keeps these last."""
    return (name == apps_mcp.OPEN_TOOL or bool(apps_mcp.split_name(name)[0]) or name.startswith("COMPOSIO_")
            or name in share.TOOL_NAMES)


anthropic_responses.CACHE_TOOL_TAILS.append(_comes_and_goes)

# One logger for the whole door, under the name its log lines have always had.
log = logging.getLogger("eve_bridge.chat.telegram")

# The toolsets that are telegram's own rather than apps_mcp's direct apps, as open_app names them (2026-10-05). With
# the toolset router on (toolset_router.py, EVE_TOOLSET_ROUTER not off), a turn offers these only when its
# words or Jev call for them, or open_app opens them; before, every turn paid for all of them. Each label is what
# the toolset really is, and names nothing it is not (the owner's rule for prompts).
LENT_LABELS = {
    toolset_router.SHARE: "sending a file from this Mac to another person by iMessage or email",
    toolset_router.WORKSPACE: "the owner's Slack, Notion, Linear and other connected apps",
}
LENT_ORDER = (toolset_router.SHARE, toolset_router.WORKSPACE)
# A direct app's toolset -> the Composio toolkit that holds the owner's other accounts of it (composio_tools.
# OTHER_ACCOUNT_TOOLKITS): opening the one opens the workspace too, so every account is read (2026-10-20).
OTHER_ACCOUNT_OF = {toolset_router.CALENDAR: "googlecalendar", toolset_router.GMAIL: "gmail"}
# Tools the chat offers that a session does not get: the ones that steer eve's own chat or relays, pair the phone, or
# start, steer or stop a computer task on the Mac's screen (a session already runs on the Mac), and the / menu's
# hand-offs, whose result is a message to the owner's chat that ends the chat's turn.
SESSION_HIDDEN: frozenset[str] = frozenset({
    "claude_relay", "codex_relay", "start_coding_session", "set_stealth", "pair_eve_link",
    "start_task", "steer_task", "stop_task",
}) | menu_tools.HANDS_OFF
SESSION_NOT_OFFERED = ("not run: that is not one of eve's tools for a Work session. tools/list has every tool a "
                       "session may call.")
SESSION_NO_CHAT = "not run: eve's chat isn't running, or no owner has texted it yet, so nobody can be asked."
OWNER_NO_ANSWER = "the owner did not answer, so it did not run. Do not try it again unless the owner asks."


class OfferMixin:
    """What each turn may use.

    Part of TelegramInlet (telegram.py), whose ``__init__`` sets every attribute read here."""

    def _rundown_tools(self, app_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """A rundown's tools: its read tools (rundown.tools), and recent_messages while the chat log is kept. The
        instructions name recent_messages on every turn (recall_line, in the cached prefix), so a rundown offers it
        too: no name in a prompt that the turn does not offer (owner's rule; review, 2026-10-08)."""
        tools = rundown.tools(app_tools, self._direct)
        return tools + [RECENT_MESSAGES_TOOL] if self._chat_log is not None else tools

    async def _turn_parts(self, tail: int, *, warm: bool = False) -> tuple[dict[str, Any], set[str],
                                                                             list[dict[str, Any]]]:
        """What every round of a turn sends besides its items: request()'s keyword arguments, the tool names the
        model may call, and the app tools (the rundown narrows them). The cache warm-up (``warm``) sends the same,
        but with the router on it opens no toolset: the previous turn's would be stale (2026-10-05)."""
        mem_tools = self._memory_tools()
        prof, today = ("", "")
        if self._memory is not None:
            prof, today = await asyncio.to_thread(self._prompt_memory, tail, history=not (self._daily and not warm))
        routed = (self._toolset_mode != "off") if warm else self._routed
        # A rundown strips Share's tools (rundown.tools), so its block would name tools it does not
        # offer (review, 2026-10-05; the owner's rule: no name in a prompt that is not offered).
        lend_blocks = not routed and not (self._daily and not warm)
        opened, lent = (set(), set()) if warm and routed else (self._direct_open, self._lent)
        lists = self._tool_lists(opened, lent, routed)
        app_tools, watch_tools = lists["app_tools"], lists["watch_tools"]
        live = self._live_apps()                    # eve's apps with a hub here, in tool order (app_registry)
        # a direct app's tool that this turn did not open is still the bridge's to answer (AllowedNames); with the
        # router on, so is a Composio tool while the workspace is closed (_tool opens it and runs the call)
        allowed = AllowedNames(lists["allowed"], self._routed_owns if routed else
                               getattr(self._direct, "owns", None) if self._direct is not None else None)
        # a rundown offers only its read tools (rundown.tools), so events_search's line and the tool-choice lines
        # ride every other turn; each line names only tools this turn offers (intent_block)
        everyday = not (self._daily and not warm)
        choice = intent_block({str(t["name"]) for t in watch_tools + mem_tools + app_tools} | set(allowed)
                              | {str(t["name"]) for t in own_tools()} | {websearch.TOOL_NAME},
                              self._direct_up()) if everyday and menu_tools.enabled() else ""
        watch_block = "\n\n".join(b for b in (choice, self._events_line() if everyday else "",
                                                self._watcher.instructions() if self._watcher is not None else "",
                                                self._meeter.instructions() if self._meeter is not None else "",
                                                *(hub.instructions() for _, hub in live),
                                                self._canvas.instructions() if self._canvas is not None else "",
                                                self._agentcard.instructions() if self._agentcard is not None else "",
                                                self._america.instructions() if self._america is not None else "",
                                                opentable.instructions(wide=menu_tools.enabled())
                                                if self._opentable_enabled else "",
                                                self._share.instructions()
                                                if self._share is not None and lend_blocks else "",
                                                # which account each app call names, while an app has two;
                                                # only while Composio's tools ride: a failed start still knows
                                                # the accounts (Lean RoutedTurn P5, 2026-10-05)
                                                getattr(self._apps, "accounts_note", lambda: "")()
                                                if not routed and self._composio_up() and any(
                                                    str(t.get("name", "")).startswith("COMPOSIO_")
                                                    for t in app_tools) else "",
                                                # which direct apps are up and what may change in each
                                                self._direct.instructions()
                                                if self._direct is not None and getattr(self._direct, "started", False)
                                                else "")
                                                if b)
        parts = {"profile": prof, "app_tools": app_tools, "vault": self._vault is not None, "today": today,
                 "memory_tools": mem_tools, "watch_tools": watch_tools, "watch_block": watch_block,
                 "direct_apps": self._direct_up(),
                 "recall": recall_line(self._chat_log is not None, self._memory is not None),
                 "chat_tools": lists["chat_tools"]}
        if routed:
            parts["lent_block"] = self._lent_block(lent)
        return parts, allowed, app_tools

    def _tool_lists(self, opened: set[str], lent: set[str], routed: bool) -> dict[str, Any]:
        """The tool lists one turn offers, and their callable names: what ``_turn_parts`` sends and what a Work
        session's eve MCP server offers (``session_tools``), built in one place so the two cannot drift
        (docs/work-sessions.md). ``allowed`` is a plain set here; ``_turn_parts`` wraps it in AllowedNames."""
        mem_tools = self._memory_tools()
        app_tools = self._app_tools(opened, lent, routed)
        loc_tools = phone_location.tools()          # once a turn: the phone's location, while it has shared one
        sci_tools = science_search.tools()          # papers' titles and abstracts, while EVE_SCIENCE_SEARCH is on
        # The New York Times (nyt.py), while EVE_NYT is on: headlines always, the four key tools with NYT_API_KEY
        sci_tools = sci_tools + nyt.tools()
        # a real picture for a card (Wikipedia), while EVE_FIND_IMAGE is on: app turns only, the one place a card is
        # drawn; a call is spoken, so it never pays for the tool or the lookup (owner, 2026-10-13: voice "should be
        # faster")
        pic_tools = find_image.tools() if _FROM_APP.get() is not None else []
        live = self._live_apps()                    # eve's apps with a hub here, in tool order (app_registry)
        allowed = {t["name"] for t in app_tools} | {t["name"] for t in mem_tools} | (
            set(second_brain.SECOND_BRAIN_TOOL_NAMES) if self._vault is not None else set()) | (
            set(watch.TOOL_NAMES) if self._watcher is not None else set()) | (
            set(meet.TOOL_NAMES) if self._meeter is not None else set()) | {
            n for app, _ in live for n in app.mod().TOOL_NAMES} | (
            {str(t["name"]) for t in loc_tools}) | (
            {str(t["name"]) for t in sci_tools}) | (
            {str(t["name"]) for t in pic_tools}) | (
            set(canvas.TOOL_NAMES) if self._canvas is not None else set()) | (
            set(agentcard_mod.TOOL_NAMES) if self._agentcard is not None else set()) | (
            set(america.TOOL_NAMES) if self._america is not None else set()) | (
            set(opentable.TOOL_NAMES) if self._opentable_enabled else set()) | (
            set(share.TOOL_NAMES) if self._share is not None else set()) | (
            {RECENT_MESSAGES_TOOL["name"]} if self._chat_log is not None else set()) | {
            str(t["name"]) for t in self._menu_tools()}
        # Optional shared chat/call services contribute their tools and instructions here:
        # all ride one slot.
        watch_tools = self._menu_tools() + (self._watcher.tools() if self._watcher is not None else []) + (
            self._meeter.tools() if self._meeter is not None else []) + [
            t for _, hub in live for t in hub.tools()] + (
            loc_tools) + (
            sci_tools) + (
            pic_tools) + (
            self._canvas.tools() if self._canvas is not None else []) + (
            self._agentcard.tools() if self._agentcard is not None else []) + (
            self._america.tools() if self._america is not None else []) + (
            opentable.tools(wide=menu_tools.enabled()) if self._opentable_enabled else []) + (
            # routed: Share's tools are a lent toolset, last in the list (_app_tools)
            self._share.tools() if self._share is not None and not routed else [])
        return {"memory_tools": mem_tools, "app_tools": app_tools, "watch_tools": watch_tools, "allowed": allowed,
                "chat_tools": [RECENT_MESSAGES_TOOL] if self._chat_log is not None else []}

    # -- a Work session's tools (eve_mcp.py, docs/work-sessions.md) --
    def session_tools(self) -> tuple[list[dict[str, Any]], set[str]]:
        """The tools a Work session's eve MCP server offers, and their names: the chat brain's own lists
        (``_tool_lists``) as an unrouted turn with every up direct app opened offers them, less SESSION_HIDDEN and
        any tool that is not a plain function (the hosted web search has no MCP form). Never a second copy: a
        tool that comes or goes for the chat comes or goes here on the next tools/list."""
        lists = self._tool_lists(set(self._direct_up()), set(), routed=False)
        offered = tools_for(self.config, lists["memory_tools"], lists["app_tools"], self._vault is not None,
                            lists["watch_tools"], lists["chat_tools"])
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for t in offered:
            name = t.get("name") if isinstance(t, dict) else None
            if t.get("type") != "function" or not isinstance(name, str) or not name:
                continue
            if name in SESSION_HIDDEN or name in seen:
                continue
            seen.add(name)
            out.append(t)
        return out, seen

    async def session_call(self, name: str, args: Any, *, sid: str) -> tuple[dict[str, Any], str]:
        """One tool call from a Work session → (its result, the outside source it read, or ""). The call takes the
        chat's own path: a name the session was not offered is refused; ``tool_gate.needs_confirmation`` with
        SESSION_READ as the read (so recording, joining and answering ask, as after any read), then ``_gate``,
        which asks the owner on the phone and waits (``_ask_user``, ``config.ask_timeout_secs``); then ``_tool``,
        where the apps' own policies ask for their consequential writes, purchases and shares as in the chat.
        A question nobody answers ends as OWNER_NO_ANSWER. The chat turn's ``_taint`` is never read or written
        here. Known side effect: a direct app the call names is opened for the chat's next turn too
        (``_direct_tool``'s ensure_open), as a call from the chat would."""
        chat_id = self._chat_id
        if chat_id is None:
            return {"ok": False, "reason": SESSION_NO_CHAT}, ""
        _, allowed = self.session_tools()
        if not isinstance(name, str) or name not in allowed:
            log.info("telegram: work session %s: refused a name it was not offered", sid[:8])
            return {"ok": False, "reason": SESSION_NOT_OFFERED}, ""
        args = dict(args) if isinstance(args, dict) else {}
        session: dict[str, Any] = {"sid": sid, "unanswered": False}
        token = _SESSION.set(session)
        try:
            if tool_gate.needs_confirmation(name, args, SESSION_READ):
                result = await self._gated_tool(name, args, chat_id, read=SESSION_READ)
            else:
                result = await self._tool(name, args, chat_id)
        finally:
            _SESSION.reset(token)
        if not isinstance(result, dict):
            result = {"ok": True, "result": result}
        if session["unanswered"] and result.get("ok") is False:
            result = {"ok": False, "reason": OWNER_NO_ANSWER}
        outside = tool_gate.source(name) if tool_gate.taints(name, args) else ""
        log.info("telegram: work session %s: %s %s", sid[:8], name, "ok" if result.get("ok", True) else "not ok")
        return result, outside

    # -- the always-carried toolsets (toolset_router.ALWAYS, 2026-10-08) --
    def _menu_tools(self) -> list[dict[str, Any]]:
        """The / menu's tools (menu_tools.py), then events_search while Ticketmaster's key is set: on every turn,
        in a fixed order, so the cached prefix holds. None while EVE_MENU_TOOLS is off."""
        if not menu_tools.enabled():
            return []
        return menu_tools.tools() + self._events.tools()

    def _events_line(self) -> str:
        """events_search's instruction while it is lent; it names watch_add's ticketmaster kind only when the
        watcher offers it (no name in a prompt that the turn does not offer)."""
        if not menu_tools.enabled() or not self._events.enabled():
            return ""
        watching = self._watcher is not None and "ticketmaster" in self._watcher.kinds()
        return events.instructions(watching)

    # -- the routed toolsets (toolset_router.py, 2026-10-05) --
    def _lendable(self) -> list[str]:
        """The lent toolsets this Mac has (in LENT_ORDER): Share when lent, the workspace while
        Composio's session is up."""
        have = {toolset_router.SHARE: self._share is not None,
                toolset_router.WORKSPACE: self._composio_up()}
        return [name for name in LENT_ORDER if have[name]]

    def _other_accounts_for(self, toolsets: Collection[str]) -> frozenset[str]:
        """The Composio apps holding another account of a direct app among ``toolsets`` (calendar -> the work
        calendar, gmail -> the work Gmail); empty while Composio is down or holds none."""
        if not self._composio_up():
            return frozenset()
        try:
            held = frozenset(self._apps.other_account_apps())
        except Exception:  # noqa: BLE001 — an older or fake bridge without the method holds none
            return frozenset()
        wanted = {kit for name, kit in OTHER_ACCOUNT_OF.items() if name in toolsets}
        return held & wanted

    def _lent_block(self, lent: Collection[str]) -> str:
        """The open lent toolsets' instructions, for request()'s lent_block; "" with none open."""
        blocks = []
        if toolset_router.WORKSPACE in lent and self._composio_up():
            blocks.append(getattr(self._apps, "accounts_note", lambda: "")())
        if toolset_router.SHARE in lent and self._share is not None:
            blocks.append(self._share.instructions())
        return "\n\n".join(b for b in blocks if b)

    def _refresh_lent(self, parts: dict[str, Any], allowed: set[str]) -> list[dict[str, Any]]:
        """After this turn's toolsets changed: the app tools (and, routed, the lent instructions) rebuilt into
        ``parts`` and ``allowed``, in place. Returns the new app tools."""
        app_tools = self._app_tools()
        parts["app_tools"] = app_tools
        if self._routed:
            parts["lent_block"] = self._lent_block(self._lent)
        allowed |= {t["name"] for t in app_tools}
        return app_tools

    def _routed_owns(self, name: str) -> bool:
        """AllowedNames' claim while routed: a direct app's tool (AppsBridge.owns), or Composio's while it is up."""
        if self._direct is not None and self._direct.owns(name):
            return True
        return self._composio_up() and name in self._apps.names

    def _lend(self, name: str) -> None:
        """A call to a closed lent toolset's tool opens it for the rest of the turn (as AppsBridge.ensure_open for
        a direct app): the call runs now, and its tools are offered from the next round. Never a failed turn."""
        if self._routed and name in self._lendable():
            self._lent.add(name)

    def _lent_tools(self, name: str) -> list[dict[str, Any]]:
        try:
            if name == toolset_router.SHARE and self._share is not None:
                return list(self._share.tools())
            if name == toolset_router.WORKSPACE and self._composio_up():
                return list(self._apps.tools())
        except Exception as e:  # noqa: BLE001 — a toolset that cannot list its tools offers none this turn
            log.warning("telegram: the %s tools are unavailable (%s)", name, type(e).__name__)
        return []

    def _open_toolsets(self, args: dict[str, Any]) -> dict[str, Any]:
        """open_app while routed: opens direct apps and lent toolsets alike, for the rest of the turn. A name that
        is no toolset here is not repeated back (the owner's rule): the result names the ones that are."""
        up, lendable = self._direct_up(), self._lendable()
        here = up + lendable
        wanted = apps_mcp.open_asked(args)
        good = [a for a in wanted if a in here]
        if not good:
            return {"ok": False, "reason": "that is not one of the toolsets here; the ones here: " + ", ".join(here)}
        self._direct_open.update(a for a in good if a in up)
        self._lent.update(a for a in good if a in lendable)
        tools = [t["name"] for t in (self._direct.tools() if up else [])
                 if apps_mcp.split_name(t["name"])[0] in good]
        for name in good:
            if name in lendable:
                tools += [str(t["name"]) for t in self._lent_tools(name)]
        out: dict[str, Any] = {"ok": True, "opened": good, "tools": tools}
        if len(good) < len(wanted):
            out["note"] = "some names asked for are not toolsets here; the ones here: " + ", ".join(here)
        return out

    def _device_tools(self) -> frozenset[str]:
        """The tools this turn offers that are a device's (app_router.ALL_TOOLS): each live device app's own tools
        as its hub lends them, and take_photo when eve's own tools have it. Empty when the turn has none, and then
        the app router is not asked."""
        names = {str(t.get("name")) for app, hub in self._live_apps() for t in hub.tools()}
        names |= {str(t.get("name")) for t in own_tools()}
        return frozenset(names) & app_router.ALL_TOOLS

    def _app_tools(self, opened: Optional[set[str]] = None, lent: Optional[set[str]] = None,
                   routed: Optional[bool] = None) -> list[dict[str, Any]]:
        """The apps' tools for this turn: eve's app maker while the Mini App is live, then the direct apps'
        (open_app and the opened apps' tools), then Composio's once its session is up (both start on a thread).

        Routed (the toolset router on, 2026-10-05): the opened direct apps' tools, then the open lent toolsets'
        (the workspace's Composio tools, Share's), then open_app over every toolset still closed, last:
        what changes from turn to turn, or mid-turn, sits at the end of the list so the cached prefix is longest."""
        opened = self._direct_open if opened is None else opened
        lent = self._lent if lent is None else lent
        routed = self._routed if routed is None else routed
        out = list(self._maker.tools()) if self._maker is not None else []
        if routed:
            up = self._direct_up()
            if up:
                out += [t for t in self._direct.tools() if apps_mcp.split_name(t["name"])[0] in opened]
            lendable = self._lendable()
            for name in (toolset_router.WORKSPACE, toolset_router.SHARE):
                if name in lent and name in lendable:
                    out += self._lent_tools(name)
            closed = ([(a, apps_mcp.SERVERS[a].label) for a in up if a not in opened]
                      + [(n, LENT_LABELS[n]) for n in lendable if n not in lent])
            head = apps_mcp.open_tool_spec(closed)
            return out + ([head] if head else [])
        if self._direct is not None and getattr(self._direct, "started", False):
            out += self._direct.tools_for(opened)
        if self._apps is None or not getattr(self._apps, "started", False):
            return out
        try:
            return out + list(self._apps.tools())
        except Exception as e:  # noqa: BLE001 — a session that cannot list its tools offers none this turn
            log.warning("telegram: the apps' tools are unavailable (%s)", type(e).__name__)
            return out

    def _read_now(self) -> str:
        """What the work running now has read from outside eve: a Work session's tool call counts as having read
        what the session wrote (SESSION_READ, ``_SESSION``); anything else is the chat turn's own ``_taint``."""
        return SESSION_READ if _SESSION.get() is not None else self._taint

    def _direct_up(self) -> list[str]:
        """The direct apps that are up now (apps_mcp.AppsBridge.apps); none before the bridge has started."""
        if self._direct is None or not getattr(self._direct, "started", False):
            return []
        return list(getattr(self._direct, "apps", []) or [])

    def _composio_up(self) -> bool:
        return self._apps is not None and bool(getattr(self._apps, "started", False))
