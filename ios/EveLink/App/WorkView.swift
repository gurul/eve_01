// The Apps and Work tabs (docs/app-chat.md): one plain native list each. Work is Claude Code sessions on the Mac
// (docs/work-sessions.md; owner, 2026-10-12: "can work essentially be a new terminal session"), in any terminal: each
// row a session's state, where it runs and its folder, last line and last activity, refreshed while the tab is open;
// "+" starts one in a folder the owner picks (NewSessionSheet), and a session opens SessionSheet.swift. The
// owner's messages to a session go from WorkModel's outbox, in order, so they keep going when its sheet closes
// (owner, 2026-10-26: "I want to also be able to talk to current terminal sessions through the work area ... Unify
// everything"). Apps is Notes (the owner's vault, NotesView.swift) and then the apps the Mac's registry lists,
// in its order (app_registry.py; ControlsInfo.rows): the owner's own (Music, Lights, Remote, Pika, Camera) open their
// native sheets (ControlSheets.swift), any other app the generic sheet (GenericAppSheet.swift). Memory is in Settings
// (owner, 2026-10-10). The owner's built apps are not listed (owner, 2026-10-08); the owner asked for "chat, apps,
// work" as three tabs the same evening.
import SwiftUI

@MainActor
final class WorkModel: ObservableObject {
    /// Which of eve's controls this Mac has.
    @Published private(set) var controls: ControlsInfo?
    @Published private(set) var controlsProblem: String?
    /// An action the owner took landed: the sheet's haptic.
    @Published private(set) var acted = 0
    /// The Claude Code sessions on the Mac (WorkSessions.swift).
    @Published private(set) var sessions: WorkSessionList?
    @Published private(set) var sessionsProblem: String?
    /// Each opened session's latest read, by id: its sheet shows it, and opens on it the next time.
    @Published private(set) var details: [String: WorkSessionDetail] = [:]
    /// The newest state the phone has heard for each session: from the list, its detail, a reply refused because it
    /// has ended, or a resume. The sheet goes by it, so a refused reply turns the box into Resume at once.
    @Published private(set) var heard: [String: WorkSessionState] = [:]
    /// The owner's messages to each session, from the tap until its transcript shows them (WorkOutbox).
    @Published private(set) var outboxes: [String: WorkOutbox] = [:]
    /// Sessions whose outbox is being sent now: one sender each, so the messages go in order.
    private var sending: Set<String> = []
    /// The newest read of each session asked for, or news newer than any read (a resume, a refused reply). A read
    /// that answers after a newer one began is dropped: it would put back what the phone has moved past, such as
    /// "ended" just after a resume.
    private var reads: [String: Int] = [:]
    /// While a session is starting, a message waits on the phone (it can't be reached yet): this many reads, `startPoll`
    /// apart, then it goes anyway and the daemon says why if it can't land.
    static let startChecks = 15
    static let startPoll: Duration = .seconds(3)

    /// The sheets' calls go through the same client (ControlsClient.swift).
    let client: WorkClient

    init(relay: Relay) {
        client = WorkClient(
            endpoint: { [weak relay] in relay?.pairing.map { ChatEndpoint(base: $0.base, token: $0.token) } },
            refresh: { [weak relay] in await relay?.refreshAddress() ?? false })
    }

    func refreshControls() async {
        switch await client.controls() {
        case .success(let got):
            controls = got
            controlsProblem = nil
        case .failure(let f):
            controlsProblem = f.message
        }
    }

    func refreshSessions() async {
        switch await client.sessions() {
        case .success(let got):
            if got != sessions { sessions = got }
            sessionsProblem = nil
            for s in got.sessions { hear(s.id, s.state) }
        case .failure(let f):
            sessionsProblem = f.message
        }
    }

    private func hear(_ id: String, _ state: WorkSessionState) {
        if heard[id] != state { heard[id] = state }
    }

    /// News of a session newer than any read on its way: those reads are dropped when they answer.
    private func heardNews(_ id: String, _ state: WorkSessionState) {
        reads[id, default: 0] += 1
        hear(id, state)
    }

    struct Problem: Error { let message: String }

