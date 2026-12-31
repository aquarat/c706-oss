// SPDX-License-Identifier: GPL-3.0-or-later
//
// The shared link test vectors, tests/fixtures/link/vectors.json, generated
// from the firmware code (tests/fixtures/link/make_vectors.py). A client is
// correct when it reproduces every vector.
import Foundation
import XCTest
@testable import C706Protocol

/// JSON value with Bool kept apart from numbers.
indirect enum JSON: Decodable, Equatable {
    case bool(Bool), int(Int64), double(Double), string(String), array([JSON]), object([String: JSON]), null

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let b = try? c.decode(Bool.self) { self = .bool(b) }
        else if let i = try? c.decode(Int64.self) { self = .int(i) }
        else if let d = try? c.decode(Double.self) { self = .double(d) }
        else if let s = try? c.decode(String.self) { self = .string(s) }
        else if let a = try? c.decode([JSON].self) { self = .array(a) }
        else { self = .object(try c.decode([String: JSON].self)) }
    }

    subscript(_ k: String) -> JSON? {
        if case .object(let o) = self { return o[k] }
        return nil
    }

    var string: String? { if case .string(let s) = self { return s }; return nil }
    var int: Int64? { if case .int(let i) = self { return i }; return nil }
    var array: [JSON] { if case .array(let a) = self { return a }; return [] }

    /// The CBOR value this JSON stands for ({"$bytes": hex} is a byte string).
    var cbor: CBOR {
        switch self {
        case .bool(let b): return .bool(b)
        case .int(let i): return .int64(i)
        case .double(let d): return .double(d)
        case .string(let s): return .text(s)
        case .null: return .null
        case .array(let a): return .array(a.map(\.cbor))
        case .object(let o):
            if o.count == 1, let h = o["$bytes"]?.string { return .bytes(hex(h)) }
            return .map(o.keys.sorted().map { CBORPair($0, o[$0]!.cbor) })
        }
    }
}

/// Equality with map key order ignored.
func same(_ a: CBOR, _ b: CBOR) -> Bool {
    switch (a, b) {
    case (.map(let x), .map(let y)):
        guard x.count == y.count else { return false }
        for p in x {
            guard let q = y.first(where: { $0.key == p.key }), same(p.value, q.value) else { return false }
        }
        return true
    case (.array(let x), .array(let y)):
        return x.count == y.count && zip(x, y).allSatisfy { same($0, $1) }
    default:
        return a == b
    }
}

func without(_ v: CBOR, _ key: String) -> CBOR {
    guard case .map(let pairs) = v else { return v }
    return .map(pairs.filter { $0.key != key })
}

func loadVectors() throws -> JSON {
    var candidates: [URL] = []
    if let repo = ProcessInfo.processInfo.environment["C706_REPO"], !repo.isEmpty {
        candidates.append(URL(fileURLWithPath: repo))
    }
    var dir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    for _ in 0..<8 {
        candidates.append(dir)
        dir = dir.deletingLastPathComponent()
    }
    for c in candidates {
        let f = c.appendingPathComponent("tests/fixtures/link/vectors.json")
        if FileManager.default.fileExists(atPath: f.path) {
            return try JSONDecoder().decode(JSON.self, from: Data(contentsOf: f))
        }
    }
    throw XCTSkip("tests/fixtures/link/vectors.json not found")
}

final class VectorTests: XCTestCase {
    var v: JSON!

    override func setUpWithError() throws {
        v = try loadVectors()
    }

    func testConstantsAndUUIDs() {
        XCTAssertEqual(v["proto"]?.int, Int64(Link.proto))
        XCTAssertEqual(v["uuids"]?["service"]?.string, Link.serviceUUID)
        XCTAssertEqual(v["uuids"]?["ctrl"]?.string, Link.ctrlUUID)
        XCTAssertEqual(v["uuids"]?["bulk"]?.string, Link.bulkUUID)
        XCTAssertEqual(v["uuids"]?["status"]?.string, Link.statusUUID)
        let c = v["constants"]!
        XCTAssertEqual(c["tcp_port"]?.int, Int64(Link.tcpPort))
        XCTAssertEqual(c["chan_ctrl"]?.int, Int64(LinkChan.ctrl.rawValue))
        XCTAssertEqual(c["chan_bulk"]?.int, Int64(LinkChan.bulk.rawValue))
        XCTAssertEqual(c["chan_status"]?.int, Int64(LinkChan.status.rawValue))
        XCTAssertEqual(c["chunk_header"]?.int, Int64(Link.chunkHeader))
        XCTAssertEqual(c["flag_last"]?.int, Int64(Link.flagLast))
        XCTAssertEqual(c["flag_abort"]?.int, Int64(Link.flagAbort))
        XCTAssertEqual(c["min_frame"]?.int, Int64(Link.minFrame))
        XCTAssertEqual(c["ble_max_frame"]?.int, Int64(Link.bleMaxFrame))
        XCTAssertEqual(c["tcp_max_frame"]?.int, Int64(Link.tcpMaxFrame))
    }

