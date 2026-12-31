// SPDX-License-Identifier: GPL-3.0-or-later
//
// Routes waiting to go to the device: files from the share extension, the
// document picker, "Open in" or a route link, and links kept as they are (a
// Strava route link waits for the app's "Load from Strava", which uses
// strava.com's web export, decision 261229-205643-103; the Strava API client
// is deferred, 261228-181031-09). Shared between the app and its share extension through
// the App Group container, so the layout avoids a shared index that two
// processes would write:
//
//   <dir>/<uuid>.json      one RouteItem per entry (written atomically)
//   <dir>/<uuid>.<fmt>     the file's bytes (file entries only)
//
// The extension only creates entries; the app updates and removes them.
import C706Protocol
import Foundation

public struct RouteItem: Codable, Sendable, Equatable, Identifiable {
    public enum Kind: String, Codable, Sendable {
        case file
        case link
    }

    public enum State: String, Codable, Sendable {
        /// Waiting for the device.
        case waiting
        /// Sent and committed; the device is converting it.
        case converting
        /// On the device as `route`.
        case sent
        /// The device already had it (as `route`).
        case alreadyThere
        /// The device refused it or could not convert it (`error`).
        case failed
        /// A link: needs a GPX or FIT file first (`RouteInbox.stravaGuidance`).
        case needsFile
    }

    public var id: String
    public var kind: Kind
    /// The file name (files) or the link as text (links).
    public var name: String
    public var fmt: String?
    public var url: String?
    public var size: Int
    public var added: Date
    public var state: State
    public var route: String?
    public var error: String?
    public var updated: Date?

    public var isPending: Bool { kind == .file && (state == .waiting || state == .converting) }
}

public enum RouteInboxError: Error, Equatable {
    /// Not a GPX, FIT or C7R file.
    case notARoute(String)
    case tooLarge(Int)
    case empty
}

public struct RouteInbox: Sendable {
    public let dir: URL

    /// The note on a kept Strava route link.
    public static let stravaGuidance =
        "Tap Load from Strava to fetch the route's GPX from strava.com, or use Export GPX in Strava and share the file to C706."
    /// What the share extension says after keeping a Strava route link.
    public static let stravaLinkKept =
        "Strava route link kept. Open C706 and tap Load from Strava on it to fetch the route's GPX."
    /// The note on any other kept link.
    public static let linkNote = "Links cannot be sent to the C706 yet. Share a GPX or FIT file instead."

    public init(dir: URL) throws {
        self.dir = dir
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }

    /// Adds a route file. The format comes from the name's extension, else
    /// from the first bytes.
    @discardableResult
    public func addFile(data: Data, name: String, now: Date = Date()) throws -> RouteItem {
        guard !data.isEmpty else { throw RouteInboxError.empty }
        guard data.count <= RouteLimits.maxSize else { throw RouteInboxError.tooLarge(data.count) }
        guard let fmt = RouteLimits.format(ofName: name) ?? RouteLimits.format(sniffing: data) else {
            throw RouteInboxError.notARoute(name)
        }
        let id = UUID().uuidString.lowercased()
        let item = RouteItem(id: id, kind: .file, name: RouteLimits.deviceName(name, format: fmt), fmt: fmt, url: nil,
                             size: data.count, added: now, state: .waiting, route: nil, error: nil, updated: now)
        try data.write(to: payloadURL(item), options: .atomic)
        try write(item)
        return item
    }

    /// Keeps a route link. Strava route links get the "Load from Strava"
    /// note; other links are kept with a plain note.
    @discardableResult
    public func addLink(_ url: URL, now: Date = Date()) throws -> RouteItem {
        let id = UUID().uuidString.lowercased()
        let note = RouteInbox.isStravaRoute(url) ? RouteInbox.stravaGuidance : RouteInbox.linkNote
        let item = RouteItem(id: id, kind: .link, name: url.absoluteString, fmt: nil, url: url.absoluteString,
                             size: 0, added: now, state: .needsFile, route: nil, error: note, updated: now)
        try write(item)
        return item
    }

    /// strava.com/routes/<id> (also www., the app's share links and
    /// strava.app.link short links, which open the same route).
    public static func isStravaRoute(_ url: URL) -> Bool {
        guard let host = url.host?.lowercased() else { return false }
        if host == "strava.app.link" { return true }
        guard host == "strava.com" || host.hasSuffix(".strava.com") else { return false }
        return url.path.lowercased().contains("/routes/")
    }

    /// A kept link the app can load through strava.com (a route link or a
    /// Strava short link).
    public static func isStravaLink(_ item: RouteItem) -> Bool {
        guard item.kind == .link, let s = item.url, let url = URL(string: s) else { return false }
        return isStravaRoute(url)
    }

    /// A file that took the place of a kept link (loaded from it): the file
    /// entry is added, then the link entry removed.
    @discardableResult
    public func replaceLink(_ linkID: String, data: Data, name: String, now: Date = Date()) throws -> RouteItem {
        let item = try addFile(data: data, name: name, now: now)
        remove(linkID)
        return item
    }

    /// All entries, oldest first. Unreadable entries are skipped.
    public func items() -> [RouteItem] {
        let names = (try? FileManager.default.contentsOfDirectory(atPath: dir.path)) ?? []
        let dec = JSONDecoder()
        dec.dateDecodingStrategy = .secondsSince1970
        var out: [RouteItem] = []
        for n in names where n.hasSuffix(".json") {
            guard let d = try? Data(contentsOf: dir.appendingPathComponent(n)),
                  let item = try? dec.decode(RouteItem.self, from: d) else { continue }
            out.append(item)
        }
        return out.sorted { ($0.added, $0.id) < ($1.added, $1.id) }
    }

    public func pending() -> [RouteItem] { items().filter(\.isPending) }

    public func data(of item: RouteItem) throws -> Data {
        try Data(contentsOf: payloadURL(item))
    }

    public func update(_ item: RouteItem) throws {
        try write(item)
    }

    /// Forgets an entry and its file.
    public func remove(_ id: String) {
        for n in (try? FileManager.default.contentsOfDirectory(atPath: dir.path)) ?? [] where n.hasPrefix(id + ".") {
            try? FileManager.default.removeItem(at: dir.appendingPathComponent(n))
        }
    }

    /// Drops the bytes of entries that are done (sent or already there):
    /// the device holds the route; the entry stays as history.
    public func dropSentFiles() {
        for item in items() where item.state == .sent || item.state == .alreadyThere {
            try? FileManager.default.removeItem(at: payloadURL(item))
        }
    }

    func payloadURL(_ item: RouteItem) -> URL {
        dir.appendingPathComponent("\(item.id).\(item.fmt ?? "bin")")
    }

    private func write(_ item: RouteItem) throws {
        let enc = JSONEncoder()
        enc.dateEncodingStrategy = .secondsSince1970
        enc.outputFormatting = [.sortedKeys]
        try enc.encode(item).write(to: dir.appendingPathComponent("\(item.id).json"), options: .atomic)
    }
}
