"""The card engine switch (EVE_CARD_ENGINE, 2026-11-16): which format an app turn is told to write, that one engine's
instructions never name the other's, what each kind of turn's history shows of a card, eve lite's wording, and
tools/openui_eval.py's reading of a json-render reply. No network. The tests that run the app's own validator
(ios/EveLink/Web/scripts/validate-spec.mjs) are skipped when node or the web packages are not installed."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from test_telegram import CFG

from eve_bridge.chat import model_call, prompts, telegram
from eve_bridge.link import link_cards, link_chat

BRIDGE = Path(__file__).resolve().parents[1]
WEB = BRIDGE.parent / "ios" / "EveLink" / "Web"
TOOL = BRIDGE / "tools" / "openui_eval.py"
VALIDATOR = WEB / "scripts" / "validate-spec.mjs"
GEN = WEB / "scripts" / "gen-json-prompt.mjs"
CAN_PARSE = shutil.which("node") is not None and (WEB / "node_modules" / "@json-render" / "core").exists()
needs_parser = pytest.mark.skipif(not CAN_PARSE, reason="node or the web packages (pnpm install) are missing")

SPEC = ('{"op":"add","path":"/root","value":"card"}\n'
        '{"op":"add","path":"/elements/card","value":{"type":"Card","props":{},"children":["t"]}}\n'
        '{"op":"add","path":"/elements/t","value":{"type":"Text","props":{"text":"x"},"children":[]}}')
JSON_REPLY = f"Here it is.\n\n```json-render\n{SPEC}\n```\n\nAnything else?"
OPENUI_REPLY = "Here it is.\n\n```openui-lang\nroot = Card([t])\nt = TextContent(\"x\")\n```\n\nAnything else?"


@pytest.fixture(autouse=True)
def engine_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(link_cards.CARD_ENGINE_ENV, raising=False)
    monkeypatch.delenv("EVE_PROFILE", raising=False)


@pytest.fixture
def ev(monkeypatch: pytest.MonkeyPatch) -> Any:
    spec = importlib.util.spec_from_file_location("openui_eval", TOOL)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "openui_eval", mod)
    spec.loader.exec_module(mod)
    return mod


def fenced(text: str) -> list[str]:
    return re.findall(r"```json-render\n(.*?)\n```", text, re.DOTALL)


# ---- the switch ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("value", "engine"), [
    (None, "openui"), ("", "openui"), ("openui", "openui"), ("0", "openui"), ("anything", "openui"),
    ("json-render", "json-render"), ("JSON-Render", "json-render"), (" json_render ", "json-render"),
    ("jsonrender", "json-render"),
])
def test_only_the_json_render_values_leave_the_default(value: Any, engine: str) -> None:
    env = {} if value is None else {link_cards.CARD_ENGINE_ENV: value}
    assert link_cards.card_engine(env) == engine


def test_the_switch_is_read_from_the_process_environment_on_every_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    assert link_cards.app_block().startswith(link_cards.APP_RULE)
    monkeypatch.setenv(link_cards.CARD_ENGINE_ENV, "json-render")
    assert link_cards.app_block().startswith(link_cards.JSON_APP_RULE)
    monkeypatch.delenv(link_cards.CARD_ENGINE_ENV)
    assert link_cards.app_block().startswith(link_cards.APP_RULE)


# ---- the app block ------------------------------------------------------------------------------------------

def test_each_engines_block_is_its_rule_its_reference_and_its_reminder() -> None:
    guide = link_cards.JSON_PROMPT_PATH.read_text(encoding="utf-8").strip()
    assert guide, "json_render_prompt.txt is missing: run pnpm gen-json-prompt in ios/EveLink/Web"
    block = link_cards.app_block(engine="json-render")
    assert block == link_cards.JSON_APP_RULE + "\n\n" + guide + "\n\n" + link_cards.JSON_APP_LINE
    assert link_cards.JSON_APP_EXAMPLE in block and len(fenced(link_cards.JSON_APP_EXAMPLE)) == 1
    openui = link_cards.app_block(engine="openui")
    assert openui == link_cards.app_block() and openui.startswith(link_cards.APP_RULE)


def test_the_line_after_a_tools_result_is_one_sentence_pair_with_only_the_block_changed(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Each engine's line names its own block and nothing of the other's (the presence shows the search can find
    the name); the engine is the turn's, read when asked."""
    openui, js = link_cards.APP_AFTER_TOOL, link_cards.JSON_APP_AFTER_TOOL
    assert js == openui.replace("one openui-lang block", "one json-render block") and js != openui
    assert "openui-lang" in openui and "json-render" not in openui
    assert "json-render" in js and "openui" not in js.lower()
    assert link_cards.app_after_tool("openui") == openui and link_cards.app_after_tool("json-render") == js
    assert link_cards.app_after_tool() == openui
    monkeypatch.setenv(link_cards.CARD_ENGINE_ENV, "json-render")
    assert link_cards.app_after_tool() == js
    monkeypatch.delenv(link_cards.CARD_ENGINE_ENV)
    with link_cards.drawing("json-render"):                 # the engine the turn's client named
        assert link_cards.app_after_tool() == js
    for line in (openui, js):
        assert len(line) < 400 and "Eve Link" not in line  # short, and no app's name for eve lite to swap


