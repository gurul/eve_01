"""EVE_MENU_TOOLS widens the wording of the chief's jobs_list, and only when it is on."""

from __future__ import annotations

import pytest

from eve_bridge.chief import chief


@pytest.mark.parametrize(("switch", "wording"), [("off", "JOBS_LIST_NARROW"), ("on", "JOBS_LIST_WIDE")])
def test_the_switch_picks_the_jobs_list_wording(monkeypatch: pytest.MonkeyPatch, switch: str, wording: str) -> None:
    monkeypatch.setenv("EVE_MENU_TOOLS", switch)
    jobs = next(t for t in chief.tools(chief.LIVE) if t["name"] == "jobs_list")
    assert jobs["description"] == getattr(chief, wording)
    assert chief.JOBS_LIST_NARROW != chief.JOBS_LIST_WIDE
