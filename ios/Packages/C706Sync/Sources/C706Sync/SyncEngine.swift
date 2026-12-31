// SPDX-License-Identifier: GPL-3.0-or-later
//
// What happens on every connection to the device:
//
//   info (protocol check) -> [TCP: auth] -> time.set -> profile.get
//   -> ride.list unsynced -> for each ride: ride.get (resuming a .part file)
//   -> store -> ride.ack -> ride.list (all) -> changed rides fetched again
//   -> Strava queue
//
// Changed rides (link-protocol.md 3.5, decision 261230-182200-162): the
// rider can change a finished ride's type on the device, which rewrites the
// file (same id and size, other bytes). The device keeps `synced` and marks
// the row `changed: true` until a `ride.ack` with the new CRC-32. After the
// unsynced rides, one full `ride.list`: a ride this phone holds is fetched
// again from 0 (never resuming a `.fit.part` of the old bytes), its file
// replaced and acknowledged with the CRC-32 when its row says `changed`, or
// when the row's `type` differs from the stored one (the device's index is a
// cache and can lose `changed`). A stored ride without a type (downloaded
// before types were kept) is checked with `ride.ack` and its CRC-32 first:
// the device answers `crc mismatch` only when its file is another. The
// `ride_changed` event while connected goes through `rideChanged`. An ABORT
// with the reason `changed` during a transfer drops the bytes and starts the
// ride again from 0 (at most 3 times). Parts merged away are not fetched.
//
// `profile.get` (the rider's units, clock and zones) is read once per
// connection after time.set and kept per device by the store; a device
// without the op answers `unknown op`, and no failure there ends the sync.
//
// A row with `parts` is a ride merged on the device: it is fetched like any
// ride, and the store marks the parts this phone holds as replaced by it
// (decision 261230-160000-152). A row with `gaps` is kept with that flag.
//
// A ride is acknowledged on the device once its file is stored on the phone
// (CRC checked, written atomically), not after the Strava upload: the
// phone's queue then owns the upload, and a ride Strava refuses is still
// safe on the phone. Decision record 261228-133310-34-ride-ack-after-phone-store.
import C706Protocol
import C706Rides
import Foundation

public struct SyncProgress: Sendable, Equatable {
    public var ride: String
    public var received: Int
    public var total: Int
    /// 1-based position in this sync's list, and the list's length.
    public var index: Int
    public var count: Int
    /// The ride was changed on the device and is downloaded again.
    public var changed = false
}

/// A ride whose file this phone replaced because it was changed on the
/// device (its type).
public struct ChangedRide: Sendable, Equatable {
    /// `RideRecord.id` (device folder / ride id): drop anything cached for it.
    public var id: String
    public var ride: String
    /// The new type (`RideRow.type`), nil when the device did not say.
    public var type: String?
    /// The type the phone had before, nil when unknown.
    public var previousType: String?

    public init(id: String, ride: String, type: String?, previousType: String?) {
        self.id = id
        self.ride = ride
        self.type = type
        self.previousType = previousType
    }

    /// "Ride type changed on the C706: E-bike."
    public var message: String { SyncText.rideChanged(type: type) }
}

public struct SyncReport: Sendable, Equatable {
    public var device: DeviceInfo?
    public var timeSet = false
    public var downloaded: [String] = []
    public var acknowledged: [String] = []
    public var skipped: [String: String] = [:]
    /// Rides changed on the device whose file was fetched again and replaced
    /// in this sync, in the order done.
    public var replaced: [ChangedRide] = []
    /// `profile.get` answered and the profile was stored.
    public var profileRead = false
    /// The profile read in this sync; nil when not read (a device without
    /// `profile.get`, or the request failed).
    public var profile: DeviceProfile?
    /// The device answered `profile.get` with `unknown op`: its firmware
    /// does not send its profile.
    public var profileUnsupported = false
    /// The error that ended the sync early, if any (plain text for the UI).
    public var stoppedBy: String?

