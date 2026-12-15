# Movement: where you moved today, on a map

Movement is an app in Eve Link's **Apps** tab. It shows the path the phone moved along today on a map, with how
far it went, how long it was moving and the places it stopped. It can also show any other day of the last month.
**Pin this spot** saves where you are right now, and the map shows every pin ([pins](places.md#pins)).

The phone sends its path to the Mac as a track. The Mac keeps every point in the [places](places.md) history and
answers the sheet from it. No model reads anything from this app: it has no tools. eve's own pin tool,
`place_pin`, is in [places](places.md#pins).

The Mac's side is `bridge/src/eve_bridge/apps/movement.py` (the sheet), `bridge/src/eve_bridge/apps/places.py` (the
history, the distance and the day's query) and `bridge/src/eve_bridge/link/link_chat.py` (the track route). The phone's
side is in `ios/EveLink/`.

## The switch

`EVE_MOVEMENT` in `~/.config/eve-bridge/env`. It is on unless it is `0`, `false`, `no` or `off`. The app is also
off when the phone's location is off (`EVE_PHONE_LOCATION`) or places are off (`EVE_PLACES`). When it is off, the
Apps tab shows no Movement row and `POST /api/link/controls/movement` answers 404. eve lite forces it off, as it
does every app.

## The track route

`POST /api/link/track` on the Mini App's server, through the tunnel. It uses the same door as every other
`/api/link/*` path: the link token as `Authorization: Bearer`, and any `Origin` gets 403 before the token is read.

```json
{"points": [{"lat": 0.0, "lon": 0.0, "accuracy_m": 8.0, "at": "2026-12-06T17:55:00Z", "speed_mps": 1.4}],
 "place": "Null Island"}
```

| Field | Rule |
|---|---|
| `points` | a list of 1 to 200 points; each point follows the rules of a fix on `POST /api/link/location` ([phone location](phone-location.md#the-route)): `lat`, `lon`, `accuracy_m`, `at`, `speed_mps`. A point has no place. |
| `place` | optional: the phone's name for where the newest point is (a street or a town), or null; one line, at most 120 characters |

What the Mac does with a valid body:

1. The newest point (by `at`), with `place`, becomes the latest fix, the same as a `POST /api/link/location`. It
   is ignored when the Mac already has a fix as new or newer.
2. While places are on, every point goes into the places history in one transaction, oldest first. Each point
   moves the stay along as a single fix does. A point whose time the history already has is ignored, so a batch
   sent twice is kept once.

The answer is `{"ok": true, "kept": N}`. `N` is how many points were new to the history (0 when places are off).

| Status | When |
|---|---|
| 400 | `points` is missing, not a list, empty or longer than 200, or a point is not a valid fix. The reason names the rule and the point's index, never a value. Nothing is kept. |
| 403 | `EVE_PHONE_LOCATION` is off. |
| 413 | The body is more than 64 kB (200 points are about 25 kB). |
| 500 | The Mac could not keep the latest fix or the points. Send the batch again: points already kept are not counted twice. |

The log line has counts, the newest point's age and its accuracy only, for example
`link chat: track: 42 points, 40 new (newest age 3 s, accuracy 8 m)`. It never has a coordinate or the place.

## The distance

Dense points (one every few meters) and sparse points (iOS's moves of about 500 m) use one rule,
`places.path_stats`:

1. A point with accuracy worse than 200 m is skipped.
2. The first usable point is the anchor.
3. A later point that is further from the anchor than `max(anchor's accuracy, its own accuracy, 25 m)` adds that
   distance. When it came at most 300 s after the anchor, the time between them is added to the time moving. That
   point becomes the new anchor.

A phone that stays still jitters inside its own accuracy, so it adds nothing. A walk with a point every 10 m adds
a hop every 30 m, so the total is the real path within a few meters. The day digest's "how far" uses the same rule
([places](places.md#where-the-evidence-comes-from)).

## The sheet

The phone opens the sheet with `POST /api/link/controls/movement`:

- `{"action": "status"}`: today.
- `{"action": "day", "day": "YYYY-MM-DD"}`: that local day. A missing or malformed `day` means today.
- `{"action": "pin", "fix": {...}, "name": "the overlook", "note": ""}`: pin the spot. `fix` follows the rules of
  a fix on `POST /api/link/location` ([phone location](phone-location.md#the-route)): the phone took it for this
  pin. It also becomes the latest fix and a point of the history. `name` may be empty
  ([how a pin is named](places.md#pins)). The answer is today, with `"pinned": {"id": 4, "name": "the overlook"}`.
  A pin the Mac gets twice (the phone sent it again after a lost answer) is kept once. A body with no valid
  fix answers `{"ok": false, "ui": 1, "line": "The pin was not kept: <reason>."}` and keeps nothing.
- `{"action": "unpin", "id": 4}`: remove that pin. The answer is today, with `"unpinned": true`, or `false` when
  there was no such pin.
- Any other action answers as `status`.

The answer:

```json
{"ok": true, "ui": 1,
 "status": "about 3.2 km",
 "line": "Moving 41 min · 3 places",
 "controls": [],
 "movement": {
   "day": "2026-12-06",
   "today": "2026-12-06",
   "days": ["2026-12-06", "2026-12-04"],
   "distance_m": 3210,
   "moving_s": 2460,
   "fixes": 812,
   "points": [[40.78580, -73.96240, 1765000000, 8]],
   "stays": [{"name": "Home", "lat": 40.78580, "lon": -73.96240, "from": 1765000000, "to": 1765003600,
              "label": "home"}],
   "last_fix_age_s": 120,
   "pins": [{"id": 4, "name": "the overlook", "note": "go at sunset", "address": "5 Lake St",
             "lat": 40.785812, "lon": -73.962431, "at": 1765000000}]
 }}
```

| Key | What it is |
|---|---|
| `ok`, `ui` | `true` and `1`, as every generic sheet answer ([adding an app](adding-an-app.md#the-phone)) |
| `status` | the day's distance in words (`places.distance_words`: "about 850 m", "about 3.2 km"), or `No movement recorded` when the day has no usable point or the distance is 0 |
| `line` | the time moving (`places.duration`) and the number of stays, joined by " · "; an empty string when there is neither |
| `controls` | always an empty list. A phone without the Movement screen draws the generic sheet: the status and the line only |
| `movement.day` | the local day answered (the places time zone: `EVE_TIMEZONE`, else the Mac's) |
| `movement.today` | today's local day |
| `movement.days` | the local days that have at least one point, newest first, at most 31 |
| `movement.distance_m`, `movement.moving_s` | whole meters and seconds, from the rule above, over the day's points |
| `movement.fixes` | how many points the day has, before any are dropped or thinned |
| `movement.points` | `[lat, lon, unix seconds, accuracy in m]`, oldest first. Latitude and longitude have 5 decimals; the time and the accuracy are integers. Points with accuracy worse than 200 m are dropped, unless no other point is left. Past 1500 points, an even stride keeps 1500, always with the first and the last. |
| `movement.stays` | the visits that overlap the day, clipped to the day, in time order: `name` (the place's name as eve says it: your name for it, Home or Work, its point of interest, its address), the place's `lat` and `lon` (5 decimals), `from` and `to` in unix seconds (`to` is null while the visit is still open and the day is today), `label` (`"home"`, `"work"` or null) |
| `movement.last_fix_age_s` | how many whole seconds old the newest point in the history is (any day), or null when there is none |
| `movement.pins` | every pin, newest first, at most 200, whatever the day: `id`, `name`, `note` (or null), `address` (the phone's name for the spot, or null), `lat` and `lon` (6 decimals), `at` in unix seconds |

A day with no data answers `ok: true` with empty lists. When the history cannot be read, the answer is
`{"ok": false, "ui": 1, "line": "The Mac could not read the movement history."}`.

## On the phone

The sheet is a map of one day (`ios/EveLink/App/MovementView.swift`), in Apple's MapKit:

- **The path** is a white line with a dark casing, so it reads over satellite imagery and over streets. Where two
  points are more than 5 minutes apart the phone was not seen: the line stops, and a dotted line joins the two
  ends. A ring marks the day's first point and a filled dot its last, unless a place's mark is already there.
- **The places** you stayed at are white squares with their names. Home and Work carry a symbol.
- **The day bar** at the top steps to the day before and the day after that have points. Today is always
  reachable.
- **The card** at the bottom has the distance (miles or kilometers, as the phone is set), the time moving, the
  places with their times, a button that shows the whole day again, and a satellite / streets switch. The map
  keeps Apple's logo and the Legal link visible above the card.
- **Pin this spot** is the card's main button. It asks for a name (optional), takes one sharp fix (GPS for up to
  8 seconds) and sends the pin. The new pin is chosen on the map. When the Mac is not reachable, the pin waits
  on the phone (20 at most) and goes with the next send; the card says so.
- **The pins** are white drop marks, on every day. Touch one, or pick it from the pins menu at the top of the
  card, and the card shows its row: the name, when you pinned it, the address, your note, **Open in Maps** and
  **Delete** (after a confirmation).
- **Tracking is on unless you pause it** (owner, 2026-12-07: "movement should always be tracking"). It starts at
  launch, when the app comes forward and when the permission arrives. **Light** / **Precise** chooses what runs
  ([the two modes](phone-location.md#battery)). **Light**, the default, records your path only while Eve Link is
  open; with the app closed the phone sends only the moves and stops iOS reports. **Precise** records the whole
  path with GPS, with the app closed too. The round button beside the switch pauses and resumes tracking. The
  line under it says what runs, and how many points and pins wait to be sent. The map follows the phone until
  you move it. While the sheet is open it reads today again every 15 seconds while tracking, every minute
  otherwise.
- With "While using the app", iOS tells eve nothing while Eve Link is closed. The card says so and has a
  **Settings** button. For the moves and stops of the whole day, choose **Always** for Eve Link in iOS's location
  settings: iOS then wakes the app after a move of about 500 m, and the app sends that fix.

The look follows the owner's two other maps: the photographed earth with no map controls and nothing that moves
by itself, and a dark casing under the line.

To look at it in the simulator with no Mac daemon, `python3 ios/EveLink/tools/fake_link.py` answers the sheet with
a made-up walk and two pins, and `-eveScreen apps -eveControl movement` opens it (`-eveTrack YES` also starts a
session, `-evePin YES` opens the newest pin's row;
[the design hook](app-chat.md#design-hook-simulator-only)).

## Privacy

- The track and the answer carry coordinates. They go only between the paired phone and this Mac, through eve's
  own tunnel, with the link token. Nothing in `bridge/src/eve_bridge/apps/movement.py` sends anything anywhere, and it makes no network call.
- Every point is kept in the places history for 30 days, in the owner-only `~/.config/eve-bridge/places.db`. **Forget location
  history** in Eve Link's Settings, or `eve-bridge places forget`, wipes it with everything else
  ([places](places.md#turning-it-off-and-forgetting)).
- On the phone, the points that wait to be sent are in one file in the app's own storage, kept out of backups
  and deleted when sharing goes off or the history is forgotten. The app's diagnostics say counts only.
- A pin that waits for the Mac is in the app's own storage, with its fix. It is deleted when it is sent, when
  sharing goes off and when the history is forgotten.
- No log line has a coordinate, a place name or a pin's name. The track route logs counts, age and accuracy. The
  sheet logs the action and counts: `movement: status, 812 fixes, 812 points, 3 stays, 2 pins`.

## How to test

```bash
uv run --project bridge --extra dev pytest -q -p no:cacheprovider -c bridge/pyproject.toml --rootdir bridge \
  bridge/tests/test_movement.py bridge/tests/test_places.py
```

Run it from the repository root, in a worktree. `bridge/tests/test_movement.py` covers the sheet with a lent
clock and made-up points: a dense walk within 5% of its real length, a sparse day, a still phone with jitter at
0 m, an empty day, the days list, the 1500-point cap, stays clipped to the day, the three switches, the registry
line, the sheet contract, and the pin and unpin actions (a pin kept with its fix, a pin sent twice, a body with no
valid fix, the log's words). `bridge/tests/test_places.py` covers `path_stats`, `record_fixes` (one transaction,
the same stays as one fix at a time, a resent point not counted twice) and the digest's distance.
`bridge/tests/test_link_chat.py` covers the track route: 200 with `kept`, the latest fix, an older batch, a resent
batch, each 400, 403, 413, 500 and the log's words. The suite never touches the real files: `bridge/tests/conftest.py` points
`EVE_PHONE_LOCATION_FILE` and `EVE_PLACES_FILE` at temporary paths.

The phone's logic is in `ios/EveLink/Tests/main.swift`: `sh ios/EveLink/Tests/run.sh` prints `MOVEMENT_OK` after
it checks which fixes a session keeps, the queue (batches of 200, a point added during a send, the 5000 cap), the
track's body, what each answer does to the queue, the sheet's decoder against the answer above (bad points
skipped, the 5-minute hole, the day's box) and the sheet's words.

## Files

| File | What it is |
|---|---|
| `bridge/src/eve_bridge/apps/movement.py` | the sheet's answer and the switch |
| `bridge/src/eve_bridge/apps/places.py` | `record_fixes`, `path_stats`, `thin` and `Places.day_track` |
| `bridge/src/eve_bridge/apps/phone_location.py` | `parse_track`: a track's body, by the rules of a fix |
| `bridge/src/eve_bridge/link/link_chat.py` | the `POST /api/link/track` route |
| `bridge/src/eve_bridge/apps/app_registry.py` | the app's line: `tools=False`, a native sheet, last in the phone's order |
| `ios/EveLink/Shared/Movement.swift` | the phone's logic: a session's rules, the queue, the track's body, the sheet's decoder and words |
| `ios/EveLink/App/MovementView.swift` | the sheet: the map, the day bar and the card |
| `ios/EveLink/App/LocationSharer.swift` | the location manager: a session, its batches, and the fix that waits for the Mac |
| `ios/EveLink/tools/fake_link.py` | the simulator's stand-in daemon: a made-up day, and a track route that counts |
