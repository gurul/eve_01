// The live picture of a task, in the chat (docs/screen-live.md; owner, 2026-12-10: "for browser use sessions or computer
// use sessions can we show live preview streamed in instead of the screenshot thing"). While eve runs a computer or
// browser task on the Mac, a strip above the composer shows what the task is doing, live; a tap opens it large. The
// strip is there only while a task runs, and nothing is asked of the Mac's screen at any other time.
import SwiftUI
import UIKit

extension PictureSource {
    static let task = PictureSource(answer: { await $0.screenAnswer($1) },
                                    stream: { ControlsRequests.screenStream($0) },
                                    connecting: "Connecting to your Mac…", none: "No picture from your Mac yet.",
                                    stopped: "The picture stopped.", unavailable: "The picture isn't available.")
}

/// Asks the Mac whether a task runs, every few seconds while the chat is up, and keeps the picture's feed running for
/// exactly as long as one does.
@MainActor
final class TaskWatch: ObservableObject {
    /// How often the open chat asks. A task takes a few seconds to start, so the strip shows within one step.
    static let every: Duration = .seconds(3)

    @Published private(set) var status: ScreenStatus?
    let feed = ObsbotFeed(source: .task)
    private var loop: Task<Void, Never>?

    var running: Bool { status?.running == true }

    func start(_ client: WorkClient) {
        guard loop == nil else { return }
        loop = Task { @MainActor [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                let now = await client.screenStatus()
                guard !Task.isCancelled else { return }
                if now != self.status { self.status = now }
                if now?.running == true { self.feed.start(client) } else { self.feed.stop() }
                try? await Task.sleep(for: Self.every)
            }
        }
    }

    func stop() {
        loop?.cancel()
        loop = nil
        feed.stop()
        if status != nil { status = nil }
    }
}

/// The strip above the composer: the live picture, small, and what it is. A tap opens it large.
struct TaskPreviewStrip: View {
    @ObservedObject var watch: TaskWatch
    @State private var large = false

    var body: some View {
        if let status = watch.status, status.running {
            Button { large = true } label: {
                HStack(spacing: 12) {
                    TaskPicture(feed: watch.feed)
                        .frame(width: 112, height: 70)
                        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(Color.eveEdge))
                    VStack(alignment: .leading, spacing: 3) {
                        HStack(spacing: 6) {
                            Circle().fill(.red).frame(width: 7, height: 7)
                            Text("Live").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                        }
                        Text(status.title).font(.subheadline).foregroundStyle(.primary).lineLimit(2)
                    }
                    Spacer(minLength: 0)
                    Image(systemName: "arrow.up.left.and.arrow.down.right")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(.secondary)
                }
                .padding(8)
                .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color.eveFill))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(Color.eveEdge))
                .contentShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            }
            .buttonStyle(.plain)
            .padding(.horizontal, 12)
            .padding(.bottom, 6)
            .accessibilityLabel("Live picture: \(status.title)")
            .accessibilityHint("Opens the picture large")
            .fullScreenCover(isPresented: $large) { TaskPreviewLarge(watch: watch) }
        }
    }
}

/// The newest frame, fitted; until one comes, why not.
private struct TaskPicture: View {
    @ObservedObject var feed: ObsbotFeed
    var large = false

    var body: some View {
        ZStack {
            Color.black
            if let image = feed.image {
                Image(uiImage: image).resizable().interpolation(.medium).scaledToFit()
            } else if large {
                Text(feed.problem ?? "").font(.subheadline).foregroundStyle(.white.opacity(0.8))
                    .multilineTextAlignment(.center).padding(24)
            } else {
                ProgressView().tint(.white)
            }
        }
        .accessibilityHidden(true)
    }
}

/// The picture large, on black. It closes itself when the task ends.
private struct TaskPreviewLarge: View {
    @ObservedObject var watch: TaskWatch
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        ZStack(alignment: .top) {
            Color.black.ignoresSafeArea()
            TaskPicture(feed: watch.feed, large: true)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            HStack(spacing: 8) {
                Circle().fill(.red).frame(width: 8, height: 8)
                Text(watch.status?.title ?? "The task has ended")
                    .font(.subheadline.weight(.medium)).foregroundStyle(.white).lineLimit(1)
                Spacer(minLength: 8)
                Button { dismiss() } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(.white)
                        .frame(width: 44, height: 44)
                        .background(Circle().fill(.white.opacity(0.16)))
                }
                .accessibilityLabel("Close")
            }
            .padding(.horizontal, 16)
            .padding(.top, 8)
        }
        .statusBarHidden()
        .onChange(of: watch.running) { _, running in if !running { dismiss() } }
    }
}
