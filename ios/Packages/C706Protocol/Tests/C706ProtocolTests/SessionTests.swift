// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation
import XCTest
@testable import C706Protocol

final class FrameTests: XCTestCase {
    func testChunkLayout() throws {
        let c = BulkChunk(seq: 0x1234, flags: Link.flagLast, xfer: 7, payload: Data([0xAA, 0xBB]))
        XCTAssertEqual(hexString(c.encoded()), "34120107aabb")
        XCTAssertEqual(try BulkChunk(parsing: hex("34120107aabb")), c)
        XCTAssertThrowsError(try BulkChunk(parsing: hex("341201")))
    }

    func testRecordParser() throws {
        var p = TCPRecordParser()
        let r1 = TCPRecord.encode(.ctrl, Data([1, 2, 3]))
        XCTAssertEqual(hexString(r1), "010300010203")
        let r2 = TCPRecord.encode(.status, Data([9]))
        let both = r1 + r2
        XCTAssertTrue(try p.feed(both.prefix(4)).isEmpty)
        let out = try p.feed(both.dropFirst(4))
        XCTAssertEqual(out.map(\.0), [.ctrl, .status])
        XCTAssertEqual(out.map(\.1), [Data([1, 2, 3]), Data([9])])
        var bad = TCPRecordParser()
        XCTAssertThrowsError(try bad.feed(hex("040100ff")))   // unknown channel
        var zero = TCPRecordParser()
        XCTAssertThrowsError(try zero.feed(hex("010000")))    // length 0
        var big = TCPRecordParser()
        XCTAssertThrowsError(try big.feed(hex("010110")))     // 4097
    }

    func testDevelopmentKey() {
        XCTAssertEqual(hexString(LinkAuth.developmentKey),
                       "f1a53468f9cd18cf2bb4328f37af37c6a75bd728e0874c59f30382d60412f42a")
        XCTAssertEqual(hexString(LinkAuth.kid(of: LinkAuth.developmentKey)), "5d087a751df6f311")
    }

    func testRideIDs() {
        XCTAssertTrue(RideRow.isValidID("20261228-101500"))
        XCTAssertTrue(RideRow.isValidID("20261228-101500-12"))
        XCTAssertFalse(RideRow.isValidID("20261228-101500-1234"))
        XCTAssertFalse(RideRow.isValidID("2026122-101500"))
        XCTAssertFalse(RideRow.isValidID("../../etc"))
        XCTAssertFalse(RideRow.isValidID("20261228-10150a"))
    }

    func testRequestEncodingOrder() throws {
        let f = ControlRequest.rideGet("20261228-101500", offset: 100).encoded(id: 4)
        let v = try CBOR.decode(f)
        XCTAssertEqual(v.mapValue?.map(\.key), ["id", "op", "ride", "offset"])
        let a = try CBOR.decode(ControlRequest.ack(xfer: 1, seq: 7).encoded(id: nil))
        XCTAssertEqual(a.mapValue?.map(\.key), ["op", "xfer", "seq"])
    }

    func testReceiverAcksEveryHalfWindow() throws {
        let data = sampleFIT(10 * 10)
        var r = try BulkReceiver(start: TransferStart(xfer: 3, size: data.count, crc32: CRC32.checksum(data),
                                                      offset: 0, window: 8), prefix: Data())
        var acks: [UInt16] = []
        for i in 0..<10 {
            let c = BulkChunk(seq: UInt16(i), flags: i == 9 ? Link.flagLast : 0, xfer: 3,
                              payload: data[(i * 10)..<(i * 10 + 10)])
            switch r.consume(c) {
            case .progress(let a): if let a { acks.append(a) }
            case .done(let d): XCTAssertEqual(d, data)
            default: XCTFail()
            }
        }
        XCTAssertEqual(acks, [3, 7])
        XCTAssertEqual(r.consume(BulkChunk(seq: 10, flags: 0, xfer: 3)), .stale)
    }