def test_one_engines_block_never_names_the_other() -> None:
    """Both ways, so each absence sits beside the presence that shows the search can find the name."""
    json_block = link_cards.app_block(engine="json-render").lower()
    openui_block = link_cards.app_block(engine="openui").lower()
    assert "```json-render" in json_block and "openui" not in json_block
    assert "```openui-lang" in openui_block and "json-render" not in openui_block


def test_the_json_render_rule_is_the_openui_rule_with_only_the_block_changed() -> None:
    """A week on this engine differs from OpenUI in the engine alone: the two-way decision reads the same."""
    def decision(rule: str) -> str:
        return rule[rule.index("Before you write"):rule.index("The block:")]

    assert decision(link_cards.JSON_APP_RULE) == decision(link_cards.APP_RULE).replace(
        "an openui-lang block", "a json-render block").replace("the openui-lang block", "the json-render block")
    assert link_cards.JSON_APP_LINE == link_cards.APP_LINE.replace("one openui-lang block", "one json-render block")


def test_a_missing_reference_means_no_block_at_all(tmp_path: Path) -> None:
    assert link_cards.app_block(tmp_path / "absent.txt", engine="json-render") == ""


@needs_parser
def test_every_block_the_brain_is_shown_passes_the_apps_validator() -> None:
    guide = link_cards.JSON_PROMPT_PATH.read_text(encoding="utf-8")
    blocks = fenced(link_cards.JSON_APP_EXAMPLE) + fenced(guide)
    assert len(blocks) >= 6
    run = subprocess.run(["node", str(VALIDATOR), "--batch"], input=json.dumps(blocks + ["not a block"]),
                         capture_output=True, text=True, timeout=120)
    results = json.loads(run.stdout)
    assert [r["ok"] for r in results] == [True] * len(blocks) + [False], results     # the last is the control
    assert all(r["root"] == "Card" and r["adopted"] == [] for r in results[:-1])