    func testCRC32() {
        let list = v["crc32"]!.array
        XCTAssertFalse(list.isEmpty)
        for e in list {
            XCTAssertEqual(Int64(CRC32.checksum(hex(e["hex"]!.string!))), e["crc32"]!.int, e["ascii"]?.string ?? e["file"]?.string ?? "")
        }
        if case .object(let files) = v["files"]! {
            for (name, f) in files {
                guard let size = f["size"]?.int else { continue }
                let data = hex(list.first(where: { $0["file"]?.string == name })!["hex"]!.string!)
                XCTAssertEqual(Int64(data.count), size)
                XCTAssertEqual(Int64(CRC32.checksum(data)), f["crc32"]!.int)
            }
        }
    }

    func testCBOR() throws {
        for e in v["cbor"]!.array {
            let name = e["name"]!.string!
            let bytes = hex(e["hex"]!.string!)
            let decoded = try CBOR.decode(bytes)
            XCTAssertTrue(same(decoded, e["value"]!.cbor), name)
            // The encoder keeps key order, so re-encoding gives the same bytes.
            XCTAssertEqual(hexString(decoded.encoded()), e["hex"]!.string!, name)
        }
        // The request vector built with the client's own builder.
        XCTAssertEqual(hexString(ControlRequest.rideGet("20261228-102000", offset: 1024).encoded(id: 7)),
                       "a462696407626f7068726964652e67657464726964656f32303236313232382d313032303030666f6666736574190400")
    }

    func testCBORInvalid() {
        for e in v["cbor_invalid"]!.array {
            XCTAssertThrowsError(try CBOR.decode(hex(e["hex"]!.string!)), e["name"]!.string!)
        }
    }

    func testHMAC() {
        let h = v["hmac"]!
        XCTAssertEqual(hexString(LinkAuth.developmentKey), h["dev_key"]!.string!)
        XCTAssertEqual(hexString(LinkAuth.kid(of: LinkAuth.developmentKey)), h["dev_kid"]!.string!)
        XCTAssertEqual(hexString(LinkAuth.clientLabel), h["label_client"]!.string!)
        XCTAssertEqual(hexString(LinkAuth.deviceLabel), h["label_device"]!.string!)
        let n = [UInt8](hex(h["nonce"]!.string!))
        let cn = [UInt8](hex(h["cnonce"]!.string!))
        XCTAssertEqual(hexString(LinkAuth.clientMAC(key: LinkAuth.developmentKey, nonce: n, cnonce: cn)), h["client_mac"]!.string!)
        XCTAssertEqual(hexString(LinkAuth.deviceMAC(key: LinkAuth.developmentKey, nonce: n, cnonce: cn)), h["device_mac"]!.string!)
        let r = h["rfc4231_case2"]!
        XCTAssertEqual(hexString(HMACSHA256.mac(key: [UInt8](hex(r["key"]!.string!)), message: [UInt8](hex(r["data"]!.string!)))),
                       r["mac"]!.string!)
    }

