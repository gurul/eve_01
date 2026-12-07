// Movement (docs/movement.md; owner, 2026-12-06: "allowe me to track my movement through an app in the apps section"):
// one day of where the phone went, as a path on a map, with the places it stayed at and a switch that tracks a walk or
// a drive closely. The Mac keeps the history and answers one day at a time (Shared/Movement.swift has the wire and
// the words; App/LocationSharer.swift runs a tracking session).
//
// Pins (owner, 2026-12-07: "maybe I'm at a cool place, and I don't really know the location. I don't want to go
// through Google Maps and save it to Notes"): Pin this spot keeps where the phone is right now, with a name or
// without one. Every pin is on the map whatever the day; a pin's row opens it in Maps or deletes it.
//
// The look follows the owner's two other maps. From the Circles globe: the photographed earth on true black, no map
// controls, Apple's logo and Legal left uncovered above the card, and nothing that moves by itself. From harborline:
// a satellite / streets switch, and a dark casing under the line so it reads over imagery.
import MapKit
import SwiftUI
import UIKit

struct MovementControls: View {
    let client: WorkClient
    @ObservedObject private var location = LocationSharer.shared
    @State private var day: MovementDay?
    @State private var loading = false
    @State private var problem: String?
    @State private var position: MapCameraPosition = .automatic
    @State private var framed: String?              // the day the camera was last fitted to
    @State private var chosen: MovementDay.Pin?     // the pin whose row the card shows
    @State private var naming = false               // the name question is up
    @State private var pinName = ""
    @State private var pinSaid: String?             // what the last pin did, in words
    @State private var pinned = 0                   // counts pins kept, for the haptic
    @State private var deleting: MovementDay.Pin?
    @AppStorage("movement.satellite") private var satellite = true
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase

    /// How often the open sheet reads today again: a session's path grows, an ordinary day changes slowly.
    private var poll: Duration { location.tracking ? .seconds(15) : .seconds(60) }
    private var metric: Bool { Locale.current.measurementSystem == .metric }

    var body: some View {
        map
            // The card is the map's bottom inset. The map still draws under it, but Apple's logo and Legal stay
            // visible above it (as on the Circles globe) and the camera frames a day in the part the card leaves free.
            .safeAreaInset(edge: .bottom, spacing: 10) {
                card.padding(.horizontal, 12).padding(.bottom, 8)
            }
            .overlay(alignment: .top) { dayBar.padding(.top, 8) }
            .background(Color.black.ignoresSafeArea())
        .task(id: location.tracking) {
            await load(day?.day)
            while !Task.isCancelled {
                try? await Task.sleep(for: poll)
                if Task.isCancelled { break }
                if scenePhase == .active, day?.isToday ?? true { await load(day?.day, quiet: true) }
            }
        }
        #if DEBUG && targetEnvironment(simulator)
        .task { if DesignHook.track { location.startTracking() } }
        #endif
        .onChange(of: location.tracking) { _, on in
            // A session follows the phone until the owner moves the map.
            if on {
                move(to: .userLocation(fallback: .automatic))
            } else {
                framed = nil            // the session is over: the next read shows the whole day, with its new path
            }
        }
        .sensoryFeedback(.selection, trigger: day?.day)
        .sensoryFeedback(.impact(weight: .medium), trigger: location.tracking)
        .sensoryFeedback(.success, trigger: pinned)
        .alert("Pin this spot", isPresented: $naming) {
            TextField("Name (optional)", text: $pinName)
            Button("Save") { Task { await savePin() } }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("eve keeps where you are right now. With no name, the pin gets the place's name or its address.")
        }
        .confirmationDialog("Delete this pin?", isPresented: Binding(get: { deleting != nil },
                                                                     set: { if !$0 { deleting = nil } }),
                            titleVisibility: .visible, presenting: deleting) { pin in
            Button("Delete \(pin.name)", role: .destructive) { Task { await delete(pin) } }
            Button("Cancel", role: .cancel) {}
        }
    }

    // ---- the map ---------------------------------------------------------------------------------------------------