    public init() {}
}

/// Errors of the sync itself (the link's are `LinkError`).
public enum SyncError: Error, Equatable, Sendable {
    /// The download of a ride changed on the device stopped (`reason` as a
    /// transfer's: `disconnected`, `timeout`, `gap`, `changed`, ...). It starts
    /// again from 0 at the next connection.
    case changedRideInterrupted(String)
}

/// The sync's words for the UI: plain, what happened and what comes next.
public enum SyncText {
    public static let notConnected = "The C706 is not connected."
    public static let alreadyRunning = "A sync is already running."

    /// "Ride type changed on the C706: E-bike."
    public static func rideChanged(type: String?) -> String {
        guard let type else { return "A ride was changed on the C706; the phone has the new file." }
        return "Ride type changed on the C706: \(RideType.label(of: type))."
    }

    /// A transfer that stopped, by the reason `LinkError.transferInterrupted` gives.
    public static func downloadStopped(_ reason: String) -> String {
        switch reason {
        case "disconnected":
            return "The download of a ride stopped: the connection dropped. It resumes at the next connection."
        case "timeout":
            return "The download of a ride stopped: the C706 sent nothing for 15 seconds. It resumes at the next connection."
        case "gap":
            return "The download of a ride stopped: parts of it were lost on the way several times. It resumes at the next connection."
        case "changed":
            return "The C706 changed a ride while it downloaded, several times. It is downloaded again at the next connection."
        case "deleted":
            return "A ride was deleted on the C706 while it downloaded."
        default:
            return "The download of a ride stopped (\(reason)). It resumes at the next connection."
        }
    }

    /// The device's `err` values (link-protocol.md 3.8).
    public static func device(_ err: String) -> String {
        switch err {
        case "mtu": return "The Bluetooth connection is too small for the C706's link (MTU). Connect again."
        case "unauthorized": return "The C706 refused the session key."
        case "not found": return "The C706 no longer has this ride."
        case "recording": return "The ride is still recording on the C706."
        case "crc mismatch": return "The C706's file of a ride differs from the phone's copy. It is downloaded again at the next connection."
        case "no storage": return "The C706's storage is not available."
        case "io": return "The C706 could not read its storage."
        case "unknown op": return "The C706's firmware does not know this request. Update the C706."
        case "bad request", "bad offset": return "The C706 refused a request from this app (\(err))."
        case "too big": return "The C706's answer did not fit the connection (too big)."
        case "busy": return "The C706 is busy. It is tried again at the next connection."
        case "internal": return "The C706 had an internal error."
        default: return "The C706 answered: \(err)."
        }
    }

    /// Plain text for any error of a sync, a route upload or a destination.
    public static func describe(_ error: Error) -> String {
        switch error {
        case LinkError.device(let e): return device(e)
        case LinkError.timeout: return "The C706 did not answer in time."
        case LinkError.disconnected: return "The connection to the C706 dropped."
        case LinkError.unsupportedProtocol(let p):
            return "The C706 uses link protocol \(p); this app knows 0. Update the app."
        case LinkError.authFailed: return "The C706 did not prove it holds the session key."
        case LinkError.transferInterrupted(_, let r): return downloadStopped(r)
        case LinkError.crcMismatch:
            return "A ride arrived damaged twice. It is downloaded again at the next connection."
        case LinkError.malformed: return "The C706 sent an answer this app cannot read. Update the app or the C706."
        case LinkError.uploadInterrupted(let r): return "Sending a file to the C706 stopped (\(r)). It resumes at the next connection."
        case SyncError.changedRideInterrupted(let r):
            switch r {
            case "disconnected":
                return "The download of a changed ride stopped: the connection dropped. It is downloaded again at the next connection."
            case "timeout":
                return "The download of a changed ride stopped: the C706 sent nothing for 15 seconds. It is downloaded again at the next connection."
            default: return downloadStopped(r)
            }
        case is RideStoreError, is CocoaError:
            return "A ride could not be saved on this phone. Check the free storage; it is downloaded again at the next connection."
        default: return "The sync stopped: \(error.localizedDescription)"
        }
    }
}

