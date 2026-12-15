"""The chief's cards as the app's Work view shows them (link_chat.py's ``/api/link/jobs``): the list, what each card
needs from the owner and which buttons it has, and the finished cards the owner removed.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Collection

from ..core import files

log = logging.getLogger(__name__)

HIDDEN_JOBS_FILE = "~/.config/eve-bridge/chat/hidden-jobs.json"   # the finished cards the owner removed from Work
FINISHED_SHOWN = 20                   # done cards listed after the open ones (a dropped one never is)


# ---- the chief's cards, for the Work view ------------------------------------------------------------------

_RUNNING = {"research": "Researching", "assess": "Weighing the options", "act": "Doing it", "watch": "Watching"}
_WAITING = {"go": "Waiting on your Go", "budget": "Waiting on a budget raise", "question": "Waiting on your answer",
            "mac_slot": "Waiting for the Mac"}


def _go_ready(card: Any) -> bool:
    """A Go would approve something now (Chief.approve's own conditions): the first queued one-way step, every
    step before it done, no yes on it yet."""
    phase = next((p for p in card.phases if p.status == "queued" and p.door == "one_way"), None)
    return (phase is not None and phase.approval is None
            and all(p.status == "ok" for p in card.phases if p.n < phase.n))


def job_needs_you(chief: Any, card: Any) -> bool:
    """The owner's move: a Go, a budget, an answer, a receipt not confirmed, or an act that may have happened."""
    if card.terminal:
        return False
    return ((card.status == "waiting" and card.waiting_for in ("go", "budget", "question"))
            or card.status == "unverified" or chief._doubtful(card) is not None)


def job_actions(chief: Any, card: Any) -> list[str]:
    """The subset of JOB_ACTIONS that does something to this card now, the way Chief.choices picks its buttons."""
    if card.terminal:
        return ["hide"]
    out = []
    if chief._doubtful(card) is not None:
        # the act may already have happened: never a one-tap Go (that would run it twice), only the answer
        # Telegram's buttons ask for (Chief.choices), or a drop
        return ["happened", "didnt", "drop"]
    if _go_ready(card):
        out.append("go")
    if card.status == "unverified" or card.kind == "commitment":
        out.append("done")
    if card.status != "unverified":
        out.append("drop")
    if card.status == "waiting" and card.waiting_for == "budget":
        out.append("raise")
    return out


def job_line(chief: Any, card: Any) -> str:
    """One muted status line, composed by code: "Waiting on your Go", "Researching", "Done"."""
    if card.status == "done":
        return "Done"
    if card.status == "dropped":
        return "Dropped"
    if card.status == "unverified":
        return "Not confirmed: did it go through?"
    if chief._doubtful(card) is not None:
        return "May have happened: check"
    if card.status == "waiting":
        return _WAITING.get(card.waiting_for or "", "Waiting")
    if card.status == "proposed":
        return "Proposed"
    running = next((p for p in card.phases if p.status == "running"), None)
    if running is not None:
        return _RUNNING.get(running.do, "Working")
    if card.kind == "commitment" and card.cue is not None and card.cue.at:
        return f"Reminder {card.cue.at}"
    return "Up next" if any(p.status == "queued" for p in card.phases) else "Working"


def job_entry(chief: Any, card: Any) -> dict[str, Any]:
    """One card for ``GET /api/link/jobs``: ``Chief._as_data`` and what the app needs to draw and act on it."""
    return {**chief._as_data(card), "rev": card.rev, "updated": card.updated, "line": job_line(chief, card),
            "steps": len(card.phases), "steps_done": sum(1 for p in card.phases if p.status == "ok"),
            "needs_you": job_needs_you(chief, card), "actions": job_actions(chief, card)}


def list_jobs(chief: Any, hidden: Collection[str] = ()) -> dict[str, Any]:
    """Open cards first (the ones that need the owner first, then the newest), then the last ``FINISHED_SHOWN``
    done, newest first, without the ones the owner removed (``hidden``); ``needs_you`` counts the cards that
    need the owner. A dropped card is never listed (owner, 2026-10-26: "I don't need to see Dropped jobs"): the
    chief's ledger keeps it, and every reader of this list (the Work tab, the widget's Today, Updates) skips it."""
    cards = chief.ledger.all()
    open_ = [job_entry(chief, c) for c in cards if not c.terminal]
    open_.sort(key=lambda j: (not j["needs_you"], -j["updated"]))
    finished = sorted((c for c in cards if c.status == "done" and c.id not in hidden), key=lambda c: c.updated,
                      reverse=True)[:FINISHED_SHOWN]
    return {"jobs": open_ + [job_entry(chief, c) for c in finished],
            "needs_you": sum(1 for j in open_ if j["needs_you"])}


class HiddenJobs:
    """The finished cards' ids the owner removed from the Work list, kept in one small file (0600, its folder
    0700). Card ids are never reused (chief_card.Card.id), so an id alone names its card for good. A file that
    cannot be read is an empty list: every finished card shows again, nothing is lost."""

    def __init__(self, path: str | Path = HIDDEN_JOBS_FILE) -> None:
        self.path = Path(path).expanduser()
        self.ids: set[str] = set()
        try:
            got = json.loads(self.path.read_text(encoding="utf-8"))
            self.ids = {i for i in got.get("hidden", []) if isinstance(i, str)}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError) as e:
            log.warning("link chat: the hidden jobs could not be read (%s); all are shown", type(e).__name__)

    def add(self, cid: str) -> None:
        self.ids.add(cid)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        files.write_text(self.path, json.dumps({"hidden": sorted(self.ids)}))
