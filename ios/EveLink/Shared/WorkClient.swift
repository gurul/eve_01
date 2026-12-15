// The Work view's network and data (docs/app-chat.md, "Work"): the owner's built apps (no longer listed
// in Work), and the one call that the controls (ControlsClient.swift), Updates and the Claude Code sessions make too.
// All of it is read from the daemon through the tunnel with the link token, as the chat does (ChatTransport.swift).
// Foundation only, so Tests/main.swift checks the decoding and the requests on the Mac.
//
//   GET  /api/link/apps                  {"apps": [{"slug", "name", "updated"}]}; 503 when the app builder is off
//   POST /api/link/apps/<slug>/open      {"url": "<tunnel origin>/apps/<slug>/?t=<app token>"}; 404 for no such app
//   /api/link/sessions…                  the Work tab's Claude Code sessions: WorkSessions.swift
import Foundation

/// One app the owner had eve build.
struct WorkApp: Equatable, Sendable, Identifiable {
    var slug: String
    var name: String
    var updated: String         // the app store's local ISO time, "2026-10-08T11:50:02"
    var id: String { slug }

    var updatedDate: Date? { Self.parse(updated) }

    static func parse(_ s: String) -> Date? {
        if s.isEmpty { return nil }
        let zoned = ISO8601DateFormatter()
        if let d = zoned.date(from: s) { return d }
        let local = DateFormatter()
        local.locale = Locale(identifier: "en_US_POSIX")
        local.timeZone = .current
        for format in ["yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd'T'HH:mm:ss.SSSSSS", "yyyy-MM-dd'T'HH:mm"] {
            local.dateFormat = format
            if let d = local.date(from: s) { return d }
        }
        return nil
    }