    /// Every frame of every session: TCP record bytes, CBOR decoding, chunk
    /// layout, and the typed parsers on the device's answers.
    func testSessionFramesParse() throws {
        for s in v["sessions"]!.array {
            var lastOp = ""
            for e in s["exchanges"]!.array {
                let chan = LinkChan(rawValue: UInt8(e["chan"]!.int!))!
                let frame = hex(e["hex"]!.string!)
                XCTAssertEqual(hexString(TCPRecord.encode(chan, frame)), e["tcp"]!.string!)
                var parser = TCPRecordParser()
                let recs = try parser.feed(hex(e["tcp"]!.string!))
                XCTAssertEqual(recs.count, 1)
                XCTAssertEqual(recs.first?.1, frame)
                if let c = e["chunk"] {
                    let chunk = try BulkChunk(parsing: frame)
                    XCTAssertEqual(Int64(chunk.seq), c["seq"]!.int)
                    XCTAssertEqual(Int64(chunk.flags), c["flags"]!.int)
                    XCTAssertEqual(Int64(chunk.xfer), c["xfer"]!.int)
                    XCTAssertEqual(hexString(chunk.payload), c["payload"]!.string!)
                    XCTAssertEqual(chunk.encoded(), frame)
                    continue
                }
                let decoded = try CBOR.decode(frame)
                XCTAssertTrue(same(decoded, e["decoded"]!.cbor), e["note"]?.string ?? "")
                if e["dir"]!.string! == "c2d" {
                    lastOp = decoded["op"]?.stringValue ?? ""
                    continue
                }
                if chan == .status {
                    let event = LinkEvent(frame)
                    XCTAssertNotNil(event)
                    // the events this client knows are never left as "other"
                    switch decoded["evt"]?.stringValue {
                    case "nav":
                        guard case .nav(let st)? = event else { XCTFail("nav event: \(decoded)"); continue }
                        XCTAssertEqual(st.state, decoded["state"]?.stringValue)
                        XCTAssertNotEqual(st.kind, .other)
                    case "nav_arrived":
                        XCTAssertEqual(event, .navArrived(name: decoded["name"]?.stringValue))
                    default:
                        break
                    }
                    continue
                }
                if decoded["id"] == nil {
                    XCTAssertEqual(decoded["op"]?.stringValue, "ack")      // a device ack (7.1)
                    continue
                }
                let r = try ControlResponse(parsing: frame)
                guard r.ok else { continue }
                switch lastOp {
                case "info": _ = try DeviceInfo(r.body)
                case "status": _ = try DeviceStatus(r.body)
                case "ride.list": _ = try RidePage(r.body)
                case "ride.get", "logs.get": _ = try TransferStart(r.body)
                case "route.list": _ = try RoutePage(r.body)
                case "route.put": _ = try RoutePutStart(r.body)
                case "route.job": _ = try RouteJob(r.body)
                case "nav.status": XCTAssertNotEqual(try NavStatus(r.body).kind, .other)
                case "nav.goto": XCTAssertNotNil(r["nav"]?.stringValue)
                case "nav.recent": XCTAssertFalse(try NavRecentPage(r.body).places.isEmpty)
                default: break
                }
            }
        }
    }

    func testFirstInfoAndRows() throws {
        let ex = v["sessions"]!.array[0]["exchanges"]!.array
        let info = try DeviceInfo(try ControlResponse(parsing: hex(ex[1]["hex"]!.string!)).body)
        XCTAssertEqual(info.frame, 160)
        XCTAssertEqual(info.freeKB, 1_048_576)
        XCTAssertEqual(info.time, 1_798_453_200)
        XCTAssertFalse(info.auth)
        let listResp = ex.first(where: { $0["decoded"]?["id"]?.int == 6 && $0["dir"]?.string == "d2c" })!
        let page = try RidePage(try ControlResponse(parsing: hex(listResp["hex"]!.string!)).body)
        XCTAssertEqual(page.rides.map(\.id), ["20261228-102000", "20261228-140000"])
        XCTAssertEqual(page.rides[0], RideRow(id: "20261228-102000", start: 1_798_453_200, duration: 20, distance: 150,
                                              size: 1134, synced: false))
        XCTAssertNil(page.next)
    }

    func testAckFormat() throws {
        let ex = v["sessions"]!.array[0]["exchanges"]!.array
        let ack = ex.first(where: { $0["decoded"]?["op"]?.string == "ack" })!
        XCTAssertEqual(hexString(ControlRequest.ack(xfer: 1, seq: 3).encoded(id: nil)), ack["hex"]!.string!)
    }

    // MARK: Replaying the sessions through the client engine

    func file(_ name: String) -> Data {
        hex(v["crc32"]!.array.first(where: { $0["file"]?.string == name })!["hex"]!.string!)
    }

