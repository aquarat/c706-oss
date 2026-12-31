// SPDX-License-Identifier: GPL-3.0-or-later
//
// The persistent Strava upload queue. Its state is each ride's StravaState in
// the RideStore index, so it survives app restarts and background kills.
// `process()` works through the rides that are due, oldest first:
//
//   created            -> uploaded (activity id kept for the link)
//   duplicate          -> duplicate (the existing activity, when Strava names it)
//   still processing   -> processing; polled again in 2 minutes, never re-uploaded
//   rejected file      -> failed; only "Upload again" retries
//   rate limited       -> waits until Strava's window resets; stops the run
//   not connected      -> waits for Strava to be connected; stops the run
//   network / 5xx      -> retried with backoff (1, 5, 15, 60 min, 3 h, 6 h); stops the run
import Foundation
import Strava

/// What the queue needs from Strava; StravaClient conforms below. Errors are
/// StravaError.
public protocol RideUploader: Sendable {
    func uploadRide(fit: Data, filename: String, externalID: String) async throws -> UploadOutcome
    func pollUpload(id: Int64) async throws -> UploadOutcome
}

extension StravaClient: RideUploader {
    public func uploadRide(fit: Data, filename: String, externalID: String) async throws -> UploadOutcome {
        try await uploadAndWait(fit: fit, filename: filename, externalID: externalID, maxWait: 60)
    }

    public func pollUpload(id: Int64) async throws -> UploadOutcome {
        try await waitForUpload(UploadStatus(id: id), maxWait: 20)
    }
}

