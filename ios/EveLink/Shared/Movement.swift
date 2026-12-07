// Movement (owner, 2026-12-06: "allowe me to track my movement through an app in the apps section"): the Apps tab's
// Movement sheet shows where the phone went on one day, as a path on a map, and can track a walk or a drive closely.
// This file is the logic, Foundation only, so Tests/main.swift checks it on the Mac. The map is App/MovementView.swift,
// the location manager is App/LocationSharer.swift, and the Mac's side is bridge movement.py and places.py
// (docs/movement.md).
//
//   POST /api/link/track               {"points": [{"lat", "lon", "accuracy_m", "at", "speed_mps"}, ...], "place"}
//                                      1 to 200 points -> {"ok": true, "kept": n}; 400 refused, 403 off on the Mac
//   POST /api/link/controls/movement   {"action": "status"} or {"action": "day", "day": "YYYY-MM-DD"}
//                                      -> {"ok", "status", "line", "movement": {"day", "today", "days", "distance_m",
//                                          "moving_s", "fixes", "points": [[lat, lon, unix s, accuracy m]],
//                                          "stays": [{"name", "lat", "lon", "from", "to", "label"}],
//                                          "last_fix_age_s"}}
//
// Tracking is a session the owner starts and stops in the sheet. While it runs the phone takes GPS fixes in the
// background too, keeps the ones that say something new (TrackRule), and sends them in batches. A point that cannot
// be sent waits on this phone (TrackQueue) and goes with the next batch, so a dead spot leaves no hole in the path.
// Nothing here logs a coordinate or a place.
import Foundation

// ---- tracking ------------------------------------------------------------------------------------------------------

/// Which fixes of a tracking session are kept as points of the path.
enum TrackRule {
    /// A point at least this far from the last kept one is a new point.
    static let minMove = 10.0
    /// Never two points closer in time than this (a car at speed would give several a second).
    static let minGap: TimeInterval = 2
    /// A fix vaguer than this is not a point of a path: GPS has not locked yet, or the phone is deep indoors.
    static let maxAccuracyM = 65.0
    /// Standing still, one point this often: the path then shows the stop, and eve's copy of "here" stays fresh.
    static let heartbeat: TimeInterval = 300
    /// A fix older than this when it arrives is Core Location's cached one, not where the phone is now.
    static let maxAge: TimeInterval = 60
    /// Tracking is always on, so the battery is saved another way: with no move for this long the phone rests
    /// (coarse fixes, no GPS), and a fix this far from the last point starts GPS again.
    static let stillAfter: TimeInterval = 180
    static let wakeMove = 40.0
    /// One send carries at most this many points (the Mac's limit).
    static let batch = 200
    /// A send goes out when this many points wait, or when the oldest has waited this long.
    static let flushCount = 40
    static let flushAfter: TimeInterval = 60
    /// Light tracking (the default; owner, 2026-12-07: "a more lightweight tracker for gps so its not very battery
    /// intensive") asks iOS for 100 m accuracy, which Wi-Fi and cell towers give with the GPS receiver off. Its
    /// fixes are coarser, so a point may be this vague and must be this far from the last one.
    static let lightMaxAccuracyM = 100.0
    static let lightMinMove = 30.0

    static func keep(_ fix: LocationFix, last: LocationFix?, now: Date, light: Bool = false) -> Bool {
        guard fix.accuracyM <= (light ? lightMaxAccuracyM : maxAccuracyM),
              now.timeIntervalSince(fix.at) <= maxAge else { return false }
        guard let last else { return true }
        let gap = fix.at.timeIntervalSince(last.at)
        if gap < minGap { return false }                 // also a fix older than the last one
        if gap >= heartbeat { return true }
        // A move counts when it is longer than the step and longer than half the fix's own doubt: a still phone's
        // fixes wander by a few metres, and that is not a walk.
        return moved(fix, last: last, light: light)
    }

    /// `fix` is a move from `last`, not a still phone's wander and not a standing-still point.
    static func moved(_ fix: LocationFix, last: LocationFix?, light: Bool = false) -> Bool {
        guard let last else { return true }
        return fix.distance(to: last) >= max(light ? lightMinMove : minMove, fix.accuracyM / 2)
    }

