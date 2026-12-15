"""The chat brain's own tools: their definitions, which of them this Mac offers, and the menu instructions that say when
each is the one to pick.

The descriptions are prompts (AGENTS.md rule 6); tools/owner_golden.py --check holds full eve's bytes.
"""

from __future__ import annotations

import os
import re
from typing import Any, Collection, Sequence

from ..memory import second_brain
from ..services import websearch
from .config import TelegramConfig, _lite


def _lite_tools(tools: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """``tools`` less every tool eve lite does not have, in their order (profile.filter_tools)."""
    from ..core import profile

    return profile.filter_tools(list(tools))


def _lite_has(name: str) -> bool:
    """Whether eve lite has the tool ``name`` (profile.lite_tool_allowed: its own set and Composio's meta tools)."""
    from ..core import profile

    return profile.lite_tool_allowed(name)


TOOLS: list[dict[str, Any]] = [
    {
        "type": "function", "name": "start_task", "strict": True,
        "description": "Delegate UI work on the owner's Mac to Codex's existing Computer Use. Returns at once; the result is texted to the owner "
                       "when the task finishes.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["goal"],
                       "properties": {"goal": {"type": "string",
                                               "description": "What the owner asked for, in their words."}}},
    },
    {
        "type": "function", "name": "steer_task", "strict": True,
        "description": "Change what the running task is doing.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["text"],
                       "properties": {"text": {"type": "string", "description": "The new instruction."}}},
    },
    {
        "type": "function", "name": "stop_task", "strict": True,
        "description": "Stop the running task.",
        "parameters": {"type": "object", "additionalProperties": False, "required": [], "properties": {}},
    },
    {
        "type": "function", "name": "take_photo", "strict": True,
        "description": "Take a picture with the Mac's camera (the robot's, when it is connected) and send it to the "
                       "owner in this chat.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["note"],
                       "properties": {"note": {"type": "string",
                                               "description": "What the owner wanted a picture of."}}},
    },
    {
        "type": "function", "name": "screenshot", "strict": True,
        "description": "Send a picture of the Mac's screen, as it is right now, to the owner in this chat.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["caption"],
                       "properties": {"caption": {"type": "string",
                                                  "description": "One short line to send with it."}}},
    },
    {
        "type": "function", "name": "send_file", "strict": True,
        "description": "Send a file from the owner's Mac to them in this chat (up to 50 MB). Files in their home "
                       "folder only; hidden folders are off limits.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["path", "caption"],
                       "properties": {"path": {"type": "string", "description": "Absolute path, or ~/…"},
                                      "caption": {"type": "string", "description": "One short line, or empty."}}},
    },
    {
        "type": "function", "name": "list_files", "strict": True,
        "description": "List a folder on the owner's Mac, newest first, with sizes — to find the file they mean. "
                       "Home folder only; hidden folders are off limits.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["path"],
                       "properties": {"path": {"type": "string", "description": "Absolute path, or ~/… (~/Desktop, ~/Downloads, ~/Documents)"}}},
    },
    {
        "type": "function", "name": "look", "strict": True,
        "description": "Look through the robot's camera now: one sentence of what it sees, and how fresh that is.",
        "parameters": {"type": "object", "additionalProperties": False, "required": [], "properties": {}},
    },
    {
        "type": "function", "name": "look_around", "strict": True,
        "description": "Pan the robot's head across the room, looking at each stop, then face front again. Returns what "
                       "it saw in each direction. Takes several seconds.",
        "parameters": {"type": "object", "additionalProperties": False, "required": [], "properties": {}},
    },
    {
        "type": "function", "name": "find", "strict": True,
        "description": "Search for something with the robot's camera — first where it is looking, then across the "
                       "room — and turn to face it. Takes several seconds.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["target"],
                       "properties": {"target": {"type": "string", "description": "What to find, in the owner's words."}}},
    },
    {
        "type": "function", "name": "move_head", "strict": True,
        "description": "Turn the robot's head to a pose, or by an offset. Robot-centred degrees: yaw 0 faces the "
                       "desk chair, negative = its left, positive = its right, limit ±120. pitch 45 level, 5 down at "
                       "the desk, 85 up at the ceiling. Use null to keep an axis.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["yaw", "pitch", "relative", "hold_secs"],
                       "properties": {"yaw": {"type": ["number", "null"]}, "pitch": {"type": ["number", "null"]},
                                      "relative": {"type": "boolean", "description": "true: add to the current pose."},
                                      "hold_secs": {"type": ["number", "null"], "description": "1-60 s; null for the default."}}},
    },
    {
        "type": "function", "name": "go_explore", "strict": True,
        "description": "Send the robot off to explore the room on its own: it pans the room and takes notes.",
        "parameters": {"type": "object", "additionalProperties": False, "required": [], "properties": {}},
    },
    {
        "type": "function", "name": "take_notes", "strict": True,
        # Unchanged since origin/main (the chief-off byte-for-byte guard, test_telegram_chief.py): asked on a
        # Eve Link call, take_notes records the phone instead, and that is routed by code (_phone_notes), whose
        # result says "on": "your phone".
        "description": "Start or stop the robot taking notes of what is said in the room (its microphone, "
                       "transcribed into a notes file), or ask whether it is.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["action"],
                       "properties": {"action": {"type": "string", "enum": ["start", "stop", "status"]}}},
    },
    {
        "type": "function", "name": "set_sound", "strict": True,
        "description": "Mute or unmute the robot. Muted: no beeps, chirps or voice; it still moves and lights up.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["on"],
                       "properties": {"on": {"type": "boolean", "description": "false mutes, true turns sound on."}}},
    },
    {
        "type": "function", "name": "remember", "strict": True,
        "description": "The owner said to remember something for good ('remember that …'). Stars it in your permanent "
                       "memory. Only for what they explicitly asked you to remember.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["claim"],
                       "properties": {"claim": {"type": "string", "description": "The fact, in one line, as they said it."}}},
    },
    {
        "type": "function", "name": "start_coding_session", "strict": True,
        "description": "Open a new terminal on the owner's Mac running a coding agent in one of their project "
                       "folders under ~/Documents. It asks the owner in this chat for anything left empty and "
                       "texts the result itself.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["area", "folder", "harness"],
                       "properties": {
                           "area": {"type": "string", "enum": ["personal", "work", ""],
                                    "description": "Which side, when the owner said it; otherwise empty."},
                           "folder": {"type": "string",
                                      "description": "The project folder as the owner named it, 'general' for the "
                                                     "whole area, or empty to ask."},
                           "harness": {"type": "string", "enum": ["claude", "era-code", ""],
                                       "description": "Empty unless the owner explicitly asked for one by name. "
                                                      "Empty follows the area: personal runs claude, work runs "
                                                      "era-code."}}},
    },
    {
        "type": "function", "name": "think_hard", "strict": True,
        "description": "Hand a hard question to the slow, careful brain. Takes up to a minute.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["question"],
                       "properties": {"question": {"type": "string",
                                                   "description": "The whole question, self-contained."}}},
    },
]
# What parse_response accepts: derived from what is offered, so a new tool cannot be offered and then refused
# as "unexpected" (start_coding_session, 2026-09-23, was a hand-kept second list that missed it).
# The memory tools are not here: they come from the Memory lent (memory.tools()) and are allowed per turn.
TOOL_NAMES = (tuple(t["name"] for t in TOOLS) + (websearch.TOOL_NAME,))