public actor UploadQueue {
    let store: RideStore
    private var uploader: RideUploader?
    let now: @Sendable () -> Date
    private var running = false
    private var again = false

    static let backoff: [Double] = [60, 300, 900, 3600, 3 * 3600, 6 * 3600]
    static let pollAgain: Double = 120

    public init(store: RideStore, uploader: RideUploader?, now: @escaping @Sendable () -> Date = { Date() }) {
        self.store = store
        self.uploader = uploader
        self.now = now
    }

    /// Nil when Strava is not connected or not configured.
    public func setUploader(_ u: RideUploader?) {
        uploader = u
    }

    /// When the next waiting ride is due, or nil when none waits (for
    /// scheduling a background refresh).
    public func nextDue() async -> Date? {
        await store.records().filter { $0.strava.isPending }.map { $0.strava.nextAttempt ?? .distantPast }.min()
    }

    /// "Upload again": queue the ride afresh, whatever happened before.
    public func retry(_ id: String) async throws {
        let t = now()
        try await store.setStrava(id, StravaState(status: .waiting, updated: t))
    }

    /// Works through the due rides. Concurrent calls coalesce into one run
    /// plus one more pass.
    public func process() async {
        if running {
            again = true
            return
        }
        running = true
        defer { running = false }
        repeat {
            again = false
            await pass()
        } while again
    }

    // Not built (the Strava client is deferred, 261228-181031-09): the rule
    // for rides merged on the device (link-protocol.md 3.5, "Merged rides";
    // decision 261230-160000-152) belongs here, before a ride is uploaded:
    //   - a ride that was merged away (`isMergedAway`) is not uploaded;
    //   - before a merged ride (`parts`) goes up, check whether one of its
    //     parts was uploaded already (`store.parts(of:)`, status uploaded,
    //     duplicate or processing) and ask the rider first: Strava would
    //     otherwise hold the part and the whole.
    // Also not built: rides whose type was changed on the device
    // (link-protocol.md 3.5, "Changed rides"; decision 261230-182200-162).
    // The sync replaces the file (`RideStore.replace`, `SyncReport.replaced`)
    // and keeps the Strava state:
    //   - a changed ride that is still waiting goes up with the new file, which
    //     carries the new type (Strava reads sport and sub_sport from the
    //     session); nothing else is needed;
    //   - a changed ride already uploaded (status uploaded or duplicate, with
    //     `activityID`) is not uploaded again (Strava refuses a duplicate):
    //     its activity type is changed with `PUT /activities/{id}` and
    //     `sport_type` Ride, GravelRide, MountainBikeRide, EBikeRide or
    //     EMountainBikeRide by `RideRecord.type` (road, gravel, mtb, ebike,
    //     emtb), and for indoor `trainer: true` (with Ride); scope
    //     `activity:write`.
    //     Unverified against Strava.
    private func pass() async {
        let due = await store.records()
            .filter { $0.strava.isPending && ($0.strava.nextAttempt ?? .distantPast) <= now() }
            .sorted { ($0.start ?? 0, $0.ride) < ($1.start ?? 0, $1.ride) }
        for r in due {
            guard let up = uploader else {
                await set(r) { $0.lastError = "Strava is not connected." }
                return
            }
            if !(await handle(r, up)) { return }
        }
    }

    /// Returns false when the rest of the queue should wait too.
    private func handle(_ r: RideRecord, _ up: RideUploader) async -> Bool {
        let outcome: UploadOutcome
        do {
            if r.strava.status == .processing, let uid = r.strava.uploadID {
                outcome = try await up.pollUpload(id: uid)
            } else {
                let data: Data
                do {
                    data = try await store.fitData(r.id)
                } catch {
                    await set(r) { $0.status = .failed; $0.lastError = "The FIT file is missing on this phone." }
                    return true
                }
                outcome = try await up.uploadRide(fit: data, filename: r.filename, externalID: r.externalID)
            }
        } catch let e as StravaError {
            return await failed(r, e)
        } catch {
            return await failed(r, .transient(String(describing: error)))
        }
        switch outcome {
        case .created(let a):
            await set(r) { $0.status = .uploaded; $0.activityID = a; $0.lastError = nil; $0.nextAttempt = nil }
        case .duplicate(let a):
            await set(r) { $0.status = .duplicate; $0.activityID = a; $0.lastError = nil; $0.nextAttempt = nil }
        }
        return true
    }

    private func failed(_ r: RideRecord, _ e: StravaError) async -> Bool {
        let t = now()
        var goOn = false
        switch e {
        case .rateLimited(let until):
            await set(r) {
                $0.nextAttempt = until
                $0.lastError = "Strava rate limit reached. Next attempt after \(UploadQueue.clock(until))."
            }
        case .notConnected:
            await set(r) { $0.lastError = "Strava is not connected." }
        case .notConfigured:
            await set(r) { $0.lastError = "This build has no Strava credentials." }
        case .stillProcessing(let uid):
            await set(r) {
                $0.status = .processing
                $0.uploadID = uid
                $0.nextAttempt = t.addingTimeInterval(UploadQueue.pollAgain)
                $0.lastError = nil
            }
            goOn = true
        case .uploadRejected(let msg):
            await set(r) { $0.status = .failed; $0.lastError = "Strava rejected the file: \(msg)"; $0.nextAttempt = nil }
            goOn = true
        case .transient(let msg), .badResponse(let msg):
            await set(r) {
                $0.attempts += 1
                let i = min($0.attempts - 1, UploadQueue.backoff.count - 1)
                $0.nextAttempt = t.addingTimeInterval(UploadQueue.backoff[i])
                $0.lastError = "Upload failed (\(msg)). Next attempt after \(UploadQueue.clock($0.nextAttempt!))."
            }
        case .authorizationDenied, .stateMismatch:
            await set(r) { $0.lastError = "Strava is not connected." }
        }
        return goOn
    }

    private func set(_ r: RideRecord, _ change: (inout StravaState) -> Void) async {
        var st = (await store.record(r.id))?.strava ?? r.strava
        change(&st)
        st.updated = now()
        try? await store.setStrava(r.id, st)
    }

    static func clock(_ d: Date) -> String {
        let f = DateFormatter()
        f.dateFormat = "HH:mm"
        return f.string(from: d)
    }
}