    func testReplayTCPSession() async throws {
        let s0 = v["sessions"]!.array[0]
        let dev = ScriptedDevice(kind: .tcp, script: s0["exchanges"]!.array)
        let s = LinkSession(channel: dev, requestTimeout: 2, transferIdleTimeout: 2)
        await s.start()

        let info = try await s.hello(frame: 160)
        XCTAssertEqual(info.frame, 160)
        await assertDeviceError("unauthorized") { _ = try await s.listRides() }
        try await s.authenticate(key: LinkAuth.developmentKey, cnonce: [UInt8](hex("101112131415161718191a1b1c1d1e1f")))
        try await s.request(.timeSet(unixMs: 1_798_453_200_500, tzOffsetS: 3600, tz: "Europe/Paris"))
        let st = try await s.status()
        XCTAssertEqual(st.unsynced, 2)
        let all = try await s.listRides()
        XCTAssertEqual(all.count, 2)
        let p2 = try RidePage(try await s.request(.rideList(offset: 1)).body)
        XCTAssertEqual(p2.rides.map(\.id), ["20261228-140000"])
        let unsynced = try await s.listRides(unsynced: true)
        XCTAssertEqual(unsynced.map(\.id), ["20261228-102000", "20261228-140000"])

        let whole = file("20261228-102000.fit")
        let (data, crc) = try await s.fetchRide("20261228-102000")
        XCTAssertEqual(data, whole)
        XCTAssertEqual(crc, 257_558_768)
        let (resumed, _) = try await s.fetchRide("20261228-102000", resume: whole.prefix(400))
        XCTAssertEqual(resumed, whole)

        await assertDeviceError("recording") { _ = try await s.fetchRide("20261228-160000") }
        await assertDeviceError("bad offset") {
            _ = try await s.fetch({ _ in .rideGet("20261228-102000", offset: 100_000) })
        }
        await assertDeviceError("crc mismatch") { try await s.ackRide("20261228-102000", crc32: 257_558_769) }
        await assertDeviceError("not synced") { try await s.request(.rideDel("20261228-102000")) }
        try await s.ackRide("20261228-102000", crc32: 257_558_768)
        let left = try await s.listRides(unsynced: true)
        XCTAssertEqual(left.map(\.id), ["20261228-140000"])
        await assertDeviceError("not found") { _ = try await s.fetchRide("20261228-999999") }
        await assertDeviceError("bad request") { _ = try await s.fetchRide("../x") }
        let (logs, start) = try await s.fetch({ .logsGet(offset: $0) })
        XCTAssertEqual(logs.count, 85)
        XCTAssertEqual(start.crc32, 2_891_145_501)
        XCTAssertTrue(String(decoding: logs, as: UTF8.self).hasPrefix("{\"store\""))
        try await s.request(.xferCancel)
        await assertDeviceError("not bonded") { try await s.request(.authMint()) }
        await assertDeviceError("unknown op") { try await s.request(ControlRequest("fw.begin")) }
        try await s.request(.rideDel("20261228-102000"))
        let final = try await s.listRides()
        XCTAssertEqual(final.map(\.id), ["20261228-140000"])

        XCTAssertEqual(dev.mismatches, [])
        XCTAssertTrue(dev.finished, "the whole script was used")
    }

    func testReplayBLESessions() async throws {
        let sessions = v["sessions"]!.array
        // Encrypted, bonded link: mint and revoke.
        let d1 = ScriptedDevice(kind: .ble, script: sessions[1]["exchanges"]!.array)
        let s1 = LinkSession(channel: d1, requestTimeout: 2)
        await s1.start()
        let info = try await s1.hello()
        XCTAssertEqual(info.frame, 182)
        XCTAssertTrue(info.auth)
        let mint = try await s1.request(.authMint(name: "iPhone"))
        let key = [UInt8](mint["key"]!.bytesValue!)
        XCTAssertEqual(LinkAuth.kid(of: key), [UInt8](mint["kid"]!.bytesValue!))
        let rev = try await s1.request(.authRevoke())
        XCTAssertEqual(rev["n"]?.intValue, 1)
        XCTAssertEqual(d1.mismatches, [])
        XCTAssertTrue(d1.finished)

        // MTU 23.
        let d2 = ScriptedDevice(kind: .ble, script: sessions[2]["exchanges"]!.array)
        let s2 = LinkSession(channel: d2, requestTimeout: 2)
        await s2.start()
        await assertDeviceError("mtu") { _ = try await s2.hello() }

        // auth.prove without a challenge.
        let d3 = ScriptedDevice(kind: .tcp, script: sessions[3]["exchanges"]!.array)
        let s3 = LinkSession(channel: d3, requestTimeout: 2)
        await s3.start()
        let cn = [UInt8](hex("101112131415161718191a1b1c1d1e1f"))
        let mac = LinkAuth.clientMAC(key: LinkAuth.developmentKey, nonce: [UInt8](hex("000102030405060708090a0b0c0d0e0f")), cnonce: cn)
        await assertDeviceError("no challenge") {
            try await s3.request(.authProve(kid: LinkAuth.kid(of: LinkAuth.developmentKey), cnonce: cn, mac: mac))
        }
        XCTAssertEqual(d3.mismatches, [])
    }

