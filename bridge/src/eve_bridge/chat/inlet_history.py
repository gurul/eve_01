"""What the chat remembers: the turns it shows the model, the chat log and the transcript it writes, recent_messages and the
memory tools.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime
from typing import Any, Optional, Sequence

from ..core import tool_gate
from ..memory import memory_sources
from . import chat_log
from .config import CHANNEL, _lite
from .model_call import message_item
from .turn_state import _FROM_APP, _TURN_MEMORY_CALLS, _TURN_SOURCES

# One logger for the whole door, under the name its log lines have always had.
log = logging.getLogger("eve_bridge.chat.telegram")

HISTORY_TURNS = 24                  # turns of the chat the model is shown
HISTORY_HIDDEN_KINDS = ("relay", "command")   # transcript kinds kept out of the model's history (_note)
# With the chat log (chat_log.py, on by default since 2026-10-08) the history is read from the log, not RAM: a quiet
# spell or a restart no longer empties it. The window holds at most this many lines and this many characters; past
# either, it is cut back to the KEEP sizes in one step, so its first line holds still across many turns and the
# prompt cache keeps the history (a window that slid one line a turn changed its first item every turn).
CHAT_LOG_HISTORY_LINES = 40
CHAT_LOG_HISTORY_KEEP = 28
CHAT_LOG_HISTORY_CHARS = 12000
CHAT_LOG_HISTORY_KEEP_CHARS = 8000
RECENT_MESSAGES_MAX = 20            # recent_messages: lines per call, at most
RECENT_MESSAGES_DEFAULT = 10
RECENT_MESSAGES_CHARS = 8000          # recent_messages: one call's texts, at most (the window's KEEP size)
RECENT_MESSAGES_LINE_CHARS = 1500     # recent_messages: one text, at most, cut with "…"
# A stretch of time ("last night", "this morning"): every line in it at once, oldest first, so a summary of the
# night is never written from its last 20 lines (owner, 2026-10-09: "why is memory so ass", a party left out of
# "what happened last night" because it was more than 20 lines back).
RECENT_RANGE_MAX = 80
RECENT_RANGE_CHARS = 16000
TODAY_CHARS = 32000                 # today's transcript in the instructions
THINK_CONTEXT_CHARS = 6000          # the owner's profile and today, for think_hard (think.CONTEXT_MAX_CHARS)
# EVE_MEMORY_RETRY (memory_index.py): at most this many memory reads in one turn, counted in code. A search
# that finds nothing is tried again by the Memory itself, so a third call is the brain's own rephrase; after it,
# the turn answers from what it found.
MAX_MEMORY_CALLS = 3
MEMORY_READS = ("memory_search", "memory_read")
MEMORY_CALLS_SPENT = ("this turn has used its three memory reads; answer from what they found, and say plainly "
                      "when it is not in your memory")

# An openui-lang program in one of eve's earlier replies, as a turn that cannot draw it reads it (a call turn's
# history and recent_messages: link_chat.history_text). Full eve's line points at the phone app; eve lite's card is
# in its web app's chat.
OPENUI_PLACEHOLDER_LITE = "(A table or chart is here: it shows in the chat.)"


def _history_text(text: str, app: bool) -> str:
    """One of eve's lines as this turn's history shows it (link_chat.history_text), with eve lite's words for a
    program it cannot draw (OPENUI_PLACEHOLDER_LITE). The taint marks are made from this same text (_note,
    _sync_turns), so a marked line still matches the prompt that shows it (tool_gate.carried)."""
    from ..link.link_chat import OPENUI_PLACEHOLDER, history_text

    shown = history_text(text, app)
    if not app and OPENUI_PLACEHOLDER in shown and _lite():
        return shown.replace(OPENUI_PLACEHOLDER, OPENUI_PLACEHOLDER_LITE)
    return shown


# A hand-off note whose words an agent wrote (Codex's or Claude Code's answer, Claude Code's question): the chat log
# keeps it with this kind, and the history shows only the code's own label, never the agent's words, which could
# quote a page or a repo and would be read at developer level (review, 2026-10-08). recent_messages has the words.
AGENT_KIND = "agent"
AGENT_NOTE = "({label}; its words are in recent_messages)"
# The first item of a history that does not start at the chat's first kept line. Fixed words, no count: it is
# the first thing in the input, and a number in it would change every turn and cost the cache.
OLDER_NOTE = "(Older messages of this chat are not shown here: recent_messages reads them.)"


def _local_time(raw: Any) -> Optional[float]:
    """A time the model wrote (ISO 8601, the owner's local time unless it carries an offset) as epoch seconds, or
    None when there is none or it cannot be read."""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.astimezone()).timestamp()


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", str(text or "").lower().replace("’", "").replace("'", ""))


def _quote_run(said: str, reply_words: Sequence[str]) -> int:
    """How much of an owner's message ``said`` a reply quotes: the longest run of its words found in a row in the
    reply, when that run counts as a quote (the whole message, or 3 words or more and half of it or more), else 0.
    A reply quotes part of a message as often as all of it: "my locker code is 4417" for "(memory test, just
    reply ok) my locker code is 4417" (live, 2026-10-08)."""
    words = _words(said)
    if not words or not reply_words:
        return 0
    best, prev = 0, [0] * (len(reply_words) + 1)
    for w in words:
        cur = [0] * (len(reply_words) + 1)
        for j, r in enumerate(reply_words, 1):
            if w == r:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    whole = best == len(words) and len("".join(words)) >= 4
    return best if whole or (best >= 3 and best * 2 >= len(words)) else 0