    func testReceiverStaleGapCorrupt() throws {
        let data = sampleFIT(30)
        let start = TransferStart(xfer: 2, size: 30, crc32: CRC32.checksum(data), offset: 0, window: 16)
        var r = try BulkReceiver(start: start, prefix: Data())
        XCTAssertEqual(r.consume(BulkChunk(seq: 0, flags: 0, xfer: 1, payload: data.prefix(10))), .stale)
        XCTAssertEqual(r.consume(BulkChunk(seq: 0, flags: 0, xfer: 2, payload: data.prefix(10))), .progress(ack: nil))
        XCTAssertEqual(r.consume(BulkChunk(seq: 2, flags: 0, xfer: 2, payload: data.prefix(10))), .gap)
        XCTAssertEqual(r.data, data.prefix(10))

        var c = try BulkReceiver(start: start, prefix: Data())
        var bad = data
        bad[0] ^= 1
        XCTAssertEqual(c.consume(BulkChunk(seq: 0, flags: Link.flagLast, xfer: 2, payload: bad)), .corrupt)

        var a = try BulkReceiver(start: start, prefix: Data())
        XCTAssertEqual(a.consume(BulkChunk(seq: 0, flags: 0x03, xfer: 2, payload: Data("io".utf8))), .aborted("io"))

        XCTAssertThrowsError(try BulkReceiver(start: start, prefix: Data([1])))
    }

    func testEmptyTransfer() throws {
        var r = try BulkReceiver(start: TransferStart(xfer: 1, size: 0, crc32: 0, offset: 0, window: 16), prefix: Data())
        XCTAssertEqual(r.consume(BulkChunk(seq: 0, flags: Link.flagLast, xfer: 1)), .done(Data()))
    }
}

final class SessionTests: XCTestCase {
    func session(_ d: FakeDevice, timeout: Double = 2) async -> LinkSession {
        let s = LinkSession(channel: d, requestTimeout: timeout, transferIdleTimeout: 1, ackRepeat: 0.2)
        await s.start()
        return s
    }

    func testHelloTimeRidesAck() async throws {
        let d = FakeDevice()
        d.rides = [("20261227-080000", sampleFIT(500), true), ("20261228-101500", sampleFIT(5000, seed: 1), false),
                   ("20261228-150000", sampleFIT(1, seed: 2), false), ("20261228-180000", sampleFIT(0), false)]
        let s = await session(d)
        let info = try await s.hello()
        XCTAssertEqual(info.frame, 182)
        XCTAssertEqual(info.features, ["rides", "logs", "mint"])
        XCTAssertNil(info.freeKB)
        try await s.setTime(now: Date(timeIntervalSince1970: 1_798_452_300.5), timeZone: TimeZone(secondsFromGMT: 3600)!)
        let t = d.requests.last!
        XCTAssertEqual(t["op"], "time.set")
        XCTAssertEqual(t["unix_ms"]?.int64Value, 1_798_452_300_500)
        XCTAssertEqual(t["tz_offset_s"]?.intValue, 3600)

        let all = try await s.listRides()
        XCTAssertEqual(all.map(\.id), d.rides.map(\.id))
        let unsynced = try await s.listRides(unsynced: true)
        XCTAssertEqual(unsynced.map(\.id), ["20261228-101500", "20261228-150000", "20261228-180000"])
        XCTAssertEqual(unsynced[0].size, 5000)
        XCTAssertEqual(unsynced[0].distance, 30000)

        for row in unsynced {
            let (data, crc) = try await s.fetchRide(row.id)
            XCTAssertEqual(data.count, row.size)
            XCTAssertEqual(crc, CRC32.checksum(data))
            try await s.ackRide(row.id, crc32: crc)
        }
        XCTAssertTrue(d.rides.allSatisfy(\.synced))
        // 5000 bytes in 178-byte chunks = 29 chunks; acks every 8.
        XCTAssertEqual(d.acks.map(\.1).prefix(3), [7, 15, 23])
        let st = try await s.status()
        XCTAssertEqual(st.unsynced, 0)
    }

