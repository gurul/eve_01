# Bot checks (challenge pages)

A Chrome driven by a program is an automated Chrome, so some sites answer with a bot check
instead of the page. The browser lane recognises one on every look at the page
(`browser_lane.browser_blocker`, ported from LayaBrowse, MIT):

- the path starts with `/splashui/challenge`;
- Google's `/sorry/` page, on a Google host only (`/sorry/` alone is an ordinary path);
- the title is "Just a moment", "Access denied", "Robot check", "Pardon our
  interruption" or "Attention Required! | Cloudflare";
- Cloudflare's "checking your browser" or "needs to review the security of your
  connection" in the first 500 characters of the page.

Two kinds behave differently. Cloudflare's "Just a moment" title and its "checking your
browser" / "review the security of your connection" text are a JavaScript check that
usually clears itself in about five seconds, so the lane looks again every second
(`CHALLENGE_POLL_SECS`) for at most eight (`CHALLENGE_SETTLE_SECS`) before it blocks,
and it does not wait twice on the same URL. Every other check (the challenge path,
Google's `/sorry/`, "Access denied", "Attention Required! | Cloudflare") blocks at
once. Tests: `bridge/tests/test_challenge_settle.py`.

On a bot check that stays up, the lane stops and touches nothing. Every click, type, key press and
vault fill is refused (`refused: blocked:`), a plan ends with status `blocked` (reason
`browser_challenge`) before step 1 or as soon as a step lands on one, and the page
text is not waited for. The task is **not** handed on to Codex or the screenshot
planner, because they would try to solve the check. eve says one line that names the
site only, never the path or query:

> google.com is showing a bot check, so I stopped: I can't get past it myself. Open
> google.com in Chrome, finish the check, then ask me again.

An ordinary page whose title or text only mentions these words (an AWS page about
"Access Denied" errors, a search for "sorry") is not a bot check. Tests:
`bridge/tests/test_browser_challenge.py`.