    /// The phone did not move since `lastMove`: GPS may rest.
    static func still(lastMove: Date, now: Date) -> Bool { now.timeIntervalSince(lastMove) >= stillAfter }

    /// A coarse fix that says the resting phone left where it was: farther than the wake distance and than its own
    /// doubt. With no last point, any fix wakes GPS.
    static func woke(_ fix: LocationFix, last: LocationFix?) -> Bool {
        guard let last else { return true }
        return fix.distance(to: last) > max(wakeMove, fix.accuracyM)
    }

    /// Whether to send now: enough points wait, or the first of them has waited long enough.
    static func shouldFlush(waiting: Int, oldestWaitingSince: Date?, now: Date) -> Bool {
        guard waiting > 0 else { return false }
        if waiting >= flushCount { return true }
        guard let since = oldestWaitingSince else { return true }
        return now.timeIntervalSince(since) >= flushAfter
    }
}

/// What tracking runs now. Light (the default; owner, 2026-12-07: "a lightweight form of tracking, so it's not very
/// battery-intensive and it still kind of does the job") records the path only while Eve Link is on screen. With the
/// app closed it runs no session: iOS's own move and visit reports (cell towers, no GPS, the app asleep between them)
/// are all the phone takes. Precise is the continuous path, with the app closed too.
enum TrackPlan: Equatable, Sendable {
    case off          // no session: the app's ordinary sends only
    case light        // on screen: 100 m accuracy, GPS off
    case gps          // precise: GPS, every few metres
    case resting      // precise, the phone is still: coarse fixes until it leaves

    static func plan(tracking: Bool, light: Bool, active: Bool, resting: Bool) -> TrackPlan {
        guard tracking else { return .off }
        if light { return active ? .light : .off }
        return resting ? .resting : .gps
    }

    /// The session goes on with the app closed: iOS keeps the app running, which is what costs the battery.
    var background: Bool { self == .gps || self == .resting }
}

/// One sharp fix, taken on purpose: for a pin, and when a turn starts (so "save this place" pins where the owner
/// is, not where the phone last said it was). GPS runs for a few seconds and stops.
enum SharpFix {
    /// A fix this sharp ends the wait at once.
    static let goodEnoughM = 25.0
    /// Core Location's first fix is often a cached one: older than this, it is not where the phone is now.
    static let maxAge: TimeInterval = 15
    /// How long GPS may try: for the Pin button, and for a turn (the answer must not wait on it).
    static let pinTimeout: TimeInterval = 8
    static let turnTimeout: TimeInterval = 6
    /// Never two turn fixes closer than this.
    static let turnGap: TimeInterval = 45

    static func usable(_ fix: LocationFix, now: Date) -> Bool { now.timeIntervalSince(fix.at) <= maxAge }

    /// `fix` replaces `best`: there is none yet, or it is sharper.
    static func better(_ fix: LocationFix, than best: LocationFix?) -> Bool {
        guard let best else { return true }
        return fix.accuracyM < best.accuracyM
    }

    static func done(_ best: LocationFix?) -> Bool { (best?.accuracyM ?? .infinity) <= goodEnoughM }

    static func due(last: Date?, now: Date) -> Bool { last.map { now.timeIntervalSince($0) >= turnGap } ?? true }
}

/// A pin as the phone sends it (the Movement sheet's "pin" action): the sharp fix taken for it and the owner's name.
struct PhonePinBody: Codable, Equatable, Sendable {
    static let maxName = 60
    var fix: PhoneLocationBody
    var name: String

    init(fix: PhoneLocationBody, name: String) {
        self.fix = fix
        self.name = String(name.trimmingCharacters(in: .whitespacesAndNewlines).prefix(Self.maxName))
    }

    /// The sheet's request body.
    var body: [String: Any] {
        ["action": "pin", "name": name, "note": "",
         "fix": ["lat": fix.lat, "lon": fix.lon, "accuracy_m": fix.accuracyM, "at": fix.at,
                 "place": fix.place.map { $0 as Any } ?? NSNull(),
                 "speed_mps": fix.speedMps.map { $0 as Any } ?? NSNull()] as [String: Any]]
    }
}

/// Pins the Mac does not have yet (it was not reachable), oldest first. The Mac keeps a pin it gets twice once.
struct PinQueue: Codable, Equatable, Sendable {
    static let limit = 20
    private(set) var items: [PhonePinBody] = []