# The robot body's own tools: its eyes and its head. The body was retired on 2026-10-03, and lending these
# told the model it was a robot ("who are you" kept answering "your little desk robot", 2026-10-04), so they
# are lent only with EVE_ROBOT=1. remember and take_notes are not the body's: they stay. Nor is take_photo
# since 2026-10-06: without the board it is the Mac's camera (daemon._mac_photo). Hidden, "take a photo from my
# Mac" went to start_task, took 70 s in Codex, and came back as a file.
ROBOT_BODY_TOOLS = frozenset({"look", "look_around", "find", "move_head", "go_explore", "set_sound"})


def robot_enabled(environ: Any = None) -> bool:
    env = os.environ if environ is None else environ
    return str(env.get("EVE_ROBOT", "")).strip().lower() in ("1", "true", "yes", "on")


def own_tools() -> list[dict[str, Any]]:
    """eve's own tools as lent this turn: TOOLS, less the robot body's unless EVE_ROBOT=1. eve lite's are the ones
    it has (profile.filter_tools): remember and think_hard."""
    tools = TOOLS if robot_enabled() else [t for t in TOOLS if t["name"] not in ROBOT_BODY_TOOLS]
    return _lite_tools(tools) if _lite() else tools


# How the brain picks a tool (2026-10-08, owner: "tool calling should be robust ok, like if i am like i want to watch
# a movie today it should know what to call, i want to make a reservation should use opentable"). Written for the
# chat model (gpt-6-luna), which picks tools from their descriptions: each line says when a tool is the one, in the
# owner's kind of words, as a positive set. A line is written only when every tool it names is offered this turn
# (owner's rule: no name in a prompt that the turn does not offer, and never a wrong name, even as a warning).
# Rides while EVE_MENU_TOOLS is on (menu_tools.enabled), outside a rundown.
INTENT_WORDS = ("Choosing a tool: call one only for something the owner wants done or found now. A question about "
                "what you can do or how something works, a request that starts with \"don't\" or \"no need to\", "
                "something that already happened, and small talk about their day are answered in words with no "
                "tool. When the right tool depends on something they did not say, ask one short question.")
