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

    var day: String                   // "YYYY-MM-DD", the Mac's local day
    var today: String
    var days: [String]                // days that have fixes, newest first
    var distanceM: Double
    var movingS: Double
    var fixes: Int
    var points: [Point]
    var stays: [Stay]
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
        let days = (m["days"] as? [Any] ?? []).compactMap { $0 as? String }
            .filter { MovementWords.date($0) != nil }.prefix(maxDays)
        return MovementDay(day: day, today: today, days: Array(days),
                           distanceM: max(0, AppControl.number(m["distance_m"]) ?? 0),
                           movingS: max(0, AppControl.number(m["moving_s"]) ?? 0),
                           fixes: Int(max(0, AppControl.number(m["fixes"]) ?? 0)),
                           points: points, stays: stays,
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