    /// The folders a new session can start in, last used first; nil when the Mac did not say (an older eve, or no
    /// connection): the sheet then offers the work folder alone.
    func folders() async -> [WorkFolder]? {
        if case .success(let got) = await client.folders() { return got }
        return nil
    }

    /// + New: one Claude Code session in `folder` (a WorkFolder's path; "" is the work folder), `task` its first
    /// prompt when there is one. The session as started, or why there is none. The same clientID again is the same
    /// session (a retry never opens a second terminal).
    func startSession(folder: String, task: String, clientID: String) async -> Result<WorkSession, Problem> {
        let out: Result<WorkSession, Problem>
        switch await client.startSession(folder: folder, task: task, clientID: clientID) {
        case .success(let r):
            if let s = r.session {
                out = .success(s)
                acted += 1
                hear(s.id, s.state)
            } else {
                out = .failure(Problem(message: r.reason ?? "eve didn't start a session."))
            }
        case .failure(let f):
            out = .failure(Problem(message: f.message))
        }
        await refreshSessions()
        return out
    }

    /// Reads a session again: its turns into `details`, its state into `heard`, and the outbox drops the messages the
    /// transcript now shows. nil when it read (or a newer read or news overtook it), else why not.
    @discardableResult
    func load(_ id: String) async -> String? {
        let mine = (reads[id] ?? 0) + 1
        reads[id] = mine
        let got = await client.session(id)
        guard reads[id] == mine else { return nil }
        switch got {
        case .success(let d):
            if details[id] != d { details[id] = d }
            hear(id, d.session.state)
            if var box = outboxes[id] {
                box.confirm(d.turns, cut: d.cut, now: .now)
                if box != outboxes[id] { outboxes[id] = box }
            }
            return nil
        case .failure(let f):
            if f.message == WorkFailure.sessionEnded { hear(id, .ended) }
            return f.message
        }
    }

    /// The owner's words to a live session, whatever terminal it runs in. They show at once as the owner's bubble and
    /// go after the ones before them; the box never waits. `shown`: the turns on screen, none of which is its echo.
    func send(_ text: String, to id: String, shown: [WorkSessionTurn]) {
        var box = outboxes[id] ?? WorkOutbox()
        guard box.add(text, shown: shown, at: .now) != nil else { return }
        box.retry()                  // a new message sends a failed one first, so the session gets them in order
        outboxes[id] = box
        Task { await drain(id) }
    }

    /// Opens an ended session again, the same session under the same id, `text` its next prompt (and any messages
    /// that never went, before it). One per tap: a retry of this one is the same resume on the Mac.
    func resume(_ id: String, with text: String, shown: [WorkSessionTurn]) {
        var box = outboxes[id] ?? WorkOutbox()
        let clientID = "wr-" + UUID().uuidString.lowercased()
        guard box.addResume(text, clientID: clientID, shown: shown, at: .now) != nil else { return }
        outboxes[id] = box
        Task { await drain(id) }
    }

    /// The messages that failed go again, in order, and the ones behind them follow.
    func retry(_ id: String) {
        guard var box = outboxes[id] else { return }
        box.retry()
        outboxes[id] = box
        Task { await drain(id) }
    }

    /// A message that has not gone, deleted. The ones behind it go on.
    func discard(_ message: Int, from id: String) {
        guard var box = outboxes[id] else { return }
        box.remove(message)
        outboxes[id] = box
        Task { await drain(id) }
    }

    /// The words of the messages that have not gone, taken out of the outbox (for the box, when it has ended).
    func takeUnsent(_ id: String) -> String {
        guard var box = outboxes[id] else { return "" }
        let words = box.takeUnsent()
        outboxes[id] = box
        return words
    }