@needs_parser
def test_the_committed_reference_is_what_the_catalog_generates() -> None:
    run = subprocess.run(["node", str(GEN), "--check"], capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr or run.stdout


# ---- a patch line with miscounted closing brackets -----------------------------------------------------------

ROOT_LINE = '{"op":"add","path":"/root","value":"card"}'
CARD_LINE = ('{"op":"add","path":"/elements/card","value":{"type":"Card","props":{"title":"ABC","subtitle":"Today"},'
             '"children":["facts"]}}')
FACTS_LINE = ('{"op":"add","path":"/elements/facts","value":{"type":"Facts","props":{"rows":[{"label":"Price",'
              '"value":"$12.34"},{"label":"Note","value":"a } and a [ in words"}]},"children":[]}}')


def block_of(*lines: str) -> str:
    return "```json-render\n" + "\n".join(lines) + "\n```"


def test_a_patch_line_one_closer_short_is_closed_and_nothing_else_changes() -> None:
    """The line as the model wrote it on 2026-11-17: the card's own object closed, the patch around it left open."""
    good = block_of(ROOT_LINE, CARD_LINE, FACTS_LINE)
    short = block_of(ROOT_LINE, CARD_LINE[:-1], FACTS_LINE)
    assert short != good and link_cards.repair_cards(short) == good
    assert link_cards.repair_cards(block_of(ROOT_LINE, CARD_LINE, FACTS_LINE[:-2])) == good        # two short
    assert link_cards.repair_cards(block_of(ROOT_LINE, CARD_LINE, FACTS_LINE[:-3])) == good        # "]}}" → the list too
    reply = f"Here it is.\n\n{short}\n\nAnything { '{' } else?"
    assert link_cards.repair_cards(reply) == f"Here it is.\n\n{good}\n\nAnything { '{' } else?"  # prose is untouched
    assert link_cards.repair_cards(good) == good                                                   # and so is good JSON


def test_surplus_closers_at_the_end_of_a_patch_line_are_dropped() -> None:
    good = block_of(ROOT_LINE, CARD_LINE, FACTS_LINE)
    for extra in ("}", "}}", "]}", "}}}"):
        assert link_cards.repair_cards(block_of(ROOT_LINE, CARD_LINE + extra, FACTS_LINE)) == good
    four = block_of(ROOT_LINE, CARD_LINE + "}}}}", FACTS_LINE)
    assert link_cards.repair_cards(four) == four                    # more than the cap: left for the app to refuse


@pytest.mark.parametrize("line", [
    '{"op":"add","path":"/elements/card","value":{"type":"Card","props":{"title":"AB',      # ends inside a string
    '{"op":"add","path":"/elements/card","value":{"type":"Card","props":{"title":"ABC"]}',  # a closer of the wrong kind
    '{"op":"add","path":"/elements/card","value":{"type":"Card",}',                         # a fault that is not a bracket
    '{"type":"Card","props":{"title":"ABC"}',                                               # closes, but is no patch
    '{"op":"add","value":{"type":"Card"}',                                                  # closes, but has no path
    'root = Card([t])',                                                                     # not JSON at all
])
def test_any_other_fault_is_left_exactly_as_written(line: str) -> None:
    text = block_of(ROOT_LINE, line)
    assert link_cards.repair_cards(text) == text


def test_only_a_json_render_blocks_patch_lines_are_read() -> None:
    whole = "```json-render\n" + json.dumps({"root": "card", "elements": {"card": {"type": "Card"}}}, indent=1) + "\n```"
    assert link_cards.repair_cards(whole) == whole                  # one whole JSON spec, over several lines
    openui = "```openui-lang\nroot = Card([t])\nt = TextContent(\"{\")\n```"
    code = "```json\n" + CARD_LINE[:-1] + "\n```"
    for text in (openui, code, CARD_LINE[:-1], "", "No card here."):
        assert link_cards.repair_cards(text) is text
    unclosed = "```json-render\n" + ROOT_LINE + "\n" + CARD_LINE[:-1]          # a fence that runs to the end
    assert link_cards.repair_cards(unclosed) == "```json-render\n" + ROOT_LINE + "\n" + CARD_LINE
    two = block_of(ROOT_LINE, CARD_LINE[:-1]) + "\n\nAnd:\n\n" + block_of(ROOT_LINE, CARD_LINE + "}")
    assert link_cards.repair_cards(two) == block_of(ROOT_LINE, CARD_LINE) + "\n\nAnd:\n\n" + block_of(ROOT_LINE, CARD_LINE)


def test_a_replys_text_is_repaired_where_it_is_read() -> None:
    """parse_response is where every reply's text is read, so the app, the transcript and the next turn's history
    hold the repaired line. A reply with no json-render block is the same string."""
    def reply(text: str) -> dict[str, Any]:
        return {"output": [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}]}

    short, good = block_of(ROOT_LINE, CARD_LINE[:-1], FACTS_LINE), block_of(ROOT_LINE, CARD_LINE, FACTS_LINE)
    assert telegram.parse_response(reply("Here.\n" + short), frozenset())[1] == "Here.\n" + good
    assert telegram.parse_response(reply("Plain { words."), frozenset())[1] == "Plain { words."
    assert model_call._repair_cards("Plain { words.") == "Plain { words."


