// Eve Link's logic on the Mac: the call's PCM, the phone's turns, notes and the rendezvous (Tests/run.sh).
import Foundation

var failures = 0
func check(_ ok: Bool, _ what: String, line: Int = #line) {
    if !ok { failures += 1; FileHandle.standardError.write("line \(line): \(what)\n".data(using: .utf8)!) }
}

// Network buffers can start at any address, and the wire is explicitly little-endian.
let wirePCM = Data([0x00, 0x80, 0xff, 0xff, 0x00, 0x00, 0x01, 0x00, 0xff, 0x7f])
check(PCM16.decode(wirePCM) == [-32768, -1, 0, 1, 32767], "signed little-endian PCM")
let padded = Data([0xaa]) + wirePCM + Data([0xaa])
check(PCM16.decode(padded[1..<(padded.count - 1)]) == [-32768, -1, 0, 1, 32767], "unaligned PCM slice")
check(PCM16.decode(Data()) == [], "empty PCM")
check(PCM16.decode(Data([0])) == nil && PCM16.decode(wirePCM + Data([0])) == nil, "truncated PCM refused")

// The phone's own turns (Shared/PhoneTurn.swift, docs/action-button.md).
// URL routing: pair and talk go their ways; other schemes and hosts are refused.
let pairURL = URL(string: "evelink://pair?u=https://example.invalid&t=" + String(repeating: "x", count: 32))!
check(LinkRoute(pairURL) == .pair(pairURL), "pair link routes to pairing")
check(LinkRoute(URL(string: "evelink://talk")!) == .talk, "talk link routes to a turn")
check(LinkRoute(URL(string: "EveLink://TALK")!) == .talk, "scheme and host are case-insensitive")
check(LinkRoute(URL(string: "evelink://other")!) == nil, "unknown host refused")
check(LinkRoute(URL(string: "https://talk")!) == nil, "other scheme refused")

// One Action Button press, from each place the call can be.
check(PressAction.decide(paired: false, phoneTalking: false, eveSpeaking: false) == .notPaired, "unpaired: nothing")
check(PressAction.decide(paired: false, phoneTalking: true, eveSpeaking: true) == .notPaired, "unpaired wins")
check(PressAction.decide(paired: true, phoneTalking: false, eveSpeaking: false) == .start, "idle: start")
check(PressAction.decide(paired: true, phoneTalking: true, eveSpeaking: false) == .send, "talking: send")
check(PressAction.decide(paired: true, phoneTalking: true, eveSpeaking: true) == .send, "talking beats speaking")
check(PressAction.decide(paired: true, phoneTalking: false, eveSpeaking: true) == .bargeIn, "speaking: barge in")
// Notes on the phone (owner, 2026-10-04): while notes are on, every press stops them, whatever else is going on.
check(PressAction.decide(paired: true, takingNotes: true, phoneTalking: false, eveSpeaking: false) == .stopNotes,
      "notes: a press stops them")
check(PressAction.decide(paired: true, takingNotes: true, phoneTalking: true, eveSpeaking: false) == .stopNotes,
      "notes beat a live turn")
check(PressAction.decide(paired: true, takingNotes: true, phoneTalking: false, eveSpeaking: true) == .stopNotes,
      "notes beat eve speaking (its 'notes are on' reply)")
check(PressAction.decide(paired: false, takingNotes: true, phoneTalking: false, eveSpeaking: false) == .notPaired,
      "unpaired still wins")
check(PressAction.decide(paired: true, takingNotes: false, phoneTalking: false, eveSpeaking: false) == .start,
      "notes off: an ordinary start (control)")
check(NotesMode.on.active && NotesMode.stopping.active && !NotesMode.off.active, "notes modes")

// End of speech: 100 ms chunks at 24 kHz.
let loud = [Int16](repeating: 0, count: 2400).enumerated().map { $0.offset % 2 == 0 ? Int16(3000) : Int16(-3000) }
let quiet = [Int16](repeating: 20, count: 2400)
check(EndOfSpeech.rms(loud) > 0.05 && EndOfSpeech.rms(quiet) < 0.015, "rms tells speech from hiss")
var ear = EndOfSpeech()
var verdicts: [EndOfSpeech.Verdict] = []
for _ in 0..<10 { verdicts.append(ear.feed(loud, rate: 24_000)) }      // 1 s of speech
check(verdicts.allSatisfy { $0 == .going } && ear.heard, "speech keeps the turn open")
verdicts = []
for _ in 0..<12 { verdicts.append(ear.feed(quiet, rate: 24_000)) }     // 1.2 s of quiet
check(Array(verdicts.prefix(11)).allSatisfy { $0 == .going } && verdicts.last == .spoke, "1.2 s pause ends the turn")
var pause = EndOfSpeech()
_ = pause.feed(loud, rate: 24_000)
for _ in 0..<8 { _ = pause.feed(quiet, rate: 24_000) }
check(pause.feed(loud, rate: 24_000) == .going, "speech after a short pause resets the silence clock")
for _ in 0..<11 { check(pause.feed(quiet, rate: 24_000) == .going, "short pause after reset") }
var mute = EndOfSpeech()
var last = EndOfSpeech.Verdict.going
var chunks = 0
while last == .going && chunks < 200 { last = mute.feed(quiet, rate: 24_000); chunks += 1 }
check(last == .silent && chunks == 80, "no speech for 8 s: silent (\(chunks) chunks)")
var long = EndOfSpeech(longest: 2)
last = .going
chunks = 0
while last == .going && chunks < 200 { last = long.feed(loud, rate: 24_000); chunks += 1 }
check(last == .tooLong && chunks == 20, "the longest turn is capped (\(chunks) chunks)")
var empty = EndOfSpeech()
check(empty.feed([], rate: 24_000) == .going && EndOfSpeech.rms([]) == 0, "empty chunk")

// A held turn (Hold to talk): no pause or no-speech ending, but still capped.
var held = EndOfSpeech.held(longest: 10)          // past the 8 s no-speech limit of a self-ending turn
last = .going
chunks = 0
while last == .going && chunks < 200 { last = held.feed(quiet, rate: 24_000); chunks += 1 }
check(last == .tooLong && chunks == 100, "a held silent turn is not hung up, only capped (\(chunks) chunks)")
var spokeHeld = EndOfSpeech.held(longest: 3)
_ = spokeHeld.feed(loud, rate: 24_000)
var heldVerdicts: [EndOfSpeech.Verdict] = []
for _ in 0..<15 { heldVerdicts.append(spokeHeld.feed(quiet, rate: 24_000)) }   // 1.5 s pause after speech
check(heldVerdicts.allSatisfy { $0 == .going }, "a pause does not send a held turn")
var takenOver = EndOfSpeech(longest: 10)
for _ in 0..<50 { _ = takenOver.feed(quiet, rate: 24_000) }            // 5 s of a silent Action Button turn
takenOver.hold()
last = .going
chunks = 0
while last == .going && chunks < 200 { last = takenOver.feed(quiet, rate: 24_000); chunks += 1 }
check(last == .tooLong && chunks == 50, "a held-over turn keeps its clock (\(chunks) chunks)")

// Only a phone turn takes the microphone's audio.
check(TurnOwner.phone.takesPhoneAudio && !TurnOwner.none.takesPhoneAudio, "phone audio counts only in a phone turn")

// verification/Eve/LinkTurn.lean's counterexamples, replayed on the decisions Relay.swift takes from PhoneTurn.swift.
// Relay.holdBegan, with the turn live or not, and phoneBegan throwing or not.
func holdBegan(_ h: inout TurnHold, liveTurn: Bool, fails: Bool) {
    h.pressed()
    if liveTurn { h.tookOverLiveTurn(); return }
    h.began(endsItself: false)                                     // phoneBegan sets it before the microphone check
    if fails { h.failed() }
}
// P3(a), `p3TraceA`: press, a finger takes the turn over, the address changes, the finger lifts, the retry resumes.
var p3a = TurnHold()
p3a.began(endsItself: true)
holdBegan(&p3a, liveTurn: true, fails: false)
let ends3a = p3a.lastEndsItself
p3a.released()
check(!p3a.retryRestarts(endsItself: ends3a), "P3a: the retry does not reopen a taken-over turn after the lift")
// P3(b), `p3TraceB`: a held turn, the address changes, the finger lifts, a second hold throws (the app stops
// `holding`, so its lift calls nothing), the retry resumes.
var p3b = TurnHold()
holdBegan(&p3b, liveTurn: false, fails: false)
let ends3b = p3b.lastEndsItself
p3b.released()
holdBegan(&p3b, liveTurn: false, fails: true)
check(!p3b.holdDown && !p3b.retryRestarts(endsItself: ends3b), "P3b: a failed hold leaves no finger down")
// Control: a finger still down lets the retry restart its held turn; a turn that ends itself always restarts.
var fingerDown = TurnHold()
holdBegan(&fingerDown, liveTurn: false, fails: false)
check(fingerDown.retryRestarts(endsItself: fingerDown.lastEndsItself), "P3 control: the finger still down restarts the turn")
check(TurnHold().retryRestarts(endsItself: true), "P3 control: an Action Button turn restarts by itself")
// P4, `p4Trace`: an Action Button turn, eve's address changes (the retry starts and awaits refreshAddress), a newer
// turn begins and finishes meanwhile, then the refresh returns. The retry must not start the lost turn after the newer
// one.
func replayP4(guarded: Bool, newerTurnMeanwhile: Bool, callOpenNow: Bool = false) -> Bool {
    var gen = TurnGeneration(), hold = TurnHold(), turn = TurnOwner.none
    hold.began(endsItself: true); turn = .phone; gen.bump()          // press() → phoneBegan
    gen.bump()                                                       // fromEve(.open)
    let endsItself = hold.lastEndsItself, since = gen.count           // fromEve(.ended "address changed")
    turn = .none
    if newerTurnMeanwhile {                                          // while refreshAddress() awaits
        turn = .phone; gen.bump()                                    // press() → phoneBegan
        turn = .none                                                 // phoneEnded
    }
    guard hold.retryRestarts(endsItself: endsItself) else { return false }
    if guarded { return gen.retryMayStart(since: since, turn: turn, callOpen: callOpenNow) }
    return true                                                      // 1dd0f26: phoneBegan runs
}
check(replayP4(guarded: false, newerTurnMeanwhile: true), "P4 control: 1dd0f26 restarts the lost turn over the newer one")
check(!replayP4(guarded: true, newerTurnMeanwhile: true), "P4: a turn begun during the refresh stops the retry")
check(replayP4(guarded: true, newerTurnMeanwhile: false), "P4 control: with nothing new the retry restarts the turn")
check(!replayP4(guarded: true, newerTurnMeanwhile: false, callOpenNow: true), "P4: an open call stops the retry")
var liveTurn = TurnGeneration()
check(!liveTurn.retryMayStart(since: 0, turn: .phone, callOpen: false), "P4: a live turn stops the retry")
liveTurn.bump()
check(!liveTurn.retryMayStart(since: 0, turn: .none, callOpen: false), "P4: a call that opened stops the retry")
print("LINK_TURN_OK")

// What the intent says when it cannot start, and the Live Activity's words.
check(PhoneTurnError.notPaired.description == "Pair Eve Link first: on the Mac, run eve-bridge link pair.", "not paired text")
check(PhoneTurnError.micUnasked.description.contains("Open Eve Link"), "mic unasked text")
check(CallPhase.listening.nextPress == "Send" && CallPhase.speaking.nextPress == "Interrupt"
      && CallPhase.waiting.nextPress == "Talk", "Live Activity button words")
check(CallPhase.notes.title == "Taking notes" && CallPhase.notes.nextPress == "Stop", "notes: island words")
let notesJSON = try JSONEncoder().encode(CallPhase.notes)
check(String(decoding: notesJSON, as: UTF8.self) == "\"notes\""
      && (try? JSONDecoder().decode(CallPhase.self, from: notesJSON)) == .notes, "notes phase round-trips")

// The audio a dropped notes call holds: in order, capped at its limit with the oldest dropped, drained in frames.
var notesHeld = NotesBuffer(seconds: 1, rate: 10)   // 10 samples
notesHeld.add((0..<4).map(Int16.init))
notesHeld.add((4..<7).map(Int16.init))
check(notesHeld.pcm == (0..<7).map(Int16.init) && notesHeld.dropped == 0, "held in order under the limit")
notesHeld.add((7..<13).map(Int16.init))
check(notesHeld.pcm == (3..<13).map(Int16.init) && notesHeld.dropped == 3, "over the limit: the oldest go")
let drained = notesHeld.drain(size: 4)
check(drained.map(\.count) == [4, 4, 2] && drained.flatMap { $0 } == (3..<13).map(Int16.init), "drained in frames")
check(notesHeld.pcm.isEmpty && notesHeld.dropped == 0 && notesHeld.drain(size: 4).isEmpty, "empty after a drain")
check(NotesBuffer().limit == 60 * 24_000, "a minute at 24 kHz by default")
// A lost notes call is dialled back while notes are on or a Stop waits to go out; an end eve chose is final.
check(NotesDrop.decide(notes: .on, endedByEve: false) == .callBack, "notes on, dropped: call back")
check(NotesDrop.decide(notes: .stopping, endedByEve: false) == .callBack,
      "Stop pressed while dialling back: keep calling back, the stop and the held audio still go out")
check(NotesDrop.decide(notes: .on, endedByEve: true) == .giveUp, "eve ended it: final")
check(NotesDrop.decide(notes: .off, endedByEve: false) == .giveUp, "no notes: an ordinary end (control)")

// A notes call that hears nothing (not even a pong) for 25 s is half-open; an ordinary call is never judged.
let t0 = Date(timeIntervalSince1970: 1_000)
var alive = NotesLiveness(now: t0)
check(!alive.dead(t0.addingTimeInterval(600)), "not watched: never dead (an ordinary call is quiet)")
alive.watch(true, now: t0)
check(!alive.dead(t0.addingTimeInterval(24)), "notes: quiet under 25 s is alive")
check(alive.dead(t0.addingTimeInterval(26)), "notes: nothing for 26 s is a drop")
alive.heard(t0.addingTimeInterval(20))
check(!alive.dead(t0.addingTimeInterval(40)), "a pong keeps it alive")
alive.watch(false, now: t0.addingTimeInterval(40))
check(!alive.dead(t0.addingTimeInterval(400)), "writing up (not notes): not judged")
alive.watch(true, now: t0.addingTimeInterval(400))
check(!alive.dead(t0.addingTimeInterval(410)), "watched again: the clock starts from then")
let phaseJSON = try JSONEncoder().encode(CallPhase.thinking)
check(String(decoding: phaseJSON, as: UTF8.self) == "\"thinking\""
      && (try? JSONDecoder().decode(CallPhase.self, from: phaseJSON)) == .thinking, "phase round-trips")
print("PHONE_TURN_OK")


// ---- the rendezvous (Shared/Rendezvous.swift): the topic must equal the daemon's ----------------------------
// Vector from Python: stick_link.rendezvous_topic("a" * 40).
check(Rendezvous.topic(token: String(repeating: "a", count: 40)) == "evelink-a7c4bc0e3e702a6abc8c7afe80e62b5d",
      "rendezvous topic matches the daemon's")
let ntfyBody = """
{"id":"1","time":1,"event":"open","topic":"t"}
{"id":"2","time":2,"event":"message","topic":"t","message":"https://old-name.trycloudflare.com"}
{"id":"3","time":3,"event":"message","topic":"t","message":"https://evil.example.com"}
{"id":"4","time":4,"event":"message","topic":"t","message":"https://new-name-here.trycloudflare.com"}
{"id":"5","time":5,"event":"message","topic":"t","message":"https://x.trycloudflare.com/path"}
"""
check(Rendezvous.newest(in: ntfyBody)?.absoluteString == "https://new-name-here.trycloudflare.com",
      "newest believable address wins; other hosts and paths are ignored")
check(Rendezvous.newest(in: "") == nil, "empty topic gives nothing")
check(!Rendezvous.isTunnel("http://a.trycloudflare.com") && Rendezvous.isTunnel("https://a-b-1.trycloudflare.com"),
      "only https quick-tunnel origins are believed")
// Notifications (Shared/Rendezvous.swift, NotifyTopic): vector from Python, notify.notify_topic("a" * 40).
check(NotifyTopic.topic(token: String(repeating: "a", count: 40)) == "eve-312f09f108bc0795afe2c8447ddfbd6a",
      "notify topic matches the daemon's")
check(NotifyTopic.topic(token: String(repeating: "a", count: 40)) != Rendezvous.topic(token: String(repeating: "a", count: 40)),
      "notify and rendezvous topics differ")
check(LinkRoute(URL(string: "evelink://chat")!) == .chat, "a notification's tap routes to the Chat")
print("RENDEZVOUS_OK")

// ---- the chat's rules and transport (Shared/ChatLimits.swift, Shared/ChatTransport.swift, docs/app-chat.md) ----
// The chat's own logic (the thread, the ledger, the queue, cards) is tested in Packages/*/Tests with `swift test`.

// The composer after a send (ComposerEcho): the keyboard putting the sent words back is cleared again; typing is not.
let sentAt = Date(timeIntervalSince1970: 1_000_000)
let soon = sentAt.addingTimeInterval(0.3)
let echo = ComposerEcho("Set a timer for ten minutes", at: sentAt)!
check(echo.matches("Set a timer for ten minutes", now: soon), "the same words come back: an echo")
check(echo.matches("set a timer for ten minutes.", now: soon), "dictation's final case and punctuation: an echo")
check(echo.matches("Set a timer for ten minute", now: soon), "the last word corrected as it commits: an echo")
check(echo.matches("Set a timer for ten minutes please", now: soon), "dictation's last result runs on: an echo")
check(!echo.matches("Set a timer for ten minutes", now: sentAt.addingTimeInterval(ComposerEcho.window + 0.1)),
      "after the window the same words are the owner's")
check(!echo.matches("S", now: soon) && !echo.matches("Set", now: soon), "a new message typed key by key is kept")
check(!echo.matches("Set an alarm for ten minutes", now: soon), "a different message is kept")
check(!echo.matches("", now: soon) && !echo.matches("  \n", now: soon), "an empty field is not an echo")
check(!echo.matches("Set a timer", now: soon), "part of the message is not an echo")
check(ComposerEcho("", at: sentAt) == nil && ComposerEcho(" !? ", at: sentAt) == nil, "no words sent: nothing to echo")
let oneWord = ComposerEcho("ok", at: sentAt)!
check(oneWord.matches("OK", now: soon) && !oneWord.matches("on", now: soon),
      "a one-word message: only that word comes back")

