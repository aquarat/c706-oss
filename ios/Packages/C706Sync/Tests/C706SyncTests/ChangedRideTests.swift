// SPDX-License-Identifier: GPL-3.0-or-later
//
// Rides whose type was changed on the device (link-protocol.md 3.5,
// "Changed rides"; decision 261230-182200-162), the rider's profile
// (`profile.get`) and the sync's words for the UI.
import C706Protocol
import Foundation
import XCTest
@testable import C706Sync

final class ChangedRideTests: XCTestCase {
    let id = "20261230-071500"

    func session(_ d: MiniDevice) async -> LinkSession {
        let s = LinkSession(channel: d, requestTimeout: 2, transferIdleTimeout: 1)
        await s.start()
        return s
    }

    func requests(_ d: MiniDevice, _ ride: String) -> [String] {
        d.sent.filter { $0["ride"]?.stringValue == ride }.map { m in
            let op = m["op"]!.stringValue!
            if op == "ride.get" { return m["offset"] == nil ? "get" : "get@\(m["offset"]!.intValue!)" }
            if op == "ride.ack" { return m["crc32"] == nil ? "ack" : "ack \(m["crc32"]!.uintValue!)" }
            return op
        }
    }

    /// The same device on a new connection (a device's frames have one reader).
    func reconnect(_ d: MiniDevice) -> MiniDevice {
        let n = MiniDevice()
        n.rides = d.rides
        n.types = d.types
        n.changedRides = d.changedRides
        n.profile = d.profile
        return n
    }

    /// A device with one road ride the phone downloaded and acknowledged.
    func synced(_ data: Data = fit(3000)) async throws -> (RideStore, SyncEngine, MiniDevice) {
        let store = try RideStore(directory: tempDir())
        let engine = SyncEngine(store: store, queue: nil, now: { fixedNow })
        let d = MiniDevice()
        d.rides = [(id, data, false)]
        d.types[id] = "road"
        let r = await engine.sync(await session(d))
        XCTAssertNil(r.stoppedBy)
        XCTAssertEqual(r.downloaded, [id])
        let rec = await store.record(device: "sim", ride: id)
        XCTAssertEqual(rec?.type, "road")
        return (store, engine, d)
    }

    func testChangedRowIsFetchedFromZeroAndAckedWithItsCRC() async throws {
        let (store, engine, d1) = try await synced()
        try await store.setStrava("sim/\(id)", StravaState(status: .uploaded, activityID: 77))
        // the rider makes it an e-bike ride on the device; a stale part of
        // the old bytes is on the phone (it must not be resumed)
        let new = fit(3000, 9)
        let d = MiniDevice()
        d.rides = [(id, fit(3000), true)]
        d.types = d1.types
        d.retype(id, to: "ebike", data: new, event: false)
        XCTAssertEqual(d.changedRides, [id])
        try await store.savePartial(device: "sim", ride: id, data: fit(500))

        let r = await engine.sync(await session(d))
        XCTAssertNil(r.stoppedBy)
        XCTAssertEqual(r.downloaded, [])
        XCTAssertEqual(r.replaced, [ChangedRide(id: "sim/\(id)", ride: id, type: "ebike", previousType: "road")])
        XCTAssertEqual(r.replaced.first?.message, "Ride type changed on the C706: E-bike.")
        XCTAssertEqual(requests(d, id), ["ack \(CRC32.checksum(fit(3000)))", "get", "ack \(CRC32.checksum(new))"])
        XCTAssertEqual(d.changedRides, [])
        let data = try await store.fitData("sim/\(id)")
        XCTAssertEqual(data, new)
        let rec = await store.record(device: "sim", ride: id)!
        XCTAssertEqual(rec.type, "ebike")
        XCTAssertEqual(rec.crc32, CRC32.checksum(new))
        XCTAssertEqual(rec.formerCRC32s, [CRC32.checksum(fit(3000))])
        XCTAssertEqual(rec.strava, StravaState(status: .uploaded, activityID: 77))
        let part = await store.partial(device: "sim", ride: id)
        XCTAssertTrue(part.isEmpty)

        // the next sync has nothing to do for it
        let d2 = reconnect(d)
        let again = await engine.sync(await session(d2))
        XCTAssertNil(again.stoppedBy)
        XCTAssertEqual(again.replaced, [])
        XCTAssertEqual(requests(d2, id), [])
    }

