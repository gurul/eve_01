"""The daemon: makes every part, starts them in order, and takes them down again.

What the parts do is in host/, one module each; Daemon inherits them, because they share its state (the board, the
open conversation, the chat's door)."""

from __future__ import annotations

import asyncio
import os
import threading
import time
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from .computer.key_tap import KeyTapper

from .apps import app_registry
from .chat import telegram as telegram_mod
from .coding.jsonl_tailer import JSONLTailer
from .coding.matchers import MatcherConfig
from .coding.matchers import load_config as load_matcher_config
from .computer.codex_computer import CodexComputerAgent
from .computer.computer_agent import configured as agent_configured
from .core.audit import AuditLog
from .core.ipc import IPCServer
from .core.state import State
from .host.apps import AppsHost
from .host.board_events import BoardEvents
from .host.board_link import BoardLink
from .host.common import log
from .host.computer import ComputerHost
from .host.doors import DoorsHost
from .host.explore import ExploreHost
from .host.ipc import IpcHost
from .host.lessons import LessonsHost
from .host.link_health import AckWaiters, LinkHealth
from .host.memory import MemoryHost
from .host.permissions import PermissionsHost
from .host.sessions import SessionsHost
from .host.startup import log_permission_config_summary
from .host.voice import VoiceHost
from .memory import memory as memory_mod
from .memory import recall as recall_mod
from .memory.diary import DiaryTaker, make_diary_client
from .memory.memory_bus import MemoryBus
from .memory.memory_bus import configured as bus_configured
from .models.think import configured as think_configured
from .models.think import make_thinker
from .robot import follow as follow_mod
from .robot.ble import EveBLE
from .robot.caption_pager import CaptionPager, PagerConfig
from .robot.explore import (
    Explorer,
    NoteTaker,
)
from .robot.explore import configured as explore_configured
from .robot.head import Head
from .robot.identity import FaceIdentity
from .robot.live_expressions import LiveExpressions
from .robot.scene import SceneWatcher, make_scene_client
from .robot.scene import configured as scene_configured
from .robot.sound import SoundSetting
from .robot.thought_screen import ThoughtScreen
from .robot.vision import (
    FaceTracker,
    Frame,
    configured_save_dir,
    make_detector,
)
from .routing.intent import make_intent_classifier
from .voice import voice_agent
from .voice.ears import Ears
from .voice.ears import configured as ears_configured
from .voice.listen_key import Stopper, start_listen_key
from .voice.notes import RoomNotes