    private var map: some View {
        let lines = day.map(MovementLines.init) ?? MovementLines()
        return Map(position: $position, interactionModes: [.pan, .zoom, .rotate]) {
            // Where the phone was not seen between two runs: a dotted line, not a walked one.
            ForEach(lines.jumps) { jump in
                MapPolyline(coordinates: jump.coordinates)
                    .stroke(Color.black.opacity(0.6), style: StrokeStyle(lineWidth: 6, lineCap: .round, dash: [0.1, 10]))
            }
            ForEach(lines.jumps) { jump in
                MapPolyline(coordinates: jump.coordinates)
                    .stroke(Color.white.opacity(0.9), style: StrokeStyle(lineWidth: 3, lineCap: .round, dash: [0.1, 10]))
            }
            // The path: white over a dark casing, so it reads over imagery and over streets.
            ForEach(lines.runs) { run in
                MapPolyline(coordinates: run.coordinates)
                    .stroke(Color.black.opacity(0.7), style: StrokeStyle(lineWidth: 7, lineCap: .round, lineJoin: .round))
            }
            ForEach(lines.runs) { run in
                MapPolyline(coordinates: run.coordinates)
                    .stroke(Color.white, style: StrokeStyle(lineWidth: 3, lineCap: .round, lineJoin: .round))
            }
            ForEach(lines.dots) { dot in
                Annotation("", coordinate: dot.coordinate, anchor: .center) { PathDot(filled: dot.filled) }
            }
            ForEach(day?.stays ?? []) { stay in
                Annotation(stay.name, coordinate: CLLocationCoordinate2D(latitude: stay.lat, longitude: stay.lon),
                           anchor: .center) {
                    StayMark(label: stay.label)
                }
            }
            // The pins: every one, whatever the day. A pin is a button: its row comes up in the card.
            ForEach(day?.pins ?? []) { pin in
                Annotation(pin.name, coordinate: CLLocationCoordinate2D(latitude: pin.lat, longitude: pin.lon),
                           anchor: .bottom) {
                    Button { choose(pin) } label: { PinMark(chosen: chosen?.id == pin.id) }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Pin: \(pin.name)")
                }
            }
            if location.permission.granted { UserAnnotation() }
        }
        .mapStyle(satellite ? .hybrid(elevation: .realistic, pointsOfInterest: .excludingAll, showsTraffic: false)
                            : .standard(elevation: .flat, pointsOfInterest: .excludingAll, showsTraffic: false))
        .mapControls {}
        .accessibilityLabel("Map of where you moved")
    }

    private func move(to target: MapCameraPosition) {
        if reduceMotion {
            position = target
        } else {
            withAnimation(.easeInOut(duration: 0.5)) { position = target }
        }
    }

    /// Fit the camera to the day: its points and stays with room around them, or the phone when the day is empty.
    private func frame(_ d: MovementDay) {
        guard let box = d.box else {
            move(to: location.permission.granted ? .userLocation(fallback: .automatic) : .automatic)
            return
        }
        let a = MKMapPoint(CLLocationCoordinate2D(latitude: box.south, longitude: box.west))
        let b = MKMapPoint(CLLocationCoordinate2D(latitude: box.north, longitude: box.east))
        var rect = MKMapRect(x: min(a.x, b.x), y: min(a.y, b.y), width: abs(b.x - a.x), height: abs(b.y - a.y))
        // One point, or a short walk: never closer than about 400 m across.
        let least = MKMapPointsPerMeterAtLatitude((box.south + box.north) / 2) * 400
        if rect.size.width < least { rect = rect.insetBy(dx: -(least - rect.size.width) / 2, dy: 0) }
        if rect.size.height < least { rect = rect.insetBy(dx: 0, dy: -(least - rect.size.height) / 2) }
        rect = rect.insetBy(dx: -rect.size.width * 0.2, dy: -rect.size.height * 0.2)
        move(to: .rect(rect))
    }

    /// Show a pin's row and bring the map to it, about 600 m across.
    private func choose(_ pin: MovementDay.Pin) {
        chosen = pin
        pinSaid = nil
        move(to: .region(MKCoordinateRegion(center: CLLocationCoordinate2D(latitude: pin.lat, longitude: pin.lon),
                                            latitudinalMeters: 600, longitudinalMeters: 600)))
    }

    // ---- the day bar -----------------------------------------------------------------------------------------------