    var count: Int { items.count }
    var isEmpty: Bool { items.isEmpty }
    var first: PhonePinBody? { items.first }

    mutating func add(_ pin: PhonePinBody) {
        items.append(pin)
        if items.count > Self.limit { items.removeFirst(items.count - Self.limit) }
    }

    /// Off the queue, only while it is still the head.
    mutating func sent(_ pin: PhonePinBody) {
        if items.first == pin { items.removeFirst() }
    }
}

/// What the Mac said to a pin.
enum PinReply: Equatable, Sendable {
    case saved(String)        // the name the pin got
    case refused(String)      // for good: the Mac's reason
    case retry                // not reachable: the pin waits on this phone

    static let outdated = "This eve can't keep pins yet: update it on the Mac."

    static func from(status: Int, body: Data) -> PinReply {
        let obj = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
        switch status {
        case 200:
            if obj?["ok"] as? Bool == true {
                // an older Mac answers the sheet with today and no "pinned": it kept nothing
                guard let pinned = obj?["pinned"] as? [String: Any] else { return .refused(outdated) }
                let name = AppText.trimmed(pinned["name"] as? String, PhonePinBody.maxName)
                return .saved(name.isEmpty ? "Pin" : name)
            }
            let line = AppText.trimmed(obj?["line"] as? String, 160)
            return obj?["ok"] as? Bool == false ? .refused(line.isEmpty ? "eve did not keep the pin." : line) : .retry
        case 401: return .refused("Eve Link's pairing is out of date. Pair again.")
        case 403, 404: return .refused(outdated)
        default: return .retry
        }
    }
}

enum PinRequests {
    static func pin(_ ep: ChatEndpoint, _ pin: PhonePinBody) -> URLRequest {
        var r = ControlsRequests.press(ep, .movement, body: pin.body)
        r.timeoutInterval = 20
        return r
    }
}

/// The points not on the Mac yet, oldest first. Capped: past `limit` the oldest go (about three hours of driving).
struct TrackQueue: Codable, Equatable, Sendable {
    static let limit = 5000
    private(set) var items: [PhoneLocationBody] = []
    /// How many points the cap has dropped since the queue was last empty.
    private(set) var dropped = 0

    var count: Int { items.count }
    var isEmpty: Bool { items.isEmpty }

    mutating func add(_ fix: LocationFix) {
        items.append(PhoneLocationBody(fix, place: nil))
        if items.count > Self.limit {
            let over = items.count - Self.limit
            items.removeFirst(over)
            dropped += over
        }
    }

    /// The next send: the oldest points, at most `TrackRule.batch`.
    func next() -> [PhoneLocationBody] { Array(items.prefix(TrackRule.batch)) }

    /// The Mac has these (or refused them for good): off the queue. Only while they are still its head, so points
    /// added during the send are never dropped with them.
    mutating func sent(_ batch: [PhoneLocationBody]) {
        guard !batch.isEmpty, items.count >= batch.count, Array(items.prefix(batch.count)) == batch else { return }
        items.removeFirst(batch.count)
        if items.isEmpty { dropped = 0 }
    }
}

/// One batch's request body: the points oldest first, and the phone's name for where the newest one is.
struct PhoneTrackBody: Equatable, Sendable {
    var points: [PhoneLocationBody]
    var place: String?

    func json() -> Data {
        struct Point: Encodable {
            var lat: Double, lon: Double, accuracyM: Double, at: String, speedMps: Double?
            enum CodingKeys: String, CodingKey {
                case lat, lon, at
                case accuracyM = "accuracy_m"
                case speedMps = "speed_mps"
            }
            func encode(to encoder: Encoder) throws {
                var c = encoder.container(keyedBy: CodingKeys.self)
                try c.encode(lat, forKey: .lat)
                try c.encode(lon, forKey: .lon)
                try c.encode(accuracyM, forKey: .accuracyM)
                try c.encode(at, forKey: .at)
                try c.encode(speedMps, forKey: .speedMps)        // null, not left out
            }
        }
        struct Body: Encodable {
            var points: [Point]
            var place: String?
            enum CodingKeys: String, CodingKey { case points, place }
            func encode(to encoder: Encoder) throws {
                var c = encoder.container(keyedBy: CodingKeys.self)
                try c.encode(points, forKey: .points)
                try c.encode(place, forKey: .place)
            }
        }
        let trimmed = place?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let body = Body(points: points.map { Point(lat: $0.lat, lon: $0.lon, accuracyM: $0.accuracyM, at: $0.at,
                                                   speedMps: $0.speedMps) },
                        place: trimmed.isEmpty ? nil : String(trimmed.prefix(PlaceRule.maxLength)))
        let e = JSONEncoder()
        e.outputFormatting = [.sortedKeys]
        return (try? e.encode(body)) ?? Data("{}".utf8)
    }
}