    /// Sends a session's outbox, one request at a time, oldest first, until it is empty, a send fails, or another
    /// sender has it. A message to a session still starting waits until it is up (or for `startChecks` reads).
    private func drain(_ id: String) async {
        guard sending.insert(id).inserted else { return }
        defer { sending.remove(id) }
        var checks = 0
        while let m = outboxes[id]?.next {
            if m.kind == .message, heard[id] == .starting, checks < Self.startChecks {
                checks += 1
                try? await Task.sleep(for: Self.startPoll)
                await load(id)
                continue
            }
            outboxes[id]?.begin(m.id)
            let phase: WorkOutbox.Phase
            switch m.kind {
            case .message: phase = await deliver(m.text, to: id)
            case .resume(let clientID): phase = await reopen(id, with: m.text, clientID: clientID)
            }
            outboxes[id]?.settle(m.id, phase)
            if case .failed = phase {
                // An ended one turns the box into Resume, and the echo of a send that did land drops it. Then the
                // loop asks again rather than stopping: a "try again" tapped during this read is this sender's to send.
                await load(id)
            }
        }
    }

    private func deliver(_ text: String, to id: String) async -> WorkOutbox.Phase {
        switch await client.reply(text, to: id) {
        case .success(let r) where r.ok:
            acted += 1
            return .sent(r.caption)
        case .success(let r):
            return .failed(r.reason ?? "eve didn't send that.")
        case .failure(let f):
            if f.message == WorkFailure.sessionEnded { heardNews(id, .ended) }
            return .failed(f.message)
        }
    }

    /// A resume: the same session again from this eve (the same id). A live session takes the words as a reply does.
    /// An eve from before 2026-10-26 forks it under a new id instead: that one is in the list.
    private func reopen(_ id: String, with text: String, clientID: String) async -> WorkOutbox.Phase {
        switch await client.resumeSession(id, text: text, clientID: clientID) {
        case .success(let r) where r.ok:
            acted += 1
            if let s = r.session, s.id != id {
                await refreshSessions()
                return .sent("eve opened it as a new session: it's in your sessions list")
            }
            heardNews(id, r.session?.state ?? .starting)
            await load(id)
            return .sent(r.delivered?.caption ?? "Opened again on your Mac")
        case .success(let r):
            return .failed(r.reason ?? "eve didn't open it again.")
        case .failure(let f):
            return .failed(f.message)
        }
    }

    /// Ends the session (Claude quits; its terminal stays). nil when it is stopped or was already gone.
    func stop(_ id: String) async -> String? {
        let said: String?
        switch await client.stopSession(id) {
        case .success(let r) where r.ok:
            said = nil
            acted += 1
            heardNews(id, .ended)
        case .success(let r): said = r.reason ?? "eve didn't stop it."
        case .failure(let f): said = f.message
        }
        await refreshSessions()
        return said
    }
}

struct WorkView: View {
    @ObservedObject var work: WorkModel
    /// Which tab this is: .apps lists the controls, anything else the sessions.
    let shows: HomeMode
    @State private var control: AppRow?
    @State private var session: WorkSession?
    @State private var newSession = false
    /// The session + New started: its sheet opens once the New session sheet has gone.
    @State private var started: WorkSession?
    /// How often the open Work tab reads the sessions again.
    static let sessionPoll: Duration = .seconds(6)

    var body: some View {
        VStack(spacing: 0) {
            if shows == .work { workBar }
            List {
                if shows == .apps { controlRows } else { sessionRows }
            }
            .listStyle(.plain)
            .scrollContentBackground(.hidden)
        }
        .background(Color.eveBackground)
        .refreshable { await reload() }
        .task(id: shows) {
            await reload()
            #if DEBUG && targetEnvironment(simulator)
            if shows == .apps, let raw = DesignHook.control ?? (DesignHook.screen == "pika" ? "pika" : nil) {
                // a row the Mac listed (a generic app too), else a native sheet by name (Memory, from Settings)
                if let row = work.controls?.rows.first(where: { $0.id == raw }) { control = row }
                else if let kind = ControlKind(rawValue: raw) { control = .native(kind) }
            }
            #endif
            // Work: the sessions again every few seconds while the tab is open (the task ends with the tab).
            while shows == .work, !Task.isCancelled {
                try? await Task.sleep(for: Self.sessionPoll)
                if Task.isCancelled { break }
                if session == nil { await work.refreshSessions() }   // an open sheet reads its own session
            }
        }
        .sheet(item: $session, onDismiss: { Task { await work.refreshSessions() } }) { shown in
            SessionSheet(work: work, fallback: shown)
        }
        .sheet(item: $control) { row in
            switch row {
            case .native(let kind): ControlSheet(kind: kind, client: work.client, lights: work.controls?.lights ?? [])
            case .generic(let entry): GenericAppSheet(entry: entry, client: work.client)
            }
        }
        .sheet(isPresented: $newSession, onDismiss: {
            if let s = started {
                started = nil
                session = s
            }
        }) {
            NewSessionSheet(work: work) { s in started = s }
        }
    }