    func routeFile(_ name: String) -> Data {
        hex(v["route_files"]![name]!["hex"]!.string!)
    }

    /// The route session through the client engine: the client's chunks must
    /// be byte for byte the vector's (frame 182, win 32, device acks).
    func testReplayRouteSession() async throws {
        let s4 = v["sessions"]!.array[4]
        XCTAssertEqual(s4["name"]?.string?.hasPrefix("ble: route upload"), true)
        let dev = ScriptedDevice(kind: .ble, script: s4["exchanges"]!.array)
        let s = LinkSession(channel: dev, requestTimeout: 2)
        await s.start()
        let info = try await s.hello()
        XCTAssertTrue(info.features.contains("routes"))
        let none = try await s.listRoutes()
        XCTAssertEqual(none, [])
        let gpx = routeFile("Hills Loop.gpx")
        let r = try await s.putRoute(gpx, name: "Hills Loop.gpx")
        XCTAssertEqual(r, .committed)
        let j0 = try await s.routeJob()
        XCTAssertEqual(j0, RouteJob(state: .converting, name: "Hills Loop.gpx", percent: 0))
        let j1 = try await s.waitForRouteJob(timeout: 2, poll: 0.01)
        XCTAssertEqual(j1, RouteJob(state: .done, name: "Hills Loop.gpx", route: "hills-loop"))
        let rows = try await s.listRoutes()
        XCTAssertEqual(rows, [RouteRow(id: "hills-loop", name: "Hills Loop", distance: 590, ascent: 28, climbs: 1,
                                       active: false)])
        let dup = try await s.putRoute(gpx, name: "Copy.gpx")
        XCTAssertEqual(dup, .alreadyOnDevice("hills-loop"))
        // a wrong sha256 (the vector's put has 32 zero bytes): sent by hand
        let tiny = Data("<gpx></gpx>".utf8)
        let put = try await s.request(.routePut(name: "tiny.gpx", size: tiny.count, sha256: [UInt8](repeating: 0, count: 32)))
        XCTAssertEqual(try RoutePutStart(put.body), .upload(xfer: 2, offset: 0, window: 32))
        try await dev.send(.bulk, BulkChunk(seq: 0, flags: Link.flagLast, xfer: 2, payload: tiny).encoded(),
                           withResponse: false)
        await assertDeviceError("hash mismatch") { try await s.request(.routeCommit) }
        await assertDeviceError("bad format") {
            try await s.request(.routePut(name: "notes.txt", size: 10, sha256: SHA256.hash([UInt8](gpx))))
        }
        await assertDeviceError("too large") {
            try await s.request(.routePut(name: "big.fit", size: 16_777_217, sha256: SHA256.hash([UInt8](gpx))))
        }
        await assertDeviceError("no upload") { try await s.request(.routeCommit) }
        try await s.deleteRoute("hills-loop")
        await assertDeviceError("not found") { try await s.deleteRoute("hills-loop") }
        await assertDeviceError("bad request") { try await s.deleteRoute("../x") }
        let empty = try await s.listRoutes()
        XCTAssertEqual(empty, [])
        XCTAssertEqual(dev.mismatches, [])
        XCTAssertTrue(dev.finished, "the whole script was used")
    }