    func testDeviceErrorAndCRCMismatchAck() async throws {
        let d = FakeDevice()
        d.rides = [("20261228-101500", sampleFIT(100), false)]
        let s = await session(d)
        do {
            try await s.ackRide("20261228-101500", crc32: 1)
            XCTFail()
        } catch let e as LinkError {
            XCTAssertEqual(e, .device("crc mismatch"))
        }
        do {
            _ = try await s.fetchRide("20261228-999999")
            XCTFail()
        } catch let e as LinkError {
            XCTAssertEqual(e, .device("not found"))
        }
    }

    func testGapIsRepairedByResuming() async throws {
        let d = FakeDevice()
        let fit = sampleFIT(3000)
        d.rides = [("20261228-101500", fit, false)]
        d.dropSeqOnce = 5
        let s = await session(d)
        let (data, _) = try await s.fetchRide("20261228-101500")
        XCTAssertEqual(data, fit)
        let ops = d.requests.compactMap { $0["op"]?.stringValue }.filter { $0 != "ack" }
        XCTAssertEqual(ops, ["ride.get", "xfer.cancel", "ride.get"])
        XCTAssertEqual(d.requests.last(where: { $0["op"] == "ride.get" })?["offset"]?.intValue, 5 * 178)
    }

    func testCorruptTransferRestartsFromZero() async throws {
        let d = FakeDevice()
        let fit = sampleFIT(1000)
        d.rides = [("20261228-101500", fit, false)]
        d.corruptOnce = true
        let s = await session(d)
        let (data, _) = try await s.fetchRide("20261228-101500")
        XCTAssertEqual(data, fit)
        let gets = d.requests.filter { $0["op"] == "ride.get" }
        XCTAssertEqual(gets.count, 2)
        XCTAssertNil(gets[1]["offset"])
    }

    func testResumeFromPrefixAndAbort() async throws {
        let d = FakeDevice()
        let fit = sampleFIT(2000)
        d.rides = [("20261228-101500", fit, false)]
        d.abortAfter = (3, "io")
        let s = await session(d)
        var partial = Data()
        do {
            _ = try await s.fetchRide("20261228-101500")
            XCTFail()
        } catch LinkError.transferInterrupted(let p, let reason) {
            XCTAssertEqual(reason, "io")
            XCTAssertEqual(p, fit.prefix(3 * 178))
            partial = p
        }
        let (data, _) = try await s.fetchRide("20261228-101500", resume: partial)
        XCTAssertEqual(data, fit)
        XCTAssertEqual(d.requests.last(where: { $0["op"] == "ride.get" })?["offset"]?.intValue, partial.count)
    }

    func testDisconnectMidTransferKeepsPartial() async throws {
        let d = FakeDevice()
        let fit = sampleFIT(2000)
        d.rides = [("20261228-101500", fit, false)]
        d.disconnectAfter = 4
        let s = await session(d)
        do {
            _ = try await s.fetchRide("20261228-101500")
            XCTFail()
        } catch LinkError.transferInterrupted(let p, let reason) {
            XCTAssertEqual(reason, "disconnected")
            XCTAssertEqual(p, fit.prefix(4 * 178))
        }
        do {
            _ = try await s.request(.status)
            XCTFail()
        } catch let e as LinkError {
            XCTAssertEqual(e, .disconnected)
        }
    }

    func testRequestTimeout() async throws {
        let d = FakeDevice()
        d.silentOps = ["status"]
        let s = await session(d, timeout: 0.3)
        do {
            _ = try await s.request(.status)
            XCTFail()
        } catch let e as LinkError {
            XCTAssertEqual(e, .timeout("status"))
        }
        // The session still works afterwards.
        _ = try await s.hello()
    }

    func testProtocolVersionCheck() async throws {
        let d = FakeDevice()
        d.proto = 1
        let s = await session(d)
        do {
            _ = try await s.hello()
            XCTFail()
        } catch let e as LinkError {
            XCTAssertEqual(e, .unsupportedProtocol(1))
        }
    }

