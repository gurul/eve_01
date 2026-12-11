// Eve Link's one screen (docs/app-chat.md): a top bar (Settings, the Updates | Chat | Apps | Work pill, Talk) over the
// Updates pane (docs/updates.md), the chat or the Work lists. The app opens on Chat (EveLinkApp.init). The chat is eve's messages, a native list (Packages/EveChat), above a native composer.
import PhotosUI
import EveChatUI
import SwiftUI
import UIKit

/// The pill's tabs, left to right. Updates sits left of Chat (owner, 2026-10-12: "a pane to left of chat").
enum HomeMode: String, CaseIterable {
    case updates, chat, apps, work
    var title: String { rawValue.capitalized }
}

struct HomeScreen: View {
    @ObservedObject var relay: Relay
    @ObservedObject var chat: ChatModel
    @ObservedObject var work: WorkModel
    @ObservedObject var updates: UpdatesModel
    @ObservedObject var log: Diag
    @Binding var talkError: String?
    @AppStorage("home.mode") private var mode: HomeMode = .chat
    /// Simulator only (the design hook): space under the composer, standing in for the keyboard.
    @State private var keyboardSpace: CGFloat = 0
    @State private var showSettings = false
    @State private var showVoice = false
    /// Bumped to put the cursor in the composer (voice mode's "Ask eve").
    @State private var composerFocus = 0
    /// Where the native chrome covers the list, in global points: the list pads itself by them (setInsets).
    @State private var webFrame = CGRect.zero
    @State private var barBottom: CGFloat = 0
    @State private var composerTop: CGFloat = 0
    /// The composer's dictation, held here so Talk, a call and the background can stop it.
    @StateObject private var dictation = Dictation()
    /// Whether a task runs on the Mac, and its live picture (TaskPreview.swift): asked only while the chat is up.
    @StateObject private var taskWatch = TaskWatch()
    /// An Updates card tapped before the page was ready (a cold start into Updates): sent once it is.
    @State private var pendingAsk: String?
    @Environment(\.scenePhase) private var scenePhase

    private var chatShown: Bool { relay.pairing != nil && mode == .chat }