    /// The destination session (appended as the seventh, decision
    /// 261230-135000-130) through the client engine: every request the
    /// client builds must equal the vector's, and the events arrive typed.
    func testReplayNavSession() async throws {
        let s6 = v["sessions"]!.array[6]
        XCTAssertEqual(s6["name"]?.string?.hasPrefix("ble: a destination"), true)
        let dev = ScriptedDevice(kind: .ble, script: s6["exchanges"]!.array)
        let s = LinkSession(channel: dev, requestTimeout: 2)
        await s.start()
        let info = try await s.hello(frame: 182)
        XCTAssertTrue(info.features.contains(NavLimits.feature))
        let idle = try await s.navStatus()
        XCTAssertEqual(idle, NavStatus(state: "idle"))
        XCTAssertFalse(idle.isPending)

        let hale = "Tottenham Hale station"
        let first = try await s.navGoto(lat: 515_883_000, lon: -600_000, name: hale)
        XCTAssertEqual(first, "searching")
        let searching = try await s.navStatus()
        XCTAssertEqual(searching, NavStatus(state: "searching", name: hale, percent: 40))
        let preview = try await s.navStatus()
        XCTAssertEqual(preview, NavStatus(state: "preview", name: hale, distance: 7812))
        XCTAssertTrue(preview.isPending)
        let following = try await s.navStatus()
        XCTAssertEqual(following, NavStatus(state: "following", name: hale, left: 7812))
        XCTAssertTrue(following.isGuiding)

        let page = try NavRecentPage(try await s.request(.navRecent()).body)
        XCTAssertEqual(page.places, [
            NavPlace(lat: 515_883_000, lon: -600_000, name: hale, time: 1_798_453_200),
            NavPlace(lat: 515_362_000, lon: -392_000, name: "Victoria Park, Hackney", time: 1_798_366_800),
        ])
        XCTAssertEqual(page.next, 2)

        let park = try await s.navGoto(lat: 515_362_000, lon: -392_000, name: "Victoria Park, Hackney", go: true)
        XCTAssertEqual(park, "searching")
        try await s.navCancel()
        try await s.navCancel()                     // nothing to cancel: still ok

        let romford = try await s.navGoto(lat: 515_748_000, lon: 1_832_000, name: "Romford station")
        XCTAssertEqual(romford, "searching")
        let failed = try await s.navStatus()
        XCTAssertEqual(failed, NavStatus(state: "failed", name: "Romford station", error: "too long"))
        XCTAssertEqual(failed.kind, .failed)
        try await s.navCancel()

        let unnamed = try await s.navGoto(lat: 515_883_000, lon: -600_000)
        XCTAssertEqual(unnamed, "waiting")
        let waiting = try await s.navStatus()
        XCTAssertEqual(waiting, NavStatus(state: "waiting", name: "Map point"))
        try await s.navCancel()

        // a name of 66 characters as the vector sends it (the request builder
        // does not cut; LinkSession.navGoto does, to what the device keeps)
        let long = "Tottenham Hale station, Ferry Lane, Tottenham Hale, London N17 9LR"
        let r = try await s.request(.navGoto(lat: 515_883_000, lon: -600_000, name: long))
        XCTAssertEqual(r["nav"]?.stringValue, "searching")
        let cut = try await s.navStatus()
        XCTAssertEqual(cut.name, NavLimits.deviceName(long))
        XCTAssertEqual(cut.name?.count, 48)
        try await s.navCancel()

        await assertDeviceError("bad request") {
            try await s.request(.navGoto(lat: 915_883_000, lon: -600_000, name: "x"))
        }
        await assertDeviceError("bad request") {
            try await s.request(ControlRequest("nav.goto", [("lat", .int(515_883_000))]))
        }
        await assertDeviceError("bad request") {
            try await s.request(ControlRequest("nav.goto", [("lat", "51.5883"), ("lon", "-0.06")]))
        }
        await assertDeviceError("bad request") {
            try await s.request(ControlRequest("nav.goto", [("lat", .int(515_883_000)), ("lon", .int(-600_000)), ("go", 1)]))
        }
        await assertDeviceError("busy") { try await s.navGoto(lat: 515_883_000, lon: -600_000, name: "x") }
        let rest = try NavRecentPage(try await s.request(.navRecent(offset: 1)).body)
        XCTAssertEqual(rest.places.map(\.name), ["Victoria Park, Hackney", "Cutty Sark, Greenwich"])
        XCTAssertNil(rest.next)

        XCTAssertEqual(dev.mismatches, [])
        XCTAssertTrue(dev.finished, "the whole script was used")

        // the events of the session, in order
        await s.close()
        var events: [LinkEvent] = []
        for await e in s.events { events.append(e) }
        XCTAssertEqual(events, [
            .nav(NavStatus(state: "preview", name: hale, distance: 7812)),
            .nav(NavStatus(state: "following", name: hale)),
            .navArrived(name: hale),
            .nav(NavStatus(state: "idle")),
            .nav(NavStatus(state: "following", name: "Victoria Park, Hackney")),
            .nav(NavStatus(state: "idle")),
            .nav(NavStatus(state: "failed", name: "Romford station", error: "too long")),
            .nav(NavStatus(state: "idle")),
            .nav(NavStatus(state: "idle")),
            .nav(NavStatus(state: "idle")),
        ])
    }