    func testTypeThatDiffersWithoutChangedIsFetched() async throws {
        let (store, engine, _) = try await synced()
        // the device rebuilt its index: `changed` is gone, the type is read from the file
        let d = MiniDevice()
        d.rides = [(id, fit(3000, 4), true)]
        d.types[id] = "gravel"
        let r = await engine.sync(await session(d))
        XCTAssertNil(r.stoppedBy)
        XCTAssertEqual(r.replaced.map(\.type), ["gravel"])
        XCTAssertEqual(r.replaced.first?.message, "Ride type changed on the C706: Gravel.")
        XCTAssertEqual(requests(d, id), ["ack \(CRC32.checksum(fit(3000)))", "get", "ack \(CRC32.checksum(fit(3000, 4)))"])
        let data = try await store.fitData("sim/\(id)")
        XCTAssertEqual(data, fit(3000, 4))
    }

    func testRecordWithoutTypeIsCheckedByAckAndAnOlderIndexReads() async throws {
        // an index written before types were kept
        let dir = tempDir()
        let crc = CRC32.checksum(fit(800))
        let old = """
        {"v":1,"rides":[{"ackedOnDevice":true,"crc32":\(crc),"device":"sim","downloaded":"2026-12-28T10:00:00Z",
        "ride":"\(id)","size":800,"strava":{"attempts":0,"status":"waiting"}},
        {"ackedOnDevice":true,"crc32":\(CRC32.checksum(fit(600, 2))),"device":"sim","downloaded":"2026-12-28T10:00:00Z",
        "ride":"20261230-120000","size":600,"strava":{"attempts":0,"status":"waiting"}}]}
        """
        try FileManager.default.createDirectory(at: dir.appendingPathComponent("sim"), withIntermediateDirectories: true)
        try Data(old.utf8).write(to: dir.appendingPathComponent("index.json"))
        try fit(800).write(to: dir.appendingPathComponent("sim/\(id).fit"))
        try fit(600, 2).write(to: dir.appendingPathComponent("sim/20261230-120000.fit"))
        let store = try RideStore(directory: dir)
        let legacy = await store.records()
        XCTAssertEqual(legacy.map(\.type), [nil, nil])
        XCTAssertEqual(legacy.map(\.formerCRC32s), [nil, nil])

        // the device lists both with a type; the first is the phone's file,
        // the second was changed while the phone did not know types
        let d = MiniDevice()
        d.rides = [(id, fit(800), true), ("20261230-120000", fit(600, 3), true)]
        d.types = [id: "road", "20261230-120000": "indoor"]
        let engine = SyncEngine(store: store, queue: nil, now: { fixedNow })
        let r = await engine.sync(await session(d))
        XCTAssertNil(r.stoppedBy)
        XCTAssertEqual(requests(d, id), ["ack \(crc)"])
        XCTAssertEqual(requests(d, "20261230-120000").filter { $0 == "get" }.count, 1)
        XCTAssertEqual(r.replaced, [ChangedRide(id: "sim/20261230-120000", ride: "20261230-120000", type: "indoor",
                                                previousType: nil)])
        let a = await store.record(device: "sim", ride: id)
        let b = await store.record(device: "sim", ride: "20261230-120000")
        XCTAssertEqual(a?.type, "road")
        XCTAssertNil(a?.formerCRC32s)
        XCTAssertEqual(b?.type, "indoor")
        XCTAssertEqual(b?.crc32, CRC32.checksum(fit(600, 3)))
        // the new keys survive a restart
        let reopened = await (try RideStore(directory: dir)).records()
        let now = await store.records()
        XCTAssertEqual(reopened, now)
    }

