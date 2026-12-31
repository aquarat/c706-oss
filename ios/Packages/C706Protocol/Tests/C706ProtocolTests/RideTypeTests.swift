// SPDX-License-Identifier: GPL-3.0-or-later
//
// Ride types and changed rides (link-protocol.md 3.5 "Changed rides",
// section 4 `ride_changed`, decision 261230-182200-162) and `profile.get`.
import Foundation
import XCTest
@testable import C706Protocol

final class RideTypeTests: XCTestCase {
    func session(_ d: FakeDevice) async throws -> LinkSession {
        let s = LinkSession(channel: d, requestTimeout: 2, transferIdleTimeout: 1)
        await s.start()
        try await s.hello()
        return s
    }

    func testRowTypeAndChanged() throws {
        let old = try RideRow(CBOR.object([("id", "20261230-071500"), ("start", nil), ("dur", nil), ("dist", nil),
                                           ("size", 9000), ("synced", true)]))
        XCTAssertNil(old.type)
        XCTAssertFalse(old.changed)
        let e = try RideRow(CBOR.object([("id", "20261230-071500"), ("start", nil), ("dur", nil), ("dist", nil),
                                         ("size", 9000), ("synced", true), ("type", "ebike"), ("changed", true)]))
        XCTAssertEqual(e.type, "ebike")
        XCTAssertTrue(e.changed)
        XCTAssertEqual(e, RideRow(id: "20261230-071500", start: nil, duration: nil, distance: nil, size: 9000,
                                  synced: true, type: "ebike", changed: true))
        // a type this client does not know stays as text; a mistyped key is absent
        let later = try RideRow(CBOR.object([("id", "20261230-071500"), ("size", 1), ("synced", false),
                                             ("type", "tandem"), ("changed", 1)]))
        XCTAssertEqual(later.type, "tandem")
        XCTAssertFalse(later.changed)
        let wrong = try RideRow(CBOR.object([("id", "20261230-071500"), ("size", 1), ("synced", false), ("type", 3)]))
        XCTAssertNil(wrong.type)
    }

    func testRideChangedEvent() {
        XCTAssertEqual(LinkEvent(CBOR.object([("evt", "ride_changed"), ("ride", "20261230-071500"), ("size", 9000),
                                              ("type", "emtb")]).encoded()),
                       .rideChanged(ride: "20261230-071500", size: 9000, type: "emtb"))
        XCTAssertEqual(LinkEvent(CBOR.object([("evt", "ride_changed"), ("ride", "20261230-071500")]).encoded()),
                       .rideChanged(ride: "20261230-071500", size: nil, type: nil))
        XCTAssertNil(LinkEvent(CBOR.object([("evt", "ride_changed"), ("size", 9)]).encoded()))
    }

    func testProfileDecode() {
        let full = DeviceProfile(CBOR.object([
            ("id", 3), ("ok", true), ("units", "imperial"), ("clock", "12h"), ("hr_zone_mode", "lthr"),
            ("max_hr", 186), ("lthr", 168), ("ftp", 250), ("hr_zones", [111, 130, 149, 167, 186]),
            ("power_zones", [137, 187, 225, 262, 300, 375]), ("later", "ignored"),
        ]))
        XCTAssertEqual(full, DeviceProfile(units: .imperial, clock: .h12, hrZoneMode: .lthr, maxHR: 186, lthr: 168,
                                           ftp: 250, hrZones: [111, 130, 149, 167, 186],
                                           powerZones: [137, 187, 225, 262, 300, 375]))
        XCTAssertEqual(DeviceProfile(CBOR.object([("id", 3), ("ok", true)])), DeviceProfile())
        // wrong types and values leave that value nil, the others stay
        let odd = DeviceProfile(CBOR.object([
            ("units", "furlongs"), ("clock", 24), ("hr_zone_mode", "max"), ("max_hr", -1), ("lthr", "168"),
            ("ftp", .double(2.5)), ("hr_zones", [1, 2, 3]), ("power_zones", [1, 2, 3, 4, 5, "6"]),
        ]))
        XCTAssertEqual(odd, DeviceProfile(hrZoneMode: .max))
        // stored as JSON with the protocol's key names
        let json = try! JSONEncoder().encode(full)
        XCTAssertEqual(try! JSONDecoder().decode(DeviceProfile.self, from: json), full)
        XCTAssertTrue(String(decoding: json, as: UTF8.self).contains("\"hr_zones\""))
        XCTAssertEqual(try! JSONDecoder().decode(DeviceProfile.self, from: Data("{}".utf8)), DeviceProfile())
    }