    var body: some View {
        VStack(spacing: 0) {
            TopBar(mode: $mode, needsYou: work.needsYou > 0, callLive: relay.phase != .ended || relay.notes.active,
                   settings: { showSettings = true },
                   talk: {
                       dictation.stop(releaseSession: relay.phase == .ended)   // voice mode is about to take the mic
                       showVoice = true
                   })
                .background(alignment: .top) { if chatShown { TopFade().padding(.bottom, -TopFade.overhang) } }
                .onGeometryChange(for: CGFloat.self) { $0.frame(in: .global).maxY } action: {
                    barBottom = $0
                    sendInsets()
                }
            if relay.pairing == nil {
                PairPrompt(relay: relay)
            } else if mode == .chat {
                Spacer(minLength: 0)
                VStack(spacing: 0) {
                    TaskPreviewStrip(watch: taskWatch)
                    ChatComposer(chat: chat, relay: relay, dictation: dictation, focusRequest: composerFocus)
                        .padding(.bottom, keyboardSpace)
                        .background(alignment: .top) { ComposerFloor() }
                }
                    .onGeometryChange(for: CGFloat.self) { $0.frame(in: .global).minY } action: {
                        composerTop = $0
                        sendInsets()
                    }
            } else if mode == .updates {
                UpdatesView(model: updates, ask: ask)
            } else {
                WorkView(work: work, shows: mode)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        // The list is a background, so nothing it does can size or move the bar and the composer (2026-11-17: as a
        // sibling it pushed the bar over the clock and the composer under the keyboard). It fills the whole screen,
        // keyboard included, and pads itself by what covers it (ChatModel.setInsets). Measured inside
        // ignoresSafeArea: outside it the reader sees the safe-area frame, not the view's. Kept alive on Apps and
        // Work, only hidden, so the list keeps its place across a tab switch.
        .background {
            if relay.pairing != nil {
                Color.clear
                    .overlay {
                        ChatList(engine: chat.engine, top: chat.insets.top, bottom: chat.insets.bottom)
                            .chatActions(chat.actions)
                            .chatTheme(ChatTheme(ownerBubble: { _ in .eveFill }, surface: { _ in .eveFill },
                                                 background: { _ in .eveBackground }, line: { _ in .eveEdge }))
                    }
                    .onGeometryChange(for: CGRect.self) { $0.frame(in: .global) } action: {
                        webFrame = $0
                        sendInsets()
                    }
                    .ignoresSafeArea()
                    .opacity(chatShown ? 1 : 0)
                    .allowsHitTesting(chatShown)
                    .accessibilityHidden(!chatShown)
            }
        }
        .background { Color.eveBackground.ignoresSafeArea() }
        // A call (voice mode, the Action Button) stops dictation before it starts the mic, and leaves the session alone.
        .onAppear {
            let mic = dictation
            relay.beforeMic = { [weak mic] in mic?.stop(releaseSession: false) }
        }
        // The app keeps audio in the background for calls; dictation must not keep the mic on there.
        .onChange(of: scenePhase) { _, now in if now == .background { dictation.stop() } }
        .onChange(of: relay.pairing?.token, initial: true) { _, token in chat.start(paired: token != nil) }
        // The task's live picture: watched while the chat is on screen and the app is in front, never otherwise.
        .onChange(of: chatShown && scenePhase == .active, initial: true) { _, watching in
            if watching { taskWatch.start(work.client) } else { taskWatch.stop() }
        }
        .onChange(of: chat.ready) { _, ready in
            guard ready, let text = pendingAsk else { return }
            pendingAsk = nil
            chat.send(text)
        }
        .sheet(isPresented: $showSettings) {
            SettingsSheet(relay: relay, log: log, work: work, talkError: $talkError)
        }
        .fullScreenCover(isPresented: $showVoice) {
            VoiceCallScreen(relay: relay, chat: chat, work: work, log: log, talkError: $talkError,
                            onAskText: {
                                closeVoice()
                                mode = .chat
                                Task {
                                    try? await Task.sleep(for: .milliseconds(450))   // after the cover slides away
                                    composerFocus += 1
                                }
                            },
                            onClose: closeVoice)
        }
        // The menu button's dot: jobs waiting on the owner, read every 60 s while the app is open and paired.
        .task(id: scenePhase == .active && relay.pairing != nil) {
            guard scenePhase == .active, relay.pairing != nil else { return }
            await work.refreshControls()      // Apps opens on data, not "Loading…"
            while !Task.isCancelled {
                await work.refreshJobs()
                try? await Task.sleep(for: .seconds(60))
            }
        }
        #if DEBUG && targetEnvironment(simulator)
        .task { openDesignScreen() }
        #endif
    }

    /// The top bar's bottom and the composer's top, as the list's own top and bottom insets.
    private func sendInsets() {
        guard chatShown, webFrame.height > 0, barBottom > 0, composerTop > 0 else { return }
        chat.setInsets(top: barBottom - webFrame.minY + TopFade.overhang, bottom: webFrame.maxY - composerTop)
    }

    /// A tapped Updates card: to the Chat, and its tap text sent as a typed turn (the composer's path). Exactly the
    /// card's words: email text is untrusted, so nothing the owner cannot see goes to eve. false while a reply is
    /// still streaming: nothing is sent and the pane stays.
    private func ask(_ card: UpdateCard) -> Bool {
        guard !chat.busy else { return false }
        let text = UpdateTap.text(card)
        dictation.stop()
        mode = .chat
        if chat.ready {
            chat.send(text)
        } else {
            pendingAsk = text
        }
        return true
    }

    /// Voice mode closes (its X, or Ask eve): the call ends with it.
    private func closeVoice() {
        relay.endHandsFree()
        showVoice = false
    }

    #if DEBUG && targetEnvironment(simulator)
    /// The simulator's design hook (docs/app-chat.md): -eveScreen updates | chat | apps | work | voice | settings | pika,
    /// -eveGrade,
    /// -eveKeyboard YES (chat with the keyboard up).
    private func openDesignScreen() {
        if let grade = DesignHook.grade.flatMap(ChatGrade.init(rawValue:)) { chat.grade = grade }
        if let phase = DesignHook.activity.flatMap(CallPhase.init(rawValue:)) {
            TalkActivity.shared.show(phase, since: .now.addingTimeInterval(-7))
        }
        switch DesignHook.screen {
        case "chat":
            mode = .chat
            if DesignHook.keyboardSpace > 0 {
                Task {
                    try? await Task.sleep(for: .seconds(3))
                    withAnimation(.easeOut(duration: 0.3)) { keyboardSpace = DesignHook.keyboardSpace }
                }
            }
            if DesignHook.history {
                Task {
                    try? await Task.sleep(for: .seconds(2))
                    chat.toggleHistory()
                }
            }
            if let words = DesignHook.send {
                Task {
                    for text in words.components(separatedBy: " | ") {
                        try? await Task.sleep(for: .seconds(2.5))
                        chat.send(text)
                    }
                }
            }
            if DesignHook.keyboard {
                Task {
                    try? await Task.sleep(for: .seconds(2))     // the page says ready first
                    composerFocus += 1
                }
            }
        case "updates": mode = .updates
        case "work": mode = .work
        case "apps", "pika": mode = .apps               // pika: the Apps tab with the Pika screen open
        case "voice": showVoice = true
        case "settings": showSettings = true
        default: break
        }
    }
    #endif
}

/// Under the top bar while the chat shows: the screen's color behind the status bar, fading to clear at the bar's
/// bottom, so a message scrolled up fades out and never meets the clock. It ends where the page's list begins.
private struct TopFade: View {
    /// How far the fade runs below the bar: text scrolling up dissolves here, before it reaches the buttons. The
    /// page's top padding grows by the same amount, so at rest the first message starts below it.
    static let overhang: CGFloat = 28

    var body: some View {
        LinearGradient(stops: [.init(color: .eveBackground, location: 0),
                               .init(color: .eveBackground, location: 0.8),        // solid to the bar's bottom edge
                               .init(color: .eveBackground.opacity(0.7), location: 0.9),
                               .init(color: .eveBackground.opacity(0), location: 1)],
                       startPoint: .top, endPoint: .bottom)
            .ignoresSafeArea(edges: .top)
            .allowsHitTesting(false)
            .accessibilityHidden(true)
    }
}

/// Behind the composer: clear at its top edge, the screen's color by 18 pt down and to the bottom of the screen, so the
/// list never shows around or under the card. It starts at the card's top: the last message (16 pt above) is clear.
private struct ComposerFloor: View {
    var body: some View {
        VStack(spacing: 0) {
            LinearGradient(colors: [.eveBackground.opacity(0), .eveBackground], startPoint: .top, endPoint: .bottom)
                .frame(height: 18)
            Color.eveBackground
        }
        .ignoresSafeArea(edges: .bottom)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

/// Settings at left (a blue dot when a job waits on the owner), the Updates | Chat | Apps | Work pill, Talk at right.
private struct TopBar: View {
    @Binding var mode: HomeMode
    let needsYou: Bool
    let callLive: Bool
    let settings: () -> Void
    let talk: () -> Void
    @Namespace private var pill

    var body: some View {
        HStack {
            Button(action: settings) {
                MenuGlyph()
                    .overlay(alignment: .topTrailing) {
                        if needsYou {
                            Circle().fill(Color.blue).frame(width: 9, height: 9).offset(x: 2, y: -4)
                        }
                    }
            }
            .buttonStyle(RoundButtonStyle())
            .foregroundStyle(.primary)
            .accessibilityLabel("Settings")
            .accessibilityValue(needsYou ? "A job is waiting on you" : "")

            Spacer(minLength: 8)
            HStack(spacing: 0) {
                ForEach(HomeMode.allCases, id: \.self) { m in
                    Button {
                        mode = m                          // the content swaps at once; only the pill's highlight moves
                    } label: {
                        // Four tabs between two 44 pt buttons: the subheadline size and tight padding fit a 375 pt
                        // screen; larger text shrinks a little rather than wrap.
                        Text(m.title)
                            .font(.subheadline)
                            .foregroundStyle(.primary)
                            .lineLimit(1)
                            .minimumScaleFactor(0.7)
                            .padding(.horizontal, 10)
                            .frame(minWidth: 52, minHeight: 40)
                            .background {
                                if mode == m {
                                    Capsule().fill(Color.eveSelected).matchedGeometryEffect(id: "segment", in: pill)
                                }
                            }
                            .contentShape(Capsule())
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(mode == m ? .isSelected : [])
                }
            }
            .animation(.snappy(duration: 0.25), value: mode)
            .padding(4)
            .background(Capsule().fill(Color.eveFill))
            .overlay(Capsule().strokeBorder(Color.eveEdge, lineWidth: 1))
            .sensoryFeedback(.selection, trigger: mode)
            Spacer(minLength: 8)

            Button(action: talk) {
                Image(systemName: "waveform")
                    .font(.body.weight(.semibold))
                    .foregroundStyle(callLive ? Color.red : Color.primary)
                    .symbolEffect(.variableColor.iterative, isActive: callLive)
            }
            .buttonStyle(RoundButtonStyle())
            .accessibilityLabel("Voice")
            .accessibilityValue(callLive ? "On a call with eve" : "")
            .accessibilityHint("Opens voice mode: talk with eve hands-free")
        }
        .padding(.horizontal, 16)
        .padding(.top, 6)
        .padding(.bottom, 8)
    }
}

/// Unpaired: say how to pair, and take a copied pairing link. Never an empty web view.
private struct PairPrompt: View {
    @ObservedObject var relay: Relay
    @State private var failed = false

    var body: some View {
        ContentUnavailableView {
            Label("Pair with eve", systemImage: "link")
        } description: {
            Text("On the Mac, run eve-bridge link pair and open the link on this phone. Or copy the pairing link and paste it here.")
        } actions: {
            Button("Paste pairing link") {
                let text = UIPasteboard.general.string?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                failed = !(URL(string: text).map { relay.pair(with: $0) } ?? false)
            }
            .buttonStyle(.borderedProminent)
            if failed {
                Text("That isn't an Eve Link pairing link.").font(.footnote).foregroundStyle(.red)
            }
        }
        .frame(maxHeight: .infinity)
    }
}

/// One rounded card: the photos and files picked (if any), the field, and below them "+" (attach), the speed dial, the mic
/// (dictation) and send. While eve answers, send stays send whenever there is something to send (the page queues it after
/// the reply, docs/app-chat.md "Sending while eve replies") and is stop otherwise. Sending uploads the attachments first.
struct ChatComposer: View {
    @ObservedObject var chat: ChatModel
    @ObservedObject var relay: Relay
    @ObservedObject var dictation: Dictation
    /// Bumped by the screen to put the cursor here (voice mode's "Ask eve").
    var focusRequest = 0
    @State private var draft = ""
    @State private var beforeDictation = ""
    @State private var sent = 0
    /// When the last send went: Stop takes the place of Send at once, so a quick second tap is not a stop.
    @State private var sentAt = Date.distantPast
    @State private var attachments: [PendingAttachment] = []
    @State private var showPhotos = false
    @State private var showFiles = false
    @State private var picked: [PhotosPickerItem] = []
    @State private var uploading = false
    @State private var attachProblem: String?
    /// The message just sent, for a moment: words the keyboard puts back in the field are cleared again.
    @State private var echo: ComposerEcho?
    @FocusState private var focused: Bool

    private var trimmed: String { draft.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var tooLong: Bool { ChatLimits.tooLong(trimmed) }
    private var canSend: Bool { chat.ready && !uploading && (!trimmed.isEmpty || !attachments.isEmpty) && !tooLong }
    private var roomLeft: Int { ChatAttachments.maxCount - attachments.count }

    var body: some View {
        VStack(spacing: 6) {
            if tooLong {
                note("Too long: \(ChatLimits.maxText) characters at most.", .red)
            } else if let attachProblem {
                note(attachProblem, .red)
            } else if let problem = dictation.problem {
                note(problem, .orange)
            }
            VStack(alignment: .leading, spacing: 10) {
                if !attachments.isEmpty {
                    AttachmentStrip(items: attachments) { id in
                        withAnimation(.snappy(duration: 0.2)) { attachments.removeAll { $0.id == id } }
                    }
                    .disabled(uploading)
                }
                TextField(chat.muse.on ? "Ask Muse" : "Ask eve", text: $draft, axis: .vertical)
                    .font(.body)
                    .lineLimit(1...6)
                    .focused($focused)
                    .disabled(!chat.ready)
                    .padding(.horizontal, 4)
                    .accessibilityLabel(chat.muse.on ? "Message Muse" : "Message eve")
                HStack(spacing: 18) {
                    AttachButton(full: roomLeft <= 0 || uploading, ready: chat.ready,
                                 photos: { showPhotos = true }, files: { showFiles = true })
                    Spacer()
                    if chat.muse.available {
                        MuseToggle(on: chat.muse.on) { chat.toggleMuse() }
                            .disabled(!chat.ready)
                    }
                    Button { chat.toggleHistory() } label: {
                        Image(systemName: "clock.arrow.circlepath")
                            .font(.system(size: 20, weight: .regular))
                            .foregroundStyle(Color.primary)
                            .frame(minWidth: 36, minHeight: 36)
                            .contentShape(Rectangle())
                    }
                    .disabled(!chat.ready)
                    .accessibilityLabel("History")
                    .accessibilityHint("Past topics: swipe through, star one to save it, tap one to go back to it")
                    SpeedDial(grade: $chat.grade)
                    micButton
                    sendButton
                }
            }
            .padding(.horizontal, 14)
            .padding(.top, 14)
            .padding(.bottom, 10)
            .background(RoundedRectangle(cornerRadius: 24, style: .continuous).fill(Color.eveFill))
            .overlay(RoundedRectangle(cornerRadius: 24, style: .continuous).strokeBorder(Color.eveEdge, lineWidth: 1))
            .contentShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
            .onTapGesture { if chat.ready { focused = true } }
        }
        .padding(.horizontal, 12)
        .padding(.top, 4)
        .padding(.bottom, 8)
        .sensoryFeedback(.impact(weight: .light), trigger: sent)
        // a call takes the mic: Relay.beforeMic stopped dictation already; never release the call's session here
        .onChange(of: relay.phase) { _, now in if now != .ended { dictation.stop(releaseSession: false) } }
        .onDisappear { dictation.stop() }
        .onChange(of: focusRequest) { if chat.ready { focused = true } }
        .onChange(of: draft) { _, now in
            guard let sentEcho = echo else { return }
            if sentEcho.matches(now) {
                draft = ""
                diag("composer: the keyboard put the sent words back; cleared again")
            } else if !now.isEmpty {
                echo = nil          // the owner is typing something new
            }
        }
        .photosPicker(isPresented: $showPhotos, selection: $picked, maxSelectionCount: max(roomLeft, 1),
                      selectionBehavior: .ordered, matching: .images, preferredItemEncoding: .compatible)
        .onChange(of: picked) { _, items in
            guard !items.isEmpty else { return }
            picked = []
            Task { await addPhotos(items) }
        }
        .fileImporter(isPresented: $showFiles, allowedContentTypes: AttachmentPrep.fileTypes,
                      allowsMultipleSelection: true) { result in
            switch result {
            case .success(let urls): Task { await addFiles(urls) }
            case .failure: attachProblem = "Couldn't open Files."
            }
        }
    }

    private func add(_ item: PendingAttachment) {
        guard attachments.count < ChatAttachments.maxCount else {
            attachProblem = "Four attachments at most."
            return
        }
        withAnimation(.snappy(duration: 0.2)) { attachments.append(item) }
    }

    private func addPhotos(_ items: [PhotosPickerItem]) async {
        attachProblem = nil
        for item in items.prefix(max(roomLeft, 0)) {
            guard let data = try? await item.loadTransferable(type: Data.self),
                  let photo = await AttachmentPrep.photo(data, name: "Photo") else {
                attachProblem = "Couldn't read that photo."
                continue
            }
            add(photo)
        }
    }

    private func addFiles(_ urls: [URL]) async {
        attachProblem = nil
        if urls.count > roomLeft { attachProblem = "Four attachments at most." }
        for url in urls.prefix(max(roomLeft, 0)) {
            switch await AttachmentPrep.file(url) {
            case .success(let item): add(item)
            case .failure(let e): attachProblem = e.message
            }
        }
    }

    private func note(_ text: String, _ color: Color) -> some View {
        Text(text).font(.footnote).foregroundStyle(color).lineLimit(2).padding(.horizontal, 8)
    }

    private var micButton: some View {
        Button(action: toggleDictation) {
            Image(systemName: dictation.listening ? "mic.fill" : "mic")
                .font(.system(size: 20, weight: .regular))
                .foregroundStyle(dictation.listening ? Color.red : Color.primary)
                .symbolEffect(.pulse, isActive: dictation.listening)
                .frame(width: 36, height: 36)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!chat.ready)
        .accessibilityLabel(dictation.listening ? "Stop dictation" : "Dictate")
        .accessibilityHint("Types what you say into the message. It does not send it.")
    }

    /// How long after a send the Stop button ignores a tap (a double-tap on Send).
    private static let stopGrace: TimeInterval = 0.6

    @ViewBuilder private var sendButton: some View {
        if uploading {
            ProgressView()
                .controlSize(.small)
                .frame(width: 36, height: 36)
                .accessibilityLabel("Sending attachments")
        } else if chat.busy && !canSend {
            // Stop only while there is nothing it can send (owner, 2026-10-26: "double-send or triple-send, and it just
            // catches things"). After a stop, the next queued message goes, as in Claude Code.
            Button {
                guard Date().timeIntervalSince(sentAt) > Self.stopGrace else { return }
                dictation.stop()
                chat.stop()
            } label: {
                Image(systemName: "stop.fill")
                    .font(.system(size: 13, weight: .bold))
                    .foregroundStyle(Color(uiColor: .systemBackground))
                    .frame(width: 36, height: 36)
                    .background(Circle().fill(Color.primary))
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Stop")
            .accessibilityHint("Stops showing eve's reply. If you queued a message, it goes next.")
        } else {
            Button(action: send) {
                Image(systemName: "arrow.up")
                    .font(.system(size: 17, weight: .semibold))
                    .foregroundStyle(Color(uiColor: .systemBackground))
                    .frame(width: 36, height: 36)
                    .background(Circle().fill(Color.primary.opacity(canSend ? 1 : 0.3)))
            }
            .buttonStyle(.plain)
            .disabled(!canSend)
            // While eve replies, the message waits in the chat, marked Queued, and goes when the reply ends.
            .accessibilityLabel(chat.busy ? "Send (queued after eve's reply)" : "Send")
        }
    }

    private func toggleDictation() {
        if dictation.listening {
            dictation.stop()
            return
        }
        if relay.phase != .ended || relay.notes.active {
            dictation.problem = "You're on a call with eve. End it to dictate."
            return
        }
        beforeDictation = draft
        Task {
            await dictation.start { said in draft = DictationText.join(beforeDictation, said) }
        }
    }

    /// The field empties at the tap, before anything goes; the words travel in `text` and come back only if the send
    /// fails (owner, 2026-11-09: the sent message sometimes stayed in the box).
    private func send() {
        guard canSend else { return }
        let text = trimmed, items = attachments
        sentAt = Date()
        dictation.stop()
        attachProblem = nil
        clearSent(text)
        sent += 1
        guard !items.isEmpty else {
            chat.send(text)
            return
        }
        // Upload first, then the turn names them. A failed upload keeps the attachments here and puts the words
        // back, with one line saying why.
        uploading = true
        Task {
            var done: [ChatUploaded] = []
            for item in items {
                switch await chat.upload(data: item.data, name: item.name, mime: item.mime) {
                case .success(var up):
                    up.thumb = item.thumbDataURL
                    done.append(up)
                case .failure(let f):
                    attachProblem = f.message
                    uploading = false
                    restore(text)
                    return
                }
            }
            chat.send(text, attachments: done)
            attachments.removeAll { item in items.contains { $0.id == item.id } }
            uploading = false
        }
    }

    /// Empty the field for a send, and keep it empty. The keyboard can undo a clear: text it is still composing (a
    /// word, an inline prediction) commits after it, or a dictation result lands after the tap. So commit first,
    /// then clear, then clear again whatever brings the sent words back in the next moment (`echo`, and the look
    /// below for a commit that undid the clear in the same update, which no change shows).
    private func clearSent(_ text: String) {
        KeyboardText.commitComposing()
        draft = ""
        echo = ComposerEcho(text)
        Task {
            try? await Task.sleep(for: .milliseconds(150))
            if let sentEcho = echo, sentEcho.matches(draft) {
                draft = ""
                diag("composer: the sent words were still in the field; cleared again")
            }
        }
    }

    /// A send that did not go: its words back in the field, before anything typed since.
    private func restore(_ text: String) {
        echo = nil
        let typed = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        draft = [text, typed].filter { !$0.isEmpty }.joined(separator: " ")
    }
}

/// The text field that has the keyboard, found the way UIKit finds an action's target (the first responder).
@MainActor
private enum KeyboardText {
    fileprivate static weak var found: UIResponder?

    /// Commit what the keyboard is still composing in the focused field (marked text), so it cannot commit after a
    /// clear and put the words back.
    static func commitComposing() {
        found = nil
        UIApplication.shared.sendAction(#selector(UIResponder.eveCaptureFirstResponder), to: nil, from: nil, for: nil)
        defer { found = nil }
        guard let input = found as? UITextInput, input.markedTextRange != nil else { return }
        input.unmarkText()
    }
}

private extension UIResponder {
    @objc func eveCaptureFirstResponder() { KeyboardText.found = self }
}

/// Auto, Instant or Think, remembered; sent with each turn as its grade.
private struct SpeedDial: View {
    @Binding var grade: ChatGrade

    var body: some View {
        Menu {
            Picker("Speed", selection: $grade) {
                ForEach(ChatGrade.allCases, id: \.self) { g in
                    Text(g.title).accessibilityHint(g.detail)
                }
            }
            .pickerStyle(.inline)
        } label: {
            HStack(spacing: 4) {
                Image(systemName: "gauge.with.dots.needle.33percent")
                    .font(.system(size: 20, weight: .regular))
                if grade != .auto {
                    Text(grade.title).font(.subheadline.weight(.medium))
                }
            }
            .foregroundStyle(grade == .auto ? Color.primary : Color.blue)
            .frame(minWidth: 36, minHeight: 36)
            .contentShape(Rectangle())
        }
        .menuOrder(.fixed)
        .accessibilityLabel("Speed")
        .accessibilityValue(grade.title)
        .accessibilityHint("Auto, Instant or Think")
        .sensoryFeedback(.selection, trigger: grade)
    }
}

/// The composer's eve/Muse switch, left of History (docs/muse.md): an icon like its neighbours, e for eve and a filled
/// m for Muse, naming who the next message goes to; a tap hands the chat to the other one. Muse runs on the owner's Raspberry Pi; eve hides this when it has none.
private struct MuseToggle: View {
    let on: Bool
    let toggle: () -> Void

    var body: some View {
        Button(action: toggle) {
            Image(systemName: on ? "m.circle.fill" : "e.circle")
                .font(.system(size: 20, weight: .regular))
                .foregroundStyle(on ? Color.accentColor : Color.primary)
                .contentTransition(.symbolEffect(.replace))
                .frame(minWidth: 36, minHeight: 36)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(on ? "Talking to Muse" : "Talking to eve")
        .accessibilityHint(on ? "Switches back to eve" : "Switches to Muse")
    }
}
