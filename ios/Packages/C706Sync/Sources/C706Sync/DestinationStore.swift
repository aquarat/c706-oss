// SPDX-License-Identifier: GPL-3.0-or-later
//
// Places on their way to the C706 as destinations (decisions
// 261230-160000-150 and -151): what the share extension or the rider put in,
// the position found for it, and whether it waits for the device, was sent,
// or was only kept. In the App Group container beside the RouteInbox and
// with the same layout, so the extension and the app never write one file:
//
//   <dir>/<uuid>.json         one DestinationItem (written atomically)
//   <dir>/device-recent.json  the device's recent destinations as last read
//                             (the app only)
//
// The extension only adds entries (state `shared`); the app resolves,
// updates and removes them. Destinations are personal: they stay in this
// folder and on the C706, and are in no log.
import C706Protocol
import Foundation

public struct DestinationItem: Codable, Sendable, Equatable, Identifiable {
    public enum State: String, Codable, Sendable {
        /// As shared or typed: not looked at yet.
        case shared
        /// No position found (`note` says why). Kept for "Try again".
        case unresolved
        /// A position that is looked up or rough (`note`): waits for the
        /// rider's "Send".
        case confirm
        /// Has a position and waits for the C706. At most one entry.
        case queued
        /// The C706 took it (`sent`).
        case sent
        /// Has a position; not waiting (cancelled, or a newer one took its place).
        case kept
    }

    public var id: String
    /// What was shared or typed, as it came.
    public var raw: String
    public var name: String?
    /// 1e-7 degrees, as the link protocol sends them.
    public var lat: Int?
    public var lon: Int?
    public var state: State
    /// Plain text for the rider: why there is no position, what to check,
    /// or why the C706 has not taken it yet.
    public var note: String?
    public var source: ResolvedPlace.Source?
    public var added: Date
    public var updated: Date?
    /// When the C706 took it.
    public var sent: Date?

    public init(id: String, raw: String, name: String? = nil, lat: Int? = nil, lon: Int? = nil, state: State,
                note: String? = nil, source: ResolvedPlace.Source? = nil, added: Date, updated: Date? = nil,
                sent: Date? = nil) {
        self.id = id
        self.raw = raw
        self.name = name
        self.lat = lat
        self.lon = lon
        self.state = state
        self.note = note
        self.source = source
        self.added = added
        self.updated = updated
        self.sent = sent
    }

    public var coordinate: PlaceCoordinate? {
        guard let lat, let lon else { return nil }
        return PlaceCoordinate(latE7: lat, lonE7: lon)
    }

    /// What the lists show: the name, else the first line of what was
    /// shared, else the position.
    public var title: String {
        if let n = name, !n.isEmpty { return n }
        if let c = coordinate { return c.text }
        let first = PlaceLinks.scan(raw).name ?? raw.split(whereSeparator: \.isNewline).first.map(String.init) ?? ""
        return first.isEmpty ? "Shared place" : String(first.prefix(80))
    }

    /// Still needs the rider or the device: not history.
    public var isOpen: Bool { state == .shared || state == .unresolved || state == .confirm || state == .queued }
}

public enum DestinationStoreError: Error, Equatable {
    case empty
    case tooLong
}

public struct DestinationStore: Sendable {
    public let dir: URL
    /// The most text kept of a share (a vCard with a photo is cut down by
    /// the extension before it gets here).
    public static let maxRaw = 8 * 1024
    /// History entries kept (sent or kept places); older ones are dropped.
    public static let maxHistory = 30

    public init(dir: URL) throws {
        self.dir = dir
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }

    /// Keeps what was shared or typed, to be resolved by the app.
    @discardableResult
    public func add(raw: String, now: Date = Date()) throws -> DestinationItem {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { throw DestinationStoreError.empty }
        guard text.utf8.count <= DestinationStore.maxRaw else { throw DestinationStoreError.tooLong }
        let item = DestinationItem(id: UUID().uuidString.lowercased(), raw: text, state: .shared, added: now, updated: now)
        try write(item)
        return item
    }