    /// The Work list's own toolbar: what it lists, and a new session.
    private var workBar: some View {
        HStack {
            Text("Sessions").font(.headline)
            Spacer()
            Button { newSession = true } label: {
                Image(systemName: "plus").font(.system(size: 16, weight: .semibold))
            }
            .buttonStyle(RoundButtonStyle(size: 36))
            .foregroundStyle(.primary)
            .accessibilityLabel("New session")
            .accessibilityHint("Starts Claude Code on your Mac with a task")
        }
        .padding(.horizontal, 20)
        .padding(.top, 8)
        .padding(.bottom, 4)
    }

    private func reload() async {
        if shows == .apps {
            await work.refreshControls()
        } else {
            await work.refreshSessions()
        }
    }

    @ViewBuilder private var sessionRows: some View {
        if let list = work.sessions, !list.sessions.isEmpty {
            ForEach(list.sessions) { s in
                Button { session = s } label: {
                    TimelineView(.periodic(from: .now, by: 30)) { clock in    // "2 min ago" moves on between reads
                        SessionRow(session: s, now: clock.date, unsent: work.outboxes[s.id]?.hasFailed ?? false)
                    }
                }
                .listRowBackground(Color.eveBackground)
            }
        } else if let problem = work.sessionsProblem {
            quiet(problem)
        } else if work.sessions == nil {
            quiet("Loading…")
        } else {
            quiet("No sessions yet. Tap + to start Claude Code on your Mac.")
        }
    }

    @ViewBuilder private var controlRows: some View {
        if let controls = work.controls, !controls.rows.isEmpty {
            ForEach(controls.rows) { row in
                Button { control = row } label: { ControlRow(row: row, info: controls) }
                    .listRowBackground(Color.eveBackground)
            }
        } else {
            quiet(work.controlsProblem ?? (work.controls == nil ? "Loading…" : "No notes or apps on this Mac."))
        }
    }

    private func quiet(_ line: String) -> some View {
        Text(line)
            .font(.subheadline)
            .foregroundStyle(.secondary)
            .listRowBackground(Color.eveBackground)
            .listRowSeparator(.hidden)
    }
}

/// One app: its symbol in a rounded square, its name, and what it reaches. The Mac's words when it sent them (the
/// registry's title, SF Symbol and detail), else the phone's own for a native app.
private struct ControlRow: View {
    let row: AppRow
    let info: ControlsInfo

    var body: some View {
        HStack(spacing: 14) {
            Image(systemName: symbol)
                .font(.system(size: 17, weight: .medium))
                .foregroundStyle(.primary)
                .frame(width: 36, height: 36)
                .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(Color.eveFill))
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.body).foregroundStyle(.primary)
                if !detail.isEmpty {
                    Text(detail).font(.subheadline).foregroundStyle(.secondary)
                }
            }
            Spacer()
        }
        .padding(.vertical, 4)
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(detail.isEmpty ? title : "\(title). \(detail)")
        .accessibilityHint("Opens the \(title.lowercased()) controls")
        .accessibilityAddTraits(.isButton)
    }

    /// The Mac's entry for this row, if it sent one.
    private var sent: AppEntry? {
        switch row {
        case .native(let kind): info.entry(for: kind)
        case .generic(let entry): entry
        }
    }

    private var title: String {
        if let sent { return sent.title }
        if case .native(let kind) = row { return kind.title }
        return ""
    }

    private var symbol: String {
        if case .native(let kind) = row { return AppSymbol.named(sent?.symbol, fallback: kind.symbol) }
        return AppSymbol.named(sent?.symbol)
    }

    private var detail: String {
        if let sent, !sent.detail.isEmpty { return sent.detail }
        guard case .native(let kind) = row else { return "" }
        return switch kind {
        case .spotify: "Spotify"
        case .lights: info.lights.count == 1 ? "1 light" : "\(info.lights.count) lights"
        case .firetv: "Fire TV"
        case .memory: "What eve remembers"
        case .notes: "Your second brain"
        case .pika: "Drive the car"
        case .obsbot: "OBSBOT webcam"
        case .movement: "Where you moved"
        }
    }
}