    func testTCPAuth() async throws {
        let d = FakeDevice(kind: .tcp)
        d.rides = [("20261228-101500", sampleFIT(10), false)]
        let s = await session(d)
        do {
            _ = try await s.listRides()
            XCTFail()
        } catch let e as LinkError {
            XCTAssertEqual(e, .device("unauthorized"))
        }
        let before = try await s.hello()
        XCTAssertFalse(before.auth)
        try await s.authenticate(key: LinkAuth.developmentKey)
        let rides = try await s.listRides()
        XCTAssertEqual(rides.count, 1)
        let prove = d.requests.first(where: { $0["op"] == "auth.prove" })!
        XCTAssertEqual(prove.mapValue?.map(\.key), ["id", "op", "kid", "cnonce", "mac"])
        XCTAssertEqual(prove["kid"]?.bytesValue.map { hexString($0) }, "5d087a751df6f311")
    }

    func testTCPAuthRejectsWrongDeviceMAC() async throws {
        let d = FakeDevice(kind: .tcp)
        d.badDeviceMAC = true
        let s = await session(d)
        do {
            try await s.authenticate(key: LinkAuth.developmentKey)
            XCTFail()
        } catch let e as LinkError {
            XCTAssertEqual(e, .authFailed)
        }
        let d2 = FakeDevice(kind: .tcp)
        let s2 = await session(d2)
        do {
            try await s2.authenticate(key: [UInt8](repeating: 1, count: 32))
            XCTFail()
        } catch let e as LinkError {
            XCTAssertEqual(e, .device("unknown key"))
        }
    }

    func testEvents() async throws {
        let d = FakeDevice()
        let s = await session(d)
        d.event(.object([("evt", "ride_saved"), ("ride", "20261228-101500"), ("size", 4242)]))
        d.event(.object([("evt", "something_new"), ("x", 1)]))
        d.event(.object([("evt", "rec"), ("rec", "running")]))
        var it = s.events.makeAsyncIterator()
        let e1 = await it.next()
        let e2 = await it.next()
        let e3 = await it.next()
        XCTAssertEqual(e1, .rideSaved(ride: "20261228-101500", size: 4242, gaps: false))
        XCTAssertEqual(e2, .other("something_new"))
        XCTAssertEqual(e3, .rec("running"))
    }

    func testAckRepeatsWhenQuiet() async throws {
        // A device that sends half a window and then stalls: the client repeats
        // its latest ack, then gives up after the idle timeout with the partial.
        let d = StallingDevice()
        let s = LinkSession(channel: d, requestTimeout: 2, transferIdleTimeout: 1.2, ackRepeat: 0.2)
        await s.start()
        do {
            _ = try await s.fetchRide("20261228-101500")
            XCTFail()
        } catch LinkError.transferInterrupted(let p, let reason) {
            XCTAssertEqual(reason, "timeout")
            XCTAssertEqual(p.count, 3 * 10)
        }
        XCTAssertGreaterThanOrEqual(d.acks.count, 2)
        XCTAssertTrue(d.acks.allSatisfy { $0 == 2 })
    }
}

final class StallingDevice: LinkChannel, @unchecked Sendable {
    let kind = LinkKind.ble
    let incoming: AsyncStream<(LinkChan, Data)>
    private let sink: AsyncStream<(LinkChan, Data)>.Continuation
    private let lock = NSLock()
    private var _acks: [UInt16] = []
    var acks: [UInt16] { lock.withLock { _acks } }

    init() { (incoming, sink) = AsyncStream<(LinkChan, Data)>.makeStream() }

    func send(_ chan: LinkChan, _ frame: Data, withResponse: Bool) async throws {
        let m = try CBOR.decode(frame)
        if m["op"] == "ack" {
            lock.withLock { _acks.append(UInt16(m["seq"]!.intValue!)) }
            return
        }
        guard let id = m["id"]?.intValue else { return }
        sink.yield((.ctrl, CBOR.object([("id", .int(id)), ("ok", true), ("xfer", 1), ("size", 100),
                                        ("crc32", 0), ("offset", 0), ("win", 6)]).encoded()))
        for i in 0..<3 {
            sink.yield((.bulk, BulkChunk(seq: UInt16(i), flags: 0, xfer: 1, payload: Data(repeating: 1, count: 10)).encoded()))
        }
    }

    func close() async { sink.finish() }
}