    func testRideChangedEventWhileConnected() async throws {
        let store = try RideStore(directory: tempDir())
        let engine = SyncEngine(store: store, queue: nil, now: { fixedNow })
        let d = MiniDevice()
        d.rides = [(id, fit(2000), false), ("20261230-120000", fit(100, 5), false)]
        let s = await session(d)
        _ = await engine.sync(s)
        d.retype(id, to: "emtb", data: fit(2000, 6))
        var events = s.events.makeAsyncIterator()
        guard case .rideChanged(let ride, _, let type)? = await events.next() else {
            return XCTFail("expected ride_changed")
        }
        let r = await engine.rideChanged(s, ride: ride, type: type)
        XCTAssertNil(r.stoppedBy)
        XCTAssertEqual(r.replaced.map(\.ride), [id])
        XCTAssertEqual(r.replaced.first?.message, "Ride type changed on the C706: E-mountain bike.")
        XCTAssertEqual(d.changedRides, [])
        let data = try await store.fitData("sim/\(id)")
        XCTAssertEqual(data, fit(2000, 6))
        // an event for a ride already as on the phone, or one the phone does not hold: nothing fetched
        let gets = d.sent.filter { $0["op"] == "ride.get" }.count
        let same = await engine.rideChanged(s, ride: id, type: "emtb")
        XCTAssertEqual(same.replaced, [])
        let unknown = await engine.rideChanged(s, ride: "20261231-080000", type: "road")
        XCTAssertEqual(unknown.replaced, [])
        XCTAssertEqual(d.sent.filter { $0["op"] == "ride.get" }.count, gets)
    }

    func testAbortChangedStartsTheRideAgainFromZero() async throws {
        // a new ride changed while it downloads
        let store = try RideStore(directory: tempDir())
        let engine = SyncEngine(store: store, queue: nil, now: { fixedNow })
        let d = MiniDevice()
        d.rides = [(id, fit(3000), false)]
        d.retypeDuringTransfer = [(id, 5, "ebike", fit(3000, 8))]
        let r = await engine.sync(await session(d))
        XCTAssertNil(r.stoppedBy)
        XCTAssertEqual(r.downloaded, [id])
        // the list is checked again for the type the row did not have yet: the ack proves the file
        XCTAssertEqual(requests(d, id), ["get", "get", "ack \(CRC32.checksum(fit(3000, 8)))",
                                         "ack \(CRC32.checksum(fit(3000, 8)))"])
        let rec = await store.record(device: "sim", ride: id)
        XCTAssertEqual(rec?.type, "ebike")
        let data = try await store.fitData("sim/\(id)")
        XCTAssertEqual(data, fit(3000, 8))
        let part = await store.partial(device: "sim", ride: id)
        XCTAssertTrue(part.isEmpty)

        // a changed ride changed again while it downloads, then too often
        let d2 = reconnect(d)
        d2.retype(id, to: "road", data: fit(3000, 10), event: false)
        d2.retypeDuringTransfer = [(id, 2, "gravel", fit(3000, 11))]
        let r2 = await engine.sync(await session(d2))
        XCTAssertNil(r2.stoppedBy)
        XCTAssertEqual(r2.replaced.map(\.type), ["gravel"])
        let now = try await store.fitData("sim/\(id)")
        XCTAssertEqual(now, fit(3000, 11))
        XCTAssertEqual(d2.changedRides, [])
        let rec2 = await store.record(device: "sim", ride: id)
        XCTAssertEqual(rec2?.type, "gravel")

        let d3 = reconnect(d2)
        d3.retype(id, to: "road", data: fit(3000, 12), event: false)
        d3.retypeDuringTransfer = (0..<4).map { (id, 1, "mtb", fit(3000, 20 + $0)) }
        let r3 = await engine.sync(await session(d3))
        XCTAssertEqual(r3.stoppedBy,
                       "The C706 changed a ride while it downloaded, several times. It is downloaded again at the next connection.")
        let kept = try await store.fitData("sim/\(id)")
        XCTAssertEqual(kept, fit(3000, 11))
        XCTAssertEqual(d3.changedRides, [id])
    }