@needs_parser
def test_the_repaired_block_passes_the_apps_validator_and_the_unrepaired_one_does_not() -> None:
    short = block_of(ROOT_LINE, CARD_LINE[:-1], FACTS_LINE)
    blocks = [fenced(short)[0], fenced(link_cards.repair_cards(short))[0]]
    run = subprocess.run(["node", str(VALIDATOR), "--batch"], input=json.dumps(blocks), capture_output=True,
                         text=True, timeout=120)
    assert [r["ok"] for r in json.loads(run.stdout)] == [False, True], run.stdout


# ---- the whole request ---------------------------------------------------------------------------------------

def instructions(app: bool = True) -> str:
    items = [telegram.message_item("user", "hi")]
    return str(telegram.request(CFG, items, app_block=link_cards.app_block() if app else "")["instructions"])


def test_the_app_style_names_the_block_the_engine_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    assert link_cards.BLOCK_WORDS[0] in prompts.APP_STYLE and link_cards.BLOCK_WORDS[0] in prompts.APP_STYLE_LITE
    assert prompts.APP_STYLE in instructions()
    monkeypatch.setenv(link_cards.CARD_ENGINE_ENV, "json-render")
    text = instructions()
    assert prompts.APP_STYLE.replace(*link_cards.BLOCK_WORDS) in text
    assert "openui" not in text.lower() and text.count("json-render") > 10
    assert text.index("Whether a reply is plain text or a json-render block") < text.index(link_cards.JSON_APP_RULE)
    # a text turn is the same whatever the engine: no app block, no block named
    assert "json-render" not in instructions(app=False) and "openui" not in instructions(app=False).lower()


def test_eve_lite_reads_the_json_render_block_in_its_web_apps_words(monkeypatch: pytest.MonkeyPatch) -> None:
    block = link_cards.app_block(engine="json-render")
    for old, new in prompts.LITE_APP_SWAPS_JSON:
        assert block.count(old) == 1, old
        assert new not in block
    assert block.count(prompts.LITE_APP_SWAPS[1][0]) == 1                 # the reminder line opens alike
    lite = prompts.lite_app_block(block)
    assert "## Replying in eve's web app" in lite and "This turn is from eve's web app:" in lite
    assert not [w for w in ("Eve Link", "iPhone", "native cards", "openui") if w in lite]
    monkeypatch.setenv("EVE_PROFILE", "lite")
    monkeypatch.setenv(link_cards.CARD_ENGINE_ENV, "json-render")
    text = instructions()
    assert prompts.APP_STYLE_LITE.replace(*link_cards.BLOCK_WORDS) in text and "openui" not in text.lower()
    assert "Eve Link" not in text


# ---- a card outside the turn that can draw it ---------------------------------------------------------------

def test_a_json_render_block_is_one_plain_line_outside_the_app() -> None:
    p = link_cards.OPENUI_PLACEHOLDER
    assert link_cards.strip_openui(JSON_REPLY) == f"Here it is.\n\n{p}\n\nAnything else?"
    assert link_cards.strip_openui(f"Look:\n```json-render\n{SPEC}") == f"Look:\n{p}"          # unclosed
    both = f"{JSON_REPLY}\n\n```openui-lang\nroot = Card([])\n```"
    assert link_cards.strip_openui(both) == f"Here it is.\n\n{p}\n\nAnything else?\n\n{p}"
    plain = "A list:\n\n- one\n- two\n\n```json\n{\"a\": 1}\n```"
    assert link_cards.strip_openui(plain) == plain                                             # other code untouched
    assert link_cards.history_text(JSON_REPLY, app=False) == link_cards.strip_openui(JSON_REPLY)


