# The chief of staff

Built on 2026-09-29, removed on 2026-12-15 at the owner's request.

It turned work with several steps into a **card** with a stated outcome, a budget and checks, asked for a Go
before anything it could not undo, and marked a card done only when its checks found evidence. It also held
reminders without a calendar event ("remind me Thursday to ..."), kept lessons from failed steps, and had a
replanner that ran in shadow after failing its blind eval.

**Why it went.** It was about 5,000 lines with its own loop, words, buttons, app section and tests, and in eleven
weeks it held three cards on the owner's Mac: two dropped, one reminder done, none open at the end.

**What went with it:** the `take_on`, `jobs_list` and `close_card` tools; `/jobs` and the card words ("go c12");
`EVE_CHIEF` and the other `EVE_CHIEF_*` switches, which now do nothing; `/api/link/jobs*` (a 404); the Jobs section
in the app's Work tab, the dot on its menu button and the jobs on the widget; the jobs in Updates.

**What does that work now.** A task on the Mac is `start_task`, one thing at a time. A price, stock or ticket to wait
for is a [watch](../stackchan/watch.md). A reminder with a time becomes a calendar event when a calendar is connected.
eve has no reminder of its own.

**Files left behind.** `~/.config/eve-bridge/chief/` is neither read nor deleted. Delete the folder when you do not
want the old cards.

The full design, its evals and the code are in git: `git show 44eacfc:docs/stackchan/chief.md`.
