// SPDX-License-Identifier: GPL-3.0-or-later
//
// The summaries of the rides on the phone, kept so the Rides tab and the
// totals need not read every FIT file at each launch. One JSON file; an
// entry is valid while its ride file keeps its size and modification time
// (a ride the C706 changed is written again, so its entry is worked out
// again). Nothing here leaves the phone.
import Foundation

public actor SummaryCache {
    /// Bump when the summary's computation changes: older entries are redone.
    public static let version = 1

    struct Entry: Codable {
        var size: Int
        var modified: Double
        var summary: RideSummary
    }

    struct State: Codable {
        var v: Int
        var rides: [String: Entry]
    }

    private let url: URL
    private var state: State
    private var dirty = false

    public init(url: URL) {
        self.url = url
        if let d = try? Data(contentsOf: url), let s = try? JSONDecoder().decode(State.self, from: d),
           s.v == SummaryCache.version {
            state = s
        } else {
            state = State(v: SummaryCache.version, rides: [:])
        }
    }

    private static func stamp(_ file: URL) -> (Int, Double)? {
        guard let a = try? FileManager.default.attributesOfItem(atPath: file.path),
              let size = (a[.size] as? NSNumber)?.intValue else { return nil }
        let mod = (a[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0
        return (size, mod)
    }

    /// The summary of the ride stored at `file` under the cache key `id`
    /// (`ride`: the ride's own id, YYYYMMDD-HHMMSS, which gives its UTC
    /// offset when the file does not), read from the file when the cache has
    /// none for it as it is now; nil when it cannot be read.
    public func summary(id: String, ride: String, file: URL) -> RideSummary? {
        guard let (size, mod) = SummaryCache.stamp(file) else { return nil }
        if let e = state.rides[id], e.size == size, e.modified == mod { return e.summary }
        guard let data = try? Data(contentsOf: file), let r = try? RideFile(data: data, id: ride) else { return nil }
        state.rides[id] = Entry(size: size, modified: mod, summary: r.summary)
        dirty = true
        return r.summary
    }

    /// The cached summary without reading the file (nil if none or stale).
    public func cached(id: String, file: URL) -> RideSummary? {
        guard let (size, mod) = SummaryCache.stamp(file), let e = state.rides[id], e.size == size,
              e.modified == mod else { return nil }
        return e.summary
    }

    public func forget(_ id: String) {
        if state.rides.removeValue(forKey: id) != nil { dirty = true }
    }

    /// Drops entries of rides not in `ids`.
    public func keep(only ids: Set<String>) {
        for k in state.rides.keys where !ids.contains(k) {
            state.rides.removeValue(forKey: k)
            dirty = true
        }
    }

    /// Writes the cache when it changed (atomically).
    public func save() {
        guard dirty, let d = try? JSONEncoder().encode(state) else { return }
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        if (try? d.write(to: url, options: .atomic)) != nil { dirty = false }
    }
}
