// SPDX-License-Identifier: GPL-3.0-or-later
import C706Protocol
import Foundation
import Strava
import XCTest
@testable import C706Sync

/// A minimal device: info, time.set, ride.list, ride.get, ride.ack, and
/// profile.get when `profile` is set; ride types and changed rides
/// (link-protocol.md 3.5 "Changed rides").
final class MiniDevice: LinkChannel, @unchecked Sendable {
    let kind = LinkKind.ble
    let incoming: AsyncStream<(LinkChan, Data)>
    private let sink: AsyncStream<(LinkChan, Data)>.Continuation
    private let lock = NSLock()
    var rides: [(id: String, data: Data, synced: Bool)] = []
    var disconnectAfterChunks: Int?
    var recording: Set<String> = []
    /// Extra keys of a ride's ride.list row (`gaps`, `parts`), by ride id.
    var extra: [String: [(String, CBOR)]] = [:]
    /// The `type` of a ride's row, by ride id.
    var types: [String: String] = [:]
    /// Rides rewritten after an acknowledgement (`changed: true`).
    var changedRides: Set<String> = []
    /// After this many chunks of a transfer of `ride`, the rider changes its
    /// type: new bytes of the same size, ABORT `changed`, `ride_changed` (once
    /// per entry).
    var retypeDuringTransfer: [(ride: String, after: Int, type: String, data: Data)] = []
    /// The `profile.get` result; nil answers `unknown op`.
    var profile: CBOR?
    /// profile.get answers this error instead.
    var profileError: String?
    /// End the link when this op arrives (it gets no answer).
    var dropOn: String?
    private var xfer = 0
    private var _sent: [CBOR] = []
    var sent: [CBOR] { lock.withLock { _sent } }

    init() { (incoming, sink) = AsyncStream<(LinkChan, Data)>.makeStream() }

    func close() async { sink.finish() }

    func emitEvent(_ m: CBOR) { sink.yield((.status, m.encoded())) }

    /// The rider changes a finished ride's type on the device.
    func retype(_ id: String, to type: String, data: Data, event: Bool = true) {
        guard let i = rides.firstIndex(where: { $0.id == id }) else { return }
        precondition(rides[i].data.count == data.count)
        rides[i].data = data
        types[id] = type
        if rides[i].synced { changedRides.insert(id) }
        if event {
            emitEvent(CBOR.object([("evt", "ride_changed"), ("ride", .text(id)), ("size", .int(data.count)),
                                   ("type", .text(type))]))
        }
    }