# v4 (2026-10-09): chit-chat about the past or about other people is a reply, with no lookup, and a request names
# its tool at once (the tool finds what it needs itself). Each still names only tools the turn offers.
INTENT_TALK = ("When the owner is just telling you something (how their day went, what a friend or a family member "
               "did, something they already did), reply in words: that is conversation, with no lookup. "
               "{recall} {verb} for when they ask you to recall or look something up.")
# v3 (2026-10-08), from the dev failures by category: the Mac's screen and files, forgetting, this chat's earlier
# messages, the room's notes, the TV, the owner's own to-do list, tracking, official pages, stopping a task, and
# words that name no device. Each line still needs every tool it names to be offered.
INTENT_LINES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("jobs_list",), "What you are working on for the owner, their open jobs and reminders, and anything waiting "
                     "on them (\"what are you working on\", \"anything waiting on me?\") is jobs_list."),
    (("list_todos",), "The owner's own to-do list (\"my todos\", \"what do I still need to do\", \"what's left on "
                      "my plate\") is list_todos."),
    (("web_search", "firetv_control"),
     "A movie: what is playing or showtimes at a theater is web_search; watching at home is firetv_control, "
     "opening the app they name. For \"I want to watch a movie tonight\" with neither said, ask one short "
     "question: a theater, or the TV at home?"),
    (("firetv_control",), "A show or a movie to put on at home (\"put on a show\", \"stranger things on "
                          "netflix\", \"some cartoons for the kids\") is firetv_control, opening the app it is on; "
                          "so is opening any app on the TV or the Fire TV stick."),
    (("spotify_control",), "Music (an artist, a song, an album, a playlist or a mood: \"put on some jazz\", \"play "
                           "the new album\") is spotify_control."),
    (("camera_control", "take_photo"),
     "Moving the webcam (\"turn the camera left\", \"point it at the door\", \"zoom in on me\", \"follow me\") is "
     "camera_control; a picture of what it sees is take_photo. To aim at something by name, take_photo first, then "
     "camera_control."),
    (("web_search",), "Current facts, news, prices, opening hours and theater showtimes are web_search."),
    (("science_search", "web_search"),
     "What research, studies or the science say about something, papers or evidence on a question, a review of a "
     "topic, or a specific study or DOI is science_search; everyday facts, news and how-to stay with web_search."),
    (("nyt_headlines",), "The New York Times' headlines or top stories right now, its home page or one section "
                         "front (\"what's on the Times\", \"NYT tech headlines\"), is nyt_headlines."),
    (("nyt_search", "nyt_archive", "nyt_bestsellers", "nyt_popular"),
     "The New York Times by name: what it wrote about a topic, person or event, its reviews, or an article the "
     "owner remembers is nyt_search; everything it printed in one month long ago is nyt_archive; its best-seller "
     "lists are nyt_bestsellers; its most read, emailed or shared articles are nyt_popular."),
    (("america_ask",), "Official U.S. government and legal sources (tax rules, visas, benefits, a law, an agency's "
                       "own page) are america_ask."),
    (("opentable_search", "start_task"),
     "A table at a restaurant, and a reservation with no other kind named (\"make a reservation\", \"book dinner "
     "for 4 fri at 7\", \"somewhere italian tmrw\", \"does that place have a table sunday\"), is opentable_search "
     "at once, even with only a day (with no day named, it is today): it finds open tables and their times. When the owner then picks one to "
     "book, start_task books exactly that restaurant, day, time and party, and its goal says to ask the owner "
     "before the final confirm. \"Book something\" that names no kind of thing gets one question: what to book."),
    (("screenshot", "list_files", "send_file", "read_file", "start_task"),
     "The Mac's screen and files have their own tools. What is on the screen, or which tab or window is open, is "
     "screenshot. Finding a file, whether a file exists, or what a folder holds is list_files. What a file says "
     "(its text, a line in it, a number in it, a summary of it) is read_file, after list_files when the exact path "
     "is not known. A file the owner wants in this chat or on their phone (send, share, drop or attach it here) "
     "is send_file, after list_files when the exact path is not known. start_task is for doing something in an "
     "app or on a website: clicking, typing, filling in a form, uploading, signing up, paying, returning an "
     "order. When the owner names the job, start it at once, even when a detail (which file, account, item or "
     "page) is not said: the task sees the screen and asks them here for anything it needs."),
    (("screenshot", "list_files", "send_file", "start_task"),
     "The Mac's screen and files have their own tools. What is on the screen, or which tab or window is open, is "
     "screenshot. Finding a file, whether a file exists, or what a folder holds is list_files. A file the owner "
     "wants in this chat or on their phone (send, share, drop or attach it here) is send_file, after list_files "
     "when the exact path is not known. start_task is for doing something in an app or on a website: clicking, "
     "typing, filling in a form, uploading, signing up, paying, returning an order. When the owner names the "
     "job, start it at once, even when a detail (which file, account, item or page) is not said: the task sees "
     "the screen and asks them here for anything it needs."),
    (("stop_task",), "Stopping or cancelling what you are doing on the Mac (\"halt\", \"cancel it\", \"quit "
                     "that browser job\") is stop_task, at once."),
    (("steer_task",), "steer_task is for new instructions to a Mac task that is running now (\"use the other "
                      "account instead\"); being told to carry on or continue, with no new instruction, is a reply."),
    (("watch_add",), "Keeping an eye on something over time (a product's price or a sale, a resale ticket price, "
                     "a stock, tickets going on sale: \"tell me when it drops\") is watch_add, at once: it finds "
                     "the page itself from the thing's name, so no lookup comes first."),
    (("forget_preview",), "Forgetting, deleting, erasing or removing something you know or remember about the "
                          "owner (an old address, an old email, a fact that changed) is forget_preview, at once, "
                          "with the words to forget: it searches and counts every place itself, and nothing goes "
                          "until they confirm."),
    (("remember", "capture_note"),
     "A lasting preference or fact about the owner that they tell you to keep in mind (what they always want, "
     "like or avoid, from now on) is remember, even when they call it a note for you; capture_note is for a note "
     "of their own to keep in their notes."),
    (("meet_join",), "Joining a video call or a meeting for the owner, to sit in, listen or take notes on it, is "
                     "meet_join, at once, with the time or name they gave: it finds the meeting on their calendar "
                     "itself."),
    (("jobs_list", "take_on", "close_card"),
     "Reminders and anything you do for the owner on a schedule (daily, weekly, every morning) are jobs: what is "
     "set or scheduled is jobs_list; setting one up is take_on; cancelling or stopping one is close_card, after "
     "jobs_list when its card is not known."),
    (("make_app",), "Making an app, a tracker or a small tool for the owner (it shows their data, a live number "
                    "or a timetable) is make_app, at once, with their words."),
    (("set_stealth",), "Stealth (eve quiet and asleep at the desk, also for a job the owner wants done "
                       "quietly) is set_stealth with on true."),
    (("recent_messages",), "What was said in this chat earlier (\"what did I tell you yesterday\", \"the link "
                           "you sent before\") is recent_messages."),
    (("take_notes", "capture_note"),
     "Recording or capturing a conversation in the room, going on now or about to start (\"take notes of this "
     "meeting\", \"keep a log of this talk\"), is take_notes with start; capture_note keeps a note the owner "
     "writes or dictates."),
    (("claude_relay",), "An answer for Claude Code's question (yes, no, an option, a choice) is claude_relay with "
                        "action on: it connects this chat to the session so the answer reaches it."),
    (("codex_relay",), "Codex by name, for any coding job (\"open codex in eve\", \"ask codex to fix the "
                       "tests\") is codex_relay with action on and the folder they named: it opens Codex here, and "
                       "then the owner tells it the job."),
    (("claude_relay", "start_coding_session"),
     "A new Claude Code session in a folder is start_coding_session; joining one already running, asking what it "
     "is doing, or passing it words or an answer, is claude_relay."),
)
# Lines for a direct app that is up (apps_mcp's): written without a tool name, since the app's tools are lent only
# once the turn's words, Jev or open_app open it.
INTENT_APP_LINES: dict[str, str] = {
    "calendar": "The owner's day and schedule (their meetings, what is on a day, how busy or free a day is) are "
                "read from their calendar's own tools; when they are not here yet, open the calendar first. "
                "Moving, renaming or cancelling one of their events is the calendar's own update or delete tool, "
                "after its list or search tool finds the event.",
    "github": "Anything about the owner's repositories (opening, listing or counting a repo's issues, pull "
              "requests, CI runs and builds, notifications, starring or watching a repo) is done with GitHub's own "
              "tools, whose names start with github__; when they are not here yet, open GitHub first with "
              "open_app. The workspace is Slack, Notion and Linear only.",
}
# Words that name no device ("turn it up", "pause it"): a read of what is on, or one question, never a change.
_NO_DEVICE = ("Words that name no device (\"turn it up\", \"pause it\", \"switch it off\") change nothing yet: check "
              "what is on with {reads}, or ask which one.")
