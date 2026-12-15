"""The fixed words of the chat door: the code words it answers with no model call, the / menu, the titles and one-line
replies it sends, and the reactions that stand for a receipt.
"""

from __future__ import annotations

import re

TANGLED_LINE = "I got tangled up in that one. Ask me again?"
STOP_WORDS = ("stop", "/stop", "cancel", "/cancel")
# The Mini App's way in from the chat (miniapp.py): an Open button, answered by code like the stealth words, relay
# or not (owner, 2026-09-24: the menu button stays the / commands, "i want both").
APPS_WORDS = ("/apps", "apps", "my apps", "open apps", "open eve")
# /stick: pair Eve Link, the phone app (stick_link.py); "/stick new" replaces its token. By code.
STICK_WORDS = ("/stick", "stick", "eve link", "pair stick", "pair eve link")
STICK_NEW_WORDS = ("/stick new", "stick new", "/stick_new", "new stick link")
# /spend: what eve has spent, answered by code like /apps (no model call, relay or not). spend.brief writes it.
SPEND_WORDS = ("/spend", "spend", "spending", "/spending", "what did i spend", "how much did i spend")
# /watches: what eve is watching (watch.py), answered by code like /spend. Stopping or adding one is a model turn.
WATCH_WORDS = ("/watch", "/watches", "watches", "/watchlist", "watchlist", "my watches", "what are you watching")
# "/watch AAPL below 300": the words after the command are a watch request, handed to the text brain as one
# (owner, 2026-09-25: "make this /watch on telegram"). Bare "/watch" lists, by code.
WATCH_COMMAND = re.compile(r"^/watch(?:@\w+)?\s+(.+)$", re.I | re.S)
WATCH_TITLE = "Watch"                 # an alert's title: not a reply to anything the owner just said
# The chief of staff (chief.py), when EVE_CHIEF has it on: "/jobs" and "/jobs c12" list the cards and one card,
# and "<word> c<N>" acts on one card, all by code with no model call, relay or not (design 3.2, P4, 2026-09-29).
# With the chief off none of these is a code word: the words go where they always went.
JOBS_COMMAND = re.compile(r"^/jobs(?:@\w+)?(?:\s+(c\d{1,6}))?$", re.I)
CHIEF_WORD = re.compile(r"^/?(go|drop|keep|done|raise|reopen|change|happened|didnt|didn't|tomorrow)\s+(c\d{1,6})$",
                        re.I)
