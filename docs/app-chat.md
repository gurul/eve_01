# Texting eve in Eve Link: the app's one screen

The owner is moving from Telegram to texting eve in Eve Link, the iPhone
app. On 2026-10-08 the owner asked for it to be "very simple minimal very very
clean", like the ChatGPT app, and "I just don't want to interact with a webpage
on my app". So the app is one native screen with no tab bar. Since 2026-11-17
the messages are native too (owner: "i want everything to be native swfit
now"): the chat has no web view. See [How it is built](#how-it-is-built).

The app opens on Chat every time (owner, 2026-10-12: "when I open, chat should
still be main pane"). Left of Chat is **Updates**, a short list of things to
act on that eve found in your mail, calendar, notes, memory and the chief's
jobs. See [Updates](updates.md).

[eve lite](lite.md) runs the same chat as a web page in a browser, on the Mac and on phones
on the same Wi-Fi, with a shell of its own around it and WebRTC in place of the
tunnel: see [eve lite: the same chat in a browser](#eve-lite-the-same-chat-in-a-browser).

## The screen

Pure black in dark mode (the system background in light). Nothing is on the
screen but the controls below until there are messages.

- **Top bar.** At left, a round 44 pt button with a two-line menu glyph opens
  **Settings**. A small blue dot is on it when a job waits on the owner (a Go,
  an answer or a budget raise). In the center, a capsule pill **Updates | Chat |
  Apps | Work** (owner, 2026-10-08: "chat, apps, work"; Updates added left of
  Chat on 2026-10-12); the selected segment is a lighter filled capsule. The
  labels are subheadline size so four fit on a 375 pt screen. A tap swaps the
  content at once and only the highlight slides. Every cold launch opens on
  Chat, whatever tab was shown last; a link that opens the app
  (`evelink://updates`, the widget's `evelink://work`) still wins. The chat's
  list stays alive, hidden, on Updates, Apps and Work, so it keeps its place. At right, a round 44 pt button
  opens **voice mode**. Its waveform is red and moves while a call is open.
  While the chat shows, the bar sits on a fade: the screen's color behind the
  status bar, fading to clear at the bar's bottom edge. A message scrolled up
  fades out under the bar and never meets the clock.
- **Chat** (`App/ChatScreen.swift`). eve's messages fill the screen. At the
  bottom is one rounded card (24 pt corners, a 1 px edge, dark gray): the field
  ("Ask eve", grows to six lines) on top, and a row below it with **+** at
  left and the speed dial, the mic and the send button at right. Send is a
  white circle with a black up arrow, and a small spinner while attachments
  upload. While eve answers it stays send whenever there is something to send
  (the message queues: see [Sending while eve replies](#sending-while-eve-replies)),
  and is a stop square when there is nothing it can send.
  - **+** (`App/ChatAttach.swift`) is a menu with **Photos** (the system photo
    picker) and **Files** (the Files app).
    What you pick shows above the field in the card: a photo as a 56 pt rounded
    thumbnail, a file as a small card with its name, each with an x to take it
    off. Four at most; then Photos and Files are dimmed. Send works with only
    attachments and no words. See "Attachments".
  - **No / menu** (owner, 2026-10-10: "i dont think we need / commands
    anymore since it can parse my natural language commands pretty easily").
    The app has no command menu and no Commands button: the owner types plain
    language and eve works out what is meant. A "/" in the field is just text.
    A turn that starts with one of eve's code words ("/apps", "/watch AAPL")
    is still handled by the daemon as Telegram's typed words are
    (`tests/test_link_code_words.py`).
  - **Speed dial** (`gauge.with.dots.needle.33percent`): a menu with **Auto**
    (the default), **Instant** and **Think**. The choice is remembered
    (`UserDefaults` `chat.grade`) and goes with every turn as `"grade"`. When it
    is not Auto, its name shows blue next to the gauge.
  - **Mic** is dictation, not a call: the system speech recognizer
    (`App/Dictation.swift`) types what you say into the field, after what was
    already typed. Tap again to stop. Nothing is sent until you tap send.
    Recognition is on the device when the phone can do it. Dictation does not
    start while a call is open. Opening voice mode or starting a call (the Action
    Button too) stops it first, and leaves the call's audio session alone. It
    also stops when the app goes to the background.
- **Updates** (`App/UpdatesView.swift`): cards that each read as one
  sentence, a verb chip then the rest ("**Review** your storage plan before the
  new price starts Oct 23"). A tap switches to Chat and sends exactly that
  sentence, with a second line naming where it came from; long-press to
  dismiss; pull down or tap the refresh button to refresh. See [Updates](updates.md).
- **Changing panes** is the tab pill only (owner, 2026-10-13: "remove swiping between panes"; it was added
  2026-10-12 and fought the history cards' sideways swipe). A finished job's Delete is a long press, as an Updates
  card's Dismiss.
- **Apps** and **Work** (`App/WorkView.swift`, one plain list each). **Apps**
  is Notes and the Mac's apps (the owner's are Music, Lights, Remote, Pika and
  Camera; any app added to the registry shows up too); **Work** is the Mac's
  Claude Code sessions ([Work sessions](work-sessions.md)), with the chief's
  jobs in a small section under them while there are any.
  Pull down to refresh; each also refreshes when its tab opens, and both are
  read at launch, so a tab opens on data, not "Loading…".
  - **Sessions** (`App/WorkView.swift`, `Shared/WorkSessions.swift`). Every
    Claude Code session on the Mac is a row, whatever it runs in (Warp,
    Terminal, an IDE): its state chip ("Waiting on you", "Working", "Idle",
    "Starting", "Ended"), its title, what it last said, where it runs and its
    folder in one small line ("Warp · eve"), and when it last moved. The ones
    waiting on you come first. The list reads again every 6 seconds while the
    tab is open. **+** in the bar opens **New session**: the task in your
    words, and Start opens Claude Code in a new Terminal window in the work
    folder with the task as its first prompt; its sheet opens next.
  - **A session's sheet** (`App/SessionSheet.swift`) shows its latest turns,
    read again every 4 seconds (12 once it has ended): yours on the right,
    Claude's on the left.
    Under them is one message box for every live session eve can reach, in
    any terminal (owner, 2026-10-26: "I want to also be able to talk to
    current terminal sessions through the work area ... Unify everything").
    Send as many messages in a row as you like, as Claude Code itself takes
    them: the box never waits. Each shows at once as your bubble, faded until
    it has gone, and they go to the Mac one at a time, in order. The small
    line under a bubble says how it landed: "Sent"; "It's working: it'll take
    this at its next step" (a busy session takes it at its next step);
    "Waiting for approval on the Mac" (the session holds messages from eve
    until you allow them there); or, in red, "Not sent:" and eve's reason. Tap
    a failed one to try again; the ones behind it wait, so the session never
    gets them out of order. Touch and hold a bubble to copy it, or to delete
    one that has not gone. Once the transcript shows your message, its turn
    takes the bubble's place (a read that no longer reaches back to it does
    too). A bubble the transcript never shows goes 30 minutes after it was
    sent. The messages are sent by the app's model, not the sheet, so they
    keep going when the sheet closes, and a session whose message failed says
    "A message wasn't sent" in the list.
  - **Resume.** When a session has ended, the same box becomes **Resume**:
    your words open the same session again, under the same id, in a Terminal
    window in its folder, as its next prompt, and the sheet stays on it.
    Messages that never went go with them, before your new words; tap one
    that failed to put its words back in the box instead. Resume is never
    offered for a live session, and nothing in Work forks a session or opens
    a second window to talk to one. (An eve from before 2026-10-26 still
    forks an ended session under a new id: the bubble says it is in the
    sessions list, and the sheet stays where it is.)
  - A live session eve can't reach says so in place of the box. **Stop**
    (it asks first) is there for the sessions eve started from Work.
  - A job shows its title, one muted status line ("Waiting on your Go",
    "Researching", "Done": the daemon's `line`) and a thin line of the steps
    done. Open jobs come first. A blue dot marks one that waits on the owner.
    A tap opens a sheet with the end state, the steps, spent and budget, and
    only the actions that apply now: **Go**, **Done**, **Raise budget**,
    **Drop** (Drop asks first). A Go sends the revision the sheet showed, so a
    job changed since is refused and the list refreshes. A job whose act may
    already have happened (after a restart, or a step stopped at its ceiling)
    gets **It happened** and **It didn't**, never a Go: a tap must not run the
    act twice. After "It didn't", the Go comes back.
  - **New job** (owner, 2026-10-09: "work tab should allow me to start long
    horizon task not only just track"). Work has its own bar over the list:
    "Jobs" and a round **+**. It opens a **New job** sheet: a multiline goal
    ("Plan my trip to Rome in December, flights and a hotel under $200 a
    night"), optional details, Cancel and **Start**. eve hears it as a chat
    turn ("Take this on as a job: …") and files the card through `take_on`, as
    it would in the chat, with the same rules: a step it cannot undo still
    waits on your Go. On success the sheet closes, the list refreshes and the
    new job's sheet opens: the job this request's own turn filed, never one
    another chat turn filed at the same moment. eve's "On it: …" shows in
    the chat, ending `Reply "change c12" or "drop c12".`; typing either back
    does what Telegram's Change and Drop buttons do. When eve files no card (it asks a question back,
    or answers another way), the sheet shows eve's words, or why, in red;
    the question waits in the chat. The same words sent again (a dropped
    connection, a slow turn) wait for the first try, never a second job;
    changed words are a new job.
  - An error says which part is off: "eve's chief is off." for Jobs, "eve's
    Work sessions are off." for the sessions.
  - **Apps** are eve's own controls (owner, 2026-10-08: "like the spotify,
    lights and remote"): **Notes** (2026-10-10, below), then **Music**, **Lights** and **Remote**, the Telegram
    Mini App's three cards, then **Pika** (2026-10-10, the robot car; [pika.md](pika.md)) and **Camera**
    (2026-10-11, the OBSBOT webcam; [obsbot.md](obsbot.md)), each listed only when
    this Mac has it. **Memory** (2026-10-09, owner: "make memories
    accessible through app") is in **Settings** since 2026-10-10 (owner: "move memories to settings"), not here. A row is an
    SF Symbol in a rounded square, the name, and one muted line ("Spotify",
    "3 lights", "Fire TV"). A tap opens a native sheet (`App/ControlSheets.swift`)
    with the same actions as the Mini App card, and the Mac's line under the
    controls (VoiceOver reads it out).

    Since 2026-10-12 the rows come from the Mac's app registry (`bridge/src/eve_bridge/apps/app_registry.py`;
    [adding-an-app.md](adding-an-app.md)): `GET /api/link/controls` carries an `apps` list, each entry an id, a
    title, an SF Symbol, a muted detail and `sheet` (`native` or `generic`), and the tab lists them in the Mac's
    order after Notes (`ControlsInfo.rows`, `Shared/ControlsClient.swift`). The owner's apps keep their native
    sheets below. Any other app, or one the Mac marks `generic`, opens the **generic sheet**
    (`App/GenericAppSheet.swift`), drawn from the app's own panel: on open it sends `{"action": "status"}`, and the
    answer's `status` is the headline, its `controls` (buttons, toggles and sliders) the body, and its `line` the
    muted line under them. A button sends `{"action"}`, a toggle `{"action", "on"}`, a slider `{"action", "value"}`
    when the finger lifts (a VoiceOver swipe sends at once). The press shows at once; the controls wait while it is
    on its way, a failure or refusal puts the old setting back and says why in red, and an answer without
    `controls` keeps the ones shown. Unknown control types are skipped, at most 24 are drawn, and a slider whose
    `min` is not below its `max` is dropped. An SF Symbol this iOS does not have shows a plain grid. The Memory and
    Notes ids are never registry rows. A Mac older than the registry sends no `apps`, and the tab lists the legacy
    keys' rows as before. The native sheets:
    - **Notes** (`App/NotesView.swift`, `Shared/NotesText.swift`, `link_notes.py`; owner, 2026-10-10: "an app
      where I can look at my notes and interact with them change delete updates", "essentially like a mini
      notion", "make sure it's mobile native"): the second brain's vault (docs/stackchan/second-brain.md), listed
      while `EVE_SECOND_BRAIN` is on and the vault folder is there. The notes eve takes when asked ("start
      taking notes", a Meet or phone call) are listed too, in a **Meeting notes** folder: they live with eve's
      memory (`transcripts/meetings/<date>/`), not in the vault, so they are read only here (owner, 2026-11-11:
      "i am unable to see the notes on eve notes app"). The list is the vault's folders as
      collapsible sections (Inbox, To-dos, Projects · Garden, …; Archive starts closed), each note's title, date
      and first line, newest first. The search field filters titles as you type; **Search** looks inside every
      note. Swipe a note to **Delete**; a long press offers **Move to** a folder. A delete goes into the vault's
      hidden `.eve-trash/` and the bar at the bottom offers **Undo** for six seconds; nothing is ever unlinked.
      The pencil (top left) starts a page: a title, a folder and markdown. A page draws its markdown natively:
      headings, to-dos with a box you tap to tick (saved at once), lists, quotes, code and rules, `[[wiki
      links]]` as their words; the frontmatter is a muted line on top. **Edit** turns the body into a text
      editor; **Done** saves. The ••• menu has Move to, **Undo last change** (the save's history,
      `second_brain.undo_note`) and Delete. Every save sends the revision the phone read: when the file changed
      on the Mac since (Obsidian, or eve), nothing is written and the page says "This note changed on the Mac"
      with a button to open the Mac's version. The frontmatter is never edited from the phone; a note longer
      than 40,000 characters is read-only here.
    - **Pika** (`App/PikaView.swift`, `Shared/PikaDrive.swift`, `pika.py`; owner, 2026-10-10: "can we build a
      controller for pika as an app", "very minimalist"): the car's live video fills the sheet, with four arrows
      and a red Stop over it. Hold an arrow to drive; lift it and the car stops. One status line shows only when
      something is wrong (the car is busy or off, no video). Listed only with `EVE_PIKA=1` and
      `~/.config/eve-bridge/pika.json`. Safety and the one-slot rule: [pika.md](pika.md).
    - **Camera** (`App/ObsbotView.swift`, `Shared/ObsbotControl.swift`, `obsbot_panel.py`; owner, 2026-10-11:
      "build in an app into eve for obsbot"): the OBSBOT webcam's live picture, then arrows around a Center key
      (hold to turn, lift to stop, Pika's beats), a zoom slider (sent when you let go), Sleep or Wake, Track and
      Mode, and the presets saved in OBSBOT Center. Listed while OBSBOT Center is installed. See
      [obsbot.md](obsbot.md).
    - **Music**: the artwork (Spotify's image host only), track, artists and
      album; previous, play/pause, next; a volume slider (sent when you let
      go); the device it plays on, as a menu that moves the music; and the
      Voice PE's Spotify mode as a switch, when the board is eve's
      controller.
    - **Lights**: which lights (All, each room, each light: shown only with
      more than one light), On and Off, the Mini App's ten colour swatches and
      the system colour picker (while you drag, one colour is on its way and
      only the newest waits), and a brightness slider. Opening it reads every
      light ("desk lamp: cyan 60% · strip: off").
    - **Remote**: what the TV says now ("TV on — YouTube, volume 44%") and a
      power button; the TV's apps as chips; a round d-pad with OK; Back, Home,
      Menu; rewind, play/pause, fast-forward; volume down, mute, volume up
      (10% a press); and a volume slider. Every target is 44 pt or more and
      every press taps the haptic engine. Presses go in the order they were
      made, one at a time; taps on the same d-pad key while one is on its way
      go as one press with a count, as in the Mini App. A d-pad press that
      worked says nothing: the screen is the answer.
    The owner's built apps (the app builder) are not listed in Work; they stay
    in the Telegram Mini App.
    - **Memory**: a search field over what eve remembers. At rest it shows
      the profile (what eve knows about you). A search shows three groups:
      **Facts** (the records, each with where it came from), **Remembered**
      (the meanings mem0 kept) and **Said** (the words, with the day, time and
      who). Under the results, **Forget everything matching "…"** previews the
      counts ("3 things match, in facts, what was said") and asks before anything
      goes; the forget is the chat's own two-step, everywhere at once, and the
      profile reloads after. **+** (top right) remembers something you type, as
      "remember that" does in the chat. A long press on any row offers **Don't
      mention this again** (ChatGPT's control of that name): eve leaves those
      words out of the profile and its searches, deletes nothing, and the
      **Hidden** list at the bottom of the profile takes them back with
      **Unhide**. The daemon's markdown is read into rows on
      the phone (`Shared/MemoryText.swift`): sections by heading, one fact per row
      with the day it was said, record names as words, the front matter and the
      title left out. Counts only, never the words, leave the Mac in a log.
  - An empty section says one short line ("No jobs.", "No notes, music, lights
    or TV on this Mac."). A failure says one line ("eve's chief is off.").
- **Voice mode** (`App/VoiceCall.swift`, docs/voice-mode.md): full screen,
  black, StackChan's face with captions (2026-10-09). The Action Button talks (2026-10-09: "hold to talk on the
  app should also be action not screen hold"): press to talk, press again to send. Nothing listens until it is
  pressed. A tap on the face stops eve while he thinks or speaks. The line under the face says
  "Press the Action Button to talk" when nobody is talking. The X ends the call. "Ask eve" ends the call and puts the cursor in the chat's
  composer. It replaced the Talk sheet.
- **Settings** (`App/SettingsSheet.swift`): what the old main screen had except
  Hold to talk (which is voice mode's orb): the phone's call state and End call, the pairing and link
  status, **Memory** (the card described under Apps, pushed in Settings' own navigation; shown while the Mac's
  memory is on), **Location**, pairing from a pasted link, and the diagnostics log. A line at the
  top says when jobs wait on the owner.
- **Location** (2026-10-12, owner: "give access to live phone location through app"; `App/LocationSharer.swift`,
  `Shared/PhoneLocation.swift`): a **Share location** switch, on by default, with what iOS allows (Always, While
  using the app, approximate when Precise Location is off, Not allowed, Restricted), when the Mac last heard, and an
  Open Settings button when iOS says no or only while using. The app asks once it is paired: while using the app
  first, then once for Always. With the app open it takes standard updates (about 100 m, every 50 m, a fresh fix
  every 10 minutes when still); in the background only significant-change monitoring (moves of about 500 m), which
  also relaunches the app after iOS ended it, with Always. A fix is sent (`POST /api/link/location`) when the phone
  moved at least 100 m (and more than the fix's own uncertainty), when it got a lot sharper, or after 10 minutes in
  the same place with the app open (30 in the background); a fix more than 10 minutes old on arrival is not sent.
  The phone names the place itself (reverse geocoding, at most once a minute, reused within 200 m): a street for a
  sharp fix, the city otherwise. Turning the switch off stops every location service. Diagnostics say how accurate
  and how old a fix was, never where. The Mac keeps only the latest fix (EVE_PHONE_LOCATION=0 refuses it with 403,
  which the switch's row shows). See [phone location](phone-location.md).
- **Not paired:** Chat and Work both say how to pair and take a pasted pairing
  link. The app never shows an empty page.
- **Haptics:** a light tap on send, a soft one when the first words of a reply
  arrive (the page asks for it), a selection tick on the pill and the dial, and
  a success haptic when a job action goes through (Go, for example).
- **Dynamic Type and VoiceOver** everywhere: the system text styles, and a
  label (and a hint where the action is not obvious) on every control. A job
  row reads as "Book the dentist. Waiting on your Go. 1 of 2 steps done."

### What the owner sees in the chat

- eve's replies stream in as they are written. A reply can hold a table, a
  chart, a list, steps or choices, drawn natively as a card
  ([The card engine](#the-card-engine)).
- Messages from Telegram and from voice show in the same history.
- eve reacts to the owner's message the way it does in Telegram: 👀 while it
  reads a photo or file, ✍ when a note is kept or note taking starts, 🏆 when a
  fact is starred, 👍 when the words were typed to Claude or Codex. See
  "Reactions".
- Pictures and files eve sends (a photo, a screenshot, a file) show as
  eve's own message; a tap opens any picture or file full size.
- A reply that used eve's memory shows a small "Sources · N" under it; a tap
  opens the memory lines it leaned on. See "Sources".
- Messages sent while eve is still answering wait at the end of the chat,
  dimmed and marked "Queued", and go in order. See below.

## Sending while eve replies

Owner, 2026-10-26: "I wanted to just be able to double-send or triple-send,
and it just catches things", as Claude Code queues what is typed while it
works. Before this, the composer had only Stop while eve replied.

- **Send stays send.** While eve replies, the send button is send whenever
  the composer could send (words or attachments, within the length limit),
  and a stop square otherwise (an empty field, or words over the limit), so
  Stop is always there when Send is not. VoiceOver reads it as
  "Send (queued after eve's reply)", and Stop's hint says a queued message, if
  any, goes next. Attachments upload first, as on any send (the spinner shows
  meanwhile).
- **A queued message shows at once,** at the end of the chat, after the reply
  that is running: the owner's own bubble (photos and files above it, as on a
  sent message), dimmed, with a small muted "Queued" under its right edge.
  Send two or three and they line up in the order sent. Each one scrolls the
  chat to its end, as a send does.
- **They go in order, one at a time.** When the reply on the screen ends, the
  oldest queued message goes as an ordinary turn: its bubble becomes the
  normal message where it stood, in the same update, so it is never on the
  screen twice, and eve answers it. Then the next one, and so on. The daemon
  hears each one as a typed message, as in Telegram.
- **Stop, then the next one goes,** as in Claude Code. Stop ends the reply on
  the screen, and the oldest queued message is sent at once. Tap Stop again
  to end that one too. Stop does not stop eve (see "Left out"): the daemon
  takes typed messages one turn at a time, as in Telegram, so she finishes
  the stopped reply on the Mac before she answers the queued message, and
  the rest of the stopped reply shows in the chat when it comes, after the
  reply that is on the screen then. So Stop does not change what she does;
  it only stops the phone waiting on that reply.
- **A reply that asks you something.** When eve's reply ends on a question
  to you (a task asking which one, a chief's Go, an approval), the stream
  ends there, and the next queued message goes as your answer, as a second
  message typed in Telegram would. A Go or an approval still takes only a
  plain yes or no (or its button's word); anything else goes to eve as a new
  message and the question keeps waiting.
- **A queued message never joins the running reply.** Folding a second
  message into a turn that is running (steering) was measured on 2026-10-26
  and missed its bar ([the verdict](evals/chat-steer-VERDICT.md)), so
  `EVE_CHAT_STEER` stays off and a queued message waits for the reply to end.
- **After an error.** A reply that fails lets the next queued message go, as a
  finished one does. One case waits: the page is hidden and the reply before
  it ended in an error. In the app that is the stream the app stops after 25
  seconds in the background (see "Background and foreground"), and a turn
  started then could stay open with nobody reading it. That message waits,
  still marked Queued, and goes when the chat shows again.

How it is built. In the app the queue is `SendQueue` and `StartGate`
(`Packages/EveChat/Sources/EveChatCore/SendQueue.swift`), held by `ChatEngine`,
with the same rules; the queued bubbles are owner bubbles after the thread.
The rest of this paragraph describes eve lite's page, which the Swift follows
rule for rule. The page keeps the queue (`Web/src/sendQueue.ts`): native's
`send(text, attachments)` goes to the end of it, and a send starts only when no
turn of the page's is in flight or running and the history has loaded, the same
guard as before (`inFlight`). It leaves the queue in the same call that hands it
to OpenUI's `processMessage`, which appends it to the thread at once. The
queued bubbles (`Web/src/QueuedMessages.tsx`) are drawn with the owner bubble's
own component (`OwnerBubble` in `UserMessage.tsx`), into a div of the page's
own kept as the last child of OpenUI's scroll area, after its message list:
OpenUI puts exactly one child there and never inserts after it, so the order
holds, and the div scrolls with the thread inside the padding that keeps the
end clear of the composer. Nothing else changed: the ledger still flushes the
lines the poll held before the next queued message starts, a picture eve sends
mid-turn still goes before the streamed reply, and the list keeps its pinning.
Because turns now run back to back, the ledger keeps a late line of the
earlier turn with that turn: its sources go on its own reply, and a late
picture of it is appended rather than put before the reply now streaming (see
"eve's pictures and files" and "Sources").
`window.eveNative.send` and the native `send` did not change; the composer
change is in `ChatComposer.sendButton` (`App/ChatScreen.swift`).

## How it is built

All of it is native SwiftUI. There is no web view, no page and no JavaScript
in the chat.

1. **The composer** (`App/ChatScreen.swift`): a `TextField` with a vertical
   axis, the system font, Dynamic Type and VoiceOver labels.
2. **The message list** is three local Swift packages under
   `ios/EveLink/Packages/` (Swift 6, iOS 18):

   | Package | What it does |
   |---|---|
   | `EveChat` | `EveChatCore` (Foundation only, tested on the Mac): the daemon's answers read leniently (`Wire.swift`), the thread and its ledger (`Thread.swift`), the send queue, topics, a reply cut into prose and cards (`ReplyParts.swift`), and `ChatEngine`, which runs turns, the long poll, older pages and Horizontal History through a `ChatDoor` it is handed. `EveChatUI`: the list (`ChatList.swift`), bubbles, attachments, reactions, sources, the typing dots and the history row. |
   | `EveMarkdown` | Prose. Foundation's markdown parser with repairs for task boxes, empty table cells and rules, drawn as SwiftUI text, lists, quotes, tables, code and pictures. While a reply streams, half-written marks are hidden and only the last block is parsed again. |
   | `EveCards` | Cards. [json-render](https://github.com/vercel-labs/json-render)'s Swift package (pinned to 0.23.2) with eve's catalog, drawn with SwiftUI and Swift Charts ([The card engine](#the-card-engine)). |

   `App/ChatModel.swift` joins them to the app: it is the engine's `ChatDoor`
   over the transport, and it opens links, Quick Look and haptics.
3. **All network** is `Shared/ChatTransport.swift`. It calls the daemon
   through the Mini App's tunnel with the link token, which is in the Keychain
   and in the `Authorization` header and never in a URL.

What the engine asks of the door:

| Call | What the app does |
|---|---|
| `turn` | `POST /api/link/turn` with `{text, client_id, grade, cards, attachments?}`. `grade` is the speed dial's (`"auto"`, `"instant"` or `"think"`); `cards` is always `"json-render"`, the one card format the app draws. `attachments` is up to four upload ids; with one, `text` may be empty. The reply streams in as it is written, and a character split between two network reads is held until it is whole. |
| `messages(after:wait:before:)` | `GET /api/link/messages`: the history, the long poll, or an older page. |
| `topics`, `bookmark` | Horizontal History's routes. |

A tapped link opens in the site's own app when one is installed and claims it
(a universal link), otherwise in Safari inside the app; mail, phone, messages,
Maps and FaceTime links open in their apps. A tapped attachment is fetched
(`GET /api/link/file/<id>`) and shown in Quick Look.

**Up to 2026-11-17** the list was OpenUI's React page in a `WKWebView`
(`App/ChatWebView.swift`, a bundle in `App/ChatWeb`, and a message bridge in
`Shared/ChatBridge.swift`). All three are gone. The page lives on as eve
lite's web app ([below](#eve-lite-the-same-chat-in-a-browser)). Where a later
section names a file under `Web/src` or a call on `window.eveNative`, it
describes that page; the Swift follows the same rules, and `EveChatCore`'s
tests hold the ones that matter (the ledger, the queue, merging, reactions,
sources).

**An older card.** A card written in the OpenUI format, from before the
change, shows in the app as one quiet line: "This card was made in an older
format. Ask eve again to see it." eve lite still draws both formats.

When a call cannot reach eve, the app asks the rendezvous for eve's new
address (the same path a call uses) and tries once more. Trying a turn
again is safe: the daemon hears a `client_id` once.

## Attachments

Owner, 2026-10-08: "also allow me to attach files through app chat".

**What can be attached.** Photos, PDFs, text files (txt, md, csv, tsv, json,
log, yaml) and Word, Excel, PowerPoint or RTF documents, 20 MB each at most,
four on one message. Photos and PDFs go to the model inside the request, so together they may be 20 MB at most
on one message (`link_chat.MAX_INLINE_BYTES`); over that the turn is a 413 and the composer shows "send fewer at
once" before any model call. The daemon decides by the bytes, not the name
(`bridge/src/eve_bridge/link/link_uploads.py`): a photo must pass the same
check as a Telegram photo (`telegram_images.validate`: a still JPEG, PNG, WebP
or GIF, 10 MB and 25 megapixels at most), a PDF must start `%PDF-`, an Office
file must be a zip, and a text file must be UTF-8 with no NUL bytes. The app
sends every photo, HEIC included, as a JPEG of at most 2048 px on its long side,
as Telegram does.

**How a message with attachments goes.**

1. The composer uploads each one: `POST /api/link/upload` with the raw bytes,
   the link token as a Bearer, and the file's name percent-encoded in
   `X-Filename`. The same rules as every `/api/link` call: any `Origin` is
   refused (403) before the token is read, and a wrong token is 401. The body
   needs a `Content-Length` (411 without one); over 20 MB is 413 from the
   header alone, before a byte is read; a type eve does not take is 415, and
   its `error` is the line the composer shows. The answer is
   `{"ok": true, "id", "kind", "name", "mime", "size"}`; `kind` is `image`,
   `pdf`, `text` or `doc`.
2. If any upload fails, nothing is sent: the attachments stay in the composer
   and the words, which left the field at the tap, come back, with one red line
   saying why.
3. Native calls `window.eveNative.send(text, json)`: `json` is
   `[{id, name, kind, thumb?}]`, where `thumb` is a 240 px JPEG made on the
   phone, as a `data:` URL. The page puts them in the owner's message (AG-UI
   `binary` parts) and shows them above the bubble at once: a photo as a
   rounded thumbnail (up to 200 pt wide when it is the only one, 96 pt squares
   when there are more), anything else as a chip with an icon and the name
   (`Web/src/UserMessage.tsx`).
4. The page's turn carries `attachments: [id, ...]`, and native passes them on
   in `POST /api/link/turn`. The daemon refuses the turn (400) when an id is not
   32 lowercase hex characters, was never stored, has expired, or comes twice.

**What the brain gets.** The turn takes the path a Telegram photo with a
caption takes (`TelegramInlet._image`): with the Claude or Codex relay on, each
photo is saved in the Telegram images folder (`eve-telegram-images-<uid>`)
and its path typed to the relay, with each file's path from the upload folder;
otherwise eve's own brain answers, with each photo as vision input
(`input_image`), a PDF as the file itself (`input_file`), a text file as its
words (up to 100,000 characters), and a Word, Excel, PowerPoint or RTF document
as where it is on the Mac, so a task can open it. A message with attachments is
never taken as the answer to a waiting question: while one waits, eve asks
for the answer first, as it does for a Telegram photo.

**Where they are kept.** `<tmp>/eve-link-uploads-<uid>`: a 0700 folder this
user owns (refused otherwise), each file 0600, named by its random id only. The
owner's file name is shown, never used as a path. Uploads expire 24 hours after
they came in, like Telegram images: swept on every upload, checked on every
read. At most 200 of the owner's uploads are kept at once; eve's own copies
(below) have their own cap and never count toward it.

**In the history.** The owner's transcript line keeps each attachment's id,
name and kind (`att`). `/api/link/messages` gives an owner message its
`attachments`, with a photo's small `thumb` while the upload lives, and
`"gone": true` once it expired; the page then shows the photo as a chip with
its name. A message with only attachments and no words still shows.

**Opening one full size.** A tap on any attachment, the owner's or eve's,
posts `{type:"openAttachment", id, name, kind}`. Native fetches
`GET /api/link/file/<id>` with the link token, writes the bytes to
`tmp/chat-open/<id>/<name>` (the name cleaned to one path component,
`ChatFiles.safeName`, with the type's extension added when it has none), and
shows it in Quick Look, whose share button saves or sends it. The file is
deleted when Quick Look closes. An expired one (`gone`) is not a button; a 404
says "That file is gone. eve keeps pictures and files for a day."

The file door serves a photo or PDF inline with its own type. Anything else is
`Content-Disposition: attachment`, and a type a browser would run or render as
a page (HTML, SVG, XML, script) is sent as `application/octet-stream`
(`link_uploads.served`), whoever kept it.

**Not there.** No camera button: Photos covers it, and a camera would need the
camera permission and its own screen.

## eve's pictures and files

Owner, 2026-10-09, in the app: "It can't send attachments" / "Like images" /
"Fix". The live log at 00:14 showed an app turn run `take_photo` twice and save
the photo, but the owner never saw it: with Telegram app-only
(`EVE_TELEGRAM=app`, `telegram.MutedBotApi`) the photo went to a Bot API
that sends nothing, and the app showed only text lines.

**One door for every picture and file.** `TelegramInlet._send_media` is the only
place eve sends the owner media: `take_photo`, `screenshot` (the desktop, the
Chrome lane's page, a Codex task's tab), `send_file`, a finished task's files
and its end-of-task screen, the TV's screenshot, and a built app's picture
(`apps_maker.ChatMaker`, through `_send_app_photo`). The chief and the tasks it
runs reach these through the same methods. For each one it:

1. keeps a copy for the app (`_keep_for_app`): the bytes go into the link door's
   upload store (`UploadStore.keep`, the same folder and 24 h rule as the
   owner's uploads; `classify` picks the kind, and anything it would refuse, a
   zip for example, is kind `file`), and eve gets a `kind: "media"`
   transcript line with `att` and the caption as its text (it may be empty).
   Over 20 MB, the line names the file instead ("video.mov (31 MB) is too large
   to show here.");
2. then calls the Bot API exactly as before: with Telegram on, the phone gets
   it in Telegram; muted, the notifier posts "eve sent a picture" or the
   caption (docs/notifications.md). If that call fails and the app has the
   copy, it is one warning line, not a failure: the owner has the picture.

eve's copies have their own cap: at most 100 of them and 512 MB
(`MAX_EVE_KEPT`, `MAX_EVE_BYTES`). A new one deletes the oldest of eve's
copies to make room, never an owner upload, and they do not count toward the
owner's 200, so a busy day of screenshots never refuses the owner's upload.

A `media` line is not talk: it does not restart an open chat's ten-minute quiet
clock, so a task's or the chief's picture never puts off the idle close. When
the chat was already closed, the line opens a conversation of its own, which
closes after ten quiet minutes like any other.

The daemon lends the store to the inlet at start (`daemon.py`), and the link
door lends its own on every request (`LinkChat._attach`). Without an Eve Link
door nothing is kept, and the send is what it was.

**Not in the model's history.** The model already had the picture as its
tool's result (`take_photo`'s `shows`, the screenshot's answer), so a `media`
line is not added to the RAM history or the chat log, and no prompt block,
chat-log seed or memory index takes the kind (`transcripts.RENDER_KINDS`,
`chat_log.SEED_KINDS`, `memory_index`). The transcript `read` and `search`
tools do show it, as one line of what was said that day (its caption), so
"what did you send me this morning?" still has an answer.

**In the app.** `/api/link/messages` returns the line as an eve message with
`kind: "media"` and `attachments` (with a photo's `thumb`, or `gone`). The page
(`Web/src/sync.ts`) maps it to its own assistant message, never merged with
eve's words before or after it, and keeps its attachments beside the message
by id (`attachments.ts`, `eveMediaOf`), since an assistant message's content
is a string. `AssistantMessage.tsx` draws them above the caption, left-aligned
(`AttachmentList.tsx`: the same thumbnail and chip as the owner's, up to
240 pt wide for one photo). A tap opens it full size, as above.

**During a turn.** The stream carries words only. A picture sent mid-turn is a
transcript line, so the long poll brings it; the ledger holds it, like every
line, until the page's run settles, and never claims it as a copy of the
streamed reply, whatever its caption says. When the run settles it goes in
just before the streamed reply, where the transcript has it, as its own bubble,
with no refresh (`LedgerSink.insertBeforeReply`: the reply is taken out and put
back after the picture, both through the store's functional updates). Read back
from history later, it is in the same place. A picture that comes in after the
reply's own line, or once the stream has ended, goes after the reply, as the
transcript has it too. A picture sent with nothing streaming (a task finishing,
the chief) shows at once. When turns run back to back (a queued message starts
the moment the reply before it ends), a picture of the earlier turn that the
poll brings only while the next one streams is never put before the new reply:
the ledger knows which turn's owner line came last, and appends it once the
run settles.

## Reactions

Owner, 2026-10-09: "can you build in reactions for when it get image or takes
not or sees text and things like that like telegram".

In Telegram eve says "got it" with a reaction on the owner's own message
instead of a line (`TelegramInlet._receipt`). An app turn had no Telegram
message to put it on, so until now the app got the line instead ("could not
react (0: no message id); said it instead"). The app now gets the reaction.

**Which ones.** The same set as Telegram, plus what the owner asked for:

| Reaction | When |
|---|---|
| 👀 | eve got a photo or file with the message and is reading it. It goes when the turn ends, or the turn's own receipt replaces it. |
| ✍ | a note went into the vault (`capture_note`), or note taking started (`take_notes` start; app turns only). |
| 🏆 | a fact was starred (`remember`). |
| 👍 | the words were typed to Claude or reached Codex. |

All four are on Telegram's ReactionTypeEmoji list. A round of only receipt
tools (`capture_note`, `remember`, and in the app `take_notes` start) ends the
turn with the reaction and no second model call, as in Telegram
(`APP_RECEIPT_TOOLS`, `TelegramInlet._receipt_of`). A `take_notes` stop or
status is news, so the model words it, and so is a start while notes are
already running (the tool's `already`). The line a reaction stands for
("Starred for good.", "Taking notes.", `Typed.`) is sent only when the reaction
cannot be set.

**How it works.** `bridge/src/eve_bridge/link/link_reactions.py`:

1. An app turn's id is the page's `client_id` when that is a plain id (8 to 64
   of `A-Z a-z 0-9 _ -`, a UUID from the page); otherwise a random one
   (`link_chat.turn_id`).
2. When the inlet hears the turn, it mints a negative message id for it
   (`Reactions.mint`) and puts it on the `Inbound`. Telegram ids are positive,
   so an app id is never sent to Telegram, as a reaction or as a reply link.
3. `_receipt` and `_unreact` go through `TelegramInlet._react`: an app id sets
   the reaction in the store, any other id calls `setMessageReaction` as
   before. The semantics are Telegram's: one reaction per message, a new one
   replaces the old, and "" takes it off.
4. The owner's transcript line keeps the turn id as `mid`. The store keeps the
   newest 200 reactions by that id in `<transcripts>/link-reactions.json`
   (0600), so history shows them after a restart. A 👀 is never written there
   (`TRANSIENT`) and is dropped when the file is read: it means "reading this
   now", and after a crash nothing could take it off.

**What the app gets.** `/api/link/messages` gives an owner row its `rid` (the
turn id) and, when it has one, its `reaction`. Every answer also carries
`reactions`, the full set by `rid`, so a reaction that changes on a message
already on screen reaches it. The cursor ends with `~<version>`: a long poll
whose cursor names an older version answers at once, and a reaction change
wakes a waiting poll as a new line does. The app passes the cursor back as it
got it, so native code did not change.

**On the page.** `Web/src/reactions.ts` keeps the reactions and which bubble
each `rid` is: a history row's own id, or, for a message sent from the page,
the `client_id` it was sent with (`llm.ts`). `sanitizeReaction` takes only a
short emoji string (16 UTF-16 units at most, pictographs, skin tones, the
variation selector, the keycap mark and the joiner); anything else draws
nothing. `UserMessage.tsx` shows the reaction as a small badge over the
bubble's bottom-left corner, ringed in the page background, that pops in when
it appears or changes (`Reaction.tsx`, `.eve-reaction` in `native.css`; no
animation with Reduce Motion).

## Sources

ChatGPT's memory article: "When ChatGPT uses relevant personal context,
Sources may appear below the response." eve does the same in the app
(2026-10-09): a reply that read memory shows, under it, a small muted line
"Sources · 3". A tap opens the list: one line per source, a small kind label
and when it is from, then its words.

| Kind | What it is | When |
|---|---|---|
| Fact | A record's fact line, as `<record id>: <line>`, or a whole record from `memory_read` | the fact's source date, when it has one |
| Remembered | A meaning the mem0 index recalled | the day, time and channel it came from |
| Said | A line from the transcripts, as `You: …` or `eve: …`, or a stretch `memory_read` read | the day and time |

**How it works.** `bridge/src/eve_bridge/memory/memory_sources.py`:

1. When an app or Telegram turn starts, the daemon sets an empty list for it
   (`telegram._TURN_SOURCES`, a ContextVar, set where `_recall_seen` is
   reset). Each `memory_search` or `memory_read` the brain makes is read after
   it returns (`from_result`): the facts, the meanings and the lines said,
   taken in turn so one kind does not crowd out the rest. No repeats, at most
   6 sources, at most 200 characters each.
2. When the turn's reply is written to the transcript, the list rides on that
   one line as `src` (`[{"kind", "text", "when"?}]`). A turn that read no
   memory writes no `src`; no other line ever has one.
3. The model never sees any of it. The tool result it gets is what the Memory
   returned, and the history is the chat log's words. A test compares every
   request body, byte for byte, with and without the sources.
4. Forget reaches them: a reply whose sources quote the forgotten words loses
   those sources and keeps its text, and a forgotten line keeps none.
5. Logs carry no words. The memory tool's log line is a count, as before.

**What the app gets.** `/api/link/messages` gives an eve row `sources`, the
line's `src` sanitized again (`memory_sources.sanitize`: the three kinds only,
string fields, the same caps). An owner row never has it.

**On the page.** `Web/src/sources.ts` keeps each message's sources by id, like
eve's media, in a small store the bubble subscribes to. `sync.ts` sets them
when a history row is mapped (`toChat`), adds a merged line's sources to the
bubble it joins, and, when the long poll's copy of a reply streamed in the page
is dropped as a copy, hands its sources to that streamed reply
(`LedgerSink.attachSources`, `App.tsx`): the reply to the owner message its
turn sent (`replyAfter`), so a copy that arrives while a queued message's
reply already streams still goes on its own turn's reply. `SourceList.tsx` draws the folded
line and the list (`.eve-sources` in `native.css`). The words are text,
never markup.

Not yet: ChatGPT's "mark relevant or not" and "delete a referenced chat" on a
source. Forget by words, in the chat or the Memory card, is the way to remove one.

## The whole history, infinite scroll

Owner, 2026-10-13: "keep all chat history, i want infinite scroll". Nothing is pruned on the Mac (transcripts.py
keeps every day). The page opens with the newest 100 lines however far back they go, and when the owner scrolls near
the top it asks for the 100 before its first message (`GET /api/link/messages?before=<message id>` →
`{"messages", "more"}`, through native's `messages` request with `before`), puts them above and keeps the message
being read in place. `more: false` (the first day) ends it. An older page never moves the live poll's cursor.

## Horizontal History

Owner, 2026-10-13: past topics as "swipeable horizontal cards", with bookmarks and a quick way back in; "remember
occams razor"; then "a button next to intensity", "important topics", "i dont need to see hi".

eve has one continuous conversation, so a topic is a run of messages with no pause longer than 45 minutes
(`link_topics.py`, `GAP_SECS`). Its title is the owner's first message that is not small talk (hi, thanks, ok and
the like), plain and cut at a word; the card's preview is eve's last reply in it. A card is shown only for an
important topic: the owner said at least 6 words beyond small talk, or the run went back and forth at least 4
messages. Saved topics always show. The daemon reads the last 30 transcript days.

**Model titles** (owner: "use a model for the titles"). After a list is served, a background pass asks the cheap
background model (`deepseek/deepseek-v4.1-flash`, reasoning off; `EVE_TOPIC_TITLE_MODEL` moves it) to name up to 8
untitled topics in 2 to 6 words and to say whether each was only small talk; a small-talk topic gets no card. The
model reads the start of the topic (at most 3000 characters) through OpenRouter, like any chat turn. Answers are
cached in `~/.config/eve-bridge/chat/topic-titles.json` (0600) by topic id and message count, so a topic is titled
once and again only when it grows; the spend shows under "memory". `EVE_TOPIC_TITLES=0`, no OpenRouter key, or a
failed call: the first-message title and the rules above.

- **The button** (clock, next to the speed dial in the composer) opens and closes a row of cards that slides up just
  above the composer (`HorizontalHistory.tsx`, `history.ts`): saved topics first (filled star), then recent ones, each
  once, swiped sideways with snap. Opening asks the Mac for fresh topics.
- **A tap** closes the row and jumps to the first loaded message of that topic, which glows for a moment. When none
  of it is loaded yet (older pages load as the owner scrolls up), it sends `Let's pick up "<title>" again.` as the
  owner, through the composer's own path, and eve's memory does the rest.
- **The star** saves or unsaves the topic at once and reverts with one line in the row if the Mac refuses. Saved
  topics are kept in `~/.config/eve-bridge/chat/bookmarks.json` (0600) by the topic's first message id, so a saved
  topic stays saved while it grows. One whose first message was forgotten drops out.
- **Routes** (link token, any Origin refused, like every `/api/link` route): `GET /api/link/topics?limit=<1..60>` →
  `{"topics": [newest first], "bookmarked": [newest bookmark first]}`, each `{id, first_id, last_id, started_at,
  ended_at, count, title, preview, bookmarked}`; `POST /api/link/topics/bookmark` `{"id", "on"}` → `{"ok", "bookmarked"}`
  (400 for a malformed body, 404 for a topic the last 30 days do not have). Each list is logged as a count.
- **Bridge**: the page posts `{type: "topics", id}` and `{type: "bookmark", id, topic, on}`; native calls those routes
  (`ChatTransport.json`) and answers with `eveNative.onLink(id, json)` or `onError`. The button calls
  `eveNative.toggleHistory()`. Each bubble carries its message id as `data-mid` for the jump.

## Native feel

- The list is a SwiftUI `ScrollView` over a lazy stack, clear, on the screen's
  background (pure black in dark mode, `EveStyle.background`). It fills the
  whole screen, under the top bar and the composer, and pads its content by
  what covers it (`ChatList(top:bottom:)`, measured by `HomeScreen.sendInsets`):
  the first message never starts under the bar and the last rests above the
  composer.
- It opens at the newest message with no animation. A sent message and a new
  line from eve scroll into view when you are at the end; when you have
  scrolled up the chat stays where it is, and a round button brings you back.
- An older page is added above without moving what you are reading.
- A list at its end stays there through a growing reply, a card laid out late and the keyboard, by the scroll
  view's own bottom anchor (`defaultScrollAnchor(.bottom, for: .sizeChanges)`). The list never scrolls in answer
  to a layout change: the first build did, and on the phone the keyboard coming up sent it into an endless
  layout loop (2026-11-17: the keyboard stuck, the history gone, the arrow left on).
- A tap on the conversation, or a drag down, puts the keyboard away.
- The list is a background of the bar and the composer (`HomeScreen`), never their sibling, so nothing it does can
  size or move them; what the composer and the keyboard cover is the last row of the list's own content, so the
  newest message always rests above the composer.
- The keyboard pushes the composer up. A chat that was at its last message
  stays there; a chat scrolled up keeps its place.
- Haptics: the composer's on send, one soft one when the first words of a
  reply arrive and when a new eve line comes in from the long poll.
- No loading screen and no error box. The history is retried quietly with
  backoff, and the list fills when eve answers.
- Text is the system font in the system text styles, so Dynamic Type applies
  to prose and cards alike. Light and dark follow the system.
- The only fade is under the top bar and ends at the bar's bottom edge.

## Design hook (simulator only)

Compiled only under `#if DEBUG && targetEnvironment(simulator)`; a device build
has none of it (checked: the strings `EVE_PAIR_URL`, `eveScreen` and
`eveKeyboard` are not in the device binary or its debug dylib).

- Environment `EVE_PAIR_URL=evelink://pair?u=…&t=…`: pairs at launch, as
  that link would, with no dialog.
- `-eveScreen updates | chat | apps | work | voice | settings | pika`: opens that screen (`pika`: Apps with the Pika
  screen open).
- `-eveGrade auto | instant | think`: preselects the speed dial.
- `-eveKeyboard YES` (with `chat`): puts the cursor in the composer.
- `-eveSend "<words>"` (with `chat`): sends them as the owner once the chat is open; several messages are
  separated by ` | `.
- `-eveHistory YES` (with `chat`): opens Horizontal History's row.
- `-eveKeyboardSpace <points>` (with `chat`): lifts the composer by that much after 3 s, as the keyboard would
  (the simulator run from the command line shows no software keyboard).
- `-eveControl notes|spotify|lights|firetv|pika|obsbot|movement|memory|<app id>` (with `apps`): opens that control's
  sheet; any other id the Mac lists opens its generic sheet.
- `-eveTrack YES` (with `-eveControl movement`): starts a tracking session when the sheet opens
  (`xcrun simctl location booted start …` gives it a walk).
- `-evePin YES` (with `-eveControl movement`): opens the sheet with its newest pin's row showing.
- `-eveNote <vault path>` (with `-eveControl notes`): opens that note's page.
- `-eveActivity listening|thinking|speaking|waiting|notes`: puts up the call's Live Activity in that phase
  (simulator screenshots leave the Dynamic Island out; check it on a phone).

```sh
SIMCTL_CHILD_EVE_PAIR_URL='evelink://pair?u=http://127.0.0.1:8765&t=<32+ chars>' \
  xcrun simctl launch booted com.github.eve-bridge.EveLink -eveScreen chat
```

With no Mac daemon to pair with, `python3 ios/EveLink/tools/fake_link.py`
stands in for the link door on `127.0.0.1:8765`: a made-up conversation with
prose, every example card, a picture, a file, sources, a reaction, an older
page and topics, and turns that stream ("card", "photo", "slow" or "fail" in
the message picks the reply). It also lists one app, [Movement](movement.md),
with a made-up day, two made-up pins (its sheet's pin and unpin work until it
stops) and a track route that counts what it gets. Nothing in it
is real and it listens on this Mac only.

## Work: how it is built

`Shared/WorkClient.swift` and `Shared/ControlsClient.swift` make the calls, all native, with the link token in
the `Authorization` header (never in a URL), through the same tunnel and the
same one retry at a new address as the chat:

| Call | Answer |
|---|---|
| `GET /api/link/jobs` | `{"jobs": [card + "line", "steps_done", "needs_you", "actions"], "needs_you": n}`: open cards first, then the last 20 done. A dropped job is never listed (owner, 2026-10-26: "I don't need to see Dropped jobs"; the chief's ledger keeps it), and the app leaves one out if an older eve sends it. 503 when the chief is off. |
| `POST /api/link/jobs` | New job. Body `{"goal", "detail"?, "client_id"?}`: goal 1 to 1000 characters after trimming, detail at most 2000, client_id at most 64; a JSON object of at most 64 kB. The words are heard as an app turn, as `POST /api/link/turn` hears typed words, led by `"Take this on as a job: "` (`link_chat.JOB_LEAD`, which names no act, so it never grounds a one-way step) and the details after `"Details: "`. The brain's own `take_on` files the card, with its parse, door floor, backbrief and every chief rule; nothing in the endpoint files or approves anything. The request waits for that turn (90 s at most) and answers `{"ok": true, "job": <one card, as GET gives it>, "said": [...]}` for the card that turn's own `take_on` filed (`TelegramInlet.app_filed`, keyed by the app turn's id; a card another turn files during the wait is never returned), or `{"ok": false, "reason", "said"}` when it filed none (`said`: eve's lines on the turn, OpenUI made plain). The same `client_id` within 10 minutes waits for the first request's turn, never a second card. 503 when the chief is off or the chat is not running; 400 or 413 for a bad body. |
| `POST /api/link/jobs/<id>/<go\|done\|drop\|raise\|happened\|didnt>` | The chief's own `approve` / `done` / `drop` / `raise_budget` / `happened` / `didnt`, and its dict: `{"ok": true, ...}` or `{"ok": false, "reason": ...}`. A Go here is the owner's yes, as "go c12" in Telegram, and may carry `{"rev": n}`. A Go on a card whose act may already have happened is refused (`ok: false`); answer `happened` or `didnt` first. |
| `POST /api/link/jobs/<id>/hide` | A finished job leaves the Work list for good: long-press it, Delete in its sheet, or Clear finished in the bar. Only the list forgets it (`~/.config/eve-bridge/chat/hidden-jobs.json`); the chief's ledger keeps the card. An open job is refused (`ok: false`): Drop it first. |
| `GET /api/link/sessions` | The Mac's Claude Code sessions, in any folder and terminal: `{"ok": true, "folder": "work", "sessions": [{"id", "folder", "title", "state", "last_activity", "last_line", "from_work", "can_reply", "can_stop", "can_continue", "where"}]}`. `can_reply`: live and eve can reach it; `can_continue`: ended and it can be resumed; `where`: the app it runs in ("Warp", "Terminal", "VS Code") or "". An app build older than `where` ignores it, and an older daemon's rows without it read as before. See [Work sessions](work-sessions.md). |
| `POST /api/link/sessions/start` | `{"task", "client_id"?}`: one Terminal window running `claude` in the work folder, the task its first prompt; `{"ok": true, "session"}`. The same `client_id` within 10 minutes is the same session. |
| `GET /api/link/sessions/<id>` | `{"ok": true, "session", "turns": [{"role": "owner"\|"claude", "text", "at"}], "cut", "ended"}`: the last 20 turns, words only, secrets masked. |
| `POST /api/link/sessions/<id>/reply` | `{"text"}` → `{"ok": true, "delivered": "now"\|"queued"\|"held"\|"typed"}`: the owner's words to any live session eve can reach, whatever terminal it runs in; the app shows `delivered` under the bubble ("Sent", "It's working: it'll take this at its next step", "Waiting for approval on the Mac"). 409 `{"ok": false, "reason", "code"?}` when it can't land (`"code": "ended"` once it has ended, which the app matches, never the words). An older daemon's bare `{"ok": true}` reads as "Sent". |
| `POST /api/link/sessions/<id>/continue` | Resume: `{"text", "client_id"}` → `{"ok": true, "delivered": "resumed", "session"}`: an ended session opened again in Terminal in its folder, the same session under the same id, the text its next prompt; the app shows "Opened again on your Mac" and keeps reading that id. A session that is live after all takes the text as a reply does (reply's answer, plus `session`). The same `client_id` within 10 minutes is the same resume. |
| `POST /api/link/sessions/<id>/stop` | Ends a session eve started from Work. |
| `GET /api/link/controls` | `{"lights": [{"name", "room"?}], "spotify": bool, "firetv": bool, "memory": bool, "notes": bool, "pika": bool, "obsbot": bool, "apps": [{"id", "title", "symbol", "detail", "sheet"}]}`: which of the Mini App's Lights, Music and TV remote cards, the Memory card, Notes, Pika and the camera this Mac has, and (`apps`, 2026-10-12) the registry's present apps in the order the Apps tab lists them. An app build older than `apps` ignores it. |
| `POST /api/link/controls/<id>` | An app with no native sheet (the generic sheet): the app's `panel(body)`. Bodies `{"action": "status"}`, `{"action"}`, `{"action", "on"}`, `{"action", "value"}`; the answer `{"ok", "ui": 1, "line", "status"?, "controls"?: [{"type": "button"\|"toggle"\|"slider", "id", "label", "action", ...}]}`. See [adding-an-app.md](adding-an-app.md). |
| `POST /api/link/controls/obsbot` | The OBSBOT webcam (`obsbot_panel.ObsbotPanel`): `{"action": "status"}`, `{"action": "hold", "dir": "up"\|"down"\|"left"\|"right", "hold"}` every 150 ms while held, `{"action": "stop", "hold"}`, `{"action": "move", "pan", "pitch"}`, `center`, `wake`, `sleep`, `{"action": "zoom", "level"}`, `{"action": "track", "on"}`, `{"action": "mode", "name"}`, `{"action": "preset", "n"}`, `close`; `{"ok", "line", ...}`. 404 when no OBSBOT camera is plugged in (and OBSBOT Center isn't installed) or `EVE_OBSBOT=0`. See [obsbot.md](obsbot.md). |
| `GET /api/link/controls/obsbot/stream` | The webcam's picture as `multipart/x-mixed-replace` JPEGs (Pika's format), the fallback when WebRTC (`{"action": "rtc", "sdp"}` on the panel) can't connect. Any number of viewers share one capture. 503 `{"ok": false, "line"}` when the camera or the camera permission is missing. |
| `POST /api/link/controls/screen` | Screen live (`screen_live.ScreenLive`): `{"action": "status"}` → `{"ok": true, "running": bool, "view": "browser"\|"desktop"\|"", "line": ""}`; `{"action": "rtc", "sdp"}` as the webcam's. 404 when `EVE_SCREEN_LIVE=0`. Not in the Apps list. See [screen-live.md](screen-live.md). |
| `GET /api/link/controls/screen/stream` | The running task's picture (the browser's window or the main display) as `multipart/x-mixed-replace` JPEGs, only while a computer or browser task runs; 503 `{"ok": false, "line"}` when no task runs or the Mac refuses the screen. See [screen-live.md](screen-live.md). |
| `POST /api/link/controls/pika` | Pika, the car (`pika.Pika`): `{"action": "drive", "dir": "forward"\|"back"\|"left"\|"right", "hold"}` every 150 ms while held, `{"action": "stop", "hold"}`, `{"action": "close"}` and `{"action": "status"}`; `{"ok", "line", "stopped"?}`. 404 unless `EVE_PIKA=1` and its config. See [pika.md](pika.md). |
| `GET /api/link/controls/pika/stream` | The car's video as `multipart/x-mixed-replace` JPEGs, chunked, one viewer (the newest wins); 503 `{"ok": false, "line"}` when the camera is off or busy. |
| `POST /api/link/controls/notes` | Notes (`link_notes.NotesPanel` over `second_brain`): `{"action": "list"}` (`notes: [{path, folder, title, preview, modified}]`, newest first, and `folders`), `{"action": "read", "path"}` (`body` under the frontmatter, `front`, `revision`, `editable`, `undo_id`), `{"action": "save", "path", "revision", "body"}` (the frontmatter kept; a stale revision is refused), `{"action": "undo", "path", "revision", "undo_id"}`, `{"action": "create", "folder", "title", "body"?}`, `{"action": "delete", "path", "revision"}` (into `.eve-trash/`, `trash_id` back), `{"action": "restore", "trash_id"}`, `{"action": "move", "path", "into"}` and `{"action": "search", "query"}`. Paths that leave the vault or enter a hidden folder are refused. eve's meeting notes come in the same list and search under `meeting-notes/<date>/<file>` (folder `meeting-notes`), read from the memory folder; `read` answers them with `editable: false`, and save, undo, delete and move are refused. 404 while the second brain is off. |
| `POST /api/link/controls/memory` | The Memory card (`link_memory.MemoryPanel`, over the chat's own `memory.Memory`): `{"action": "profile"}` (what eve knows about you), `{"action": "search", "query"}` (record facts, recalled meanings and the words said, as `memory_search` returns them, without the lines around a hit), `{"action": "forget", "query"}` (a preview: counts per store and a one-use token, never the words), `{"action": "apply", "token"}` (forgets what the preview counted), `{"action": "remember", "text"}` (the chat's "remember that": one claim starred for good), `{"action": "hide", "text"}` / `{"action": "unhide", "text"}` (*Don't mention this again*: the words are left out of the profile and every search, nothing deleted) and `{"action": "hidden"}` (`{"ok", "hidden": [...]}`). Listed as `"memory": true` only while the Mac's memory is on and built; 404 otherwise. |
| `POST /api/link/controls/<lights\|spotify\|firetv>` | That card's own `panel(body)` (`lights.Lights`, `spotify.Spotify`, `firetv.FireTV`, the same objects the Mini App's `/api/lights`, `/api/spotify` and `/api/firetv` use), and its JSON as it is. The body is the Mini App's: `{"action": "status"}` reads; `{"action": "set", "target", "power"\|"color"\|"brightness"}` for lights; `play`, `pause`, `next`, `previous`, `volume`, `transfer`, `mode` for music; the d-pad keys (with `repeat`), `power_on`/`power_off`, media keys, `volume`, `volume_change`, `mute`/`unmute`, `open_app` for the TV. 404 with `{"ok": false, "line"}` for one this Mac does not have. JSON object bodies only, 64 kB at most. |
| `GET /api/link/today` | The home-screen widget's one read: what needs the owner, what is going, the events left today and what plays now, each source within its own limit and left out when it fails. See [the widget](widget.md). |
| `GET /api/link/updates` | The Updates pane's cards: `{"cards": [{"id", "verb", "text", "entity", "kind", "source", "due"}], "generated_at", "refreshing"}`, read from the kept store, never waiting on the model. Empty when `EVE_UPDATES=0`. See [Updates](updates.md). |
| `POST /api/link/updates/dismiss` | `{"id"}`: that card's sources stay out of Updates for good ([Dismissals](updates.md#dismissals)). `{"ok": true}`, also for the id of a card a rebuild replaced in the last 2 days; 404 `{"ok": false}` for an id the daemon does not know (the app puts the card back); 400 for a missing, empty or over-64-character id. |
| `POST /api/link/updates/refresh` | Starts one rebuild in the background: `{"ok": true, "started": bool}` (`false` while one runs, when off, or without a model key). |
| `GET /api/link/apps` | `{"apps": [{"slug", "name", "updated"}]}`. Not used by Work now (the built apps are not listed there); kept for later. |
| `POST /api/link/apps/<slug>/open` | `{"url": "<tunnel origin>/apps/<slug>/?t=<app token>"}`; 404 for an app that is gone. Not used by Work now. |

- The decoding is lenient: a card without an id is left out, an action the app
  does not know is left out, and an app without a name shows its slug.
- The app sheet loads the open answer's URL only when it is on the paired
  tunnel (same scheme, host and port: `WorkApp.decodeOpen`). The web view stays
  on that origin; any other link opens in Safari.
- The menu button's dot is `needs_you`. The app reads `/api/link/jobs` when it
  becomes active and then every 60 seconds while it is active and paired, and
  after every action.
- A job id or app slug is one escaped path part, so a `/` in it cannot climb
  the path.

The home-screen widget ([widget.md](widget.md)) shows the same jobs, plus the
watches, the calendar and what plays, from its own read. A tap on it opens
Work (`evelink://work`). The app asks it to refresh when Work's jobs change.

## Why native, and why it was a web view before

Until 2026-11-17 the list was OpenUI in a web view: eve's replies can be
generative UI, OpenUI renders that with React, and a native renderer for
every component would have been a second copy that drifts. json-render
changed that: one catalog describes the components, and the library ships a
Swift renderer beside its React one. The Swift catalog is generated from the
web one (`pnpm gen-swift-catalog`), and 55 fixture cards are checked to read
the same in both (`pnpm gen-card-fixtures`, `CardParityTests`), so the two
cannot drift quietly.

## Background and foreground

When the app goes to the background, or Work is showing, the engine is told
the chat is hidden (`ChatEngine.setVisible`) and stops its long poll. In
the background the app holds a background task for up to 25 seconds, then
stops any stream that is still open (or sooner, if iOS ends the background
task first). Without the background task, iOS suspends the app in a few
seconds and the stream stays open to the daemon with nobody reading it. When
the stream stops, the daemon sends the rest of the turn to Telegram (with
Telegram app-only, to [ntfy](notifications.md)), so the owner gets a
notification. The page gets `onError` and reads the reply from the
history when it comes back. A message queued behind that reply does not start
while the page is hidden: it waits, marked Queued, and goes when the chat shows
again (see "Sending while eve replies"). A queued message whose reply before it
finished in the background starts at once, and its stream is stopped at the
end of the same 25 seconds like any other.

## What the daemon does for app turns

- Text from the app takes the same answer rules as text typed in Telegram. A
  bare "yes" or "no" answers a waiting question. A new request typed while a
  question waits (for example a chief's Go) is a new turn, and its reply
  streams to the app.
- The app has no buttons for eve's own messages. A message with buttons
  reaches the app as the words that answer them (`telegram.reply_words`):
  a question's `Reply "yes" or "no".`, and a chief message's, such as the
  `take_on` backbrief's `Reply "change c12" or "drop c12".`
  (`TelegramInlet.tell_owner`). Typed back, the words take the button's own
  path. An app turn's backbrief goes to the app's stream, not to Telegram.
  While Telegram is app-only, a backbrief from any other turn keeps its
  buttons for Telegram's place (the notifier), and its transcript line, which
  the app's chat shows, ends with the same words. The model's history keeps
  the message without them.
- When no app stream is reading a line of an app turn, the line goes to
  Telegram. Each OpenUI Lang program in it becomes one plain line, "(A table or
  chart is here: open Eve Link to see it.)" (`link_chat.strip_openui`). The
  transcript keeps the full reply for the app.
- The chat history keeps eve's reply whole, programs included. Each turn
  reads it through `link_chat.history_text`:
  - A later app turn reads the program as written. A follow-up such as "make
    it 4 days", "the second one" or a tapped button's words then has the
    block's titles, rows and options to work from.
  - A Telegram, voice or call turn reads each program as the plain line above,
    so those turns never copy the format. `recent_messages` does the same.
  - A line logged before this change holds only the plain line. An app turn
    reads it as "(A card was shown here; what it held is no longer in this
    history.)", not as "open Eve Link".
  - Program text counts toward the history's 12,000-character window, so a
    block or two pushes older lines out sooner.
- `busy` in `/api/link/messages` is false while a question waits for the
  owner, so the app does not show the "replying" dots under eve's question.
  A long poll also returns early when `busy` changes. While `busy` is true the
  page polls with `wait=2`, so the dots go away about 2 seconds after the turn
  ends.
- When the daemon stops, each open stream gets up to 0.5 s to write its
  `[DONE]` before its connection is closed.
- The 4000-character limit counts Unicode scalars on both sides (Python
  `len()`, Swift `unicodeScalars.count`).

## Using generated cards

Generated replies have a **Show text** button below the card. It opens selectable
text from the original reply; **Show card** returns to the same live card with
its inputs intact. Tables retain column labels beside each row value, and charts
retain category labels, series names, units and values. This is a static view of
supported display fields, not a transcript of live calculations or edited inputs.
It does not expose action payloads, field IDs, password input contents or program
source. Content outside the component guide may have only a partial text view.

Cards with inputs also have **Reset inputs**. This restores that card's original
defaults without sending a message. Form values survive message-list remounts in
the current page, with a bounded cache of the 100 most recently updated cards.
They are not saved to browser storage and do not survive a page reload. Each
message and block has its own state. Submitting a choice includes its current
form values in the existing conversation action. If Eve is already replying,
the card asks the owner to wait and tap again; rapid duplicate submissions are
also blocked. Opening a URL still uses the native link handler.

While a card streams, the page validates it against the same component catalog
as the renderer. A useful partial card can appear before the whole program
arrives. If a later chunk is malformed, the last usable card stays visible, with
streaming interactions disabled. Until there is a usable card, the page shows
“Building your card…”. A finished program must have a nonempty Card root, complete
syntax, resolved references and no catalog errors. Query and Mutation programs
have no tool provider in this host and use the fallback instead.

A failed final parse or reported renderer error shows a short notice and whatever
display text could be recovered, explicitly marked as potentially incomplete.
When nothing can be recovered, the notice suggests asking Eve to resend as
text. Adjacent prose, attachments and memory sources remain visible. Wide
content scrolls within the card at phone widths. Rendering diagnostics are
handled locally, without logging generated content or publishing observability.

`Web/src/GeneratedCard.tsx` hosts the card, `uiProgram.ts` checks its program and
extracts static text, and `cardActions.ts` guards outgoing choices. The component
wrapper stays mounted through streaming completion and text/card switches; only
an explicit reset restarts the renderer. Initial state is captured once per
mount, so stream updates do not reapply stale form defaults.

The phone app no longer builds or bundles this page (2026-11-17): `sh
ios/EveLink/build.sh` needs Xcode and xcodegen only. Node and pnpm are needed
for eve lite's page (`pnpm build:web`) and for the generators.

These changes apply the catalog, progressive rendering and fallback ideas in
[OpenUI's Intelligent UI analysis](https://www.openui.com/blog/how-chatgpt-intelligent-ui-works)
and the local-input/reset pattern in
[OpenIntelligentUI's interaction contract](https://github.com/CopilotKit/OpenIntelligentUI/blob/main/docs/interactive-answers.md).
Eve continues to use its installed OpenUI runtime. Model instructions and the
component reference are unchanged, so this change requires no new prompt eval.
The reply-selection eval below remains the record for the current prompt.

### Pictures in cards

Owner, 2026-10-13: "use images when u can, especially for like concerts, places and things like that and a
highquality one is available". A card shows a picture whenever a tool returned a real one and the subject has a look
(a concert or show, a place, venue, city, artist, team, dish, product or thing): one subject leads the Card with an
ImageBlock, several make a ListBlock with variant "image". The card reference (`gen-prompt.mjs` RULES) still allows
only an image URL from a tool result, the conversation or the owner, never an invented one.

- **Concerts and shows**: `events_search` returns each event's widest 16:9 Ticketmaster picture (`image`, at least
  640 px wide, https only).
- **Everything else**: `find_image(subject)` (`find_image.py`) makes one keyless call to Wikipedia's API and returns
  the page's original lead picture only when it is a JPEG, PNG or WebP of at least 800 x 400 (no logos or drawings),
  else `ok: false` and the card goes without. Its page title is outside words, so it taints the turn like a web search.
  `EVE_FIND_IMAGE=0` turns it off. The app loads the picture itself (`img-src https:` in the page's CSP).
- **News and books** (2026-10-16): owner, "on my phone app allow it to generate nice links (openui / images) so i
  can click onto news and browse". When a turn shows New York Times articles or best sellers (`nyt.py`, see
  [nyt.md](nyt.md)), the card rule in `gen-prompt.mjs` RULES asks for a ListBlock with variant "image": one ListItem
  per article or book, 5 to 8 of them, with the headline or title, a short subtitle ("Section · date"; a
  book: "author · weeks on the list"), the row's own `image` when it has one, and `@OpenUrl(url)` as the action. A tap
  opens the article in the NYT app when it is installed, otherwise in the in-app browser (`cardActions.ts` and `links.ts` hand the URL to the native
  `openURL`). One big story may lead with an ImageBlock instead. Every news or book list ends with a FollowUpBlock of
  two or three ways to keep browsing (more on the topic, another section, the most read). `APP_RULE` and `APP_LINE`
  name articles and books from a tool among the shapes that get a block. The reference's news example uses
  `example.com` links and picture and no person's name, so it offers no real-looking value to copy. Measured on
  2026-10-16 (gpt-6-luna, low): a new blind set of 20 messages turned 24 of 28 news replies into such a card, 15 of
  28 passing every check; see [nyt.md, Measured](nyt.md#measured-2026-10-16).
- **Voice is spoken, not drawn**: a call, voice mode or the Action Button is not an app turn, so it gets neither the
  card rules (`app_block`) nor `find_image`, and the app-only speed grading does not run; its prompt stays short.

## The card engine

Owner, 2026-11-16: "lets start by testing just json renderer for this week".

There are two card formats. The iPhone app draws one of them, json-render,
natively, and says so on every turn (`"cards": "json-render"` in the turn's
body; `link_chat.turn_engine`), so eve writes that format for the app whatever
the switch says. The switch on the Mac decides for a client that does not
say, which today is eve lite's page:

| `EVE_CARD_ENGINE` | What an app turn is told to write | What draws it |
|---|---|---|
| unset, or anything else (default) | an `openui-lang` block ([When a reply uses OpenUI](#when-a-reply-uses-openui)) | OpenUI's renderer (`GeneratedCard.tsx`) |
| `json-render` | a `json-render` block | [json-render](https://github.com/vercel-labs/json-render)'s renderer (`JsonCard.tsx`) |

**To set it:** add `EVE_CARD_ENGINE=json-render` to `~/.config/eve-bridge/env`
and restart the daemon. **To go back:** remove the line and restart. eve
lite's page draws both kinds of block whatever the switch says. An Eve Link
built before 2026-11-17 names no format and follows the switch.

**On the phone** the card is drawn by `EveCards`: json-render's Swift
renderer decides what is on the card, and each part is a SwiftUI view of
eve's (`Packages/EveCards/Sources/EveCardUI`), charts by Swift Charts. The
catalog it accepts (`card-catalog.json`) is generated from the web catalog,
and `pnpm check-swift-catalog` fails when it is stale. A card streams in as
its lines arrive and never goes backwards (`selectCard`). The rules below
(what a finished card requires, the one repair, the picture gradients, the
two actions) are the same in Swift, held by the parity fixtures.

**Staying on the newest json-render** (owner, 2026-11-17: "whenever the git
repo is updated our system should also be updated").
`sh tools/json_render_update.sh` reads the newest `vX.Y.Z` tag of
json-render's repository and compares it with the pin in
`Packages/EveCards/Package.swift`. When the tag is newer and npm has
`@json-render/core` and `@json-render/react` at that version, it raises every
pin (both Swift packages, `Web/package.json`, the two entries in
`pnpm-workspace.yaml`'s `minimumReleaseAgeExclude`) in a worktree of its own
(`../eve-json-render-update`, never the live checkout). There it runs
`pnpm install`, generates the card rules, the Swift catalog and the parity
cards again, and runs the web tests, the type check, the web build, the Swift
tests of `EveCards` and `EveChat`, the app's logic tests, the bridge's card
tests and an app build. All green and the iPhone reachable: it installs the
app, fast-forwards the live checkout and restarts the daemon, so the card
rules (Mac) and the renderer (phone) change together. Anything failing
changes nothing live, and eve says what failed (ntfy). `--dry-run` only
reports. `--verify [version]` runs every check and stops before the commit
and the install. `--schedule` runs it every night at 04:50 (LaunchAgent
`com.github.eve-bridge.json-render-update`, log
`~/Library/Logs/eve-json-render-update.log`); `--unschedule` stops it. It
never pushes. A change in the repository between two releases is not
followed: the Swift package and the npm packages exist per release.

**What changes with the switch, and what does not.** The decision of when to
write a card is the same sentence for both engines (`link_chat.JSON_APP_RULE`
is `APP_RULE` with the block's name and format changed, and a test holds them
to that), so a week on json-render differs from OpenUI in the engine alone.
The look is the same too: json-render decides what is on the card, and each
part is drawn with the same OpenUI React components and theme
(`jsonRegistry.tsx`).

**A json-render block** is a ```` ```json-render ```` fence holding one JSON
object per line. Each line is a JSON Patch "add": the first names the root,
and each one after adds one element (a component from eve's catalog, its
props and the keys of its children). The card fills in line by line as the
reply streams.

```json-render
{"op":"add","path":"/root","value":"card"}
{"op":"add","path":"/elements/card","value":{"type":"Card","props":{"title":"Tea or coffee"},"children":["table"]}}
{"op":"add","path":"/elements/table","value":{"type":"Table","props":{"columns":["Drink","Caffeine (mg)"],"rows":[["Tea",47],["Coffee",95]]},"children":[]}}
```

**The catalog** (`ios/EveLink/Web/src/jsonCatalog.ts`) is the whole set a
block may use: Card, Stack, Text, Callout, Table, Facts, List, Steps,
BarChart, LineChart, PieChart, Image, Tags, Buttons, Button, FollowUps, Tabs,
Accordion, TextInput, Select and Chips, and two actions. `ask` sends a
message to eve as the owner's next message (a Button's tap, with the form's
values when the card passes them); `open_url` opens a link. Both go through
the code OpenUI cards use (`cardActions.ts`), so the busy check, the
one-tap-at-a-time guard and the "User clicked" context are the same.

**A picture list with gaps** (owner, 2026-11-16: "just so it doesnt look
empty"). When a List asks for pictures and at least half its items have one,
an item with none gets a soft colour gradient in the picture's place, the
same one every time for the same title (`gradientFor` in `jsonRegistry.tsx`).
When fewer than half have a picture, the list is drawn numbered, with no
pictures. A picture whose link fails to load is not covered.

**What the app requires of a finished card** (`specProgram.ts`): every line
is a patch, the root is a Card with a child, every element is in the catalog
with props its component takes, and every child named is there. A card that
fails shows "This card couldn't be displayed" with the text it could read, as
an OpenUI card does. One repair is made: an element that no children list
names is shown at the end of the card rather than dropped (the brain wrote
it and forgot to hang it on the card; seen on the first live run).

**One repair on the Mac, before the card is sent** (`link_chat.repair_cards`,
2026-11-17). The brain sometimes ends a patch line one `}` short, and the
whole card then fails (1 card in 32 in the after-tool cases below). Where a
reply's text is read (`telegram.parse_response`), a line of a json-render
block that is not JSON only because its closing brackets are miscounted is
made JSON: the open ones are closed in order, or up to three extra ones at
the end are dropped. Nothing else is guessed. A line that ends inside a
string, has a closer of the wrong kind, or would still not be a patch stays
as written, and so does a block that is one whole JSON spec. The app, the
transcript and the next turn's history all hold the repaired line.

**Other turns.** Telegram, voice, calls and notifications read a json-render
block as the same one plain line as an OpenUI one (`strip_openui`). An app
turn's history shows the current engine's cards whole and a card the other
engine wrote as "(A card was shown here.)", so the brain is never shown a
second format to copy. One engine's instructions never name the other:
`tools/card_engine_check.py` reads the whole request both ways.

**The reference the brain reads** is `bridge/src/eve_bridge/link/json_render_prompt.txt`,
written by `pnpm gen-json-prompt` from the catalog (about 12,600 characters;
OpenUI's is about 18,700). The component and action lists are the library's
own text. The format, the rules and the six examples are eve's, because the
library's prompt is written for a page builder: it asks for sample data and
says to use no code fence. Every example is checked by the app's validator
before the file is written.

**Tools.**

- `pnpm validate-spec [file]` in `ios/EveLink/Web` checks a block as the app
  does; `--batch` reads a JSON array.
- `pnpm preview-cards` opens a page that draws a block holding every
  component, in light or dark, streams it, and lists what each tap sends.
  Paste any block into it.
- `uv run python tools/openui_eval.py --engine json-render` scores real app
  turns on this engine; `tools/card_eval_gate.py` runs the ten dev cases
  against a fixed bar.
- `uv run python tools/openui_eval.py --engine json-render --cases
  tests/fixtures/card_after_tool.json --repeat 8` runs the after-tool cases
  ([When a reply uses OpenUI](#when-a-reply-uses-openui), point 3): fifteen
  app turns at the instant grade, where a case's `results` hold what a tool
  answers (a saved web search, so nothing is searched), four that should be a
  card and eleven that should stay plain text. `--repeat` adds a line per
  case, because the form of a reply is a rate.

**Measured, 2026-11-16, gpt-6-luna, the ten dev cases** (six want a card,
four want plain text). These cases were read while the prompt was written,
so they show the engine works end to end and nothing about how often.

| Run | Cards on the six | Cards that validate | Blocks on the four plain |
|---|---|---|---|
| json-render, first | 4 of 6 | 4 of 4 | 0 |
| json-render, after two format rules and the repair above | 5 of 6 | 5 of 5 | 0 |
| OpenUI, same day | 5 of 6 | 5 of 5 | 0 |

In the first run one reply left its fence open and left two lists hanging on
no parent; the other miss, in both json-render runs, was a question back
where a card was wanted. The bar was 5 of 6. The app's script grew from
3,463 kB to 3,550 kB (1,002 to 1,030 kB gzipped).

**Not done.** Whether json-render is better than OpenUI for anything is not
measured: that takes a blind set, and the default stays OpenUI until one is
scored. Choosing an engine per reply (the owner's next idea: Jev picks) is
not built. json-render ships an experimental composer that has a decision
model, Jev by default, pick and arrange pre-made elements
(`experimental_composeSpec` in `@json-render/core`); it is not used here.

## When a reply uses OpenUI

Owner, 2026-10-08: "make sure it uses openui features when its good for it to
use". In the week before, 1 of 24 app replies used OpenUI.

**Why it rarely did.** Two things in the brain's instructions:

- The persona told every text turn, app turns included, to answer in "one to
  three short sentences, plain text, no markdown, no lists". GPT-6 models
  follow format rules literally, and OpenAI's GPT-6 guide says conflicting
  instructions make them stall or fall back. The app line said the opposite,
  and the persona came first. On the dev cases, the old prompt often put a
  plan or a list of dinners into one long sentence.
- The rule for when to use OpenUI was one sentence at the very start and one at
  the very end of a 54,241-character block, which was mostly component
  signatures and five large desktop-dashboard examples.

**What an app turn reads now.** Telegram, voice and call turns are unchanged.

1. In the persona, the texting style is replaced by `telegram.APP_STYLE`. It
   keeps the voice (warm, brief, no emoji, no dashes) and leaves the form of
   the reply to the app section (`telegram.app_instructions`).
2. At the end of the stable instructions, `link_chat.app_block()` adds three
   parts in this order:
   - `APP_RULE`: a two-way decision that leans to the card (owner,
     2026-11-17: "a bias towards json-renderer when possible"). Use one block
     when the answer has a shape the owner will scan: a comparison, options to
     pick from, steps, a plan or schedule, numbers for a chart, articles,
     books or headlines from a tool, a tap choice, or facts a tool just
     returned that are worth seeing at a glance (a stock or price quote, the
     weather, a score, a place, an event). Use one to three short plain
     sentences for talk: chat, greetings, thanks, feelings, a yes or no, a
     confirmation, a question back, or a single fact eve already knew. When
     either form would do, the card wins. Earlier replies never decide the
     form: the rule and what the owner asks for do. For a how-to or a plan,
     give the usual answer first and ask about a detail in one sentence after
     the block. The next app turn sees the block (see above), so the owner's
     answer can change it. It ends with one small, complete example reply
     (`APP_EXAMPLE`).
   - The openui-lang reference (`openui_prompt.txt`).
   - `APP_LINE`: a one-line reminder of the same decision.
3. After a tool's result, the round that writes the reply reads one more
   developer message, placed after the result (`telegram.with_after_tool`,
   `link_chat.APP_AFTER_TOOL`, and `JSON_APP_AFTER_TOOL` for the json-render
   engine): facts worth seeing at a glance go in one block, whatever form
   earlier replies took, unless the owner asked for plain text; a
   confirmation, a yes or no and chat stay plain. It is not added on a call,
   on a rundown, on a Telegram turn, in eve lite (not measured there), or to a
   round with no tool result.

   **Why it sits there** (2026-11-17). The rule alone did not hold once the
   conversation had plain answers in it: the instructions come before the
   history, and the model copied the form of its own earlier replies. Replayed
   against the chat's model at the instant grade, with web search answered by
   a saved result, a stock quote got a card 6 times in 6 on an empty history
   and 6 times in 12 after five plain quotes. The reminder repeated in the
   turn's note, before the owner's message, changed nothing (5 in 12). Placed after the
   tool's result it gave 32 cards in 32 (two stocks and the weather, with and
   without the plain history), while 43 of 44 turns that should stay plain did
   (thanks, a greeting, a known fact, feelings, a started task, a yes or no
   from a search, and "no card" asked outright; the one miss drew market
   hours as a card).

   The cases are in the repository (`tests/fixtures/card_after_tool.json`,
   run with `tools/openui_eval.py --repeat 8`; see
   [The card engine](#the-card-engine), Tools). Two runs of it on the code as
   committed: 64 cards in 64 where a card is wanted, and 173 of 176 plain
   where plain is wanted. All three misses are the yes or no from a search,
   drawn as a card. One of the 64 cards had a line one brace short, which is
   what `link_chat.repair_cards` now closes; in the run after it, every card
   passed the app's validator.

**The trimmed reference.** `ios/EveLink/Web/scripts/gen-prompt.mjs` builds
the reference from the library's own spec (`generateSystemPrompt`). It keeps
only the components that suit a phone chat (`CHAT_COMPONENTS`):

| Group | Components |
|---|---|
| Layout and text | Card, CardHeader, TextContent, Callout, Tabs, TabItem, Accordion, AccordionItem, ImageBlock |
| Data | Table, Col, EntityList, Tag, TagBlock |
| Lists | ListBlock, ListItem, Steps, StepsItem |
| Charts | BarChart, LineChart, PieChart, Series |
| Choices | Buttons, Button, FollowUpBlock, FollowUpItem, Icon |
| Forms | Form, FormControl, Input, Select, SelectItem, Chips, ChipItem |

- Every type in a kept signature that names a left-out component is removed
  from it. So Card's children list only kept components.
- Library notes and rules that name a left-out component are dropped. So are a
  few that do not fit eve: "generate realistic data", "always chart
  numbers", and a templated image host.
- Eight rules are added: use only facts you have, keep it phone-sized, which
  chart for what, Buttons for tap choices, pictures when a subject has a look,
  real URLs only for ImageBlock, news and books as an image list that opens
  each link, and Callout only for a warning.
- The library's examples are replaced by five small ones: steps, options with
  buttons, a chart from numbers the owner gave, a news list whose items open
  their articles, and a comparison table.
- The two syntax rules that show a placeholder component name now show real
  components.
- The app is on OpenUI Lang 1.0 (react-lang 1.0.1, react-ui 0.18.1). One
  action step goes bare, `Button("Go", @ToAssistant("Go"))`; several go in
  `Action([...])`. The examples use the bare form, as the library's own prompt
  does. The script stops with an error if the reference names any step other
  than `@ToAssistant` and `@OpenUrl`, a snake_case identifier or an action
  object, and it parses the ListBlock note's inline example.
- A few library notes speak of "the LLM" and "the user", and one uses an
  action name it never defines (`onSubmit`). Those are rewritten to name the
  owner and a defined action.
- A tap on `@ToAssistant(message, context)` sends the context along with the
  tap's text and the form values (`cardActions.ts`).
- A card whose Card statement is not named `root` still renders. OpenUI 1.0
  reports it as a `no-root` warning; the app and `validate.mjs` fail a card
  only on errors (`validate.mjs` lists warnings under `warnings`).
- Before writing, the script parses each example with the app's parser. It
  also stops with an error if the reference names a component it does not
  describe.
- `pnpm check-prompt` exits 1 when the committed file is stale.
- The app still renders every component of the library. The trim only
  changes what the brain is told.

**Cost, in characters.**

| | Before | After |
|---|---|---|
| `openui_prompt.txt` | 54,241 | 16,942 |
| The whole app block (rule, reference, reminder) | about 54,400 | 18,974 |
| An app turn's instructions, first round (dev eval) | 59,438 | about 24,100 |

The last figure is 23,927, measured in the dev eval, plus the 164 characters
the action-step and history fixes added to the block. An app turn's prompt is
now about 35,300 characters shorter, so it costs less
and is cached sooner. A Telegram turn did not change. Since then the picture
rule and the news-and-books rule with its example (2026-10-16) have grown the
reference to 18,601 characters and the whole app block to 20,708. An app turn's
instructions in the dev eval are now 28,758 characters (29,056 with the NYT key's
tools offered).

**Checking a program.** `node ios/EveLink/Web/scripts/validate.mjs`
(`pnpm validate`) parses an openui-lang program with the app's parser and
library (`createParser(openuiChatLibrary.toJSONSchema())`, as the Renderer
does). It exits 1 if the program:

- has no `root = Card(...)`,
- is cut off,
- uses a name it never defines, or
- has a validation error: an unknown component, a missing argument, an extra
  argument, or a wrong type.

Statements that nothing reaches are reported but do not fail it. With
`--batch`, it reads a JSON array of programs and prints a JSON array of
results. It reads stdin as a stream and lets stdout drain before it exits, so a
batch larger than the 64 KB pipe buffer works (`src/__tests__/validate.test.ts`
pipes 1 MB through it).

**Measuring it.** `bridge/tools/openui_eval.py` runs each case as a real app
turn and scores it by code:

- The inlet builds the request, with `_FROM_APP` set as `hear(app=…)` sets it.
  The reply is taken from `app_out`.
- Every tool call is refused, and Telegram is a recorder.
- The environment is made up: memory, records and web search are off, and
  only `OPENROUTER_API_KEY` is kept.
- `uses_ui`: the reply holds a complete fence or a bare `root =` program, read
  as `replyParts.ts` reads it.
- `parse_ok`: every program in the reply passes `validate.mjs`.
- It prints each case, then totals by label.
- The replies go to `--out` (or a temp file it names) before anything is
  scored. If the validator fails, the replies stay on disk and the error says
  how to score them again: `--rescore FILE`. After scoring, the file is
  written again with the scores.
- It imports only what existed at 25d2728, so a copy of the file scores an
  older checkout. Point `--validator` (or `$OPENUI_VALIDATOR`) at any
  `validate.mjs` that has its packages installed.

```sh
cd bridge
uv run python tools/openui_eval.py --cases tests/fixtures/openui_dev.json --arm after --out /tmp/after.json
```

The ten dev cases (`tests/fixtures/openui_dev.json`) were written before the
first run: six where the answer has a shape and four chat. On gpt-6-luna at
low effort, 2026-10-08:

| | Runs | Shaped cases with a block | Blocks that parse | Chat answered as plain text |
|---|---|---|---|---|
| Before (25d2728) | 5 | 17 of 30 | 15 of 17 | 20 of 20 |
| After | 4 | 22 of 24 | 22 of 22 | 16 of 16 |
| With the news-and-books rule (2026-10-16) | 4 | 22 of 24 | 22 of 22 | 16 of 16 |

- Before, the two blocks that failed to parse both used a BarChart variant
  that only LineChart takes.
- After, the two misses were both "how do I reset my wifi router". eve asked
  first whether it meant a restart or a factory reset, which erases settings.
- With the news-and-books rule, one miss was that same case, and one was a
  dinner list whose fence closed with a typo. A first wording that also added
  "a tool's articles" to the "In the app, a table... goes in the block"
  sentence made the router case worse: 4 of 16 runs drew a block, against 9 of
  16 without it and 5 of 8 with only the shape list changed. That sentence was
  left as it was.
- This dev set is small and its wording is easy. A blind set, kept apart, gives
  the verdict.


## Menu commands in plain words

eve's code words (Telegram's `/` menu) work in the app's chat in plain words (2026-10-08), which is why the app
has no `/` menu of its own (2026-10-10). The brain has one tool for
each command that did not have one: `spend_report`, `daily_rundown`, `claude_relay`, `codex_relay`,
`set_stealth`, `open_apps` and `pair_eve_link` (`menu_tools.py`). Each tool runs the same handler as the typed
command. So "what did you spend today", "hook me into claude" or "go quiet for a while" does what `/spend`,
`/claude_on` or `/stealth` does, with the same pickers. Concerts, games and shows by place and date go to
`events_search`, which asks Ticketmaster directly (`events.py`). That tool is offered while
`TICKETMASTER_API_KEY` is set ([events](events.md)). All of this is behind `EVE_MENU_TOOLS` (on by default since
the v4 blind tool-choice eval passed on 2026-10-09; `off` turns it off). With it on, a short block of tool-choice lines also rides
the instructions: a question about a capability, a "don't ..." and something already done are answered in words; a
reservation is `opentable_search`; a movie is `web_search` (theater) or the TV (home), or one short question.
`daily_rundown` hands the message to a read-only rundown turn, and `claude_relay` never starts a new Claude Code
session itself: it sends a button. Whatever the switch says, the taint gate asks the owner before any acting tool
that follows a read of outside text in the same turn (a **Check first** question in the app's chat). See
[Text eve through Telegram](stackchan/telegram.md) for each tool and the gate, and
[the toolset router](toolset-router.md#always-carried-toolsets) for why every turn carries them.
`bridge/tools/intent_eval.py` scores these choices as app turns, with production routing.

## Claude and Codex relay in the app

"claude on" typed in the app relays the owner's words to a Claude Code session, as it did in Telegram. The app
shows both sides: the owner's relayed line as theirs, and Claude's answers (transcript `who: "claude"`,
`kind: "relay"`) as eve's messages, `via: "other"` (`link_chat._row`). Until 2026-10-08 the app hid relay
lines because Telegram showed them; with Telegram app-only, Claude's answers were logged but shown nowhere.

A relayed photo keeps the history's note in its transcript line ("why is this [image attached]"). The app finds
its own bubble among the lines that come back by the words alone, so until 2026-10-09 every photo sent with the
relay on showed twice, the second copy with the note. `link_chat._row` now drops that note (`ATTACHED_NOTE`) from
an owner line that has attachments: the app draws the attachments themselves.

## Tests

`sh ios/EveLink/Tests/run.sh` checks the bridge on the Mac: the escaping of
JavaScript literals, each message the page can send and the ones it cannot,
that every navigation to a URL that is not `eveapp://chat` is refused, which
bundled files the scheme handler serves, the requests (with each grade), and
that SSE bytes come out whole and in order, and that `setInsets` gets numbers
only. `ATTACHMENTS_OK` covers the ids a turn may carry (and the ones it may
not), the upload request and its percent-encoded name, the daemon's upload
answer, and the JSON the page gets. In `ios/EveLink/Web`, `pnpm test` checks `setInsets` on the bridge and
the pinned-to-bottom rule (`insets.test.ts`). For Work (`WORK_CLIENT_OK`) it
checks the jobs and apps decoding, the status lines, the steps done, the four
action requests and their paths, the open URL refused off the tunnel, and the
failure words. `CONTROLS_OK` checks the controls listing (only what the Mac
has, Music first), the two requests, the lights choices, the colour hex both
ways, each card's answer (artwork only from Spotify's image host), the remote's
press queue (in order, d-pad taps coalesced, the newest volume wins), a
missing device's words, and Pika: its row, hold-to-drive (only the driving key's release stops, a press the Mac
ended stops beating), the two requests, and the video's JPEG splitter. `APP_REGISTRY_OK` checks the registry's
`apps` list (the Mac's order, native or generic sheet, Memory and Notes never rows, bad ids and repeats dropped, an
older Mac's legacy rows), the generic panel (the contract's example, read from
`bridge/tests/fixtures/app_panel_example.json` when the bridge has written it; unknown types, empty sliders and the
24-control cap), each control's body, the sheet's model (one press at a time, taken back on a failure, an answer
without controls keeping them) and the generic press request. In `bridge/`, `tests/test_link_code_words.py` checks that every base word is accepted
when typed in the app (`hear(app=...)`, with `test_telegram.py`'s menu checks) and that Telegram's menu is set
from `TelegramInlet.menu_commands`. `tests/test_link_chat.py` checks the
controls door: the link token, any Origin refused, an unknown control and a
missing device as 404, the body passed to the card's panel and its answer
passed back as it is, a refused body never reaching the panel, and a panel that
raises as a 500.

`bridge/tests/test_openui_eval.py` checks the OpenUI guidance:

- The app block's order and content.
- The texting style is swapped on app turns only, robot persona included.
- The rule, its example and the reference name only `CHAT_COMPONENTS`, and
  each of them has a signature.
- The examples parse with the app's parser.
- The shipped reference is what `gen-prompt.mjs` writes.
- The eval's reading of a reply (`uses_ui`) and its scoring by label.
- A case runs as an app turn with a fake model.

The parser tests are skipped when node or the web packages are missing.

`sendQueue.test.ts` checks sending while eve replies: an idle send starts at
once and never shows as queued; sends made during a reply wait in the order
sent and start one at a time; a send is never shown twice and never lost at
any step (it leaves the queue in the step that puts it in the thread); Stop
ends the reply and the next one goes, then the one after, and the rest of the
stopped reply, which eve finishes on the Mac first, comes after the queued
turn's reply, never inside it; a failed reply lets
the next one go, but after a stream cut while the page is hidden the next one
waits until it shows; sends wait for history; each keeps its attachments and
its own key; the snapshot React reads stays the same array until the queue
changes. It also renders the queued list: each send as the owner's bubble, in
order, marked Queued, its words escaped, a photo above it, and no `data-mid`
(Horizontal History cannot jump to a message that has not gone).

`attachments.test.ts` checks what the page takes from native and from history
(a thumbnail only as an inline JPEG or PNG), the turn's upload ids, an owner
line with only a photo, an expired photo shown as its name, and the ledger
claiming such a line. In `bridge/`, `tests/test_link_uploads.py` checks the
upload door (token, Origin, size cap, refused types), strict ids, the 24 h
expiry, the private folder, and that a photo reaches the brain as an image and
a PDF and a text file as the file and its words, with the Claude relay given
the saved paths.

`reactions.test.ts` checks `sanitizeReaction` (the receipts pass; words,
markup, spaces and long strings do not), the store (a set replaces the old
one, an unchanged set re-renders nothing, a bad `rid` or an eve row is
ignored), that a message sent from the page is linked to its `client_id`, and
the badge's markup. In `bridge/`, `tests/test_link_reactions.py` checks the
store (one reaction per message, replace and clear, an unknown id refused, the
file and its junk), that an app receipt never reaches Telegram, that an app id
is never a reply link, that a star and a note-taking start from the app end
the turn with the reaction and one model call, that 👀 sits on an app photo
while eve reads it and goes after, that Telegram's path is unchanged, and
that a reaction wakes the long poll.
eve's pictures and files: `bridge/tests/test_app_media.py` checks
`take_photo` with Telegram on and muted (the Bot API still called, the
notifier's `sendPhoto`, the app's media line before the reply, its thumbnail,
the full-size bytes, and that the line is not in the model's history), an app turn's
photo (words only in the stream, the picture once, in order), a screenshot kept
before its file is deleted, `send_file` (a PDF), a zip kept as a `file`, a file
over 20 MB as a line naming it, a built app's picture with its buttons, a
Telegram failure raised only when the app has no copy, nothing kept without a
link door, and `GET /api/link/file/<id>` (token, Origin, method, 32-hex ids
only, path climbing, expiry, and the type and disposition: inline for a photo
or PDF, a download otherwise, HTML and SVG as `application/octet-stream`),
eve's own cap (the oldest copy makes room, an owner upload is never refused
for them), a `media` line leaving the quiet clock alone, and a source scan
that no Bot API media send in `telegram.py` bypasses `_send_media`.
`media.test.ts` checks the page side: a media line as its own message with its
attachments, never merged, held during a turn and placed before the streamed
reply without being claimed, back-to-back turns (a late picture of the turn
before goes after the new reply, the new turn's own before it), a `file` kind, an expired one
not openable, the open request, and the left-aligned buttons.
`OPEN_ATTACHMENT_OK` (`Tests/run.sh`) checks the page's open message, the
file request, and the safe local name.

Sources: `bridge/tests/test_memory_sources.py` checks a search result and a read
as sources (each kind, the caps, no repeats, a failure as nothing), that a turn
which called `memory_search` writes `src` on its reply and the next turn writes
none, that every model request is the same bytes with the feature switched off,
forget taking a quoted source and a forgotten reply's sources, and the app row
(`sources` on eve rows only, sanitized). `sources.test.ts` checks
`sanitizeSources`, mapping (an owner row has none, a merged line adds to its
bubble, a reload replaces), a claimed copy handing its sources to the streamed
reply, a late copy of the turn before handing them to that turn's reply and not
the one streaming (`replyAfter`), and the folded and open markup with a
source's words escaped.

## Left out

- The Stop button stops the stream on the phone. It does not stop eve: the
  daemon has no cancel for a turn. The full reply is in the history.
- A queued message cannot be edited or taken back before it goes. The queue
  is in memory: if the app is ended before they go, the messages still queued
  are lost (their words were never sent).
- The native chat has no syntax colouring or copy button on code, selects
  text a block at a time, and shows a card in the older OpenUI format as one
  line rather than drawing it.
- No voice notes from the composer, and no camera in the "+" menu.
- Work cannot answer a chief's question; answer it in the chat.
- No Apple push notifications (a free personal team cannot use them). eve
  notifies through the ntfy app instead: see [notifications.md](notifications.md).
  The reply itself shows in the chat when the app opens.
- The page's own text size follows the system text style the page uses. The
  app does not pass the Dynamic Type size to the page.

## eve lite: the same chat in a browser

[eve lite](lite.md) has no iPhone app. The chat page above runs in a browser instead, served
by the Mac (`lite_web.py`): on the Mac at `http://localhost:48780`, and on a phone or laptop on
the same Wi-Fi at `https://<the Mac's name>.local:48781`, or the Mac's address on that port. The
page's own files (`App.tsx`,
`nativeBridge.ts`, `llm.ts`, `storage.ts`, `sync.ts`) are unchanged; a second build entry
(`ios/EveLink/Web/src/web/`, [its source map](../ios/EveLink/Web/README.md#eve-lites-web-app-srcweb))
plays the parts the app's native code plays.

**The bridge.** `createBridge(webPost)` stands in for the app, and `host.ts` answers the same
messages the app does:

| Page message | What the browser does |
|---|---|
| `turn` | `POST /api/link/turn` with `{text, client_id, grade, attachments?}` on the transport below; the SSE text goes to `onChunk`, then `onDone` or `onError` |
| `messages` | `GET /api/link/messages?after&wait`, then `onMessages` |
| `cancel` | Cancels the request: a `cancel` frame on the link, or the fetch aborted |
| `openURL` | An http(s) link in a new tab, with no opener and no referrer; `mailto:`, `tel:` and `sms:` to the system |
| `openAttachment` | A photo full size in the page, with Save; a PDF in a new tab; any other file downloads |
| `haptic` | `navigator.vibrate`, where the browser has it |
| `ready` | The composer may send; the shell's insets reach the page |

**The shell** draws what is native in the app, outside `App.tsx`: a top bar (Settings at left,
"eve" and, while it matters, how chat reaches the Mac, and the voice button at right), and the
composer ("Ask eve", **+** for up to 4 photos or files, a Think toggle, and send, which is stop
while eve answers and there is nothing it can send; words sent while eve answers queue, as in the app:
see [Sending while eve replies](#sending-while-eve-replies)). Think sends the grade `think`, otherwise `auto`. A photo goes as a JPEG of at most
2048 px on its long side, as the app sends it; a HEIC or AVIF photo is converted in the browser
when the browser can read it, since the daemon refuses HEIC. Each file is uploaded first, then
the words go to the page with `window.eveNative.send`, as in the app.

**The transport** (`transport.ts`). The daemon side is the unchanged `LinkChat.serve`, reached
two ways:

- **The `link` DataChannel** (`framing.ts`, `linkChannel.ts`; on the Mac, `lite_rtc.LinkChannel`)
  carries the `/api/link` HTTP as messages. The page sends
  `{"t":"req","id":n,"m":"GET|POST","p":"/api/link/turn|/api/link/messages","q":…,"h":{…},"b":…}`
  and `{"t":"cancel","id":n}`. The Mac answers `{"t":"head","id":n,"s":<status>,"h":{…}}`, then
  binary frames (the id as 4 bytes big-endian, then at most 16,384 bytes of the body, de-chunked),
  then `{"t":"end","id":n}`, or `{"t":"err","id":n}` when the answer broke off. Only `turn` and
  `messages` pass; any other path is a 404 there. A request's body is at most 60,000 bytes (an SCTP
  message is at most 64 KiB), and at most 8 requests run at once on a channel; a request past either
  goes over HTTPS. The Mac drops the page's `Origin` (`LinkChat` refuses any) and adds
  `Authorization: Bearer <the peer's own secret>`. A request's body reaches `LinkChat` with no end of
  file until a cancel or a closed channel, because `LinkChat` reads end of file as the client hanging
  up.
- **HTTPS** (or loopback HTTP on the Mac): `/api/web/link/{turn,messages,upload,file/<id>}`, behind
  the device cookie. The door removes `Origin` and the cookie and passes the request to `LinkChat.serve`
  with a nonce of the daemon's own as its Bearer token. Every other `/api/web/link/` path, and the
  app's jobs, apps, controls, streams, today, updates, location and sessions routes, are a 404 at the
  door. The iOS app's rule stays: any `Origin` on `/api/link` itself is refused.

The Mac's own page always uses loopback. A phone uses the link: when the page opens it waits up to
4 seconds for it, then chats over HTTPS and keeps trying WebRTC, 5 to 60 seconds apart, and new
requests go back to the link once it opens. A request already on HTTPS finishes there. A turn whose
link drops mid-reply carries on over HTTPS once, within 5 minutes of its start: the same `client_id`
joins the same turn (the daemon hears a `client_id` once), and the events the page already showed
are skipped (`sse.ts`). When the page shows again after the phone froze it, a link that does not
answer a probe within 2.5 seconds is taken as dead, and WebRTC is tried again at once. A hidden page
makes no new offer: the Mac keeps one link per device, and two tabs would close each other's.

**What the daemon does differently** in eve lite: an app turn's block names eve's web app, not the
iPhone app (`telegram.lite_app_block`); a line that no stream reads stays in the transcript, where the
page's long poll finds it, because nothing reaches Telegram or ntfy; and the page keeps its streams
while it is in the background, since nothing else would carry the rest of a reply.

**What the browser cannot do:** no Updates, Apps or Work tabs; no notifications while the page is
closed (eve's next answer is in the chat when it opens); no Action Button, Live Activities or widget;
no voice notes from the composer; and nothing away from the home network. iOS freezes a page in the
background, so a phone's link drops while it is away and comes back as above.