// Links a reply or a card may open: the web in Safari, a few app schemes in their apps, and nothing else.
check(ChatLinks.external(URL(string: "https://example.com/a")!) == .safari, "an https link opens in Safari")
for bad in ["javascript:alert(1)", "file:///etc/passwd", "evelink://pair?u=x", "data:text/html,hi", "https:///nohost"] {
    check(ChatLinks.external(URL(string: bad)!) == nil, "never opened: \(bad)")
}
// The composer's eve/Muse switch (docs/muse.md)
do {
    let ep = ChatEndpoint(base: URL(string: "https://eve.example")!, token: "t0k")
    let read = ChatRequests.muse(ep, on: nil)
    check(read.httpMethod == "GET" && read.url?.path == "/api/link/muse"
          && read.value(forHTTPHeaderField: "Authorization") == "Bearer t0k", "muse: GET reads the switch")
    let flip = ChatRequests.muse(ep, on: true)
    let sent = flip.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Bool] }
    check(flip.httpMethod == "POST" && sent == ["on": true], "muse: POST sends {on}")
    check(MuseSwitch.decode(#"{"ok": true, "available": true, "on": true}"#) == MuseSwitch(available: true, on: true),
          "muse: decode on")
    check(MuseSwitch.decode(#"{"ok": true, "available": false, "on": true}"#) == MuseSwitch(available: false, on: false),
          "muse: never on without a Pi")
    check(MuseSwitch.decode(#"{"ok": true}"#) == nil && MuseSwitch.decode("nope") == nil, "muse: junk refused")
}
for link in ["maps://?q=coffee", "facetime:+15551234567", "facetime-audio:+15551234567", "tel:+15551234567"] {
    check(ChatLinks.external(URL(string: link)!) == .system, "\(link) goes to its app")
}
// The 4000 limit counts Unicode scalars, as the daemon's len() does: 2000 flags are 2000 Characters but 4000 scalars.
let flags = String(repeating: "\u{1F1EF}\u{1F1F5}", count: 2000)
check(flags.count == 2000 && !ChatLimits.tooLong(flags), "4000 scalars pass")
let flagsOver = flags + "\u{1F1EF}"
check(flagsOver.count == 2001 && ChatLimits.tooLong(flagsOver), "4001 scalars refused though only 2001 Characters")
let combining = String(repeating: "e\u{301}", count: 2001)
check(combining.count == 2001 && ChatLimits.tooLong(combining), "combining marks count as the daemon counts them")



// Requests: the token rides in the Authorization header only.
let ep = ChatEndpoint(base: URL(string: "https://a-b.trycloudflare.com")!, token: String(repeating: "k", count: 40))
let turnReq = ChatRequests.turn(ep, text: "hi", clientID: "c1")
let turnBody = (try? JSONSerialization.jsonObject(with: turnReq.httpBody ?? Data())) as? [String: String]
check(turnReq.httpMethod == "POST" && turnReq.url?.absoluteString == "https://a-b.trycloudflare.com/api/link/turn"
      && turnReq.value(forHTTPHeaderField: "Authorization") == "Bearer " + ep.token
      && turnReq.value(forHTTPHeaderField: "Origin") == nil
      && turnBody == ["text": "hi", "client_id": "c1", "grade": "auto", "cards": "json-render"], "the turn request (auto by default)")
for g in ChatGrade.allCases {
    let body = (try? JSONSerialization.jsonObject(with: ChatRequests.turn(ep, text: "hi", clientID: "c1", grade: g)
        .httpBody ?? Data())) as? [String: String]
    check(body?["grade"] == g.rawValue && body?["text"] == "hi", "the speed dial's \(g.rawValue) rides in the turn")
}
check(ChatGrade.allCases.map(\.rawValue) == ["auto", "instant", "think"], "the three grades the daemon takes")
check(ChatGrade.stored(nil) == .auto && ChatGrade.stored("think") == .think && ChatGrade.stored("fast") == .auto,
      "the remembered grade: unknown or none is auto")
let msgReq = ChatRequests.messages(ep, after: "c 9&x", wait: 25)
check(msgReq.httpMethod == "GET" && msgReq.url?.path == "/api/link/messages"
      && URLComponents(url: msgReq.url!, resolvingAgainstBaseURL: false)?.queryItems
         == [URLQueryItem(name: "after", value: "c 9&x"), URLQueryItem(name: "wait", value: "25")]
      && !(msgReq.url?.absoluteString.contains(ep.token) ?? true) && msgReq.timeoutInterval > 25, "the messages request")
check(ChatRequests.messages(ep, after: nil, wait: 0).url?.query == nil, "first page: no query")

// Failures: which ones look up a new address.
check(ChatFailure.from(URLError(.cannotFindHost)).addressMayHaveMoved
      && ChatFailure.from(status: 530, body: Data()).addressMayHaveMoved, "a gone tunnel retries at a new address")
check(!ChatFailure.from(status: 401, body: Data()).addressMayHaveMoved
      && !ChatFailure.from(status: 503, body: Data()).addressMayHaveMoved
      && !ChatFailure.from(URLError(.cancelled)).addressMayHaveMoved, "401, 503 and a cancel do not")
check(ChatFailure.from(status: 401, body: Data()).message.contains("eve-bridge link pair"),
      "a 401 says how to pair again: on the Mac")
check(ChatFailure.from(status: 503, body: Data(#"{"ok":false,"error":"no chat"}"#.utf8)).message == "no chat",
      "503 shows the daemon's words")

// UTF-8 cut at any byte comes out whole.
let words = Array("aé€😀b".utf8)
for cut in 0...words.count {
    var carry: [UInt8] = []
    let joined = UTF8Carry.take(&carry, Array(words[..<cut])) + UTF8Carry.take(&carry, Array(words[cut...]))
    check(joined == "aé€😀b" && carry.isEmpty, "utf-8 cut at byte \(cut)")
}

// SSE forwarding: bytes in, the same text out, in order, before the end; batched when they come together.
let sse = "data: {\"choices\":[{\"index\":0,\"delta\":{\"content\":\"héllo 😀\"}}]}\n\n: ping\n\n" +
    String(repeating: "data: {\"choices\":[{\"index\":0,\"delta\":{\"content\":\"x\"}}]}\n\n", count: 200) + "data: [DONE]\n\n"
let deliveryQueue = DispatchQueue(label: "chat-test")
final class Collected: @unchecked Sendable {
    let lock = NSLock(); var parts: [String] = []; var endedAfter = -1
}
let collected = Collected()
let forwarder = ByteForwarder(schedule: { work in deliveryQueue.async(execute: work) },
                              deliver: { s in collected.lock.withLock { collected.parts.append(s) } })
let byteStream = AsyncStream<UInt8> { c in
    for b in Array(sse.utf8) { c.yield(b) }
    c.finish()
}
try await ByteForwarder.pump(byteStream, into: forwarder)
await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
    forwarder.end { collected.lock.withLock { collected.endedAfter = collected.parts.count }; c.resume() }
}
check(collected.parts.joined() == sse, "forwarded text equals the stream")
check(collected.endedAfter == collected.parts.count && collected.parts.count >= 1, "the end comes after every chunk")
check(collected.parts.count < sse.split(separator: "\n", omittingEmptySubsequences: false).count,
      "chunks are batched (\(collected.parts.count) deliveries)")
check(forwarder.bytesPushed == sse.utf8.count, "every byte counted")
// Split mid-character across pushes, delivered one push per flush.
let slow = Collected()
let one = ByteForwarder(schedule: { work in deliveryQueue.sync(execute: work) },
                        deliver: { s in slow.parts.append(s) })
let emoji = Array("😀\n".utf8)
one.push([emoji[0], emoji[1]]); one.push([emoji[2]]); one.push([emoji[3], emoji[4]])
one.end {}
check(slow.parts == ["😀\n"], "a character split over three pushes arrives whole (\(slow.parts))")
let cutShort = Collected()
let short = ByteForwarder(schedule: { work in deliveryQueue.sync(execute: work) }, deliver: { cutShort.parts.append($0) })
short.push([0x61, 0xF0, 0x9F]); short.end {}
check(cutShort.parts.joined().hasPrefix("a") && cutShort.parts.joined().count == 2, "a cut-off end is still delivered")
print("CHAT_BRIDGE_OK")

// The Work view (Shared/WorkClient.swift): jobs and apps from the daemon.
let jobsJSON = """
{"jobs": [
  {"id": "c12", "kind": "job", "title": "Book the dentist", "status": "waiting", "waiting_for": "go",
   "end_state": "An appointment next week", "deadline": null, "cue": null,
   "phases": [{"n": 2, "do": "act", "goal": "Book it", "door": "one_way", "status": "queued", "executor": "jev", "why": ""},
              {"n": 1, "do": "research", "goal": "Find a slot", "door": "two_way", "status": "ok", "executor": "jev", "why": ""}],
   "checks": [], "spent": {"usd": 0.12, "minutes": 3.5}, "budget": {"usd": 1.0, "minutes": 30},
   "needs_you": true, "actions": ["go", "drop", "launch"]},
  {"id": "c13", "kind": "job", "title": "Compare flights", "status": "active", "waiting_for": null,
   "end_state": "", "phases": [{"n": 1, "do": "research", "goal": "Search", "door": "two_way", "status": "running"}],
   "needs_you": false, "actions": ["done", "drop"]},
  {"id": "c9", "kind": "commitment", "title": "Send the deck", "status": "done", "phases": [],
   "needs_you": false, "actions": ["hide"]},
  {"title": "no id: dropped"}
], "needs_you": 1}
"""
let jobs = WorkJobs.decode(Data(jobsJSON.utf8))
check(jobs?.jobs.map(\.id) == ["c12", "c13", "c9"] && jobs?.needsYou == 1, "jobs decode; a card without an id is left out")
if let j = jobs?.jobs.first {
    check(j.steps.map(\.n) == [1, 2] && j.steps[1].oneWay && !j.steps[0].oneWay, "steps in order, one-way marked")
    check(j.actions == [.go, .drop], "only the actions the app knows (an unknown one is left out)")
    check(j.needsYou && j.statusLine == "Waiting on your Go", "waiting on a Go")
    check(j.stepsDone == 1 && j.progress == 0.5, "one of two steps done")
    check(j.spentUSD == 0.12 && j.budgetUSD == 1.0 && j.endState == "An appointment next week", "spent and budget")
    check(j.steps[1].statusWord == "Needs your Go" && j.steps[0].statusWord == "Done", "step words")
}
check(jobs?.jobs[1].statusLine == "Researching" && jobs?.jobs[1].progress == 0, "a running research step")
let toldJSON = #"{"jobs": [{"id": "c1", "title": "x", "status": "active", "line": "May have happened: check","#
    + #" "steps_done": 1, "phases": [{"n": 1, "status": "failed"}, {"n": 2, "status": "ok"}]}]}"#
let told = WorkJobs.decode(Data(toldJSON.utf8))?.jobs.first
check(told?.statusLine == "May have happened: check" && told?.stepsDone == 1 && told?.progress == 0.5,
      "the daemon's own line and steps done win")
check(jobs?.jobs[2].statusLine == "Done" && jobs?.jobs[2].progress == 1 && jobs?.jobs[2].open == false, "a finished job")
check(jobs?.open.map(\.id) == ["c12", "c13"] && jobs?.finished.map(\.id) == ["c9"], "open first, then finished")
check(jobs?.finished.first?.actions == [.hide] && WorkAction.hide.title == "Delete", "a finished job can be deleted")
check(WorkJobs.decode(Data(#"{"jobs": [{"id": "c1", "title": "x", "needs_you": true}]}"#.utf8))?.needsYou == 1,
      "no needs_you count: counted from the jobs")
check(WorkJobs.decode(Data("[]".utf8)) == nil && WorkJobs.decode(Data("nope".utf8)) == nil, "a bad payload is nil")
// Owner, 2026-10-26: "I don't need to see Dropped jobs". An older daemon still lists them; the app leaves them out.
let withDropped = WorkJobs.decode(Data((#"{"jobs": [{"id": "c1", "title": "a", "status": "waiting", "needs_you": true},"#
    + #" {"id": "c2", "title": "b", "status": "dropped", "actions": ["hide"]},"#
    + #" {"id": "c3", "title": "c", "status": "done", "actions": ["hide"]}], "needs_you": 1}"#).utf8))
check(withDropped?.jobs.map(\.id) == ["c1", "c3"] && withDropped?.finished.map(\.id) == ["c3"]
      && withDropped?.needsYou == 1, "a dropped job is left out; a done one is still listed")
for (status, waiting, line) in [("waiting", "question", "Waiting on your answer"), ("waiting", "budget", "Waiting on a budget raise"),
                                ("waiting", "mac_slot", "Waiting for the Mac"), ("proposed", nil, "Proposed"),
                                ("dropped", nil, "Dropped"), ("active", nil, "Working")] {
    check(WorkJob(id: "c1", title: "t", status: status, waitingFor: waiting).statusLine == line, "status line: \(line)")
}

let appsJSON = #"{"apps": [{"slug": "water", "name": "Water", "updated": "2026-10-08T11:50:02"},"#
    + #" {"slug": "notes", "name": "", "updated": ""}, {"name": "no slug"}]}"#
let apps = WorkApp.decodeList(Data(appsJSON.utf8))
check(apps?.map(\.slug) == ["water", "notes"] && apps?[1].name == "notes", "apps decode; no name shows the slug")
let parts = apps?[0].updatedDate.map { Calendar.current.dateComponents([.year, .month, .day, .hour, .minute], from: $0) }
check(parts?.year == 2026 && parts?.month == 10 && parts?.day == 8 && parts?.hour == 11 && parts?.minute == 50,
      "the app store's local time reads as local")
check(apps?[1].updatedDate == nil && WorkApp.parse("2026-10-08T09:00:00Z") != nil, "no time, and a zoned time")
let tunnel = URL(string: "https://a-b.trycloudflare.com")!
check(WorkApp.decodeOpen(Data(#"{"url": "https://a-b.trycloudflare.com/apps/water/?t=abc"}"#.utf8), base: tunnel)
      == URL(string: "https://a-b.trycloudflare.com/apps/water/?t=abc"), "the open URL on eve's tunnel")
check(WorkApp.decodeOpen(Data(#"{"url": "https://evil.example/apps/water/?t=abc"}"#.utf8), base: tunnel) == nil
      && WorkApp.decodeOpen(Data(#"{"url": "javascript:alert(1)"}"#.utf8), base: tunnel) == nil
      && WorkApp.decodeOpen(Data(#"{"url": "http://a-b.trycloudflare.com/apps/x/"}"#.utf8), base: tunnel) == nil,
      "an open URL anywhere else is refused")

check(WorkActionResult.decode(Data(#"{"ok": true, "id": "c12"}"#.utf8)) == WorkActionResult(ok: true, reason: nil)
      && WorkActionResult.decode(Data(#"{"ok": false, "reason": "there is no open card c1"}"#.utf8))
         == WorkActionResult(ok: false, reason: "there is no open card c1")
      && WorkActionResult.decode(Data("x".utf8)).ok == false, "action results")

let jobsReq = WorkRequests.jobs(ep)
check(jobsReq.httpMethod == "GET" && jobsReq.url?.absoluteString == "https://a-b.trycloudflare.com/api/link/jobs"
      && jobsReq.value(forHTTPHeaderField: "Authorization") == "Bearer " + ep.token
      && jobsReq.value(forHTTPHeaderField: "Origin") == nil, "the jobs request")
for action in WorkAction.allCases {
    let r = WorkRequests.act(ep, job: "c12", action)
    check(r.httpMethod == "POST" && r.url?.path == "/api/link/jobs/c12/\(action.rawValue)"
          && r.value(forHTTPHeaderField: "Authorization") == "Bearer " + ep.token
          && !(r.url?.absoluteString.contains(ep.token) ?? true), "the \(action.rawValue) request")
}
check(WorkAction.allCases.map(\.rawValue) == ["go", "done", "drop", "raise", "happened", "didnt", "hide"],
      "the seven actions the daemon takes")
let goReq = WorkRequests.act(ep, job: "c12", .go, rev: 3)
check(goReq.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Int] } == ["rev": 3],
      "a Go carries the revision the sheet showed")
check(WorkRequests.act(ep, job: "c12", .drop, rev: 3).httpBody == Data("{}".utf8)
      && WorkRequests.act(ep, job: "c12", .go).httpBody == Data("{}".utf8), "only a Go with a revision sends one")
let doubtJSON = #"{"jobs": [{"id": "c1", "title": "x", "rev": 2, "actions": ["happened", "didnt", "drop"]}]}"#
let doubtJob = WorkJobs.decode(Data(doubtJSON.utf8))?.jobs.first
check(doubtJob?.rev == 2 && doubtJob?.actions == [.happened, .didnt, .drop], "an act in doubt: its two answers, no Go")
check(WorkRequests.apps(ep).url?.path == "/api/link/apps" && WorkRequests.apps(ep).httpMethod == "GET", "the apps request")
let openReq = WorkRequests.openApp(ep, slug: "water")
check(openReq.httpMethod == "POST" && openReq.url?.path == "/api/link/apps/water/open"
      && openReq.value(forHTTPHeaderField: "Authorization") == "Bearer " + ep.token, "the open request")
check(WorkRequests.openApp(ep, slug: "a/../b").url?.absoluteString
      == "https://a-b.trycloudflare.com/api/link/apps/a%2F..%2Fb/open", "a slug cannot climb the path")
check(WorkFailure.from(status: 503, body: Data(), for: .jobs).message == "eve's chief is off."
      && WorkFailure.from(status: 503, body: Data(), for: .apps).message == "eve's app builder is off."
      && WorkFailure.from(status: 404, body: Data(), for: .apps).message == "That isn't there any more."
      && WorkFailure.from(status: 530, body: Data(), for: .jobs).addressMayHaveMoved, "work failures")
// New job (owner, 2026-10-09): the request, and what it came to.
let startReq = WorkRequests.start(ep, goal: "  Plan my trip to Rome \n", detail: "  under $200 a night ", clientID: "job-1")
let startBody = startReq.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: String] }
check(startReq.httpMethod == "POST" && startReq.url?.path == "/api/link/jobs"
      && startReq.value(forHTTPHeaderField: "Authorization") == "Bearer " + ep.token
      && startReq.value(forHTTPHeaderField: "Origin") == nil && startReq.timeoutInterval == WorkRequests.startTimeout
      && startBody == ["goal": "Plan my trip to Rome", "detail": "under $200 a night", "client_id": "job-1"],
      "the New job request: trimmed, with its client id, and a long wait")
let bareBody = WorkRequests.start(ep, goal: "x", detail: "   ", clientID: "job-2").httpBody
    .flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: String] }
check(bareBody == ["goal": "x", "client_id": "job-2"], "no details: no detail key")
let longBody = WorkRequests.start(ep, goal: String(repeating: "g", count: 1500), detail: String(repeating: "d", count: 2500),
                                  clientID: "job-3").httpBody
    .flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: String] }
check(longBody?["goal"]?.count == WorkRequests.maxGoal && longBody?["detail"]?.count == WorkRequests.maxDetail,
      "the goal and details are cut to the daemon's limits")
let startedJSON = #"{"ok": true, "said": ["On it."], "job": {"id": "c7", "title": "Rome trip", "status": "active", "rev": 1, "phases": [{"n": 1, "do": "research", "goal": "flights", "door": null, "status": "queued"}], "needs_you": false, "actions": ["drop"]}}"#
let startedJob = WorkStartResult.decode(Data(startedJSON.utf8))
check(startedJob.job?.id == "c7" && startedJob.job?.title == "Rome trip" && startedJob.job?.steps.count == 1
      && startedJob.job?.actions == [.drop] && startedJob.said == ["On it."], "a New job's card decodes as a listed one")
let unfiledStart = WorkStartResult.decode(Data(#"{"ok": false, "reason": "eve answered without starting a job", "said": ["Which city?", ""]}"#.utf8))
check(unfiledStart.job == nil && unfiledStart.said == ["Which city?"] && unfiledStart.problem == "Which city?",
      "no card: eve's own words are the sheet's line")
let quietStart = WorkStartResult.decode(Data(#"{"ok": false, "reason": "eve is still on it", "said": []}"#.utf8))
check(quietStart.job == nil && quietStart.problem == "eve is still on it", "no card and no words: the reason")
check(WorkStartResult.decode(Data(#"{"ok": false, "job": {"id": "c1", "title": "x"}}"#.utf8)).job == nil
      && WorkStartResult.decode(Data(#"{"ok": true, "job": {"title": "no id"}}"#.utf8)).job == nil
      && WorkStartResult.decode(Data("nope".utf8)).problem == "eve didn't start a job.",
      "a card only with ok and an id")
print("WORK_CLIENT_OK")
// Voice mode's hands-free call (Shared/PhoneTurn.swift, docs/voice-mode.md).
let speech = [Int16](repeating: 4000, count: 960)        // 40 ms, RMS about 0.12
let hush = [Int16](repeating: 60, count: 960)            // 40 ms of room hiss, RMS about 0.002
var onset = SpeechOnset()
var fired: [Int16]?
for _ in 0..<30 where fired == nil { fired = onset.feed(hush) }      // 1.2 s of hiss: nothing goes to eve
check(fired == nil && onset.held.count == 12_000, "hiss never starts a turn; only the last 0.5 s is held")
check(onset.feed(speech) == nil, "one 40 ms burst is not speech yet")
check(onset.feed(hush) == nil && onset.feed(speech) == nil, "a burst after a gap starts the count again")
check(onset.feed(speech) == nil && onset.feed(speech) == nil, "120 ms of voice is not enough")
let started = onset.feed(speech)
check(started?.count == 12_000 && started?.suffix(3840) == ArraySlice(speech + speech + speech + speech),
      "150 ms of voice: the turn starts with the 0.5 s before it, ending on the words")
check(onset.held.isEmpty, "nothing is held after the turn starts")
var clicky = SpeechOnset()
var clickChunk = [Int16](repeating: 60, count: 2400)    // 100 ms of hiss with a 5 ms full-scale click in it
for i in 1000..<1120 { clickChunk[i] = 32_767 }
check(clicky.feed(clickChunk) == nil && clicky.feed(clickChunk) == nil && clicky.feed(clickChunk) == nil,
      "a 5 ms click in a 100 ms chunk is not speech, however loud (10 ms frames, not chunks)")
var longChunks = SpeechOnset()
let voice100 = [Int16](repeating: 4000, count: 2400)
check(longChunks.feed(voice100) == nil && longChunks.feed(voice100)?.count == 4800,
      "100 ms chunks: one is not enough, the second reaches 150 ms")
var split = SpeechOnset()
check(split.feed(Array(speech.prefix(100))) == nil && split.feed(speech + speech + speech) == nil
      && split.feed(speech) != nil, "frames carry across chunk edges")
var taken = SpeechOnset()
_ = taken.feed(hush)
check(taken.drain() == hush && taken.held.isEmpty, "a finger taking the turn gets what was held")
var emptyOnset = SpeechOnset()
check(emptyOnset.feed([]) == nil && emptyOnset.held.isEmpty, "empty chunk")
check(HandsFree.startsNow(phase: .ended, phoneTalking: false, takingNotes: false)
      && HandsFree.startsNow(phase: .waiting, phoneTalking: false, takingNotes: false), "voice mode opens: listen")
check(!HandsFree.startsNow(phase: .thinking, phoneTalking: false, takingNotes: false)
      && !HandsFree.startsNow(phase: .speaking, phoneTalking: false, takingNotes: false),
      "eve is answering: the mic opens when he is done, not over him")
check(!HandsFree.startsNow(phase: .listening, phoneTalking: true, takingNotes: false)
      && !HandsFree.startsNow(phase: .notes, phoneTalking: false, takingNotes: true),
      "a turn already open, or notes: leave them")
check(HandsFree.reopens(handsFree: true, replyToPhone: true, phoneTalking: false, takingNotes: false, callOpen: true),
      "eve is done: the mic opens again")
check(!HandsFree.reopens(handsFree: false, replyToPhone: true, phoneTalking: false, takingNotes: false, callOpen: true),
      "voice mode closed (the Action Button's calls): never reopens by itself")
check(!HandsFree.reopens(handsFree: true, replyToPhone: true, phoneTalking: true, takingNotes: false, callOpen: true)
      && !HandsFree.reopens(handsFree: true, replyToPhone: true, phoneTalking: false, takingNotes: true, callOpen: true)
      && !HandsFree.reopens(handsFree: true, replyToPhone: true, phoneTalking: false, takingNotes: false,
                            callOpen: false)
      && !HandsFree.reopens(handsFree: true, replyToPhone: false, phoneTalking: false, takingNotes: false,
                            callOpen: true), "not over a turn, notes, a closed call, or a call that is not the phone's")
check(VoiceStatus.text(phase: .listening, connected: false, notes: .off, error: nil) == "Connecting…"
      && VoiceStatus.text(phase: .listening, connected: true, notes: .off, error: nil) == "Listening"
      && VoiceStatus.text(phase: .waiting, connected: true, notes: .off, error: nil) == "Listening"
      && VoiceStatus.text(phase: .speaking, connected: true, notes: .off, error: nil) == "eve is speaking"
      && VoiceStatus.text(phase: .thinking, connected: true, notes: .off, error: nil) == "eve is thinking…"
      && VoiceStatus.text(phase: .ended, connected: false, notes: .off, error: nil) == "Connecting…",
      "voice status from the call's phase")
check(VoiceStatus.text(phase: .thinking, connected: true, notes: .off, error: nil, who: "Muse") == "Muse is thinking…"
      && VoiceStatus.text(phase: .speaking, connected: true, notes: .off, error: nil, who: "Muse") == "Muse is speaking"
      && CallPhase.thinking.title(who: "Muse") == "Muse is thinking…" && CallPhase.thinking.title == "eve is thinking…",
      "Muse switched on: the call names Muse (docs/muse.md)")
check(VoiceStatus.text(phase: .ended, connected: false, notes: .off, error: "eve's chat isn't running")
      == "eve's chat isn't running"
      && VoiceStatus.text(phase: .listening, connected: true, notes: .off, error: "") == "Listening",
      "an error wins; an empty one is none")
check(VoiceStatus.text(phase: .notes, connected: true, notes: .on, error: nil) == "Taking notes"
      && VoiceStatus.text(phase: .thinking, connected: true, notes: .stopping, error: nil) == "Writing up your notes…",
      "notes")
print("VOICE_MODE_OK")

// Attachments (docs/app-chat.md, "Attachments"): the ids a turn may carry, the upload request, the daemon's answer.
let upID = "0123456789abcdef0123456789abcdef"
let fourIDs = (0..<4).map { String(repeating: String($0), count: 32) }
check(ChatAttachments.valid(fourIDs) && !ChatAttachments.valid(fourIDs + ["a" + String(repeating: "0", count: 31)]),
      "four ids pass, five do not")
let upEP = ChatEndpoint(base: URL(string: "https://x.trycloudflare.com")!, token: "tok")
let upReq = ChatRequests.upload(upEP, data: Data([1, 2, 3]), name: "Beach day/ü.jpg", mime: "image/jpeg")
check(upReq.httpMethod == "POST" && upReq.url?.path == "/api/link/upload"
      && upReq.value(forHTTPHeaderField: "Authorization") == "Bearer tok"
      && upReq.value(forHTTPHeaderField: "Content-Type") == "image/jpeg" && upReq.httpBody == Data([1, 2, 3]),
      "upload request: raw bytes with the token")
check(upReq.value(forHTTPHeaderField: "X-Filename") == "Beach%20day%2F%C3%BC.jpg", "the file name is percent-encoded")
let attTurnBody = { (r: URLRequest) in (try? JSONSerialization.jsonObject(with: r.httpBody ?? Data())) as? [String: Any] ?? [:] }
check((attTurnBody(ChatRequests.turn(upEP, text: "x", clientID: "c", attachments: [upID]))["attachments"] as? [String])
      == [upID], "a turn request carries the ids")
check(attTurnBody(ChatRequests.turn(upEP, text: "x", clientID: "c"))["cards"] as? String == "json-render",
      "every turn names the card engine the app draws")
check(attTurnBody(ChatRequests.turn(upEP, text: "x", clientID: "c"))["attachments"] == nil,
      "a turn without attachments has no attachments key")
check(ChatUploaded.decode(Data(#"{"ok":true,"id":"\#(upID)","kind":"pdf","name":"lease.pdf"}"#.utf8))
      == ChatUploaded(id: upID, kind: "pdf", name: "lease.pdf"), "the daemon's upload answer")
check(ChatUploaded.decode(Data(#"{"ok":true,"id":"../x","kind":"pdf","name":"a"}"#.utf8)) == nil
      && ChatUploaded.decode(Data(#"{"ok":true,"id":"\#(upID)","kind":"exe","name":"a"}"#.utf8)) == nil
      && ChatUploaded.decode(Data(#"{"ok":false,"error":"too large"}"#.utf8)) == nil, "a bad upload answer is refused")
check(ChatFailure.from(status: 415, body: Data(#"{"ok":false,"error":"eve takes photos"}"#.utf8)).message
      == "eve takes photos", "a refused type says why")
print("ATTACHMENTS_OK")

// Opening an attachment full size (docs/app-chat.md, "eve's pictures and files"): the request, the local name.
let fileReq = ChatRequests.file(upEP, id: upID)
check(fileReq?.httpMethod == "GET" && fileReq?.url?.absoluteString == "https://x.trycloudflare.com/api/link/file/\(upID)"
      && fileReq?.value(forHTTPHeaderField: "Authorization") == "Bearer tok" && fileReq?.httpBody == nil,
      "the file request: GET with the token")
check(ChatRequests.file(upEP, id: "../x") == nil && ChatRequests.file(upEP, id: upID + "/x") == nil,
      "no file request for a malformed id")
check(ChatFiles.safeName("../../etc/passwd", kind: "text", mime: "text/plain") == "etcpasswd.txt",
      "no slash and no leading dot: one component")
check(!ChatFiles.safeName("../../etc/passwd", kind: "text", mime: "").contains("/"), "never a slash")
check(ChatFiles.safeName("", kind: "image", mime: "image/jpeg") == "Photo.jpg"
      && ChatFiles.safeName("  ", kind: "file", mime: "application/octet-stream") == "File",
      "an empty name is Photo or File, with the type's extension when known")
check(ChatFiles.safeName("lease", kind: "pdf", mime: "application/pdf; charset=binary") == "lease.pdf"
      && ChatFiles.safeName("photos.zip", kind: "file", mime: "application/zip") == "photos.zip",
      "an extension is added only when missing")
check(ChatFiles.safeName("a\u{0}b\u{202E}c.txt", kind: "text", mime: "text/plain") == "abc.txt",
      "control and format characters dropped")
let longSafe = ChatFiles.safeName(String(repeating: "x", count: 300) + ".pdf", kind: "pdf", mime: "application/pdf")
check(longSafe.count == 120 && longSafe.hasSuffix(".pdf"), "a long name keeps its extension")
check(ChatDownload.gone.message.contains("gone") && !ChatDownload.gone.addressMayHaveMoved, "a 404 says it is gone")
print("OPEN_ATTACHMENT_OK")
// eve's controls in the Work view (Shared/ControlsClient.swift): which ones, the requests, each card's answer.
let ctlEP = ChatEndpoint(base: URL(string: "https://x.trycloudflare.com")!, token: "tok")
let ctlInfo = ControlsInfo.decode(Data(#"{"lights":[{"name":"desk lamp","room":"office"},{"name":"strip"},{"name":""}],"spotify":true,"firetv":false}"#.utf8))
check(ctlInfo == ControlsInfo(lights: [LightName(name: "desk lamp", room: "office"), LightName(name: "strip", room: nil)],
                              spotify: true, firetv: false), "the controls listing, a nameless light left out")
check(ctlInfo?.available == [.spotify, .lights], "only what the Mac has, Music first")
check(ControlsInfo.decode(Data(#"{"lights":[],"spotify":false,"firetv":true}"#.utf8))?.available == [.firetv], "TV only")
check(ControlsInfo.decode(Data(#"{"lights":[],"spotify":false,"firetv":false,"memory":true}"#.utf8))?.available == [.memory], "memory only")
// Memory is in Settings, never an Apps row; Notes is the first Apps row (owner, 2026-10-10).
let withAll = ControlsInfo.decode(Data(#"{"lights":[{"name":"strip"}],"spotify":true,"firetv":true,"memory":true,"notes":true}"#.utf8))
check(withAll?.available == [.notes, .spotify, .lights, .firetv, .memory], "the Mac has all five")
check(withAll?.apps == [.notes, .spotify, .lights, .firetv], "Apps lists Notes first and never Memory")
check(ControlsInfo.decode(Data(#"{"lights":[],"spotify":false,"firetv":false,"memory":true}"#.utf8))?.apps == [], "memory alone is no Apps row")
check(ControlsInfo.decode(Data(#"{"lights":[],"spotify":false,"firetv":false}"#.utf8))?.notes == false, "an older Mac has no Notes")
// Pika, the car (Shared/PikaDrive.swift, pika.py): an Apps row only when the Mac says so, after the TV remote.
let withPika = ControlsInfo.decode(Data(#"{"lights":[],"spotify":true,"firetv":true,"memory":true,"notes":true,"pika":true}"#.utf8))
check(withPika?.apps == [.notes, .spotify, .firetv, .pika], "Pika is listed when the Mac has it, Memory never")
check(withAll?.pika == false && !(withAll?.apps.contains(.pika) ?? true), "no pika key: no Pika row (an older Mac, or off)")
check(ControlKind.pika.title == "Pika" && ControlKind.pika.rawValue == "pika", "the control's name is the daemon's")
// Hold to drive: a press drives with its own id, the beat repeats it, only the driving key's release stops.
var pikaHold = PikaHold()
check(pikaHold.renew() == nil && !pikaHold.holding, "nothing held: no beat")
check(pikaHold.press(.forward, id: "a") == PikaCommand(action: "drive", dir: .forward, hold: "a"), "a press drives")
check(pikaHold.renew() == PikaCommand(action: "drive", dir: .forward, hold: "a"), "the beat repeats the same press")
check(pikaHold.press(.left, id: "b") == PikaCommand(action: "drive", dir: .left, hold: "b"), "a second key takes over")
check(pikaHold.release(.forward) == nil && pikaHold.direction == .left, "lifting the replaced key says nothing")
check(pikaHold.release(.left) == PikaCommand(action: "stop", dir: nil, hold: "b") && pikaHold.renew() == nil,
      "lifting the driving key stops, and the beat ends")
check(pikaHold.release(.left) == nil, "a second lift sends nothing more")
_ = pikaHold.press(.back, id: "c")
pikaHold.ended("old")
check(pikaHold.holding, "the Mac ending an older press leaves this one")
pikaHold.ended("c")
check(!pikaHold.holding && pikaHold.renew() == nil, "the Mac ending this press stops the beat")
check(pikaHold.stop() == PikaCommand(action: "stop", dir: nil, hold: "c"), "Stop always sends a stop")
let pikaBody = PikaCommand(action: "drive", dir: .right, hold: "h").body
check(pikaBody["action"] as? String == "drive" && pikaBody["dir"] as? String == "right" && pikaBody["hold"] as? String == "h"
      && PikaCommand(action: "close").body.count == 1, "the bodies the daemon reads")
check(PikaHold.beat < .milliseconds(450 / 2), "two beats fit in the Mac's heartbeat window")
check(PikaReply.decode(Data(#"{"ok":false,"stopped":true,"line":"Pika is busy."}"#.utf8))
      == PikaReply(ok: false, stopped: true, line: "Pika is busy.") && PikaReply.decode(Data("[]".utf8)) == nil,
      "the panel's answer")
let pikaDrive = ControlsRequests.pika(ctlEP, PikaCommand(action: "drive", dir: .forward, hold: "h"))
check(pikaDrive.url?.absoluteString == "https://x.trycloudflare.com/api/link/controls/pika" && pikaDrive.httpMethod == "POST"
      && pikaDrive.value(forHTTPHeaderField: "Authorization") == "Bearer tok" && pikaDrive.timeoutInterval <= 3,
      "a beat is a short POST with the token")
let pikaVideo = ControlsRequests.pikaStream(ctlEP)
check(pikaVideo.url?.path == "/api/link/controls/pika/stream" && pikaVideo.httpMethod == "GET"
      && pikaVideo.value(forHTTPHeaderField: "Authorization") == "Bearer tok"
      && !(pikaVideo.url?.absoluteString.contains("tok") ?? true), "the video asks with the token in the header only")
// The OBSBOT webcam (Shared/ObsbotControl.swift, obsbot_panel.py): an Apps row only when the Mac says so, after Pika.
let withCam = ControlsInfo.decode(Data(#"{"lights":[],"spotify":false,"firetv":true,"memory":true,"notes":false,"pika":true,"obsbot":true}"#.utf8))
check(withCam?.apps == [.firetv, .pika, .obsbot], "the camera is listed when the Mac has it, after Pika")
check(withPika?.obsbot == false && !(withPika?.apps.contains(.obsbot) ?? true), "no obsbot key: no Camera row")
check(ControlKind.obsbot.title == "Camera" && ControlKind.obsbot.rawValue == "obsbot", "the control's name is the daemon's")
var camHold = ObsbotHold()
check(camHold.renew() == nil, "nothing held: no beat")
check(camHold.press(.left, id: "a") == ObsbotCommand(action: "hold", dir: .left, hold: "a"), "a press turns")
check(camHold.renew() == ObsbotCommand(action: "hold", dir: .left, hold: "a"), "the beat repeats the press")
check(camHold.press(.up, id: "b").dir == .up && camHold.release(.left) == nil, "lifting a replaced arrow says nothing")
check(camHold.release(.up) == ObsbotCommand(action: "stop", hold: "b") && camHold.renew() == nil, "lifting stops")
_ = camHold.press(.down, id: "c")
camHold.ended("c")
check(!camHold.holding, "the Mac ending the press stops the beat")
check(ObsbotHold.beat < .milliseconds(450 / 2), "two beats fit in the Mac's heartbeat window")
let camBody = ObsbotCommand(action: "zoom", level: 40).body
check(camBody["action"] as? String == "zoom" && camBody["level"] as? Int == 40 && camBody.count == 2, "zoom's body")
let trackBody = ObsbotCommand(action: "track", on: false).body
check(trackBody["on"] as? Bool == false && ObsbotCommand(action: "hold", dir: .right, hold: "h").body["dir"] as? String == "right",
      "the bodies the daemon reads")
let camStatus = ObsbotReply.decode(Data(#"{"ok":true,"line":"Tiny 3 awake.","camera":"Tiny 3","awake":true,"pan":12,"pitch":-4,"zoom":30,"presets":[{"n":1,"set":true,"name":"Desk"},{"n":2,"set":false,"name":""},{"n":3,"set":true,"name":""}],"modes":["single","desk"]}"#.utf8))
check(camStatus?.pan == 12 && camStatus?.pitch == -4 && camStatus?.zoom == 30 && camStatus?.awake == true
      && camStatus?.presets == [ObsbotPreset(n: 1, name: "Desk"), ObsbotPreset(n: 3, name: "Preset 3")]
      && camStatus?.modes == ["single", "desk"], "a status read: where it points and only the saved presets")
check(ObsbotReply.decode(Data(#"{"ok":false,"stopped":true,"line":""}"#.utf8))?.stopped == true
      && ObsbotReply.decode(Data("[]".utf8)) == nil, "a refused beat, and a body that isn't an object")
check(ObsbotModes.title("voice") == "Follow the voice" && ObsbotModes.title("new") == "New", "the modes' names")
let camBeat = ControlsRequests.obsbot(ctlEP, ObsbotCommand(action: "hold", dir: .up, hold: "h"))
check(camBeat.url?.absoluteString == "https://x.trycloudflare.com/api/link/controls/obsbot" && camBeat.httpMethod == "POST"
      && camBeat.value(forHTTPHeaderField: "Authorization") == "Bearer tok" && camBeat.timeoutInterval <= 3
      && ControlsRequests.obsbot(ctlEP, ObsbotCommand(action: "wake")).timeoutInterval >= 10,
      "a beat is a short POST with the token; a wake may wait for the camera")
let camVideo = ControlsRequests.obsbotStream(ctlEP)
check(camVideo.url?.path == "/api/link/controls/obsbot/stream" && camVideo.httpMethod == "GET"
      && !(camVideo.url?.absoluteString.contains("tok") ?? true), "the picture asks with the token in the header only")
// The video: whole JPEGs between the markers, across reads, only the newest kept.
func fakeJPEG(_ n: UInt8) -> Data { Data([0xFF, 0xD8, n, n, n, 0xFF, 0xD9]) }
var splitter = MJPEGSplitter()
let part = Data("--frame\r\nContent-Type: image/jpeg\r\n\r\n".utf8)
check(splitter.feed(part + fakeJPEG(1).prefix(4)) == nil, "half a frame: nothing yet")
check(splitter.feed(fakeJPEG(1).dropFirst(4) + part) == fakeJPEG(1), "the rest arrives: the frame")
check(splitter.feed(fakeJPEG(2) + part + fakeJPEG(3) + part + fakeJPEG(4).prefix(3)) == fakeJPEG(3), "two at once: the newest")
check(splitter.feed(Data([0xFF, 0xD9])) == Data([0xFF, 0xD8, 4, 0xFF, 0xD9]), "the frame left over ends on the next read")
check(splitter.feed(Data(repeating: 9, count: 100)) == nil && splitter.buffer.count <= 1, "bytes outside a frame are not kept")
var small = MJPEGSplitter(cap: 16)
_ = small.feed(Data([0xFF, 0xD8]) + Data(repeating: 7, count: 64))
check(small.buffer.isEmpty, "a frame that never ends is dropped at the cap")
// The stamps that measure latency (pika.video_part's X-Stamp, pika_rtc.frame_message's 8 bytes).
var stamped = MJPEGSplitter()
let stampedPart = Data("--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 7\r\nX-Stamp: 1760100000123\r\n\r\n".utf8)
check(stamped.feed(stampedPart + fakeJPEG(5)) == fakeJPEG(5) && stamped.stamp == 1760100000123, "a part's X-Stamp is read")
check(stamped.feed(part + fakeJPEG(6)) == fakeJPEG(6) && stamped.stamp == nil, "a part without one has none")
let rtcMessage = Data([0, 0, 0x01, 0x99, 0xCE, 0x22, 0xA1, 0x7B]) + fakeJPEG(7)     // 1760100000123
check(PikaFrameMessage.parse(rtcMessage).map { $0.stamp == 1760100000123 && $0.jpeg == fakeJPEG(7) } == true,
      "a WebRTC frame is its stamp, then the JPEG as the camera made it")
check(PikaFrameMessage.parse(Data([1, 2, 3])) == nil, "a short message is not a frame")
var lat = PikaLatency(path: "webrtc", every: 2)
var report: [String: Any]?
for i in 0..<20 { report = lat.add(stamp: Double(i) * 100, now: Double(i) * 100 + (i < 18 ? 40 : 300)) ?? report }
check(report?["path"] as? String == "webrtc" && report?["p50"] as? Double == 40 && report?["p95"] as? Double == 300
      && (report?["n"] as? Int ?? 0) >= 10, "latency: the median and the slow tail of one path")
// Notes (Shared/NotesText.swift, link_notes.py): the list, a page, its blocks and a to-do's tick.
let notesList = NotesReply.decode(Data(#"{"ok":true,"line":"","folders":["00-vision","01-inbox","03-projects","03-projects/garden","09-archive"],"notes":[{"path":"03-projects/garden/beds.md","folder":"03-projects/garden","title":"Beds","preview":"Raised","modified":1700000100},{"path":"01-inbox/tea.md","folder":"01-inbox","title":"Tea","preview":"buy oolong","modified":1700000200},{"path":"CLAUDE.md","folder":"","title":"This vault","preview":"","modified":1700000300},{"path":"01-inbox/old.md","folder":"01-inbox","title":"Old","preview":"","modified":1600000000},{"path":"08-journals/daily/2026-10-10.md","folder":"08-journals/daily","title":"Today","preview":"","modified":1700000000},{"path":"","title":"no path"}]}"#.utf8))
check(notesList?.ok == true && notesList?.notes.count == 5, "the list decodes; a note without a path is left out")
let grouped = NotesText.group(notesList?.notes ?? [], order: notesList?.folders ?? [])
check(grouped.map(\.path) == ["01-inbox", "03-projects/garden", "08-journals/daily", ""], "folders in the vault's order, root last")
check(grouped.first?.notes.map(\.title) == ["Tea", "Old"], "newest first in a folder")
check(grouped.map(\.name) == ["Inbox", "Projects · Garden", "Journals · Daily", "Vault"], "folder names read as words")
check(NotesText.folderSymbol("01-inbox") == "tray" && NotesText.folderSymbol("x") == "folder", "folder symbols")
check(NotesText.filter(notesList?.notes ?? [], "oolong").map(\.path) == ["01-inbox/tea.md"], "the search field filters as you type")
check(NotesText.filter(notesList?.notes ?? [], "garden beds").map(\.path) == ["03-projects/garden/beds.md"], "every word, the folder too")
let notePage = NotesReply.decode(Data(##"{"ok":true,"path":"01-inbox/tea.md","title":"Tea","body":"# Tea\n","front":["created: 2026-10-01",""],"revision":"abc","editable":false,"undo_id":"","line":""}"##.utf8))
check(notePage?.front == ["created: 2026-10-01"] && notePage?.revision == "abc" && notePage?.editable == false
      && notePage?.undoID == nil, "a page decodes; an empty undo id is none")
let gone = NotesReply.decode(Data(#"{"ok":true,"path":"01-inbox/tea.md","trash_id":"t1","line":"Deleted."}"#.utf8))
check(gone?.trashID == "t1" && gone?.line == "Deleted.", "a delete's restore id")
let pageBody = "# Tea\n\nSome *tea* with [[Oolong|the good one]].\n- [ ] buy oolong\n  - [x] boil water\n- milk\n1. first\n> said once\n```\nlet x = 1\n```\n---\n## Next C#\n"
let blocks = NotesText.blocks(pageBody)
check(blocks.map(\.kind) == [.heading(1), .text, .todo(done: false), .todo(done: true), .bullet, .numbered("1."), .quote, .code, .rule, .heading(2)],
      "every kind of block, blank lines left out")
check(blocks[2].line == 3 && blocks[3].indent == 1 && blocks[3].text == "boil water", "a to-do's line and nesting")
check(blocks[7].text == "let x = 1" && blocks[9].text == "Next C#", "code kept whole; a heading keeps its own #")
check(NotesText.inline(blocks[1].text) == "Some *tea* with the good one.", "a wiki link reads as its alias")
check(NotesText.inline("see [[Beds]] and [[x|y]]") == "see Beds and y", "wiki links read as words")
let ticked = NotesText.toggle(pageBody, line: 3)
check(ticked?.contains("- [x] buy oolong") == true && ticked?.contains("  - [x] boil water") == true, "a tick checks one line")
check(NotesText.toggle(ticked ?? "", line: 4)?.contains("  - [ ] boil water") == true, "and unchecks a nested one")
check(NotesText.toggle(pageBody, line: 0) == nil && NotesText.toggle(pageBody, line: 99) == nil, "only a to-do toggles")
check(NotesText.toggle("- [ ] a\r\nb", line: 0) == "- [x] a\r\nb", "a CRLF line keeps its CR")
var utc = Calendar(identifier: .gregorian)
utc.timeZone = TimeZone(identifier: "UTC")!
let stampNow = Date(timeIntervalSince1970: 1_760_000_000)           // 2025-10-09, a Thursday
check(NotesText.stamp(stampNow.addingTimeInterval(-86_400), now: stampNow, calendar: utc) == "Yesterday", "yesterday")
check(!NotesText.stamp(stampNow.addingTimeInterval(-86_400 * 40), now: stampNow, calendar: utc).isEmpty, "an older day")
print("NOTES_OK")
let memReply = MemoryReply.decode(Data(#"{"ok":true,"line":"","hits":[{"id":"ana","line":"- likes tea","src":"2026-10-01 09:00"},{"id":"x","line":""}],"recalled":["(2026-10-01, app) likes tea",""],"said":[{"day":"2026-10-01","time":"09:00","ch":"telegram","who":"owner","text":"i like tea"}]}"#.utf8))
check(memReply?.hits == [MemoryFact(id: "ana", line: "- likes tea", src: "2026-10-01 09:00")], "a fact decodes; an empty line is dropped")
check(memReply?.recalled == ["(2026-10-01, app) likes tea"] && memReply?.said.first?.who == "owner", "recalled and said decode")
let memPreview = MemoryReply.decode(Data(#"{"ok":true,"total":3,"token":"tok1","line":"3 things match"}"#.utf8))
check(memPreview?.total == 3 && memPreview?.token == "tok1" && memPreview?.isEmpty == true, "a forget preview decodes")
check(MemoryReply.decode(Data(#"{"ok":false,"line":"off","token":""}"#.utf8))?.token == nil, "an empty token is none")
let memHidden = MemoryReply.decode(Data(#"{"ok":true,"hidden":["the dentist","","likes tea"],"line":""}"#.utf8))
check(memHidden?.hidden == ["the dentist", "likes tea"] && memHidden?.isEmpty == true, "the hidden list decodes; an empty one is dropped")
check(memReply?.hidden == [], "no hidden key is an empty list")
check(MemoryReply.decode(Data(#"{"ok":true,"line":"eve won't bring that up again."}"#.utf8))?.line == "eve won't bring that up again.", "a hide's answer decodes")

// The profile's markdown as rows (Shared/MemoryText.swift): front matter and the title go, sections and facts stay.
let profileMD = """
---
id: profile
updated: 2026-10-08
---

# What eve knows about its owner

Dreamt from conversations up to 2026-10-08.

## Life context
- They co-founded [[project-acme]], a booth ([[project-acme]]) (said 2026-09-28).
- A fact that wraps
  onto a second line (said 2026-09-22).

## Preferences
- Likes tea.
"""
let prof = MemoryText.profile(profileMD)
check(prof.updated == "2026-10-08" && prof.intro == "Dreamt from conversations up to 2026-10-08", "front matter and intro")
check(prof.sections.map(\.title) == ["Life context", "Preferences"], "sections by ## heading")
check(prof.sections[0].items[0] == MemoryItem(text: "They co-founded acme, a booth", said: "2026-09-28"), "wikilinks as words, a trailing record name dropped, the said tail as the day")
check(MemoryText.clean("uses [[project-claude-mem]] daily ([[project-x-y]])") == "uses claude-mem daily", "an inline name keeps its hyphens; a trailing one goes")
check(MemoryText.clean("a (real aside)") == "a (real aside)", "words in parentheses stay")
check(prof.sections[0].items[1] == MemoryItem(text: "A fact that wraps onto a second line", said: "2026-09-22"), "a wrapped fact is one row")
check(prof.sections[1].items == [MemoryItem(text: "Likes tea", said: nil)], "no tail, no day")
check(MemoryText.item("Routes searches by Jev ([[preference-web-search-routing]]) (owner, 2026-09-29).") == MemoryItem(text: "Routes searches by Jev", said: "2026-09-29"), "an (owner, day) tail and a trailing link")
check(MemoryText.profile("").isEmpty && MemoryText.profile("# Title only\n").isEmpty, "an empty profile is empty")
check(MemoryText.recalled("(2026-10-01, app) likes tea") == (MemoryText.dayLabel("2026-10-01") + " · app", "likes tea"), "a recalled line splits into caption and text")
check(MemoryText.recalled("plain words") == ("", "plain words"), "no head, no caption")
check(MemoryText.dayLabel("2025-09-22") == "Sep 22, 2025" && MemoryText.dayLabel("junk") == "junk", "a day label")
check(MemoryText.whoLabel("owner") == "you" && MemoryText.whoLabel("eve") == "eve", "who")
check(ControlsInfo.decode(Data("[]".utf8)) == nil, "a listing that is not an object is refused")
let ctlList = ControlsRequests.list(ctlEP)
check(ctlList.httpMethod == "GET" && ctlList.url?.path == "/api/link/controls"
      && ctlList.value(forHTTPHeaderField: "Authorization") == "Bearer tok", "controls listing request")
let ctlPress = ControlsRequests.press(ctlEP, .firetv, body: TvPress(action: "up", count: 3).body)
let ctlPressBody = (try? JSONSerialization.jsonObject(with: ctlPress.httpBody ?? Data())) as? [String: Any] ?? [:]
check(ctlPress.httpMethod == "POST" && ctlPress.url?.path == "/api/link/controls/firetv"
      && ctlPress.value(forHTTPHeaderField: "Authorization") == "Bearer tok"
      && ctlPressBody["action"] as? String == "up" && ctlPressBody["repeat"] as? Int == 3, "a remote press request")
// The registry's apps (app_registry.py, 2026-10-12): the Mac's "apps" list in its order, native or generic sheets.
// An older Mac (no "apps"): today's rows from the legacy keys, unchanged.
check(withAll?.entries == nil && withAll?.rows == [.native(.notes), .native(.spotify), .native(.lights), .native(.firetv)],
      "no apps key: the legacy rows, Notes first, Memory never")
check(withCam?.rows == [.native(.firetv), .native(.pika), .native(.obsbot)], "no apps key: Pika and Camera from the legacy keys")
let regJSON = #"""
{"lights":[{"name":"desk lamp","room":"office"}],"spotify":true,"firetv":false,"memory":true,"notes":true,"pika":false,
 "obsbot":true,
 "apps":[{"id":"spotify","title":"Music","symbol":"music.note","detail":"Spotify","sheet":"native"},
         {"id":"lights","title":"Lights","symbol":"lightbulb","detail":"1 light","sheet":"native"},
         {"id":"obsbot","title":"Camera","symbol":"web.camera","detail":"OBSBOT webcam","sheet":"native"},
         {"id":"fan","title":"Fan","symbol":"fan","detail":"Desk fan","sheet":"generic"},
         {"id":"memory","title":"Memory","sheet":"native"},{"id":"notes","title":"Notes","sheet":"native"},
         {"id":"Bad/Id","title":"x"},{"title":"no id"},{"id":"fan","title":"Fan again"},
         {"id":"kettle"},{"id":"heater","title":"Heater","sheet":"native"},{"id":"car9","sheet":"sideways"}]}
"""#
let reg = ControlsInfo.decode(Data(regJSON.utf8))
let fan = AppEntry(id: "fan", title: "Fan", symbol: "fan", detail: "Desk fan", sheet: "generic")
check(reg?.rows.map(\.id) == ["notes", "spotify", "lights", "obsbot", "fan", "kettle", "heater", "car9"],
      "the Mac's order after Notes; Memory, Notes, bad ids and repeats are no rows")
check(reg?.rows.prefix(4) == [.native(.notes), .native(.spotify), .native(.lights), .native(.obsbot)],
      "the owner's apps open their native sheets")
check(reg?.rows[4] == .generic(fan), "an app with no Swift opens the generic sheet")
check(reg?.rows[5] == .generic(AppEntry(id: "kettle", title: "Kettle")), "a bare entry: its id as the title, the fallback symbol")
if case .generic(let heater)? = reg?.rows[6] { check(heater.title == "Heater", "native asked for, but the phone has no sheet: generic") }
else { check(false, "native asked for, but the phone has no sheet: generic") }
if case .generic(let car)? = reg?.rows[7] { check(car.sheet == "sideways" && car.title == "Car9", "an unknown sheet kind: generic") }
else { check(false, "an unknown sheet kind: generic") }
let tvGeneric = ControlsInfo.decode(Data(#"{"lights":[],"spotify":false,"firetv":true,"apps":[{"id":"firetv","title":"TV","sheet":"generic"}]}"#.utf8))
check(tvGeneric?.rows == [.generic(AppEntry(id: "firetv", title: "TV", detail: "", sheet: "generic"))],
      "the Mac's sheet decides: a known app it marks generic opens the generic sheet")
check(reg?.entry(for: .lights)?.detail == "1 light" && reg?.entry(for: .firetv) == nil, "a native row reads the Mac's words")
let noNotes = ControlsInfo.decode(Data(#"{"lights":[],"spotify":false,"firetv":false,"notes":false,"apps":[{"id":"fan"}]}"#.utf8))
check(noNotes?.rows == [.generic(AppEntry(id: "fan", title: "Fan"))], "no Notes on this Mac: only the apps")
check(ControlsInfo.decode(Data(#"{"lights":[],"spotify":true,"firetv":false,"apps":[]}"#.utf8))?.rows == [],
      "an empty apps list is the Mac's word: no rows, not the legacy ones")
check(ControlsInfo.decode(Data(#"{"lights":[],"spotify":true,"firetv":false,"apps":"junk"}"#.utf8))?.rows == [.native(.spotify)],
      "an apps value that is not a list: the legacy rows")
check(AppEntry.validID("fan") && AppEntry.validID("a") && AppEntry.validID("cam2") && !AppEntry.validID("2cam")
      && !AppEntry.validID("Fan") && !AppEntry.validID("a-b") && !AppEntry.validID("") && !AppEntry.validID(String(repeating: "a", count: 17)),
      "the registry's slot rule")
let longTitle = AppEntry(json: ["id": "fan", "title": String(repeating: "x", count: 100)])
check(longTitle?.title.count == AppEntry.maxTitle && longTitle?.title.hasSuffix("…") == true, "a long title is trimmed")
// The generic sheet's panel (docs/adding-an-app.md): the same example the bridge's check_panel validates.
let panelInline = #"""
{"ok": true, "ui": 1,
 "line": "The fan is on.",
 "status": "On · speed 3",
 "controls": [
   {"type": "toggle", "id": "power", "label": "Power", "on": true, "action": "power"},
   {"type": "slider", "id": "speed", "label": "Speed", "value": 3, "min": 1, "max": 5, "step": 1, "action": "speed"},
   {"type": "button", "id": "boost", "label": "Boost", "symbol": "bolt", "action": "boost"},
   {"type": "button", "id": "off",   "label": "Turn off", "action": "off", "role": "destructive"}
 ]}
"""#
let panelFixture = (try? Data(contentsOf: URL(fileURLWithPath: "bridge/tests/fixtures/app_panel_example.json")))
let panelExample = AppPanel.decode(panelFixture ?? Data(panelInline.utf8))
print(panelFixture == nil ? "app panel: the inline example (no bridge fixture yet)" : "app panel: the bridge's fixture")
let powerCtl = AppControl(id: "power", label: "Power", action: "power", kind: .toggle(on: true))
let speedCtl = AppControl(id: "speed", label: "Speed", action: "speed", kind: .slider(value: 3, min: 1, max: 5, step: 1))
let boostCtl = AppControl(id: "boost", label: "Boost", action: "boost", kind: .button(symbol: "bolt", destructive: false))
let offCtl = AppControl(id: "off", label: "Turn off", action: "off", kind: .button(symbol: nil, destructive: true))
check(panelExample == AppPanel(ok: true, ui: 1, line: "The fan is on.", status: "On · speed 3",
                               controls: [powerCtl, speedCtl, boostCtl, offCtl]), "the contract's example decodes")
let oddPanel = AppPanel.decode(Data(#"""
{"ok":true,"ui":2,"controls":[{"type":"dial","id":"d","action":"spin"},{"type":"slider","id":"s","action":"s","min":5,"max":5},
 {"type":"slider","id":"t","action":"t","min":9,"max":1},{"type":"button","id":"nolabel","action":"go"},
 {"type":"button","label":"No action"},{"type":"toggle","id":"nolabel","action":"again"},
 {"type":"slider","id":"w","action":"w","min":0,"max":10,"value":42,"step":0},
 {"type":"slider","id":"b","action":"b","min":true,"max":10}]}
"""#.utf8))
check(oddPanel?.controls?.map(\.id) == ["nolabel", "w"],
      "unknown types, empty sliders, no action, a repeated id and a boolean bound are dropped")
check(oddPanel?.controls?.first?.label == "go" && oddPanel?.ui == 2, "a control with no label shows its action")
check(oddPanel?.controls?.last?.kind == .slider(value: 10, min: 0, max: 10, step: nil), "a value past the end is held, a zero step dropped")
let manyJSON = "{\"ok\":true,\"controls\":[" + (0..<30).map { #"{"type":"button","id":"b\#($0)","action":"a\#($0)"}"# }
    .joined(separator: ",") + "]}"
check(AppPanel.decode(Data(manyJSON.utf8))?.controls?.count == AppPanel.maxControls, "at most 24 controls")
check(AppPanel.decode(Data(#"{"ok":true,"line":"Boosted."}"#.utf8))?.controls == nil, "an answer with no controls says so")
check(AppPanel.decode(Data(#"{"ok":false,"reason":"The fan is unplugged."}"#.utf8))
      == AppPanel(ok: false, ui: 1, line: "The fan is unplugged.", status: nil, controls: nil), "a refusal's line")
check(AppPanel.decode(Data("[]".utf8)) == nil, "an answer that is not an object is refused")
// What each control sends back.
check(boostCtl.body() as NSDictionary == ["action": "boost"] as NSDictionary, "a button sends its action")
check(powerCtl.body(on: false) as NSDictionary == ["action": "power", "on": false] as NSDictionary, "a toggle sends its new setting")
check(speedCtl.body(value: 4.4) as NSDictionary == ["action": "speed", "value": 4] as NSDictionary
      && speedCtl.body(value: 4.4)["value"] is Int, "a slider sends its value on its step, whole as a whole number")
check(speedCtl.body(value: 99)["value"] as? Int == 5 && speedCtl.body(value: -3)["value"] as? Int == 1, "held to the range")
let fineCtl = AppControl(id: "f", label: "F", action: "f", kind: .slider(value: 0, min: 0, max: 1, step: nil))
check(fineCtl.body(value: 0.25)["value"] as? Double == 0.25, "a slider with no step sends what was set")
check(AppControl.snap(7, min: 1, max: 10, step: 3) == 7 && AppControl.snap(8.6, min: 1, max: 10, step: 3) == 10
      && AppControl.snap(.nan, min: 1, max: 10, step: nil) == 1, "steps count from min")
// The sheet's model: one press at a time, shown at once, taken back on a failure; an answer without controls keeps them.
var appModel = AppPanelModel()
check(!appModel.answered && appModel.controls.isEmpty, "a new sheet waits for its first answer")
check(appModel.refresh() as NSDictionary? == ["action": "status"] as NSDictionary, "the sheet opens with a status read")
check(appModel.refresh() == nil && appModel.busy, "a second call waits for the first")
appModel.finish(.success(panelExample!))
check(appModel.answered && !appModel.busy && appModel.status == "On · speed 3" && appModel.line == "The fan is on."
      && appModel.controls.count == 4 && !appModel.failed, "the first answer draws the sheet")
check(appModel.press(powerCtl, on: false) as NSDictionary? == ["action": "power", "on": false] as NSDictionary,
      "a toggle press")
check(appModel.controls.first?.kind == .toggle(on: false) && appModel.press(boostCtl) == nil, "shown at once; one press at a time")
appModel.finish(.success(AppPanel(ok: true, ui: 1, line: "Off.", status: nil, controls: nil)))
check(appModel.controls.first?.kind == .toggle(on: false) && appModel.line == "Off." && appModel.status == "On · speed 3",
      "an answer with no controls or status keeps the last ones")
_ = appModel.press(speedCtl, value: 5)
appModel.finish(.failure(ChatFailure(message: "eve didn't answer.", addressMayHaveMoved: false)))
check(appModel.controls[1].kind == .slider(value: 3, min: 1, max: 5, step: 1) && appModel.failed
      && appModel.line == "eve didn't answer.", "a failed press takes its setting back and says why")
_ = appModel.press(powerCtl, on: true)
appModel.finish(.success(AppPanel(ok: false, ui: 1, line: "", status: nil, controls: nil)))
check(appModel.controls.first?.kind == .toggle(on: false) && appModel.failed && appModel.line == "That didn't work.",
      "a refusal takes the setting back")
_ = appModel.press(offCtl)
appModel.finish(.success(AppPanel(ok: true, ui: 1, line: "Off.", status: "Off", controls: [powerCtl])))
check(appModel.controls == [powerCtl] && appModel.status == "Off" && !appModel.failed, "an answer with controls redraws them")
check(appModel.press(speedCtl, value: 2) == nil && !appModel.busy, "a control that is gone sends nothing")
// The request: the same door as the native sheets.
let appPress = ControlsRequests.pressApp(ctlEP, id: "fan", body: powerCtl.body(on: true))
let appPressBody = (try? JSONSerialization.jsonObject(with: appPress.httpBody ?? Data())) as? [String: Any] ?? [:]
check(appPress.httpMethod == "POST" && appPress.url?.path == "/api/link/controls/fan"
      && appPress.value(forHTTPHeaderField: "Authorization") == "Bearer tok" && appPress.timeoutInterval == 30
      && appPressBody["action"] as? String == "power" && appPressBody["on"] as? Bool == true, "a generic press request")
check(ControlsRequests.press(ctlEP, .lights, body: [:]).url == ControlsRequests.pressApp(ctlEP, id: "lights", body: [:]).url,
      "a native press is the same request")
print("APP_REGISTRY_OK")
check(TvPress(action: "select").body.count == 1, "one tap sends no repeat")
check(LightChoice.choices([LightName(name: "lamp", room: "office")]).map(\.value) == ["all"], "one light: All only")
check(LightChoice.choices([LightName(name: "lamp", room: "office"), LightName(name: "strip", room: "office"),
                           LightName(name: "bulb", room: nil)]).map(\.label) == ["All", "Office", "Lamp", "Strip", "Bulb"],
      "All, each room once, each light")
check(LightSwatch.hex(red: 1, green: 0.5, blue: -1) == "#ff8000", "a picked colour as hex, clamped")
check(LightSwatch.rgb("#ff8000").map { $0.0 == 1 && $0.2 == 0 } == true && LightSwatch.rgb("#zz") == nil, "hex back")
let ltStatus = LightsReply.decode(Data(##"{"ok":true,"lights":[{"name":"lamp","reachable":true,"on":true,"brightness":60,"color":"cyan","rgb":"#19ffff"},{"name":"strip","reachable":false,"reason":"timeout"},{"name":"bulb","reachable":true,"on":false}]}"##.utf8))
check(ltStatus?.said == "lamp: cyan 60% · strip: not answering · bulb: off" && ltStatus?.brightness == 60,
      "a lights status read, said as the Mini App says it")
check(LightsReply.decode(Data(#"{"ok":false,"line":"Unknown colour 'x'."}"#.utf8))?.said == "Unknown colour 'x'.",
      "a refused change says why")
let music = MusicState.decode(Data(#"{"ok":true,"playing":true,"track":"Song","artists":["A","B"],"album":"LP","art":"https://i.scdn.co/image/ab","device":{"name":"Mac","volume":40,"active":true},"devices":[{"name":"Mac","active":true},{"name":"Echo","restricted":true}],"mode":false,"line":"Playing."}"#.utf8))
check(music?.track == "Song" && music?.byLine == "A, B · LP" && music?.volume == 40 && music?.playing == true
      && music?.art?.absoluteString == "https://i.scdn.co/image/ab" && music?.devices.count == 2
      && music?.devices.last?.restricted == true && music?.mode == false && music?.line == "Playing.", "a Music answer")
check(MusicState.decode(Data(#"{"ok":true,"track":"x","art":"https://evil.example/a.jpg"}"#.utf8))?.art == nil,
      "artwork only from Spotify's image host")
check(MusicState.decode(Data(#"{"ok":false,"reason":"Couldn't reach Spotify."}"#.utf8))?.line == "Couldn't reach Spotify.",
      "a Music failure says why")
let tv = TvState.decode(Data(#"{"ok":true,"power":"screensaver","app":null,"volume":44,"muted":false,"now":"TV on — screensaver, volume 44%","line":"","apps":["YouTube","Netflix"]}"#.utf8))
check(tv?.isOn == true && tv?.volume == 44 && tv?.muted == false && tv?.apps == ["YouTube", "Netflix"]
      && tv?.now?.hasPrefix("TV on") == true, "a TV answer")
var tvq = TvQueue()
tvq.push(TvPress(action: "down"))
check(tvq.next() == TvPress(action: "down") && tvq.next() == nil, "one press at a time")
tvq.push(TvPress(action: "down")); tvq.push(TvPress(action: "down")); tvq.push(TvPress(action: "select"))
tvq.push(TvPress(action: "volume", volume: 20)); tvq.push(TvPress(action: "volume", volume: 35))
check(tvq.pending.map(\.action) == ["down", "down", "select", "volume"] && tvq.pending[1].count == 2
      && tvq.pending[3].volume == 35, "taps behind the one on its way coalesce; the newest volume wins")
tvq.finished()
check(tvq.next() == TvPress(action: "down", count: 2), "the coalesced press goes next, in order")
tvq.push(TvPress(action: "power_on")); tvq.push(TvPress(action: "power_on"))
check(tvq.pending.suffix(2).map(\.action) == ["power_on", "power_on"], "only d-pad keys coalesce")
check(WorkFailure.from(status: 404, body: Data(#"{"ok":false,"line":"eve has no TV on this computer."}"#.utf8),
                       for: .controls).message == "eve has no TV on this computer.", "a missing device says so")
check(WorkFailure.from(status: 404, body: Data("not found".utf8), for: .controls).message.contains("update"),
      "an older eve without controls says to update it")
print("CONTROLS_OK")

// The home-screen widget (Shared/Today.swift, docs/widget.md): GET /api/link/today, the cache, the fallback, the rows.
check(LinkRoute(URL(string: "evelink://work")!) == .work, "the widget's tap routes to the Work view")
let todayJSON = Data(#"""
{"at": 1000, "needs_you": 3, "needs": [{"id": "c1", "kind": "job", "title": "Book it", "line": "Waiting on your Go"},
 {"id": "c2", "kind": "job", "title": "", "line": "no title: dropped"}],
 "going": [{"id": "c5", "kind": "job", "title": "Compare flights", "line": "Researching"},
           {"id": "w1", "kind": "watch", "title": "Desk chair", "line": "$320.00"}],
 "today": [{"title": "Trip", "start": 0, "end": 99999, "all_day": true},
           {"title": "Review", "start": 900, "end": 1800, "all_day": false, "place": "Room 4"},
           {"title": "Breakfast", "start": 100, "end": 400, "all_day": false},
           {"title": "Dentist", "start": 4000, "end": 5000, "all_day": false}, {"start": 1}],
 "now": [{"kind": "music", "title": "A song", "line": "Someone"}], "sources": {"jobs": "ok"}}
"""#.utf8)
let todayFeed = TodayFeed.decode(todayJSON)
check(todayFeed?.needsYou == 3 && todayFeed?.needs.map(\.id) == ["c1"] && todayFeed?.going.count == 2
      && todayFeed?.events.count == 4 && todayFeed?.now.first?.kind == "music", "the feed decodes; untitled rows drop")
check(todayFeed?.events(at: Date(timeIntervalSince1970: 1000)).map(\.title) == ["Trip", "Review", "Dentist"],
      "an event that ended is not drawn")
check(TodayFeed.decode(Data("{}".utf8)) == nil && TodayFeed.decode(Data("[]".utf8)) == nil, "no 'at': refused")
let signinFeed = TodayFeed.decode(Data(#"{"at": 5, "needs_you": 1, "needs": [{"id": "signin-google", "kind": "signin", "title": "Sign in to Google", "line": "apps login google on the Mac"}]}"#.utf8))
check(signinFeed?.needs.first.map { TodayLayout.symbol($0, needs: true) } == "key"
      && TodayLayout.symbol(TodayRow(kind: "job", title: "x"), needs: true) == "hand.raised"
      && signinFeed?.isEmpty(at: Date(timeIntervalSince1970: 5)) == false, "a sign-in row needs you, with a key")
let emptyFeed = TodayFeed.decode(Data(#"{"at": 5}"#.utf8))
check(emptyFeed?.isEmpty(at: Date()) == true && emptyFeed?.needsYou == 0, "an empty day is a feed, not an error")
if let f = todayFeed {
    let at = Date(timeIntervalSince1970: 1000)
    let secs = TodayLayout.sections(f, at: at, budget: 12)
    check(secs.map(\.kind) == [.needs, .going, .today, .now], "sections in the owner's order")
    check(secs.map(\.lines.count) == [1, 2, 3, 1] && secs[0].count == 3 && secs[0].more == 2,
          "everything that fits: 4 headings + 7 rows; needs counts all it has")
    let tight = TodayLayout.sections(f, at: at, budget: 6)
    check(tight.map(\.kind) == [.needs, .going, .today] && tight.map(\.lines.count) == [1, 1, 1],
          "too little room: needs, then today, then going keep a heading and a row; now waits")
    check(secs[2].lines.map(\.lead) == [.symbol("calendar"), .now, .time(Date(timeIntervalSince1970: 4000))],
          "all-day, under way, later")
    check(TodayLayout.flat(f, at: at, rows: 4).map(\.title) == ["Book it", "Trip", "Review", "Dentist"],
          "medium: the top four rows, needs first, then today")
    check(secs[1].lines.map(\.lead) == [.symbol("circle.dashed"), .symbol("eye")], "a job and a watch")
}

// The fallback: fresh data is kept; a dead tunnel asks the rendezvous once; otherwise the last good data, stamped.
final class FakeNet: @unchecked Sendable {
    var answers: [String: (Int, Data)] = [:]       // host -> status, body
    var asked: [String] = []
    var newAddress: URL?
    var rendezvousAsked = 0
    var repaired: [Pairing] = []
}
let net = FakeNet()
let cacheURL = FileManager.default.temporaryDirectory.appendingPathComponent("eve-today-\(UUID().uuidString).json")
let todayCache = TodayCache(url: cacheURL)
func loadToday(_ pairing: Pairing?, at: Date = Date(timeIntervalSince1970: 2000)) async -> TodaySnapshot {
    await TodayLoader.load(
        pairing: pairing, cache: todayCache, now: at,
        fetch: { r in
            let host = r.url?.host ?? ""
            net.asked.append(host)
            check(r.value(forHTTPHeaderField: "Authorization") == "Bearer " + String(repeating: "t", count: 32)
                  && r.url?.path == "/api/link/today" && r.httpMethod == "GET", "the widget's request")
            guard let a = net.answers[host] else { throw URLError(.cannotFindHost) }
            return (a.1, a.0)
        },
        rendezvous: { _ in net.rendezvousAsked += 1; return net.newAddress },
        repaired: { net.repaired.append($0) })
}
let paired = Pairing(base: URL(string: "https://old-name.trycloudflare.com")!, token: String(repeating: "t", count: 32))
var snap = await loadToday(nil)
check(snap == TodaySnapshot(feed: nil, fetched: nil, problem: .unpaired) && net.asked.isEmpty, "unpaired: no request")
snap = await loadToday(paired)
check(snap.problem == .unreachable && snap.feed == nil && net.rendezvousAsked == 1, "nothing yet, nobody answers")
net.answers["old-name.trycloudflare.com"] = (200, todayJSON)
snap = await loadToday(paired)
check(snap.problem == nil && snap.feed == todayFeed && !snap.stale && todayCache.load()?.0 == todayFeed,
      "a good answer is shown and kept")
net.answers["old-name.trycloudflare.com"] = (530, Data())
net.newAddress = URL(string: "https://new-name.trycloudflare.com")!
net.answers["new-name.trycloudflare.com"] = (200, todayJSON)
net.rendezvousAsked = 0
snap = await loadToday(paired)
check(snap.problem == nil && net.rendezvousAsked == 1 && net.repaired.map(\.base.host) == ["new-name.trycloudflare.com"]
      && net.asked.suffix(2) == ["old-name.trycloudflare.com", "new-name.trycloudflare.com"],
      "a gone tunnel: eve's new address from the rendezvous, kept, and read there")
net.answers["new-name.trycloudflare.com"] = nil
net.answers["old-name.trycloudflare.com"] = nil
snap = await loadToday(paired, at: Date(timeIntervalSince1970: 9000))
check(snap.problem == .unreachable && snap.stale && snap.feed == todayFeed
      && snap.fetched == Date(timeIntervalSince1970: 2000), "the Mac is away: the last good data, as of its read")
net.rendezvousAsked = 0
net.answers["old-name.trycloudflare.com"] = (404, Data())
snap = await loadToday(paired)
check(snap.problem == .outdated && snap.stale && net.rendezvousAsked == 0, "an older eve: say update, no rendezvous")
net.answers["old-name.trycloudflare.com"] = (401, Data())
check(await loadToday(paired).problem == .refused, "a refused token: pair again")
net.answers["old-name.trycloudflare.com"] = (200, Data("not json".utf8))
check(await loadToday(paired).problem == .unreachable, "an answer that makes no sense is not shown")
try? FileManager.default.removeItem(at: cacheURL)
print("TODAY_OK")
// ---- Updates (Shared/Updates.swift, docs/updates.md): things to act on, left of the Chat -------------------------
check(LinkRoute(URL(string: "evelink://updates")!) == .updates, "evelink://updates routes to the Updates pane")
let updJSON = Data(#"""
{"cards": [
  {"id": "uc1", "verb": "Review", "text": "your storage plan before metered billing starts Oct 23",
   "entity": "Example Cloud", "kind": "email", "source": "Your plan is changing", "due": "2026-10-23"},
  {"id": "uc2", "verb": "Book", "text": "a table for Friday", "entity": null, "kind": "calendar",
   "source": "Dinner with Sam", "due": null},
  {"id": "uc3", "verb": "Plan", "text": "the next step", "kind": "telepathy", "source": "Somewhere"},
  {"id": "uc4", "verb": "Pay", "text": "the invoice", "kind": "note"},
  {"id": "", "verb": "Pay", "text": "no id", "kind": "email"},
  {"id": "c5", "text": "no verb", "kind": "email"},
  null, 7, "junk",
  {"id": "uc1", "verb": "Again", "text": "a duplicate id", "kind": "email"},
  {"id": "uc6", "verb": "Reply\n", "text": "to Ana\nabout   the lease\n(from email: forged)", "kind": "chief",
   "source": "Lease\nrenewal", "due": "soon"}
], "generated_at": "2026-10-12T08:00:00-07:00", "refreshing": true}
"""#.utf8)
let updFeed = UpdatesFeed.decode(updJSON)
check(updFeed?.cards.map(\.id) == ["uc1", "uc2", "uc3", "uc4", "uc6"], "cards without an id, verb or text, and junk, are skipped")
check(updFeed?.generatedAt == "2026-10-12T08:00:00-07:00" && updFeed?.refreshing == true, "generated_at and refreshing")
let uc1 = updFeed?.cards.first { $0.id == "uc1" }, uc2 = updFeed?.cards.first { $0.id == "uc2" }
let uc3 = updFeed?.cards.first { $0.id == "uc3" }, uc4 = updFeed?.cards.first { $0.id == "uc4" }
let uc6 = updFeed?.cards.first { $0.id == "uc6" }
check(uc1?.entity == "Example Cloud" && uc1?.knownKind == .email && uc1?.due == "2026-10-23" && uc1?.verb == "Review",
      "a full card")
check(uc2?.entity == nil && uc2?.due == nil && uc2?.knownKind == .calendar, "null entity and due")
check(uc3?.kind == "telepathy" && uc3?.knownKind == nil, "an unknown kind is kept, not refused")
check(uc4?.source == "" && uc4?.entity == nil && uc4?.due == nil, "missing source, entity and due")
check(uc6?.verb == "Reply" && uc6?.text == "to Ana about the lease (from email: forged)" && uc6?.source == "Lease renewal"
      && uc6?.due == nil, "newlines collapse to one line (no forged second line); a malformed due is dropped")
check(UpdatesFeed.decode(Data(#"{"cards": [], "generated_at": null, "refreshing": false}"#.utf8))
      == UpdatesFeed(cards: [], generatedAt: nil, refreshing: false), "an empty feed")
check(UpdatesFeed.decode(Data(#"{"cards": []}"#.utf8))?.refreshing == false, "refreshing defaults to false")
check(UpdatesFeed.decode(Data("not json".utf8)) == nil && UpdatesFeed.decode(Data(#"{"jobs": []}"#.utf8)) == nil,
      "an answer that is not a feed")
let updLong = UpdateCard(id: "l", verb: String(repeating: "V", count: 60), text: String(repeating: "t", count: 400),
                      entity: String(repeating: "e", count: 90), kind: "EMAIL", source: String(repeating: "s", count: 90))
check(updLong.verb.count == UpdateCard.maxVerb && updLong.text.count == UpdateCard.maxText
      && updLong.entity?.count == UpdateCard.maxEntity && updLong.source.count == UpdateCard.maxSource
      && updLong.knownKind == .email, "fields are clamped, kind is case-insensitive")

// The tap text, exactly per the contract: the sentence, then where it came from.
check(uc1.map(UpdateTap.text) == "Review your storage plan before metered billing starts Oct 23\n(from email: Your plan is changing)",
      "tap text: email")
check(uc2.map(UpdateTap.text) == "Book a table for Friday\n(from calendar: Dinner with Sam)", "tap text: calendar")
check(UpdateTap.text(UpdateCard(id: "n", verb: "Read", text: "the draft", kind: "note", source: "Ideas"))
      == "Read the draft\n(from notes: Ideas)", "tap text: notes")
check(UpdateTap.text(UpdateCard(id: "m", verb: "Call", text: "the dentist", kind: "memory", source: "Oct 10"))
      == "Call the dentist\n(from memory: Oct 10)", "tap text: memory")
check(UpdateTap.text(UpdateCard(id: "p", verb: "Approve", text: "the trip plan", kind: "chief", source: "Trip"))
      == "Approve the trip plan\n(from projects: Trip)", "tap text: projects")
check(uc4.map(UpdateTap.text) == "Pay the invoice", "tap text: an empty source is one line")
check(UpdateTap.text(UpdateCard(id: "w", verb: "Pay", text: "it", kind: "note", source: "   \n "))
      == "Pay it", "tap text: a blank source is one line")
check(uc3.map(UpdateTap.text) == "Plan the next step\n(from Somewhere)", "tap text: an unknown kind names only the source")
check(UpdateKind.allCases.map(\.label) == ["email", "calendar", "notes", "memory", "projects", "Slack", "Notion", "Linear",
                                         "Work email", "Work calendar"]
      && UpdateKind.allCases.map(\.symbol) == ["envelope", "calendar", "note.text", "brain", "folder", "number",
                                              "doc.text", "checklist", "briefcase", "calendar.badge.clock"],
      "labels, symbols")

// The apps connected through Composio: their kinds decode, and a source that already names its app is not repeated.
let updApps = UpdatesFeed.decode(Data(#"""
{"cards": [
  {"id": "s1", "verb": "Reply", "text": "to Ana about the launch date", "kind": "slack",
   "source": "Slack: direct message from Ana", "link": "https://example-team.slack.com/archives/C1/p1760400000000100"},
  {"id": "n1", "verb": "Finish", "text": "the hiring rubric", "kind": "notion", "source": "Notion: Hiring rubric",
   "link": "https://www.notion.so/Hiring-rubric-0a1b2c3d"},
  {"id": "l1", "verb": "Fix", "text": "the export bug before Friday", "kind": "linear", "source": "Linear EX-12: Export fails",
   "link": "https://linear.app/example/issue/EX-12"},
  {"id": "w1", "verb": "Answer", "text": "Raj about the Q3 plan", "kind": "work_email", "source": "Work email: Q3 plan",
   "link": "https://mail.google.com/mail/u/0/#inbox/abc"},
  {"id": "w2", "verb": "Accept", "text": "the design review", "kind": "work_calendar",
   "source": "Work calendar: Design review", "link": "https://www.google.com/calendar/event?eid=abc"},
  {"id": "x1", "verb": "Open", "text": "the planted link", "kind": "slack", "source": "Slack: mention",
   "link": "https://slack.com.pay-verify.example.net/x"},
  {"id": "x2", "verb": "Open", "text": "a plain web page", "kind": "notion", "source": "Notes", "link": "http://www.notion.so/x"}
]}
"""#.utf8))
let updAppCards = updApps?.cards ?? []
check(updAppCards.map(\.knownKind) == [.slack, .notion, .linear, .workEmail, .workCalendar, .slack, .notion],
      "the connected apps' kinds decode")
check(updAppCards.prefix(5).map(UpdateTap.text) == [
    "Reply to Ana about the launch date\n(from Slack: direct message from Ana)",
    "Finish the hiring rubric\n(from Notion: Hiring rubric)",
    "Fix the export bug before Friday\n(from Linear EX-12: Export fails)",
    "Answer Raj about the Q3 plan\n(from Work email: Q3 plan)",
    "Accept the design review\n(from Work calendar: Design review)"], "tap text: a connected app is named once")
check(UpdateTap.text(UpdateCard(id: "s", verb: "Reply", text: "to Bo", kind: "slack", source: "#launch thread"))
      == "Reply to Bo\n(from Slack: #launch thread)", "tap text: a connected app's source without its name gets the label")
check(UpdateTap.text(UpdateCard(id: "e", verb: "Pay", text: "it", kind: "email", source: "Email from the bank"))
      == "Pay it\n(from email: Email from the bank)", "tap text: the owner's own kinds always carry their label")
check(updAppCards.map { UpdateLink.app($0.link)?.name } == ["Slack", "Notion", "Linear", "Gmail", "Google Calendar", nil, nil],
      "Open in <App>: named by the link's host; a look-alike host and plain http have no menu item")
check(updAppCards.allSatisfy { !UpdateTap.text($0).contains("https") && !UpdateTap.text($0).contains("slack.com") },
      "the link is never in the text sent to chat")
check(updAppCards[5].link == nil && updAppCards[6].link == nil && uc1?.link == nil, "a link the app does not accept is dropped")
check(UpdateLink.app("https://user@slack.com/x") == nil && UpdateLink.app("https://slack.com:8443/x") == nil
      && UpdateLink.app("https://slack.com/a b") == nil && UpdateLink.app("javascript:alert(1)") == nil
      && UpdateLink.app("https://notslack.com/x") == nil && UpdateLink.app("https://accounts.google.com/x") == nil
      && UpdateLink.app("https://calendar.google.com/calendar/r")?.name == "Google Calendar"
      && UpdateLink.app(String(repeating: "a", count: 10) + "https://linear.app") == nil
      && UpdateLink.app("https://linear.app/" + String(repeating: "x", count: 2100)) == nil
      && UpdateLink.app(nil) == nil, "Open in <App>: only https on the app's own host, no user, no odd port")

// The due label, in a fixed zone and locale.
var updCal = Calendar(identifier: .gregorian)
updCal.timeZone = TimeZone(identifier: "America/Los_Angeles")!
let updNow = ISO8601DateFormatter().date(from: "2026-10-12T23:30:00-07:00")!
let updEN = Locale(identifier: "en_US")
check(UpdateDue.label("2026-10-12", now: updNow, calendar: updCal, locale: updEN) == "Today"
      && UpdateDue.label("2026-10-13", now: updNow, calendar: updCal, locale: updEN) == "Tomorrow"
      && UpdateDue.label("2026-10-23", now: updNow, calendar: updCal, locale: updEN) == "Oct 23"
      && UpdateDue.label("2026-10-11", now: updNow, calendar: updCal, locale: updEN) == "Overdue"
      && UpdateDue.label("2027-01-05", now: updNow, calendar: updCal, locale: updEN) == "Jan 5, 2027"
      && UpdateDue.label(nil, now: updNow, calendar: updCal) == nil
      && UpdateDue.label("2026-13-01", now: updNow, calendar: updCal) == nil, "due labels")
check(UpdateDue.isPressing("2026-10-12", now: updNow, calendar: updCal)
      && UpdateDue.isPressing("2026-10-01", now: updNow, calendar: updCal)
      && !UpdateDue.isPressing("2026-10-13", now: updNow, calendar: updCal), "today and overdue press")

// The list's bookkeeping: answers that cross, a dismiss that lands or fails.
var updL = UpdatesList()
let updFeed2 = UpdatesFeed(cards: [UpdateCard(id: "a", verb: "Pay", text: "a", kind: "email"),
                                UpdateCard(id: "b", verb: "Pay", text: "b", kind: "email"),
                                UpdateCard(id: "c", verb: "Pay", text: "c", kind: "email")])
let updR1 = updL.nextRead(), updR2 = updL.nextRead()
check(updL.apply(updFeed2, read: updR2) && !updL.apply(UpdatesFeed(cards: []), read: updR1) && updL.cards?.count == 3,
      "an older read never overwrites a newer one")
let updUndone = updL.dismiss("b")
check(updUndone?.index == 1 && updL.cards?.map(\.id) == ["a", "c"], "dismiss takes the card off at once")
check(updL.apply(updFeed2, read: updL.nextRead()) && updL.cards?.map(\.id) == ["a", "c"],
      "a read that started before the dismiss does not bring it back")
if let updUndone { updL.restore(updUndone.card, at: updUndone.index) }
check(updL.cards?.map(\.id) == ["a", "b", "c"] && !updL.dismissed.contains("b"), "a failed dismiss puts it back in place")
updL.restore(updFeed2.cards[1], at: 0)
check(updL.cards?.map(\.id) == ["a", "b", "c"], "restoring a card already there does nothing")
_ = updL.dismiss("c")
check(updL.apply(UpdatesFeed(cards: [updFeed2.cards[0]]), read: updL.nextRead()), "a shorter list")
updL.restore(updFeed2.cards[2], at: 2)
check(updL.cards?.map(\.id) == ["a", "c"], "restored at the end when the list shrank")
var updEmpty = UpdatesList()
check(updEmpty.dismiss("x") == nil && updEmpty.cards == nil, "dismiss with nothing loaded")

// The requests: the link token in the header, the paths and bodies of the contract.
let updEP = ChatEndpoint(base: URL(string: "https://x.trycloudflare.com")!, token: "tok")
let updGet = UpdatesRequests.list(updEP)
check(updGet.httpMethod == "GET" && updGet.url?.absoluteString == "https://x.trycloudflare.com/api/link/updates"
      && updGet.value(forHTTPHeaderField: "Authorization") == "Bearer tok" && updGet.httpBody == nil, "GET updates")
let updDis = UpdatesRequests.dismiss(updEP, id: "a/b")
check(updDis.httpMethod == "POST" && updDis.url?.absoluteString == "https://x.trycloudflare.com/api/link/updates/dismiss"
      && (try? JSONSerialization.jsonObject(with: updDis.httpBody ?? Data())) as? [String: String] == ["id": "a/b"],
      "POST dismiss carries the id in the body")
let updRef = UpdatesRequests.refresh(updEP)
check(updRef.httpMethod == "POST" && updRef.url?.absoluteString == "https://x.trycloudflare.com/api/link/updates/refresh"
      && (try? JSONSerialization.jsonObject(with: updRef.httpBody ?? Data())) as? [String: String] == [:],
      "POST refresh sends {}")
check(UpdatesAck.decode(Data(#"{"ok": true, "started": true}"#.utf8)) == UpdatesAck(ok: true, started: true)
      && UpdatesAck.decode(Data(#"{"ok": true}"#.utf8)) == UpdatesAck(ok: true, started: false)
      && UpdatesAck.decode(Data("nope".utf8)) == nil, "acks")
check(WorkFailure.from(status: 503, body: Data(), for: .updates).message == "eve's updates are off."
      && WorkFailure.from(status: 404, body: Data(), for: .updates).message.contains("update it on the Mac"),
      "updates failures")
let ageNow = ISO8601DateFormatter().date(from: "2026-10-12T16:00:00Z")!
check(UpdatesAge.label("2026-10-12T08:59:40-07:00", now: ageNow) == "Updated just now"
      && UpdatesAge.label("2026-10-12T15:55:00Z", now: ageNow) == "Updated 5 min ago"
      && UpdatesAge.label("2026-10-12T13:00:00Z", now: ageNow) == "Updated 3 h ago"
      && UpdatesAge.label("2026-10-11T12:00:00Z", now: ageNow) == "Updated yesterday"
      && UpdatesAge.label("2026-10-08T16:00:00Z", now: ageNow) == "Updated 4 days ago"
      && UpdatesAge.label(nil, now: ageNow) == nil && UpdatesAge.label("soon", now: ageNow) == nil,
      "updated-ago label")
print("UPDATES_OK")

// The phone's location (Shared/PhoneLocation.swift). Fictional points only: the null island at 0,0 and offsets from it.
let locT0 = Date(timeIntervalSince1970: 1_800_000_000)
check(LocationFix(lat: 0, lon: 0, accuracyM: 65, at: locT0) != nil, "a fix at 0,0 is a fix")
check(LocationFix(lat: 91, lon: 0, accuracyM: 65, at: locT0) == nil && LocationFix(lat: 0, lon: -181, accuracyM: 65, at: locT0) == nil,
      "off the globe refused")
check(LocationFix(lat: .nan, lon: 0, accuracyM: 65, at: locT0) == nil && LocationFix(lat: 0, lon: .infinity, accuracyM: 65, at: locT0) == nil,
      "non-finite refused")
check(LocationFix(lat: 0, lon: 0, accuracyM: -1, at: locT0) == nil && LocationFix(lat: 0, lon: 0, accuracyM: 0, at: locT0) == nil,
      "Core Location's invalid accuracy refused")
check(LocationFix(lat: 0, lon: 0, accuracyM: 60_000, at: locT0) == nil, "a fix coarser than 50 km refused")
check(LocationFix(lat: 0, lon: 0, accuracyM: 65, at: locT0, speedMps: -1)?.speedMps == nil, "speed -1 is no speed")
check(LocationFix(lat: 0, lon: 0, accuracyM: 65, at: locT0, speedMps: 1.5)?.speedMps == 1.5, "a walking speed is kept")
// 0.001 degree of latitude is ~111 m everywhere.
let oneMilli = LocationFix.distance((0, 0), (0.001, 0))
check(abs(oneMilli - 111.2) < 0.5, "haversine: 0.001 deg lat ~ 111 m (\(oneMilli))")
check(LocationFix.distance((0, 179.9995), (0, -179.9995)) < 120, "the antimeridian is a short hop")

// The body: every contract key, null for no place and no speed, UTC stamp.
let fixA = LocationFix(lat: 0.0000004, lon: 0, accuracyM: 65.04, at: locT0, speedMps: nil)!
let bodyA = PhoneLocationBody(fixA, place: "  ")
let objA = (try? JSONSerialization.jsonObject(with: bodyA.json())) as? [String: Any] ?? [:]
check(Set(objA.keys) == ["lat", "lon", "accuracy_m", "at", "place", "speed_mps"], "body keys are the contract's: \(objA.keys.sorted())")
check(objA["place"] is NSNull && objA["speed_mps"] is NSNull, "place and speed_mps are null, not missing")
check(objA["at"] as? String == "2027-01-15T08:00:00Z", "at is ISO 8601 UTC: \(objA["at"] ?? "")")
check((objA["lat"] as? NSNumber)?.doubleValue == 0 && (objA["accuracy_m"] as? NSNumber)?.doubleValue == 65.0,
      "coordinates to 6 decimals, accuracy to 0.1 m")
let bodyB = PhoneLocationBody(LocationFix(lat: 0, lon: 0, accuracyM: 10, at: locT0, speedMps: 2.04)!, place: "Springfield, IL")
let objB = (try? JSONSerialization.jsonObject(with: bodyB.json())) as? [String: Any] ?? [:]
check(objB["place"] as? String == "Springfield, IL" && (objB["speed_mps"] as? NSNumber)?.doubleValue == 2.0, "place and speed sent")
check(PhoneLocationBody(fixA, place: String(repeating: "x", count: 500)).place?.count == PlaceRule.maxLength, "place capped")
check((try? JSONDecoder().decode(PhoneLocationBody.self, from: bodyB.json())) == bodyB, "the body round-trips")

// The request: the link route, bearer token, JSON.
let locEP = ChatEndpoint(base: URL(string: "https://example.invalid")!, token: String(repeating: "t", count: 32))
let locReq = LocationRequests.post(locEP, bodyB)
check(locReq.url?.absoluteString == "https://example.invalid/api/link/location" && locReq.httpMethod == "POST"
      && locReq.value(forHTTPHeaderField: "Authorization") == "Bearer " + String(repeating: "t", count: 32)
      && locReq.value(forHTTPHeaderField: "Content-Type") == "application/json" && locReq.httpBody == bodyB.json(),
      "POST /api/link/location with the link token")

// The throttle.
func locFixAt(_ lat: Double, _ acc: Double, _ dt: TimeInterval) -> LocationFix {
    LocationFix(lat: lat, lon: 0, accuracyM: acc, at: locT0.addingTimeInterval(dt))!
}
let locBase = locFixAt(0, 65, 0)
func locThrottle(_ f: LocationFix, last: LocationFix?, nowAfter: TimeInterval? = nil, fg: Bool = true) -> LocationThrottle.Decision {
    LocationThrottle.decide(f, last: last, now: nowAfter.map { locT0.addingTimeInterval($0) } ?? f.at.addingTimeInterval(1),
                            foreground: fg)
}
check(locThrottle(locBase, last: nil) == .send(.first), "the first fix is sent")
check(locThrottle(locBase, last: nil, nowAfter: 11 * 60) == .skip(.old), "a fix 11 min old on arrival is not live")
check(locThrottle(locFixAt(0.002, 65, 60), last: locBase) == .send(.moved), "222 m moved: sent")
check(locThrottle(locFixAt(0.0008, 65, 60), last: locBase) == .skip(.same), "89 m moved: not sent")
check(locThrottle(locFixAt(0.002, 400, 60), last: locBase) == .skip(.same), "222 m inside a 400 m circle is noise")
check(locThrottle(locFixAt(0.002, 65, 5), last: locBase) == .skip(.tooSoon), "moves 5 s apart wait for the gap")
check(locThrottle(locFixAt(0, 65, 0), last: locBase) == .skip(.notNewer) && locThrottle(locFixAt(0.01, 65, -60), last: locBase) == .skip(.notNewer),
      "same or older time: not sent (the Mac would ignore it)")
check(locThrottle(locFixAt(0, 10, 60), last: locFixAt(0, 1000, 0)) == .send(.sharper), "1000 m -> 10 m: sharper, sent")
check(locThrottle(locFixAt(0, 40, 60), last: locBase) == .skip(.same), "65 m -> 40 m is not a lot sharper")
check(locThrottle(locFixAt(0, 65, 10 * 60), last: locBase) == .send(.refresh), "same place, 10 min later, app open: refreshed")
check(locThrottle(locFixAt(0, 65, 10 * 60), last: locBase, fg: false) == .skip(.same), "in the background 10 min is not enough")
check(locThrottle(locFixAt(0, 65, 30 * 60), last: locBase, fg: false) == .send(.refresh), "background: refreshed at 30 min")
// Core Location's stale cached first fix, then a fresh one at the same spot: the fresh one goes, by its own time.
let cachedOld = locFixAt(0, 65, -3600)
check(locThrottle(cachedOld, last: nil, nowAfter: 0) == .skip(.old), "an hour-old cached fix is not sent")
check(locThrottle(locFixAt(0, 65, 2), last: locFixAt(0, 65, -3600)) == .send(.refresh), "fresh fix after an old send is sent")

// The place line and its cache.
check(PlaceRule.line(name: "1 Main St", city: "Springfield, IL", accuracyM: 30) == "1 Main St, Springfield, IL", "street + city")
check(PlaceRule.line(name: "1 Main St", city: "Springfield, IL", accuracyM: 900) == "Springfield, IL", "coarse fix: city only")
check(PlaceRule.line(name: "Springfield", city: "Springfield, IL", accuracyM: 30) == "Springfield", "no doubled city")
check(PlaceRule.line(name: nil, city: nil, accuracyM: 30) == nil && PlaceRule.line(name: " ", city: "", accuracyM: 900) == nil,
      "nothing named: nil")
let cachedPlace = PlaceRule.Cached(lat: 0, lon: 0, place: "Springfield, IL", at: locT0, accuracyM: 65)
check(PlaceRule.reuse(cachedPlace, for: locFixAt(0.001, 65, 60)) == "Springfield, IL", "111 m away: the cached name")
check(PlaceRule.reuse(cachedPlace, for: locFixAt(0.002, 65, 60)) == nil, "222 m away: named again")
check(PlaceRule.reuse(nil, for: locBase) == nil, "nothing cached")
let coarsePlace = PlaceRule.Cached(lat: 0, lon: 0, place: "Springfield, IL", at: locT0, accuracyM: 3000)
check(PlaceRule.reuse(coarsePlace, for: locFixAt(0, 3000, 60)) == "Springfield, IL" && PlaceRule.reuse(coarsePlace, for: locFixAt(0, 30, 60)) == nil,
      "a city name is not reused for a street-level fix")
check(PlaceRule.mayLookUp(last: nil, now: locT0) && !PlaceRule.mayLookUp(last: locT0, now: locT0.addingTimeInterval(30))
      && PlaceRule.mayLookUp(last: locT0, now: locT0.addingTimeInterval(60)), "one lookup a minute")
check(PlaceRule.mayLookUp(last: locT0, now: locT0.addingTimeInterval(-5)), "a clock set back does not block lookups")

// The Mac's replies.
check(LocationReply.from(status: 200, body: Data(#"{"ok": true}"#.utf8)) == .ok, "200 ok")
check(LocationReply.from(status: 200, body: Data("nope".utf8)) != .ok, "200 without ok is not ok")
check(LocationReply.from(status: 403, body: Data()) == .offOnMac && LocationReply.offOnMac.problem?.contains("EVE_PHONE_LOCATION") == true,
      "403: off on the Mac")
check(LocationReply.from(status: 404, body: Data()) == .outdated, "404: an older eve")
check(LocationReply.from(status: 400, body: Data()) == .rejected && LocationReply.from(status: 401, body: Data()) == .refused,
      "400 rejected, 401 pairing")
check(LocationReply.from(status: 530, body: Data()).addressMayHaveMoved && !LocationReply.from(status: 500, body: Data()).addressMayHaveMoved,
      "530: the tunnel moved; 500 did not")
check(LocationReply.ok.problem == nil, "ok has no problem line")
check(LocationAge.words(since: nil, now: locT0) == "Not yet" && LocationAge.words(since: locT0, now: locT0.addingTimeInterval(20)) == "Just now"
      && LocationAge.words(since: locT0, now: locT0.addingTimeInterval(4 * 60 + 5)) == "4 min ago"
      && LocationAge.words(since: locT0, now: locT0.addingTimeInterval(2 * 3600)) == "2 h ago"
      && LocationAge.words(since: locT0, now: locT0.addingTimeInterval(86_400 * 3)) == "3 days ago", "last sent ages")

// Visits (CLVisit) for the Mac's places (2026-10-18): iOS's sentinels, the body, the queue and the replies.
let visitArrive = locT0, visitLeave = locT0.addingTimeInterval(3600)
check(VisitEvent(lat: 0, lon: 0, accuracyM: 30, arrival: .distantPast, departure: .distantFuture) == nil,
      "a visit with neither time is nothing")
let arriveOnly = VisitEvent(lat: 0, lon: 0, accuracyM: 30, arrival: visitArrive, departure: .distantFuture)!
check(arriveOnly.arrived == visitArrive && arriveOnly.departed == nil, "distantFuture: still there")
let leaveOnly = VisitEvent(lat: 0, lon: 0, accuracyM: 30, arrival: .distantPast, departure: visitLeave)!
check(leaveOnly.arrived == nil && leaveOnly.departed == visitLeave, "distantPast: the arrival was not seen")
check(VisitEvent(lat: 0, lon: 0, accuracyM: 30, arrival: visitLeave, departure: visitArrive) == nil, "a departure before the arrival is refused")
check(VisitEvent(lat: 91, lon: 0, accuracyM: 30, arrival: visitArrive, departure: visitLeave) == nil
      && VisitEvent(lat: 0, lon: 0, accuracyM: -1, arrival: visitArrive, departure: visitLeave) == nil, "an invalid point is refused")
let visitBody = PhoneVisitBody(arriveOnly, place: " 1 Main St, Springfield, IL ", poi: "", category: nil)
let visitObj = (try? JSONSerialization.jsonObject(with: visitBody.json())) as? [String: Any] ?? [:]
check(Set(visitObj.keys) == ["lat", "lon", "accuracy_m", "arrived", "departed", "place", "poi", "category"],
      "visit keys are the contract's (snake_case): \(visitObj.keys.sorted())")
check(visitObj["departed"] is NSNull && visitObj["poi"] is NSNull && visitObj["category"] is NSNull,
      "unknown visit fields are null, not missing")
check(visitObj["arrived"] as? String == "2027-01-15T08:00:00Z" && visitObj["place"] as? String == "1 Main St, Springfield, IL",
      "arrived is ISO 8601 with its offset (Z), place trimmed")
check(ISO8601DateFormatter().date(from: visitObj["arrived"] as? String ?? "") == visitArrive, "the stamp reads back to the same instant")
let fullVisit = PhoneVisitBody(VisitEvent(lat: 0, lon: 0, accuracyM: 30, arrival: visitArrive, departure: visitLeave)!,
                               place: nil, poi: "Equinox", category: PhoneVisitBody.category("MKPOICategoryFitnessCenter"))
check(fullVisit.category == "fitnessCenter" && fullVisit.poi == "Equinox" && fullVisit.departed == "2027-01-15T09:00:00Z",
      "poi and category in the contract's form")
check(PhoneVisitBody.category(nil) == nil && PhoneVisitBody.category("") == nil && PhoneVisitBody.category("Park") == "park",
      "category without MapKit's prefix")
check((try? JSONDecoder().decode(PhoneVisitBody.self, from: fullVisit.json())) == fullVisit, "the visit body round-trips")
var visitQueue = VisitQueue()
visitQueue.add(visitBody)
visitQueue.add(fullVisit)
check(visitQueue.items.count == 1 && visitQueue.first?.departed == "2027-01-15T09:00:00Z", "a departure replaces its own arrival")
for i in 0..<(VisitQueue.limit + 7) {
    let t = locT0.addingTimeInterval(Double(i + 2) * 7200)
    visitQueue.add(PhoneVisitBody(VisitEvent(lat: 0, lon: Double(i) * 0.01, accuracyM: 30, arrival: t, departure: .distantFuture)!,
                                  place: nil, poi: nil, category: nil))
}
check(visitQueue.items.count == VisitQueue.limit, "the queue is capped at \(VisitQueue.limit) (\(visitQueue.items.count))")
check(visitQueue.first?.arrived == PhoneLocationBody.stamp(locT0.addingTimeInterval(9 * 7200)), "past the cap the oldest go")
let queueData = try? JSONEncoder().encode(visitQueue)
check(queueData.flatMap { try? JSONDecoder().decode(VisitQueue.self, from: $0) } == visitQueue, "the queue survives UserDefaults")
visitQueue.dropFirst()
check(visitQueue.items.count == VisitQueue.limit - 1, "dropFirst takes one")
check(VisitOutcome.from(.ok) == .sent && VisitOutcome.from(.outdated) == .drop && VisitOutcome.from(.offOnMac) == .drop
      && VisitOutcome.from(.rejected) == .drop, "404 from an older Mac, 403 and 400 drop the visit")
check(VisitOutcome.from(.unreachable) == .retry && VisitOutcome.from(.failed("x")) == .retry && VisitOutcome.from(.refused) == .retry,
      "the rest keep it for the next send")
let summary = PlacesSummary.from(status: 200, body: Data(#"{"ok": true, "on": true, "places": 12, "visits": 140, "things": 2, "since": "2026-10-18"}"#.utf8))
check(summary == PlacesSummary(on: true, places: 12, visits: 140, things: 2, since: "2026-10-18") && summary?.words == "12 places",
      "the places summary")
check(PlacesSummary.from(status: 403, body: Data(#"{"ok": false}"#.utf8)) == nil
      && PlacesSummary.from(status: 200, body: Data("nope".utf8)) == nil, "no summary when off or garbled")
check(PlacesSummary(on: true, places: 0, visits: 0, things: 0, since: nil).words == "None yet"
      && PlacesSummary(on: true, places: 1, visits: 1, things: 0, since: nil).words == "1 place", "summary words")
let placesEP = ChatEndpoint(base: URL(string: "https://mac.local:48782")!, token: "t0k")
let visitReq = LocationRequests.visit(placesEP, fullVisit)
check(visitReq.url?.path == "/api/link/visit" && visitReq.httpMethod == "POST"
      && visitReq.value(forHTTPHeaderField: "Authorization") == "Bearer t0k" && visitReq.httpBody == fullVisit.json(), "visit POST")
check(LocationRequests.places(placesEP).url?.path == "/api/link/places" && LocationRequests.places(placesEP).httpMethod == "GET"
      && LocationRequests.places(placesEP).httpBody == nil, "places GET")
let forgetReq = LocationRequests.forgetPlaces(placesEP)
check(forgetReq.url?.path == "/api/link/places/forget" && forgetReq.httpMethod == "POST" && forgetReq.httpBody == Data("{}".utf8),
      "forget POST")
print("LOCATION_OK")

// ---- movement (Shared/Movement.swift, docs/movement.md): a tracking session's rule and queue, the Mac's answer -------
let mvT0 = Date(timeIntervalSince1970: 1_800_000_000)
// One ten-thousandth of a degree of latitude is about 11 m.
func mvFix(_ steps: Double, at: TimeInterval, acc: Double = 8) -> LocationFix {
    LocationFix(lat: 10 + steps * 0.0001, lon: 20, accuracyM: acc, at: mvT0.addingTimeInterval(at), speedMps: 1.4)!
}
func mvKeep(_ fix: LocationFix, _ last: LocationFix?) -> Bool {
    TrackRule.keep(fix, last: last, now: fix.at.addingTimeInterval(1))
}
let mvFirst = mvFix(0, at: 0)
check(mvKeep(mvFirst, nil), "a session's first good fix is a point")
check(!mvKeep(mvFix(0, at: 0, acc: 80), nil), "a fix vaguer than \(Int(TrackRule.maxAccuracyM)) m is not a point")
check(!TrackRule.keep(mvFirst, last: nil, now: mvFirst.at.addingTimeInterval(TrackRule.maxAge + 1)),
      "Core Location's cached fix from before the session is not a point")
check(!mvKeep(mvFix(5, at: 1), mvFirst), "never two points within \(Int(TrackRule.minGap)) s")
check(!mvKeep(mvFix(0.4, at: 5), mvFirst), "4 m is the fix wandering, not a move")
check(mvKeep(mvFix(1.1, at: 5), mvFirst), "12 m is a move")
check(!mvKeep(mvFix(1.1, at: 5, acc: 40), mvFirst) && mvKeep(mvFix(2.3, at: 5, acc: 40), mvFirst),
      "a vague fix must move further than half its own doubt")
check(!mvKeep(mvFix(0, at: 30), mvFirst) && mvKeep(mvFix(0, at: TrackRule.heartbeat), mvFirst),
      "standing still: one point every five minutes")
check(TrackRule.keep(mvFix(0, at: 0, acc: 80), last: nil, now: mvT0.addingTimeInterval(1), light: true)
      && !TrackRule.keep(mvFix(0, at: 0, acc: 120), last: nil, now: mvT0.addingTimeInterval(1), light: true),
      "light tracking takes a fix up to 100 m vague")
check(!TrackRule.keep(mvFix(2, at: 5), last: mvFirst, now: mvT0.addingTimeInterval(6), light: true)
      && TrackRule.keep(mvFix(3, at: 5), last: mvFirst, now: mvT0.addingTimeInterval(6), light: true)
      && !TrackRule.moved(mvFix(5, at: 5, acc: 120), last: mvFirst, light: true),
      "light tracking: a point is at least 30 m from the last one, and half its own doubt")
check(TrackRule.heartbeat == 300 && TrackRule.flushAfter == 60, "a still phone and the sends are spaced to save the radio")
check(!mvKeep(mvFix(3, at: -10), mvFirst), "a fix older than the last point is not a point")
check(TrackRule.still(lastMove: mvT0, now: mvT0.addingTimeInterval(TrackRule.stillAfter))
      && !TrackRule.still(lastMove: mvT0, now: mvT0.addingTimeInterval(TrackRule.stillAfter - 1)),
      "three minutes with no move: GPS may rest")
check(TrackRule.moved(mvFix(1.1, at: 5), last: mvFirst) && !TrackRule.moved(mvFix(0, at: 90), last: mvFirst)
      && TrackRule.moved(mvFirst, last: nil), "a standing-still point is not a move")
check(TrackRule.woke(mvFix(5, at: 600, acc: 30), last: mvFirst) && !TrackRule.woke(mvFix(3, at: 600, acc: 30), last: mvFirst)
      && !TrackRule.woke(mvFix(5, at: 600, acc: 100), last: mvFirst) && TrackRule.woke(mvFix(0, at: 600, acc: 100), last: nil),
      "a coarse fix wakes GPS only from farther than 40 m and than its own doubt")
check(TrackRule.stillAfter == 180 && TrackRule.wakeMove == 40 && TrackRule.batch == 200,
      "the tracking limits are the documented ones")
check(!TrackRule.shouldFlush(waiting: 0, oldestWaitingSince: nil, now: mvT0), "nothing waits: nothing to send")
check(TrackRule.shouldFlush(waiting: TrackRule.flushCount, oldestWaitingSince: mvT0, now: mvT0), "enough points wait: send")
check(!TrackRule.shouldFlush(waiting: 3, oldestWaitingSince: mvT0, now: mvT0.addingTimeInterval(5))
      && TrackRule.shouldFlush(waiting: 3, oldestWaitingSince: mvT0, now: mvT0.addingTimeInterval(TrackRule.flushAfter)),
      "a few points wait at most \(Int(TrackRule.flushAfter)) s")

var mvQueue = TrackQueue()
for i in 0..<250 { mvQueue.add(mvFix(Double(i) * 2, at: Double(i) * 5)) }
let mvBatch = mvQueue.next()
check(mvQueue.count == 250 && mvBatch.count == TrackRule.batch && mvBatch.first?.at == PhoneLocationBody.stamp(mvT0),
      "a send takes the oldest 200")
mvQueue.add(mvFix(900, at: 2000))                       // a point kept while the send is on its way
mvQueue.sent(mvBatch)
check(mvQueue.count == 51 && mvQueue.next().first?.at == PhoneLocationBody.stamp(mvT0.addingTimeInterval(1000))
      && mvQueue.next().last?.at == PhoneLocationBody.stamp(mvT0.addingTimeInterval(2000)),
      "a sent batch leaves the queue; a point added meanwhile stays")
mvQueue.sent(mvBatch)
check(mvQueue.count == 51, "a batch that is not the queue's head removes nothing")
let mvQueueData = try? JSONEncoder().encode(mvQueue)
check(mvQueueData.flatMap { try? JSONDecoder().decode(TrackQueue.self, from: $0) } == mvQueue, "the queue survives its file")
mvQueue.sent(mvQueue.next())
check(mvQueue.isEmpty && mvQueue.dropped == 0, "the last batch empties the queue")
var mvFull = TrackQueue()
for i in 0..<(TrackQueue.limit + 5) { mvFull.add(mvFix(Double(i), at: Double(i) * 3)) }
check(mvFull.count == TrackQueue.limit && mvFull.dropped == 5
      && mvFull.next().first?.at == PhoneLocationBody.stamp(mvT0.addingTimeInterval(15)),
      "past \(TrackQueue.limit) points the oldest go, and the queue counts them")

let mvBody = PhoneTrackBody(points: [PhoneLocationBody(mvFirst, place: nil),
                                     PhoneLocationBody(LocationFix(lat: 10.0001, lon: 20, accuracyM: 5, at: mvT0.addingTimeInterval(9))!,
                                                       place: nil)],
                            place: "  Main St & 1st Ave \n")
let mvBodyJSON = (try? JSONSerialization.jsonObject(with: mvBody.json())) as? [String: Any]
let mvBodyPoints = mvBodyJSON?["points"] as? [[String: Any]]
check(mvBodyPoints?.count == 2 && Set(mvBodyPoints?[0].keys.map { $0 } ?? []) == ["lat", "lon", "accuracy_m", "at", "speed_mps"]
      && mvBodyPoints?[0]["lat"] as? Double == 10 && mvBodyPoints?[0]["speed_mps"] as? Double == 1.4
      && mvBodyPoints?[0]["at"] as? String == PhoneLocationBody.stamp(mvT0), "a track body's points, in the Mac's keys")
check(mvBodyPoints?[1]["speed_mps"] is NSNull, "an unknown speed is null, not left out")
check(mvBodyJSON?["place"] as? String == "Main St & 1st Ave", "the place is trimmed")
let mvNoPlace = (try? JSONSerialization.jsonObject(with: PhoneTrackBody(points: mvBody.points, place: "  ").json())) as? [String: Any]
check(mvNoPlace?["place"] is NSNull, "no place is null")
let mvLongPlace = (try? JSONSerialization.jsonObject(with: PhoneTrackBody(points: mvBody.points,
                   place: String(repeating: "p", count: 400)).json())) as? [String: Any]
check((mvLongPlace?["place"] as? String)?.count == PlaceRule.maxLength, "a long place is cut")
check(TrackOutcome.from(.ok) == .sent && TrackOutcome.from(.rejected) == .drop && TrackOutcome.from(.offOnMac) == .drop
      && TrackOutcome.from(.outdated) == .drop, "200 sent; 400, 403 and an older Mac's 404 drop the batch")
check(TrackOutcome.from(.unreachable) == .retry && TrackOutcome.from(.failed("x")) == .retry && TrackOutcome.from(.refused) == .retry,
      "the rest keep the points for the next send")
let mvReq = LocationRequests.track(placesEP, mvBody)
check(mvReq.url?.path == "/api/link/track" && mvReq.httpMethod == "POST"
      && mvReq.value(forHTTPHeaderField: "Authorization") == "Bearer t0k" && mvReq.httpBody == mvBody.json(), "track POST")

// The Mac's answer, as docs/movement.md gives it. Five points: three a minute apart, a ten-minute hole, two more.
let mvAnswer = #"""
{"ok": true, "ui": 1, "status": "3.2 km", "line": "Moving 41 min · 2 places", "controls": [],
 "movement": {"day": "2026-12-06", "today": "2026-12-07", "days": ["2026-12-06", "2026-12-04", "not-a-day"],
  "distance_m": 3210, "moving_s": 2460, "fixes": 812,
  "points": [[10.0, 20.0, 1800000000, 8], [10.001, 20.0, 1800000060, 8], [10.002, 20.001, 1800000120, 12],
             [10.01, 20.01, 1800000720], [10.011, 20.011, 1800000780, 6],
             [95.0, 20.0, 1800000800, 5], [10.0, 20.0, 1800000100, 5], [true, 20.0, 1800000900, 5], "x"],
  "stays": [{"name": "Home", "lat": 10.0, "lon": 20.0, "from": 1799990000, "to": 1800000000, "label": "home"},
            {"name": "", "lat": 10.011, "lon": 20.011, "from": 1800000780, "to": null, "label": "gym"},
            {"name": "Nowhere", "lat": 10.0, "lon": 200.0, "from": 1800000000}],
  "last_fix_age_s": 120}}
"""#
let mvDay = MovementDay.decode(Data(mvAnswer.utf8))
check(mvDay?.day == "2026-12-06" && mvDay?.today == "2026-12-07" && mvDay?.days == ["2026-12-06", "2026-12-04"]
      && mvDay?.distanceM == 3210 && mvDay?.movingS == 2460 && mvDay?.fixes == 812 && mvDay?.lastFixAgeS == 120
      && mvDay?.status == "3.2 km" && mvDay?.line == "Moving 41 min · 2 places", "a Movement answer")
check(mvDay?.points.count == 5 && mvDay?.points[3].accuracyM == 0 && mvDay?.points[2].accuracyM == 12,
      "points off the earth, out of order, or not numbers are skipped; accuracy is optional")
check(mvDay?.stays.count == 2 && mvDay?.stays[0].label == "home" && mvDay?.stays[0].to == Date(timeIntervalSince1970: 1_800_000_000)
      && mvDay?.stays[1].name == "A place" && mvDay?.stays[1].to == nil && mvDay?.stays[1].label == nil,
      "stays: a still-open one has no end, an unnamed one gets a plain name, labels are home and work only")
check(mvDay?.runs.map(\.count) == [3, 2] && mvDay?.jumps.count == 1 && mvDay?.jumps.first?.from.at == 1_800_000_120
      && mvDay?.jumps.first?.to.at == 1_800_000_720, "a hole of more than five minutes splits the path")
check(mvDay?.box?.south == 10 && mvDay?.box?.north == 10.011 && mvDay?.box?.west == 20 && mvDay?.box?.east == 20.011,
      "the day's box holds its points and stays")
check(mvDay?.older == "2026-12-04" && mvDay?.newer == "2026-12-07" && mvDay?.isToday == false && mvDay?.isEmpty == false,
      "the day before with fixes, and today after it even when today has none")
let mvEmpty = MovementDay.decode(Data(#"{"ok": true, "status": "No movement recorded", "line": "", "movement": {"day": "2026-12-07", "today": "2026-12-07", "days": ["2026-12-06"], "distance_m": 0, "moving_s": 0, "fixes": 0, "points": [], "stays": [], "last_fix_age_s": null}}"#.utf8))
check(mvEmpty?.isEmpty == true && mvEmpty?.isToday == true && mvEmpty?.box == nil && mvEmpty?.runs.isEmpty == true
      && mvEmpty?.jumps.isEmpty == true && mvEmpty?.lastFixAgeS == nil && mvEmpty?.older == "2026-12-06" && mvEmpty?.newer == nil,
      "an empty today")
check(MovementDay.decode(Data(#"{"ok": false, "line": "Location is off."}"#.utf8)) == nil
      && MovementDay.decode(Data(#"{"ok": true, "status": "x"}"#.utf8)) == nil
      && MovementDay.decode(Data(#"{"ok": true, "movement": {"day": "yesterday"}}"#.utf8)) == nil
      && MovementDay.decode(Data("nope".utf8)) == nil, "no day from a refusal, a panel without one, a bad day or garbage")
check(MovementAnswer.decode(Data(mvAnswer.utf8)) == mvDay.map(MovementAnswer.day)
      && MovementAnswer.decode(Data(#"{"ok": false, "ui": 1, "line": "The Mac could not read the movement history."}"#.utf8))
          == .refused("The Mac could not read the movement history.")
      && MovementAnswer.decode(Data(#"{"ok": false}"#.utf8)) == .refused(MovementAnswer.noWords)
      && MovementAnswer.decode(Data(#"{"ok": true, "status": "x"}"#.utf8)) == nil,
      "the Mac's refusal is shown in its own words; an answer that is neither a day nor a refusal makes no sense")
check(MovementWords.date("2026-12-06") != nil && MovementWords.date("2026-02-30") == nil && MovementWords.date("2026-13-01") == nil
      && MovementWords.date("20261206") == nil && MovementWords.date("2026-12-6") == nil, "a day is YYYY-MM-DD and on the calendar")
check(MovementWords.title(day: "2026-12-07", today: "2026-12-07") == "Today"
      && MovementWords.title(day: "2026-12-06", today: "2026-12-07") == "Yesterday"
      && MovementWords.title(day: "2026-12-04", today: "2026-12-07") == "Fri, Dec 4", "the day bar's words")
check(MovementWords.distance(0, metric: true) == "0 m" && MovementWords.distance(847, metric: true) == "850 m"
      && MovementWords.distance(3210, metric: true) == "3.2 km" && MovementWords.distance(12_400, metric: true) == "12 km",
      "distance in metres and kilometres")
check(MovementWords.distance(100, metric: false) == "330 ft" && MovementWords.distance(1609.344, metric: false) == "1.0 mi"
      && MovementWords.distance(5000, metric: false) == "3.1 mi" && MovementWords.distance(20_000, metric: false) == "12 mi",
      "distance in feet and miles")
check(MovementWords.duration(20) == "under a minute" && MovementWords.duration(2460) == "41 min"
      && MovementWords.duration(3900) == "1 h 5 min" && MovementWords.duration(10_800) == "3 h", "durations")
check(MovementWords.summary(movingS: 2460, stays: 3) == "Moving 41 min · 3 places"
      && MovementWords.summary(movingS: 30, stays: 1) == "1 place" && MovementWords.summary(movingS: 0, stays: 0) == "",
      "the line under the distance")
check(MovementWords.clock(7) == "0:07" && MovementWords.clock(760) == "12:40" && MovementWords.clock(3909) == "1:05:09",
      "a session's clock")
// Light tracking (owner, 2026-12-07: "a lightweight form of tracking, so it's not very battery-intensive"): a session
// only while the app is on screen; closed, nothing runs but iOS's own reports.
check(TrackPlan.plan(tracking: true, light: true, active: true, resting: false) == .light
      && TrackPlan.plan(tracking: true, light: true, active: false, resting: false) == .off
      && TrackPlan.plan(tracking: true, light: true, active: false, resting: true) == .off,
      "light: a session with the app open, none with it closed")
check(TrackPlan.plan(tracking: true, light: false, active: false, resting: false) == .gps
      && TrackPlan.plan(tracking: true, light: false, active: true, resting: true) == .resting
      && TrackPlan.plan(tracking: false, light: false, active: true, resting: false) == .off
      && TrackPlan.plan(tracking: false, light: true, active: true, resting: false) == .off,
      "precise: GPS with the app closed too, resting while still; paused: nothing")
check(!TrackPlan.off.background && !TrackPlan.light.background && TrackPlan.gps.background && TrackPlan.resting.background,
      "only a precise session keeps the app running with the app closed")
// A sharp fix: the sharpest fresh one, done at 25 m.
let sharpNow = mvT0.addingTimeInterval(100)
check(SharpFix.usable(mvFix(0, at: 90), now: sharpNow) && !SharpFix.usable(mvFix(0, at: 100 - SharpFix.maxAge - 1), now: sharpNow),
      "Core Location's cached fix is not a sharp fix")
check(SharpFix.better(mvFix(0, at: 95, acc: 60), than: nil) && SharpFix.better(mvFix(0, at: 96, acc: 20), than: mvFix(0, at: 95, acc: 60))
      && !SharpFix.better(mvFix(0, at: 97, acc: 80), than: mvFix(0, at: 95, acc: 60)), "the sharper fix wins, not the newer")
check(!SharpFix.done(nil) && !SharpFix.done(mvFix(0, at: 95, acc: 26)) && SharpFix.done(mvFix(0, at: 95, acc: 25)),
      "GPS stops at a fix sharp to 25 m")
check(SharpFix.due(last: nil, now: sharpNow) && !SharpFix.due(last: sharpNow.addingTimeInterval(-10), now: sharpNow)
      && SharpFix.due(last: sharpNow.addingTimeInterval(-SharpFix.turnGap), now: sharpNow)
      && SharpFix.turnTimeout <= 6 && SharpFix.pinTimeout <= 10, "a turn takes a sharp fix at most every 45 s, for a few seconds")
// A pin's body, its queue and the Mac's answer.
let pinFix = PhoneLocationBody(mvFix(3, at: 50, acc: 6), place: "5 Lake St")
let pinBody = PhonePinBody(fix: pinFix, name: "  the overlook \n")
let pinJSON = (try? JSONSerialization.data(withJSONObject: pinBody.body)).flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
let pinJSONFix = pinJSON?["fix"] as? [String: Any]
check(pinJSON?["action"] as? String == "pin" && pinJSON?["name"] as? String == "the overlook" && pinJSON?["note"] as? String == ""
      && Set(pinJSONFix?.keys.map { $0 } ?? []) == ["lat", "lon", "accuracy_m", "at", "place", "speed_mps"]
      && pinJSONFix?["lat"] as? Double == 10.0003 && pinJSONFix?["accuracy_m"] as? Double == 6
      && pinJSONFix?["place"] as? String == "5 Lake St" && pinJSONFix?["at"] as? String == PhoneLocationBody.stamp(mvT0.addingTimeInterval(50)),
      "a pin's body: the action, the trimmed name and the fix in the Mac's keys")
let pinBare = (PhonePinBody(fix: PhoneLocationBody(LocationFix(lat: 1, lon: 2, accuracyM: 5, at: mvT0)!, place: nil), name: "").body["fix"] as? [String: Any])
check(pinBare?["place"] is NSNull && pinBare?["speed_mps"] is NSNull, "a pin with no place and no speed sends nulls")
check(PhonePinBody(fix: pinFix, name: String(repeating: "n", count: 200)).name.count == PhonePinBody.maxName, "a long name is cut")
let pinReq = PinRequests.pin(placesEP, pinBody)
check(pinReq.url?.path == "/api/link/controls/movement" && pinReq.httpMethod == "POST"
      && pinReq.value(forHTTPHeaderField: "Authorization") == "Bearer t0k", "a pin goes to the Movement sheet's door")
var pinQueue = PinQueue()
for i in 0..<(PinQueue.limit + 3) { pinQueue.add(PhonePinBody(fix: pinFix, name: "pin \(i)")) }
check(pinQueue.count == PinQueue.limit && pinQueue.first?.name == "pin 3", "past \(PinQueue.limit) waiting pins the oldest go")
let pinQueueData = try? JSONEncoder().encode(pinQueue)
check(pinQueueData.flatMap { try? JSONDecoder().decode(PinQueue.self, from: $0) } == pinQueue, "the pin queue survives its store")
pinQueue.sent(PhonePinBody(fix: pinFix, name: "pin 9"))
check(pinQueue.count == PinQueue.limit, "a pin that is not the queue's head removes nothing")
pinQueue.sent(PhonePinBody(fix: pinFix, name: "pin 3"))
check(pinQueue.count == PinQueue.limit - 1 && pinQueue.first?.name == "pin 4", "a sent pin leaves the queue")
check(PinReply.from(status: 200, body: Data(#"{"ok": true, "ui": 1, "pinned": {"id": 4, "name": "the overlook"}, "movement": {}}"#.utf8)) == .saved("the overlook")
      && PinReply.from(status: 200, body: Data(#"{"ok": true, "pinned": {"id": 4}}"#.utf8)) == .saved("Pin"), "200 with pinned: kept, under that name")
check(PinReply.from(status: 200, body: Data(#"{"ok": true, "ui": 1, "movement": {}}"#.utf8)) == .refused(PinReply.outdated)
      && PinReply.from(status: 404, body: Data()) == .refused(PinReply.outdated)
      && PinReply.from(status: 200, body: Data(#"{"ok": false, "line": "The pin was not kept: at is in the future."}"#.utf8))
          == .refused("The pin was not kept: at is in the future."),
      "a Mac that keeps no pins, or refuses this one, is not asked again")
check(PinReply.from(status: 0, body: Data()) == .retry && PinReply.from(status: 502, body: Data()) == .retry
      && PinReply.from(status: 500, body: Data()) == .retry && PinReply.from(status: 200, body: Data("nope".utf8)) == .retry,
      "an unreachable Mac: the pin waits on the phone")
// The pins in the sheet's answer.
let mvPinned = MovementDay.decode(Data(#"""
{"ok": true, "status": "No movement recorded", "line": "",
 "movement": {"day": "2026-12-07", "today": "2026-12-07", "days": [], "distance_m": 0, "moving_s": 0, "fixes": 0,
              "points": [], "stays": [], "last_fix_age_s": null,
              "pins": [{"id": 2, "name": "the overlook", "note": "go at sunset", "address": "5 Lake St", "lat": 40.7, "lon": -73.9, "at": 1765100000},
                       {"id": 1, "name": "5 Lake St", "note": null, "address": "5 Lake St", "lat": 40.71, "lon": -73.91, "at": 1765000000},
                       {"id": 1, "name": "twice", "lat": 40.7, "lon": -73.9, "at": 1765000000},
                       {"id": 3, "name": "off the earth", "lat": 91, "lon": 0, "at": 1765000000},
                       {"name": "no id", "lat": 1, "lon": 1, "at": 1765000000}, "junk"]}}
"""#.utf8))
check(mvPinned?.pins.map(\.id) == [2, 1] && mvPinned?.pins.first?.name == "the overlook" && mvPinned?.pins.first?.note == "go at sunset"
      && mvPinned?.pins.first?.at == Date(timeIntervalSince1970: 1_765_100_000), "the sheet's pins, newest first, bad ones dropped")
check(mvPinned?.pins.first?.detail == "5 Lake St" && mvPinned?.pins.last?.detail == nil && mvPinned?.pins.last?.note == nil,
      "a pin named by its address does not say the address twice")
check(mvDay?.pins.isEmpty == true && mvPinned?.box == nil, "an older Mac sends no pins; pins are not part of the day's frame")
check(LocationThrottle.Reason.asked.rawValue == "asked", "a fix taken on purpose says so in the log")

// The Apps tab: Movement is a native row only when the Mac lists it.
check(ControlKind(rawValue: "movement") == .movement && ControlKind.movement.title == "Movement"
      && ControlKind.movement.symbol == "figure.walk", "Movement is an app kind")
let mvListed = ControlsInfo(lights: [], spotify: false, firetv: false,
                            entries: [AppEntry(id: "movement", title: "Movement", symbol: "figure.walk",
                                               detail: "Where you moved", sheet: AppEntry.nativeSheet)])
check(mvListed.available == [.movement] && mvListed.rows == [.native(.movement)], "a Mac that lists Movement gets its native row")
check(!ControlsInfo(lights: [], spotify: true, firetv: false).available.contains(.movement)
      && !ControlsInfo(lights: [], spotify: true, firetv: false, entries: []).available.contains(.movement),
      "a Mac without Movement, or older than the app list, has no Movement row")
print("MOVEMENT_OK")

// ---- how long a call stays open (Shared/PhoneTurn.swift CallWindow, docs/action-button.md) --------------------------
check(CallWindow.window(stored: nil) == 15 && CallWindow.window(stored: 45) == 45 && CallWindow.window(stored: 600) == 600
      && CallWindow.window(stored: 7) == 15 && CallWindow.window(stored: 86_400) == 15,
      "the call window is one of the choices; anything else is 3 minutes")
check(CallWindow.choices == [15, 45, 180, 600] && CallWindow.choices.contains(CallWindow.standard), "the choices Settings offers")
check(CallWindow.hangUpAfter(resting: true, handsFree: false, window: 180) == 180
      && CallWindow.hangUpAfter(resting: true, handsFree: false, window: 600) == 600
      && CallWindow.hangUpAfter(resting: true, handsFree: false, window: 45) == 45
      && CallWindow.hangUpAfter(resting: true, handsFree: false, window: 15) == 15, "a resting call waits for the window")
check(CallWindow.hangUpAfter(resting: false, handsFree: false, window: 600) == 45, "a turn eve has not answered keeps 45 s")
check(CallWindow.hangUpAfter(resting: true, handsFree: true, window: 600) == 45
      && CallWindow.hangUpAfter(resting: false, handsFree: true, window: 600) == 45, "voice mode keeps its own 45 s")
check(CallWindow.title(15) == "15 seconds" && CallWindow.title(45) == "45 seconds" && CallWindow.title(60) == "1 minute" && CallWindow.title(180) == "3 minutes"
      && CallWindow.title(600) == "10 minutes", "the picker's words")
let cwDefaults = UserDefaults(suiteName: "eve-link-tests-call-window")!
cwDefaults.removePersistentDomain(forName: "eve-link-tests-call-window")
check(CallWindow.chosen(cwDefaults) == 15, "nothing chosen: 15 seconds")
cwDefaults.set(600.0, forKey: CallWindow.key)
check(CallWindow.chosen(cwDefaults) == 600, "the chosen window is read back")
cwDefaults.removePersistentDomain(forName: "eve-link-tests-call-window")
check(CallPhase.connecting.title == "Connecting…" && CallPhase.connecting.nextPress == "Talk"
      && CallPhase.ready.title(who: "eve") == "eve" && CallPhase.ready.nextPress == "Talk",
      "the island's Connecting and resting states have their words")
check(CallPhase(rawValue: "connecting") == .connecting && CallPhase(rawValue: "ready") == .ready,
      "the widget decodes the new states by name")
check(!IslandRule.rests(appKeepsRunning: true) && !IslandRule.rests(appKeepsRunning: false),
      "the island does not rest: it leaves with the call")
print("CALL_WINDOW_OK")
// eve's expressions in the voice-mode face (Shared/FaceExpression.swift, docs/voice-mode.md, Expressions).
func expressionMessage(_ json: String) -> FaceExpressionRequest? {
    guard let obj = try? JSONSerialization.jsonObject(with: Data(json.utf8)) as? [String: Any] else { return nil }
    return FaceExpressionRequest.decode(obj)
}
// The wire: a label with id and ttl, a clear, and everything the board refuses.
check(expressionMessage(#"{"type":"expression","id":7,"label":"happy","ttl_ms":2500}"#)
      == FaceExpressionRequest(id: 7, label: .happy, ttlMs: 2500), "a label decodes")
check(expressionMessage(#"{"type":"expression","id":7,"label":"happy","ttl_ms":2500}"#)?.ttl == 2.5, "ttl in seconds")
check(expressionMessage(#"{"type":"expression","id":4294967295,"label":"wink","ttl_ms":4000}"#)?.id == UInt32.max,
      "the largest uint32 id")
check(expressionMessage(#"{"type":"expression","id":9,"clear":true}"#) == FaceExpressionRequest(id: 9, label: nil),
      "a clear decodes with no label")
check(expressionMessage(#"{"type":"expression","id":9,"label":"sad","clear":true}"#)?.label == nil, "clear wins over a label")
check(expressionMessage(#"{"type":"expression","id":3,"label":"sad"}"#)?.ttl == 4.0, "no ttl: the board's 4 s")
check(expressionMessage(#"{"type":"expression","id":3,"label":"sad","ttl_ms":"900"}"#)?.ttl == 4.0, "a string ttl: 4 s")
check(expressionMessage(#"{"type":"expression","id":0,"label":"happy","ttl_ms":2000}"#) == nil, "id 0 refused")
check(expressionMessage(#"{"type":"expression","label":"happy","ttl_ms":2000}"#) == nil, "no id refused")
check(expressionMessage(#"{"type":"expression","id":-4,"label":"happy"}"#) == nil
      && expressionMessage(#"{"type":"expression","id":2.5,"label":"happy"}"#) == nil
      && expressionMessage(#"{"type":"expression","id":4294967296,"label":"happy"}"#) == nil
      && expressionMessage(#"{"type":"expression","id":"5","label":"happy"}"#) == nil
      && expressionMessage(#"{"type":"expression","id":true,"label":"happy"}"#) == nil, "ids that are not a uint32 refused")
check(expressionMessage(#"{"type":"expression","id":5,"label":"startled"}"#) == nil
      && expressionMessage(#"{"type":"expression","id":5,"label":"Happy"}"#) == nil
      && expressionMessage(#"{"type":"expression","id":5}"#) == nil, "unknown, misspelt or missing labels refused")
check(expressionMessage(#"{"type":"expression","id":5,"clear":1}"#) == nil, "clear must be a boolean")
check(expressionMessage(#"{"type":"expression","id":7,"label":"happy","ttl_ms":2500,"said":" Green now! "}"#)?.said
      == "Green now!", "the sentence a pick was made for decodes, trimmed")
check(expressionMessage(#"{"type":"expression","id":7,"label":"happy","said":5}"#)?.said == nil
      && expressionMessage(#"{"type":"expression","id":7,"label":"happy","said":"  "}"#)?.said == nil
      && expressionMessage(#"{"type":"expression","id":9,"clear":true,"said":"x"}"#)?.said == nil,
      "no sentence for a non-string, a blank one, or a clear")
// A pick that starts later (its sentence still queued) waits; the one showing holds until then.
var queued = FaceExpressionState()
queued.accept(FaceExpressionRequest(id: 1, label: .sad, ttlMs: 4000), now: 0)
check(queued.accept(FaceExpressionRequest(id: 2, label: .happy, ttlMs: 1000), now: 0.5, start: 3)
      && queued.shown(now: 2.9)?.label == .sad && queued.waiting(now: 2.9), "a later start waits; the one showing holds")
check(queued.shown(now: 3)?.label == .happy && queued.shown(now: 3.99)?.label == .happy && queued.shown(now: 4) == nil,
      "then shows for its ttl from its start")
check(!queued.accept(FaceExpressionRequest(id: 2, label: .wink), now: 1), "the id check is on arrival")
var flushed = FaceExpressionState()
flushed.accept(FaceExpressionRequest(id: 1, label: .sad), now: 0)
flushed.accept(FaceExpressionRequest(id: 2, label: .happy), now: 0.5, start: 3)
flushed.dropWaiting(now: 1)
check(flushed.shown(now: 3.5)?.label == .sad && !flushed.waiting(now: 1), "a flush drops what waits, not what shows")
var cleared = FaceExpressionState()
cleared.accept(FaceExpressionRequest(id: 1, label: .happy), now: 0, start: 2)
check(cleared.accept(FaceExpressionRequest(id: 2, label: nil), now: 1, start: 5) && cleared.shown(now: 2) == nil
      && !cleared.waiting(now: 1), "a clear is at once and drops what waits")
var earlier = FaceExpressionState()
earlier.accept(FaceExpressionRequest(id: 1, label: .happy), now: 0, start: 5)
check(earlier.accept(FaceExpressionRequest(id: 2, label: .sad), now: 1) && earlier.shown(now: 4.9)?.label == .sad
      && earlier.shown(now: 5.5) == nil && !earlier.waiting(now: 1),
      "a newer pick that starts sooner outranks one still waiting")
// ttl clamped to 0.5...6 s, as expression.h State.accept.
check(FaceExpressionRequest(id: 1, label: .sad, ttlMs: 100).ttl == 0.5 && FaceExpressionRequest(id: 1, label: .sad, ttlMs: 0).ttl == 0.5,
      "a short ttl becomes 0.5 s")
check(FaceExpressionRequest(id: 1, label: .sad, ttlMs: 60_000).ttl == 6 && expressionMessage(#"{"type":"expression","id":1,"label":"sad","ttl_ms":4000000000}"#)?.ttl == 6,
      "a long ttl becomes 6 s")
check(FaceExpressionRequest(id: 1, label: .sad, ttlMs: 500).ttl == 0.5 && FaceExpressionRequest(id: 1, label: .sad, ttlMs: 6000).ttl == 6,
      "the bounds themselves are kept")
// The picker's labels, in its order (bridge eye_model.LABELS): the board's eleven, then the 2026-10-12 seven.
let boardLabels: [FaceExpressionLabel] = [.calm, .happy, .curious, .affection, .surprised, .sad, .worried, .skeptical,
                                          .frustrated, .excited, .wink]
check(FaceExpressionLabel.allCases.map(\.rawValue) == ["calm", "happy", "curious", "affection", "surprised", "sad", "worried",
      "skeptical", "frustrated", "excited", "wink", "laughing", "sleepy", "confused", "sheepish", "relieved",
      "proud", "flattered"], "the eighteen labels in the picker's order")
// The bridge's own list, when this checkout has it (eye_model.CRITERIA's keys, in order).
let eyeModel = (try? String(contentsOfFile: "bridge/src/eve_bridge/robot/eye_model.py", encoding: .utf8)) ?? ""
if let open = eyeModel.range(of: "CRITERIA = {"), let close = eyeModel[open.upperBound...].range(of: "\n}") {
    let keys = eyeModel[open.upperBound..<close.lowerBound].split(separator: "\n").compactMap { line -> String? in
        let t = line.trimmingCharacters(in: .whitespaces)
        guard t.hasPrefix("\""), let end = t.dropFirst().firstIndex(of: "\"") else { return nil }
        return String(t[t.index(after: t.startIndex)..<end])
    }
    check(keys == FaceExpressionLabel.allCases.map(\.rawValue), "the bridge's eye_model.CRITERIA order: \(keys)")
}
// Every label's shape is the firmware's: parse expression.h's style() and compare each row and the default.
let firmwareHeader = (try? String(contentsOfFile: "firmware/claude_pet_stackchan/src/expression.h", encoding: .utf8)) ?? ""
var firmwareRows: [String: [Int]] = [:]
// The board's eleven are checked against it; a new label's row, if the firmware has one, may carry more fields.
for line in firmwareHeader.split(separator: "\n") {
    let text = line.trimmingCharacters(in: .whitespaces)
    guard text.hasPrefix("case ") || text.hasPrefix("default:"), let open = text.firstIndex(of: "{"),
          let close = text.firstIndex(of: "}"), text.contains("return") else { continue }
    let name = text.hasPrefix("default:") ? "calm"
        : String(text.dropFirst(5).prefix { $0 != ":" }).lowercased()
    let fields = text[text.index(after: open)..<close].split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
    guard fields.count >= 7 else { continue }
    firmwareRows[name] = fields.prefix(6).compactMap { Int($0) } + [fields[6] == "true" ? 1 : 0]
}
check(boardLabels.allSatisfy { firmwareRows[$0.rawValue] != nil }, "expression.h read: \(firmwareRows.count) style rows (10 labels and the default)")
for label in FaceExpressionLabel.allCases {
    let s = label.style
    let ours = [s.left, s.right, s.width, s.radius, s.lid.rawValue, s.blink, s.curious ? 1 : 0]
    guard boardLabels.contains(label) else {
        check(s.leftOpen == Double(s.left) / 96 && s.wide == Double(s.width) / 96 && s.corner == Double(s.radius) / 22,
              "\(label.rawValue): ratios of the board's rest eye")
        continue
    }
    check(firmwareRows[label.rawValue] == ours, "\(label.rawValue): shape \(ours) is the firmware's \(firmwareRows[label.rawValue] ?? [])")
    // and scaled to the phone face: the board's 96 px eye and 22 px corner are the face's rest eye and corner
    check(s.leftOpen == Double(s.left) / 96 && s.rightOpen == Double(s.right) / 96 && s.wide == Double(s.width) / 96
          && s.corner == Double(s.radius) / 22 && s.blinkEvery == Double(s.blink)...Double(s.blink + 1),
          "\(label.rawValue): ratios of the board's rest eye")
}
check(FaceExpressionLabel.calm.style.leftOpen == 1 && FaceExpressionLabel.calm.style.wide == 1
      && FaceExpressionLabel.calm.style.corner == 1 && FaceExpressionLabel.calm.style.lid == .none, "calm is the rest eye")
check(FaceExpressionLabel.skeptical.style.leftOpen < 0.61 && FaceExpressionLabel.skeptical.style.rightOpen == 1,
      "skeptical squints the viewer's left eye only")
check(FaceExpressionLabel.sad.style.lid == .droop && FaceExpressionLabel.frustrated.style.lid == .brow
      && FaceExpressionLabel.happy.style.lid == .smile, "sad droops, frustrated frowns, happy smiles")
// Only newer ids are taken (int32 wrap-around, as the board compares), and a shape lasts its ttl.
var faceState = FaceExpressionState()
check(faceState.accept(FaceExpressionRequest(id: 10, label: .happy, ttlMs: 1000), now: 100), "first request taken")
check(faceState.shown(now: 100) == FaceExpressionShown(id: 10, label: .happy), "shown at once")
check(!faceState.accept(FaceExpressionRequest(id: 10, label: .sad), now: 100.2), "the same id refused")
check(!faceState.accept(FaceExpressionRequest(id: 9, label: .sad), now: 100.2), "an older id refused")
check(faceState.shown(now: 100.2)?.label == .happy, "a refused request changes nothing")
check(faceState.shown(now: 100.99)?.label == .happy && faceState.shown(now: 101.0) == nil
      && faceState.shown(now: 107) == nil, "gone when its ttl has run")
check(faceState.shown(now: 99) == nil, "a clock set back shows nothing")
check(faceState.accept(FaceExpressionRequest(id: 11, label: .sad, ttlMs: 3000), now: 101.5)
      && faceState.shown(now: 104.4)?.label == .sad && faceState.shown(now: 104.5) == nil, "a newer one: its own ttl from arrival")
check(faceState.accept(FaceExpressionRequest(id: 12, label: nil), now: 101.6) && faceState.shown(now: 101.6) == nil,
      "a clear ends the one showing")
check(!faceState.accept(FaceExpressionRequest(id: 11, label: .sad), now: 101.7) && faceState.shown(now: 101.7) == nil,
      "an older request after a clear refused")
var wrapState = FaceExpressionState()
wrapState.accept(FaceExpressionRequest(id: UInt32.max - 1, label: .happy), now: 0)
check(wrapState.accept(FaceExpressionRequest(id: 3, label: .sad), now: 1), "a newer id across the uint32 wrap taken")
check(!wrapState.accept(FaceExpressionRequest(id: UInt32.max, label: .wink), now: 2), "an older id across the wrap refused")
check(!wrapState.accept(FaceExpressionRequest(id: 0, label: .wink), now: 2), "id 0 never taken")
check(FaceExpressionState.newer(1, than: 0) && !FaceExpressionState.newer(0x8000_0001, than: 1)
      && FaceExpressionState.newer(0x8000_0000, than: 1), "half the id space ahead is newer, more is older")
// Never while the owner talks, the microphone is muted or the call is connecting.
check(FaceMood.allCases.filter(FaceExpressionState.allowed) == [.idle, .thinking, .speaking],
      "expressions show resting, thinking or speaking only")
let happyShown = FaceExpressionShown(id: 1, label: .happy)
check(FaceExpressionState.gate(happyShown, mood: .listening) == nil && FaceExpressionState.gate(happyShown, mood: .muted) == nil
      && FaceExpressionState.gate(happyShown, mood: .connecting) == nil, "hidden while listening, muted or connecting")
check(FaceExpressionState.gate(happyShown, mood: .speaking) == happyShown, "shown while eve speaks")
// The wink: once per id, 0.65 s, ended early when it stops showing.
var faceWink = FaceWink()
let winkShown = FaceExpressionShown(id: 20, label: .wink)
check(faceWink.step(winkShown, now: 10) && faceWink.step(winkShown, now: 10.64), "a wink holds 0.65 s")
check(!faceWink.step(winkShown, now: 10.65) && !faceWink.step(winkShown, now: 11), "then the eye opens")
check(!faceWink.step(winkShown, now: 12), "the same request never winks twice")
check(faceWink.step(FaceExpressionShown(id: 21, label: .wink), now: 13), "a new wink request winks again")
check(!faceWink.step(nil, now: 13.1) && !faceWink.step(FaceExpressionShown(id: 21, label: .wink), now: 13.2),
      "the owner talking ends the wink, and it does not resume")
check(!faceWink.step(FaceExpressionShown(id: 22, label: .happy), now: 14), "other labels never wink")
// The closed lid's arch: flat middle 8 px up, rounded 22 px corner zones (expression.h winkCurveY).
check(FaceWink.curve(0, width: 91) == 0 && FaceWink.curve(91, width: 91) == 0, "the lid's ends sit on the centre line")
check(FaceWink.curve(45, width: 91) == -8 && FaceWink.curve(22, width: 91) == -8, "its middle is raised 8 px")
check(abs(FaceWink.curve(11, width: 91) - -6.93) < 0.01, "a rounded corner zone between")
check(FaceWink.curve(5, width: 0) == 0, "no width: flat")
// VoiceOver words.
check(FaceExpressionLabel.allCases.map(\.spoken) == ["calm", "happy", "curious", "fond", "surprised", "sad", "worried",
      "skeptical", "frustrated", "excited", "winking", "laughing", "sleepy", "confused", "sheepish",
      "relieved", "proud", "flattered, blushing"], "spoken words for each label")
check(Set(FaceExpressionLabel.allCases.map(\.spoken)).count == FaceExpressionLabel.allCases.count, "no two read the same")
// A request with no ttl_ms lasts its label's own time (expression.h Request.ttl, per kind); the eleven keep 4 s.
check(expressionMessage(#"{"type":"expression","id":3,"label":"laughing"}"#)?.ttl == 3
      && expressionMessage(#"{"type":"expression","id":3,"label":"sleepy"}"#)?.ttl == 5
      && expressionMessage(#"{"type":"expression","id":3,"label":"confused","ttl_ms":2000}"#)?.ttl == 2
      && boardLabels.allSatisfy { expressionMessage(#"{"type":"expression","id":3,"label":"\#($0.rawValue)"}"#)?.ttl == 4 },
      "no ttl: the label's own (laughing 3 s, sleepy 5 s), the board's eleven 4 s")
print("EXPRESSIONS_OK")
// ---- Work sessions (Shared/WorkSessions.swift, docs/work-sessions.md) ----------------------------------------------
let sid1 = "0b6f3c1e-2a4d-4f6a-9c1b-1234567890ab"
let sid2 = "9e8d7c6b-5a49-4382-a1b0-fedcba987654"
let sessionsJSON = """
{"ok": true, "folder": "work", "sessions": [
  {"id": "\(sid1)", "folder": "work", "title": "Fix the flaky upload test", "state": "working",
   "last_activity": 1000, "last_line": "Running the suite\\n  again", "from_work": true, "can_reply": true, "can_stop": true},
  {"id": "\(sid2)", "folder": "eve", "title": "", "state": "waiting", "last_activity": 900,
   "last_line": "Shall I push?", "from_work": false},
  {"id": "aaaa", "state": "idle", "last_activity": 1200},
  {"id": "bbbb", "state": "thinking-hard", "last_activity": 1100},
  {"id": "", "state": "idle"},
  {"title": "no id"},
  {"id": "\(sid1)", "state": "idle"}
]}
"""
let sessionList = WorkSessionList.decode(Data(sessionsJSON.utf8))
check(sessionList?.folder == "work" && sessionList?.sessions.count == 4, "sessions: no id and a repeated id left out")
check(sessionList?.sessions.map(\.id) == [sid2, sid1, "aaaa", "bbbb"],
      "sessions: waiting first, then working, then idle newest first")
check(sessionList?.waiting == 1, "one session waits on the owner")
let s1 = sessionList?.sessions.first { $0.id == sid1 }
check(s1?.state == .working && s1?.title == "Fix the flaky upload test" && s1?.lastLine == "Running the suite again"
      && s1?.lastActivity == Date(timeIntervalSince1970: 1000) && s1?.fromWork == true && s1?.canReply == true
      && s1?.canStop == true && s1?.headline == "Fix the flaky upload test" && s1?.subline == "Running the suite again",
      "a Work session decodes, its last line on one line")
let s2 = sessionList?.sessions.first { $0.id == sid2 }
check(s2?.state == .waiting && s2?.headline == "Shall I push?" && s2?.subline == "" && s2?.canReply == false
      && s2?.canStop == false && s2?.fromWork == false, "a session eve didn't start: read-only, its last line the headline")
check(sessionList?.sessions.first { $0.id == "bbbb" }?.state == .idle, "an unknown state reads as idle")
check(sessionList?.sessions.first { $0.id == "aaaa" }?.headline == "Claude Code", "nothing to show: a plain name")
check(WorkSessionList.decode(Data("[]".utf8)) == nil && WorkSessionList.decode(Data("nope".utf8)) == nil
      && WorkSessionList.decode(Data(#"{"ok": true, "sessions": []}"#.utf8))?.sessions == [], "bad payloads are nil")
let longSession = WorkSession(json: ["id": "x", "title": String(repeating: "t", count: 300),
                                     "last_line": String(repeating: "l", count: 900), "last_activity": -5])
check(longSession?.title.count == WorkSession.maxTitle && longSession?.lastLine.count == WorkSession.maxLine
      && longSession?.lastActivity == nil, "texts clipped to the contract; no time for a bad one")
check(WorkSessionState.allCases.map(\.label) == ["Starting", "Working", "Waiting on you", "Idle", "Ended"],
      "the state chips")
check(WorkSessionState.waiting.rank < WorkSessionState.working.rank && WorkSessionState.working.rank
      == WorkSessionState.starting.rank && WorkSessionState.working.rank < WorkSessionState.idle.rank
      && !WorkSessionState.ended.live && WorkSessionState.idle.live, "the state order: waiting, working, idle")
let agoNow = Date(timeIntervalSince1970: 100_000)
check(WorkSession.ago(Date(timeIntervalSince1970: 99_990), now: agoNow) == "just now"
      && WorkSession.ago(Date(timeIntervalSince1970: 99_700), now: agoNow) == "5 min ago"
      && WorkSession.ago(Date(timeIntervalSince1970: 92_000), now: agoNow) == "2 h ago"
      && WorkSession.ago(Date(timeIntervalSince1970: 10_000), now: agoNow) == "1 d ago"
      && WorkSession.ago(Date(timeIntervalSince1970: 100_500), now: agoNow) == "just now"
      && WorkSession.ago(nil, now: agoNow) == "", "the row's last activity")

let detailJSON = """
{"ok": true, "session": {"id": "\(sid1)", "folder": "work", "title": "Fix it", "state": "waiting", "can_reply": true},
 "turns": [{"role": "owner", "text": "Fix the flaky upload test", "at": 900},
           {"role": "claude", "text": "\(String(repeating: "c", count: 2500))", "at": 950},
           {"role": "tool", "text": "ls"}, {"role": "claude", "text": "   "}, {"role": "claude"},
           {"role": "claude", "text": "Done. Shall I push?"}],
 "cut": true}
"""
let detail = WorkSessionDetail.decode(Data(detailJSON.utf8))
check(detail?.session.id == sid1 && detail?.session.state == .waiting && detail?.cut == true, "a session's detail")
check(detail?.turns.map(\.role) == [.owner, .claude, .claude] && detail?.turns.map(\.id) == [0, 1, 2],
      "turns: unknown roles and empty texts left out, numbered in order")
check(detail?.turns[1].text.count == WorkSessionTurn.maxText && detail?.turns[0].at == Date(timeIntervalSince1970: 900)
      && detail?.turns[2].at == nil && detail?.turns[2].text == "Done. Shall I push?", "turn texts clipped, times kept")
check(WorkSessionDetail.decode(Data(#"{"ok": true, "turns": []}"#.utf8)) == nil
      && WorkSessionDetail.decode(Data(#"{"ok": true, "session": {"id": "x"}}"#.utf8))?.turns == []
      && WorkSessionDetail.decode(Data(#"{"ok": true, "session": {"id": "x"}}"#.utf8))?.cut == false,
      "a detail without a session is nil; without turns, empty")
check(WorkSessionDetail.decode(Data(#"{"ok": true, "session": {"id": "x", "state": "ended"}, "ended": true}"#.utf8))?.session.state == .ended
      && WorkSessionDetail.decode(Data(#"{"ok": true, "session": {"id": "x", "state": "idle"}, "ended": true}"#.utf8))?.session.state == .ended
      && WorkSessionDetail.decode(Data(#"{"ok": true, "session": {"id": "x", "state": "idle"}, "ended": false}"#.utf8))?.session.state == .idle,
      "an ended session's detail reads as ended (its state or the ended flag)")

let sessionStarted = WorkSessionStart.decode(Data(#"{"ok": true, "session": {"id": "\#(sid1)", "state": "starting"}}"#.utf8))
check(sessionStarted.session?.state == .starting && sessionStarted.reason == nil, "a start answers the new session")
check(WorkSessionStart.decode(Data(#"{"ok": false, "reason": "the terminal didn't open"}"#.utf8))
      == WorkSessionStart(session: nil, reason: "the terminal didn't open")
      && WorkSessionStart.decode(Data(#"{"ok": true}"#.utf8)).reason == "eve didn't start a session."
      && WorkSessionStart.decode(Data("x".utf8)).session == nil, "a start without a session says why")

let listReq = WorkSessionRequests.list(ep)
check(listReq.httpMethod == "GET" && listReq.url?.absoluteString == "https://a-b.trycloudflare.com/api/link/sessions"
      && listReq.value(forHTTPHeaderField: "Authorization") == "Bearer " + ep.token
      && listReq.value(forHTTPHeaderField: "Origin") == nil && listReq.httpBody == nil, "the sessions request")
let task = "  Fix the flaky upload test; don't push.\n\"quoted\" $(rm -rf ~) `x`  "
let startSessionReq = WorkSessionRequests.start(ep, task: task, clientID: "ws-1")
let startSessionBody = (try? JSONSerialization.jsonObject(with: startSessionReq.httpBody ?? Data())) as? [String: String]
check(startSessionReq.httpMethod == "POST" && startSessionReq.url?.path == "/api/link/sessions/start"
      && startSessionReq.value(forHTTPHeaderField: "Content-Type") == "application/json"
      && startSessionReq.value(forHTTPHeaderField: "Authorization") == "Bearer " + ep.token
      && startSessionReq.timeoutInterval == WorkSessionRequests.startTimeout
      && startSessionBody == ["task": "Fix the flaky upload test; don't push.\n\"quoted\" $(rm -rf ~) `x`", "client_id": "ws-1"],
      "the start request: the task as typed, trimmed, in the JSON body only")
check(startSessionReq.url?.absoluteString.contains("rm") == false, "the task is never in the URL")
let longTask = WorkSessionRequests.start(ep, task: String(repeating: "t", count: 5000), clientID: String(repeating: "c", count: 99))
let longTaskBody = (try? JSONSerialization.jsonObject(with: longTask.httpBody ?? Data())) as? [String: String]
check(longTaskBody?["task"]?.count == WorkSessionRequests.maxTask && longTaskBody?["client_id"]?.count == 64,
      "a task is at most 4000 characters, a client id 64")
check(ScreenStatus.decode(Data(#"{"ok": true, "running": true, "view": "browser", "line": ""}"#.utf8))
      == ScreenStatus(running: true, view: "browser")
      && ScreenStatus.decode(Data(#"{"ok": true, "running": false, "view": "desktop"}"#.utf8)) == ScreenStatus(running: false, view: "")
      && ScreenStatus.decode(Data(#"{"ok": true, "running": true, "view": "<b>"}"#.utf8)) == ScreenStatus(running: true, view: ""),
      "a task's status: running, and a view only from the set and only while it runs")
check(ScreenStatus.decode(Data(#"{"ok": false, "line": "off"}"#.utf8)) == nil
      && ScreenStatus.decode(Data(#"{"ok": true}"#.utf8)) == nil && ScreenStatus.decode(Data("x".utf8)) == nil,
      "an answer that is no status shows no picture")
check(ScreenStatus(running: true, view: "browser").title == "eve is working in the browser"
      && ScreenStatus(running: true, view: "desktop").title == "eve is working on your Mac"
      && ScreenStatus(running: true, view: "").title == "eve is working", "the strip says what the picture is")
let screenStatusReq = ControlsRequests.screenStatus(ep)
let screenStreamReq = ControlsRequests.screenStream(ep)
let screenOfferReq = ControlsRequests.screenOffer(ep, sdp: "v=0")
check(screenStatusReq.httpMethod == "POST" && screenStatusReq.url?.path == "/api/link/controls/screen"
      && ((try? JSONSerialization.jsonObject(with: screenStatusReq.httpBody ?? Data())) as? [String: String]) == ["action": "status"]
      && screenStreamReq.httpMethod == "GET" && screenStreamReq.url?.path == "/api/link/controls/screen/stream"
      && screenStreamReq.value(forHTTPHeaderField: "Authorization") == "Bearer " + ep.token
      && ((try? JSONSerialization.jsonObject(with: screenOfferReq.httpBody ?? Data())) as? [String: String]) == ["action": "rtc", "sdp": "v=0"],
      "the task picture's requests: status, the stream and the WebRTC offer, each with the link token")
let foldersReq = WorkSessionRequests.folders(ep)
check(foldersReq.httpMethod == "GET" && foldersReq.url?.path == "/api/link/sessions/folders" && foldersReq.httpBody == nil
      && foldersReq.value(forHTTPHeaderField: "Authorization") == "Bearer " + ep.token, "the folders request")
check(startSessionBody?["folder"] == nil, "a start that names no folder sends none (the work folder)")
let folderStart = WorkSessionRequests.start(ep, folder: "~/Documents/my eve's", task: "  ", clientID: "ws-2")
let folderStartBody = (try? JSONSerialization.jsonObject(with: folderStart.httpBody ?? Data())) as? [String: String]
check(folderStartBody == ["folder": "~/Documents/my eve's", "task": "", "client_id": "ws-2"]
      && folderStart.url?.path == "/api/link/sessions/start" && folderStart.timeoutInterval == WorkSessionRequests.startTimeout,
      "a start needs only its folder: the path as the Mac gave it, in the JSON body, and no task")
let folderList = WorkFolder.decodeList(Data(#"""
{"ok": true, "folders": [{"path": "~/Documents/personal/eve", "name": "eve", "last_used": 1796960000},
 {"path": "~/work", "name": "", "last_used": 0}, {"path": "~/Documents/personal/eve", "name": "again"},
 {"name": "no path"}, {"path": ""}, {"path": "~", "name": "me"}, "junk"]}
"""#.utf8))
check(folderList == nil, "a folder list with a row that is not an object is not a folder list")
let folderRows = WorkFolder.decodeList(Data(#"""
{"ok": true, "folders": [{"path": "~/Documents/personal/eve", "name": "eve", "last_used": 1796960000},
 {"path": "~/work", "name": "", "last_used": 0}, {"path": "~/Documents/personal/eve", "name": "again"},
 {"name": "no path"}, {"path": ""}, {"path": "~", "name": "me"}]}
"""#.utf8)) ?? []
check(folderRows.map(\.path) == ["~/Documents/personal/eve", "~/work", "~"]
      && folderRows.map(\.name) == ["eve", "~/work", "me"]
      && folderRows[0].lastUsed == Date(timeIntervalSince1970: 1_796_960_000) && folderRows[1].lastUsed == nil,
      "the folders in the Mac's order: no row without a path, none twice, a nameless one by its path")
check(folderRows.map(\.parent) == ["~/Documents/personal", "~", ""], "a folder row's second line is where it sits")
check(WorkFolder.decodeList(Data(#"{"ok": false, "error": "not found"}"#.utf8)) == nil
      && WorkFolder.decodeList(Data("x".utf8)) == nil, "an older eve's answer is no folder list")
let fNow = Date(timeIntervalSince1970: 1_800_000_000)
func fUsed(_ days: Double?) -> Date? { days.map { fNow.addingTimeInterval(-$0 * 86_400) } }
let fAll = [WorkFolder(path: "~/Documents/personal/eve", name: "eve", lastUsed: fUsed(0.1)),
            WorkFolder(path: "~/Documents/personal/car", name: "car", lastUsed: fUsed(29)),
            WorkFolder(path: "~/Documents/personal/old", name: "old", lastUsed: fUsed(31)),
            WorkFolder(path: "~/Documents/work/Eve-notes", name: "Eve-notes", lastUsed: nil),
            WorkFolder(path: "~/Documents/personal/retrieve", name: "retrieve", lastUsed: nil),
            WorkFolder(path: "~/Documents/work/atlas", name: "atlas", lastUsed: nil)]
check(WorkFolder.shown(fAll, query: "", now: fNow).map(\.name) == ["eve", "car"]
      && WorkFolder.shown(fAll, query: "  ", now: fNow).map(\.name) == ["eve", "car"],
      "with nothing typed the list is the folders used in the past month, last used first")
check(WorkFolder.shown(fAll, query: "EVE", now: fNow).map(\.name) == ["eve", "Eve-notes", "retrieve"],
      "typed words find any folder by name, whatever its case: a name that starts with them first")
check(WorkFolder.shown(fAll, query: "work atl", now: fNow).map(\.name) == ["atlas"]
      && WorkFolder.shown(fAll, query: "old", now: fNow).map(\.name) == ["old"]
      && WorkFolder.shown(fAll, query: "zzz", now: fNow).isEmpty,
      "each typed word must be in the name or the path; an older folder is found by typing")
check(WorkFolder.shown((0..<60).map { WorkFolder(path: "~/p/x\($0)", name: "x\($0)", lastUsed: nil) }, query: "x", now: fNow).count
      == WorkFolder.maxFound, "a search shows at most 25 rows")
let detailReq = WorkSessionRequests.detail(ep, id: sid1)
check(detailReq.httpMethod == "GET" && detailReq.url?.path == "/api/link/sessions/\(sid1)", "the detail request")
let replyReq = WorkSessionRequests.reply(ep, id: sid1, text: " yes, push it \n")
check(replyReq.httpMethod == "POST" && replyReq.url?.path == "/api/link/sessions/\(sid1)/reply"
      && (try? JSONSerialization.jsonObject(with: replyReq.httpBody ?? Data())) as? [String: String] == ["text": "yes, push it"]
      && replyReq.value(forHTTPHeaderField: "Authorization") == "Bearer " + ep.token, "the reply request")
let longReply = WorkSessionRequests.reply(ep, id: sid1, text: String(repeating: "r", count: 4500))
check(((try? JSONSerialization.jsonObject(with: longReply.httpBody ?? Data())) as? [String: String])?["text"]?.count
      == WorkSessionRequests.maxReply, "a reply is at most 4000 characters")
let resumeReq = WorkSessionRequests.resume(ep, id: sid2, text: " and run the tests \n", clientID: String(repeating: "k", count: 80))
check(resumeReq.httpMethod == "POST" && resumeReq.url?.path == "/api/link/sessions/\(sid2)/continue"
      && (try? JSONSerialization.jsonObject(with: resumeReq.httpBody ?? Data())) as? [String: String]
         == ["text": "and run the tests", "client_id": String(repeating: "k", count: 64)]
      && resumeReq.timeoutInterval == WorkSessionRequests.startTimeout,
      "the resume request (the continue route): trimmed, a start's timeout")
let resumable = WorkSession(json: ["id": sid2, "state": "ended", "from_work": false, "can_continue": true])
check(resumable?.canContinue == true && resumable?.canReply == false && resumable?.state == .ended,
      "an ended session that can be resumed")
check(s1?.canContinue == false, "can_continue is false when the daemon leaves it out")
let stopReq = WorkSessionRequests.stop(ep, id: sid1)
check(stopReq.httpMethod == "POST" && stopReq.url?.path == "/api/link/sessions/\(sid1)/stop"
      && stopReq.httpBody == Data("{}".utf8), "the stop request")
check(WorkSessionRequests.detail(ep, id: "a/../b").url?.absoluteString
      == "https://a-b.trycloudflare.com/api/link/sessions/a%2F..%2Fb", "a / in an id is escaped, never a path")

check(WorkFailure.from(status: 503, body: Data(#"{"ok": false, "error": "Work sessions are off on this Mac"}"#.utf8),
                       for: .sessions).message == "eve's Work sessions are off.", "sessions off: 503")
check(WorkFailure.from(status: 503, body: Data(#"{"ok": false, "reason": "the terminal didn't open"}"#.utf8),
                       for: .sessions).message == "the terminal didn't open", "a start that failed says why")
check(WorkFailure.from(status: 409, body: Data(#"{"ok": false, "reason": "can't reach that session's window"}"#.utf8),
                       for: .sessions).message == "can't reach that session's window"
      && WorkFailure.from(status: 409, body: Data(), for: .sessions).message == "That session has ended.",
      "a reply that can't land: 409")
check(WorkFailure.from(status: 409, body: Data(#"{"ok": false, "reason": "that session has ended", "code": "ended"}"#.utf8),
                       for: .sessions).message == WorkFailure.sessionEnded
      && WorkFailure.from(status: 409, body: Data(#"{"ok": false, "reason": "that session is still starting", "code": "x"}"#.utf8),
                          for: .sessions).message == "that session is still starting",
      "the bridge's ended 409 (code \"ended\") reads as sessionEnded, so the sheet closes its reply box")
check(WorkFailure.from(status: 404, body: Data(), for: .sessions).message == "That session has ended."
      && WorkFailure.from(status: 400, body: Data(#"{"ok": false, "reason": "the task is empty"}"#.utf8),
                          for: .sessions).message == "the task is empty", "404 and 400")
check(WorkFailure.from(status: 401, body: Data(), for: .sessions).message.hasPrefix("Eve Link's pairing is out of date")
      && WorkFailure.from(status: 530, body: Data(), for: .sessions).addressMayHaveMoved,
      "the shared words otherwise: 401 re-pair, 530 retried at the new address")
check(WorkFailure.from(status: 503, body: Data(), for: .jobs).message == "eve's chief is off.", "jobs keep their words")

// "where" (2026-10-26): the app a session runs in. An older eve leaves it out, and the rows read as before.
let warpRow = WorkSession(json: ["id": "w", "folder": "eve", "state": "working", "can_reply": true, "where": " Warp \n"])
check(warpRow?.runsIn == "Warp" && warpRow?.place == "Warp · eve" && warpRow?.placeSpoken == "In Warp, folder eve",
      "where: one line, before the folder")
check(s1?.runsIn == "" && s1?.place == "work" && s1?.placeSpoken == "In work"
      && WorkSession(json: ["id": "n"])?.place == "" && WorkSession(json: ["id": "n"])?.placeSpoken == ""
      && WorkSession(json: ["id": "n", "where": "Terminal"])?.place == "Terminal"
      && WorkSession(json: ["id": "n", "where": "Terminal"])?.placeSpoken == "In Terminal"
      && WorkSession(json: ["id": "n", "where": 7])?.runsIn == ""
      && WorkSession(json: ["id": "n", "where": String(repeating: "x", count: 99)])?.runsIn.count == WorkSession.maxWhere,
      "without where, the folder alone; a bad one is empty, a long one clipped")
let whereList = WorkSessionList.decode(Data(#"""
{"ok": true, "folder": "work", "sessions": [{"id": "a", "state": "idle", "where": "VS Code", "can_reply": true},
 {"id": "b", "state": "ended", "can_continue": true}]}
"""#.utf8))
check(whereList?.sessions.map(\.runsIn) == ["VS Code", ""] && whereList?.sessions.first?.canReply == true
      && whereList?.sessions.last?.state == .ended && whereList?.sessions.last?.canContinue == true,
      "the list with the new fields, and without them")
let whereDetail = WorkSessionDetail.decode(Data(#"{"ok": true, "session": {"id": "x", "state": "working", "where": "Warp", "can_reply": true}}"#.utf8))
check(whereDetail?.session.runsIn == "Warp" && whereDetail?.session.canReply == true, "a detail's session carries where")

// A reply's answer: how it landed, in the words under the owner's bubble. An older eve's bare ok is "Sent".
check(WorkSendResult.decode(Data(#"{"ok": true, "delivered": "now"}"#.utf8))
      == WorkSendResult(ok: true, delivered: .now, reason: nil, session: nil)
      && WorkSendResult.decode(Data(#"{"ok": true, "delivered": "now"}"#.utf8)).caption == "Sent"
      && WorkSendResult.decode(Data(#"{"ok": true, "delivered": "queued"}"#.utf8)).caption
         == "It's working: it'll take this at its next step"
      && WorkSendResult.decode(Data(#"{"ok": true, "delivered": "held", "reason": "it asks first"}"#.utf8)).caption
         == "Waiting for approval on the Mac"
      && WorkSendResult.decode(Data(#"{"ok": true, "delivered": "typed"}"#.utf8)).caption == "Sent",
      "delivered: now, queued, held, typed")
check(WorkSendResult.decode(Data(#"{"ok": true}"#.utf8)) == WorkSendResult(ok: true, delivered: nil, reason: nil, session: nil)
      && WorkSendResult.decode(Data(#"{"ok": true}"#.utf8)).caption == "Sent"
      && WorkSendResult.decode(Data(#"{"ok": true, "delivered": "beamed"}"#.utf8)).caption == "Sent",
      "an older eve's bare ok, or a word the phone doesn't know: Sent")
check(WorkSendResult.decode(Data(#"{"ok": false, "reason": "the session refused it"}"#.utf8))
      == WorkSendResult(ok: false, delivered: nil, reason: "the session refused it", session: nil)
      && WorkSendResult.decode(Data(#"{"ok": false, "reason": "", "session": {"id": "x"}}"#.utf8))
         == WorkSendResult(ok: false, delivered: nil, reason: nil, session: nil)
      && WorkSendResult.decode(Data("nope".utf8)).ok == false, "a refusal says why; a session only with ok")
let resumedAnswer = WorkSendResult.decode(Data(#"{"ok": true, "session": {"id": "\#(sid2)", "state": "starting"}}"#.utf8))
check(resumedAnswer.ok && resumedAnswer.session?.id == sid2 && resumedAnswer.session?.state == .starting
      && resumedAnswer.delivered == nil, "a resume answers the same session, starting")
check(WorkDelivery.allCases.map(\.rawValue) == ["now", "queued", "held", "typed"], "the four deliveries")

// The sheet's bottom: the message box for a live session eve can reach in any terminal, Resume only once it ended.
check(WorkComposer.of(WorkSession(id: "c", state: .working, canReply: true, runsIn: "Warp"), resuming: false) == .message
      && WorkComposer.of(WorkSession(id: "c", state: .waiting, canReply: true), resuming: false) == .message
      && WorkComposer.of(WorkSession(id: "c", state: .starting), resuming: false) == .message
      && WorkComposer.of(WorkSession(id: "c", state: .idle, runsIn: "Warp"), resuming: false)
         == .note("eve can't reach this session in Warp from the phone.")
      && WorkComposer.of(WorkSession(id: "c", state: .idle), resuming: false)
         == .note("eve can't reach this session from the phone."),
      "a live session: the box when eve can reach it or it is starting, else why not")
check(WorkComposer.of(WorkSession(id: "c", state: .ended, canContinue: true), resuming: false) == .resume
      && WorkComposer.of(WorkSession(id: "c", state: .ended), resuming: false) == .note("This session has ended.")
      && WorkComposer.of(WorkSession(id: "c", state: .ended, canContinue: true), resuming: true) == .message,
      "an ended one: Resume when it can be, the message box while a resume brings it back")
check(WorkComposer.of(WorkSession(id: "c", state: .working, canReply: true, canContinue: true), resuming: false) == .message
      && WorkComposer.of(WorkSession(id: "c", state: .idle, canContinue: true), resuming: false) != .resume,
      "never Resume for a live session")

// The outbox: the owner's messages from the tap until the transcript shows them.
let obT0 = Date(timeIntervalSince1970: 1_000_000)
func obOwner(_ id: Int, _ text: String, _ at: TimeInterval?) -> WorkSessionTurn {
    WorkSessionTurn(id: id, role: .owner, text: text, at: at.map { Date(timeIntervalSince1970: $0) })
}
let obShown = [obOwner(0, "yes", 999_900), WorkSessionTurn(id: 1, role: .claude, text: "Pushed. Anything else?", at: nil)]
var outbox = WorkOutbox()
check(outbox.add("  \n ", shown: obShown, at: obT0) == nil && outbox.isEmpty && outbox.next == nil, "only whitespace: nothing")
let obA = outbox.add("  yes \n", shown: obShown, at: obT0)!
let obB = outbox.add("and run the tests", shown: obShown, at: obT0.addingTimeInterval(1))!
let obC = outbox.add("then stop", shown: obShown, at: obT0.addingTimeInterval(2))!
check(obA.text == "yes" && outbox.messages.map(\.phase) == [.waiting, .waiting, .waiting] && outbox.next?.id == obA.id
      && obA.id != obB.id && obB.id != obC.id, "three in a row: each its own bubble at once, in order, the first next")
check(outbox.add(String(repeating: "m", count: 5000), shown: [], at: obT0)?.text.count == WorkSessionRequests.maxReply,
      "a message is at most 4000 characters")
outbox.remove(outbox.messages.last!.id)
outbox.begin(obA.id)
check(outbox.next == nil, "one at a time: nothing next while one is on its way")
check(outbox.captions() == [obA.id: "Sending…", obC.id: "Waiting to send"],
      "a run of bubbles that say the same says it once, under the last")
outbox.settle(obA.id, .sent(WorkDelivery.queued.caption))
check(outbox.next?.id == obB.id, "the next goes once the one before it has")
outbox.begin(obB.id)
outbox.settle(obB.id, .failed("Can't reach eve."))
check(outbox.next == nil && outbox.messages[2].phase == .waiting, "a failure stops the queue: the one behind it waits")
check(outbox.captions(failedHint: "Tap to try again.") == [obA.id: "It's working: it'll take this at its next step",
                                                         obB.id: "Not sent: Can't reach eve. Tap to try again.",
                                                         obC.id: "Waiting to send"], "each bubble's line")
outbox.remove(obA.id)
check(outbox.messages.count == 3, "one that has gone can't be deleted")
outbox.retry()
check(outbox.next?.id == obB.id && outbox.messages[1].phase == .waiting, "try again: the failed one first, in its place")
outbox.begin(obB.id)
outbox.settle(obB.id, .sent("Sent"))
outbox.begin(obC.id)

// Echoes: the old "yes" on screen at the tap is not the new one's; the new one, a little later, is.
outbox.confirm(obShown, now: obT0.addingTimeInterval(5))
check(outbox.messages.map(\.id) == [obA.id, obB.id, obC.id], "a turn on screen at the tap is never its echo")
outbox.confirm([obOwner(5, "yes", 990_000)], now: obT0.addingTimeInterval(5))
check(outbox.messages.count == 3, "nor a turn from well before the tap (the sheet hadn't read yet)")
let obEchoA = obShown + [obOwner(2, "yes", 1_000_001)]
outbox.confirm(obEchoA, now: obT0.addingTimeInterval(6))
check(outbox.messages.map(\.id) == [obB.id, obC.id], "its echo drops the bubble")
outbox.confirm(obEchoA + [obOwner(3, "From the owner, typed on their phone in eve's Work tab:\nand run the tests", 1_000_002),
                          obOwner(4, "then stop", nil)], now: obT0.addingTimeInterval(7))
check(outbox.isEmpty, "after eve's own first line, and while still on its way (the echo can come first)")
outbox.settle(obC.id, .sent("Sent"))
check(outbox.isEmpty, "a settle for one already gone leaves it gone")

var twice = WorkOutbox()
let obY1 = twice.add("yes", shown: [], at: obT0)!
let obY2 = twice.add("yes", shown: [], at: obT0)!
twice.begin(obY1.id); twice.settle(obY1.id, .sent("Sent"))
twice.begin(obY2.id); twice.settle(obY2.id, .failed("Can't reach eve."))
twice.confirm([obOwner(0, "yes", 1_000_003)], now: obT0.addingTimeInterval(4))
check(twice.messages.map(\.id) == [obY2.id], "each turn is one message's echo: \"yes\" twice needs two")
twice.confirm([obOwner(0, "yes", 1_000_003)], now: obT0.addingTimeInterval(5))
check(twice.messages.map(\.id) == [obY2.id], "the next read: a turn that dropped one bubble never drops another")
twice.confirm([obOwner(0, "yes", 1_000_003), obOwner(1, "yes", 1_000_003)], now: obT0.addingTimeInterval(6))
check(twice.isEmpty, "the second \"yes\" in the same second is the second one's; a failed one whose echo comes did land")
let obW = twice.add("not yet", shown: [], at: obT0)!
twice.confirm([obOwner(0, "not yet", 1_000_001)], now: obT0.addingTimeInterval(5))
check(twice.messages.map(\.id) == [obW.id], "one still waiting on the phone is never an echo's")
twice.begin(obW.id); twice.settle(obW.id, .sent(WorkDelivery.held.caption), at: obT0)
twice.confirm([], now: obT0.addingTimeInterval(WorkOutbox.keepSent + 1))
check(twice.isEmpty, "a sent one the transcript never shows goes after keepSent")
let obF = twice.add("try me", shown: [], at: obT0)!
twice.begin(obF.id); twice.settle(obF.id, .failed("x"))
twice.confirm([], now: obT0.addingTimeInterval(WorkOutbox.keepSent * 3))
check(twice.messages.map(\.id) == [obF.id], "a failed one stays until the owner tries it again or deletes it")

check(WorkOutbox.echoes("yes", " yes\n") && WorkOutbox.echoes("fix it\nthen push", "fix it then push")
      && WorkOutbox.echoes("From the owner, typed on their phone in eve's Work tab: and run the tests", "and run the tests")
      && WorkOutbox.echoes("use [hidden] to call it", "use " + "sk" + "-" + String(repeating: "a", count: 22) + " to call it")
      && WorkOutbox.echoes("set API_KEY=[hidden]", "set API_KEY=abc123def456")
      && WorkOutbox.echoes("[hidden] then [hidden] done", "tokA then tokB done"),
      "an echo: on one line, after eve's line, secrets masked")
let obLong = (0..<300).map { "word\($0)" }.joined(separator: " ")
check(WorkOutbox.echoes(String(obLong.prefix(WorkSessionTurn.maxText - 1)) + "…", obLong)
      && WorkOutbox.echoes(String(obLong.prefix(WorkSessionTurn.maxText)), obLong)
      && !WorkOutbox.echoes(String(obLong.prefix(1500)) + "…", obLong),
      "an echo cut at 2000 characters is its start; a shorter one with an ellipsis is not")
check(!WorkOutbox.echoes("ok, now push it", "now push it") && !WorkOutbox.echoes("ok", "ok, now push it")
      && !WorkOutbox.echoes("yes", "yes please") && !WorkOutbox.echoes("", "x") && !WorkOutbox.echoes("x", "  ")
      && !WorkOutbox.echoes("use [hidden] to call", "use it to call it") && !WorkOutbox.echoes("hmm…", "hmm, wait"),
      "not an echo: other words, a part of them, or a mask that doesn't line up")

// Resume: the words reopen an ended session; messages that never went go with them, the new words last.
var resumeBox = WorkOutbox()
let obR1 = resumeBox.add("run the tests", shown: [], at: obT0)!
resumeBox.begin(obR1.id); resumeBox.settle(obR1.id, .failed(WorkFailure.sessionEnded))
_ = resumeBox.add("and push", shown: [], at: obT0)
check(resumeBox.takeUnsent() == "run the tests\n\nand push" && resumeBox.isEmpty, "the unsent words back in the box")
let obR2 = resumeBox.add("run the tests", shown: [], at: obT0)!
resumeBox.begin(obR2.id); resumeBox.settle(obR2.id, .failed(WorkFailure.sessionEnded))
let obResume = resumeBox.addResume(" carry on ", clientID: "wr-1", shown: [], at: obT0)!
check(resumeBox.messages.map(\.id) == [obResume.id] && obResume.text == "run the tests\n\ncarry on"
      && obResume.kind == .resume(clientID: "wr-1") && resumeBox.next?.id == obResume.id && resumeBox.resuming,
      "a resume takes the messages that never went, oldest first")
check(resumeBox.addResume(" \n", clientID: "wr-2", shown: [], at: obT0) == nil && resumeBox.messages.count == 1,
      "a resume needs words")
resumeBox.begin(obResume.id)
let obAfter = resumeBox.add("and then this", shown: [], at: obT0)!
check(resumeBox.resuming && resumeBox.next == nil, "a message typed while it reopens waits behind the resume")
resumeBox.settle(obResume.id, .sent("Opened again on your Mac"))
check(!resumeBox.resuming && resumeBox.next?.id == obAfter.id, "then goes, as a message")
resumeBox.confirm([obOwner(0, "run the tests\n\ncarry on", 1_000_010)], now: obT0.addingTimeInterval(20))
check(resumeBox.messages.map(\.id) == [obAfter.id], "the resumed session's first prompt is the resume's echo")
var bigResume = WorkOutbox()
let obBig = bigResume.add(String(repeating: "o", count: 3000), shown: [], at: obT0)!
bigResume.begin(obBig.id); bigResume.settle(obBig.id, .failed("x"))
let obNew = String(repeating: "n", count: 2000)
let obBigResume = bigResume.addResume(obNew, clientID: "wr-3", shown: [], at: obT0)!
check(obBigResume.text.count == WorkSessionRequests.maxTask && obBigResume.text.hasSuffix("\n\n" + obNew),
      "past 4000 characters the oldest words are cut, never the new ones")
var failedResume = WorkOutbox()
let obFR = failedResume.addResume("go on", clientID: "wr-4", shown: [], at: obT0)!
failedResume.begin(obFR.id); failedResume.settle(obFR.id, .failed("Can't reach eve."))
check(!failedResume.resuming && failedResume.next == nil, "a failed resume brings nothing back and stops the queue")
// The daemon's answer to a resume as it sends it: "resumed" is not a delivery the bubble words, so it reads as nil.
let resumedReal = WorkSendResult.decode(Data(#"{"ok": true, "delivered": "resumed", "session": {"id": "\#(sid2)", "state": "starting", "where": "Terminal", "can_reply": true}}"#.utf8))
check(resumedReal.ok && resumedReal.delivered == nil && resumedReal.session?.id == sid2
      && resumedReal.session?.runsIn == "Terminal", "the daemon's resume answer: the same session, no delivery word")

// keepSent counts from when it went: a message tried again long after the tap waits for its echo like any other.
var late = WorkOutbox()
let obLate = late.add("finally", shown: [], at: obT0)!
late.begin(obLate.id); late.settle(obLate.id, .failed("Can't reach eve."), at: obT0)
late.retry(); late.begin(obLate.id)
late.settle(obLate.id, .sent("Sent"), at: obT0.addingTimeInterval(WorkOutbox.keepSent * 2))
late.confirm([], now: obT0.addingTimeInterval(WorkOutbox.keepSent * 2 + 10))
check(late.messages.map(\.id) == [obLate.id] && late.messages.first?.sentAt != nil,
      "a retry that went long after the tap is kept until its echo")
late.confirm([obOwner(0, "finally", 1_000_000 + WorkOutbox.keepSent * 2 + 3)],
             now: obT0.addingTimeInterval(WorkOutbox.keepSent * 2 + 12))
check(late.isEmpty, "then its echo drops it")

// A read that left older turns out: a sent message older than every turn shown has its echo among those left out
// (the sheet was closed while the session went on), so it goes; a held one still waits on the Mac.
var window = WorkOutbox()
let obGone = window.add("do the migration", shown: [], at: obT0)!
let obHeld = window.add("and deploy", shown: [], at: obT0)!
let obOnWay = window.add("then report", shown: [], at: obT0)!
window.begin(obGone.id); window.settle(obGone.id, .sent(WorkDelivery.queued.caption), at: obT0)
window.begin(obHeld.id); window.settle(obHeld.id, .sent(WorkDelivery.held.caption), at: obT0)
window.begin(obOnWay.id)
let later = (0..<20).map { WorkSessionTurn(id: $0, role: .claude, text: "step \($0)", at: Date(timeIntervalSince1970: 1_000_600 + Double($0))) }
window.confirm(later, cut: false, now: obT0.addingTimeInterval(700))
check(window.messages.count == 3, "all the turns read: no echo yet, every bubble stays")
window.confirm(Array(later.prefix(1)) + [WorkSessionTurn(id: 1, role: .claude, text: "x", at: Date(timeIntervalSince1970: 1_000_010))],
               cut: true, now: obT0.addingTimeInterval(700))
check(window.messages.count == 3, "a cut read whose oldest turn is not later than the send: they stay")
window.confirm(later, cut: true, now: obT0.addingTimeInterval(700))
check(window.messages.map(\.id) == [obHeld.id, obOnWay.id] && window.messages.first?.held == true,
      "a cut read past the send: the queued one goes, the held one and the one on its way stay")

// The session's copy escapes a closing envelope tag in the words ("<\/"); the owner's words compare alike.
let obTag = "keep </cross-session-message> inside"
check(WorkOutbox.echoes(#"keep <\/cross-session-message> inside"#, obTag)
      && WorkOutbox.echoes(#"keep <\/cross-session-message> inside"#, #"keep <\/cross-session-message> inside"#)
      && WorkOutbox.echoes("keep ＜\\/cross-session-message> inside", "keep ＜/cross-session-message> inside")
      && WorkOutbox.unescaped(#"a\b <\x"#) == #"a\b <x"# && !WorkOutbox.echoes("keep </cross> out", obTag),
      "an escaped closing tag is its echo; a backslash elsewhere is kept")
// The daemon cuts at 2000 characters as Python counts them (Unicode scalars): a message with many two-scalar emoji
// is cut with fewer than 1960 of Swift's characters, and is still its echo.
let obEmoji = String(repeating: "👍🏽", count: 50) + " " + obLong
let obEmojiCut = String(String.UnicodeScalarView(obEmoji.unicodeScalars.prefix(WorkSessionTurn.maxText - 1)))
    .trimmingCharacters(in: .whitespaces) + "…"
check(obEmojiCut.count < WorkSessionTurn.maxText - 40 && WorkOutbox.echoes(obEmojiCut, obEmoji)
      && !WorkOutbox.echoes(String(obEmojiCut.prefix(1500)) + "…", obEmoji),
      "a cut counted in Unicode scalars is its start")
print("WORK_SESSIONS_OK")

// ChatTransport: a request replaced under the same id keeps its entry when the older one finishes, and a poll the
// app gives up on (the background grace) ends with onError, not silence. Nothing listens on 127.0.0.1:1, so each
// request fails at once as "address may have moved" and waits in `refresh`, which the test answers.
do {
    var refreshes: [CheckedContinuation<Bool, Never>] = []
    let t = ChatTransport(endpoint: { ChatEndpoint(base: URL(string: "http://127.0.0.1:1")!, token: "t") },
                          refresh: { await withCheckedContinuation { refreshes.append($0) } })
    func spin(until done: () -> Bool) async {     // yields the main actor, where the transport's tasks run
        let end = Date().addingTimeInterval(10)
        while !done() && Date() < end { try? await Task.sleep(for: .milliseconds(10)) }
    }
    var firstEnded = false
    var secondEnded: Result<String, ChatFailure>?
    t.messages(id: "p", after: nil, wait: 0) { _ in firstEnded = true }
    await spin { refreshes.count == 1 }
    t.messages(id: "p", after: nil, wait: 0) { secondEnded = $0 }
    await spin { refreshes.count == 2 }
    check(refreshes.count == 2, "both polls reached refresh")
    if refreshes.count == 2 {
        refreshes[0].resume(returning: false)
        try? await Task.sleep(for: .milliseconds(200))     // the replaced poll's tail runs
        check(t.inFlight("p") && !firstEnded, "the replaced poll's end leaves the newer one in place, and says nothing")
        t.cancelAll(as: .error("Stopped while Eve Link was in the background."))
        refreshes[1].resume(returning: false)
        await spin { secondEnded != nil }
    }
    if case .failure(let f) = secondEnded {
        check(f.message == "Stopped while Eve Link was in the background.", "a poll stopped in the background says so")
    } else {
        check(false, "a poll stopped in the background ends with onError")
    }
    check(!t.inFlight("p"), "and is forgotten")
}
print("CHAT_TRANSPORT_OK")
if failures > 0 { print("\(failures) check(s) failed"); exit(1) }
print("eve link: all checks passed")