    func send(_ chan: LinkChan, _ frame: Data, withResponse: Bool) async throws {
        let m = try CBOR.decode(frame)
        lock.withLock { _sent.append(m) }
        guard let id = m["id"] else { return }
        let op = m["op"]?.stringValue ?? ""
        if op == dropOn {
            sink.finish()
            return
        }
        func ok(_ r: [(String, CBOR)] = []) {
            let head: [(String, CBOR)] = [("id", id), ("ok", .bool(true))]
            sink.yield((.ctrl, CBOR.object(head + r).encoded()))
        }
        func fail(_ e: String) { sink.yield((.ctrl, CBOR.object([("id", id), ("ok", false), ("err", .text(e))]).encoded())) }
        switch op {
        case "info":
            ok([("proto", 0), ("fw", "0.1.0"), ("board", "sim"), ("dev", "sim"), ("bat", nil), ("free_kb", nil),
                ("frame", 182), ("rec", "stopped"), ("auth", true), ("time", nil), ("feat", ["rides"])])
        case "time.set": ok()
        case "ride.list":
            let unsynced = m["unsynced"]?.boolValue ?? false
            let rows = rides.filter { !unsynced || !$0.synced }.map { r in
                var row: [(String, CBOR)] = [("id", .text(r.id)), ("start", 1_798_452_300), ("dur", 60), ("dist", 500),
                                             ("size", .int(r.data.count)), ("synced", .bool(r.synced))]
                row += extra[r.id] ?? []
                if let t = types[r.id] { row.append(("type", .text(t))) }
                if changedRides.contains(r.id) { row.append(("changed", true)) }
                return CBOR.object(row)
            }
            ok([("rides", .array(rows))])
        case "profile.get":
            if let e = profileError { return fail(e) }
            guard let p = profile else { return fail("unknown op") }
            ok(p.mapValue?.map { ($0.key, $0.value) } ?? [])
        case "ride.get":
            let rid = m["ride"]!.stringValue!
            if recording.contains(rid) { return fail("recording") }
            guard let r = rides.first(where: { $0.id == rid }) else { return fail("not found") }
            let off = m["offset"]?.intValue ?? 0
            xfer = xfer % 255 + 1
            let x = UInt8(xfer)
            ok([("xfer", .int(xfer)), ("size", .int(r.data.count)), ("crc32", .unsigned(UInt64(CRC32.checksum(r.data)))),
                ("offset", .int(off)), ("win", 16)])
            let body = r.data[off...]
            var seq: UInt16 = 0
            var p = body.startIndex
            var n = 0
            repeat {
                if let d = disconnectAfterChunks, n == d {
                    disconnectAfterChunks = nil
                    sink.finish()
                    return
                }
                if let k = retypeDuringTransfer.firstIndex(where: { $0.ride == rid && $0.after == n }) {
                    let t = retypeDuringTransfer.remove(at: k)
                    retype(rid, to: t.type, data: t.data)
                    sink.yield((.bulk, BulkChunk(seq: seq, flags: 0x03, xfer: x, payload: Data("changed".utf8)).encoded()))
                    return
                }
                let e = min(p + 178, body.endIndex)
                sink.yield((.bulk, BulkChunk(seq: seq, flags: e == body.endIndex ? 1 : 0, xfer: x,
                                             payload: Data(body[p..<e])).encoded()))
                seq &+= 1
                n += 1
                p = e
            } while p < body.endIndex
        case "ride.ack":
            let rid = m["ride"]!.stringValue!
            guard let i = rides.firstIndex(where: { $0.id == rid }) else { return fail("not found") }
            if let c = m["crc32"]?.uintValue {
                if UInt32(c) != CRC32.checksum(rides[i].data) { return fail("crc mismatch") }
                changedRides.remove(rid)
            }
            rides[i].synced = true
            ok()
        default: fail("unknown op")
        }
    }
}

func tempDir() -> URL {
    let u = FileManager.default.temporaryDirectory.appendingPathComponent("c706-sync-\(UUID().uuidString)")
    try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)
    return u
}

func fit(_ n: Int, _ seed: Int = 1) -> Data { Data((0..<n).map { UInt8(truncatingIfNeeded: $0 * 7 + seed) }) }

let fixedNow = Date(timeIntervalSince1970: 1_798_452_300)

final class SyncEngineTests: XCTestCase {
    func session(_ d: MiniDevice) async -> LinkSession {
        let s = LinkSession(channel: d, requestTimeout: 2, transferIdleTimeout: 1)
        await s.start()
        return s
    }

    func testSyncDownloadsStoresAcksAndSurvivesRestart() async throws {
        let dir = tempDir()
        let store = try RideStore(directory: dir)
        let d = MiniDevice()
        d.rides = [("20261228-101500", fit(5000), false), ("20261228-140000", fit(300, 2), false),
                   ("20261227-090000", fit(10), true)]
        let engine = SyncEngine(store: store, queue: nil, now: { fixedNow })
        let report = await engine.sync(await session(d))
        XCTAssertNil(report.stoppedBy)
        XCTAssertTrue(report.timeSet)
        XCTAssertEqual(report.downloaded, ["20261228-101500", "20261228-140000"])
        XCTAssertEqual(report.acknowledged, report.downloaded)
        XCTAssertTrue(d.rides.allSatisfy(\.synced))
        XCTAssertEqual(d.sent.first(where: { $0["op"] == "time.set" })?["unix_ms"]?.int64Value, 1_798_452_300_000)

        let recs = await store.records()
        XCTAssertEqual(recs.count, 2)
        XCTAssertTrue(recs.allSatisfy { $0.ackedOnDevice && $0.strava.status == .waiting && $0.device == "sim" })
        let data = try await store.fitData("sim/20261228-101500")
        XCTAssertEqual(data, fit(5000))

        // A new store on the same directory (an app restart) sees the same rides.
        let reopened = try RideStore(directory: dir)
        let again = await reopened.records()
        XCTAssertEqual(again, recs)
        XCTAssertEqual(again.first?.externalID, "c706-sim-20261228-140000")
    }