    func testUnackedRideChangedBeforeTheAckIsFetchedAgain() async throws {
        // stored on the phone, the ack lost, then the type changed on the device
        let store = try RideStore(directory: tempDir())
        try await store.add(device: "sim", row: RideRowInfo(id: id, type: "road"), data: fit(400),
                            crc32: CRC32.checksum(fit(400)), now: fixedNow)
        let d = MiniDevice()
        d.rides = [(id, fit(400, 3), false)]
        d.types[id] = "ebike"
        let r = await SyncEngine(store: store, queue: nil, now: { fixedNow }).sync(await session(d))
        XCTAssertNil(r.stoppedBy)
        XCTAssertEqual(r.replaced.map(\.type), ["ebike"])
        XCTAssertEqual(requests(d, id), ["ack \(CRC32.checksum(fit(400)))", "get", "ack \(CRC32.checksum(fit(400, 3)))"])
        XCTAssertTrue(d.rides[0].synced)
    }

    func testMergedAwayPartIsNotFetchedAgain() async throws {
        let store = try RideStore(directory: tempDir())
        try await store.add(device: "sim", row: RideRowInfo(id: id, type: "road"), data: fit(400),
                            crc32: CRC32.checksum(fit(400)), now: fixedNow)
        try await store.add(device: "sim", row: RideRowInfo(id: "\(id)-1", parts: [id]), data: fit(900),
                            crc32: CRC32.checksum(fit(900)), now: fixedNow)
        let d = MiniDevice()
        // (a device would not list a part; this one does, changed)
        d.rides = [(id, fit(400, 2), true), ("\(id)-1", fit(900), true)]
        d.types[id] = "ebike"
        d.changedRides = [id]
        let r = await SyncEngine(store: store, queue: nil, now: { fixedNow }).sync(await session(d))
        XCTAssertNil(r.stoppedBy)
        XCTAssertEqual(r.replaced, [])
        XCTAssertEqual(requests(d, id), [])
        let data = try await store.fitData("sim/\(id)")
        XCTAssertEqual(data, fit(400))
    }

    func testInterruptedRefetchIsNotResumed() async throws {
        let (store, engine, _) = try await synced()
        let d = MiniDevice()
        d.rides = [(id, fit(3000), true)]
        d.types[id] = "road"
        d.retype(id, to: "ebike", data: fit(3000, 9), event: false)
        d.disconnectAfterChunks = 4
        let r = await engine.sync(await session(d))
        XCTAssertEqual(r.stoppedBy, "The download of a changed ride stopped: the connection dropped. "
                       + "It is downloaded again at the next connection.")
        let part = await store.partial(device: "sim", ride: id)
        XCTAssertTrue(part.isEmpty)
        let kept = try await store.fitData("sim/\(id)")
        XCTAssertEqual(kept, fit(3000))
        // the next connection fetches it whole
        let d2 = reconnect(d)
        let r2 = await engine.sync(await session(d2))
        XCTAssertNil(r2.stoppedBy)
        XCTAssertEqual(requests(d2, id).filter { $0.hasPrefix("get") }, ["get"])
        XCTAssertEqual(r2.replaced.map(\.ride), [id])
    }

    // MARK: Profile

