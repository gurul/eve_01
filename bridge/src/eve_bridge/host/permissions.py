"""May this tool run? Claude Code's permission hooks, the Auto Mode gate and the phone's yes or no."""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Optional

from ..coding.matchers import classify_command
from ..coding.read_policy import is_within
from .common import log, spawn


class PermissionsHost:
    """Decides, asks the owner on the phone, or leaves it to Claude Code's own flow."""

    async def _handle_permission_request(self, req: dict[str, Any]) -> dict[str, Any]:
        """A permission dialog Claude Code is about to show (hooks/permission_request.py). With the relay on,
        the owner is on the phone and nobody is at the dialog: ask there, yes/no. No answer, relay off, or a
        question dialog (AskUserQuestion is answered by typing the option, never by a hook): no decision."""
        inlet = getattr(self, "_telegram", None)
        tool_name = str(req.get("tool_name") or "tool")
        if inlet is None or not inlet.claude or tool_name == "AskUserQuestion":
            return {"ok": True}
        hint = str(req.get("hint") or "")
        decision = await inlet.decide_permission(tool_name, hint, str(req.get("cwd") or ""), always=True)
        log.info("permissionrequest for %s: %s", tool_name,
                 f"answered from Telegram → {decision}" if decision in ("allow", "deny") else "no answer → the dialog")
        if decision in ("allow", "deny"):
            self.audit.record(session_id=req.get("session_id") or "unknown", tool_name=tool_name, hint=hint,
                              matcher="permission_request", decision=decision, source="telegram")
            return {"ok": True, "decision": decision}
        return {"ok": True}

    async def _handle_pretooluse(self, req: dict[str, Any]) -> dict[str, Any]:
        tool_use_id = req.get("tool_use_id")
        if not isinstance(tool_use_id, str) or not tool_use_id:
            return {"ok": False, "error": "missing tool_use_id"}
        session_id = req.get("session_id") or "unknown"
        tool_name = req.get("tool_name") or "tool"
        hint = req.get("hint") or ""
        self._ensure_session(req)
        self.state.note_tool(session_id, tool_name)

        # A question for the owner: relayed with its numbered options, and nothing else. It is answered by
        # typing the option into the dialog, never by a decision here — and its text must not meet the
        # command matchers below (a question that mentions "rm" is not an rm).
        if tool_name == "AskUserQuestion":
            relay = getattr(self, "_telegram", None)
            if relay is not None and relay.claude:
                relay.relay_tool_call(str(tool_name), hint)
            return {"ok": True}

        # Read tool takes its own path: in-cwd reads never prompt; out-of-cwd reads
        # are allowed by the relay, else Claude Code's own flow. See read_policy.py.
        if tool_name == "Read":
            return await self._handle_read_pretooluse(req, tool_use_id, session_id, hint)

        # Smart matcher: classify trivial / risky commands first.
        # auto_allow → approve immediately, no prompt anywhere (keeps ls/cat fast).
        # always_ask → asked on the phone when the relay is on, else Claude Code's flow.
        # default    → no decision, let Claude Code's native permission flow run.
        decision_class = classify_command(hint, self.matchers)
        audit_kwargs = dict(
            session_id=session_id, tool_name=tool_name, hint=hint, matcher=decision_class,
        )
        relay = getattr(self, "_telegram", None)
        if relay is not None and relay.claude:
            relay.relay_tool_call(str(tool_name), hint)          # only a question for the owner leaves; calls stay gray
        if decision_class == "allow":
            log.info("pretooluse for %s: auto_allow match → allow", tool_name)
            self.audit.record(**audit_kwargs, decision="allow", source="auto_allow")
            return {"ok": True, "decision": "allow"}

        # "claude on" (telegram.py): the owner is on the phone, so a prompt on the Mac has nobody at it.
        # The relay is bypass (owner, 2026-09-21): a call is allowed here without asking, as
        # bypassPermissions would. The owner's own always_ask list (rm, sudo: matchers.py) is the one
        # exception, asked in the chat as a yes/no that only the owner's next message answers; silence
        # there defers to Claude Code's own flow, never denies. EVE_TELEGRAM_ASK=1 asks every call.
        # Decided before the robot check: the phone is for when the owner is away.
        inlet = getattr(self, "_telegram", None)
        mode = str(req.get("permission_mode") or "")
        cwd = str(req.get("cwd") or "")
        # The Auto Mode gate (typed_ask.py, the Jev Engineering article): a Bash command the regex list did
        # not stop is judged by Jev before it runs, in EVERY permission mode, because bypass is exactly when
        # nothing else would stop it. "shadow" only logs the verdict; "ask" turns a risky one into the
        # phone's yes/no; "off" is the relay of 2026-09-21. In "ask" only a safe verdict is allowed: a failed one
        # (Jev timed out, errored, or the asker raised) is asked like a risky one, labelled "[Jev: unavailable]",
        # because with the regex list empty Jev is the only gate (fail closed, 2026-10-26). Silence still defers.
        risk = self._command_risk() if inlet is not None and inlet.claude and tool_name == "Bash" and hint else None
        if risk is not None and decision_class != "ask":
            risk_mode, ask_cmd = risk
            if risk_mode == "shadow":
                spawn(self, self._shadow_command_risk(ask_cmd, tool_name, hint, cwd, audit_kwargs),
                       name="command-risk-shadow")
            elif risk_mode == "ask":
                try:
                    verdict = await asyncio.to_thread(ask_cmd, tool_name, hint, cwd)
                    jev = {"verdict": verdict.decision, "why": verdict.why, **{k: round(v, 3) for k, v in
                           verdict.answer.nouls().items()}, "ms": round(verdict.answer.ms)}
                    decided = str(verdict.decision)
                    why = str(verdict.why)
                except Exception as e:  # noqa: BLE001 — an asker that raises is a failed verdict, never an allow
                    log.warning("pretooluse for %s: the risk model raised %s", tool_name, type(e).__name__)
                    jev = {"verdict": "unknown", "why": type(e).__name__}
                    decided, why = "unknown", type(e).__name__
                if decided != "safe":
                    risky = decided == "risky"
                    label = f"[Jev: {why}]" if risky else "[Jev: unavailable]"
                    if risky:
                        log.info("pretooluse for %s: Jev says risky (%s) → asking the phone", tool_name, why)
                    else:
                        log.warning("pretooluse for %s: the risk model failed (%s) → asking the phone", tool_name,
                                    why)
                    decision = await inlet.decide_permission(tool_name, f"{hint} {label}", cwd, always=True)
                    if decision in ("allow", "deny"):
                        self.audit.record(**audit_kwargs, decision=decision,
                                          source="telegram" if risky else "jev_error_asked", jev=jev)
                        return {"ok": True, "decision": decision}
                    log.info("pretooluse for %s: no answer from Telegram → defer", tool_name)
                    self.audit.record(**audit_kwargs, decision=None,
                                      source="jev_risky_deferred" if risky else "jev_error_deferred", jev=jev)
                    return {"ok": True}
                if mode in ("bypassPermissions", "dontAsk"):
                    self.audit.record(**audit_kwargs, decision=None, source="jev_safe", jev=jev)
                    return {"ok": True}                       # bypass: Claude Code allows on its own
                self.audit.record(**audit_kwargs, decision="allow", source="jev_safe", jev=jev)
                return {"ok": True, "decision": "allow"}
        if inlet is not None and inlet.claude and mode not in ("bypassPermissions", "dontAsk"):
            asks_all = bool(getattr(getattr(inlet, "config", None), "ask_permissions", False))
            if decision_class == "ask" or asks_all:
                decision = await inlet.decide_permission(tool_name, hint, cwd, always=True)
                if decision in ("allow", "deny"):
                    log.info("pretooluse for %s: answered from Telegram → %s", tool_name, decision)
                    self.audit.record(**audit_kwargs, decision=decision, source="telegram")
                    return {"ok": True, "decision": decision}
                log.info("pretooluse for %s: no answer from Telegram → defer", tool_name)
            else:
                log.info("pretooluse for %s: claude relay on → allow", tool_name)
                self.audit.record(**audit_kwargs, decision="allow", source="telegram_relay")
                return {"ok": True, "decision": "allow"}

        # If BLE isn't connected, skip the round-trip and return no decision so
        # Claude Code's normal flow runs (respects user's auto/allow settings).
        if not self.ble.connected:
            # "stick", not "ble": self.ble duck-types over serial too, and the
            # 2026-08-06 log read as a BLE problem when the board was simply
            # off the USB bus.
            log.debug("pretooluse for %s: stick not connected, deferring to default flow", tool_name)
            self.audit.record(**audit_kwargs, decision=None, source="ble_disconnected")
            return {"ok": True}

        # The board has no decision surface any more — the swipe card is
        # gone, so nothing can answer a prompt. Always defer to Claude Code's
        # own permission flow rather than block the tool call waiting on a
        # button that no longer exists. Placed after auto_allow so the matcher
        # fast paths keep working.
        log.info("pretooluse for %s: no card → defer to default", tool_name)
        self.audit.record(**audit_kwargs, decision=None, source="defer")
        return {"ok": True}

    async def _handle_read_pretooluse(
        self, req: dict[str, Any], tool_use_id: str, session_id: str, hint: str,
    ) -> dict[str, Any]:
        """Read-tool prompts: card out-of-cwd reads; approval grants the whole
        enclosing scope (git repo or parent dir) for the daemon's lifetime.
        See read_policy.py for why scope-not-file is the point."""
        path = hint
        cwd = req.get("cwd") or ""
        audit_kwargs = dict(
            session_id=session_id, tool_name="Read", hint=path, matcher="read",
        )
        # In-cwd reads never prompt anywhere; defer without noise.
        if not path or is_within(path, cwd):
            return {"ok": True}
        inlet = getattr(self, "_telegram", None)
        if inlet is not None and inlet.claude and str(req.get("permission_mode") or "") not in ("bypassPermissions", "dontAsk"):
            # The Claude relay is bypass (see _handle_pretooluse): a read is allowed, not carded.
            log.info("read %s: claude relay on → allow", path)
            self.audit.record(**audit_kwargs, decision="allow", source="telegram_relay")
            return {"ok": True, "decision": "allow"}
        if not self.ble.connected:
            self.audit.record(**audit_kwargs, decision=None, source="ble_disconnected")
            return {"ok": True}
        # No card to show it on — defer to Claude Code's own flow.
        self.audit.record(**audit_kwargs, decision=None, source="defer")
        return {"ok": True}

    def _command_risk(self) -> Optional[tuple[str, Any]]:
        """(mode, asker) for the Auto Mode gate, or None when it is off or cannot be built. Built once.
        EVE_COMMAND_RISK is off | shadow | ask (typed_ask.COMMAND_RISK_DEFAULT when unset); a route
        without a key is "off" with one log line, never an error on the hook path."""
        cached = getattr(self, "_command_risk_cache", None)
        if cached is not None:
            return cached or None
        from ..models import typed_ask
        raw = (os.environ.get("EVE_COMMAND_RISK") or typed_ask.COMMAND_RISK_DEFAULT).strip().lower()
        if raw not in typed_ask.COMMAND_RISK_MODES:
            log.warning("command risk: EVE_COMMAND_RISK=%r is not one of %s; off", raw, typed_ask.COMMAND_RISK_MODES)
            raw = "off"
        built: Any = False
        if raw != "off":
            try:
                from ..models import jev
                url, key, model = jev.route_config(os.environ)
                seconds = jev.timeout_from_env(os.environ)
                asker = typed_ask.make_jev_command_asker(jev.make_predict(url, key, model, timeout_s=seconds),
                                                         time.perf_counter)
                built = (raw, asker)
                log.info("command risk: %s (Jev %s judges a relayed Bash command: destroys, escapes, publishes, "
                         "secrets; obvious secrets redacted first)", raw, model)
            except Exception as e:  # noqa: BLE001
                log.warning("command risk: off (%s: %s)", type(e).__name__, e)
        else:
            log.info("command risk: off (the relay allows what the regex list does not stop)")
        self._command_risk_cache = built
        return built or None

    async def _shadow_command_risk(self, ask_cmd: Any, tool_name: str, hint: str, cwd: str,
                                   audit_kwargs: dict[str, Any]) -> None:
        """Shadow mode: the verdict is logged beside the regex class and never acted on."""
        try:
            verdict = await asyncio.to_thread(ask_cmd, tool_name, hint, cwd)
        except Exception as e:  # noqa: BLE001 — shadow: nothing may reach the hook path
            log.warning("command risk (shadow): %s", type(e).__name__)
            return
        self.audit.record(**audit_kwargs, decision=None, source="jev_shadow",
                          jev={"verdict": verdict.decision, "why": verdict.why,
                               **{k: round(v, 3) for k, v in verdict.answer.nouls().items()},
                               "ms": round(verdict.answer.ms)})

    def _ensure_session(self, req: dict[str, Any]) -> None:
        """Register the session behind a hook event if we've never seen it.

        SessionStart is the only hook that normally creates a session, so a
        daemon restart leaves every *already-running* session invisible until
        the human restarts it too — the monitor then shows an empty agent list
        while agents are plainly working. Tool hooks carry both ids we need,
        and session_start is create-if-absent, so adopting the session here is
        free and makes the list self-heal within one tool call.
        """
        session_id = req.get("session_id")
        if not (isinstance(session_id, str) and session_id):
            return
        cwd = req.get("cwd") or None
        self.state.session_start(session_id, cwd=cwd)
        # session_start is create-if-absent, so it will NOT fill in a cwd it
        # missed. posttooluse doesn't carry one, so whichever hook happens to
        # fire first decides the row's name forever — and losing the race
        # leaves the agent labelled with a session-id prefix instead of its
        # repo. Backfill the first cwd we actually see.
        sess = self.state.sessions.get(session_id)
        if sess is not None and cwd and not sess.cwd:
            sess.cwd = cwd