CHIEF_TITLE = "Chief of staff"        # a card's backbrief, its Go, its receipt: eve doing a job it took on
JOBS_MENU = ("jobs", "Your jobs and reminders, and what waits on you")
# "/meet <link>", "/meet 6pm", "/meet leave", bare "/meet": the Meet notetaker (meet.py), answered by code with no
# model call, relay or not. "join my 3pm" in words is a model turn with the meet tools.
MEET_COMMAND = re.compile(r"^/meet(?:@\w+)?(?:\s+(.*))?$", re.I | re.S)
MEET_LEAVE_WORDS = ("leave", "stop", "end", "out", "quit", "exit")
MEET_TITLE = "Meet"
NOTES_TITLE = "Notes"                  # the notes taken on the phone, texted when they stop (phone_call.PhoneNotes)
# On a call, a round that goes off to a tool without a word said gets one of these at once (live 2026-09-25: "open
# Google" was silent 11 s until the task's result, a rundown 25 s). A task gets "On it."; anything else a check.
CALL_ON_IT = "On it."
# A question with buttons on a call (a task's "Should I go ahead…?", an app's consent) is read out with its choices,
# and the owner's spoken answer is understood rather than keyword-matched (owner, 2026-09-25: "ask for approval
# through voice i never heard approval"; "Can you search, bro?" was taken as a no). A Claude Code permission prompt
# stays strict: only a plain yes or no answers it by voice.
CALL_ASK_AGAIN = "Sorry, was that a yes or a no?"
MEET_OFF_LINE = "Joining meetings is off on this computer (EVE_MEET, and Chrome attach: EVE_BROWSER_ATTACH)."
WATCH_OFF_LINE = "Watching is off on this computer (EVE_WATCH)."
APPS_TEXT = "Your apps:"
APPS_OFF_LINE = "The apps aren't running right now (EVE_MINIAPP, or the tunnel is still starting)."
STEALTH_ON = ("stealth mode", "stealth", "stealth on", "go stealth", "/stealth", "play dead", "act asleep")
STEALTH_OFF = ("stealth off", "wake up", "/wake", "stop stealth", "end stealth", "you can wake up")
# "/claude_on" and "/claude_off" are the forms the / menu sends (BOT_COMMANDS): a command has no spaces.
CLAUDE_ON = ("claude on", "/claude on", "/claude_on", "claude relay on", "relay claude")
CLAUDE_OFF = ("claude off", "/claude off", "/claude_off", "claude relay off", "stop relaying claude")
CLAUDE_PREFIX = re.compile(r"^(claude|>)\s*:?\s+(.+)$", re.I | re.S)     # "claude: fix the tests" → typed into the terminal
# While relaying, this one is for eve: "eve: …", "eve, …", and "hey eve …" with or without the comma
# (live, 2026-09-23: "Hey eve how many unread emails…" went to the Claude terminal for want of one).
EVE_PREFIX = re.compile(r"^(hey eve[\s,:!.]+|eve\s*[,:]\s*)(.+)$", re.I | re.S)
CLAUDE_ON_TITLE = "Claude relay on"
CLAUDE_ON_LINE = ("This chat is the terminal now. What you text is typed into Claude Code; what it says and asks "
                  "comes back here, and its tool calls go through without asking, as in bypass mode.\n\n"
                  "\"eve: ...\" talks to me instead. \"claude off\" ends it.")