    /// A place with its position (a recent destination sent again),
    /// waiting for the C706.
    @discardableResult
    public func addQueued(name: String?, lat: Int, lon: Int, now: Date = Date()) throws -> DestinationItem {
        let c = PlaceCoordinate(latE7: lat, lonE7: lon)
        let item = DestinationItem(id: UUID().uuidString.lowercased(), raw: "geo:" + (c?.text.replacingOccurrences(of: " ", with: "") ?? "0,0"),
                                   name: NavLimits.deviceName(name), lat: lat, lon: lon, state: .kept, source: .text,
                                   added: now, updated: now)
        try write(item)
        return try queue(item.id, now: now) ?? item
    }

    /// All entries, oldest first. Unreadable entries are skipped.
    public func items() -> [DestinationItem] {
        let names = (try? FileManager.default.contentsOfDirectory(atPath: dir.path)) ?? []
        let dec = JSONDecoder()
        dec.dateDecodingStrategy = .secondsSince1970
        var out: [DestinationItem] = []
        for n in names where n.hasSuffix(".json") && n != DestinationStore.recentFile {
            guard let d = try? Data(contentsOf: dir.appendingPathComponent(n)),
                  let item = try? dec.decode(DestinationItem.self, from: d) else { continue }
            out.append(item)
        }
        return out.sorted { ($0.added, $0.id) < ($1.added, $1.id) }
    }

    public func item(_ id: String) -> DestinationItem? {
        items().first { $0.id == id }
    }

    /// The entry that waits for the C706 (the newest, should there be two).
    public func queued() -> DestinationItem? {
        items().last { $0.state == .queued }
    }

    public func update(_ item: DestinationItem) throws {
        try write(item)
    }

    /// Stores what the resolver found: a place's own position is queued
    /// for the C706, a looked-up or rough one waits for the rider, and
    /// "not found" keeps the entry with its reason.
    @discardableResult
    public func apply(_ resolution: PlaceResolution, to id: String, now: Date = Date()) throws -> DestinationItem? {
        guard var it = item(id) else { return nil }
        switch resolution {
        case .notFound(let why):
            it.state = .unresolved
            it.note = why
            it.updated = now
            try write(it)
            return it
        case .found(let place):
            it.name = NavLimits.deviceName(place.name)
            it.lat = place.coordinate.latE7
            it.lon = place.coordinate.lonE7
            it.source = place.source
            it.note = place.note
            it.updated = now
            if place.needsConfirmation {
                it.state = .confirm
                try write(it)
                return it
            }
            it.state = .kept
            try write(it)
            return try queue(id, now: now)
        }
    }

    /// Makes an entry with a position the one that waits for the C706. The
    /// device holds one request at a time (a new nav.goto replaces it), so
    /// an entry that was waiting is kept as history instead.
    @discardableResult
    public func queue(_ id: String, now: Date = Date()) throws -> DestinationItem? {
        var result: DestinationItem?
        for var it in items() {
            if it.id == id {
                guard it.lat != nil, it.lon != nil else { return nil }
                it.state = .queued
                it.note = nil
                it.updated = now
                try write(it)
                result = it
            } else if it.state == .queued {
                it.state = .kept
                it.note = nil
                it.updated = now
                try write(it)
            }
        }
        return result
    }

    /// Takes an entry out of the queue; it stays in the list.
    public func cancel(_ id: String, now: Date = Date()) throws {
        guard var it = item(id), it.state == .queued else { return }
        it.state = .kept
        it.note = nil
        it.updated = now
        try write(it)
    }

    /// Back to "as shared", for another try at finding its position.
    public func retry(_ id: String, now: Date = Date()) throws {
        guard var it = item(id), it.state == .unresolved || it.state == .confirm else { return }
        it.state = .shared
        it.note = nil
        it.updated = now
        try write(it)
    }

    public func remove(_ id: String) {
        try? FileManager.default.removeItem(at: dir.appendingPathComponent("\(id).json"))
    }

    /// Drops the oldest history entries past `maxHistory`.
    public func prune() {
        let history = items().filter { !$0.isOpen }.sorted { ($0.updated ?? $0.added) > ($1.updated ?? $1.added) }
        for it in history.dropFirst(DestinationStore.maxHistory) { remove(it.id) }
    }

    // MARK: The device's recent destinations, as last read

    static let recentFile = "device-recent.json"