    func testInterruptedDownloadResumesNextTime() async throws {
        let store = try RideStore(directory: tempDir())
        let engine = SyncEngine(store: store, queue: nil, now: { fixedNow })
        let d1 = MiniDevice()
        d1.rides = [("20261228-101500", fit(3000), false)]
        d1.disconnectAfterChunks = 6
        let r1 = await engine.sync(await session(d1))
        XCTAssertNotNil(r1.stoppedBy)
        let part = await store.partial(device: "sim", ride: "20261228-101500")
        XCTAssertEqual(part, fit(3000).prefix(6 * 178))

        let d2 = MiniDevice()
        d2.rides = d1.rides
        let r2 = await engine.sync(await session(d2))
        XCTAssertNil(r2.stoppedBy)
        XCTAssertEqual(r2.downloaded, ["20261228-101500"])
        XCTAssertEqual(d2.sent.first(where: { $0["op"] == "ride.get" })?["offset"]?.intValue, 6 * 178)
        let data = try await store.fitData("sim/20261228-101500")
        XCTAssertEqual(data, fit(3000))
        let left = await store.partial(device: "sim", ride: "20261228-101500")
        XCTAssertTrue(left.isEmpty)
    }

    func testStoredButUnackedRideIsOnlyAcked() async throws {
        let store = try RideStore(directory: tempDir())
        try await store.add(device: "sim", row: RideRowInfo(id: "20261228-101500"), data: fit(400),
                            crc32: CRC32.checksum(fit(400)), now: fixedNow)
        let d = MiniDevice()
        d.rides = [("20261228-101500", fit(400), false)]
        d.recording = ["20261228-180000"]
        d.rides.append(("20261228-180000", fit(50), false))
        let engine = SyncEngine(store: store, queue: nil, now: { fixedNow })
        let r = await engine.sync(await session(d))
        XCTAssertEqual(r.downloaded, [])
        XCTAssertEqual(r.acknowledged, ["20261228-101500"])
        XCTAssertEqual(r.skipped["20261228-180000"], "recording")
        XCTAssertNil(d.sent.first(where: { $0["op"] == "ride.get" && $0["ride"] == "20261228-101500" }))
        let rec = await store.record("sim/20261228-101500")
        XCTAssertEqual(rec?.ackedOnDevice, true)
    }