/// One session: what it is doing in a chip, its title, what it last said, where it runs and its folder ("Warp · eve"),
/// and when it last moved.
private struct SessionRow: View {
    let session: WorkSession
    let now: Date
    /// A message to it failed and waits on the owner (its sheet may be closed).
    var unsent = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                SessionChip(state: session.state)
                Spacer(minLength: 0)
                Text(WorkSession.ago(session.lastActivity, now: now))
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            Text(session.headline)
                .font(.body)
                .foregroundStyle(.primary)
                .lineLimit(2)
            if !session.subline.isEmpty {
                Text(session.subline)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            }
            if !session.place.isEmpty {
                Label(session.place, systemImage: "folder")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .labelStyle(.titleAndIcon)
                    .lineLimit(1)
            }
            if unsent {
                Label("A message wasn't sent", systemImage: "exclamationmark.circle")
                    .font(.footnote)
                    .foregroundStyle(.red)
                    .labelStyle(.titleAndIcon)
            }
        }
        .padding(.vertical, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(accessibilityText)
        .accessibilityHint("Opens the session")
        .accessibilityAddTraits(.isButton)
    }

    private var accessibilityText: String {
        var parts = [session.headline, session.state.label]
        if !session.subline.isEmpty { parts.append(session.subline) }
        if !session.placeSpoken.isEmpty { parts.append(session.placeSpoken) }
        let ago = WorkSession.ago(session.lastActivity, now: now)
        if !ago.isEmpty { parts.append("Last active \(ago)") }
        if unsent { parts.append("A message wasn't sent") }
        return parts.joined(separator: ". ")
    }
}

/// A session's state as a small capsule: blue when it waits on the owner, the text color while it works, muted when
/// it is idle or gone. The word is always there, so the color is never the only cue.
struct SessionChip: View {
    let state: WorkSessionState

    var body: some View {
        HStack(spacing: 5) {
            Circle().fill(tint).frame(width: 7, height: 7)
            Text(state.label).font(.caption.weight(.semibold))
        }
        .foregroundStyle(state == .waiting ? Color.blue : state.rank <= 1 ? Color.primary : Color.secondary)
        .padding(.horizontal, 8)
        .padding(.vertical, 3)
        .background(Capsule().fill(Color.eveFill))
        .overlay(Capsule().strokeBorder(Color.eveEdge, lineWidth: 1))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(state.label)
    }

    private var tint: Color {
        switch state {
        case .waiting: .blue
        case .working, .starting: .green
        case .idle, .ended: .secondary
        }
    }
}

// ---- a new session (owner, 2026-10-12: "a new terminal session in documents personal") -------------------------------

/// Pick a folder and the session starts: Claude Code opens there in a new terminal on the Mac (owner, 2026-12-10:
/// "the only information that's really needed is which folder we're working in"). The list is short: the folders
/// used in the past month. Any other folder is found by typing part of its name (owner, the same day: "show only
/// recent uses past month and then allow me to query with text"). A first message is optional; with none the
/// session opens at its prompt and its sheet takes the owner's words.
private struct NewSessionSheet: View {
    @ObservedObject var work: WorkModel
    /// The session it started: the caller opens its sheet once this one has gone.
    let started: (WorkSession) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var task = ""
    @State private var query = ""
    /// nil until the Mac has answered; the work folder alone when it did not say.
    @State private var folders: [WorkFolder]?
    /// The folder a start is running for.
    @State private var starting: String?
    @State private var problem: String?
    /// One per folder and wording: a retry after a dropped connection is the same session, never a second terminal;
    /// changed words are a new one.
    @State private var clientIDs: [String: String] = [:]

    private static func freshID() -> String { "ws-" + UUID().uuidString.lowercased() }
    private var searching: Bool { !query.trimmingCharacters(in: .whitespaces).isEmpty }