public actor SyncEngine {
    let store: RideStore
    let queue: UploadQueue?
    let now: @Sendable () -> Date
    let timeZone: @Sendable () -> TimeZone
    private var progressHandler: (@Sendable (SyncProgress?) -> Void)?
    private var running = false
    /// Rides named by `ride_changed` while a sync ran: done at its end.
    private var pendingChanged: [(ride: String, type: String?)] = []
    /// How often a transfer that the device ends with ABORT `changed` is
    /// started again from 0.
    static let changedRetries = 3
    /// A transfer ended with ABORT `changed` in this run: the rows read
    /// before it may name the old type, so the list is checked once more.
    private var sawChangedAbort = false

    public init(store: RideStore, queue: UploadQueue?, now: @escaping @Sendable () -> Date = { Date() },
                timeZone: @escaping @Sendable () -> TimeZone = { TimeZone.current }) {
        self.store = store
        self.queue = queue
        self.now = now
        self.timeZone = timeZone
    }

    public func setProgressHandler(_ f: (@Sendable (SyncProgress?) -> Void)?) {
        progressHandler = f
    }

    /// One full sync on a started session. For TCP pass the session key.
    public func sync(_ s: LinkSession, tcpKey: [UInt8]? = nil) async -> SyncReport {
        var report = SyncReport()
        if running {
            report.stoppedBy = SyncText.alreadyRunning
            return report
        }
        running = true
        sawChangedAbort = false
        defer {
            running = false
            progressHandler?(nil)
        }
        do {
            var info = try await s.hello()
            if !info.auth, let key = tcpKey {
                try await s.authenticate(key: key)
                info = try await s.hello()
            }
            report.device = info
            try await s.setTime(now: now(), timeZone: timeZone())
            report.timeSet = true
            await readProfile(s, info: info, report: &report)
            let rows = try await s.listRides(unsynced: true)
            for (i, row) in rows.enumerated() {
                try await syncRide(s, info: info, row: row, index: i + 1, count: rows.count, report: &report)
            }
            try await changedPass(s, info: info, report: &report)
            try await drainPending(s, info: info, report: &report)
            if sawChangedAbort { try await changedPass(s, info: info, report: &report) }
        } catch {
            report.stoppedBy = SyncText.describe(error)
        }
        if let q = queue, !report.downloaded.isEmpty {
            Task { await q.process() }
        }
        return report
    }

    /// The `ride_changed` event while connected: the ride is fetched again
    /// when this phone holds it and the device's file differs from the
    /// phone's copy. During a sync the ride is done at the sync's end (the
    /// report then says nothing about it; that sync's report does).
    public func rideChanged(_ s: LinkSession, ride: String, type: String?) async -> SyncReport {
        var report = SyncReport()
        pendingChanged.removeAll { $0.ride == ride }
        pendingChanged.append((ride, type))
        if running { return report }
        running = true
        sawChangedAbort = false
        defer {
            running = false
            progressHandler?(nil)
        }
        do {
            let info: DeviceInfo
            if let i = await s.info { info = i } else { info = try await s.hello() }
            report.device = info
            try await drainPending(s, info: info, report: &report)
            if sawChangedAbort { try await changedPass(s, info: info, report: &report) }
        } catch {
            report.stoppedBy = SyncText.describe(error)
        }
        return report
    }

    private func readProfile(_ s: LinkSession, info: DeviceInfo, report: inout SyncReport) async {
        // Not part of the rides: whatever goes wrong here, the sync goes on.
        let answer: DeviceProfile??
        do { answer = .some(try await s.profile()) } catch { answer = nil }
        guard let a = answer else { return }
        guard let p = a else {
            report.profileUnsupported = true
            return
        }
        report.profile = p
        report.profileRead = (try? await store.saveProfile(p, device: info.dev, now: now())) != nil
    }

    private func syncRide(_ s: LinkSession, info: DeviceInfo, row: RideRow, index: Int, count: Int,
                          report: inout SyncReport) async throws {
        guard RideRow.isValidID(row.id) else {
            report.skipped[row.id] = "not a ride id"
            return
        }
        if let have = await store.record(device: info.dev, ride: row.id), have.size == row.size {
            // Stored before, but the ack did not reach the device.
            if !row.parts.isEmpty { _ = try? await store.markMerged(device: info.dev, parts: row.parts, into: row.id) }
            if row.gaps { try? await store.setGaps(device: info.dev, ride: row.id) }
            do {
                try await s.ackRide(row.id, crc32: have.crc32)
            } catch LinkError.device("crc mismatch") {
                // changed on the device (its type) before the ack reached it
                try await refetch(s, info: info, ride: row.id, type: row.type, verify: false, index: index,
                                  count: count, report: &report)
                return
            }
            if let t = row.type { try? await store.setType(device: info.dev, ride: row.id, type: t) }
            try? await store.setAcked(have.id)
            report.acknowledged.append(row.id)
            return
        }
        let handler = progressHandler
        var data = Data()
        var crc: UInt32 = 0
        var tries = 0
        var info2 = RideRowInfo(row)
        while true {
            let resume = await store.partial(device: info.dev, ride: row.id)
            do {
                (data, crc) = try await s.fetchRide(row.id, resume: resume.count < row.size ? resume : Data()) { got, total in
                    handler?(SyncProgress(ride: row.id, received: got, total: total, index: index, count: count))
                }
                break
            } catch LinkError.transferInterrupted(_, let reason) where reason == "changed" && tries < SyncEngine.changedRetries {
                // the bytes so far were the old file's: start again from 0;
                // the row's type is the old one (the list is checked again)
                tries += 1
                sawChangedAbort = true
                info2.type = nil
                try? await store.savePartial(device: info.dev, ride: row.id, data: Data())
            } catch LinkError.transferInterrupted(_, let reason) where reason == "deleted" {
                try? await store.savePartial(device: info.dev, ride: row.id, data: Data())
                report.skipped[row.id] = "deleted"
                return
            } catch LinkError.transferInterrupted(let partial, let reason) {
                if reason == "changed" {
                    try? await store.savePartial(device: info.dev, ride: row.id, data: Data())
                } else {
                    try? await store.savePartial(device: info.dev, ride: row.id, data: partial)
                }
                throw LinkError.transferInterrupted(partial: Data(), reason: reason)
            } catch LinkError.device(let err) where err == "recording" || err == "not found" {
                report.skipped[row.id] = err
                return
            }
        }
        let rec = try await store.add(device: info.dev, row: info2, data: data, crc32: crc, now: now())
        report.downloaded.append(row.id)
        try await s.ackRide(row.id, crc32: crc)
        try? await store.setAcked(rec.id)
        report.acknowledged.append(row.id)
    }

    /// One full `ride.list`; the rides this phone holds that the device
    /// changed are fetched again (see the file comment).
    private func changedPass(_ s: LinkSession, info: DeviceInfo, report: inout SyncReport) async throws {
        let rows = try await s.listRides()
        var todo: [RideRow] = []
        for row in rows where RideRow.isValidID(row.id) {
            guard let have = await store.record(device: info.dev, ride: row.id), !have.isMergedAway else { continue }
            if row.changed || (row.type != nil && row.type != have.type) { todo.append(row) }
        }
        for (i, row) in todo.enumerated() {
            pendingChanged.removeAll { $0.ride == row.id }
            // `ride.ack` with the stored CRC-32 first: the phone may hold the
            // file as it is now (fetched before the ack reached the device,
            // or a record from before types were kept), and that ack is what
            // clears `changed`
            try await refetch(s, info: info, ride: row.id, type: row.type, verify: true,
                              index: i + 1, count: todo.count, report: &report)
        }
    }

    private func drainPending(_ s: LinkSession, info: DeviceInfo, report: inout SyncReport) async throws {
        while !pendingChanged.isEmpty {
            let (ride, type) = pendingChanged.removeFirst()
            guard RideRow.isValidID(ride), let have = await store.record(device: info.dev, ride: ride),
                  !have.isMergedAway else { continue }
            try await refetch(s, info: info, ride: ride, type: type, verify: true, index: 1, count: 1, report: &report)
        }
    }

    /// Fetches a changed ride again from 0, replaces the stored file and
    /// acknowledges it with its CRC-32 (which clears `changed` on the
    /// device). With `verify`, first `ride.ack` with the stored CRC-32: when
    /// the device takes it, its file is the phone's and nothing is fetched.
    private func refetch(_ s: LinkSession, info: DeviceInfo, ride: String, type: String?, verify: Bool,
                         index: Int, count: Int, report: inout SyncReport) async throws {
        guard let have = await store.record(device: info.dev, ride: ride) else { return }
        if verify {
            do {
                try await s.ackRide(ride, crc32: have.crc32)
                if let type {
                    try? await store.setType(device: info.dev, ride: ride, type: type)
                    // the type of a ride replaced earlier in this run, known now
                    if let k = report.replaced.firstIndex(where: { $0.ride == ride }) { report.replaced[k].type = type }
                }
                return
            } catch LinkError.device("crc mismatch") {
                // another file: fetch it
            } catch LinkError.device(let err) where err == "not found" || err == "recording" {
                report.skipped[ride] = err
                return
            }
        }
        // never resume from bytes of the old file
        try? await store.savePartial(device: info.dev, ride: ride, data: Data())
        let handler = progressHandler
        var tries = 0
        var type = type
        while true {
            let data: Data
            let crc: UInt32
            do {
                (data, crc) = try await s.fetchRide(ride) { got, total in
                    handler?(SyncProgress(ride: ride, received: got, total: total, index: index, count: count,
                                          changed: true))
                }
            } catch LinkError.transferInterrupted(_, let reason) where reason == "changed" && tries < SyncEngine.changedRetries {
                tries += 1
                sawChangedAbort = true
                type = nil
                continue
            } catch LinkError.transferInterrupted(_, let reason) where reason == "deleted" {
                report.skipped[ride] = "deleted"
                return
            } catch LinkError.transferInterrupted(_, let reason) {
                throw SyncError.changedRideInterrupted(reason)
            } catch LinkError.device(let err) where err == "recording" || err == "not found" {
                report.skipped[ride] = err
                return
            }
            let current = await store.record(device: info.dev, ride: ride) ?? have
            if crc != current.crc32 || data.count != current.size {
                let rec = try await store.replace(device: info.dev, ride: ride, data: data, crc32: crc, type: type)
                report.replaced.removeAll { $0.id == rec.id }
                report.replaced.append(ChangedRide(id: rec.id, ride: ride, type: rec.type, previousType: current.type))
            } else if let type {
                try? await store.setType(device: info.dev, ride: ride, type: type)
            }
            do {
                try await s.ackRide(ride, crc32: crc)
            } catch LinkError.device("crc mismatch") where tries < SyncEngine.changedRetries {
                // changed once more between the transfer and the ack
                tries += 1
                sawChangedAbort = true
                type = nil
                continue
            }
            if !report.acknowledged.contains(ride) { report.acknowledged.append(ride) }
            return
        }
    }

    /// Plain text for the UI (`SyncText.describe`).
    public static func describe(_ error: Error) -> String {
        SyncText.describe(error)
    }
}