    func testMergedRideReplacesItsPartsAndGapsAreKept() async throws {
        let dir = tempDir()
        let store = try RideStore(directory: dir)
        let engine = SyncEngine(store: store, queue: nil, now: { fixedNow })
        // two parts of one outing arrive first, one of them saved with gaps
        let d1 = MiniDevice()
        d1.rides = [("20261230-071500", fit(900), false), ("20261230-093000", fit(700, 2), false),
                    ("20261229-180000", fit(300, 3), false)]
        d1.extra["20261230-093000"] = [("gaps", true)]
        _ = await engine.sync(await session(d1))
        let before = await store.records()
        XCTAssertEqual(before.map(\.ride), ["20261230-093000", "20261230-071500", "20261229-180000"])
        XCTAssertEqual(before.map(\.hasGaps), [true, false, false])
        XCTAssertTrue(before.allSatisfy { !$0.isMergedAway && $0.parts == nil })
        // a half-fetched third part that the device then merged away
        try await store.savePartial(device: "sim", ride: "20261230-110000", data: fit(40))

        // the rider merges them on the device: the parts are gone there, the
        // merged ride is new, unsynced and names them
        let d2 = MiniDevice()
        d2.rides = [("20261230-071500-1", fit(1700, 4), false)]
        d2.extra["20261230-071500-1"] = [("parts", ["20261230-071500", "20261230-093000", "20261230-110000"])]
        let r = await engine.sync(await session(d2))
        XCTAssertNil(r.stoppedBy)
        XCTAssertEqual(r.downloaded, ["20261230-071500-1"])
        let merged = await store.record("sim/20261230-071500-1")
        XCTAssertEqual(merged?.parts, ["20261230-071500", "20261230-093000", "20261230-110000"])
        XCTAssertEqual(merged?.isMergedAway, false)
        let p1 = await store.record("sim/20261230-071500")
        let p2 = await store.record("sim/20261230-093000")
        XCTAssertEqual(p1?.mergedInto, "20261230-071500-1")
        XCTAssertEqual(p2?.mergedInto, "20261230-071500-1")
        XCTAssertEqual(p2?.hasGaps, true)
        let other = await store.record("sim/20261229-180000")
        XCTAssertNil(other?.mergedInto)
        // the parts' files stay on the phone; the useless partial is gone
        let kept = try await store.fitData("sim/20261230-071500")
        XCTAssertEqual(kept, fit(900))
        let partial = await store.partial(device: "sim", ride: "20261230-110000")
        XCTAssertTrue(partial.isEmpty)
        let parts = await store.parts(of: "sim/20261230-071500-1")
        XCTAssertEqual(parts.map(\.ride), ["20261230-071500", "20261230-093000"])
        let none = await store.parts(of: "sim/20261229-180000")
        XCTAssertEqual(none, [])

        // all of it survives a restart, and an index written before the keys existed still reads
        let reopened = try RideStore(directory: dir)
        let again = await reopened.records()
        let now = await store.records()
        XCTAssertEqual(again, now)
        let old = """
        {"v":1,"rides":[{"ackedOnDevice":true,"crc32":7,"device":"sim","downloaded":"2026-12-28T10:00:00Z",
        "ride":"20261228-101500","size":5,"strava":{"attempts":0,"status":"waiting"}}]}
        """
        let oldDir = tempDir()
        try Data(old.utf8).write(to: oldDir.appendingPathComponent("index.json"))
        let legacy = await (try RideStore(directory: oldDir)).records()
        XCTAssertEqual(legacy.count, 1)
        XCTAssertFalse(legacy[0].hasGaps)
        XCTAssertFalse(legacy[0].isMergedAway)
    }

    func testStoredMergedRideMarksItsPartsWhenOnlyAcked() async throws {
        // the merged ride was stored but its ack was lost; the parts arrived
        // on the phone in between (an older sync on another connection)
        let store = try RideStore(directory: tempDir())
        try await store.add(device: "sim", row: RideRowInfo(id: "20261230-071500-1"), data: fit(400),
                            crc32: CRC32.checksum(fit(400)), now: fixedNow)
        try await store.add(device: "sim", row: RideRowInfo(id: "20261230-071500"), data: fit(100), crc32: 1, now: fixedNow)
        let d = MiniDevice()
        d.rides = [("20261230-071500-1", fit(400), false)]
        d.extra["20261230-071500-1"] = [("parts", ["20261230-071500"]), ("gaps", true)]
        let r = await SyncEngine(store: store, queue: nil, now: { fixedNow }).sync(await session(d))
        XCTAssertEqual(r.downloaded, [])
        XCTAssertEqual(r.acknowledged, ["20261230-071500-1"])
        let part = await store.record("sim/20261230-071500")
        XCTAssertEqual(part?.mergedInto, "20261230-071500-1")
        let merged = await store.record("sim/20261230-071500-1")
        XCTAssertEqual(merged?.hasGaps, true)
        // marking twice changes nothing
        let marked = try await store.markMerged(device: "sim", parts: ["20261230-071500", "../x"], into: "20261230-071500-1")
        XCTAssertEqual(marked, [])
    }

    func testBadDeviceIDBecomesSafeFolder() {
        XCTAssertEqual(RideStore.safeDevice("../x y"), "___x_y")
        XCTAssertEqual(RideStore.safeDevice(""), "device")
    }
}