    /// The rows: the past month's folders, or what the typed words find. With nothing recent and nothing typed,
    /// the first few the Mac lists (the work folder among them), so the sheet is never empty.
    private var rows: [WorkFolder] {
        guard let folders else { return [] }
        let shown = WorkFolder.shown(folders, query: query, now: .now)
        return shown.isEmpty && !searching ? Array(folders.prefix(4)) : shown
    }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    HStack(spacing: 8) {
                        Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                        TextField("Find a folder", text: $query)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .submitLabel(.search)
                        if searching {
                            Button { query = "" } label: { Image(systemName: "xmark.circle.fill") }
                                .buttonStyle(.plain)
                                .foregroundStyle(.tertiary)
                                .accessibilityLabel("Clear")
                        }
                    }
                    .font(.subheadline)
                    if folders == nil {
                        HStack(spacing: 10) {
                            ProgressView()
                            Text("Reading your folders").foregroundStyle(.secondary)
                        }
                        .font(.subheadline)
                    } else if rows.isEmpty {
                        Text("No folder has that in its name.").font(.subheadline).foregroundStyle(.secondary)
                    } else {
                        ForEach(rows) { f in
                            Button { Task { await start(f) } } label: { row(f) }
                                .buttonStyle(.plain)
                        }
                    }
                } header: {
                    Text(searching ? "Folders" : "Recent folders")
                } footer: {
                    Text("Tap a folder. Claude Code opens there in a new terminal on your Mac.")
                }
                if let problem {
                    Section { Text(problem).foregroundStyle(.red).font(.subheadline) }
                }
                Section {
                    TextField("First message (optional)", text: $task, axis: .vertical)
                        .lineLimit(1...6)
                        .font(.subheadline)
                        .accessibilityLabel("First message, optional")
                    if task.count > WorkSessionRequests.maxTask - 400 {
                        Text("\(min(task.count, WorkSessionRequests.maxTask)) of \(WorkSessionRequests.maxTask) characters")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                }
            }
            .environment(\.defaultMinListRowHeight, 36)
            .listSectionSpacing(.compact)
            .disabled(starting != nil)
            .navigationTitle("New session")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            }
            .task {
                let got = await work.folders() ?? []
                folders = got.isEmpty ? [WorkFolder(path: "", name: workFolder, lastUsed: nil)] : got
            }
            .onChange(of: task) { _, now in
                if now.count > WorkSessionRequests.maxTask { task = String(now.prefix(WorkSessionRequests.maxTask)) }
                clientIDs = [:]
            }
        }
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .interactiveDismissDisabled(starting != nil)
        .sensoryFeedback(.success, trigger: work.acted)
    }

    /// One line: the folder's name, where it sits (while searching, when two can share a name), and when it was used.
    private func row(_ f: WorkFolder) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "folder")
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(.secondary)
                .frame(width: 22)
            Text(f.name).font(.body).foregroundStyle(.primary).lineLimit(1)
            if searching, !f.parent.isEmpty {
                Text(f.parent).font(.footnote).foregroundStyle(.secondary).lineLimit(1).truncationMode(.head)
            }
            Spacer(minLength: 8)
            if starting == f.path {
                ProgressView().accessibilityLabel("Starting")
            } else {
                Text(WorkSession.ago(f.lastUsed, now: .now)).font(.footnote).foregroundStyle(.secondary)
            }
        }
        .frame(minHeight: 44)
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(f.parent.isEmpty ? f.name : "\(f.name), in \(f.parent)")
        .accessibilityHint("Starts a session in this folder")
        .accessibilityAddTraits(.isButton)
    }

    private var workFolder: String {
        let name = work.sessions?.folder ?? ""
        return name.isEmpty ? "work" : name
    }

    private func start(_ f: WorkFolder) async {
        guard starting == nil else { return }
        starting = f.path
        problem = nil
        let id = clientIDs[f.path] ?? Self.freshID()
        clientIDs[f.path] = id
        let out = await work.startSession(folder: f.path, task: task, clientID: id)
        starting = nil
        switch out {
        case .success(let s):
            started(s)
            dismiss()
        case .failure(let p):
            problem = p.message                 // the same folder and words again ask for the same session (clientID)
        }
    }
}