CLAUDE_OFF_LINE = "Claude relay off."
# Muse on the owner's Raspberry Pi (muse_pi.py, docs/muse.md): while on, the owner's words go to Muse, not to eve.
MUSE_ON = ("muse on", "/muse on", "/muse_on", "switch to muse", "talk to muse", "turn on muse")
MUSE_OFF = ("muse off", "/muse off", "/muse_off", "back to eve", "switch to eve", "turn off muse", "stop talking to muse")
MUSE_TITLE = "Muse"
MUSE_ON_LINE = "You're talking to Muse now. \"eve: ...\" talks to me instead; \"muse off\" comes back."
MUSE_OFF_LINE = "Back with eve."
MUSE_UNAVAILABLE_LINE = "Muse isn't set up on this Mac (EVE_MUSE_PI)."
MUSE_STILL_LINE = "Muse is still working on it."
CLAUDE_NOT_ON_LINE = "The Claude relay is off. Say \"claude on\" first."
CLAUDE_PICK_LINE = "Which Claude session? Tap one, or start a new one."
CLAUDE_NONE_LINE = "No Claude session is running. Let's start one; the chat joins it once it opens."
# claude_relay from the brain's words: starting a session is the owner's tap (_offer_start)
CLAUDE_START_ASK_LINE = "No Claude session is running in {name}. Tap to start one there, or pick a running one."
CLAUDE_NONE_ASK_LINE = "No Claude session is running. Tap to start one; the chat joins it once it opens."
NEW_CLAUDE_BUTTON = "new claude"
TYPED_REACTION = "👍"                # the line reached the terminal (a reaction, not a message)
# Reactions as receipts (owner, 2026-09-23): where eve used to answer with a one-line acknowledgement, a
# reaction on the owner's own message says it instead, and the chat keeps only what carries information. Each
# emoji is from the ReactionTypeEmoji list (a tick mark is not on it, so it would be refused), and a bot sets at
# most one reaction per message: a new one replaces the old, which makes 👀 then 👍 a small status light. When a
# reaction cannot be set, the short line it stood for is sent instead, so nothing is ever left unconfirmed.
VAULT_REACTION = "\u270d"           # ✍ a capture went into the second brain's vault
STAR_REACTION = "🏆"                # a fact was starred for good (remember)
SEEN_REACTION = "👀"                # an image for the Claude or Codex relay arrived and is on its way
DELIVERED_REACTION = TYPED_REACTION  # 👍 it reached the terminal or Codex
STARRED_LINE = "Starred for good."   # the words a failed 🏆 stands for
NOTES_LINE = "Taking notes."         # the words a failed ✍ for take_notes stands for
TAP_EXPIRED_LINE = "This button has expired."
TAP_ANSWERED_LINE = "Already answered."
PERMISSION_DEFERRED_LINE = "No answer here, so the dialog on the Mac decides."
ANSWERED_LINE = "Answered."
UNANSWERED_LINE = "No answer, so I took that as a no."
ASK_CLOSED_LINE = "Closed without an answer here."   # the asker went away first: a stopped task, a Mac-side answer
# A firm question still open when the daemon stops (_settle_open_asks): its buttons go, so none answers "expired",
# and the message says how to get the question back. Shown to the owner only; never in the model's history.
ASK_RESTARTED_LINE = "I restarted before you answered. Say yes and I'll ask again."
# A withdrawable question the owner typed something else to (EVE_GATE_WITHDRAW, _withdraw): the board's last line.
WITHDRAWN_LINE = "Withdrawn: not done. I'm acting on what you wrote instead."
# The titles: a message that is not eve's own voice says whose it is, or what it is, in bold on its
# first line (telegram_format.compose). Eve's own replies and one-liners carry none.
TASK_DONE_TITLE = "Task result"
TASK_FAILED_TITLE = "Task failed"
TASK_ASKS_TITLE = "The task asks"
APP_ASKS_TITLE = "Before I do that"
GATE_TITLE = "Check first"             # the taint gate's question (tool_gate.py, _gate)
SESSION_TITLE = "from Claude in Work"  # appended to the title of a question a Work session's tool call asks
CLAUDE_TITLE = "Claude"
CLAUDE_ASKS_TITLE = "Claude asks"
CLAUDE_WAITS_TITLE = "Claude is waiting on you"
CLAUDE_PERMISSION_TITLE = "Claude asks to run {tool}"
RELAY_CUT_LINE = "_the rest is in the terminal_"
STEALTH_ON_LINE = "Stealth mode: I'll act asleep at the desk until you say wake up."
STEALTH_OFF_LINE = "Awake again."
CODEX_IN_USE_LINE = "The Codex relay is in use by another owner chat."
# The / menu in the owner's chat: eve's code words as Bot API commands, set once at startup (setMyCommands,
# scoped to each owner's private chat with BotCommandScopeChat, so nobody else's menu shows them). A command
# is 1-32 lowercase letters, digits and underscores; a description is 1-256 characters. Every one of these is
# accepted by _dispatch exactly as typed from the menu (tests hold it), so the menu never offers a dead word
# (owner, 2026-09-23).
BOT_COMMANDS: tuple[tuple[str, str], ...] = (
    ("apps", "Your apps, and build a new one"),
    ("stick", "Pair Eve Link, the phone app"),
    ("spend", "What eve has spent today and this month"),
    ("claude_on", "Join a running Claude Code session"),
    ("claude_off", "Stop relaying Claude Code"),
    ("new_claude", "Open a new Claude Code session"),
    ("codex", "Chat with Codex in a folder"),
    ("rundown", "Mail, calendar and todos in one brief"),
    ("watch", "Watch a price, stock or ticket release, or list them"),
    ("meet", "Join a Google Meet call and take notes (a link, or 6pm)"),
    ("screenshot", "Send the Mac's screen"),
    ("stealth", "Act asleep at the desk"),
    ("wake", "Wake up from stealth"),
    ("stop", "Stop the running task"),
)
AMERICA_MENU = ("america", "Search U.S. law and government sources")
AMERICA_COMMAND = re.compile(r"^/america(?:@\w+)?(?:\s+(.*))?$", re.I | re.S)
AMERICA_CANCEL = frozenset({"cancel", "/cancel", "never mind", "nevermind"})
PROGRESS_LONG_STEP_LINE = "(a long step, sent in full below)"
STOP_BUTTON = "Stop"                 # a tap stops the work this message belongs to, as texting "stop" does
PROGRESS_DONE_LINE = "Finished. The result is below."
PROGRESS_STOPPED_LINE = "Stopped."
PROGRESS_CLOSED_LINE = "Closed."
CODEX_SENT_LINE = "Sent to Codex."
CODEX_NOT_SENT_LINE = "Codex did not take it."   # a progress message opened for a send that then failed
CODEX_TITLE = "Codex"
# A task's free question opens the reply box on itself (ForceReply), so the owner's next message is visibly
# the answer. The placeholder is 1-64 characters (ForceReply.input_field_placeholder).
ASK_PLACEHOLDER = "Your answer"
NOT_TEXT_LINE = "Send text, a photo, or a still JPEG, PNG, WebP, or GIF image file."
FORWARDED_LINE = "I don't act on forwarded messages. Type it to me in your own words."
HELLO_LINE = "Hi! It's eve. Text me like you'd talk to me at the desk."
STOPPED_LINE = "Stopped."
RESTART_LINE = "eve restarted, so your task ({goal}) was stopped before it finished. Send it again."
# A text turn a restart cut off, as a reply to the owner's message: the update was already acknowledged, so
# Telegram never sends it again (live, 2026-09-24 08:47:54: "typing…", a restart at 08:48:00, then silence).
TURN_RESTART_LINE = "I restarted in the middle of answering that. Please send it again."
NOTHING_TO_STOP_LINE = "Nothing is running."
ON_IT_LINE = "On it."            # owner, 2026-12-15: no promise to text the result; the result just arrives
FAILED_LINE = "Something went wrong on my side. Try me again in a moment."
# A turn lost because the connection to the model broke after the seam's retries (computer_agent.TLS_BACKOFF):
# say what happened and that sending it again is the fix. Live, 2026-09-30 11:11: "Send me the links" got
# FAILED_LINE after a TLS drop, which told the owner nothing.
DROPPED_LINE = "My connection to the model dropped before I could answer. Send that again and I'll pick it up."
# A code word of a feature eve lite does not have (_lite_code_word), answered by code with nothing else done.
LITE_NOT_HERE = ("That isn't part of eve lite. I can chat, remember things, search the web, keep watch on prices and "
                 "pages, and work in the apps you connect in Settings.")