/// Answers from a script, one per call.
final class ScriptedUploader: RideUploader, @unchecked Sendable {
    private let lock = NSLock()
    var results: [Result<UploadOutcome, StravaError>]
    private(set) var calls: [String] = []

    init(_ r: [Result<UploadOutcome, StravaError>]) { results = r }

    func next(_ what: String) throws -> UploadOutcome {
        let r: Result<UploadOutcome, StravaError> = lock.withLock {
            calls.append(what)
            return results.isEmpty ? .failure(.transient("no script")) : results.removeFirst()
        }
        return try r.get()
    }

    func uploadRide(fit: Data, filename: String, externalID: String) async throws -> UploadOutcome {
        try next("upload \(externalID)")
    }

    func pollUpload(id: Int64) async throws -> UploadOutcome {
        try next("poll \(id)")
    }
}

final class Clock: @unchecked Sendable {
    private let lock = NSLock()
    private var t: Date
    init(_ t: Date) { self.t = t }
    var now: Date { lock.withLock { t } }
    func advance(_ s: Double) { lock.withLock { t = t.addingTimeInterval(s) } }
}

final class UploadQueueTests: XCTestCase {
    func storeWith(_ ids: [String], dir: URL = tempDir()) async throws -> RideStore {
        let store = try RideStore(directory: dir)
        for (i, id) in ids.enumerated() {
            try await store.add(device: "sim", row: RideRowInfo(id: id, start: Int64(1_798_452_300 + i * 100)),
                                data: fit(100, i), crc32: 0, now: fixedNow)
        }
        return store
    }

    func testCreatedAndDuplicate() async throws {
        let store = try await storeWith(["20261228-101500", "20261228-140000"])
        let up = ScriptedUploader([.success(.created(activityID: 111)), .success(.duplicate(activityID: 222))])
        let q = UploadQueue(store: store, uploader: up, now: { fixedNow })
        await q.process()
        XCTAssertEqual(up.calls, ["upload c706-sim-20261228-101500", "upload c706-sim-20261228-140000"])
        let a = await store.record("sim/20261228-101500")!.strava
        let b = await store.record("sim/20261228-140000")!.strava
        XCTAssertEqual(a.status, .uploaded)
        XCTAssertEqual(a.activityID, 111)
        XCTAssertEqual(b.status, .duplicate)
        XCTAssertEqual(b.activityID, 222)
        let due = await q.nextDue()
        XCTAssertNil(due)
    }

    func testRateLimitStopsTheRunUntilTheWindowResets() async throws {
        let store = try await storeWith(["20261228-101500", "20261228-140000"])
        let until = fixedNow.addingTimeInterval(600)
        let clock = Clock(fixedNow)
        let up = ScriptedUploader([.failure(.rateLimited(until: until)),
                                   .success(.created(activityID: 1)), .success(.created(activityID: 2))])
        let q = UploadQueue(store: store, uploader: up, now: { clock.now })
        await q.process()
        XCTAssertEqual(up.calls.count, 1)
        let st = await store.record("sim/20261228-101500")!.strava
        XCTAssertEqual(st.status, .waiting)
        XCTAssertEqual(st.nextAttempt, until)
        XCTAssertTrue(st.lastError!.hasPrefix("Strava rate limit reached."))
        // Too early: only the second ride is due, and it goes.
        await q.process()
        XCTAssertEqual(up.calls.count, 2)
        clock.advance(600)
        await q.process()
        XCTAssertEqual(up.calls.count, 3)
        let all = await store.records()
        XCTAssertTrue(all.allSatisfy { $0.strava.status == .uploaded })
    }

    func testStillProcessingIsPolledNotReuploaded() async throws {
        let store = try await storeWith(["20261228-101500"])
        let clock = Clock(fixedNow)
        let up = ScriptedUploader([.failure(.stillProcessing(uploadID: 99)), .success(.created(activityID: 5))])
        let q = UploadQueue(store: store, uploader: up, now: { clock.now })
        await q.process()
        var st = await store.record("sim/20261228-101500")!.strava
        XCTAssertEqual(st.status, .processing)
        XCTAssertEqual(st.uploadID, 99)
        clock.advance(120)
        await q.process()
        XCTAssertEqual(up.calls, ["upload c706-sim-20261228-101500", "poll 99"])
        st = await store.record("sim/20261228-101500")!.strava
        XCTAssertEqual(st.status, .uploaded)
        XCTAssertEqual(st.activityID, 5)
    }

