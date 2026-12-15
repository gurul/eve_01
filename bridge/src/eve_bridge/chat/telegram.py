"""Telegram: text eve from a phone.

Until this module the only way words reached eve was the microphone: a
conversation needs a live mic subscription (daemon._converse), so away from the
desk there was no eve at all. This is a text door. The daemon long-polls the
Telegram Bot API — outbound HTTPS only, so there is no port to open, no webhook
and no public URL — and a message from the owner becomes one turn for a small
text brain that can answer, start the same computer agent the voice starts,
stop it, answer its questions, think hard, and send a photo from the robot.

This door reaches a Mac with full computer control, so the rules are strict and
they are code, not prompt:

* Only the owner's numeric Telegram id, in a private chat, reaches a model.
  Everyone and everything else is dropped with no reply (``accept``). A bot
  with no allowlist never starts (``configured``).
* Words that are not the owner's own — a forwarded message — never reach a
  model either: they are the easiest way to put someone else's instructions in
  front of an agent that can click.
* A backlog is not replayed. Telegram keeps undelivered messages for a day; a
  task texted while the daemon was down must not run when it comes back.
* Only the human approves. A task's question goes to the chat and the owner's
  next message is its answer; nobody else's message can be. A question with
  known answers also gets inline buttons; a tap is accepted only from an owner
  id in their private chat, with a key this run made (``accept_tap``, ``_on_tap``).
* "stop" is code, not a model call: it works when the model is down.
* What the owner wrote is never logged, and neither is the token. The token is
  part of every Bot API URL, so HTTP errors are rewritten before they are
  raised, and every log record in the process is checked as it is made (``hide_token``).

Three halves, as in think.py: a pure core (``configured``, ``accept``,
``request``, ``parse_response``) that runs in tests, ``BotApi``
which is the only part that touches Telegram, and ``TelegramInlet`` which ties
them to what the daemon lends it. It ships OFF (``TELEGRAM_DEFAULT``).

Where each part is, all in this package:

* the pure core: config.py (settings, who the owner is), inbound.py (``accept``), choices.py (questions and
  buttons), lines.py (code words and fixed replies), prompts.py and tool_offer.py (what the model reads),
  model_call.py (``request``, ``parse_response``), owner_files.py, turn_state.py (which call or app turn the running
  work began on);
* the Bot API: bot_api.py;
* ``TelegramInlet``: this file has its start, its stop and the turn loop (``_think``). The rest of its methods are mixins
  that share its state: inlet_inbound.py (one message in), inlet_messages.py (what is sent), inlet_questions.py
  (what waits on the owner, the gate), inlet_tasks.py (the Mac task), inlet_relay.py (Claude Code, Codex, Muse),
  inlet_history.py (history and memory), inlet_offer.py and inlet_tools.py (a turn's tools, and running one),
  inlet_calls.py (calls and app turns), inlet_chief.py. work_signs.py ("typing…") is an object of its own.

Memory (owner, 2026-09-23), when the daemon lends a ``memory.Memory``: every
line of the chat is written to the day's transcript the moment it is typed or
sent (``_note``, ``_record``), so a restart or a crash costs nothing and the
voice sees this chat live. Each turn's prompt carries the owner's profile and
today's transcript, both channels, in an order the prompt cache can reuse
(``request``); the memory tools come from the Memory and run through it. With
no Memory lent nothing is written and the prompt is what it always was.

The chief of staff (chief.py, 2026-09-29), when the daemon lends one (EVE_CHIEF on): its tools ride the
watcher's slot, its line rides the turn's note, /jobs and "<word> c<N>" are code words, its Go is a Yes/No
question, and its Mac steps run through the task slot with their receipt in place of "Task result". With no chief
lent every request, reply and menu is byte for byte what it was (tests/test_telegram_chief.py compares them with
origin/main's).

eve lite (EVE_PROFILE=lite, profile.py; docs/lite.md): the same inlet is the brain of eve's web app,
app-only with one local chat (``_lite_configured``). It offers only eve lite's tools (``own_tools``, ``tools_for``)
and refuses any other before a handler runs (``_tool``); its instructions are INSTRUCTIONS_LITE with the web app's
style, app block and apps block (``request``); the code words of features it does not have get LITE_NOT_HERE
(``_lite_code_word``); its Composio calls are judged by ``composio_tools.decide_lite``; and an OpenRouter 402 is
LITE_NO_CREDIT_LINE. With EVE_PROFILE unset none of it runs (tools/owner_golden.py holds the bytes).

Every message leaves through ``BotApi.send_message``, which composes it with
telegram_format.py (one shape: a bold title where the voice is not eve's own,
a blank line, short paragraphs as Telegram HTML, split at 4096 on a paragraph
boundary). A message kind is a ``title`` the inlet passes; the body stays plain
text here, so the tests read what was said, not its markup.
"""

from __future__ import annotations

import asyncio
import collections
import inspect
import json
import logging
import secrets
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Optional, Sequence

from ..apps import app_registry, canvas, events, nyt
from ..chief import chief as chief_mod
from ..coding import claude_launch, codex_chat
from ..core import spend, tool_gate, turn_ledger
from ..link import link_reactions
from ..memory import memory_cues
from ..routing import app_router, grade_router, menu_tools, quick_answers, small_talk, toolset_router
from ..services import agentcard_tools, composio_tools, opentable, watch
from ..voice import meet
from . import chat_log, rundown, telegram_images
from .bot_api import BotApi, BotApiError, MutedBotApi, diagnose, hide_token
from .choices import Choice, _Keyboard, _Question
from .config import CHANNEL, TelegramConfig, _lite, configured
from .inbound import Inbound, _att_of, _attached
from .inlet_calls import CallsMixin
from .inlet_chief import ChiefMixin
from .inlet_history import HISTORY_TURNS, TODAY_CHARS, HistoryMixin
from .inlet_inbound import InboundMixin
from .inlet_messages import MessagesMixin
from .inlet_offer import OfferMixin
from .inlet_questions import QuestionsMixin
from .inlet_relay import DEFAULT_PERMISSION_TIMEOUT_SECS, RELAY_PROMPTS_MAX, RelayMixin
from .inlet_tasks import MAIL_SEND_REASON, TasksMixin, _Progress
from .inlet_tools import ToolsMixin, receipt_line
from .lines import (
    AMERICA_COMMAND,
    AMERICA_MENU,
    APPS_WORDS,
    BOT_COMMANDS,
    CALL_ON_IT,
    CLAUDE_OFF,
    CLAUDE_ON,
    CLAUDE_PREFIX,
    DROPPED_LINE,
    EVE_PREFIX,
    FAILED_LINE,
    JOBS_MENU,
    LITE_KEY_REJECTED_LINE,
    LITE_NO_CREDIT_LINE,
    LITE_NOT_HERE,
    MEET_COMMAND,
    MEET_TITLE,
    NOTES_TITLE,
    PROGRESS_CLOSED_LINE,
    PROGRESS_STOPPED_LINE,
    RESTART_LINE,
    SCREEN_NOW,
    SPEND_WORDS,
    STAR_REACTION,
    STEALTH_OFF,
    STEALTH_ON,
    STICK_NEW_WORDS,
    STICK_WORDS,
    STOP_BUTTON,
    STOP_WORDS,
    TANGLED_LINE,
    TURN_RESTART_LINE,
    VAULT_REACTION,
    WATCH_COMMAND,
    WATCH_WORDS,
)
from .model_call import (
    Create,
    SentenceStream,
    call_names,
    graded,
    key_rejected,
    message_item,
    no_credit,
    offered_names,
    parse_response,
    request,
    with_after_tool,
)
from .owner_files import capture_screen
from .prompts import (
    CALL_NOTE,
    CALL_NOTE_LITE,
    INSTRUCTIONS,
    INSTRUCTIONS_LITE,
    INSTRUCTIONS_ROBOT,
    OUT_OF_ROUNDS_NOTE,
    recall_line,
    turn_context,
)
from .tool_offer import RECENT_MESSAGES_TOOL, TOOL_NAMES, _lite_has, intent_block, own_tools
from .turn_state import (
    _APP_GRADE,
    _FROM_APP,
    _FROM_CALL,
    _TURN_MEMORY_CALLS,
    _TURN_SOURCES,
    _chat_steer,
    _SteerEntry,
    _Steering,
)
from .work_signs import TYPING_TURN_SECS, WorkSigns

if TYPE_CHECKING:
    from ..memory.memory import Memory

log = logging.getLogger(__name__)

# What the daemon, the CLI, the Mini App and the evals in bridge/tools read through this module. The evals also replace
# ``parse_response`` and ``MAX_TOOL_ROUNDS`` here, so ``_think``, which looks them up, stays in this file. Anything else
# is imported from the module that defines it.
__all__ = [
    "AMERICA_COMMAND",
    "APPS_WORDS",
    "CALL_NOTE",
    "CHANNEL",
    "CLAUDE_OFF",
    "CLAUDE_ON",
    "CLAUDE_PREFIX",
    "INSTRUCTIONS",
    "INSTRUCTIONS_LITE",
    "INSTRUCTIONS_ROBOT",
    "Inbound",
    "LITE_NOT_HERE",
    "MAX_TOOL_ROUNDS",
    "MEET_COMMAND",
    "MEET_TITLE",
    "MutedBotApi",
    "NOTES_TITLE",
    "RECENT_MESSAGES_TOOL",
    "SCREEN_NOW",
    "SPEND_WORDS",
    "STEALTH_OFF",
    "STEALTH_ON",
    "STICK_NEW_WORDS",
    "STICK_WORDS",
    "STOP_BUTTON",
    "STOP_WORDS",
    "TODAY_CHARS",
    "TOOL_NAMES",
    "TelegramConfig",
    "TelegramInlet",
    "WATCH_COMMAND",
    "WATCH_WORDS",
    "_APP_GRADE",
    "_FROM_APP",
    "_FROM_CALL",
    "configured",
    "diagnose",
    "graded",
    "hide_token",
    "intent_block",
    "make_inlet",
    "message_item",
    "offered_names",
    "own_tools",
    "parse_response",
    "recall_line",
    "request",
]