    func testProfileIsReadAndStored() async throws {
        let dir = tempDir()
        let store = try RideStore(directory: dir)
        let engine = SyncEngine(store: store, queue: nil, now: { fixedNow })
        let d = MiniDevice()
        d.profile = CBOR.object([("units", "metric"), ("clock", "24h"), ("hr_zone_mode", "max"), ("max_hr", 190),
                                 ("lthr", 170), ("ftp", 260), ("hr_zones", [114, 133, 152, 171, 190]),
                                 ("power_zones", [143, 195, 234, 273, 312, 390])])
        let r = await engine.sync(await session(d))
        XCTAssertNil(r.stoppedBy)
        XCTAssertTrue(r.profileRead)
        let expected = DeviceProfile(units: .metric, clock: .h24, hrZoneMode: .max, maxHR: 190, lthr: 170, ftp: 260,
                                     hrZones: [114, 133, 152, 171, 190], powerZones: [143, 195, 234, 273, 312, 390])
        XCTAssertEqual(r.profile, expected)
        // after time.set, before the rides
        let ops = d.sent.compactMap { $0["op"]?.stringValue }
        XCTAssertEqual(Array(ops.prefix(4)), ["info", "time.set", "profile.get", "ride.list"])
        let stored = await store.profile(device: "sim")
        XCTAssertEqual(stored, StoredProfile(device: "sim", read: fixedNow, profile: expected))
        XCTAssertTrue(FileManager.default.fileExists(atPath: dir.appendingPathComponent("sim/profile.json").path))
        let reopened = try RideStore(directory: dir)
        let latest = await reopened.latestProfile()
        XCTAssertEqual(latest?.profile, expected)
        let none = await reopened.profile(device: "other")
        XCTAssertNil(none)
    }

    func testProfileAbsentOrFailingDoesNotStopTheSync() async throws {
        for (profile, error) in [(nil, nil), (CBOR.object([]), "io")] as [(CBOR?, String?)] {
            let store = try RideStore(directory: tempDir())
            let d = MiniDevice()
            d.profile = profile
            d.profileError = error
            d.rides = [(id, fit(300), false)]
            let r = await SyncEngine(store: store, queue: nil, now: { fixedNow }).sync(await session(d))
            XCTAssertNil(r.stoppedBy)
            XCTAssertFalse(r.profileRead)
            XCTAssertNil(r.profile)
            // only a device without the op is "unsupported", not one that failed
            XCTAssertEqual(r.profileUnsupported, profile == nil && error == nil)
            XCTAssertEqual(r.downloaded, [id])
            let stored = await store.profile(device: "sim")
            XCTAssertNil(stored)
        }
        // an empty profile (every key absent) is still a profile
        let store = try RideStore(directory: tempDir())
        let d = MiniDevice()
        d.profile = CBOR.object([("units", 1)])
        let r = await SyncEngine(store: store, queue: nil, now: { fixedNow }).sync(await session(d))
        XCTAssertTrue(r.profileRead)
        XCTAssertFalse(r.profileUnsupported)
        XCTAssertEqual(r.profile, DeviceProfile())
    }

    // MARK: Words

    func testPlainText() {
        XCTAssertEqual(SyncText.describe(LinkError.disconnected), "The connection to the C706 dropped.")
        XCTAssertEqual(SyncText.describe(LinkError.transferInterrupted(partial: Data(), reason: "disconnected")),
                       "The download of a ride stopped: the connection dropped. It resumes at the next connection.")
        XCTAssertEqual(SyncText.describe(LinkError.transferInterrupted(partial: Data(), reason: "timeout")),
                       "The download of a ride stopped: the C706 sent nothing for 15 seconds. It resumes at the next connection.")
        XCTAssertEqual(SyncText.describe(LinkError.timeout("ride.list")), "The C706 did not answer in time.")
        XCTAssertEqual(SyncText.describe(LinkError.device("recording")), "The ride is still recording on the C706.")
        XCTAssertEqual(SyncText.describe(LinkError.device("unauthorized")), "The C706 refused the session key.")
        XCTAssertEqual(SyncText.describe(LinkError.device("something new")), "The C706 answered: something new.")
        XCTAssertEqual(SyncText.describe(LinkError.unsupportedProtocol(1)),
                       "The C706 uses link protocol 1; this app knows 0. Update the app.")
        XCTAssertEqual(SyncText.describe(RideStoreError.missingFile("x")),
                       "A ride could not be saved on this phone. Check the free storage; it is downloaded again at the next connection.")
        XCTAssertEqual(SyncEngine.describe(LinkError.crcMismatch),
                       "A ride arrived damaged twice. It is downloaded again at the next connection.")
        XCTAssertEqual(SyncText.notConnected, "The C706 is not connected.")
        XCTAssertEqual(SyncText.rideChanged(type: "indoor"), "Ride type changed on the C706: Indoor.")
        XCTAssertEqual(SyncText.rideChanged(type: "tandem"), "Ride type changed on the C706: tandem.")
        XCTAssertEqual(SyncText.rideChanged(type: nil), "A ride was changed on the C706; the phone has the new file.")
        // no text names the "device" or says "we"
        let all = ["mtu", "unauthorized", "not found", "recording", "crc mismatch", "no storage", "io", "unknown op",
                   "bad request", "too big", "busy", "internal"].map(SyncText.device)
            + ["disconnected", "timeout", "gap", "changed", "deleted", "x"].map(SyncText.downloadStopped)
        for t in all {
            XCTAssertFalse(t.lowercased().contains("device"), t)
            XCTAssertFalse(t.contains("We ") || t.contains(" we "), t)
            XCTAssertTrue(t.hasSuffix("."), t)
        }
    }
}