_NO_DEVICE_READS = ("spotify_now_playing", "firetv_status", "lights_status")

_FILES_NO_READ = ("screenshot", "list_files", "send_file", "start_task")   # its read_file twin goes when offered


def intent_block(offered: Collection[str], apps: Collection[str] = ()) -> str:
    """The tool-choice lines for one turn: the opening rule, then each line whose tools are all offered. The movie
    line needs both of its tools; with only web_search, the plainer line says where showtimes go. The no-device line
    names only the reads this turn offers; ``apps``: the direct apps up (INTENT_APP_LINES)."""
    have = set(offered)
    lines = [INTENT_WORDS]
    movie = False
    for needs, line in INTENT_LINES:
        if not all(n in have for n in needs) or (needs == _FILES_NO_READ and "read_file" in have):
            continue
        if needs == ("web_search", "firetv_control"):
            movie = True
        elif needs == ("web_search",) and movie:
            line = "Current facts, news, prices and opening hours are web_search."
        lines.append(line)
    lines += [INTENT_APP_LINES[a] for a in INTENT_APP_LINES if a in apps]
    reads = [r for r in _NO_DEVICE_READS if r in have]
    if reads:
        lines.append(_NO_DEVICE.format(reads=" or ".join(reads)))
    recall = [r for r in ("memory_search", "recent_messages") if r in have]
    if recall:
        lines.insert(1, INTENT_TALK.format(recall=" and ".join(recall),
                                           verb="are" if len(recall) > 1 else "is"))
    return "\n".join(lines)