    func testTransientBacksOffAndSurvivesRestart() async throws {
        let dir = tempDir()
        let store = try await storeWith(["20261228-101500"], dir: dir)
        let clock = Clock(fixedNow)
        let up = ScriptedUploader([.failure(.transient("offline")), .failure(.transient("offline"))])
        let q = UploadQueue(store: store, uploader: up, now: { clock.now })
        await q.process()
        var st = await store.record("sim/20261228-101500")!.strava
        XCTAssertEqual(st.attempts, 1)
        XCTAssertEqual(st.nextAttempt, fixedNow.addingTimeInterval(60))
        clock.advance(60)
        await q.process()
        st = await store.record("sim/20261228-101500")!.strava
        XCTAssertEqual(st.attempts, 2)
        XCTAssertEqual(st.nextAttempt, fixedNow.addingTimeInterval(60 + 300))

        // App restart: the queue state comes back from the index.
        let reopened = try RideStore(directory: dir)
        let up2 = ScriptedUploader([.success(.created(activityID: 7))])
        let q2 = UploadQueue(store: reopened, uploader: up2, now: { clock.now })
        let due = await q2.nextDue()
        XCTAssertEqual(due, fixedNow.addingTimeInterval(360))
        clock.advance(300)
        await q2.process()
        let done = await reopened.record("sim/20261228-101500")!.strava
        XCTAssertEqual(done.status, .uploaded)
    }

    func testRejectedFailsAndUploadAgainRequeues() async throws {
        let store = try await storeWith(["20261228-101500"])
        let up = ScriptedUploader([.failure(.uploadRejected("Improperly formatted data.")),
                                   .success(.duplicate(activityID: nil))])
        let q = UploadQueue(store: store, uploader: up, now: { fixedNow })
        await q.process()
        var st = await store.record("sim/20261228-101500")!.strava
        XCTAssertEqual(st.status, .failed)
        XCTAssertEqual(st.lastError, "Strava rejected the file: Improperly formatted data.")
        await q.process()
        XCTAssertEqual(up.calls.count, 1, "failed rides wait for Upload again")
        try await q.retry("sim/20261228-101500")
        await q.process()
        st = await store.record("sim/20261228-101500")!.strava
        XCTAssertEqual(st.status, .duplicate)
        XCTAssertNil(st.activityID)
    }

    func testNotConnectedWaits() async throws {
        let store = try await storeWith(["20261228-101500"])
        let q = UploadQueue(store: store, uploader: nil, now: { fixedNow })
        await q.process()
        var st = await store.record("sim/20261228-101500")!.strava
        XCTAssertEqual(st.status, .waiting)
        XCTAssertEqual(st.lastError, "Strava is not connected.")
        let up = ScriptedUploader([.failure(.notConnected)])
        await q.setUploader(up)
        await q.process()
        st = await store.record("sim/20261228-101500")!.strava
        XCTAssertEqual(st.status, .waiting)
        XCTAssertEqual(st.attempts, 0)
    }

    func testSyncKicksTheQueue() async throws {
        let store = try RideStore(directory: tempDir())
        let up = ScriptedUploader([.success(.created(activityID: 42))])
        let q = UploadQueue(store: store, uploader: up, now: { fixedNow })
        let engine = SyncEngine(store: store, queue: q, now: { fixedNow })
        let d = MiniDevice()
        d.rides = [("20261228-101500", fit(700), false)]
        let s = LinkSession(channel: d, requestTimeout: 2)
        await s.start()
        _ = await engine.sync(s)
        for _ in 0..<50 {
            if await store.record("sim/20261228-101500")?.strava.status == .uploaded { break }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        let st = await store.record("sim/20261228-101500")!.strava
        XCTAssertEqual(st.status, .uploaded)
        XCTAssertEqual(st.activityID, 42)
    }
}