    /// The changed-ride session (the eighth, decision 261230-182200-162)
    /// through the client engine: a ride's type changed on the device during
    /// a transfer (`ride_changed`, ABORT `changed`), `changed` in the row
    /// until the ack with the new file's CRC-32; then `profile.get`.
    func testReplayChangedRideSession() async throws {
        let s7 = v["sessions"]!.array[7]
        XCTAssertEqual(s7["name"]?.string?.hasPrefix("ble: a changed ride"), true)
        let id = "20261229-090000"
        let file = s7["files"]!["\(id).fit"]!
        let before = hex(file["before"]!["hex"]!.string!)
        let after = hex(file["after"]!["hex"]!.string!)
        XCTAssertEqual(before.count, after.count)
        let dev = ScriptedDevice(kind: .ble, script: s7["exchanges"]!.array)
        let s = LinkSession(channel: dev, requestTimeout: 2)
        await s.start()
        try await s.hello()

        var rows = try await s.listRides()
        XCTAssertEqual(rows.map(\.type), ["road"])
        XCTAssertEqual(rows.map(\.changed), [false])
        let (first, crc1) = try await s.fetchRide(id)
        XCTAssertEqual(first, before)
        XCTAssertEqual(crc1, UInt32(file["before"]!["crc32"]!.int!))
        try await s.ackRide(id, crc32: crc1)
        rows = try await s.listRides()
        XCTAssertEqual(rows.first?.synced, true)

        // changed to Gravel while it is fetched again
        do {
            _ = try await s.fetchRide(id)
            XCTFail("expected ABORT changed")
        } catch LinkError.transferInterrupted(_, let reason) {
            XCTAssertEqual(reason, "changed")
        }
        rows = try await s.listRides()
        XCTAssertEqual(rows, [RideRow(id: id, start: 1_798_534_800, duration: 30, distance: 220, size: 1424, synced: true,
                                      type: "gravel", changed: true)])
        let unsynced = try await s.listRides(unsynced: true)
        XCTAssertEqual(unsynced, [])
        let st = try await s.status()
        XCTAssertEqual(st.unsynced, 0)
        await assertDeviceError("crc mismatch") { try await s.ackRide(id, crc32: crc1) }
        try await s.request(.rideAck(id))
        rows = try await s.listRides()
        XCTAssertEqual(rows.first?.changed, true)

        let (second, crc2) = try await s.fetchRide(id)
        XCTAssertEqual(second, after)
        XCTAssertEqual(crc2, UInt32(file["after"]!["crc32"]!.int!))
        try await s.ackRide(id, crc32: crc2)
        rows = try await s.listRides()
        XCTAssertEqual(rows.first?.changed, false)
        XCTAssertEqual(rows.first?.type, "gravel")

        let full = try await s.profile()
        XCTAssertEqual(full, DeviceProfile(units: .imperial, clock: .h12, hrZoneMode: .lthr, maxHR: 185, lthr: 168,
                                           ftp: 245, hrZones: [114, 143, 151, 160, 168],
                                           powerZones: [135, 184, 221, 257, 294, 368]))
        let noPower = try await s.profile()
        XCTAssertEqual(noPower, DeviceProfile(units: .imperial, clock: .h12, hrZoneMode: .lthr, maxHR: 185, lthr: 168,
                                              hrZones: [114, 143, 151, 160, 168]))
        XCTAssertEqual(dev.mismatches, [])
        XCTAssertTrue(dev.finished, "the whole script was used")

        await s.close()
        var events: [LinkEvent] = []
        for await e in s.events { events.append(e) }
        XCTAssertEqual(events, [.rideChanged(ride: id, size: 1424, type: "gravel")])
    }