# A tool eve lite does not have, called anyway (_tool): parse_response takes any of eve's own names, offered or not.
# A turn refuses one before this, as a name it did not offer (_think); this stands behind every other way in. The
# reason names no tool (the owner's rule): it says what to do instead.
LITE_TOOL_OFF = ("not run: that is not one of eve lite's tools, and nothing was done. Use only the tools this turn "
                 "offers, or tell the owner in one short sentence that eve lite does not do that.")
# OpenRouter's HTTP 402 on a turn (_answer_turn): the key minted at setup has no credit (docs/lite.md).
LITE_NO_CREDIT_LINE = "OpenRouter has no credit on this key. Add credits at openrouter.ai, then send that again."
# OpenRouter's HTTP 401 on a turn: the OAuth key was deleted or revoked. The sign-in made it, and that sign-in is on
# the Mac's own page (lite_web /onboard/openrouter/start is local-only), so the line points there; the setup page and
# Settings show the same button (Setup.tsx, Settings.tsx).
LITE_KEY_REJECTED_LINE = ("OpenRouter stopped accepting this key. On the Mac, open eve and sign in with OpenRouter "
                          "again, then send that once more.")
# A request that asks to SEE something: its task's result comes with the screen it left. Only then — the
# owner wants a picture when they ask for one, not with every result (owner, 2026-09-21).
# The whole message is a request for the screen: answered by code, no model call, mid-task or not — like
# "stop". Live 2026-09-21: five such texts during a task each cost three model calls and sent nothing.
SCREEN_NOW = re.compile(r"^/?(please |can you |could you )?(send( me)?( a| the)? |show( me)?( the)? |take( a)? |give( me)?( a)? )?"
                        r"(screen ?shot|screen|screen ?grab|your screen|the mac|mac screen|what('s| is) on (the |my )?screen)"
                        r"( now| please| pls)?[\s.!?]*$", re.I)
