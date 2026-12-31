// SPDX-License-Identifier: GPL-3.0-or-later
//
// The ride summaries the app shows, worked out on the phone from the FIT
// files it holds (C706Rides; docs/design/ios-app.md "Ride summary"): one
// summary per ride for the list and the totals (kept in a cache next to the
// ride index), the whole file for a ride's screen, and the units and zones
// to show them in: the connected C706's profile when the app has read it
// (`profile.get`), else the phone's region and no zones. Everything stays
// on the phone.
import C706Protocol
import C706Rides
import C706Sync
import Foundation
import SwiftUI

@MainActor
final class RideLibrary: ObservableObject {
    static let shared = RideLibrary()

    /// Summaries by RideRecord.id.
    @Published private(set) var summaries: [String: RideSummary] = [:]
    /// The units and zones of the C706's profile, nil until one was read.
    @Published private(set) var deviceUnits: RideUnits?
    @Published private(set) var zones: RideZones?
    /// The C706's firmware does not send its profile (no `profile.get`).
    @Published private(set) var profileUnsupported = false

    static let mapsKey = "c706.rides.showMaps"

    private var cache: SummaryCache?
    private var working = false
    private var again = false
    private var pending: [RideRecord] = []
    private var store: RideStore?

    var units: RideUnits { deviceUnits ?? RideUnits.from(locale: .current) }
    var unitsFromDevice: Bool { deviceUnits != nil }

    func attach(directory: URL) {
        cache = SummaryCache(url: directory.appendingPathComponent("summaries.json"))
    }

    /// The rider profile the C706 sent (`profile.get`); a key it left out
    /// falls back to the phone (units) or to no zones.
    func setProfile(_ p: DeviceProfile) {
        deviceUnits = p.units.map { RideUnits(profileUnits: $0.rawValue, clock: p.clock?.rawValue) }
        let z = RideZones(hr: p.hrZones, power: p.powerZones)
        zones = z.hr == nil && z.power == nil ? nil : z
        profileUnsupported = false
    }

    func setProfileUnsupported() {
        profileUnsupported = true
    }

    /// Works out the summaries of rides that have none (or whose file
    /// changed), a ride at a time off the main thread.
    func update(_ rides: [RideRecord], store: RideStore) {
        pending = rides
        self.store = store
        if working {
            again = true
            return
        }
        working = true
        Task {
            repeat {
                again = false
                let recs = self.pending
                guard let cache = self.cache else { break }
                let ids = Set(recs.map(\.id))
                await cache.keep(only: ids)
                var out = summaries.filter { k, _ in ids.contains(k) }
                for r in recs {
                    let url = store.fitURL(r)
                    if let s = await cache.summary(id: r.id, ride: r.ride, file: url) { out[r.id] = s }
                    if again { break }
                }
                await cache.save()
                summaries = out
            } while again
            working = false
        }
    }

    /// A ride the C706 changed (RideRecord.id): its summary is worked out
    /// again. (The cache notices the new file by itself; this makes sure.)
    func forget(id: String) {
        Task {
            await self.cache?.forget(id)
            if let s = self.store { self.update(self.pending, store: s) }
        }
    }

    /// The whole file of a ride, for its screen; nil when it cannot be read.
    nonisolated func load(_ r: RideRecord, store: RideStore) async -> RideFile? {
        let url = store.fitURL(r)
        let id = r.ride
        return await Task.detached(priority: .userInitiated) {
            guard let data = try? Data(contentsOf: url) else { return nil }
            return try? RideFile(data: data, id: id, keepMessages: false)
        }.value
    }

    /// Totals of the listed rides (merged-away parts left out by the caller).
    func totals(_ rides: [RideRecord], now: Date = Date()) -> [PeriodTotals] {
        let input = rides.compactMap { r -> TotalsRide? in
            if let s = summaries[r.id] { return TotalsRide(s) }
            // not read yet: what the device's list row said
            let start = r.start.map { Int($0) }
            return TotalsRide(id: r.ride, start: start, tz: RideCalendar.tzFromID(r.ride, start: start),
                              moving: nil, dist: r.distance,
                              ascent: nil, type: r.rideType)
        }
        let tz = TimeZone.current.secondsFromGMT(for: now) / 60
        return RideTotals.compute(input, now: Int(now.timeIntervalSince1970), tzMin: tz)
    }
}
