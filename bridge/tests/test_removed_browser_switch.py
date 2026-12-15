"""An env file may still say EVE_BROWSER_STEEL=1, a browser removed on 2026-12-15. It must change nothing: above all,
Meet joins from eve's own Chrome when that is the one the owner chose, never from the owner's."""

from __future__ import annotations

from eve_bridge.computer import browser_lane


def test_a_leftover_steel_switch_changes_nothing() -> None:
    chosen = {"EVE_BROWSER_OWN": "1", "EVE_BROWSER_ATTACH": "1"}
    assert browser_lane.configured({**chosen, "EVE_BROWSER_STEEL": "1"}) == browser_lane.configured(chosen)
    assert browser_lane.configured(chosen).own
    assert not browser_lane.configured({"EVE_BROWSER_STEEL": "1"}).attach       # and it turns no lane on by itself