    /// The ninth session: `profile.get` on a device without it.
    func testReplayProfileUnknownOp() async throws {
        let s8 = v["sessions"]!.array[8]
        XCTAssertEqual(s8["name"]?.string?.hasPrefix("ble: profile.get on a device without it"), true)
        let dev = ScriptedDevice(kind: .ble, script: s8["exchanges"]!.array)
        let s = LinkSession(channel: dev, requestTimeout: 2)
        await s.start()
        try await s.hello()
        let p = try await s.profile()
        XCTAssertNil(p)
        XCTAssertEqual(dev.mismatches, [])
        XCTAssertTrue(dev.finished, "the whole script was used")
    }

    func assertDeviceError(_ err: String, file: StaticString = #filePath, line: UInt = #line,
                           _ body: () async throws -> Void) async {
        do {
            try await body()
            XCTFail("no error, expected \(err)", file: file, line: line)
        } catch let e as LinkError {
            XCTAssertEqual(e, .device(err), file: file, line: line)
        } catch {
            XCTFail("\(error)", file: file, line: line)
        }
    }
}

/// Plays the device side of a vector session: checks each client frame
/// against the script (ids may differ: the client picks them) and answers with
/// the device frames that follow it, with the response id set to the client's.
final class ScriptedDevice: LinkChannel, @unchecked Sendable {
    let kind: LinkKind
    let incoming: AsyncStream<(LinkChan, Data)>
    private let sink: AsyncStream<(LinkChan, Data)>.Continuation
    private let lock = NSLock()
    private var script: [JSON]
    private var pos = 0
    private var _mismatches: [String] = []

    init(kind: LinkKind, script: [JSON]) {
        self.kind = kind
        self.script = script
        (incoming, sink) = AsyncStream<(LinkChan, Data)>.makeStream()
    }

    var mismatches: [String] { lock.withLock { _mismatches } }
    var finished: Bool { lock.withLock { pos >= script.count } }

    func close() async { sink.finish() }

    func send(_ chan: LinkChan, _ frame: Data, withResponse: Bool) async throws {
        if chan == .bulk {
            lock.withLock { stepBulk(frame) }
            return
        }
        let m = try CBOR.decode(frame)
        // Credit acks are optional: never part of the script's flow.
        if m["op"] == "ack" { return }
        lock.withLock { step(m) }
    }

    /// A client chunk (uploads): must equal the script's next client frame.
    private func stepBulk(_ frame: Data) {
        guard pos < script.count, script[pos]["dir"]?.string == "c2d", script[pos]["chunk"] != nil else {
            _mismatches.append("unexpected chunk \(hexString(frame))")
            return
        }
        if hexString(frame) != script[pos]["hex"]!.string! {
            _mismatches.append("chunk \(hexString(frame)) but script has \(script[pos]["hex"]!.string!)")
        }
        pos += 1
        replyFrames(id: nil)
    }

    private func replyFrames(id: CBOR?) {
        while pos < script.count, script[pos]["dir"]?.string == "d2c" {
            let e = script[pos]
            let chan = LinkChan(rawValue: UInt8(e["chan"]!.int!))!
            var frame = hex(e["hex"]!.string!)
            if chan == .ctrl, let id, let r = try? CBOR.decode(frame), r["id"] != nil {
                frame = r.setting("id", id).encoded()
            }
            sink.yield((chan, frame))
            pos += 1
        }
    }

    private func step(_ m: CBOR) {
        // Skip scripted client acks (format checked in testAckFormat).
        while pos < script.count, script[pos]["dir"]?.string == "c2d", script[pos]["decoded"]?["op"]?.string == "ack" {
            pos += 1
        }
        guard pos < script.count, script[pos]["dir"]?.string == "c2d" else {
            _mismatches.append("unexpected request \(m)")
            return
        }
        let expected = script[pos]["decoded"]!.cbor
        if !same(without(m, "id"), without(expected, "id")) {
            _mismatches.append("request \(m) but script has \(expected)")
        }
        pos += 1
        replyFrames(id: m["id"])
    }
}