/// What a batch's answer means for the queue.
enum TrackOutcome: Equatable, Sendable {
    case sent          // 200: off the queue
    case drop          // 400 (refused), 403 (off on the Mac), 404 (a Mac without the route): off the queue for good
    case retry         // anything else: the points stay, the next send tries again

    static func from(_ reply: LocationReply) -> TrackOutcome {
        switch reply {
        case .ok: .sent
        case .rejected, .offOnMac, .outdated: .drop
        case .refused, .unreachable, .failed: .retry
        }
    }
}

extension LocationRequests {
    static func track(_ ep: ChatEndpoint, _ body: PhoneTrackBody) -> URLRequest {
        var r = URLRequest(url: ep.base.appending(components: "api", "link", "track"))
        r.httpMethod = "POST"
        r.setValue("Bearer \(ep.token)", forHTTPHeaderField: "Authorization")
        r.setValue("application/json", forHTTPHeaderField: "Accept")
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        r.httpBody = body.json()
        r.timeoutInterval = 20
        r.cachePolicy = .reloadIgnoringLocalCacheData
        return r
    }
}

// ---- the sheet's answer --------------------------------------------------------------------------------------------

/// One day of movement, as the Mac's Movement panel answers it.
struct MovementDay: Equatable, Sendable {
    struct Point: Equatable, Sendable {
        var lat: Double
        var lon: Double
        var at: TimeInterval          // unix seconds
        var accuracyM: Double
    }

    struct Stay: Equatable, Sendable, Identifiable {
        var name: String
        var lat: Double
        var lon: Double
        var from: Date
        var to: Date?                 // nil: still there
        var label: String?            // "home", "work" or nil

        var id: String { "\(Int(from.timeIntervalSince1970))-\(name)" }
    }

    /// A spot the owner pinned (any day: the sheet shows every pin).
    struct Pin: Equatable, Sendable, Identifiable {
        var id: Int
        var name: String
        var note: String?
        var address: String?
        var lat: Double
        var lon: Double
        var at: Date

        /// The line under the name: the address when it says more than the name does.
        var detail: String? { address.flatMap { $0 == name ? nil : $0 } }
    }

    var day: String                   // "YYYY-MM-DD", the Mac's local day
    var today: String
    var days: [String]                // days that have fixes, newest first
    var distanceM: Double
    var movingS: Double
    var fixes: Int
    var points: [Point]
    var stays: [Stay]
    /// Every pin, newest first; empty from a Mac that keeps none.
    var pins: [Pin] = []
    var lastFixAgeS: Double?
    /// The Mac's own words, for the line a sheet shows when it has nothing else.
    var status: String
    var line: String

    /// A gap between two points longer than this is a hole in what the phone knew: the path is not drawn through it
    /// as if the phone had walked the straight line.
    static let gap: TimeInterval = 300
    static let maxPoints = 2000
    static let maxStays = 60
    static let maxDays = 62
    static let maxPins = 200

