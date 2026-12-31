// SPDX-License-Identifier: GPL-3.0-or-later
//
// Sends the waiting route files to the device on a connection, waits for each
// conversion, and reads the device's route list (docs/design/link-protocol.md
// 3.9). Runs after the ride sync on every connection and when a file is
// added while connected. A dropped link leaves an entry waiting; the next
// connection resumes the upload where the device kept it.
import C706Protocol
import Foundation

public struct RouteSyncReport: Sendable, Equatable {
    /// Item id -> route id on the device.
    public var sent: [String: String] = [:]
    /// Item id -> plain-text reason.
    public var failed: [String: String] = [:]
    /// The device's routes after the run (nil when they could not be read).
    public var deviceRoutes: [RouteRow]?
    /// The error that ended the run early, if any (plain text for the UI).
    public var stoppedBy: String?
}

public struct RouteSyncProgress: Sendable, Equatable {
    public var name: String
    public var sent: Int
    public var total: Int
    /// The device is converting the file (after the last byte).
    public var converting: Bool
}

public actor RouteSync {
    let inbox: RouteInbox
    let jobTimeout: Double
    let poll: Double
    let now: @Sendable () -> Date
    private var running = false
    private var progressHandler: (@Sendable (RouteSyncProgress?) -> Void)?

    public init(inbox: RouteInbox, jobTimeout: Double = 300, poll: Double = 1,
                now: @escaping @Sendable () -> Date = { Date() }) {
        self.inbox = inbox
        self.jobTimeout = jobTimeout
        self.poll = poll
        self.now = now
    }

    public func setProgressHandler(_ f: (@Sendable (RouteSyncProgress?) -> Void)?) {
        progressHandler = f
    }

    /// Sends every waiting file, then lists the device's routes. The session
    /// must be authenticated (BLE: encrypted; TCP: SyncEngine did it).
    public func run(_ s: LinkSession) async -> RouteSyncReport {
        var report = RouteSyncReport()
        if running {
            report.stoppedBy = "Routes are already being sent."
            return report
        }
        running = true
        defer {
            running = false
            progressHandler?(nil)
        }
        do {
            let info: DeviceInfo
            if let i = await s.info { info = i } else { info = try await s.hello() }
            guard info.features.contains("routes") else {
                report.stoppedBy = "The C706's firmware does not take routes yet. Update it."
                return report
            }
            for item in inbox.pending() {
                try await send(item, s, &report)
            }
            report.deviceRoutes = try await s.listRoutes()
        } catch {
            report.stoppedBy = RouteSync.describe(error)
        }
        inbox.dropSentFiles()
        return report
    }

    private func send(_ item: RouteItem, _ s: LinkSession, _ report: inout RouteSyncReport) async throws {
        var it = item
        let data: Data
        do {
            data = try inbox.data(of: item)
        } catch {
            it.state = .failed
            it.error = "The file is missing on this phone."
            try? inbox.update(it)
            report.failed[item.id] = it.error
            return
        }
        let handler = progressHandler
        let name = item.name
        do {
            let r = try await s.putRoute(data, name: item.name, fmt: item.fmt) { sent, total in
                handler?(RouteSyncProgress(name: name, sent: sent, total: total, converting: false))
            }
            switch r {
            case .alreadyOnDevice(let rid):
                // Converting when the link dropped last time: it finished.
                it.state = item.state == .converting ? .sent : .alreadyThere
                it.route = rid
                it.error = nil
            case .committed:
                it.state = .converting
                it.updated = now()
                try? inbox.update(it)
                handler?(RouteSyncProgress(name: name, sent: data.count, total: data.count, converting: true))
                let job = try await s.waitForRouteJob(timeout: jobTimeout, poll: poll)
                if job.state == .done, let rid = job.route {
                    it.state = .sent
                    it.route = rid
                    it.error = nil
                } else {
                    it.state = .failed
                    it.error = "The C706 could not use this file: \(job.error ?? "no reason given")."
                }
            }
        } catch LinkError.device(let err) where RouteSync.refusals[err] != nil {
            it.state = .failed
            it.error = RouteSync.refusals[err]
        } catch LinkError.device("busy") {
            // Another conversion runs on the device (USB copy, Wi-Fi): wait for
            // it, the file stays waiting for the next run.
            _ = try? await s.waitForRouteJob(timeout: jobTimeout, poll: poll)
            return
        }
        it.updated = now()
        try? inbox.update(it)
        if it.state == .failed { report.failed[item.id] = it.error } else if let r = it.route { report.sent[item.id] = r }
    }

    /// Device errors that end an item (the rest end the run and keep it waiting).
    static let refusals: [String: String] = [
        "bad format": "The C706 takes GPX, FIT and C7R files only.",
        "too large": "The file is larger than the C706 takes (16 MB).",
        "no space": "The C706's storage is full. Delete rides or routes on it.",
        "no storage": "The C706 has no storage mounted.",
        "bad request": "The C706 refused the request.",
    ]

    public static func describe(_ error: Error) -> String {
        switch error {
        case LinkError.uploadInterrupted(let r):
            return "Sending the route stopped (\(r)). It resumes on the next connection."
        case LinkError.timeout("route.job"):
            return "The C706 is still converting the route. It shows up on the device when done."
        default:
            return SyncEngine.describe(error)
        }
    }
}