def test_an_app_turn_reads_its_own_engines_cards_whole_and_the_others_as_one_line() -> None:
    gone = link_cards.CARD_ELSEWHERE
    assert link_cards.history_text(JSON_REPLY, True, "json-render") == JSON_REPLY
    assert link_cards.history_text(OPENUI_REPLY, True, "openui") == OPENUI_REPLY
    assert link_cards.history_text(OPENUI_REPLY, True, "json-render") == f"Here it is.\n\n{gone}\n\nAnything else?"
    assert link_cards.history_text(JSON_REPLY, True, "openui") == f"Here it is.\n\n{gone}\n\nAnything else?"
    assert link_cards.history_text("root = Card([])\n", True, "json-render") == gone             # a bare program
    # the placeholder from before app history kept programs still reads as gone, on either engine
    old = f"Then: {link_cards.OPENUI_PLACEHOLDER}"
    for engine in ("openui", "json-render"):
        assert link_cards.history_text(old, True, engine) == f"Then: {link_cards.OPENUI_GONE}"


def test_an_app_turns_history_follows_the_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    assert link_cards.history_text(OPENUI_REPLY, True) == OPENUI_REPLY
    monkeypatch.setenv(link_cards.CARD_ENGINE_ENV, "json-render")
    assert "openui" not in link_cards.history_text(OPENUI_REPLY, True)
    assert link_cards.history_text(JSON_REPLY, True) == JSON_REPLY


# ---- tools/openui_eval.py, --engine json-render --------------------------------------------------------------

@pytest.mark.parametrize(("reply", "uses", "unclosed", "n"), [
    (JSON_REPLY, True, False, 1),
    (f"```json-render\n{SPEC}\n```", True, False, 1),
    ("Just text.", False, False, 0),
    (f"Half:\n```json-render\n{SPEC}", False, True, 0),                                   # unclosed: not a block
    (f"A\n```json-render\n{SPEC}\n```\nB\n```json-render\n{SPEC}\n```", True, False, 2),
    (OPENUI_REPLY, False, False, 0),                                                      # the other engine's
    ("root = Card([])", False, False, 0),                                                 # no bare form here
    ("```json\n{\"a\": 1}\n```", False, False, 0),
])
def test_the_eval_reads_a_json_render_reply_as_the_app_does(ev: Any, reply: str, uses: bool, unclosed: bool,
                                                            n: int) -> None:
    found, left_open = ev.programs(reply, "json-render")
    assert (bool(found), left_open, len(found)) == (uses, unclosed, n)
    assert ev.uses_ui(reply, "json-render") is uses


def test_the_eval_marks_the_other_engines_block_and_never_counts_it(ev: Any) -> None:
    rows = [{"id": "a", "label": "ui", "reply": OPENUI_REPLY}, {"id": "b", "label": "plain", "reply": "Hi."},
            {"id": "c", "label": "plain", "reply": f"```json-render\n{SPEC}"}]
    ev.score_rows(rows, None, "json-render")
    assert [(r["uses_ui"], r["other_engine"], r["pass"]) for r in rows] == [
        (False, True, False), (False, False, True), (False, False, False)]
    assert all(r["engine"] == "json-render" for r in rows)


@needs_parser
def test_the_eval_scores_json_render_blocks_with_the_apps_validator(ev: Any) -> None:
    rows = [{"id": "good", "label": "ui", "reply": JSON_REPLY},
            {"id": "bad", "label": "ui", "reply": JSON_REPLY.replace('"Text"', '"NotInTheCatalog"')}]
    validator = ev.find_validator("", "json-render")
    assert validator is not None and validator.name == "validate-spec.mjs"
    ev.score_rows(rows, validator, "json-render")
    assert [(r["uses_ui"], r["parse_ok"], r["pass"]) for r in rows] == [(True, True, True), (True, False, False)]
    assert rows[1]["parse_errors"]