final class ChangedRideMirrorTests: XCTestCase {
    let id = "20261230-071500"
    let file = "C706 2026-12-30 0715.fit"

    func names(_ dir: URL) -> [String] {
        ((try? FileManager.default.contentsOfDirectory(atPath: dir.path)) ?? []).sorted()
    }

    func store(_ rides: [(String, Data)]) async throws -> RideStore {
        let s = try RideStore(directory: tempDir())
        for (r, data) in rides {
            try await s.add(device: "sim", row: RideRowInfo(id: r, type: "road"), data: data,
                            crc32: CRC32.checksum(data), now: fixedNow)
        }
        return s
    }

    func testOwnUntouchedCopyIsReplacedAndTheRidersIsLeftAlone() async throws {
        let s = try await store([(id, fit(500)), ("20261230-120000", fit(300, 2)), ("20261230-150000", fit(200, 3))])
        let files = tempDir().appendingPathComponent("Documents/Rides", isDirectory: true)
        let folder = tempDir().appendingPathComponent("iCloud/Rides", isDirectory: true)
        let mFiles = RideMirror(destination: files, stateFile: s.directory.appendingPathComponent("mirror-files.json"))
        let mFolder = RideMirror(destination: folder, stateFile: s.directory.appendingPathComponent("mirror-folder.json"))
        for m in [mFiles, mFolder] { _ = m.run(await s.records(), source: s.fitURL) }
        XCTAssertEqual(names(files).count, 3)
        // in the Files copy the rider edited one ride's file and deleted another
        try Data("edited".utf8).write(to: files.appendingPathComponent("C706 2026-12-30 1200.fit"))
        try FileManager.default.removeItem(at: files.appendingPathComponent("C706 2026-12-30 1500.fit"))

        // all three were changed on the device and fetched again
        for (r, seed) in [(id, 7), ("20261230-120000", 8), ("20261230-150000", 9)] {
            let size = (try await s.fitData("sim/\(r)")).count
            let data = fit(size, seed)
            try await s.replace(device: "sim", ride: r, data: data, crc32: CRC32.checksum(data), type: "ebike")
        }
        let recs = await s.records()
        let rf = mFiles.run(recs, source: s.fitURL)
        XCTAssertNil(rf.problem)
        XCTAssertEqual(rf.replaced, ["sim/\(id)"])
        XCTAssertEqual(rf.keptAsIs, ["sim/20261230-120000"])
        XCTAssertTrue(rf.copied.isEmpty)
        XCTAssertEqual(try Data(contentsOf: files.appendingPathComponent(file)), fit(500, 7))
        XCTAssertEqual(try Data(contentsOf: files.appendingPathComponent("C706 2026-12-30 1200.fit")), Data("edited".utf8))
        // no part files left, the deleted copy stays deleted
        XCTAssertEqual(names(files), ["C706 2026-12-30 0715.fit", "C706 2026-12-30 1200.fit"])

        // the picked folder: all three untouched, all three replaced
        let rd = mFolder.run(recs, source: s.fitURL)
        XCTAssertEqual(rd.replaced.sorted(), ["sim/20261230-071500", "sim/20261230-120000", "sim/20261230-150000"])
        XCTAssertEqual(try Data(contentsOf: folder.appendingPathComponent("C706 2026-12-30 1500.fit")), fit(200, 9))
        XCTAssertEqual(names(folder).count, 3)

        // done once: the next runs change nothing
        for m in [mFiles, mFolder] {
            let again = m.run(recs, source: s.fitURL)
            XCTAssertEqual(again.replaced, [])
            XCTAssertEqual(again.keptAsIs, [])
            XCTAssertTrue(again.copied.isEmpty)
        }
    }