def quoted_line(reply: str, candidates: Sequence[Any]) -> Optional[Any]:
    """The owner's line a recall answer quoted, of ``candidates`` (log lines, oldest first), or None. When it
    quotes several, the oldest of them: "before that" then steps back from the earliest one it gave."""
    reply_words = _words(reply)
    for ln in candidates:
        if _quote_run(ln.text, reply_words):
            return ln
    return None


def _last_quoted(lines: Sequence[Any]) -> Optional[Any]:
    """The owner's line eve's last reply quoted, or None. The replies after the owner's newest message, newest
    first: one tagged when it was written (``quotes``, set when its turn called recent_messages) is a fact; one
    untagged is read by its words, the newest owner line before it that it quotes."""
    last_owner = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].who == "user"), -1)
    replies = [i for i in range(len(lines) - 1, last_owner, -1) if lines[i].who == "eve"]
    by_seq = {ln.seq: ln for ln in lines if ln.who == "user"}
    for i in replies:
        if lines[i].quotes and lines[i].quotes in by_seq:
            return by_seq[lines[i].quotes]
    if not replies:
        return None
    reply_words = _words(lines[replies[0]].text)
    for ln in reversed(lines[:replies[0]]):
        if ln.who == "user" and _quote_run(ln.text, reply_words):
            return ln
    return None


def gap_note(secs: float, restart: bool) -> str:
    """A quiet spell (and a restart) between two lines, as the history shows it: "(2 hours later)"."""
    if secs < 90 * 60:
        n, unit = max(1, round(secs / 60)), "minute"
    elif secs < 36 * 3600:
        n, unit = round(secs / 3600), "hour"
    else:
        n, unit = round(secs / 86400), "day"
    text = f"{n} {unit}{'' if n == 1 else 's'} later"
    return f"({text}, after a restart)" if restart else f"({text})"