TOOL_LINE_CHARS = 1500              # one tool result in the transcript, at most
# The tool results worth keeping in the transcript: what eve found out or did for the owner. The memory
# tools are not here (their results are memory already), nor the owner's apps (third-party mail and files
# are not the owner's conversation), nor calls whose result is only "ok" (owner, 2026-09-23).
TRANSCRIBED_TOOLS = ("web_search", "science_search", *nyt.TOOL_NAMES, "think_hard", "look", "look_around", "find", "take_photo",
                     "remember", "capture_note", "watch_add", "watch_remove", "watch_pause", "watch_resume", "watch_set_end",
                     "meet_join", "meet_leave")
# Model calls in one turn that may use tools, at most; then one more that may not (OUT_OF_ROUNDS_NOTE). It was 6
# until 2026-09-30, when "find the office hours for my classes and add them to my calendar" ran out one call
# before adding the events and the whole turn came back as "I got tangled up in that one", twice.
MAX_TOOL_ROUNDS = 10
BACKOFF_MAX_SECS = 60.0
FATAL_CODES = (401, 404, 409)       # bad token, malformed token, another poller on this token
TURN_RESTART_SECS = 2.0              # all of those lines together: a restart is never held up longer
_FROM_ENV: Any = object()            # TelegramInlet(toolset_route=...) not given: built from the environment
# Work an app turn starts that outlives the turn and answers later in its own messages: it does not keep the app's
# stream open (owner_busy). Its lines still go to the app while a stream that continues the turn is open, and to
# Telegram once none is (link_chat.LinkChat.deliver).
APP_BACKGROUND_JOBS = frozenset({
    "telegram-agent", "telegram-call-warm", "telegram-edit", "telegram-progress", "telegram-codex",
    "telegram-codex-progress", "telegram-claude", "telegram-relay", "telegram-board"})


