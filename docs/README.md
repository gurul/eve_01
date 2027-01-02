# The guides

Each line is one guide to how eve works now. Finished work is in [history](history/README.md).
Setting eve up starts in the [README](../README.md#get-started); an agent starts in
[AGENTS.md](../AGENTS.md).

## Start here

- [Set up eve](setup.md): the Mac, the iPhone, your apps and your devices, with a check after each step.
- [What eve does, feature by feature](features.md): every feature, its switch and its default.
- [System design](system-design.md): diagrams and components.
- [Where the code lives](code-layout.md): folders and packages.
- [Development](development.md): tests, evals and checks.
- [What leaves the Mac, and what is kept on it](data-and-privacy.md)
- [Model keys and models](openrouter.md): which model does which job, on whose key.
- [Setup issues](SETUP-ISSUES.md): silent failures seen on a clean machine, with evidence.
- [The weekly refresh](refresh.md): sign-ins and app signing that expire.
- [Ethos](ethos.md): why eve is built this way.

## On the iPhone

- [Hold to talk and the Action Button](action-button.md): also pairing the phone.
- [The app's chat](app-chat.md): how it is drawn, cards, pictures, Horizontal History.
- [Voice mode](voice-mode.md): the face, captions and expressions.
- [Updates](updates.md): suggestions of what to act on.
- [Work sessions](work-sessions.md): the Mac's Claude Code sessions, from the phone.
- [Home-screen widget](widget.md)
- [Notifications](notifications.md), through ntfy.
- [Phone location](phone-location.md), [places](places.md) and [movement](movement.md): where you are, where you go, and the day's path.
- [Screen live](screen-live.md): the Mac's screen while a task runs.
- [The Mini App](stackchan/miniapp.md): apps eve builds for you, and calls from Telegram.

## Chat and voice

- [Telegram](stackchan/telegram.md): the chat brain, everything you can text, and the consent rules.
- ["hey eve"](stackchan/voice.md): the wake word, the spoken conversation, room notes.
- [Small talk](small-talk.md): short greetings answered by a small model.
- [Muse](muse.md): handing the chat to Meta's Muse on a Raspberry Pi.
- [Google Meet](stackchan/meet.md): eve sits in and takes notes.
- [What eve remembers](stackchan/memory.md): transcripts, the nightly dream, forgetting.
- [The second brain](stackchan/second-brain.md): your Markdown notes vault.
- [Watches](stackchan/watch.md): prices, stocks and tickets.
- [Lessons](learning.md): the whiteboard tutor.

## Tasks on the Mac and the web

- [Routing](stackchan/routing.md): what carries a request, and the browser lanes.
- [Codex Computer Use](codex-computer-use/README.md): what drives the Mac's apps.
- [Polar](polar.md): the browser eve's web tasks use.
- [Bot checks](bot-checks.md): what the browser lane does when a site asks whether it is a person.
- [Browser intent](browser-intent.md): what a browser request asks for.
- [The vault](vault.md): passwords, cards and 2FA codes no model sees.
- [WebMCP probe](webmcp.md): a measurement, not a feature.
- [Claude Code integration](stackchan/claude-code-integration.md) and [talking to a running session](claude-peer.md)
- [Monid](monid.md): the web search's last resort.

## Accounts and lookups

- [Connected accounts](apps.md): Google, GitHub, Maps, Wispr Flow, and Composio for the rest.
- [Sharing a file](share.md)
- [AgentCard](agentcard.md): shopping, with your approval of the cart.
- [OpenTable](opentable.md): open tables; it books nothing.
- [Events](events.md): Ticketmaster.
- [Canvas](stackchan/canvas.md): your school's courses.
- [The New York Times](nyt.md), [research papers](science-search.md), and [U.S. government sources](america.md)
- [Repos](repos.md): questions about your code.
- [Debrief](debrief.md): your Claude Code sessions' notes.

## Apps and devices

- [Adding an app](adding-an-app.md)
- [Lights](lights.md), [Spotify](spotify.md), [Fire TV](firetv.md), [OBSBOT camera](obsbot.md), [Pika the robot car](pika.md)
- [Voice PE](voice-pe.md): the desk button, dial and speaker.
- The StackChan robot: [build and protocol](stackchan/build.md), [what the board can do](stackchan/capabilities.md), [seeing and following](stackchan/vision.md), [personality](stackchan/personality.md), [firmware design](../DESIGN.md), [reference repositories](stackchan/repos.md)
- [The Mac app and desktop widget](stackchan/widget.md)
- Eye expressions: [controls and measurements](stackchan/laya-expressions/README.md), [tuning study](stackchan/laya-emotion/README.md)

## eve lite

- [eve lite](lite.md): eve in a browser, with one install line and two sign-ins.

## Inside the daemon

- [The daemon's reference](../bridge/README.md): hooks and permissions, the audit log, the diary, the commands.
- [The Rust hooks](rust.md)
- [Toolset router](toolset-router.md) and [app router](app-router.md)
- [Turn ledger](turn-ledger.md): where a turn's seconds go.
- [Spending](stackchan/spending.md): what eve costs.
- [Memory bus](memory-bus.md): events other programs can read.
- [Optimization review](optimization-review.md)
- [Telegram Bot API notes](stackchan/telegram-bot-api.md), and [Telegram's own pages, copied](reference/telegram/bot-api.md)

## Evaluations and recorded evidence

- `evals/`: the pass bars set before each blind test, and the verdicts.
- `contracts/`: data shapes that tests check.

## Films

- [The launch video](launch-video/SCRIPT.md) and [the engineering video](engineering-video/README.md), as made in September 2026.