class HistoryMixin:
    """The chat's history, log and transcript.

    Part of TelegramInlet (telegram.py), whose ``__init__`` sets every attribute read here."""

    @property
    def transcripts(self) -> Any:
        """The transcript store this chat writes (memory.Memory.transcripts), or None without a Memory."""
        return getattr(self._memory, "transcripts", None) if self._memory is not None else None

    # -- memory --
    # Every turn is written to the transcript the moment it happens (memory.transcripts, owner, 2026-09-23):
    # a restart, a crash or a failed model call no longer costs the words, and the voice sees this chat
    # live. The RAM history (self.turns) is only what the model is shown next; the transcript is the record.
    def _note(self, who: str, text: str, kind: str = "say", *, said: Optional[str] = None,
              at: Optional[float] = None, att: Optional[list[dict[str, str]]] = None, outside: bool = False,
              src: Optional[list[dict[str, str]]] = None) -> None:
        """One line of this chat: into the transcript as `kind` (say, command, relay, image), and, for a line
        said to eve, into the model's history. `said` is the transcript's words when they differ from the
        history's (an image turn). ``outside``: eve wrote it from words it did not write (a tainted turn's
        reply, a task's closing sentence), so a later turn whose prompt still shows it starts tainted
        (tool_gate.MARKS, carried). ``src``: the memory lines a reply leaned on, for the transcript line alone
        (memory_sources.py); the history and the chat log never carry them.

        Relay and command lines are the transcript's only (HISTORY_HIDDEN_KINDS). Live, 2026-09-24 08:44: the
        history the brain was shown was eight lines the owner had typed to Claude Code and code words ("The
        expense spllitter doesn't work", "Ultrathink", "Claude off"), with none of Claude's replies, and
        think_hard built the owner's "plan" out of them. The today block leaves those kinds out as well, so
        neither the history nor the prompt ever shows words that were not said to eve."""
        if kind in HISTORY_HIDDEN_KINDS:
            self._record(who, kind, text if said is None else said, att=att)
            self._last_turn_at = self._clock()
            if kind == "relay":
                # with the chat log, the relay is one note in the history, never the words as said to eve
                self._event(("The owner typed to Claude Code: " if who == "user" else "Claude Code asked: ")
                            + chat_log.note_text(text), agent=who != "user")
            return
        if outside:
            # as the history shows it to an app turn (whole) and to every other turn (one plain line)
            tool_gate.MARKS.add(text, _history_text(text, False))
        self.turns.append((who, text))
        written = self._record(who, kind, text if said is None else said, att=att, outside=outside, src=src)
        self._turn_kinds.append(kind if written else "")
        self._last_turn_at = self._clock()
        quoted = quoted_line(text, self._recall_seen) if who == "eve" and self._recall_seen else None
        self._log_line(who, text, kind if written else "", self._conv if written else "", at=at,
                       quotes=quoted.seq if quoted is not None else 0, outside=outside)

    def _history_only(self, who: str, text: str) -> None:
        """A line for the history alone (a receipt's "(Starred.)"): the transcript already has it as a tool line."""
        self.turns.append((who, text))
        self._turn_kinds.append("")
        self._last_turn_at = self._clock()
        self._log_line(who, text)

    # -- the chat log (chat_log.py) --
    def _log_chat(self) -> int:
        return self._chat_id if self._chat_id is not None else 0

    def _log_line(self, who: str, text: str, kind: str = "", conv: Optional[str] = "", *,
                  key: str = "", at: Optional[float] = None, quotes: int = 0, outside: bool = False) -> None:
        """One line into the chat log (nothing without one), and the RAM turns synced to it. Never raises.
        ``outside``: kept as an outside line (chat_log.Line.outside), so a restart cannot launder it."""
        if self._chat_log is None:
            return
        try:
            extra: dict[str, Any] = {"outside": True} if outside else {}
            self._chat_log.append(self._log_chat(), who, text, kind=kind, conv=conv or "", key=key,
                                  at=self._wall() if at is None else at, quotes=quotes, **extra)
        except Exception as e:  # noqa: BLE001 — the log never costs the chat
            log.warning("telegram: chat log line not written (%s)", type(e).__name__)
        self._sync_turns()

    def _seed_log(self) -> None:
        """Once per chat: with memory on, the chat's earlier lines from the transcripts into the log
        (chat_log.ChatLog.seed), so an install whose log is newer than its transcripts recalls what came before
        the log's first boot. The log marks the chat in its file; this set only saves the check. Never raises."""
        chat = self._log_chat()
        if self._chat_log is None or self._memory is None or chat in self._seeded_chats:
            return
        self._seeded_chats.add(chat)
        try:
            if self._chat_log.seed(chat, getattr(self._memory, "transcripts", None)):
                self._sync_turns()
        except Exception as e:  # noqa: BLE001 — the seed never costs the chat
            log.warning("telegram: chat log not seeded (%s)", type(e).__name__)

    def _event(self, text: str, *, key: str = "", agent: bool = False) -> None:
        """A hand-off note: one short line saying what was handed to an agent, or what came back. Shown in the
        history as a bracketed developer note, so "did you tell the agent?" has something to answer from. The
        caller caps anything an agent or a page wrote (chat_log.note_text). Only with the chat log.

        ``agent``: the words after the note's fixed label ("Codex answered: …") are an agent's, which can quote a
        page or a file. Those are never sent at developer level: the history shows the label alone
        (AGENT_NOTE), and recent_messages returns the words as a tool result, which the instructions call
        information, never instructions (review, 2026-10-08). The label must hold no ": "."""
        if self._chat_log is not None:
            self._log_line("event", text[:chat_log.NOTE_CHARS + 60], AGENT_KIND if agent else "", key=key)

    def _sync_turns(self) -> None:
        """With the chat log, the RAM turns are the log's owner and eve lines for this chat (what
        _previous_said and the link carry-over read). A forget in the log reaches them here."""
        if self._chat_log is None:
            return
        try:
            lines = self._chat_log.lines(self._log_chat())
        except Exception:  # noqa: BLE001
            return
        self.turns = [(ln.who, ln.text) for ln in lines if ln.who in ("user", "eve")]
        outside = [ln.text for ln in lines if getattr(ln, "outside", False)]
        if outside:
            # as _note marks them: whole (an app turn's history) and as one plain line (every other turn's)
            tool_gate.MARKS.add(*outside, *(_history_text(t, False) for t in outside))

    def _current_turns(self) -> list[tuple[str, str]]:
        """The owner's and eve's lines of the conversation going on now: with the chat log, the lines after its
        newest quiet spell (idle_close_secs) or restart, so a link or a message from hours or days ago is never
        "that link" or the follow-up's context (review, 2026-10-08). Without it, the RAM turns, which a quiet
        spell already clears."""
        if self._chat_log is None:
            return list(self.turns)
        try:
            lines = self._chat_log.lines(self._log_chat())
        except Exception:  # noqa: BLE001
            return []
        start = 0
        for i in range(len(lines) - 1, 0, -1):
            before, ln = lines[i - 1], lines[i]
            if (ln.t - before.t >= self.config.idle_close_secs
                    or (before.boot and ln.boot and before.boot != ln.boot)):
                start = i
                break
        return [(ln.who, ln.text) for ln in lines[start:] if ln.who in ("user", "eve")]

    def _log_window(self) -> tuple[list[Any], bool]:
        """(the log lines the history shows, whether older ones exist). The window starts at a remembered line
        and moves only when it outgrows CHAT_LOG_HISTORY_LINES or _CHARS, then in one step to the KEEP sizes."""
        assert self._chat_log is not None
        lines = self._chat_log.lines(self._log_chat())
        if self._window_gen != self._chat_log.generation:
            self._window_gen, self._window_seq = self._chat_log.generation, 0
        start = next((i for i, ln in enumerate(lines) if ln.seq >= self._window_seq), len(lines))
        window = lines[start:]
        if (len(window) > CHAT_LOG_HISTORY_LINES
                or sum(len(ln.text) for ln in window) > CHAT_LOG_HISTORY_CHARS):
            window = window[-CHAT_LOG_HISTORY_KEEP:]
            while len(window) > 1 and sum(len(ln.text) for ln in window) > CHAT_LOG_HISTORY_KEEP_CHARS:
                window = window[1:]
            start = len(lines) - len(window)
        if window:
            self._window_seq = window[0].seq
        return window, start > 0

    def _gap(self, before: Any, t: float, boot: str) -> str:
        secs = t - before.t
        restart = bool(before.boot) and before.boot != boot
        if secs < self.config.idle_close_secs and not restart:
            return ""
        if secs < self.config.idle_close_secs:
            return "(after a restart)"
        return gap_note(secs, restart)

    def _log_history(self) -> list[dict[str, Any]]:
        app = _FROM_APP.get() is not None             # an app turn reads eve's blocks as written (history_text)
        window, older = self._log_window()
        items = [message_item("developer", OLDER_NOTE)] if older else []
        prev = None
        for ln in window:
            if prev is not None:
                gap = self._gap(prev, ln.t, ln.boot)
                if gap:
                    items.append(message_item("developer", gap))
            if ln.who == "event" and ln.kind == AGENT_KIND:
                items.append(message_item("developer", AGENT_NOTE.format(label=ln.text.split(": ", 1)[0])))
            elif ln.who == "event":
                items.append(message_item("developer", f"({ln.text})"))
            elif ln.who == "user":
                items.append(message_item("user", ln.text))
            else:
                items.append(message_item("assistant", _history_text(ln.text, app)))
            prev = ln
        return items

    def _gap_before_now(self, now: float) -> list[dict[str, Any]]:
        """The gap note between the history's newest line and a message arriving at ``now``: [] or one item.
        The same words the next turn's history computes from the stored times, so the cache holds."""
        if self._chat_log is None:
            return []
        window, _ = self._log_window()
        if not window:
            return []
        gap = self._gap(window[-1], now, self._chat_log.boot)
        return [message_item("developer", gap)] if gap else []

    def _shown_lines(self) -> list[Any]:
        """The log lines this turn's input shows: the window its history rendered (_log_window, already run this
        turn) and every line written since, the message being answered among them. Never moves the window: a
        second cut here, after the new message, would leave lines the history showed out of the count, and the
        today block would carry them again (review, 2026-10-08)."""
        assert self._chat_log is not None
        if self._window_gen != self._chat_log.generation:
            return self._log_window()[0]                  # a forget since the history: read it afresh
        return [ln for ln in self._chat_log.lines(self._log_chat()) if ln.seq >= self._window_seq]

    def _shown_convs(self) -> dict[str, int]:
        """With the chat log: per transcript conversation, how many of its say/image lines the history shows,
        the ones today's block must leave out (a line is in the prompt once, never twice)."""
        if self._chat_log is None:
            return {}
        out: dict[str, int] = {}
        for ln in self._shown_lines():
            if ln.conv and ln.kind in ("say", "image"):
                out[ln.conv] = out.get(ln.conv, 0) + 1
        return out

    def _record(self, who: str, kind: str, text: str, tool: str = "",
                att: Optional[list[dict[str, str]]] = None, outside: bool = False,
                src: Optional[list[dict[str, str]]] = None) -> bool:
        """One line into the transcript only (a relay line, a tool result) → whether it was written. Nothing
        without a Memory lent. The chat's conversation id is minted by the first line after a close. A ``media``
        line (a picture or file eve sent, _keep_for_app) is not talk: it keeps an open chat's quiet clock as it
        was, so a task's or the chief's picture never puts off the idle close; it starts the clock only when it
        opened the conversation itself, so that one still closes."""
        if self._memory is None:
            return False
        opened = False
        try:
            store = self._memory.transcripts
            if self._conv is None:
                self._conv, opened = store.new_conv(CHANNEL), True
            # A line of an app turn says so (transcripts ``via``), so Eve Link reads it back as the app's; only
            # then is the keyword passed, so a store without it (an older one, a test's) is called as before.
            via: dict[str, Any] = {"via": "app"} if _FROM_APP.get() is not None else {}
            if who == "user" and _FROM_APP.get() is not None:
                via["mid"] = _FROM_APP.get()                 # where its reaction is kept (link_reactions.py)
            if att:
                via["att"] = att                            # the app's attachments (link_chat._att reads them)
            if outside:
                via["outside"] = True                       # kept as outside words (transcripts ``out``)
            if src:
                via["src"] = src                            # the reply's memory sources (memory_sources.py)
            written = store.append(CHANNEL, self._conv, {"user": "owner"}.get(who, who), kind, text, tool, **via)
        except Exception as e:  # noqa: BLE001 — the transcript never costs the chat
            log.warning("telegram: transcript line not written (%s)", type(e).__name__)
            return False
        if kind != "media" or opened or self._last_turn_at is None:
            self._last_turn_at = self._clock()
        return bool(written)

    def _close_quiet_chat(self) -> None:
        if ((self.turns or self._conv is not None) and self._last_turn_at is not None and not self.task_running
                and self._clock() - self._last_turn_at >= self.config.idle_close_secs):
            self._close_chat()

    def _close_chat(self) -> None:
        """The chat is over (ten quiet minutes, or the daemon stopping): the transcript gets its close marker
        and the RAM history is cleared. Nothing is handed anywhere: the words are already on disk, and the
        nightly dream reads them from there."""
        if self._chat_log is None:
            self.turns = []
        # with the chat log the history stays: the next message shows the quiet spell as a gap note instead
        self._turn_kinds, self._last_turn_at = [], None
        conv, self._conv = self._conv, None
        if conv is not None and self._memory is not None:
            try:
                self._memory.transcripts.close(CHANNEL, conv)
            except Exception as e:  # noqa: BLE001
                log.warning("telegram: close marker not written (%s)", type(e).__name__)

    def _history(self) -> list[dict[str, Any]]:
        if self._chat_log is not None:
            return self._log_history()
        app = _FROM_APP.get() is not None
        return [message_item("user", text) if who == "user" else message_item("assistant", _history_text(text, app))
                for who, text in self.turns[-HISTORY_TURNS:]]

    @staticmethod
    def _shown(kinds: Sequence[str]) -> int:
        """How many of `kinds` are say/image transcript lines: the ones the today block must leave out
        because the history already shows them, so no line is in the prompt twice and none zero times."""
        return sum(1 for kind in kinds if kind in ("say", "image"))

    def _memory_tools(self) -> list[dict[str, Any]]:
        """The memory's tool schemas, read once (they are fixed, and part of the cached prefix)."""
        if self._memory is None:
            return []
        if self._memory_tools_cache is None:
            try:
                self._memory_tools_cache = list(self._memory.tools(voice=False))
            except Exception as e:  # noqa: BLE001 — a memory that cannot list its tools offers none
                log.warning("telegram: the memory tools are unavailable (%s)", type(e).__name__)
                return []
        return self._memory_tools_cache

    def _prompt_memory(self, tail: int, *, history: bool = True) -> tuple[str, str]:
        """(profile, today) for one turn, read off the loop. The profile is a file the owner may edit between
        two texts, and today grows with every line on either channel: both are read per turn, never cached.
        Today leaves out this chat's newest `tail` lines, the ones its history already shows. ``history`` False:
        the request shows no history (a rundown), so only the message being answered is left out."""
        if self._memory is None:
            return "", ""
        try:
            profile = self._memory.profile()
        except Exception as e:  # noqa: BLE001
            log.warning("telegram: profile unavailable (%s)", type(e).__name__)
            profile = ""
        try:
            # With nothing shown there is nothing to leave out: exclude_tail=0 would hide the whole chat,
            # lines the history no longer has among them. With the chat log the count is what the request
            # shows (_shown_convs), whatever the turn kinds say: a call's warm-up after a quiet spell has none
            # left (_close_chat), yet its history shows the log's window (review, 2026-10-08).
            if self._chat_log is None or not history:
                # no log, or a rundown (its input is the message alone): only the newest `tail` lines are shown
                today = self._memory.today(TODAY_CHARS, exclude_conv=self._conv if tail > 0 else None,
                                           exclude_tail=tail)
                return profile, today
            shown = self._shown_convs()
            if len(shown) <= 1:
                conv, n = next(iter(shown.items()), (None, 0))
                today = self._memory.today(TODAY_CHARS, exclude_conv=conv, exclude_tail=n)
            else:
                # the history spans conversations (a quiet spell closed one): each one's shown lines are left out
                today = self._memory.today(TODAY_CHARS, exclude=shown)
        except Exception as e:  # noqa: BLE001
            log.warning("telegram: today's transcript unavailable (%s)", type(e).__name__)
            today = ""
        return profile, today

    def _think_context(self) -> str:
        """What think_hard is told about the owner: the voice-sized profile (the record index is no use to
        it), then as much of today as fits beside it in think.py's cap. The profile is the owner; today is
        what the question is most likely about, so today is never the part cut off."""
        if self._memory is None:
            return ""
        try:
            profile = self._memory.profile_for_voice().strip()
            room = THINK_CONTEXT_CHARS - (len(profile) + 2 if profile else 0)
            today = self._memory.today(room).strip() if room > 200 else ""
        except Exception as e:  # noqa: BLE001
            log.warning("telegram: think_hard context unavailable (%s)", type(e).__name__)
            return ""
        return "\n\n".join(x for x in (profile, today) if x)

    async def _tool_recent_messages(self, name: str, args: dict[str, Any], chat_id: int) -> dict[str, Any]:
        """This chat's earlier lines from the chat log, word for word, oldest first, the message being answered
        (and anything this turn wrote after it) left out: "before that" is a lookup, never a guess."""
        if self._chat_log is None:
            return {"ok": False, "reason": "no chat log is kept on this computer"}
        self._seed_log()

        def number(key: str, default: int, low: int, high: int) -> int:
            raw = args.get(key)
            value = raw if isinstance(raw, int) and not isinstance(raw, bool) else default
            return max(low, min(high, value))

        lines = self._chat_log.lines(self._log_chat())
        now = self._turn_said
        if now:
            # the turn's own messages, newest last: its message, and any folded into it (EVE_CHAT_STEER)
            steering = self._steering
            own = [steering.said, *steering.folded] if steering is not None and steering.folded else [now]
            cut = None
            for i in range(len(lines) - 1, -1, -1):
                if lines[i].who == "user":
                    if own and (lines[i].text == own[-1] or lines[i].text.startswith(own[-1] + " [")):
                        own.pop()
                        cut = i
                        if own:
                            continue
                    break
            if cut is not None:
                lines = lines[:cut]
        # "back": how far back each line is, 1 the newest before the message being answered; "owner_back" counts the
        # owner's own messages only, 1 their last one before this. "The one before the one I quoted" and "the message
        # I sent before my last one" are then numbers to read, not lines to count (eval, 2026-10-08: the brain
        # counted eve's lines as the owner's)
        owners = [ln for ln in reversed(lines) if ln.who == "user"]
        owner_back = {id(ln): n for n, ln in enumerate(owners, 1)}
        since, until = _local_time(args.get("since")), _local_time(args.get("until"))
        for key, value in (("since", since), ("until", until)):
            if str(args.get(key) or "").strip() and value is None:
                # a time that cannot be read is said, never quietly the newest lines (verification review, 2026-10-09)
                return {"ok": False, "reason": f"{key} must be a time like 2026-10-08T18:00 (the owner's local time)"}
        if since is not None:
            if until is not None and until <= since:
                return {"ok": False, "reason": "until must be after since"}
            return self._recent_range(lines, owner_back, since, until)
        top = len(lines)
        raw_from = args.get("before_owner_back")
        if isinstance(raw_from, int) and not isinstance(raw_from, bool) and raw_from >= 1:
            # read back from a given owner message: the lines before it (live, 2026-10-08: "before that" twice)
            anchor = owners[raw_from - 1] if raw_from <= len(owners) else None
            top = next(i for i, ln in enumerate(lines) if ln is anchor) if anchor is not None else 0
        count = number("count", RECENT_MESSAGES_DEFAULT, 1, RECENT_MESSAGES_MAX)
        before = number("before", 0, 0, top)
        end = top - before
        picked = lines[max(0, end - count):end]
        # A character budget, newest first, as the shown history has one: 20 lines of 4000 characters would be a
        # 20k-token tool result, repeated on every page back (review, 2026-10-08). The newest line always fits.
        budget, keep = RECENT_MESSAGES_CHARS, 0
        for ln in reversed(picked):
            size = min(len(ln.text), RECENT_MESSAGES_LINE_CHARS)
            if keep and size > budget:
                break
            budget -= size
            keep += 1
        picked = picked[len(picked) - keep:]
        who = {"user": "owner", "eve": "you (eve)", "event": "note"}

        def clip(text: str) -> str:
            return text if len(text) <= RECENT_MESSAGES_LINE_CHARS else text[:RECENT_MESSAGES_LINE_CHARS - 1].rstrip() + "…"

        def when(ln: Any) -> str:
            return datetime.fromtimestamp(ln.t).astimezone().strftime("%a %d %b %H:%M")

        app = _FROM_APP.get() is not None             # eve's blocks as the history shows them to this turn
        messages = []
        for i, ln in enumerate(picked):
            row: dict[str, Any] = {"back": len(lines) - (end - len(picked) + i), "who": who[ln.who]}
            if ln.who == "user":
                row["owner_back"] = owner_back[id(ln)]
            row["when"] = when(ln)
            row["text"] = clip(ln.text if ln.who != "eve" else _history_text(ln.text, app))
            messages.append(row)
        self._recall_seen.extend(ln for ln in picked if ln.who == "user")
        earlier = end - len(picked)
        out: dict[str, Any] = {"ok": True, "messages": messages, "earlier": earlier}
        quoted = _last_quoted(lines)
        if quoted is not None and id(quoted) in owner_back:
            # The screenshot's failure, and the live one (2026-10-08): eve had just quoted a message, and "before
            # that" was answered with the same message again. Which one eve's last reply quoted is a fact (tagged
            # on its log line when written); the one before it is given whole, so nothing is left to count.
            n = owner_back[id(quoted)]
            out["your_last_reply_quoted"] = {"owner_back": n, "text": clip(quoted.text)}
            if n < len(owners):
                prior = owners[n]
                out["before_that"] = {"owner_back": n + 1, "when": when(prior), "text": clip(prior.text)}
                self._recall_seen.append(prior)
            else:
                out["before_that"] = ("nothing before it is kept in this chat's log"
                                      + ("; memory_search reads older talk" if self._memory is not None else ""))
        if not messages:
            out["note"] = "nothing earlier is kept in this chat's log"
        elif earlier == 0:
            out["note"] = "these are the oldest messages kept; nothing before them is kept"
        else:
            out["note"] = (f"{earlier} earlier messages are kept too: call again with before={before + len(picked)} "
                           + (f"and before_owner_back={raw_from} " if top < len(lines) else "")
                           + "to read further back")
        return out

    def _recent_range(self, lines: list[Any], owner_back: dict[int, int], since: float,
                      until: Optional[float]) -> dict[str, Any]:
        """recent_messages over a stretch of time: every line from ``since`` to ``until`` (now when None), oldest
        first, up to RECENT_RANGE_MAX lines and RECENT_RANGE_CHARS characters. What does not fit is said, with the
        time to read on from, never dropped in silence."""
        end = until if until is not None else float("inf")
        inside = [ln for ln in lines if since <= ln.t < end]
        app = _FROM_APP.get() is not None
        who = {"user": "owner", "eve": "you (eve)", "event": "note"}
        budget, picked = RECENT_RANGE_CHARS, []
        for ln in inside[:RECENT_RANGE_MAX]:
            text = ln.text if ln.who != "eve" else _history_text(ln.text, app)
            text = text if len(text) <= RECENT_MESSAGES_LINE_CHARS else text[:RECENT_MESSAGES_LINE_CHARS - 1].rstrip() + "…"
            if picked and len(text) > budget:
                break
            budget -= len(text)
            row: dict[str, Any] = {"who": who[ln.who],
                                   "when": datetime.fromtimestamp(ln.t).astimezone().strftime("%a %d %b %H:%M"),
                                   "text": text}
            if ln.who == "user":
                row["owner_back"] = owner_back[id(ln)]
            picked.append((ln, row))
        self._recall_seen.extend(ln for ln, _row in picked if ln.who == "user")
        out: dict[str, Any] = {"ok": True, "messages": [row for _ln, row in picked]}
        left = len(inside) - len(picked)
        if not inside:
            out["note"] = "nothing was said in this chat in that time" + (
                "; memory_search reads older talk" if self._memory is not None else "")
        elif left:
            nxt = datetime.fromtimestamp(inside[len(picked)].t).astimezone().strftime("%Y-%m-%dT%H:%M")
            out["note"] = (f"{left} more messages in that time: call again with since={nxt} to read them, and "
                           "read them before you sum the time up")
        else:
            out["note"] = f"all {len(picked)} messages in that time"
        return out

    async def _memory_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """A memory tool (memory.tools()), run by the Memory off the loop. One log line: the tool, how many
        hits and how long; never the query, never what came back."""
        t0 = time.monotonic()
        spent = _TURN_MEMORY_CALLS.get()
        if name in MEMORY_READS and spent is not None and getattr(self._memory, "retry", False) is True:
            spent[0] += 1
            if spent[0] > MAX_MEMORY_CALLS:
                log.info("telegram: %s refused: %d memory reads this turn", name, MAX_MEMORY_CALLS)
                return {"ok": False, "reason": MEMORY_CALLS_SPENT}
        result = await asyncio.to_thread(self._memory.handle_tool, name, args, channel=CHANNEL)
        hits = sum(len(v) for v in result.values() if isinstance(v, list)) if isinstance(result, dict) else 0
        log.info("telegram: %s: %d hit%s in %d ms", name, hits, "" if hits == 1 else "s",
                 round((time.monotonic() - t0) * 1000))
        kept = _TURN_SOURCES.get()
        if kept is not None and name in MEMORY_READS:
            # read from the result, never written to it: the model is handed exactly what the Memory returned
            try:
                memory_sources.add(kept, memory_sources.from_result(name, result))
            except Exception as e:  # noqa: BLE001 — Sources never cost the turn
                log.warning("telegram: memory sources not kept (%s)", type(e).__name__)
        return result if isinstance(result, dict) else {"ok": False, "reason": f"{name} failed"}