def _tool_line(result: Any) -> str:
    """A tool result as one transcript line: its JSON, at most TOOL_LINE_CHARS."""
    try:
        text = json.dumps(result, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(result)
    return text if len(text) <= TOOL_LINE_CHARS else text[:TOOL_LINE_CHARS - 1] + "…"


class TelegramInlet(InboundMixin, QuestionsMixin, MessagesMixin, TasksMixin, RelayMixin, HistoryMixin, OfferMixin, ToolsMixin, CallsMixin, ChiefMixin):
    """Polls, decides who may speak, runs one text turn at a time, and owns at most one computer task.

    Everything it needs from the daemon is lent as a callable, as the voice session's are, so the tests
    drive it with fakes and no network:

    * ``create``        — responses.create, dict in, dict out (computer_agent.make_response_creator)
    * ``agent_factory`` — (on_event, ask_user) -> ComputerAgent, the one the voice uses
    * ``busy``          — True while the desk has the Mac: a spoken conversation or its task
    * ``brief``         — eve's opening brief (recall.opening_brief), read per turn; it goes in the turn's
                          developer note, worded for a chat
    * ``on_photo``      — note -> {"ok", "path", "caption"} (daemon._photo_for_owner)
    * ``thinker``       — question -> {"ok", "answer"} (think.make_thinker), or None
    * ``on_state``      — the board's phase, for a texted task
    * ``memory``        — memory.Memory, or None (memory off): every turn is written to its transcript as
                          it happens, the profile and today's transcript are in the prompt, its tools are
                          offered and "remember that" stars through it. None: no capture, no memory tools,
                          and the prompt a memory-less chat has always had
    * ``apps``          — composio_tools.ComposioBridge: the owner's apps by API (Gmail read only, the
                          calendar writable, everything else asked first), or None. Since 2026-10-04 it holds
                          Slack, Notion, Linear and the long tail; the rest is ``direct``
    * ``direct``        — apps_mcp.AppsBridge: Gmail, Calendar, Drive (Google's APIs), GitHub and Maps (their MCP
                          servers), opened per turn (open_app), or None
    * ``vault``         — second_brain.VaultConfig: the owner's own notes, todos and journals as a local
                          markdown vault (PARA+), captured from this chat and read back, or None
    * ``watcher``       — watch.Watcher: prices, quotes and ticket releases watched on a schedule; its tools are
                          offered, /watches lists them, and its alerts reach this chat through ``tell_owner``
    * ``chief``         — chief.Chief, or None (EVE_CHIEF off: then nothing below changes a byte of any
                          request, reply or tool list). On: take_on, jobs_list and close_card ride the watcher's slot, the
                          card line rides the turn's note, /jobs and "<word> c<N>" are code words, and its Mac
                          steps run through ``_start_task`` (``chief_start``), their result going to the chief
                          as a receipt in place of "Task result" (design 3.2, 2026-09-29). The daemon lends it
                          after the inlet exists, because it is built from the inlet's own sends and asks
    * ``screen``        — () -> Path | None: a JPEG of the screen (capture_screen); tests hand in a fake
    * ``scene``, ``head`` — the daemon's SceneWatcher and Head, for look / look_around / find / move_head
    * ``on_explore``    — () -> None: "go explore" (daemon._request_explore)
    * ``on_sound``      — (bool) -> None: mute / unmute (daemon._set_sound)
    * ``on_caption``    — (dict) -> None: a page on the robot's screen (daemon._on_caption)
    * ``notes``         — () -> RoomNotes: the room note-taker (daemon._room_notes_taker), for take_notes
    * ``_phone_notes``  — (action, call reader) -> awaitable dict | None: notes on the phone
                          (phone_call.PhoneCalls.notes_action), lent by the daemon with the Mini App; take_notes
                          tries it first, and None means the room note-taker answers
    * ``terminal``      — (cwd, text) -> str: type a line into the Claude Code terminal for that session;
                          "" when it went in (the owner's message gets a reaction), else the line to say
    * ``claude_sessions`` — () -> [cwd], or an awaitable of it: the running Claude Code sessions' folders,
                          newest first, for the "claude on" picker (the daemon's leaves out sessions whose
                          process is gone, probing ps and lsof on a worker thread: claude_live.picker_sessions_off_loop)
    * ``launcher``      — (folder, harness) -> str: open a new coding session on the Mac
                          (claude_launch.open_session). "new claude" (code word) and the start_coding_session
                          tool walk claude_launch's tree: personal or work, then general or which folder;
                          ``launch_root`` and ``launch_recent`` feed it

    "claude on" / "claude off" is the terminal relay, explicit only (owner, 2026-09-21): while on, the chat
    is the terminal. What Claude Code says (``relay_text``), asks (an AskUserQuestion call, shown as a
    question by ``relay_tool_call``) and waits on (``relay_notification``) is forwarded here, and plain
    text is typed into its terminal; "eve: <text>" is for eve. Only what the terminal shows in white
    travels: no thinking, no tool calls, no result tails (owner, 2026-09-21, "the gray stuff"). The relay is bypass: the daemon allows a tool call without asking (daemon.py), and only
    the owner's always_ask commands (rm, sudo) become a yes/no here (``decide_permission``, with Allow and
    Deny buttons; silence defers to Claude Code's own flow, never denies).

    Inline buttons (owner, 2026-09-23): yes/no prompts, a relayed question's options and the pickers ("claude
    on", "new claude", the Codex folders) are buttons under the message. A tap arrives as a callback_query
    (``_on_tap``), is always answered, and does exactly what typing its words would. Typing still works.

    Progress (owner, 2026-09-23): a computer task started here, and each Codex relay turn, has one progress
    message with a Stop button (``_open_progress``). Steps edit it in place, paced and never a no-op; the
    result is a new message replying to the owner's request. Any refusal falls back to plain messages.

    The robot shows what the chat is doing — the phase on its face, a caption for each task step and the
    result — unless the owner has said "stealth mode": then it acts asleep (idle, no captions, no head)
    until "wake up". Stealth is a code word, never a model call.
    """

    def __init__(self, config: TelegramConfig, api: Any, create: Create, *,
                 stream_create: Optional[Callable[[dict[str, Any], Callable[[str], None]], Awaitable[dict[str, Any]]]] = None,
                 agent_factory: Optional[Callable[..., Any]] = None, agent_enabled: bool = True,
                 busy: Callable[[], bool] = lambda: False, brief: Callable[[], str] = lambda: "",
                 on_photo: Optional[Callable[[str], Awaitable[dict[str, Any]]]] = None,
                 thinker: Optional[Callable[..., Awaitable[dict[str, Any]]]] = None,
                 on_state: Callable[[str], None] = lambda state: None,
                 memory: Optional[Memory] = None, apps: Any = None, direct: Any = None, vault: Any = None,
                 chat_log: Optional[chat_log.ChatLog] = None,
                 watcher: Optional[watch.Watcher] = None,
                 chief: Optional[chief_mod.Chief] = None,
                 meeter: Optional[meet.Meeter] = None,
                 canvas: Optional[canvas.Canvas] = None,
                 agentcard: Any = None,
                 america: Any = None,
                 opentable_enabled: bool = False,
                 share: Any = None,
                 toolset_mode: Optional[str] = None,
                 toolset_route: Any = _FROM_ENV,
                 grader: Any = _FROM_ENV,
                 app_route: Any = _FROM_ENV,
                 small_talk_ask: Any = _FROM_ENV,
                 screen: Callable[[], Optional[Path]] = capture_screen,
                 scene: Any = None, head: Any = None,
                 on_explore: Optional[Callable[[], Any]] = None,
                 on_sound: Optional[Callable[[bool], None]] = None,
                 on_caption: Optional[Callable[[dict[str, Any]], None]] = None,
                 notes: Optional[Callable[[], Any]] = None,
                 terminal: Optional[Callable[[str, str], Awaitable[str]]] = None,
                 launcher: Callable[[Path, str], Awaitable[str]] = claude_launch.open_session,
                 launch_root: Optional[Path] = None,
                 launch_recent: Callable[[], list[claude_launch.Recent]] = claude_launch.load_recent,
                 claude_sessions: Callable[[], Any] = lambda: [],
                 codex: Optional[codex_chat.CodexChat] = None,
                 codex_folders: Callable[[], list[Path]] = codex_chat.accessible_folders,
                 permission_timeout_secs: float = DEFAULT_PERMISSION_TIMEOUT_SECS,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 **app_hubs: Any) -> None:
        self.config = config
        self.api = api
        self._create = create
        self._agent_factory = agent_factory
        self._agent_enabled = agent_enabled
        self._busy = busy
        self._brief = brief
        self._memory = memory
        # The chat log (chat_log.py), or None (EVE_CHAT_LOG=0): with it the history survives a quiet spell and
        # a restart, hand-offs are notes in it, and recent_messages reads it. None: the RAM history of before.
        self._chat_log = chat_log
        self._window_seq = 0                              # the log line the shown history starts at (_log_window)
        self._window_gen = -1                             # the log's generation it was computed for (forget moves it)
        self._seeded_chats: set[int] = set()              # chats this run has seeded the log for (_seed_log)
        # The owner lines this turn's recent_messages calls returned: the reply's quote is looked for among them
        # (quoted_line) and tagged on the reply's log line, so the next "before that" is a lookup.
        self._recall_seen: list[Any] = []
        self._memory_tools_cache: Optional[list[dict[str, Any]]] = None
        self._on_photo = on_photo
        self._thinker = thinker
        self._on_state = on_state
        self._apps = apps                                  # composio_tools.ComposioBridge, or None
        self._direct = direct                              # apps_mcp.AppsBridge, or None
        self._direct_open: set[str] = set()                # the direct apps whose tools this turn has (open_app)
        self._maker: Any = None                            # apps_maker.ChatMaker once the Mini App runs, or None
        # Notes on the phone (phone_call.PhoneCalls.notes_action), lent with the Mini App: take_notes said on a
        # Eve Link call records the phone, not the desk (owner, 2026-10-04: "take notes on the go").
        self._phone_notes: Optional[Callable[..., Awaitable[Optional[dict[str, Any]]]]] = None
        # Run once the current turn is over, its reply sent or read out (_turn): the phone's notes let the chat's
        # listener go only then, so "Taking notes." is said on the call, not texted (review, 2026-10-04).
        self._after_turn: list[Callable[[], None]] = []
        self._app_policy = composio_tools.toolkit_policy()
        self._vault = vault                                # second_brain.VaultConfig (enabled), or None
        self._watcher = watcher                            # watch.Watcher, or None (EVE_WATCH=0)
        self.chief = chief                                 # chief.Chief, or None (EVE_CHIEF off)
        self._turn_said = ""                               # the owner's words in the running turn: take_on's door
        self._steering: Optional[_Steering] = None         # the running text turn's inbox (EVE_CHAT_STEER)
        self._chief_task: Optional[tuple[str, int]] = None   # (card id, step) of the running task, when a chief's
        self._meeter = meeter                              # meet.Meeter, or None (EVE_MEET=0, no Chrome attach)
        # eve's apps (app_registry.APPS: lights, spotify, firetv, obsbot, ...): each hub at self._<slot>, or None when
        # it is off or not set up on this Mac. Read on every call (_live_apps), so a test or the eval may set one.
        app_registry.check_hubs(app_hubs)
        for app in app_registry.with_tools():
            setattr(self, "_" + app.slot, app_hubs.get(app.slot))
        self._canvas = canvas                              # canvas.Canvas, or None (no CANVAS_BASE_URL/CANVAS_API_TOKEN)
        self._agentcard = agentcard
        self._purchases = agentcard_tools.AgentCardTools(agentcard) if agentcard is not None else None
        self._america = america                           # optional U.S. legal/government sources
        self._america_closed = False
        self._america_jobs: dict[int, asyncio.Task] = {}
        self._america_phases: dict[int, str] = {}
        self._america_questions: dict[int, _Question] = {}
        self._opentable_enabled = bool(opentable_enabled and agent_enabled and agent_factory is not None)
        self._opentable_agent: Any = None
        self._share = share                                # share.Share, or None (EVE_SHARE off)
        # Which toolsets a turn starts with (toolset_router.py, 2026-10-05): "off" lends every enabled toolset on every
        # turn, as before the router (byte for byte with origin/main only while no apps are lent: the apps' own
        # blocks were reworded in review); otherwise keywords, plus Jev when a route is configured (None: keywords).
        self._toolset_mode = toolset_router.mode() if toolset_mode is None else toolset_mode
        self._toolset_route = ((toolset_router.make_router() if self._toolset_mode != "off" else None)
                               if toolset_route is _FROM_ENV else toolset_route)
        # Jev's grade of an "auto" app turn (grade_router.py): made once here; None (EVE_GRADE_ROUTER=off, or
        # no Jev route) leaves every auto turn as it was.
        self._grader = grade_router.make_grader() if grader is _FROM_ENV else grader
        # Whether a turn's request is for one of the owner's devices (app_router.py, EVE_APP_ROUTER): Jev's call,
        # made once here; None (off, auto while not SHIPPED, no Jev route, or eve lite) leaves every turn as it
        # was. ``_app_claim`` and ``_app_refused`` are the last turn's verdict and how many start_task calls it
        # refused: written by _think for the intent eval and the tests to read, never read by a turn.
        self._app_route = ((None if _lite() else app_router.make_router()) if app_route is _FROM_ENV
                           else app_route)
        self._app_claim = app_router.NO_CLAIM
        self._app_refused = 0
        # Small talk answered fast by Haiku (small_talk.py, EVE_SMALL_TALK): its one call, or None (off: every turn
        # goes to the brain, today's behaviour). Tests lend a fake.
        self._small_talk_ask = ((small_talk.ask if small_talk.enabled() else None) if small_talk_ask is _FROM_ENV
                                else small_talk_ask)
        # Concerts, games and shows by place and date (events.py): lent while TICKETMASTER_API_KEY is set, its
        # requests counted by the watcher's limiter when one runs (the same key's quota).
        self._events = events.Events(limiter=lambda: self._watcher.limiter if self._watcher is not None else None)
        self._lent: set[str] = set()                       # this turn's open Share / workspace toolsets
        self._daily = False                                # the running turn is a rundown (_think)
        # What outside text this turn has read (tool_gate.py): "" while the turn holds only the owner's words; once
        # set, an acting call asks the owner first (_gate). Set per turn by _think.
        self._taint = ""
        self._routed = False                               # the router decided this turn's toolsets
        self._call_say: Optional[Callable[[str], None]] = None   # a phone call's reader (phone_call.Call.say)
        self._quick = quick_answers.QuickAnswers()               # the time, the weather, a sum: by code
        self._stream_create = stream_create                # responses streamed a sentence at a time, on a call
        self._streamed: Optional[str] = None               # this turn's reply, already read out as it was made
        self._screen = screen
        self._scene, self._head = scene, head
        self._on_explore, self._on_sound, self._on_caption = on_explore, on_sound, on_caption
        self._notes = notes
        self._codex = codex or codex_chat.CodexChat(
            ask_user=lambda question: self._ask_user(question, self._codex_chat, outside=True))
        self._codex_folders = codex_folders
        self._codex_chat: Optional[int] = None
        self._codex_title = ""
        self._codex_epoch = 0
        # Bumped when the Claude relay goes on or off: an image downloading meanwhile is never retargeted.
        # Separate from the Codex epoch, which only a change of Codex chat may bump (a bump strands the
        # running Codex turn's steps and result).
        self._claude_epoch = 0
        self._codex_lock = asyncio.Lock()
        self._terminal = terminal
        self._launcher, self._launch_root, self._launch_recent = launcher, launch_root, launch_recent
        self._launch: Optional[claude_launch.LaunchFlow] = None   # a new session's tree, being walked
        self._claude_sessions = claude_sessions
        self._join_after_launch = False                   # "claude on" with nothing running: join what opens
        # "claude on" whose session list is still being read (off the loop): the owner's messages that arrive
        # meanwhile wait here and are handled, in order, once the relay has joined or asked which session.
        self._claude_on_job: Optional[asyncio.Task] = None
        # Each with the call it was said on (``_FROM_CALL``), so it is replayed as its own work, not the "claude on"
        # job's: typed stays typed, said stays said.
        # The third item is the question count when it arrived (``_ARRIVED``).
        self._held: list[tuple[Inbound, Optional[Callable[[str], None]], int]] = []
        # Which call Claude's lines answer. Claude's lines come back from daemon tasks, not from the job that typed
        # the prompt, so each line is read with the origin (``_FROM_CALL``) of the prompt Claude is answering:
        # ``_relay_prompts`` holds each prompt typed into the session with its origin, oldest first, until Claude
        # begins it (its UserPromptSubmit hook, ``relay_turn_began``); ``_relay_origin`` is the origin of the turn
        # Claude is in, None for a turn that is not a prompt eve typed. A line takes it when it arrives, not at
        # the batch's flush.
        self._relay_prompts: collections.deque[tuple[str, Optional[Callable[[str], None]]]] = collections.deque(
            maxlen=RELAY_PROMPTS_MAX)
        self._relay_origin: Optional[Callable[[str], None]] = None
        self._permission_timeout = permission_timeout_secs
        self.stealth = False
        self.claude = False                               # the terminal relay
        self.muse = False                                 # the owner's words go to Muse on the Pi (muse_pi)
        self._chat_id: Optional[int] = next(iter(sorted(config.owner_ids)), None)   # a private chat's id is the user's
        self._relay_cwd: str = ""                          # the session Claude last spoke from
        self._relay_pin: str = ""                          # the session picked at "claude on"; "" follows the last
        # Set when the session eve just opened says it started (relay_session_started); None for a session that was
        # already running. Typing waits on it: keystrokes sent while Claude Code is still starting are lost.
        self._relay_ready: Optional[asyncio.Event] = None
        # (title, subtitle, body, options, origin) waiting for the next batch; origin: the reader of the call the
        # line's prompt was said on, taken when the line arrived
        self._relay_lines: list[tuple[str, str, str, tuple[Choice, ...], Optional[Callable[[str], None]]]] = []
        self._relay_flush: Optional[asyncio.Task] = None
        self._last_ask_at = float("-inf")                  # a question or yes/no just went to the phone
        self._clock, self._wall, self._sleep = clock, wall, sleep
        # ("user" | "eve", text): what this chat said to eve, until it goes quiet. Relay and command lines
        # are never in it (_note): they are the transcript's only.
        self.turns: list[tuple[str, str]] = []
        # Each turn's transcript kind, beside self.turns ("" for a line the transcript does not have): which
        # of the history's lines the today block must leave out (_shown).
        self._turn_kinds: list[str] = []
        self._conv: Optional[str] = None                  # this chat's transcript conversation, while it is open
        self._last_turn_at: Optional[float] = None
        self._sync_turns()                                # a restart resumes the chat from the log
        self._turn_lock = asyncio.Lock()
        # Text turns not yet answered, waiting for the lock or running: (chat id, message id) per turn. A turn
        # still here when the daemon stops is told so (_shutdown), never dropped in silence.
        self._open_turns: dict[int, tuple[int, int]] = {}
        # Eve Link's chat (link_chat.py): where an app turn's lines go, ``(turn id, text, kind)`` → whether the
        # app has them (kind "say", or "ask" for a question that waits on the owner); False sends to Telegram as
        # before. And the jobs app turns started that are still running, for owner_busy.
        self.app_out: Optional[Callable[[str, str, str], bool]] = None
        # The app's upload store (link_uploads.UploadStore, the link door's own; set by the daemon and by LinkChat):
        # every picture or file eve sends the owner is kept there too and shown in the app (_send_media). None: no
        # app copy (no Eve Link door on this Mac).
        self.link_uploads: Any = None
        self._app_jobs: set[asyncio.Task] = set()
        # The card each app turn's take_on filed, by turn id (``app_filed``): the Work tab's New job opens exactly
        # the card its own turn filed, never one another turn filed meanwhile. The oldest go past MAX_APP_FILED.
        self._app_filed: dict[str, str] = {}
        self._agent: Any = None
        self._agent_task: Optional[asyncio.Task] = None
        self._task_chat: Optional[int] = None             # the running task's chat and words, for a restart notice
        self._task_goal = ""
        # One progress message per running piece of work, edited in place, with a Stop button (_open_progress).
        # The owner message a text turn answers is kept while the turn runs, so a task it starts can reply to it.
        self._task_progress: Optional[_Progress] = None
        self._codex_progress: Optional[_Progress] = None
        self._turn_request = 0
        self._pending_answer: Optional[asyncio.Future] = None
        self._pending_answer_chat: Optional[int] = None
        # A permission prompt with Allow/Deny buttons is strict: only a tap or a clear yes/no answers it, and
        # any other text goes where it would have gone without the prompt (to Claude while relaying), so a
        # message meant for Claude is never eaten as a non-answer (owner, 2026-09-23; relay weakness 3).
        self._pending_strict = False
        # A strict prompt's own button words, typed ("always allow", "allow for task"): an answer as well as a
        # bare yes or no is. Empty when the prompt has no buttons beyond yes and no.
        self._pending_words: frozenset[str] = frozenset()
        # The pending question is firm (``_Question.firm``, the chief's Go): strict with or without a relay.
        self._pending_firm = False
        # The permission prompt waiting on the owner, when the pending question is one. It belongs to the
        # relayed session: when the relay goes off or moves to another session it is settled as "no answer"
        # (the Mac dialog decides), so it never lingers to take the owner's next message, meant for eve,
        # as its answer (owner, 2026-09-23; review of "claude off" with Allow/Deny still on the screen).
        self._permission_future: Optional[asyncio.Future] = None
        # Every question still open, in the order it was asked. The slot above always names the newest one
        # whose future is not done (_show_question), so a typed answer reaches the innermost question still
        # waiting, whatever order the others end in. A saved "before" per question used to lose an outer
        # question when two inner ones ended out of order.
        self._questions: list[_Question] = []
        self._question_seq = 0                            # questions opened so far (_Question.seq, _ARRIVED)
        # Inline buttons: key -> (keyboard, choice). The generation makes keys from before a restart unknown.
        self._taps: dict[str, tuple[_Keyboard, Choice]] = {}
        self._tap_gen = secrets.token_hex(3)
        self._tap_seq = 0
        self._options_board: Optional[_Keyboard] = None       # the relayed question's option buttons
        self._picker_board: Optional[_Keyboard] = None        # the latest picker (claude on, new claude, codex)
        self._stopped_from_chat = False
        # The running task's agent has returned: its result is on its way (the progress message closing, the
        # result being sent), and a stop now has nothing left to stop. A "stop" typed in that window used to
        # say "Stopped." and eat the finished task's result.
        self._task_returned = False
        self._stopping = False                            # _shutdown has begun: no new edit jobs are started
        # Owner messages wearing eve's 👀 (an image on its way): a 👍 that then cannot be set takes it off,
        # so the message never keeps saying "on its way" after it arrived (review, 2026-09-23).
        self._seen_marks: set[int] = set()
        # Reactions on the owner's messages in the Eve Link app (link_reactions.py): an app turn's message gets a
        # negative id from here, and _receipt sets its reaction here instead of in Telegram. Kept beside the
        # transcripts when memory is on, so the app's history shows them after a restart.
        self.app_reactions = link_reactions.Reactions()
        store = self.transcripts
        if store is not None and getattr(store, "enabled", False) and isinstance(getattr(store, "root", None), Path):
            self.app_reactions.attach(store.root / link_reactions.FILE_NAME)
        self._jobs: set[asyncio.Task] = set()
        self._dropped_ids: set[int] = set()
        # "typing…" and "Thinking…" (work_signs.py). The sleep is read at each call, so a test may swap it.
        self._signs = WorkSigns(api, lambda secs: self._sleep(secs), drafts=config.drafts)

    # -- the loop --
    @property
    def task_running(self) -> bool:
        return self._agent_task is not None and not self._agent_task.done()

    def task_view(self) -> str:
        """What screen live shows now (screen_live.py): "" when no task runs, "browser" while Polar's agent has the
        task (also once the web reader handed it on to Polar), "desktop" for any other body. Read-only."""
        if not self.task_running:
            return ""
        agent = self._agent
        for _ in range(3):                              # the reflex wrapper, the web reader, the body itself
            if agent is None:
                break
            if getattr(agent, "provider", "") == "polar":
                return "browser"
            agent = getattr(agent, "_inner", None) or getattr(agent, "_current", None)
        return "desktop"

    async def run(self) -> None:
        if self.config.app_only:
            # EVE_TELEGRAM=app: the brain without the door. Nothing polls Telegram; this waits to be stopped.
            log.info("telegram: app only (EVE_TELEGRAM=app): Telegram is not polled and nothing is sent to it; "
                     "turns come from the Eve Link app, at %s with %s effort", self.config.model, self.config.effort)
            try:
                await asyncio.Event().wait()
            finally:
                await self._shutdown()
            return
        log.info("telegram: listening for %d owner id(s); text turns go to %s at %s effort",
                 len(self.config.owner_ids), self.config.model, self.config.effort)
        self._spawn(self._set_commands(), "telegram-commands")
        offset: Optional[int] = None
        backoff = 1.0
        try:
            while True:
                try:
                    updates = await self.api.get_updates(offset)
                except BotApiError as e:
                    if e.code in FATAL_CODES:
                        log.error("telegram: stopped — the Bot API answered %s (%s). 401/404 is a wrong "
                                  "EVE_TELEGRAM_TOKEN; 409 is another program polling the same bot.",
                                  e.code, e.description)
                        return
                    log.warning("telegram: poll failed (%s); retrying in %.0f s", e, backoff)
                    await self._sleep(backoff)
                    backoff = min(BACKOFF_MAX_SECS, backoff * 2)
                    continue
                backoff = 1.0
                for update in updates:
                    # Nothing Telegram sends may end the loop: a shape this code does not know is one
                    # more thing to drop (accept() says "malformed"), never a crash.
                    uid = update.get("update_id") if isinstance(update, dict) else None
                    if isinstance(uid, int):
                        offset = uid + 1                 # acknowledged on the next poll: handled once
                    self._dispatch(update)
                self._close_quiet_chat()
        finally:
            await self._shutdown()

    async def _shutdown(self) -> None:
        self._stopping = True
        if self._purchases is not None:
            self._purchases.shutdown()
        # An open progress message would keep saying "On it" with a live-looking Stop button that, after the
        # restart, only answers "expired" (review, 2026-09-23). Closed first, best effort, briefly.
        for progress, line in ((self._task_progress, PROGRESS_STOPPED_LINE), (self._codex_progress, PROGRESS_CLOSED_LINE)):
            if progress is not None and not progress.closed:
                try:
                    await asyncio.wait_for(self._close_progress(progress, line), timeout=3)
                except Exception:  # noqa: BLE001 — shutting down: best effort only
                    pass
        await self._settle_open_asks()
        if self._agent is not None and self.task_running:
            self._agent.cancel(reason="the daemon is stopping")
            # A restart used to end a texted task in silence (live, 2026-09-23: a Chrome task died with two
            # restarts from another session's firmware flash, and the owner waited). Say so, briefly.
            chat, goal = self._task_chat, self._task_goal
            if chat is not None:
                try:
                    await asyncio.wait_for(self._say(chat, RESTART_LINE.format(goal=goal[:120])), timeout=3)
                except Exception:  # noqa: BLE001 — shutting down: best effort only
                    pass
        # Taken as the jobs are cancelled: every turn still open now is one whose answer will never come.
        cut_off = list(self._open_turns.values())
        for job in list(self._jobs):
            job.cancel()
        if cut_off:
            # Best effort, and briefly: one line per cut-off turn, as a reply to the owner's message, all within
            # TURN_RESTART_SECS so a slow Telegram never holds up the restart.
            try:
                await asyncio.wait_for(asyncio.gather(*(self._say(chat, TURN_RESTART_LINE, reply_to=message_id)
                                                        for chat, message_id in cut_off), return_exceptions=True),
                                       timeout=TURN_RESTART_SECS)
            except Exception:  # noqa: BLE001 — shutting down: best effort only
                pass
            log.info("telegram: %d chat turn(s) cut off by the restart; the owner was told, best effort", len(cut_off))
        typing = self._signs.close()
        await asyncio.gather(*self._jobs, *typing, return_exceptions=True)
        closer = getattr(self._america, "close", None)
        if callable(closer) and not self._america_closed:
            self._america_closed = True
            try:
                closing = closer()
                if inspect.isawaitable(closing):
                    await closing
            except Exception as exc:  # noqa: BLE001 — closing a provider must not cost the inlet's shutdown
                log.warning("telegram: /america could not close (%s)", type(exc).__name__)
        await self._codex.close()
        self._close_chat()

    def menu_commands(self) -> tuple[tuple[str, str], ...]:
        """The / menu as this inlet runs: BOT_COMMANDS, plus /jobs while the chief is on, /america and /opentable
        while they are on, each before /stop. Telegram's menu is set from it (_set_commands)."""
        # /jobs only while the chief is on: the menu never offers a dead word
        commands = BOT_COMMANDS if self.chief is None else BOT_COMMANDS[:-1] + (JOBS_MENU, BOT_COMMANDS[-1])
        if self._america is not None:
            commands = commands[:-1] + (AMERICA_MENU, commands[-1])
        if self._opentable_enabled:
            commands = commands[:-1] + (opentable.MENU, commands[-1])
        return commands

    async def _set_commands(self) -> None:
        """eve's code words in the / menu of each owner's private chat (a private chat's id is its user's
        id). Once per start, and fail-soft: a menu Telegram refuses leaves every word working when typed."""
        done = 0
        commands = self.menu_commands()
        for owner in sorted(self.config.owner_ids):
            try:
                await self.api.set_commands(commands, owner)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 — a missing menu is cosmetic
                # One owner's refusal (a chat that never opened the bot: "chat not found") must not cost the
                # owners after it their menu (review, 2026-09-23): log it and go on.
                log.warning("telegram: could not set the / menu for one owner chat (%s); the code words still "
                            "work typed", e if isinstance(e, BotApiError) else type(e).__name__)
                continue
            done += 1
        log.info("telegram: / menu set for %d of %d owner chat(s)", done, len(self.config.owner_ids))

    def _spawn(self, coro: Awaitable[None], name: str) -> asyncio.Task:
        task = asyncio.ensure_future(coro)
        try:
            task.set_name(name)
        except AttributeError:
            pass
        self._jobs.add(task)
        task.add_done_callback(self._jobs.discard)
        if _FROM_APP.get() is not None and name not in APP_BACKGROUND_JOBS:
            self._app_jobs.add(task)
            task.add_done_callback(self._app_jobs.discard)
        return task

    def owner_busy(self) -> bool:
        """A turn the owner started is in flight: a text turn waiting for the lock or running, or the work an app
        turn started that answers within it (link_chat.py: the app's stream ends, and its ``busy`` clears, once
        this is False). Synchronous and cheap: two set sizes."""
        return bool(self._open_turns) or any(not t.done() for t in self._app_jobs)

    def _steer_entry(self, inbound: Inbound, addressed_eve: bool = False) -> Optional[_SteerEntry]:
        """EVE_CHAT_STEER: a plain typed message for the chat whose text turn is running goes into that turn's inbox
        (``_Steering``), to be read before its next model call (_steer_into). Its own turn is still queued, as today,
        and ends unasked if the running turn reads it. Only text that got this far: an answer to an open question, a
        tap, relay text, a code word, a command, a quick answer and a withdrawal were all routed above. Never "eve:
        …", a picture or a file, a call's or an app's words, or a message for another chat. None: not steered."""
        steering = self._steering
        if (not _chat_steer() or steering is None or not steering.open or steering.chat_id != inbound.chat_id
                or addressed_eve or inbound.tapped or inbound.image is not None or inbound.uploads
                or _FROM_APP.get() is not None or _FROM_CALL.get() is not None
                or not inbound.text.strip() or EVE_PREFIX.match(inbound.text)):
            return None
        if set(self._open_turns) - steering.keys - {steering.turn}:
            # another turn (a picture, a quick answer's fallback, an app turn) already waits behind the running
            # one: this message, and every later one, keeps its place after that turn, as today
            steering.open = False
            return None
        entry = _SteerEntry(inbound, self._wall())
        steering.inbox.append(entry)
        steering.keys.add(id(inbound))
        log.info("telegram: steer: a message waits for the running turn's next model call")
        return entry

    def _steer_into(self, items: list[dict[str, Any]], round_no: int) -> list[dict[str, Any]]:
        """EVE_CHAT_STEER: before this round's model call, the messages typed since the last one join the turn as
        owner messages, each noted as its own turn notes it (transcript, history, chat log). The last round with
        tools folds nothing: a message then gets its own turn and every round. A running tool is never interrupted:
        this runs only between rounds."""
        steering = self._steering
        if steering is None or not steering.open or not steering.inbox:
            return items
        if round_no >= MAX_TOOL_ROUNDS:
            steering.open = False
            return items
        waiting, steering.inbox = steering.inbox, []
        items = list(items)
        for entry in waiting:
            text = entry.inbound.text
            self._note("user", text, "say", at=entry.arrived)
            items.append(message_item("user", text))
            entry.folded = True
            steering.folded.append(text)
            self._turn_said = f"{self._turn_said}\n{text}" if self._turn_said else text
        log.info("telegram: steer: folded %d message%s into round %d", len(waiting),
                 "" if len(waiting) == 1 else "s", round_no)
        return items

    # -- one turn --
    async def _turn(self, inbound: Inbound, *, image: Optional[telegram_images.ReceivedImage] = None,
                    images: Sequence[telegram_images.ReceivedImage] = (), handoff: bool = False,
                    lane: bool = False, steer: Optional[_SteerEntry] = None) -> None:
        """One message's turn, one at a time. ``lane``: the message came straight from _handle's last step, past
        every code path, so the small-talk lane may answer it (_small_talk_lane); never while another of the owner's
        turns was in flight when it arrived (the owner may be adding to that one). ``steer``: the message also
        waits in the running turn's inbox (EVE_CHAT_STEER); when that turn folds it in, this one ends once it holds
        the lock, so it keeps its place in the queue either way."""
        key = id(inbound)
        queued = bool(self._open_turns)
        self._open_turns[key] = (inbound.chat_id, inbound.message_id)
        try:
            if steer is None:
                await self._answer_turn(inbound, image=image, images=images, handoff=handoff,
                                        lane=lane and not queued)
            else:
                await self._answer_turn(inbound, image=image, images=images, handoff=handoff,
                                        lane=lane and not queued, steer=steer)
        finally:
            self._open_turns.pop(key, None)
            after, self._after_turn = self._after_turn, []
            for done in after:
                try:
                    done()
                except Exception as e:  # noqa: BLE001 — the turn is over either way
                    log.warning("telegram: an end-of-turn step failed (%s)", type(e).__name__)

    async def _answer_turn(self, inbound: Inbound, *, image: Optional[telegram_images.ReceivedImage] = None,
                           images: Sequence[telegram_images.ReceivedImage] = (), handoff: bool = False,
                           lane: bool = False, steer: Optional[_SteerEntry] = None) -> None:
        """One message's turn. ``handoff``: daily_rundown handed this message on (_rundown_handoff): it is answered
        as a rundown, and its words are already in the transcript and the chief's ear from the turn that handed it
        on, so neither hears them twice. ``lane``: the small-talk lane may answer it first (_small_talk_lane); when
        it does, nothing below runs; when it does not, nothing was written or said and the turn goes on as ever.

        The turn ledger (turn_ledger.py) times it from the moment the turn lock is held: its door, its outcome and
        its rounds, never its words."""
        async with self._turn_lock:
            if steer is not None and steer.folded:
                # EVE_CHAT_STEER: the running turn already read these words (_steer_into); its reply answered them
                log.info("telegram: steer: a folded message needs no turn of its own")
                return
            async with turn_ledger.turn(self._ledger_door()) as ledger:
                await self._answer_locked(inbound, ledger, image=image, images=images, handoff=handoff, lane=lane)

    async def _answer_locked(self, inbound: Inbound, ledger: Any, *,
                             image: Optional[telegram_images.ReceivedImage] = None,
                             images: Sequence[telegram_images.ReceivedImage] = (), handoff: bool = False,
                             lane: bool = False) -> None:
        """_answer_turn's body, with the turn lock held and the turn ledger's row open (``ledger``)."""
        if (lane and not handoff and image is None and not images and not inbound.uploads
                and await self._small_talk_lane(inbound)):
            ledger.outcome = "small_talk"
            return
        chat_id = inbound.chat_id
        self._turn_request = inbound.message_id          # a task this turn starts replies to it
        self._streamed = None
        t0 = self._clock()
        pictures = list(images) or ([image] if image is not None else [])
        files = [u for u in inbound.uploads if getattr(u, "kind", "") != "image"]
        user_item = message_item("user", inbound.text or ("Please describe this image." if pictures or not files
                                                          else "Please look at this file."))
        for picture in pictures:
            user_item["content"].append({"type": "input_image", "image_url": picture.data_url(), "detail": "auto"})
        if files:
            from ..link.link_uploads import brain_parts

            for upload in files:
                try:
                    user_item["content"].extend(await asyncio.to_thread(brain_parts, upload))
                except OSError:
                    user_item["content"].append({"type": "input_text", "text": f"(The attached file "
                                                 f"\"{upload.name}\" could not be read.)"})
        image = pictures[0] if pictures else None
        attached = bool(pictures or files)
        arrived = self._wall()
        self._recall_seen = []
        _TURN_SOURCES.set([])                         # this turn's memory sources, its own (memory_sources.py)
        if self._chat_log is not None and self._memory is not None and self._log_chat() not in self._seeded_chats:
            await asyncio.to_thread(self._seed_log)
        # with the chat log, a quiet spell or a restart before this message is a gap note right before it
        items = self._history() + self._gap_before_now(arrived) + [user_item]
        shown = self._turn_kinds[-HISTORY_TURNS:]       # the history's lines, as the transcript has them
        # eve lite has no rundown (its skill reads a vault and apps lite does not have): its words are an ordinary
        # turn, with every tool lite has, Composio's connection manager and its sign-in links included
        lite = _lite()
        daily = handoff or (not attached and not lite and rundown.matches(inbound.text))
        carried_in = ""
        if daily:
            school = await self._canvas_rundown()
            skill, fed = await asyncio.to_thread(
                rundown.context_and_outside, self._vault.root if self._vault else None,
                datetime.fromtimestamp(self._wall()).astimezone(), canvas=school,
                direct_apps=self._direct_up(), composio=self._composio_up())
            # vault todos or Canvas titles fed it: the turn starts tainted, so its reply is kept as outside
            # words even when no read tool ran (round-4 review)
            carried_in = tool_gate.source("daily_rundown") if fed else ""
            items = [message_item("user", inbound.text), message_item("developer", skill)]
            shown = []
        if not handoff:
            self._note("user", (inbound.text + " " + _attached(inbound)).strip() if attached else inbound.text,
                       "image" if pictures else "say", said=inbound.text if attached else None, at=arrived,
                       att=_att_of(inbound))
        tail = self._shown([*shown, self._turn_kinds[-1]]) if self._turn_kinds else 0
        # "typing…" for the whole turn, not only its first 5 s (owner, 2026-09-23), gone before the reply.
        self._signs.keep_typing(chat_id, "turn", TYPING_TURN_SECS)
        usage = {"in": 0, "cached": 0, "out": 0, "instr": 0}
        self._turn_said = inbound.text                # take_on's door floor reads it; gone with the turn
        # EVE_CHAT_STEER: a typed Telegram text turn (never a rundown, a call's or an app's) takes the chat's
        # further plain messages into its next model call (_steer_entry, _steer_into)
        steering = (_Steering(chat_id, turn=id(inbound), said=inbound.text) if _chat_steer() and not daily
                    and not handoff and _FROM_APP.get() is None and _FROM_CALL.get() is None else None)
        if steering is not None:
            self._steering = steering
        try:
            try:
                # an attached file's words, or what a picture shows, are not the owner's: the turn starts
                # tainted (tool_gate.py)
                reply, rounds = await self._think(
                    items, chat_id, daily=daily, tail=tail, usage=usage,
                    taint=tool_gate.ATTACHED if files else tool_gate.PICTURE if pictures else carried_in)
                ledger.rounds = rounds
            finally:
                self._signs.stop_typing(chat_id, "turn")
                self._turn_said = ""
                if steering is not None:
                    # what was not folded in runs as its own turn next, exactly as a queued message does
                    steering.open = False
                    if self._steering is steering:
                        self._steering = None
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — the type only: a message can quote what was asked
            from ..computer.computer_agent import is_connection_drop

            log.warning("telegram: turn failed: %s", type(e).__name__)
            failed = DROPPED_LINE if is_connection_drop(e) else FAILED_LINE
            if lite and no_credit(e):
                failed = LITE_NO_CREDIT_LINE          # OpenRouter's 402: the line says what to do about it
            elif lite and key_rejected(e):
                failed = LITE_KEY_REJECTED_LINE       # OpenRouter's 401: the OAuth key is gone; sign in again
            # the chat log keeps the line, so the next turn sees this message was not answered
            ledger.outcome = "failed"
            self._log_line("eve", failed)
            await self._say(chat_id, failed)
            return
        if not reply:
            ledger.outcome = "silent"
        if reply:
            # Kept whole, OpenUI Lang programs included: a later app turn's history reads them as written, and a
            # Telegram, voice or call turn's reads each as one plain line (link_chat.history_text).
            # the memory lines the reply leaned on ride on its transcript line only (Sources in the app)
            self._note("eve", reply, outside=bool(self._taint), src=_TURN_SOURCES.get() or None)
            self._recall_seen = []
            _TURN_SOURCES.set(None)
            await self._say(chat_id, reply)
        if not handoff:
            await self._chief_heard(chat_id, inbound.text)
        for text in steering.folded if steering is not None else ():
            await self._chief_heard(chat_id, text)          # as each message's own turn would have
        # Counts and seconds only: never what was asked, never what was answered. The token counts say
        # whether the cache-ordered prompt pays off (cached of in), and instr how big the prefix is.
        log.info("telegram: turn answered in %.1f s (%d model call%s; in=%d cached=%d out=%d instr=%d chars)",
                 self._clock() - t0, rounds, "" if rounds == 1 else "s",
                 usage["in"], usage["cached"], usage["out"], usage["instr"])

    @staticmethod
    def _count_usage(response: Any, usage: dict[str, int]) -> None:
        """Add one response's token counts to the turn's. A reply without usage adds nothing."""
        u = response.get("usage") if isinstance(response, dict) else None
        if not isinstance(u, dict):
            return

        def num(value: Any) -> int:
            return value if isinstance(value, int) and not isinstance(value, bool) else 0

        details = u.get("input_tokens_details")
        usage["in"] += num(u.get("input_tokens"))
        usage["out"] += num(u.get("output_tokens"))
        usage["cached"] += num(details.get("cached_tokens")) if isinstance(details, dict) else 0

    def _ledger_model(self, payload: dict[str, Any], response: Any, usage: dict[str, int], started: float) -> None:
        """One chat model call counted (the turn's usage), priced (spend) and timed (turn_ledger): its model,
        milliseconds, this call's own token counts and dollars. Never what was asked or answered."""
        ms = (time.perf_counter() - started) * 1000
        before = dict(usage)
        self._count_usage(response, usage)
        name = str(payload.get("model") or "")
        usd = spend.record_response(spend.CHAT, response, model=name)
        turn_ledger.model(name, ms, usage["in"] - before["in"], usage["cached"] - before["cached"],
                          usage["out"] - before["out"], usd)

    @staticmethod
    def _ledger_door() -> str:
        """The door the turn running now came through, for the turn ledger: a call, the Eve Link app, else the
        Telegram inlet (its chat, the desk controller and every other door that hands it text)."""
        if _FROM_CALL.get() is not None:
            return "call"
        if _FROM_APP.get() is not None:
            return "app"
        return "telegram"

    async def _gated_tool(self, name: str, args: dict[str, Any], chat_id: int,
                          read: Optional[str] = None) -> dict[str, Any]:
        """The taint gate's question, then the call when the owner said yes: ``_gate(...) or _tool(...)``, with the
        asking timed in the turn ledger and the call's row marked ``gated``."""
        started = time.perf_counter()
        refused = await (self._gate(name, args, chat_id) if read is None
                         else self._gate(name, args, chat_id, read=read))
        turn_ledger.gate(name, not refused, (time.perf_counter() - started) * 1000)
        if refused:
            return refused
        with turn_ledger.gated():
            return await self._tool(name, args, chat_id)

    async def _think(self, items: list[dict[str, Any]], chat_id: int, *, daily: bool = False, tail: int = 0,
                     usage: Optional[dict[str, int]] = None, taint: str = "") -> tuple[str, int]:
        usage = usage if usage is not None else {"in": 0, "cached": 0, "out": 0, "instr": 0}
        # The taint gate (tool_gate.py): clean until a call returns outside text, or tainted from the start by an
        # attached file (``taint``); from then on an acting call is the owner's yes first (_gate).
        self._taint = taint
        _TURN_MEMORY_CALLS.set([0])                   # this turn's memory reads (MAX_MEMORY_CALLS), its own
        # One developer note for the whole turn: the clock and the brief, identical in every round of it; on a
        # phone call, also how to answer out loud (it rides the turn's note, so the cached prefix is untouched).
        note = turn_context(self._brief())
        line = self._chief_line()
        if line:                                        # the chief's open cards: after the history, cache-free
            note += "\n\n" + line
        lite = _lite()                           # eve lite (EVE_PROFILE=lite): fixed for the turn
        # Memory cues (memory_cues.py, EVE_MEMORY_CUES): the owner's words turned into memory lookups by code, on a
        # thread beside the rest of the turn's building. The lines ride the turn's note, after the history, so the
        # cached prefix holds. Never in eve lite, never in a rundown; off, nothing here runs.
        cueing: Optional[asyncio.Future[str]] = None
        if (self._memory is not None and not daily and not lite and memory_cues.enabled()
                and self._turn_said.strip()):
            cueing = asyncio.ensure_future(asyncio.to_thread(self._memory.cues, self._turn_said))
        call_say = self._call_reader()           # fixed for the turn: it began on the call, or it did not
        if call_say is not None:
            note += "\n\n" + (CALL_NOTE_LITE if lite else CALL_NOTE)       # eve lite's calls are its web app's
        # A turn from the Eve Link app: the app renders OpenUI Lang, so the brain is told how (link_chat.py).
        app_block, after_tool = "", ""
        grade = _APP_GRADE.get() if _FROM_APP.get() is not None else "auto"   # the speed dial's (GRADES)
        if _FROM_APP.get() is not None:
            from ..link.link_chat import app_after_tool as _app_after_tool
            from ..link.link_chat import app_block as _app_block

            app_block = _app_block()
            # After a tool's result the turn reads one more line on the reply's form (link_chat.APP_AFTER_TOOL: with
            # the rule only in the instructions, earlier plain replies decided it). Never on a call (the reply is read
            # aloud), on a rundown (its form is its own), without the reference (no block was asked for), or in eve
            # lite (measured on full eve's chat model only; lite's requests stay as they were).
            if app_block and call_say is None and not daily and not lite:
                after_tool = _app_after_tool()
        # An "auto" app turn is graded by Jev beside the toolset router and the prompt's building (a thread each,
        # awaited once both are under way), so it usually adds no wall time. When the toolset router is off or
        # keywords-only, the turn can wait up to 0.8 s for the grade. Telegram turns are never graded.
        grading: Optional[asyncio.Future[grade_router.Grade]] = None
        if grade == "auto" and _FROM_APP.get() is not None and not daily and self._grader is not None:
            grading = asyncio.ensure_future(asyncio.to_thread(
                grade_router.grade_turn, self._turn_said, self._previous_said(), self._grader, None,
                grade_router.TIMEOUT_S))
        # Whether the request is for one of the owner's devices (app_router.py): its own Jev call, a third thread
        # beside the toolset router's and the prompt's building, so it usually adds no wall time (with the toolset
        # router off or on keywords, the turn can wait up to 0.8 s for it). Never on a rundown, never in eve lite.
        claiming: Optional[asyncio.Future[app_router.AppRoute]] = None
        device_tools: frozenset[str] = frozenset()
        self._app_claim, self._app_refused = app_router.NO_CLAIM, 0
        if self._app_route is not None and not daily and not lite and self._turn_said.strip():
            device_tools = self._device_tools()
            if device_tools:
                claiming = asyncio.ensure_future(asyncio.to_thread(
                    app_router.route_turn, self._turn_said, self._previous_said(), self._app_route, device_tools,
                    None, app_router.TIMEOUT_S))
                # its exception is always retrieved, also when this turn fails before it is awaited
                claiming.add_done_callback(lambda f: f.cancelled() or f.exception())
        # The direct apps this turn starts with: the ones its words name, or the rundown's (apps_mcp.APP_WORDS).
        up = set(self._direct.apps) if self._direct is not None and getattr(self._direct, "started", False) else set()
        self._lent = set()
        self._daily = daily                     # a rundown offers only its read tools, so only their blocks ride
        self._routed = not daily and self._toolset_mode != "off"
        if not self._routed:
            self._direct_open = ((set(rundown.DIRECT_APPS) & up) if daily
                                 else self._direct.guess(self._turn_said) if up else set())
            parts, allowed, app_tools = await self._turn_parts(tail)
        else:
            # The toolset router (2026-10-05): keywords ∪ Jev pick every toolset the turn starts with, direct apps
            # and Share and the workspace alike. Jev's 150-300 ms runs beside the prompt's building (the
            # memory reads), so it is hidden; then the tools are rebuilt so round 1 already has what it needs, and
            # no open_app round (nor the cache it busts) is spent on it.
            self._direct_open = set()
            said, previous = self._turn_said, self._previous_said()
            if self._toolset_route is None:
                # keywords only (no Jev route): a few regexes, run here; a thread hop would buy nothing
                route = toolset_router.route_turn(said, previous, None)
                parts, allowed, app_tools = await self._turn_parts(tail)
            else:
                route, (parts, allowed, app_tools) = await asyncio.gather(
                    asyncio.to_thread(toolset_router.route_turn, said, previous, self._toolset_route,
                                      toolset_router.TIMEOUT_S),
                    self._turn_parts(tail))
            self._direct_open = route.toolsets & up
            self._lent = route.toolsets & set(self._lendable())
            # A turn that reads the owner's calendar or mail reads every connected account of it (owner,
            # 2026-10-20: "it should have context of all connected data stores"). The work accounts live in
            # Composio, so the workspace opens with the direct app; before, a flight on the work calendar was
            # reported missing until the owner said "work calendar".
            if self._other_accounts_for(route.toolsets) and toolset_router.WORKSPACE in self._lendable():
                self._lent.add(toolset_router.WORKSPACE)
            log.info("telegram: toolsets: %s", route.log_line())     # names and ms, never the message
            app_tools = self._refresh_lent(parts, allowed)
        if grading is not None:
            g = await grading
            log.info("telegram: grade: %s", g.log_line())            # numbers only, never the message
            if g.grade == grade_router.THINK:
                grade = "think"                 # as the explicit think grade; instant keeps auto, today's turn
        # A claim rides the turn's developer note (one line, after the history: the tool list and the instruction
        # blocks stay byte for byte, so the cached prefix holds) and arms the start_task guard below. No claim, an
        # error or a timeout: ``claim_reason`` is "" and nothing of this turn's request changes.
        # ``claim_reason`` is the guard (the refusal's text while it stands, "" once it is spent or dropped);
        # ``claim_tools`` are the claimed device's own tools while the claim stands; ``base_note`` is the note
        # without the claim's line, put back when the claim is dropped.
        if cueing is not None:
            try:
                cues = await asyncio.wait_for(cueing, memory_cues.WAIT_SECS)
            except Exception as e:  # noqa: BLE001 — a timeout or an error is no cues: the turn as it was
                log.info("telegram: memory cues: none (%s)", type(e).__name__)
                cues = ""
            if cues:
                note += "\n\n" + cues
        claim, claim_reason, claim_tools, base_note = app_router.NO_CLAIM, "", (), note
        if claiming is not None:
            try:
                # route_turn bounds Jev itself; this bounds the thread's own start (a full executor) as well
                claim = await asyncio.wait_for(claiming, app_router.TIMEOUT_S + 0.2)
            except Exception as e:  # noqa: BLE001 — an error or a timeout is no claim: the turn as it was
                log.info("telegram: app router: no answer (%s)", type(e).__name__)
                claim = app_router.NO_CLAIM
            log.info("telegram: app router: %s", claim.log_line())      # names and numbers, never the message
            line = app_router.note_line(claim, device_tools)
            claim_reason = app_router.refusal(claim, device_tools) if line else ""
            if claim_reason:
                self._app_claim = claim
                claim_tools = app_router.owned(claim, device_tools)
                note += "\n\n" + line
        text = ""
        said_on_call = False
        for round_no in range(1, MAX_TOOL_ROUNDS + 1):
            if self._steering is not None:
                folded = self._steer_into(items, round_no)
                if folded is not items and claim_tools:
                    # the owner typed more into this turn (EVE_CHAT_STEER): the claim was read from the first
                    # message alone, so it no longer stands for what the turn now asks. The guard goes, the note
                    # is the one before the claim's line (which would sit right before the new words), and the
                    # turn reports no claim.
                    claim_reason, claim_tools, note = "", (), base_note
                    self._app_claim = app_router.NO_CLAIM
                items = folded
            payload = with_after_tool(request(self.config, items, context=note, app_block=app_block, **parts),
                                      after_tool)
            if round_no == 1:
                usage["instr"] = len(payload["instructions"])
                if not self._taint:
                    # outside words already in this prompt (a read's line in today's block, a tainted turn's reply
                    # in the history) taint the turn from its start: they cross turns as eve's own (tool_gate.py)
                    self._taint = tool_gate.carried(payload.get("instructions"), payload.get("input"))
            if daily:
                payload["tools"] = self._rundown_tools(app_tools)
            payload = graded(payload, self.config, grade)
            started = time.perf_counter()
            if call_say is not None and self._stream_create is not None:
                # on a call: each sentence is read out as soon as the model has written it
                # each sentence through _to_call, so a call that ends mid-turn (or another that takes the listener)
                # is not read the rest of it
                reader = SentenceStream(lambda sentence: self._to_call(chat_id, sentence, None))
                response = await self._stream_create(payload, reader.feed)
                reader.flush()
                self._streamed = reader.text or None
            else:
                response = await self._create(payload)
            self._ledger_model(payload, response, usage, started)
            calls, text, carry = parse_response(response, allowed, keep_unknown=True)
            if grade == "instant":
                for c in calls:                     # not offered on instant: refused like any name not offered
                    if c["name"] == "think_hard":
                        c["unknown"] = True
            if lite:
                for c in calls:                     # eve lite never offers it: refused the same way, before the
                    if not _lite_has(c["name"]):    # taint gate could ask the owner about it (_tool refuses too)
                        c["unknown"] = True
            if not calls:
                return text, round_no
            log.info("telegram: round %d: %s", round_no, call_names(calls))
            # the one start_task call the claim's guard is about to refuse (the round's first; a second goes through)
            nudged = next((c for c in calls if c["name"] == app_router.START_TASK), None) if claim_reason else None
            if (call_say is not None and not text.strip() and not said_on_call
                    and any(c["name"] in {"start_task", "opentable_search"} for c in calls
                            # a start_task the guard is about to refuse starts nothing: no "On it."
                            if c is not nudged)):
                # a long job gets a short "On it."; a lookup says nothing until it has the answer (owner,
                # 2026-10-04, of "One sec, checking.": "i dont need one sec checking", "its annoying")
                said_on_call = True
                self._to_call(chat_id, CALL_ON_IT, None)
            elif text.strip():
                said_on_call = True
            items = items + carry
            results = []
            opened_before = (set(self._direct_open), set(self._lent))
            for call in calls:
                if call.get("unknown"):
                    # A name this turn never offered: refused as the call's result, naming the tools it has, so
                    # the next round repairs it (review, 2026-10-05). Before, it raised and the turn was lost. The
                    # reason never repeats the wrong name (owner's rule): it gives the set that is right.
                    log.info("telegram: refused a call to a tool this turn does not offer")
                    result = {"ok": False, "reason": "that name is not a tool here; the tools this turn has: "
                                                     + ", ".join(offered_names(payload["tools"]))}
                elif (daily and not rundown.allows(call["name"], call["args"], self._direct)
                      and not (call["name"] == RECENT_MESSAGES_TOOL["name"] and self._chat_log is not None)):
                    result = {"ok": False, "reason": "rundown only reads email, calendar, Slack and the supplied Obsidian todos"}
                elif call["name"] == "start_task" and self._mail_task(call["args"]):
                    log.info("telegram: start_task refused: email goes through Gmail's tool")
                    result = {"ok": False, "reason": MAIL_SEND_REASON}
                elif call["name"] == app_router.START_TASK and claim_reason:
                    # The request is for one of the owner's devices (app_router.py): the Mac agent is not started
                    # for it, ONCE. The guard is a nudge, not a wall: the reason sends the next round to the
                    # device's own tools or to one line for the owner, and a second start_task call in this turn
                    # goes through (the model has read the claim twice and still means the Mac).
                    self._app_refused += 1
                    log.info("telegram: start_task refused: the request is for a device (%s)", claim.app)
                    result, claim_reason = {"ok": False, "reason": claim_reason}, ""
                else:
                    if tool_gate.needs_confirmation(call["name"], call["args"], self._taint):
                        # Only consequential native calls ask; delegated tools own their final action's approval.
                        result = await self._gated_tool(call["name"], call["args"], chat_id)
                    else:
                        result = await self._tool(call["name"], call["args"], chat_id)
                    if claim_tools and tool_gate.was_withdrawn(result):
                        # the owner withdrew a gated question with new words (EVE_GATE_WITHDRAW): as a steered
                        # message, they are words the claim never read. Guard, note line and claim all go.
                        claim_reason, claim_tools, note = "", (), base_note
                        self._app_claim = app_router.NO_CLAIM
                    elif call["name"] in claim_tools:
                        # the claimed device's own tool has run: the device's part is under way, so what is
                        # left of the request may be the Mac's ("turn off the lights and open the spreadsheet")
                        claim_reason = ""
                results.append(result)
                if call["name"] in TRANSCRIBED_TOOLS and result.get("ok", True) is not False:
                    self._record("eve", "tool", _tool_line(result), call["name"])
                items.append({"type": "function_call_output", "call_id": call["call_id"],
                              "output": json.dumps(result)})
            if not self._taint:
                # a result with words from outside eve taints the rest of the turn: this round's calls were
                # written before it existed, the next round's are written after reading it (tool_gate.py)
                self._taint = next((tool_gate.source(c["name"]) for c in calls
                                    if not c.get("unknown") and tool_gate.taints(c["name"], c["args"])), "")
            if (self._direct_open, self._lent) != opened_before:
                # open_app (or a call to a closed toolset's tool) opened a toolset: its tools are offered from the
                # next round of this turn
                app_tools = self._refresh_lent(parts, allowed)
            if all(c["name"] in {"start_task", "opentable_search"} for c in calls) and all(r.get("ok") for r in results):
                # A started task needs no second model call to say so (measured live 2026-09-21: the
                # round that only produced "On it!" cost 1.9 s). The result is texted when it exists.
                # Its progress message already says "On it" (_start_task), so only the model's own words,
                # if it wrote any, go as a reply as well.
                return text, round_no
            if all(c["name"] == "take_on" for c in calls) and all(r.get("ok") and r.get("end_turn") for r in results):
                # take_on ends the turn as start_task does: the backbrief, composed by code, went out from the
                # tool (_chief_tool) with its buttons; one Telegram refused goes as the reply instead.
                unsent = [str(r.get("backbrief") or "") for r in results if not r.get("sent")]
                return "\n".join(x for x in (text, *unsent) if x), round_no
            if (all(c["name"] in menu_tools.HANDS_OFF for c in calls)
                    and all(menu_tools.ended(r) for r in results)):
                # a / menu command's handler sent its own message (its button, picker or line), as the typed
                # command does: no second model call to say it again (menu_tools.py)
                return text, round_no
            receipts = [self._receipt_of(c, r) for c, r in zip(calls, results, strict=True)]
            if all(receipts) and all(r.get("ok") for r in results):
                # Kept in the vault or starred: a ✍ or 🏆 on the owner's message is the receipt (owner,
                # 2026-09-23), with no second model call to write "Saved." (the same saving as start_task).
                # The model's own words, if it wrote any, still go; when the reaction fails, the line it
                # stood for goes in their place.
                line = "\n".join(receipt_line(c["name"], r) for c, r in zip(calls, results, strict=True))
                emoji = STAR_REACTION if STAR_REACTION in receipts else VAULT_REACTION
                reacted = await self._receipt(chat_id, self._turn_request, emoji)
                if reacted and not text:
                    # The history still says what was kept. The transcript has it already, as the tool's
                    # own line, so this one is the history's only.
                    self._history_only("eve", f"({line})")
                if not reacted:
                    return text or line, round_no
                # One reaction per message: in a round that starred a fact and kept a note, the 🏆 wins, and
                # where the note went (inbox, todo list, journal) is said in words, not lost (review, 2026-09-23).
                others = [receipt_line(c["name"], r) for c, r, e in zip(calls, results, receipts, strict=True)
                          if e != emoji]
                return "\n".join(x for x in (text, *others) if x), round_no
        # Every round used and the work not finished: one more call, with tools off, says what was found.
        if self._steering is not None:
            self._steering.open = False                 # a message now gets its own turn, with every round
        log.info("telegram: turn used all %d rounds; asking for what was found so far", MAX_TOOL_ROUNDS)
        payload = request(self.config, items, context=note + "\n\n" + OUT_OF_ROUNDS_NOTE, app_block=app_block,
                          **parts)
        if daily:
            payload["tools"] = self._rundown_tools(app_tools)
        payload = graded(payload, self.config, grade)
        payload["tool_choice"] = "none"
        try:
            started = time.perf_counter()
            response = await self._create(payload)
        except Exception as e:  # noqa: BLE001 — the summary is a courtesy; the turn's own failure line still goes
            log.warning("telegram: the out-of-rounds summary failed (%s)", type(e).__name__)
            return text or TANGLED_LINE, MAX_TOOL_ROUNDS
        self._ledger_model(payload, response, usage, started)
        # a call made despite tool_choice "none" is not run, and never fails the turn (Lean RoutedTurn P1)
        _calls, summary, _carry = parse_response(response, allowed, keep_unknown=True)
        return summary or text or TANGLED_LINE, MAX_TOOL_ROUNDS + 1

    def _previous_said(self) -> str:
        """The owner's message before this turn's (a follow-up's context for the router). _answer_turn notes the
        running turn's own line before _think, so that line is passed over; "" with none."""
        said = [text for who, text in self._current_turns() if who == "user"]
        now = self._turn_said
        if said and (said[-1] == now or said[-1].startswith(now + " [")):
            said = said[:-1]
        return said[-1] if said else ""

    async def _warm(self) -> None:
        """A call opened: send the chat's own prompt once with nothing to answer, so the owner's first question
        finds it cached (measured 2026-09-25: a call's first turn read 12k tokens with none cached). The reply is
        thrown away, and nothing is recorded but its spend."""
        try:
            tail = self._shown(self._turn_kinds[-HISTORY_TURNS:])
            history = self._history()             # first: it sets the log window the today block counts against
            parts, _, _ = await self._turn_parts(tail, warm=True)
            call_note = CALL_NOTE_LITE if _lite() else CALL_NOTE
            payload = request(self.config, history + [message_item("user", "(the call connected)")],
                              context=turn_context(self._brief()) + "\n\n" + call_note, **parts)
            payload["max_output_tokens"] = 16
            payload["reasoning"] = {"effort": "low"}
            response = await self._create(payload)
            spend.record_response(spend.CALLS, response, model=str(payload.get("model") or ""))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — a cold first answer, nothing worse
            log.info("telegram: the call's cache warm-up failed (%s)", type(e).__name__)


def make_inlet(config: TelegramConfig, **lent: Any) -> Optional[TelegramInlet]:
    """The real inlet, or None (with one log line) when it cannot run."""
    if not config.enabled:
        return None
    from ..models import openrouter

    if not openrouter.available():
        log.warning("telegram: OPENROUTER_API_KEY not set — the text door stays shut")
        return None
    try:
        from ..computer.computer_agent import make_response_creator, make_stream_creator

        if config.app_only:
            from ..core import notify

            api: BotApi = MutedBotApi(config.token, notifier=notify.make_notifier())
        else:
            api = BotApi(config.token)
        return TelegramInlet(config, api, make_response_creator(),
                             stream_create=make_stream_creator(), **lent)
    except ImportError as e:
        log.warning("telegram: not importable (%s) — the text door stays shut", e)
        return None