    func testProfileGetAndUnknownOp() async throws {
        let d = FakeDevice()
        d.profile = CBOR.object([("units", "metric"), ("clock", "24h"), ("ftp", 230)])
        let s = try await session(d)
        let p = try await s.profile()
        XCTAssertEqual(p, DeviceProfile(units: .metric, clock: .h24, ftp: 230))
        XCTAssertEqual(d.requests.last?.mapValue?.map(\.key), ["id", "op"])
        XCTAssertEqual(d.requests.last?["op"], "profile.get")

        let old = FakeDevice()
        let s2 = try await session(old)
        let none = try await s2.profile()
        XCTAssertNil(none)
        // other errors are not hidden
        let silent = FakeDevice()
        silent.profile = CBOR.object([])
        silent.silentOps = ["profile.get"]
        let s3 = LinkSession(channel: silent, requestTimeout: 0.2)
        await s3.start()
        do {
            _ = try await s3.profile()
            XCTFail("expected a timeout")
        } catch LinkError.timeout(let op) {
            XCTAssertEqual(op, "profile.get")
        }
    }

    func testRetypedRideListsChangedUntilAckedWithNewCRC() async throws {
        let d = FakeDevice()
        let id = "20261230-071500"
        let before = sampleFIT(1000)
        let after = sampleFIT(1000, seed: 9)
        d.rides = [(id, before, true)]
        d.types[id] = "road"
        let s = try await session(d)
        var rows = try await s.listRides()
        XCTAssertEqual(rows.map(\.type), ["road"])
        XCTAssertEqual(rows.map(\.changed), [false])

        d.retype(id, to: "ebike", data: after)
        var events = s.events.makeAsyncIterator()
        let e = await events.next()
        XCTAssertEqual(e, .rideChanged(ride: id, size: 1000, type: "ebike"))
        rows = try await s.listRides()
        XCTAssertEqual(rows.first?.type, "ebike")
        XCTAssertEqual(rows.first?.changed, true)
        XCTAssertEqual(rows.first?.synced, true)
        let unsynced = try await s.listRides(unsynced: true)
        XCTAssertEqual(unsynced, [])

        // the old file's CRC is refused, an ack without a CRC proves nothing
        do {
            try await s.ackRide(id, crc32: CRC32.checksum(before))
            XCTFail("expected crc mismatch")
        } catch LinkError.device(let err) {
            XCTAssertEqual(err, "crc mismatch")
        }
        try await s.request(.rideAck(id))
        rows = try await s.listRides()
        XCTAssertEqual(rows.first?.changed, true)
        let (data, crc) = try await s.fetchRide(id)
        XCTAssertEqual(data, after)
        try await s.ackRide(id, crc32: crc)
        rows = try await s.listRides()
        XCTAssertEqual(rows.first?.changed, false)
    }

    func testAbortChangedDuringTransfer() async throws {
        let d = FakeDevice()
        let id = "20261230-071500"
        d.rides = [(id, sampleFIT(5000), true)]
        d.retypeDuringTransfer = (after: 4, type: "gravel", data: sampleFIT(5000, seed: 3))
        let s = try await session(d)
        do {
            _ = try await s.fetchRide(id)
            XCTFail("expected an interrupted transfer")
        } catch LinkError.transferInterrupted(let partial, let reason) {
            XCTAssertEqual(reason, "changed")
            XCTAssertEqual(partial, sampleFIT(5000).prefix(4 * (d.frame - Link.chunkHeader)))
        }
        var events = s.events.makeAsyncIterator()
        let e = await events.next()
        XCTAssertEqual(e, .rideChanged(ride: id, size: 5000, type: "gravel"))
        // from 0 the new file arrives whole
        let (data, _) = try await s.fetchRide(id)
        XCTAssertEqual(data, sampleFIT(5000, seed: 3))
    }
}
