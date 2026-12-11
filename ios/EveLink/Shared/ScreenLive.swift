// The live picture of a task on the Mac (docs/screen-live.md; owner, 2026-12-10: "for browser use sessions or computer
// use sessions can we show live preview streamed in instead of the screenshot thing"). The Mac's "screen" slot answers
// whether a task runs and streams what it is doing; this file is its requests and answers. The feed that shows the
// frames is the camera's (App/ObsbotView.swift's ObsbotFeed, over WebRTC or the tunnel).
import Foundation

/// Whether a task runs on the Mac now, and what its picture shows.
struct ScreenStatus: Equatable, Sendable {
    var running: Bool
    /// "browser" (the task's own browser window) or "desktop" (the Mac's screen); "" when nothing runs.
    var view: String

    var title: String {
        switch view {
        case "browser": "eve is working in the browser"
        case "desktop": "eve is working on your Mac"
        default: "eve is working"
        }
    }

    /// nil when the answer is not a status (an older eve, the switch off): the phone then shows no picture.
    static func decode(_ data: Data) -> ScreenStatus? {
        guard let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              obj["ok"] as? Bool == true, let running = obj["running"] as? Bool else { return nil }
        let view = obj["view"] as? String ?? ""
        return ScreenStatus(running: running, view: running && ["browser", "desktop"].contains(view) ? view : "")
    }
}

extension ControlsRequests {
    static func screenStatus(_ ep: ChatEndpoint) -> URLRequest {
        var r = WorkRequests.request(ep, ["api", "link", "controls", "screen"], post: true, body: ["action": "status"])
        r.timeoutInterval = 8
        return r
    }

    static func screenOffer(_ ep: ChatEndpoint, sdp: String) -> URLRequest {
        var r = WorkRequests.request(ep, ["api", "link", "controls", "screen"], post: true,
                                     body: ["action": "rtc", "sdp": sdp])
        r.timeoutInterval = 12
        return r
    }

    static func screenStream(_ ep: ChatEndpoint) -> URLRequest {
        var r = WorkRequests.request(ep, ["api", "link", "controls", "screen", "stream"], post: false)
        r.setValue("multipart/x-mixed-replace", forHTTPHeaderField: "Accept")
        r.timeoutInterval = 15
        return r
    }
}

extension WorkClient {
    /// nil: the Mac did not say (no connection, an older eve, the picture switched off).
    func screenStatus() async -> ScreenStatus? {
        if case .success(let s) = await call(.controls, ControlsRequests.screenStatus, { data, _ in ScreenStatus.decode(data) }) {
            return s
        }
        return nil
    }

    /// The Mac's answer to a WebRTC offer for the task's picture, or nil: then it comes through the tunnel stream.
    func screenAnswer(_ offer: String) async -> String? {
        let r = await call(.controls, { ControlsRequests.screenOffer($0, sdp: offer) }) { data, _ in
            let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
            return (obj?["ok"] as? Bool == true ? obj?["sdp"] as? String : nil) ?? ""
        }
        if case .success(let sdp) = r, !sdp.isEmpty { return sdp }
        return nil
    }
}