    public func deviceRecent() -> [NavPlace] {
        guard let d = try? Data(contentsOf: dir.appendingPathComponent(DestinationStore.recentFile)),
              let rows = try? JSONDecoder().decode([NavPlace].self, from: d) else { return [] }
        return rows
    }

    public func setDeviceRecent(_ rows: [NavPlace]) {
        let enc = JSONEncoder()
        enc.outputFormatting = [.sortedKeys]
        guard let d = try? enc.encode(rows) else { return }
        try? d.write(to: dir.appendingPathComponent(DestinationStore.recentFile), options: .atomic)
    }

    private func write(_ item: DestinationItem) throws {
        let enc = JSONEncoder()
        enc.dateEncodingStrategy = .secondsSince1970
        enc.outputFormatting = [.sortedKeys]
        try enc.encode(item).write(to: dir.appendingPathComponent("\(item.id).json"), options: .atomic)
    }
}

/// One row of the "Recent" list: the device's recent destinations merged
/// with what this phone sent or kept.
public struct RecentDestination: Equatable, Sendable, Identifiable {
    public var name: String
    public var lat: Int
    public var lon: Int
    /// When guidance last started there (the device), or when the phone
    /// sent or kept it; nil when neither is known.
    public var when: Date?
    /// The rider started guidance there on the C706 (it is in `nav.recent`).
    public var onDevice: Bool
    /// The phone's own entry for the place, if any.
    public var itemID: String?

    public var id: String { "\(lat),\(lon),\(itemID ?? "device")" }

    public init(name: String, lat: Int, lon: Int, when: Date?, onDevice: Bool, itemID: String?) {
        self.name = name
        self.lat = lat
        self.lon = lon
        self.when = when
        self.onDevice = onDevice
        self.itemID = itemID
    }
}

public enum RecentDestinations {
    /// Two entries nearer than this are one place: the rule the device uses
    /// for its own list.
    public static let samePlace = 200.0

    /// The device's rows first as they are (each at most once), with the
    /// phone's entry for the same place (within 200 m) folded in; then the
    /// phone's places the device does not list (sent but never started, or
    /// only kept), the newest of each place. Newest first; rows without a
    /// time last.
    public static func merge(device: [NavPlace], phone: [DestinationItem], limit: Int = 20) -> [RecentDestination] {
        var rows: [RecentDestination] = []
        var places: [PlaceCoordinate?] = []
        for p in device {
            let c = PlaceCoordinate(latE7: p.lat, lonE7: p.lon)
            if let c, places.contains(where: { $0.map { $0.distance(to: c) < samePlace } ?? false }) { continue }
            rows.append(RecentDestination(name: p.name.isEmpty ? "Map point" : p.name, lat: p.lat, lon: p.lon,
                                          when: p.time > 0 ? Date(timeIntervalSince1970: TimeInterval(p.time)) : nil,
                                          onDevice: true, itemID: nil))
            places.append(c)
        }
        let mine = phone.filter { ($0.state == .sent || $0.state == .kept) && $0.coordinate != nil }
            .sorted { ($0.sent ?? $0.updated ?? $0.added) > ($1.sent ?? $1.updated ?? $1.added) }
        for it in mine {
            guard let c = it.coordinate, let lat = it.lat, let lon = it.lon else { continue }
            let when = it.sent ?? it.updated ?? it.added
            if let i = places.firstIndex(where: { $0.map { $0.distance(to: c) < samePlace } ?? false }) {
                // the same place: one row, the phone's entry attached to it
                if rows[i].itemID == nil {
                    rows[i].itemID = it.id
                    rows[i].when = rows[i].when ?? when
                }
                continue
            }
            rows.append(RecentDestination(name: it.name ?? "Map point", lat: lat, lon: lon, when: when, onDevice: false,
                                          itemID: it.id))
            places.append(c)
        }
        let sorted = rows.enumerated().sorted { a, b in
            switch (a.element.when, b.element.when) {
            case let (x?, y?): return x != y ? x > y : a.offset < b.offset
            case (_?, nil): return true
            case (nil, _?): return false
            case (nil, nil): return a.offset < b.offset
            }
        }
        return Array(sorted.map(\.element).prefix(limit))
    }
}