    static func decodeList(_ data: Data) -> [WorkApp]? {
        guard let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let raw = obj["apps"] as? [[String: Any]] else { return nil }
        return raw.compactMap { a in
            guard let slug = a["slug"] as? String, !slug.isEmpty else { return nil }
            let name = (a["name"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? slug
            return WorkApp(slug: slug, name: name, updated: a["updated"] as? String ?? "")
        }
    }

    /// The open answer's URL, only when it is on eve's own tunnel (`base`'s scheme and host): the app sheet never
    /// loads anywhere else.
    static func decodeOpen(_ data: Data, base: URL) -> URL? {
        guard let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let s = obj["url"] as? String, let url = URL(string: s) else { return nil }
        return sameOrigin(url, base) ? url : nil
    }

    static func sameOrigin(_ a: URL, _ b: URL) -> Bool {
        a.scheme?.lowercased() == b.scheme?.lowercased() && a.host?.lowercased() == b.host?.lowercased()
            && a.port == b.port && ["https", "http"].contains(a.scheme?.lowercased() ?? "")
    }
}

/// What eve said to an action (stopping a session): {"ok": true, ...} or {"ok": false, "reason": "..."}.
struct WorkActionResult: Equatable, Sendable {
    var ok: Bool
    var reason: String?

    static func decode(_ data: Data) -> WorkActionResult {
        let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        let reason = (obj["reason"] as? String) ?? (obj["error"] as? String)
        return WorkActionResult(ok: obj["ok"] as? Bool ?? false, reason: reason)
    }
}

enum WorkRequests {
    static func request(_ ep: ChatEndpoint, _ path: [String], post: Bool,
                                body: [String: Any] = [:]) -> URLRequest {
        var url = ep.base
        for part in path { url = url.appending(component: part) }   // a "/" in an id or slug is escaped
        var r = URLRequest(url: url)
        r.httpMethod = post ? "POST" : "GET"
        r.setValue("Bearer \(ep.token)", forHTTPHeaderField: "Authorization")
        r.setValue("application/json", forHTTPHeaderField: "Accept")
        if post {
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
            r.httpBody = (try? JSONSerialization.data(withJSONObject: body)) ?? Data("{}".utf8)
        }
        r.timeoutInterval = 20
        r.cachePolicy = .reloadIgnoringLocalCacheData
        return r
    }

    static func apps(_ ep: ChatEndpoint) -> URLRequest { request(ep, ["api", "link", "apps"], post: false) }
    static func openApp(_ ep: ChatEndpoint, slug: String) -> URLRequest {
        request(ep, ["api", "link", "apps", slug, "open"], post: true)
    }
}

/// The Work view's calls. A failure to reach eve asks the rendezvous for its new address and tries once more, as the
/// chat does.
@MainActor
final class WorkClient {
    private let session: URLSession
    private let endpoint: @MainActor () -> ChatEndpoint?
    private let refresh: @MainActor () async -> Bool

    init(endpoint: @escaping @MainActor () -> ChatEndpoint?, refresh: @escaping @MainActor () async -> Bool) {
        self.endpoint = endpoint
        self.refresh = refresh
        let config = URLSessionConfiguration.default
        config.waitsForConnectivity = false
        config.httpCookieStorage = nil
        config.urlCache = nil
        session = URLSession(configuration: config)
    }

    /// Where eve is now, for a request this client does not make itself (Pika's video stream).
    func currentEndpoint() -> ChatEndpoint? { endpoint() }

    func apps() async -> Result<[WorkApp], ChatFailure> {
        await call(.apps, WorkRequests.apps) { data, _ in WorkApp.decodeList(data) }
    }

    func open(_ slug: String) async -> Result<URL, ChatFailure> {
        await call(.apps, { WorkRequests.openApp($0, slug: slug) }) { data, ep in WorkApp.decodeOpen(data, base: ep.base) }
    }

    /// One request, retried once at eve's new address when the old one is gone (ControlsClient.swift uses it too).
    func call<T: Sendable>(_ kind: WorkFailure.Kind, _ build: (ChatEndpoint) -> URLRequest,
                                   _ decode: @escaping @Sendable (Data, ChatEndpoint) -> T?) async -> Result<T, ChatFailure> {
        var retried = false
        while true {
            guard let ep = endpoint() else {
                return .failure(ChatFailure(message: "Eve Link isn't paired.", addressMayHaveMoved: false))
            }
            let result = await Self.fetch(build(ep), kind: kind, session: session)
            switch result {
            case .success(let data):
                guard let value = decode(data, ep) else {
                    return .failure(ChatFailure(message: "eve's answer didn't make sense.", addressMayHaveMoved: false))
                }
                return .success(value)
            case .failure(let f):
                if f.addressMayHaveMoved, !retried, !Task.isCancelled, await refresh() {
                    retried = true
                    continue
                }
                return .failure(f)
            }
        }
    }

    @concurrent
    private static func fetch(_ request: URLRequest, kind: WorkFailure.Kind,
                              session: URLSession) async -> Result<Data, ChatFailure> {
        do {
            let (data, response) = try await session.data(for: request)
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            guard status == 200 else { return .failure(WorkFailure.from(status: status, body: data, for: kind)) }
            return .success(data)
        } catch {
            return .failure(ChatFailure.from(error))
        }
    }
}

enum WorkFailure {
    /// A session that is gone: its sheet stops reading it and closes the reply box.
    static let sessionEnded = "That session has ended."

    /// Which half of the Work view asked: a 503 means its own part of eve is off.
    enum Kind: Sendable { case apps, controls, updates, sessions }

    /// The chat's words, with the Work view's own for an off app builder and an app that is gone.
    static func from(status: Int, body: Data, for kind: Kind) -> ChatFailure {
        if kind == .sessions, let line = sessionLine(status: status, body: body) {
            return ChatFailure(message: line, addressMayHaveMoved: false)
        }
        switch status {
        case 503:
            let off = switch kind {
            case .apps: "eve's app builder is off."
            case .controls: "eve's controls are off."
            case .updates: "eve's updates are off."
            case .sessions: "eve's Work sessions are off."
            }
            return ChatFailure(message: off, addressMayHaveMoved: false)
        case 404 where kind == .controls:
            // a control this Mac does not have says so ("eve has no TV on this computer."); an older eve, none
            let obj = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
            let line = (obj?["line"] as? String).flatMap { $0.isEmpty ? nil : $0 }
            return ChatFailure(message: line ?? "This eve has no controls yet: update it on the Mac.",
                               addressMayHaveMoved: false)
        case 404 where kind == .updates:
            return ChatFailure(message: "This eve has no Updates yet: update it on the Mac.", addressMayHaveMoved: false)
        case 404: return ChatFailure(message: "That isn't there any more.", addressMayHaveMoved: false)
        default: return ChatFailure.from(status: status, body: body)
        }
    }

    /// A session route's own words: its "reason" for a refused task, an ended session (409) or a terminal that
    /// would not open (503); an ended or unknown session's 404. nil leaves the status to the shared words above.
    /// An ended session's 409 carries "code": "ended"; it reads as `sessionEnded`, so the sheet can tell.
    static func sessionLine(status: Int, body: Data) -> String? {
        let obj = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
        let reason = (obj?["reason"] as? String).flatMap { $0.isEmpty ? nil : $0 }
        if status == 409, obj?["code"] as? String == "ended" { return sessionEnded }
        switch status {
        case 400, 409: return reason ?? (status == 409 ? sessionEnded : "eve refused that.")
        case 503: return reason ?? "eve's Work sessions are off."
        case 404: return sessionEnded
        default: return nil
        }
    }
}