    static func decode(_ data: Data) -> MovementDay? {
        guard let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              obj["ok"] as? Bool == true, let m = obj["movement"] as? [String: Any],
              let day = m["day"] as? String, MovementWords.date(day) != nil else { return nil }
        let today = (m["today"] as? String).flatMap { MovementWords.date($0) != nil ? $0 : nil } ?? day
        var points: [Point] = []
        for raw in (m["points"] as? [Any] ?? []).prefix(maxPoints) {
            guard let p = raw as? [Any], p.count >= 3,
                  let lat = AppControl.number(p[0]), let lon = AppControl.number(p[1]),
                  let at = AppControl.number(p[2]),
                  lat.isFinite, lon.isFinite, (-90...90).contains(lat), (-180...180).contains(lon), at > 0
            else { continue }
            let acc = p.count > 3 ? AppControl.number(p[3]) ?? 0 : 0
            if let last = points.last, at < last.at { continue }       // out of order: not part of the path
            points.append(Point(lat: lat, lon: lon, at: at, accuracyM: max(0, acc)))
        }
        var stays: [Stay] = []
        for raw in (m["stays"] as? [Any] ?? []).prefix(maxStays) {
            guard let s = raw as? [String: Any],
                  let lat = AppControl.number(s["lat"]), let lon = AppControl.number(s["lon"]),
                  let from = AppControl.number(s["from"]),
                  (-90...90).contains(lat), (-180...180).contains(lon) else { continue }
            let name = AppText.trimmed(s["name"] as? String, 60)
            let to = AppControl.number(s["to"]).map { Date(timeIntervalSince1970: $0) }
            let label = (s["label"] as? String).flatMap { ["home", "work"].contains($0) ? $0 : nil }
            stays.append(Stay(name: name.isEmpty ? "A place" : name, lat: lat, lon: lon,
                              from: Date(timeIntervalSince1970: from), to: to, label: label))
        }
        var pins: [Pin] = []
        for raw in (m["pins"] as? [Any] ?? []).prefix(maxPins) {
            guard let p = raw as? [String: Any], let id = AppControl.number(p["id"]), id >= 1, id == id.rounded(),
                  let lat = AppControl.number(p["lat"]), let lon = AppControl.number(p["lon"]),
                  let at = AppControl.number(p["at"]), at > 0,
                  (-90...90).contains(lat), (-180...180).contains(lon), !pins.contains(where: { $0.id == Int(id) })
            else { continue }
            let name = AppText.trimmed(p["name"] as? String, PhonePinBody.maxName)
            let note = AppText.trimmed(p["note"] as? String, 200)
            let address = AppText.trimmed(p["address"] as? String, 120)
            pins.append(Pin(id: Int(id), name: name.isEmpty ? "Pin" : name, note: note.isEmpty ? nil : note,
                            address: address.isEmpty ? nil : address, lat: lat, lon: lon,
                            at: Date(timeIntervalSince1970: at)))
        }
        let days = (m["days"] as? [Any] ?? []).compactMap { $0 as? String }
            .filter { MovementWords.date($0) != nil }.prefix(maxDays)
        return MovementDay(day: day, today: today, days: Array(days),
                           distanceM: max(0, AppControl.number(m["distance_m"]) ?? 0),
                           movingS: max(0, AppControl.number(m["moving_s"]) ?? 0),
                           fixes: Int(max(0, AppControl.number(m["fixes"]) ?? 0)),
                           points: points, stays: stays, pins: pins,
                           lastFixAgeS: AppControl.number(m["last_fix_age_s"]).map { max(0, $0) },
                           status: AppText.trimmed(obj["status"] as? String, 80),
                           line: AppText.trimmed(obj["line"] as? String, 160))
    }

    /// The path in runs the phone really followed: a new run starts after a gap in time. A lone point is a run of one.
    var runs: [[Point]] {
        var out: [[Point]] = []
        for p in points {
            if let last = out.last?.last, p.at - last.at <= Self.gap {
                out[out.count - 1].append(p)
            } else {
                out.append([p])
            }
        }
        return out
    }

    /// The jumps between runs, each from the end of one to the start of the next: where the phone was not seen.
    var jumps: [(from: Point, to: Point)] {
        let r = runs
        guard r.count > 1 else { return [] }
        return (1..<r.count).compactMap { i in
            guard let a = r[i - 1].last, let b = r[i].first else { return nil }
            return (a, b)
        }
    }

    /// The box that holds every point and stay: (south, west, north, east), nil when the day has neither.
    var box: (south: Double, west: Double, north: Double, east: Double)? {
        let lats = points.map(\.lat) + stays.map(\.lat)
        let lons = points.map(\.lon) + stays.map(\.lon)
        guard let s = lats.min(), let n = lats.max(), let w = lons.min(), let e = lons.max() else { return nil }
        return (s, w, n, e)
    }