# The base instructions' two lines that sent the screen and the files to start_task, as the menu tools' switch
# rewords them (menu_instructions): only while EVE_MENU_TOOLS is on, so off is byte for byte as before.
_MAC_JOBS = "open, play, send, find a file, read the screen. Then start the task"
_MAC_JOBS_ON = "open, play, send, or click through something in an app or on a website. Then start the task"
_ROUTE_MAC = ("Route every request to do something on the Mac, including closing tabs and opening a shared link, "
              "through start_task with the owner's words.")
_ROUTE_MAC_ON = ("Route every request to do something in an app or on a website, including closing tabs and opening "
                 "a shared link, through start_task with the owner's words; the screen and the Mac's files are "
                 "screenshot, list_files and send_file.")


def menu_instructions(instructions: str) -> str:
    """``instructions`` with the start_task lines reworded for the menu tools' switch (see _MAC_JOBS)."""
    out = _replace_flat(instructions, _MAC_JOBS, _MAC_JOBS_ON)
    return _replace_flat(out, _ROUTE_MAC, _ROUTE_MAC_ON)


def _replace_flat(text: str, old: str, new: str) -> str:
    """Replace ``old`` in ``text`` where the text may wrap it over lines (a newline for any one space)."""
    pattern = r"\s+".join(re.escape(w) for w in old.split(" "))
    return re.sub(pattern, lambda _m: new, text, count=1)


