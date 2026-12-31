// SPDX-License-Identifier: GPL-3.0-or-later
//
// The destination step of a connection (docs/design/link-protocol.md 3.10,
// decision 261230-160000-151): send the place that waits (`nav.goto`), read
// the device's navigation state (`nav.status`) and its recent destinations
// (`nav.recent`). Runs after the routes on every connection and whenever a
// place is queued while connected. A place is sent once: after the device
// took it, only the rider's "Send again" sends it again.
//
// `NavText` turns the device's states and reasons into the app's words.
import C706Protocol
import Foundation

public struct DestinationReport: Sendable, Equatable {
    /// The device's `info` has no `nav`: its firmware takes no destinations.
    public var unsupported = false
    /// The entry the device took in this run.
    public var sent: String?
    /// The navigation state after the run (nil when it could not be read).
    public var status: NavStatus?
    /// The device's recent destinations (nil when they could not be read).
    public var recent: [NavPlace]?
    /// Why the run ended early or the place was not taken (plain text).
    public var problem: String?
    /// Another run was in progress; it goes round once more and its report
    /// is the one to use. This one says nothing.
    public var skipped = false

    public init() {}
}

public actor DestinationSync {
    let store: DestinationStore
    let now: @Sendable () -> Date
    private var running = false
    private var again = false

    public static let unsupported =
        "This C706's firmware does not support destinations. Update the firmware; the place stays here until then."
    public static let busy =
        "The C706 is converting a route file. The place is sent when that has finished."

    public init(store: DestinationStore, now: @escaping @Sendable () -> Date = { Date() }) {
        self.store = store
        self.now = now
    }

    /// One run on a started, authenticated session. A call while a run is
    /// in progress returns at once (`skipped`) and makes that run go round
    /// once more, so a place queued meanwhile is not left waiting.
    public func run(_ s: LinkSession) async -> DestinationReport {
        if running {
            again = true
            var r = DestinationReport()
            r.skipped = true
            return r
        }
        running = true
        defer { running = false }
        var report = await once(s)
        while again {
            again = false
            let next = await once(s)
            // what the earlier pass sent is still this run's news
            let sent = next.sent ?? report.sent
            report = next
            report.sent = sent
        }
        return report
    }

    private func once(_ s: LinkSession) async -> DestinationReport {
        var report = DestinationReport()
        do {
            let info: DeviceInfo
            if let i = await s.info { info = i } else { info = try await s.hello() }
            guard info.features.contains(NavLimits.feature) else {
                report.unsupported = true
                if var it = store.queued() {
                    it.note = DestinationSync.unsupported
                    try? store.update(it)
                }
                return report
            }
            if let item = store.queued() { try await send(item, s, &report) }
            report.status = try await s.navStatus()
            report.recent = try await s.navRecent()
            if let rows = report.recent { store.setDeviceRecent(rows) }
        } catch {
            report.problem = report.problem ?? SyncEngine.describe(error)
        }
        store.prune()
        return report
    }

    private func send(_ item: DestinationItem, _ s: LinkSession, _ report: inout DestinationReport) async throws {
        var it = item
        guard let lat = item.lat, let lon = item.lon, NavLimits.isValid(lat: lat, lon: lon) else {
            it.state = .unresolved
            it.note = "The place has no usable position."
            try? store.update(it)
            return
        }
        do {
            _ = try await s.navGoto(lat: lat, lon: lon, name: item.name)
            it.state = .sent
            it.sent = now()
            it.note = nil
            report.sent = item.id
        } catch LinkError.device("busy") {
            // A route import is converting: the place stays queued and goes
            // on the next run (the app runs again on route_added / route_failed).
            it.note = DestinationSync.busy
            report.problem = DestinationSync.busy
        } catch LinkError.device("bad request") {
            it.state = .kept
            it.note = "The C706 refused the place (bad request)."
            report.problem = it.note
        } catch LinkError.device("unknown op") {
            it.note = DestinationSync.unsupported
            report.unsupported = true
        }
        it.updated = now()
        try? store.update(it)
    }

    /// The rider's Cancel: stops a search, closes the device's preview or
    /// failure, or ends the guidance. Returns the state afterwards.
    public func cancel(_ s: LinkSession) async throws -> NavStatus {
        try await s.navCancel()
        return try await s.navStatus()
    }
}