    func testCopyMovedOrRenamedByTheRiderIsLeftAlone() async throws {
        let s = try await store([(id, fit(500))])
        let docs = tempDir().appendingPathComponent("Rides", isDirectory: true)
        let m = RideMirror(destination: docs, stateFile: s.directory.appendingPathComponent("m.json"))
        _ = m.run(await s.records(), source: s.fitURL)
        try FileManager.default.moveItem(at: docs.appendingPathComponent(file),
                                         to: docs.appendingPathComponent("Morning ride.fit"))
        try await s.replace(device: "sim", ride: id, data: fit(500, 4), crc32: CRC32.checksum(fit(500, 4)), type: "gravel")
        let r = m.run(await s.records(), source: s.fitURL)
        XCTAssertEqual(r.replaced, [])
        XCTAssertTrue(r.copied.isEmpty)
        XCTAssertEqual(names(docs), ["Morning ride.fit"])
        XCTAssertEqual(try Data(contentsOf: docs.appendingPathComponent("Morning ride.fit")), fit(500))
    }

    func testStateFromBeforeChangedRides() async throws {
        // a state file without CRCs (an earlier build), and the ride changed
        // before this build's mirror first ran: the record's former CRC tells
        let s = try await store([(id, fit(500))])
        let docs = tempDir().appendingPathComponent("Rides", isDirectory: true)
        try FileManager.default.createDirectory(at: docs, withIntermediateDirectories: true)
        try fit(500).write(to: docs.appendingPathComponent(file))
        let state = s.directory.appendingPathComponent("m.json")
        try Data(#"{"saved":{"sim/20261230-071500":"C706 2026-12-30 0715.fit"},"v":1}"#.utf8).write(to: state)
        try await s.replace(device: "sim", ride: id, data: fit(500, 4), crc32: CRC32.checksum(fit(500, 4)), type: "gravel")
        let m = RideMirror(destination: docs, stateFile: state)
        let r = m.run(await s.records(), source: s.fitURL)
        XCTAssertEqual(r.replaced, ["sim/\(id)"])
        XCTAssertEqual(try Data(contentsOf: docs.appendingPathComponent(file)), fit(500, 4))
        XCTAssertEqual(m.saved(), ["sim/\(id)": file])
        // a ride never changed in such a state just gets its CRC remembered
        let s2 = try await store([(id, fit(500))])
        let docs2 = tempDir().appendingPathComponent("Rides", isDirectory: true)
        try FileManager.default.createDirectory(at: docs2, withIntermediateDirectories: true)
        try fit(500).write(to: docs2.appendingPathComponent(file))
        let state2 = s2.directory.appendingPathComponent("m.json")
        try Data(#"{"saved":{"sim/20261230-071500":"C706 2026-12-30 0715.fit"},"v":1}"#.utf8).write(to: state2)
        let r2 = RideMirror(destination: docs2, stateFile: state2).run(await s2.records(), source: s2.fitURL)
        XCTAssertEqual(r2.replaced, [])
        XCTAssertTrue(r2.copied.isEmpty)
        XCTAssertTrue(String(decoding: try Data(contentsOf: state2), as: UTF8.self).contains("\"crc\""))
    }
}