def tools_for(config: TelegramConfig, memory_tools: Sequence[dict[str, Any]] = (),
              extra: Sequence[dict[str, Any]] = (), vault: bool = False,
              watch_tools: Sequence[dict[str, Any]] = (),
              chat_tools: Sequence[dict[str, Any]] = ()) -> list[dict[str, Any]]:
    """The tools of one turn, in a fixed order (the list is part of the cached prefix): eve's own, the
    memory tools whenever a Memory is lent, the web search the engine calls for (websearch.tools_for: the
    OpenRouter function tool, or the hosted one), the second brain's tools when the vault is on, and the app tools
    lent. The memory tools no longer depend on the profile: an empty or missing profile used to hide them,
    and with them everything eve could look up (owner, 2026-09-23). The watch tools (watch.py) come after the
    vault's when a Watcher is lent. eve lite offers only the tools it has (profile.filter_tools), in this order."""
    tools = (own_tools() + list(memory_tools) + list(chat_tools) + websearch.tools_for(config.search)
             + (list(second_brain.SECOND_BRAIN_TOOLS) if vault else []) + list(watch_tools) + list(extra))
    return _lite_tools(tools) if _lite() else tools


RECENT_MESSAGES_TOOL: dict[str, Any] = {
    "type": "function", "name": "recent_messages", "strict": True,
    "description": ("This chat's earlier messages, word for word, from the chat log on this Mac: the owner's, "
                    "yours, and the notes of work you handed to an agent. Oldest first, newest last; the message "
                    "you are answering now is left out. Each has back (1 is the newest before the message you are "
                    "answering), and an owner's message also has owner_back (1 is the owner's last message before "
                    "this one, 2 the one before it). When your last reply quoted an owner's message, "
                    "your_last_reply_quoted is that message and before_that is the owner's message before it: the "
                    "answer to \"before that\". before_owner_back: read back from the owner's message with this "
                    "owner_back (the messages before it, it left out), or null to start at the newest. before: how "
                    "many more lines to skip (0 skips none). count: how many to return, 1 to 20. "
                    "For a stretch of time (\"what happened last night\", \"this morning\", \"yesterday\"), "
                    "pass since and until instead, in the owner's local time as YYYY-MM-DDTHH:MM (until null for "
                    "now): every message in it comes back at once, oldest first, so a summary of that time covers "
                    "all of it. \"Last night\" is from 18:00 the day before to 04:00."),
    "parameters": {"type": "object", "additionalProperties": False,
                   "required": ["count", "before", "before_owner_back", "since", "until"],
                   "properties": {"count": {"type": ["integer", "null"]},
                                  "before": {"type": ["integer", "null"]},
                                  "before_owner_back": {"type": ["integer", "null"]},
                                  "since": {"type": ["string", "null"]},
                                  "until": {"type": ["string", "null"]}}}}