def test_the_evals_made_up_environment_sets_the_engine_only_when_asked(ev: Any, tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    monkeypatch.setattr(os, "environ", {"PATH": "/usr/bin", "OPENROUTER_API_KEY": "k"})
    ev.environment("", "", tmp_path)
    assert link_cards.CARD_ENGINE_ENV not in os.environ
    ev.environment("", "", tmp_path, "json-render")
    assert os.environ[link_cards.CARD_ENGINE_ENV] == "json-render"


# ---- a turn names the engine its client draws (the iPhone app draws cards natively: json-render only) ---------

@pytest.mark.parametrize(("value", "engine"), [
    ("json-render", "json-render"), (None, None), ("", None), ("openui", None), ("JSON-RENDER", None),
    (["json-render"], None), (1, None),
])
def test_a_turn_may_name_only_an_engine_in_the_set(value: Any, engine: Any) -> None:
    assert link_cards.TURN_ENGINES == ("json-render",)
    assert link_cards.turn_engine(value) == engine


def test_a_named_engine_wins_over_the_switch_for_that_turn_only(monkeypatch: pytest.MonkeyPatch) -> None:
    assert link_cards.card_engine() == "openui"
    with link_cards.drawing("json-render"):
        assert link_cards.card_engine() == "json-render"
        assert link_cards.app_block() == link_cards.app_block(engine="json-render")
        assert link_cards.card_words("an openui-lang block") == "a json-render block"
        assert link_cards.history_text(JSON_REPLY, True) == JSON_REPLY
        assert link_cards.card_engine({}) == "openui"                 # a given environment is read alone
    assert link_cards.card_engine() == "openui"
    with link_cards.drawing(None):                                    # no name: the switch, either way
        assert link_cards.card_engine() == "openui"
        monkeypatch.setenv(link_cards.CARD_ENGINE_ENV, "json-render")
        assert link_cards.card_engine() == "json-render"
    with link_cards.drawing("something else"):                        # not in the set: as if not named
        assert link_cards.card_engine() == "json-render"


def test_work_a_turn_starts_keeps_its_engine_after_the_turn_returns() -> None:
    import asyncio

    async def go() -> tuple[str, str]:
        async def later() -> str:
            await asyncio.sleep(0.01)
            return link_cards.card_engine()

        with link_cards.drawing("json-render"):
            task = asyncio.ensure_future(later())
        return await task, link_cards.card_engine()

    assert asyncio.run(go()) == ("json-render", "openui")


def test_the_turn_request_hands_its_engine_to_the_inlet_only_when_it_names_one(tmp_path: Path) -> None:
    import asyncio

    from test_link_chat import FakeInlet, http, serve, store_at

    class Inlet(FakeInlet):
        def __init__(self, store: Any) -> None:
            super().__init__(store)
            self.extras: list[dict[str, Any]] = []

        def hear(self, text: str, *, on_call: bool = True, app: Any = None, grade: str = "auto",
                 **extra: Any) -> None:
            self.extras.append(extra)
            super().hear(text, on_call=on_call, app=app, grade=grade)

    async def go() -> list[dict[str, Any]]:
        inlet = Inlet(store_at(tmp_path))
        server, port, token = await serve(tmp_path, inlet, settle_secs=0.01)
        for i, cards in enumerate(("json-render", None, "openui", 7)):
            body: dict[str, Any] = {"text": "hi", "client_id": f"c{i}"}
            if cards is not None:
                body["cards"] = cards
            assert (await http(port, "POST", link_chat.TURN_PATH, body, token=token))[0] == 200
        await server.close()
        return inlet.extras

    assert asyncio.run(go()) == [{"cards": "json-render"}, {}, {}, {}]


def test_a_native_app_turn_is_told_to_write_json_render_whatever_the_switch_says(tmp_path: Path) -> None:
    import asyncio

    from test_link_chat import events, http, real_rig, say, serve

    rig, _ = real_rig(tmp_path, say("native"), say("web"))

    async def go() -> None:
        server, port, token = await serve(tmp_path, rig.inlet, settle_secs=0.01)
        for client, extra in (("native", {"cards": "json-render"}), ("web", {})):
            body = {"text": f"compare two phones, {client}", "client_id": client, **extra}
            assert events((await http(port, "POST", link_chat.TURN_PATH, body, token=token))[2])[1]
        await server.close()

    asyncio.run(go())
    native, web = (r["instructions"] for r in rig.create.requests)
    assert link_cards.app_block(engine="json-render") in native and "```json-render" in native
    assert "openui-lang" not in native                               # one engine's prompt never names the other
    assert link_cards.app_block(engine="openui") in web and "json-render" not in web