    var isToday: Bool { day == today }
    var isEmpty: Bool { points.isEmpty && stays.isEmpty }

    /// The day before this one that has fixes, and the one after (today counts even when it has none yet).
    var older: String? { days.filter { $0 < day }.max() }
    var newer: String? {
        let later = days.filter { $0 > day }.min()
        if let later { return later }
        return day < today ? today : nil
    }
}

/// The Movement panel's answer: a day, or the Mac's own words for why it has none (the history could not be read).
enum MovementAnswer: Equatable, Sendable {
    case day(MovementDay)
    case refused(String)

    static let noWords = "The Mac has no movement to show."

    static func decode(_ data: Data) -> MovementAnswer? {
        if let day = MovementDay.decode(data) { return .day(day) }
        guard let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              obj["ok"] as? Bool == false else { return nil }
        let line = AppText.trimmed(obj["line"] as? String, 160)
        return .refused(line.isEmpty ? noWords : line)
    }
}

/// The sheet's words. Pure, so the tests pin them.
enum MovementWords {
    /// "YYYY-MM-DD" as a calendar date (noon UTC of that day), or nil when it is not one.
    static func date(_ day: String) -> Date? {
        let parts = day.split(separator: "-").compactMap { Int($0) }
        guard day.count == 10, parts.count == 3, (2000...2200).contains(parts[0]), (1...12).contains(parts[1]),
              (1...31).contains(parts[2]) else { return nil }
        var c = DateComponents()
        c.year = parts[0]; c.month = parts[1]; c.day = parts[2]; c.hour = 12
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "UTC")!
        guard let d = cal.date(from: c), cal.component(.day, from: d) == parts[2] else { return nil }   // no Feb 30
        return d
    }

    /// "Today", "Yesterday", or "Sat, Dec 6".
    static func title(day: String, today: String, locale: Locale = Locale(identifier: "en_US")) -> String {
        if day == today { return "Today" }
        guard let d = date(day), let t = date(today) else { return day }
        if abs(t.timeIntervalSince(d) - 86_400) < 3600 { return "Yesterday" }
        let f = DateFormatter()
        f.locale = locale
        f.timeZone = TimeZone(identifier: "UTC")
        f.setLocalizedDateFormatFromTemplate("EEEMMMd")
        return f.string(from: d)
    }

    /// "850 m" / "3.2 km" / "12 km", or "0.5 mi" / "3.2 mi" / "12 mi" (and feet under a tenth of a mile).
    static func distance(_ meters: Double, metric: Bool) -> String {
        let m = max(0, meters)
        if metric {
            if m < 1000 { return "\(Int((m / 10).rounded() * 10)) m" }
            let km = m / 1000
            return km < 10 ? String(format: "%.1f km", km) : "\(Int(km.rounded())) km"
        }
        let mi = m / 1609.344
        if mi < 0.1 { return "\(Int((m * 3.28084 / 10).rounded() * 10)) ft" }
        return mi < 10 ? String(format: "%.1f mi", mi) : "\(Int(mi.rounded())) mi"
    }

    /// "under a minute" / "41 min" / "1 h 5 min" / "3 h".
    static func duration(_ seconds: Double) -> String {
        let minutes = Int((max(0, seconds) / 60).rounded())
        if minutes < 1 { return "under a minute" }
        if minutes < 60 { return "\(minutes) min" }
        let h = minutes / 60, m = minutes % 60
        return m == 0 ? "\(h) h" : "\(h) h \(m) min"
    }

    /// The line under the distance: "Moving 41 min · 3 places", either half alone, or "" for nothing.
    static func summary(movingS: Double, stays: Int) -> String {
        var parts: [String] = []
        if movingS >= 60 { parts.append("Moving \(duration(movingS))") }
        if stays > 0 { parts.append(stays == 1 ? "1 place" : "\(stays) places") }
        return parts.joined(separator: " · ")
    }

    /// A tracking session's clock: "0:07", "12:40", "1:05:09".
    static func clock(_ seconds: Double) -> String {
        let s = Int(max(0, seconds))
        let h = s / 3600, m = (s % 3600) / 60, sec = s % 60
        return h > 0 ? String(format: "%d:%02d:%02d", h, m, sec) : String(format: "%d:%02d", m, sec)
    }
}