/// The app's words for the device's navigation states and failure reasons.
public struct NavSummary: Equatable, Sendable {
    public var title: String
    public var detail: String?
    /// The device has something a Cancel would stop.
    public var canCancel: Bool

    public init(title: String, detail: String? = nil, canCancel: Bool) {
        self.title = title
        self.detail = detail
        self.canCancel = canCancel
    }
}

public enum NavText {
    /// "850 m", "7.8 km", "112 km": the units the C706 shows.
    public static func distance(_ metres: Int) -> String {
        if metres < 1000 { return "\(max(metres, 0)) m" }
        if metres < 100_000 { return String(format: "%.1f km", Double(metres) / 1000) }
        return "\(Int((Double(metres) / 1000).rounded())) km"
    }

    /// The device's `err` in plain words. A reason added after this app was
    /// written is shown as the device sent it.
    public static func reason(_ err: String?) -> String {
        switch err ?? "" {
        case "too long": return "The route is too long for the C706 to work out."
        case "no way": return "There is no way there on roads and paths open to bicycles."
        case "no road": return "There is nothing to ride on within 750 m of the place, or of the C706."
        case "hotspot": return "The C706's Wi-Fi hotspot is on. Turn the hotspot off to find a route."
        case "wifi": return "The C706 is on Wi-Fi in its Maps menu. Leave Menu > Maps on the C706 to find a route."
        case "memory": return "The C706 does not have enough free memory to find a route just now."
        case "busy": return "The C706 is converting a route file. Try again when that has finished."
        case "data": return "The C706 could not read its routing data."
        case "failed", "": return "The route search failed."
        default: return "The C706 gave the reason \"\(err ?? "")\"."
        }
    }

    public static func summary(_ st: NavStatus) -> NavSummary {
        let name = (st.name ?? "").isEmpty ? "the destination" : st.name!
        switch st.kind {
        case .idle:
            return NavSummary(title: "No destination on the C706", canCancel: false)
        case .waiting:
            return NavSummary(title: "Waiting for GPS",
                              detail: "The C706 has \(name) and starts finding a route with its first position fix.",
                              canCancel: true)
        case .searching:
            let pct = st.percent.map { " (\($0) %)" } ?? ""
            return NavSummary(title: "Finding a route\(pct)", detail: "The C706 is working out the way to \(name).",
                              canCancel: true)
        case .preview:
            let length = st.distance.map { ": " + distance($0) } ?? ""
            if st.line {
                return NavSummary(title: "Straight line ready\(length)",
                                  detail: "Check the C706: Go or Cancel. No route was searched for \(name): routing is off on the C706, or it has no routing data there.",
                                  canCancel: true)
            }
            return NavSummary(title: "Route ready\(length)", detail: "Check the C706: Go or Cancel. To \(name).",
                              canCancel: true)
        case .failed:
            return NavSummary(title: "No route to \(name)",
                              detail: reason(st.error) + " The C706 offers a straight line instead, or Cancel.",
                              canCancel: true)
        case .following:
            let left = st.left.map { ", " + distance($0) + " to go" } ?? ""
            return NavSummary(title: "Following the route to \(name)\(left)", canCancel: true)
        case .crow:
            let left = st.left.map { ", " + distance($0) + " to go" } ?? ""
            return NavSummary(title: "Straight line to \(name)\(left)",
                              detail: "The C706 shows distance and direction only, no turns.", canCancel: true)
        case .other:
            return NavSummary(title: "The C706 reports \"\(st.state)\"", detail: st.name, canCancel: true)
        }
    }

    /// The line under a place this phone holds.
    public static func itemState(_ item: DestinationItem, connected: Bool) -> String {
        switch item.state {
        case .shared: return "Finding its position"
        case .unresolved: return item.note ?? PlaceResolver.nothingFound
        case .confirm: return item.note ?? "Check the position before sending."
        case .queued: return item.note ?? (connected ? "Sending to the C706" : "Waiting for the C706 to connect")
        case .sent: return "Sent to the C706"
        case .kept: return item.note ?? "Not sent"
        }
    }
}