    private var dayBar: some View {
        HStack(spacing: 4) {
            Button { Task { await load(day?.older) } } label: {
                Image(systemName: "chevron.left").frame(width: 40, height: 40)
            }
            .disabled(day?.older == nil || loading)
            .opacity(day?.older == nil ? 0.3 : 1)
            .accessibilityLabel("Earlier day")
            Group {
                if let day {
                    Text(MovementWords.title(day: day.day, today: day.today, locale: .current))
                } else {
                    Text("Today")
                }
            }
            .font(.subheadline.weight(.semibold))
            .frame(minWidth: 96)
            Button { Task { await load(day?.newer) } } label: {
                Image(systemName: "chevron.right").frame(width: 40, height: 40)
            }
            .disabled(day?.newer == nil || loading)
            .opacity(day?.newer == nil ? 0.3 : 1)
            .accessibilityLabel("Later day")
        }
        .foregroundStyle(.white)
        .padding(.horizontal, 4)
        .background(Capsule().fill(Color.black.opacity(0.72)))
        .overlay(Capsule().strokeBorder(Color.white.opacity(0.12), lineWidth: 1))
    }

    // ---- the card --------------------------------------------------------------------------------------------------

    private var card: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(headline)
                        .font(.title2.weight(.semibold))
                        .foregroundStyle(.white)
                        .contentTransition(.numericText())
                    if !subline.isEmpty {
                        Text(subline).font(.subheadline).foregroundStyle(.white.opacity(0.6))
                    }
                }
                .accessibilityElement(children: .combine)
                Spacer(minLength: 8)
                if let pins = day?.pins, !pins.isEmpty {
                    Menu {
                        ForEach(pins.prefix(30)) { pin in
                            Button(pin.name, systemImage: "mappin") { choose(pin) }
                        }
                    } label: { Image(systemName: "mappin.and.ellipse") }
                        .buttonStyle(MapButtonStyle())
                        .accessibilityLabel("Your pins, \(pins.count)")
                }
                Button { if let day { frame(day) } } label: { Image(systemName: "scope") }
                    .buttonStyle(MapButtonStyle())
                    .disabled(day?.box == nil)
                    .accessibilityLabel("Show the whole day")
                Button { satellite.toggle() } label: { Image(systemName: satellite ? "map" : "globe.americas.fill") }
                    .buttonStyle(MapButtonStyle())
                    .accessibilityLabel(satellite ? "Show streets" : "Show satellite")
            }
            if let chosen {
                pinRow(chosen)
            } else if let day, !day.stays.isEmpty {
                stays(day)
            }
            trackRow
            if let note = permissionNote {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(note).font(.footnote).foregroundStyle(.white.opacity(0.6))
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 4)
                    Button("Settings") { location.openSettings() }
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(.white)
                }
            }
            if let pinSaid {
                Text(pinSaid).font(.footnote).foregroundStyle(.white.opacity(0.6))
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let line = problem ?? location.trackProblem {
                Text(line).font(.footnote).foregroundStyle(.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(16)
        .background(RoundedRectangle(cornerRadius: 22, style: .continuous).fill(Color.black.opacity(0.92)))
        .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous).strokeBorder(Color.white.opacity(0.1), lineWidth: 1))
    }

    private var headline: String {
        guard let day else { return loading || problem == nil ? "Loading…" : "Not loaded" }
        if day.points.isEmpty { return "No movement recorded" }
        return MovementWords.distance(day.distanceM, metric: metric)
    }

    private var subline: String {
        guard let day else { return "" }
        let words = MovementWords.summary(movingS: day.movingS, stays: day.stays.count)
        if !words.isEmpty { return words }
        return day.points.isEmpty && day.isToday ? "Open Eve Link or start tracking to record where you go." : ""
    }

    /// The places of the day, in order, with their times. Three rows show; the rest scroll.
    private func stays(_ day: MovementDay) -> some View {
        ScrollView {
            VStack(spacing: 8) {
                ForEach(day.stays) { stay in
                    HStack(spacing: 10) {
                        StayMark(label: stay.label, size: 10)
                        Text(stay.name).font(.subheadline).foregroundStyle(.white).lineLimit(1)
                        Spacer(minLength: 8)
                        Text(times(stay)).font(.subheadline.monospacedDigit()).foregroundStyle(.white.opacity(0.6))
                    }
                    .accessibilityElement(children: .combine)
                }
            }
        }
        .frame(maxHeight: min(CGFloat(day.stays.count), 3) * 28)
        .scrollBounceBehavior(.basedOnSize)
    }

    private func times(_ stay: MovementDay.Stay) -> String {
        let from = stay.from.formatted(date: .omitted, time: .shortened)
        guard let to = stay.to else { return "\(from) – now" }
        return "\(from) – \(to.formatted(date: .omitted, time: .shortened))"
    }

    /// A chosen pin: its name, when it was pinned and its address, the owner's note, and what to do with it.
    private func pinRow(_ pin: MovementDay.Pin) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 10) {
                PinMark(chosen: false, size: 22).padding(.top, 1)
                VStack(alignment: .leading, spacing: 2) {
                    Text(pin.name).font(.subheadline.weight(.semibold)).foregroundStyle(.white).lineLimit(2)
                    Text(pinLine(pin)).font(.footnote).foregroundStyle(.white.opacity(0.6))
                        .fixedSize(horizontal: false, vertical: true)
                    if let note = pin.note {
                        Text(note).font(.footnote).foregroundStyle(.white.opacity(0.8))
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .accessibilityElement(children: .combine)
                Spacer(minLength: 8)
                Button { chosen = nil } label: { Image(systemName: "xmark") }
                    .buttonStyle(MapButtonStyle())
                    .accessibilityLabel("Close the pin")
            }
            HStack(spacing: 8) {
                Button { openInMaps(pin) } label: {
                    Label("Open in Maps", systemImage: "arrow.triangle.turn.up.right.circle")
                        .frame(maxWidth: .infinity, minHeight: 44)
                }
                .foregroundStyle(.white)
                .background(Capsule().fill(Color.white.opacity(0.14)))
                Button { deleting = pin } label: {
                    Label("Delete", systemImage: "trash").frame(minWidth: 96, minHeight: 44)
                }
                .foregroundStyle(.red)
                .background(Capsule().fill(Color.white.opacity(0.14)))
            }
            .font(.subheadline.weight(.semibold))
            .buttonStyle(.plain)
        }
    }

    private func pinLine(_ pin: MovementDay.Pin) -> String {
        let when = pin.at.formatted(date: .abbreviated, time: .shortened)
        return pin.detail.map { "\(when) · \($0)" } ?? when
    }

    private func openInMaps(_ pin: MovementDay.Pin) {
        var parts = URLComponents(string: "https://maps.apple.com/")
        parts?.queryItems = [URLQueryItem(name: "ll", value: String(format: "%.6f,%.6f", pin.lat, pin.lon)),
                             URLQueryItem(name: "q", value: pin.name)]
        if let url = parts?.url { UIApplication.shared.open(url) }
    }

    /// Pin this spot, then how tracking runs: Light or Precise, and its pause.
    private var trackRow: some View {
        VStack(alignment: .leading, spacing: 8) {
            Button {
                pinName = ""
                naming = true
            } label: {
                HStack(spacing: 8) {
                    if location.pinning {
                        ProgressView().tint(.black)
                        Text("Finding where you are…")
                    } else {
                        Image(systemName: "mappin.and.ellipse")
                        Text("Pin this spot")
                    }
                }
                .font(.body.weight(.semibold))
                .foregroundStyle(Color.black)
                .frame(maxWidth: .infinity, minHeight: 48)
                .background(Capsule().fill(Color.white))
            }
            .buttonStyle(.plain)
            .disabled(location.pinning)
            .accessibilityHint("Saves where you are right now")
            HStack(spacing: 8) {
                Picker("Tracking accuracy", selection: Binding(get: { location.trackLight },
                                                               set: { location.setTrackLight($0) })) {
                    Text("Light").tag(true)
                    Text("Precise").tag(false)
                }
                .pickerStyle(.segmented)
                .disabled(!location.tracking)
                Button {
                    if location.tracking {
                        location.stopTracking()
                        Task { await load(day?.today) }
                    } else if !location.startTracking() {
                        problem = "Turn on Share location in Eve Link's settings first."
                    } else {
                        problem = nil
                    }
                } label: { Image(systemName: location.tracking ? "pause.fill" : "play.fill") }
                    .buttonStyle(MapButtonStyle())
                    .accessibilityLabel(location.tracking ? "Pause tracking" : "Resume tracking")
                    .accessibilityHint(location.tracking ? "Stops recording your path until you resume it"
                                                         : "Records your path again")
            }
            Text(trackLine).font(.footnote).foregroundStyle(.white.opacity(0.6))
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var trackLine: String {
        guard location.tracking else {
            return location.trackPaused ? "Tracking is paused: eve records no path. Pins still work."
                                        : "Tracking starts when Eve Link can use your location."
        }
        let state = location.trackLight
            ? "Light: your path while Eve Link is open. Closed, only the moves and stops iOS reports. Low battery use"
            : (location.trackResting ? "Precise: your whole path. GPS rests while you are still"
                                     : "Precise: your whole path, with GPS. More battery use")
        var parts = [state]
        if location.trackWaiting > 0 {
            parts.append(location.trackWaiting == 1 ? "1 point waiting to send" : "\(location.trackWaiting) points waiting to send")
        }
        if location.pinsWaiting > 0 {
            parts.append(location.pinsWaiting == 1 ? "1 pin waiting to send" : "\(location.pinsWaiting) pins waiting to send")
        }
        return parts.joined(separator: " · ")
    }

    /// Why the day may be thin, and where to change it. nil when eve sees the phone all day.
    private var permissionNote: String? {
        if !location.enabled { return "Share location is off, so eve records nothing and cannot pin." }
        switch location.permission {
        case .always: return nil
        case .whileUsing:
            return "iOS tells eve nothing while Eve Link is closed. For the moves and stops of the whole day, choose Always."
        case .notAsked: return "Eve Link has not asked for your location yet."
        case .denied, .restricted: return "Eve Link may not use your location."
        }
    }

    // ---- pins ------------------------------------------------------------------------------------------------------

    /// The name question's Save: one sharp fix, then the pin. The new pin is chosen, so the map shows where it went.
    private func savePin() async {
        problem = nil
        pinSaid = nil
        switch await location.pin(name: pinName) {
        case .saved(let name):
            pinned += 1
            await load(day?.day, quiet: true)
            if let pin = day?.pins.first(where: { $0.name == name }) ?? day?.pins.first {
                choose(pin)
            } else {
                pinSaid = "Pinned: \(name)"
            }
        case .waiting:
            pinned += 1
            pinSaid = "Pinned on this phone. It goes to eve when the Mac is reachable."
        case .failed(let why):
            problem = why
        }
    }

    private func delete(_ pin: MovementDay.Pin) async {
        deleting = nil
        switch await client.movementUnpin(id: pin.id) {
        case .success(.day(let d)):
            // the answer is today: keep the day that is shown, with the pins that are left
            if var shown = day, shown.day != d.day {
                shown.pins = d.pins
                day = shown
            } else {
                day = d
            }
            if chosen?.id == pin.id { chosen = nil }
            problem = nil
        case .success(.refused(let line)): problem = line
        case .failure(let f): problem = f.message
        }
    }

    // ---- reading ---------------------------------------------------------------------------------------------------

    /// Read one day (nil: today). `quiet` is the poll: no spinner, and a failure keeps what is shown.
    private func load(_ which: String?, quiet: Bool = false) async {
        if !quiet { loading = true }
        defer { if !quiet { loading = false } }
        switch await client.movement(day: which) {
        case .success(.refused(let line)):
            if !quiet { problem = line }
        case .success(.day(let d)):
            day = d
            problem = nil
            // a chosen pin follows the answer: gone when it was deleted elsewhere (eve was asked to forget it)
            if let id = chosen?.id { chosen = d.pins.first { $0.id == id } }
            #if DEBUG && targetEnvironment(simulator)
            if DesignHook.pin, chosen == nil, framed == nil, let pin = d.pins.first { chosen = pin }
            #endif
            // Fit the camera when the day changes, or when a day that was empty gets its first point. A poll of the
            // same day leaves the map where the owner put it.
            let key = d.box == nil ? "\(d.day)-empty" : d.day
            if framed != key {
                framed = key
                // In a session, today follows the phone; any other day, and today without one, shows the whole day.
                if location.tracking && d.isToday {
                    move(to: .userLocation(fallback: .automatic))
                } else {
                    frame(d)
                }
            }
        case .failure(let f):
            if !quiet { problem = f.message }
        }
    }
}

// ---- the map's marks -----------------------------------------------------------------------------------------------

/// The day as what the map draws: runs of two or more points as lines, lone points as dots, the jumps between runs,
/// and the day's first and last point.
private struct MovementLines {
    struct Line: Identifiable {
        let id: Int
        let coordinates: [CLLocationCoordinate2D]
    }
    struct Dot: Identifiable {
        let id: String
        let coordinate: CLLocationCoordinate2D
        let filled: Bool
    }

    var runs: [Line] = []
    var jumps: [Line] = []
    var dots: [Dot] = []
    /// A dot this near a place's mark is left out, in metres.
    static let onAStay = 40.0

    init() {}

    init(_ day: MovementDay) {
        func c(_ p: MovementDay.Point) -> CLLocationCoordinate2D {
            CLLocationCoordinate2D(latitude: p.lat, longitude: p.lon)
        }
        for (i, run) in day.runs.enumerated() {
            if run.count > 1 {
                runs.append(Line(id: i, coordinates: run.map(c)))
            } else if let p = run.first {
                dots.append(Dot(id: "lone-\(i)", coordinate: c(p), filled: false))
            }
        }
        jumps = day.jumps.enumerated().map { Line(id: $0.offset, coordinates: [c($0.element.from), c($0.element.to)]) }
        if let first = day.points.first, day.points.count > 1 {
            dots.append(Dot(id: "start", coordinate: c(first), filled: false))
        }
        if let last = day.points.last, day.points.count > 1 {
            dots.append(Dot(id: "end", coordinate: c(last), filled: true))
        }
        // A dot on a place's own mark reads as one odd symbol: the place's mark says it already.
        dots.removeAll { dot in
            day.stays.contains { stay in
                LocationFix.distance((dot.coordinate.latitude, dot.coordinate.longitude), (stay.lat, stay.lon)) < Self.onAStay
            }
        }
    }
}

/// A point of the path that stands alone, and the day's start (a ring) and end (filled).
private struct PathDot: View {
    let filled: Bool

    var body: some View {
        Circle()
            .fill(filled ? Color.white : Color.black)
            .frame(width: 10, height: 10)
            .overlay(Circle().strokeBorder(filled ? Color.black.opacity(0.7) : Color.white, lineWidth: 2))
            .accessibilityHidden(true)
    }
}

/// A pin: a white drop with a dark dot, standing on its spot. A shape of its own, so it reads as neither a point of the
/// path (a dot) nor a place the phone stayed at (a square). The chosen one is larger.
private struct PinMark: View {
    let chosen: Bool
    var size: CGFloat = 30

    var body: some View {
        Image(systemName: "mappin.circle.fill")
            .symbolRenderingMode(.palette)
            .foregroundStyle(Color.black, Color.white)
            .font(.system(size: chosen ? size * 1.3 : size, weight: .semibold))
            .shadow(color: .black.opacity(0.5), radius: 2, y: 1)
            .frame(minWidth: size > 24 ? 44 : size, minHeight: size > 24 ? 44 : size, alignment: .bottom)
            .contentShape(Rectangle())
            .accessibilityHidden(true)
    }
}

/// A place the phone stayed at: a white square with rounded corners (a shape, so it never reads as a point of the
/// path); home and work carry their symbol.
private struct StayMark: View {
    let label: String?
    var size: CGFloat = 22

    var body: some View {
        RoundedRectangle(cornerRadius: size * 0.3, style: .continuous)
            .fill(Color.white)
            .frame(width: size, height: size)
            .overlay(RoundedRectangle(cornerRadius: size * 0.3, style: .continuous)
                .strokeBorder(Color.black.opacity(0.7), lineWidth: size > 14 ? 2 : 0))
            .overlay {
                if size > 14, let symbol {
                    Image(systemName: symbol).font(.system(size: size * 0.5, weight: .semibold)).foregroundStyle(.black)
                }
            }
            .accessibilityHidden(true)
    }

    private var symbol: String? {
        switch label {
        case "home": "house.fill"
        case "work": "briefcase.fill"
        default: nil
        }
    }
}

/// A round 36 pt button on the card: the map's two controls.
private struct MapButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 15, weight: .semibold))
            .foregroundStyle(.white.opacity(enabled ? 1 : 0.35))
            .frame(width: 36, height: 36)
            .background(Circle().fill(Color.white.opacity(0.14)))
            .contentShape(Circle())
            .opacity(configuration.isPressed ? 0.6 : 1)
    }
}
