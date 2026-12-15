# Screen live

While eve runs a computer task or a browser task on the Mac, the phone can show a live picture of what the task is
doing. The owner asked for it on 2026-12-10: "for browser use sessions or computer use sessions can we show live
preview streamed in instead of the screenshot thing".

Eve Link's chat shows the picture while a task runs. This page is the Mac's side.

## When there is a picture

Frames exist only while a task runs.

- No task: nothing is captured. The stream answers with one line, "No task is running on the Mac."
- A task is running: the picture flows.
- The task ends: the picture stays for 3 seconds, so its last state is seen. Then the stream ends with "The task has
  ended."

A task is what `start_task` starts (the chat's computer agent). The chat knows which body has it
(`TelegramInlet.task_view`).

## The two sources

| The task | What the phone sees |
|---|---|
| A browser task (Polar's agent, see [Polar](polar.md)) | Polar's own window, also when it is behind other windows. eve starts Polar in the background, so its window is often not in front. |
| Any other task (Codex's computer use, the desk lane, the owner's Chrome) | The Mac's main display. |

A browser task with no Polar window on screen (minimized, or on another Space) shows the main display instead.

Polar's window is found by its app name in the window server's list: the largest ordinary window. Its name comes
from `EVE_POLAR_APP` (default `/Applications/Polar.app`, so "Polar").

## Size and rate

- Each frame is a JPEG whose long edge is at most 960 px.
- Each frame is at most 65,528 bytes, so it fits one WebRTC message. When a frame is too big, the quality goes down
  in steps (0.6, 0.45, 0.3). If it is still too big, the picture gets smaller (three quarters each time) and the
  steps repeat.
- The target is 5 frames a second. `EVE_SCREEN_FPS` sets another rate, from 1 to 15.
- A frame equal to the last one is not sent again. One frame still goes out every 2 seconds, so the viewer knows
  the picture is alive.
- Capture and encoding run on a worker thread, never on the daemon's event loop.

Measured on the owner's Mac on 2026-12-10 (a 3840 x 2160 display shown as 1920 x 1080, 15 frames each):

| Source | Capture | Scale and encode | JPEG |
|---|---|---|---|
| Main display (read at 1920 x 1080, sent at 960 x 540) | 12.7 ms median | 31.3 ms median | about 56 KB |
| One window, behind others (1509 x 922, sent at 960 x 587) | 12.4 ms median | 19.7 ms median | 55 to 63 KB |

Finding the window takes about 2 ms. Polar was not running that day, so the window numbers are from another app's
window; the calls are the same.

## The routes

Both need the link token, like every `/api/link` route, and refuse any request with an `Origin` header.

**`GET /api/link/controls/screen/stream`**: the picture through the tunnel, as `multipart/x-mixed-replace` JPEGs
(the format of the camera's and Pika's streams; each part has an `X-Stamp` header, the Mac's send time in ms).

- 200 and frames while a task runs. The stream ends when the task has ended.
- 503 `{"ok": false, "line": "..."}` when it cannot start. The lines:
  - "No task is running on the Mac."
  - "The Mac didn't let eve see the screen. Allow eve's Python in System Settings, Privacy & Security, Screen
    Recording."
  - "The Mac's screen couldn't be read just now."
- 404 `{"ok": false, "line": "Screen live is off on this Mac (EVE_SCREEN_LIVE)."}` when it is switched off.

**`POST /api/link/controls/screen`**: the panel.

| Body | Answer |
|---|---|
| `{"action": "status"}` (or no action) | `{"ok": true, "running": bool, "view": "browser" \| "desktop" \| "", "line": ""}`. Cheap: nothing is captured. |
| `{"action": "rtc", "sdp": "<offer>"}` | `{"ok": true, "rtc": true, "sdp": "<answer>", "line": ""}`, or `{"ok": false, "rtc": false, "line": ""}` when WebRTC is not possible. Then use the stream. |
| `{"action": "close"}` | `{"ok": true, "line": ""}`. The picture ends with each viewer's own connection. |
| anything else | `{"ok": false, "line": "That isn't something screen live does."}` |

WebRTC is the camera's wire ([OBSBOT](obsbot.md), [Pika](pika.md)): the phone offers one data channel named
`video`. Each binary message is one frame: 8 bytes of send time, then the JPEG. A text message is a line for the
owner, one of the lines above or "The task has ended." A channel left open between tasks gets "No task is running on
the Mac." once, captures nothing, and shows the next task by itself within about a second. At most 4 WebRTC viewers
at once.
After macOS refused the screen, an open channel gets that line once and the Mac asks again after 30 seconds.

Every viewer shares one capture. It stops 3 seconds after the last viewer leaves.

The slot is `screen` in the app registry. It is hidden: the routes work, and the phone's Apps list has no row for
it (`GET /api/link/controls` does not name it).

## Privacy

- The picture is the Mac's screen. It leaves the Mac only to the paired phone: through the tunnel, or straight to
  the phone over WebRTC.
- It is never stored and never logged. The log has only the way (tunnel or WebRTC), how many are watching, and the
  source's kind (window or display).
- It exists only while a task runs.
- `EVE_SCREEN_LIVE=0` in `~/.config/eve-bridge/env` turns it off (also `off`, `false`, `no`). Restart the daemon
  after a change.
- The daemon's Python needs the **Screen Recording** permission (System Settings, Privacy & Security). Computer
  tasks need the same permission. Without it the stream says so and nothing is read.

## Files

| File | What it holds |
|---|---|
| `bridge/src/eve_bridge/apps/screen_live.py` | The switch, the two sources, the fitting loop, the frame loop, the panel. |
| `bridge/src/eve_bridge/link/live_video.py` | The viewers, shared with the camera: the tunnel stream and the WebRTC peers. |
| `bridge/src/eve_bridge/apps/obsbot_panel.py` | `Capture`: one source for every viewer, the newest frame only. |
| `bridge/src/eve_bridge/apps/app_registry.py` | The `screen` slot (`hidden=True`). |
| `bridge/src/eve_bridge/chat/telegram.py` | `TelegramInlet.task_view()`: "browser", "desktop" or "". |
| `bridge/src/eve_bridge/daemon.py` | Gives the hub the chat's `task_view` (`Daemon._task_view`). |
| `bridge/tests/test_screen_live.py` | The tests. None reads the real screen. |