class Daemon(IpcHost, BoardEvents, BoardLink, VoiceHost, LessonsHost, ExploreHost, SessionsHost, PermissionsHost,
             DoorsHost, AppsHost, ComputerHost, MemoryHost):
    def __init__(
        self,
        socket_path: Optional[str] = None,
        device_name_prefix: str = "Claude",
        device_address: Optional[str] = None,
        matchers: Optional[MatcherConfig] = None,
        serial_port: Optional[str] = None,
        save_frames: Optional[str] = None,
    ) -> None:
        self.state = State()
        self.ipc = IPCServer(self._handle_ipc, socket_path=socket_path) if socket_path else IPCServer(self._handle_ipc)
        if serial_port:
            # USB CDC transport (Freenove FNK0104B port): same wire protocol,
            # different pipe. Kept on the .ble attribute so the rest of the
            # daemon doesn't care which transport is live.
            from .robot.controller import Controller, controller_serial
            from .robot.serial_transport import EveSerial, serial_skip
            # A controller board (controller.py, the Voice PE) is named by its
            # USB serial; the robot's glob must never open it, nor any board in
            # EVE_SERIAL_SKIP.
            ctl_serial = controller_serial()
            skip = serial_skip() | (frozenset({ctl_serial.lower()}) if ctl_serial else frozenset())
            self.ble = EveSerial(on_message=self._handle_ble, port=serial_port, skip_serials=skip)
            # A board reboot under an unbroken CH340 link never fires the
            # on-connect resync — replay it when the boot banner scrolls past,
            # or the reborn board keeps "--:--" and "No Claude" indefinitely.
            self.ble.on_boot = self._resync_board
            self._controller: Optional[Controller] = None
            if ctl_serial:
                self._controller = Controller(ctl_serial, self._handle_ble)
                robot_send = self.ble.send

                async def send_both(obj: dict[str, Any], codec: Optional[str] = None) -> bool:
                    # Every send to the robot, tee'd: the controller keeps the
                    # heartbeat, time, conversation state and sound (controller.mirrored).
                    ok = await robot_send(obj, codec)
                    await self._controller.mirror(obj)
                    return ok

                self.ble.send = send_both  # type: ignore[method-assign]
        else:
            self.ble = EveBLE(
                on_message=self._handle_ble,
                name_prefix=device_name_prefix,
                address=device_address,
            )
        self.jsonl = JSONLTailer(self._on_tokens, on_assistant_text=self._on_assistant_text)
        self.matchers = matchers if matchers is not None else load_matcher_config()
        # Per-decision append-only log; see audit.py
        self.audit = AuditLog()
        # Hold-the-pet push-to-talk: holds Opt+Space (VoiceFlow) between the
        # stick's voice start/stop events. Lazily constructed on first use so
        # non-mac / Quartz-less hosts pay nothing.
        self._keys: Optional["KeyTapper"] = None
        # Listen key (held Option = dictation): a Quartz tap on its own
        # thread, started in run(). None when the tap could not be created.
        self._listen_stop: Optional[Stopper] = None
        # Last {"cmd":"listen"} state the board received. None until the
        # first send; reset to False on every connect/resync so a rebooted
        # board never keeps the listening pose.
        self._listen_sent: Optional[bool] = None
        # Host vision: the board streams camera frames, we answer with the
        # face position. The detector (macOS Vision) is resolved in run() so
        # constructing a Daemon never imports pyobjc; until then, and on
        # hosts without Vision, the tracker is disabled and we never ask the
        # board to stream — it keeps its on-board tracking.
        self._vision = FaceTracker(
            detect=None, send=self.ble.send, save_dir=configured_save_dir(save_frames))
        # Physical listen-key state, independent of what the board received:
        # identity.py enrols the owner only while it is down. Written on the
        # loop thread, read on the vision executor thread (a bool: no lock).
        self._listen_down = False
        self._ptt_held = False          # the board's hold-to-talk button, by its last ptt edge
        # Owner identity: the prints live in memory; the file is loaded and
        # the Vision describer resolved in run(), like the detector.
        self._identity: Optional[FaceIdentity] = None
        # Eyes for the voice (scene.py): camera frames become timestamped
        # descriptions, only while a conversation is open. The client (an
        # image model) is resolved in run(), like the detector.
        self._scene = SceneWatcher(None, scene_configured(),
                                   camera_ok=lambda: self.ble.connected and self._vision.enabled)
        # Head control for the voice (head.py). The board echoes its real
        # pose on every camera frame; relative moves start from that.
        self._head = Head(self.ble.send, connected=lambda: self.ble.connected)
        # In a conversation eve keeps its eyes on whoever is talking (follow.py): every face of every
        # frame goes to the follower, which stands down for an asked-for pose, an explore, the dictation
        # key and the lesson's listening pose.
        self._follower = follow_mod.SpeakerFollower(
            self.ble.send, enabled=follow_mod.configured(),
            presence=follow_mod.PresenceMap(follow_mod.presence_path()).load(),
            publish=lambda topic, msg: self.bus.publish(topic, msg),      # /eve/presence: seen, lost, found and how
            blocked=lambda: ("explore" if self._explorer.active else "dictation" if self._listen_down
                             else "lesson listening pose" if self._think_aloud_state == "on" else ""))
        self._head.on_move = self._follower.owner_moved
        self._vision.on_faces = self._follower.on_faces
        # The owner's mute choice (sound.py): persisted, re-sent on every connect.
        self._sound = SoundSetting()
        self._sound.load()
        self._expressions = LiveExpressions(self.ble.send, connected=lambda: self.ble.connected,
                                           muted=lambda: self._sound.muted,
                                           phase=lambda: getattr(self, "_agent_state", "idle"))
        self._expression_audition = None
        self._phone_expressions = None     # the phone's picker, made with the Mini App (_start_miniapp)
        # The owner's microphone switch (`eve-bridge mic`, or the menu-bar
        # app): persisted, and one of the two things the mic policy checks.
        self._mic = SoundSetting(name="mic")
        self._mic.load()
        # "Go away" / "mute" in any words (intent.py); resolved in run().
        self._intent: Optional[Any] = None
        self._thinker: Optional[Any] = None
        # Idle explorer (explore.py): after a quiet stretch the board pans
        # the room and, per waypoint, may spend a note on what it sees. The
        # pure Explorer is ticked from _explore_loop; the note client is
        # resolved in run() so constructing a Daemon never imports openai.
        self._explore_cfg = explore_configured()
        self._explorer = Explorer(self._explore_cfg, now=time.monotonic())
        self._notes: Optional[NoteTaker] = None
        # "hey eve": the wake word on the Mac mic (ears.py) opens a spoken
        # conversation (voice_agent.py) that can run a computer-use task
        # (computer_agent.py). One conversation at a time; the board mirrors
        # its phases through {"cmd":"agent","state":...}.
        self._ears_cfg = ears_configured()
        self._voice_cfg = voice_agent.configured()
        self._learning_server = None
        # The pending "back to idle" after a lesson caption, and a count of lesson notices so
        # _handle_lesson can tell whether dispatch already put a caption on the robot.
        self._learning_idle_handle: Optional[asyncio.TimerHandle] = None
        self._learning_notices = 0
        # Think out loud (learning/think_aloud.py). All of it changes on the loop thread only.
        #   _voice_session      the open conversation's VoiceSession, once connected
        #   _think_aloud_wish   a lesson waiting for a conversation that is still connecting or closing
        #   _think_aloud_state  "off", "starting" (asked, microphone not yet live) or "on"
        self._voice_session: Optional[voice_agent.VoiceSession] = None
        self._think_aloud_wish: Optional[dict[str, Any]] = None
        self._think_aloud_state = "off"
        self._think_aloud_lesson_id: Optional[str] = None
        self._recall_cfg = recall_mod.configured()
        # eve's memory as it forms (memory_bus.py): every kept diary thought, lesson event
        # and state change is published the moment it happens. What was SAID never goes on
        # the bus: it stays in the memory folder (owner, 2026-09-23). Sinks (a rosbridge
        # WebSocket server, the owner's claude-mem) attach in run() behind env flags, all off
        # by default. Bound to the loop in run().
        self.bus = MemoryBus()
        self._bus_cfg = bus_configured()
        self._rosbridge: Optional[Any] = None
        self._claude_mem_sink: Optional[Any] = None
        self._claude_mem_mirror: Optional[Any] = None
        # eve's memory of what was SAID (memory.py): one facade over the transcripts, the records and
        # the mem0 index, opened at the top of run() once the one-time move to the memory folder is done.
        # None while memory is off (EVE_MEMORY): then nothing is written and every prompt is as before.
        # Separate from the diary, which remembers what it SAW.
        self._memory: Optional[memory_mod.Memory] = None
        # The newest voice conversation's transcript id ("" when none): shutdown closes it if its session did not.
        self._voice_conv = ""
        # Fire-and-forget work that must outlive the call that started it, held so
        # it is not garbage-collected mid-flight.
        self._background: set[asyncio.Task[Any]] = set()
        # The last few seconds of reported head poses, for measuring a motion.
        self._motion_trace: list[tuple[float, float, float]] = []
        # Recording the room on request (notes.py), built lazily so a daemon that
        # is never asked never touches the microphone for it. NOT self._notes:
        # that is the diary's vision note taker, and clobbering it would cost
        # eve its eyes.
        self._room_notes: Optional[RoomNotes] = None
        self._agent_cfg = agent_configured()
        self._ears: Optional[Ears] = None
        self._conversation: Optional[asyncio.Task[None]] = None
        self._agent_state = "idle"
        self._active_agent: Optional[CodexComputerAgent] = None
        # The text door (telegram.py). None unless EVE_TELEGRAM is on with a token and an owner id.
        self._telegram: Optional[telegram_mod.TelegramInlet] = None
        # "hey eve, go explore": the voice tool sets this; the explore
        # starts when the conversation has closed, so the board is never
        # asked to hold a conversation pose and pan the room at once.
        self._explore_after_conversation: Optional[str] = None
        # Thoughts on the robot's own screen while it explores: the same pager
        # the conversation uses (caption_pager.py), so a thought is wrapped to
        # 4 lines x 17 chars and held at reading pace. A conversation owns the
        # screen when one is open; this only ever draws between them.
        self._thought_pager = CaptionPager(PagerConfig(read_cps=self._voice_cfg.caption_cps))
        # ... and what is worth putting there. The diary writes down far more
        # than a person sitting beside the robot wants to read.
        self._thought_screen = ThoughtScreen()
        # What the room sounds like (hearing.py). The board reports a loudness
        # reading while it explores; a frame cannot tell a silent afternoon
        # from one where a door just banged.
        # Monotonic time of the last thing a human or a session did: any hook
        # event, a board touch, the listen key. Idle time is measured from it.
        self._last_activity_at = time.monotonic()
        # The newest raw {"frame":...} object, kept only while exploring so a
        # waypoint sample never costs a decode on the 5 fps path.
        self._explore_raw_frame: Optional[dict[str, Any]] = None
        # A pending {"cmd":"snap"}: the diary asked for a photo and waits on
        # this future for the one frame line the board answers with.
        self._snap_waiter: Optional[asyncio.Future[Frame]] = None
        # Most recent {"diag":{...}} the board sent; served over IPC so
        # `eve-bridge diag` can show it without owning the serial port.
        self._last_diag: Optional[dict[str, Any]] = None
        # Status-ack liveness: proves host->board writes still land.
        self._link_health = LinkHealth()
        # session_id → task that'll flip running→0 after a grace window.
        # Delays the turn_end so the stick's HUD stays drawn long enough to
        # display the @-entry the tailer just emitted. See firmware's
        # drawHUD/clocking gate in main.cpp.
        self._pending_turn_ends: dict[str, asyncio.Task] = {}
        # Cached stick-side status fields from the most recent status ack.
        self._last_stick_sec: Optional[bool] = None
        self._last_stick_battery_pct: Optional[int] = None
        self._acks = AckWaiters()
        # Track last heartbeat to dedupe (avoid spamming BLE with identical snapshots).
        self._last_hb_serialized: Optional[str] = None
        self._last_hb_sent_at: float = 0.0
        # Wire codec for heartbeat string fields. Set when the user has
        # flashed the fork-only CJK firmware variant (`m5stickc-plus-cjk-*`)
        # and tells the bridge which one via env var. None = stock firmware,
        # ASCII-only content. See protocol.CJK_CODECS for the mapping.
        from .robot.protocol import CJK_CODECS
        _target = os.environ.get("EVE_CJK_TARGET", "").strip()
        self._cjk_codec: Optional[str] = CJK_CODECS.get(_target) if _target else None
        if self._cjk_codec is not None:
            log.info("cjk firmware target=%s, wire codec=%s", _target, self._cjk_codec)
        self._shutdown = asyncio.Event()

    async def run(self) -> None:
        log_permission_config_summary(self.matchers)
        # Memory first: the one-time move into the memory folder must run before anything opens a store,
        # and the IPC server below can already write meeting notes into it.
        await Daemon._open_memory(self)
        # The voice SDK's resources package imports in 12–20 s inside this process
        # (GIL contention with vision and the keyword spotter). Pay it now, off the
        # loop, so the first "hey eve" does not (voice_agent.warm_live_import).
        threading.Thread(target=voice_agent.warm_live_import, name="warm-voice-sdk", daemon=True).start()
        await self.ipc.start()
        if os.environ.get("EVE_LEARNING", "1").strip().lower() not in ("0", "false", "no", "off"):
            from .learning.server import start as start_learning
            loop = asyncio.get_running_loop()
            def learning_notice(text, stage):
                loop.call_soon_threadsafe(self._learning_notice, text, stage)
            try:
                self._learning_server = start_learning(
                    port=int(os.environ.get("EVE_LEARNING_PORT", "48766")), notify=learning_notice,
                    listener=self._make_listener(loop))
                log.info("learning: %s", self._learning_server.app.url)
            except (OSError, ValueError):
                log.exception("learning: could not start the local workspace")
        self.bus.bind_loop(asyncio.get_running_loop())
        await self._start_memory_sinks()
        self._listen_stop = start_listen_key(self._on_listen_key, asyncio.get_running_loop())
        self._start_ears(asyncio.get_running_loop())
        self._vision.detect = make_detector()
        self._identity = self._make_identity()
        self._vision.identity = self._identity
        self._scene.client = make_scene_client(self._scene.config)
        self._intent = make_intent_classifier()
        # The slow brain behind the voice (think.py): high-effort reasoning with
        # web search, for the backend's think_hard tool.
        self._thinker = make_thinker(think_configured(backend_model=self._voice_cfg.backend_model))
        if self._sound.muted:
            log.info("sound: muted (owner's choice, %s) — the head and lights still move", self._sound.path)
        tasks = [
            asyncio.create_task(self._expressions.run(), name="laya-expressions"),
            asyncio.create_task(self.ipc.serve_forever(), name="ipc"),
            asyncio.create_task(self.ble.run(), name="ble"),
            *([asyncio.create_task(self._controller.run(), name="controller")]
              if getattr(self, "_controller", None) is not None else []),
            asyncio.create_task(self.jsonl.run(), name="jsonl"),
            asyncio.create_task(self._heartbeat_loop(), name="heartbeat"),
            asyncio.create_task(self._on_ble_connected(), name="on-connect"),
            asyncio.create_task(self._status_poller(), name="status-poller"),
            asyncio.create_task(self._vision_stats_loop(), name="vision-stats"),
        ]
        # The diary (diary.py): memory-aware thoughts plus an appraisal
        # the board turns into a feeling. Same take() shape as NoteTaker.
        # The loop always runs so `eve-bridge explore` and "hey eve,
        # go explore" work; EVE_EXPLORE=0 only turns off the idle start.
        client = make_diary_client(self._explore_cfg.model)
        self._explorer.notes_enabled = client is not None
        if client is not None:
            self._notes = DiaryTaker(client, self._explore_cfg.notes_dir, send_emote=self._send_emote,
                                     snapshot=self._take_snapshot, on_thought=self._show_thought,
                                     on_written=lambda rec: Daemon._publish_observation(self, rec))
        tasks.append(asyncio.create_task(self._explore_loop(), name="explore"))
        tasks.append(asyncio.create_task(self._thought_caption_loop(), name="thought-captions"))
        # codex_warm.py: one Codex agent started ahead of time, so a hard task's handoff is the turn only.
        from .computer import codex_warm
        warm_on, warm_age = codex_warm.configured()
        Daemon._warn_removed_computer()
        self._codex_warm = codex_warm.WarmCodex(CodexComputerAgent, enabled=warm_on and self._agent_cfg.enabled,
                                                max_age=warm_age)
        tasks.append(asyncio.create_task(self._codex_warm.refresh_loop(), name="codex-warm"))
        # The fast path into the owner's logged-in Chrome (chrome_lane.py): ONE attached lane for the daemon's
        # life, so Chrome's "Allow remote debugging?" is answered once per Chrome session (over Telegram).
        self._chrome_lane = Daemon._make_chrome_lane(self)
        self._telegram = self._make_telegram()
        if self._telegram is not None:
            tasks.append(asyncio.create_task(self._telegram.run(), name="telegram"))
            self._command_risk()                     # one log line at start: the Auto Mode gate's mode
            # The watcher (watch.py): prices, quotes and ticket releases on a schedule, texted through the door.
            watcher = getattr(self, "_watcher", None)
            if watcher is not None:
                watcher.notify = self._telegram.tell_owner
                tasks.append(asyncio.create_task(watcher.run(), name="watch"))
            # The chief of staff (chief.py), when EVE_CHIEF has it on: its loop, beside the watcher's. It sends
            # through the door's own tell_owner (chief_notify), built with it in _make_telegram.
            chief = getattr(self._telegram, "chief", None)
            if chief is not None:
                tasks.append(asyncio.create_task(chief.run(), name="chief"))
            # The Meet notetaker (meet.py) texts through the same door: in the call, the lobby, the notes.
            meeter = getattr(self, "_meeter", None)
            if meeter is not None:
                inlet = self._telegram

                async def meet_notify(text: str, about: str = "") -> None:
                    await inlet.tell_owner(text, about=about, title=telegram_mod.MEET_TITLE)

                meeter.notify = meet_notify
        # The "Ask Claude" Mini App (miniapp.py): the owner's menu button opens a Claude chat inside Telegram,
        # served here through a Cloudflare quick tunnel. Off unless EVE_MINIAPP=1.
        Daemon._start_miniapp(self, tasks)
        # Updates (updates.py, docs/updates.md): the Eve Link pane's cards, rebuilt in the background every
        # EVE_UPDATES_EVERY_MIN in day time and once at start when stale. Only while the app's door is up; EVE_UPDATES=0
        # turns it off.
        link = getattr(getattr(getattr(self, "_miniapp", None), "server", None), "link", None)
        if link is not None and getattr(link, "updates", None) is not None and link.updates.enabled:
            tasks.append(asyncio.create_task(link.updates.loop(self._shutdown), name="updates"))
        # The providers' own spend figures (spend_sync.py): OpenRouter always, OpenAI and Anthropic with an admin
        # key; at start and hourly, on a worker thread. The Spending view shows them beside eve's own meter.
        from .core import spend_sync
        tasks.append(asyncio.create_task(spend_sync.loop(self._shutdown), name="spend-sync"))
        # The places history (places.py): hourly, raw fixes and visits past their days go, and home and work are
        # inferred again. Nothing runs while EVE_PLACES is off or nothing has been kept.
        from .apps import places
        tasks.append(asyncio.create_task(places.loop(self._shutdown), name="places"))
        # The Fire TV's home screen (firetv.py): when Projectivy is installed, Amazon's home screen with the ads is
        # replaced by Projectivy again, and Projectivy's Home-button service is turned back on. EVE_FIRETV_HOME=0
        # stops it.
        tv = Daemon._app_hub(self, app_registry.get("firetv"))
        if tv is not None and hasattr(tv, "keep_home"):
            from .apps import firetv
            if firetv.keep_home_enabled():
                tasks.append(asyncio.create_task(tv.keep_home(self._shutdown), name="firetv-home"))
        # The nightly dream (dream.py): the one automatic writer of the records and the mem0 index. It
        # watches the shutdown event itself and is drained, not cancelled, at the end: a night half written
        # is worse than a restart a few seconds late.
        Daemon._start_dream(self)
        if not self._explore_cfg.enabled:
            log.info("explore: eve explores only when asked (`eve-bridge explore`, \"go explore\", a text); "
                     "EVE_EXPLORE=1 turns the idle start on")
        try:
            await self._shutdown.wait()
        finally:
            await Daemon._take_down(self, tasks)

    async def _take_down(self, tasks: list[asyncio.Task[Any]]) -> None:
        """Everything run() started, stopped. The order is the point: each step says why it comes where it does."""
        # Withdraw purchase consent before any slow device/service teardown
        # yields. A confirmation already sent still journals its outcome.
        if getattr(self, "_agentcard", None) is not None:
            inlet = getattr(self, "_telegram", None)
            purchases = getattr(inlet, "_purchases", None)
            if purchases is not None:
                purchases.shutdown()
            self._agentcard.close()
        # Leave explore mode and stop the camera before the transport
        # task is cancelled — its reader owns the port close, so a send
        # after that goes nowhere.
        await self._stop_explore("daemon stopping")
        if self._expression_audition is not None:
            self._expression_audition.cancel()
            await asyncio.gather(self._expression_audition, return_exceptions=True)
        await self._send_cam(False)
        self._vision.stop()
        if getattr(self, "_meeter", None) is not None:
            await self._meeter.close()                  # a call in progress: its notes are written
        await Daemon._close_notes(self)                 # notes in progress, the phone's and the room's
        if getattr(self, "_music_mode", None) is not None:
            await self._music_mode.close()
        for app in app_registry.APPS:                   # eve's apps that were made: a held Bluetooth light goes
            hub = getattr(self, "_" + app.slot, None)   # back to the phone app, the car stops, the camera's
            if hub is not None:                         # picture ends (re-entrant: the Mini App closes some too)
                await hub.close()
        if getattr(self, "_canvas", None) is not None:
            await self._canvas.close()
        if getattr(self, "_chrome_lane", None) is not None:
            await self._chrome_lane.close()             # eve's tab only; the owner's Chrome stays
        for t in tasks:
            t.cancel()
        for pend in list(self._pending_turn_ends.values()):
            if not pend.done():
                pend.cancel()
        await asyncio.gather(*tasks, *self._pending_turn_ends.values(),
                             return_exceptions=True)
        await self._cancel_active_task("the daemon is restarting")
        if self._conversation is not None and not self._conversation.done():
            self._conversation.cancel()
            await asyncio.gather(self._conversation, return_exceptions=True)
        if self._ears is not None:
            self._ears.stop()
        if self._listen_stop is not None:
            self._listen_stop()
        await Daemon._close_open_conversations(self)
        await Daemon._drain_background(self)
        await self.ble.stop()
        await self.ipc.stop()
        await self._stop_memory_sinks()
        if self._learning_server is not None:
            await asyncio.to_thread(self._learning_server.shutdown)
            self._learning_server.server_close()
            self._learning_server = None

    async def shutdown(self) -> None:
        self._shutdown.set()
