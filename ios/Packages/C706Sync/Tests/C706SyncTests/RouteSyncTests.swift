// SPDX-License-Identifier: GPL-3.0-or-later
import C706Protocol
import Foundation
import XCTest
@testable import C706Sync

/// A device with the route ops only (and info): uploads acknowledged every
/// 16 chunks and at the end, conversions that finish on the first route.job,
/// switches for refusals, a failed conversion and a dropped link.
final class RouteDevice: LinkChannel, @unchecked Sendable {
    let kind = LinkKind.ble
    let incoming: AsyncStream<(LinkChan, Data)>
    private let sink: AsyncStream<(LinkChan, Data)>.Continuation
    private let lock = NSLock()
    var routes: [(id: String, name: String, sha: Data)] = []
    var features: [CBOR] = ["rides", "routes"]
    var refuse: [String: String] = [:]         // file name -> err
    var failConversion: Set<String> = []
    var dropAfterChunks: Int?
    var kept: [Data: Data] = [:]
    private var up: (name: String, size: Int, sha: Data, seq: UInt16)?
    private var job: CBOR = CBOR.object([("state", "idle")])
    private(set) var chunks = 0
    private(set) var offsets: [Int] = []

    init() { (incoming, sink) = AsyncStream<(LinkChan, Data)>.makeStream() }

    func close() async { sink.finish() }

    func send(_ chan: LinkChan, _ frame: Data, withResponse: Bool) async throws {
        try lock.withLock {
            if chan == .bulk { return try bulk(frame) }
            try ctrl(frame)
        }
    }

    private func bulk(_ frame: Data) throws {
        let c = try BulkChunk(parsing: frame)
        guard var u = up, c.seq == u.seq else { return }
        chunks += 1
        if let n = dropAfterChunks, chunks == n {
            dropAfterChunks = nil
            sink.finish()
            return
        }
        kept[u.sha, default: Data()].append(c.payload)
        u.seq &+= 1
        up = u
        if c.isLast || u.seq % 16 == 0 {
            sink.yield((.ctrl, CBOR.object([("op", "ack"), ("xfer", 1), ("seq", .int(Int(u.seq &- 1)))]).encoded()))
        }
    }

    private func ctrl(_ frame: Data) throws {
        let m = try CBOR.decode(frame)
        guard let id = m["id"] else { return }
        func ok(_ r: [(String, CBOR)] = []) {
            sink.yield((.ctrl, CBOR.object([("id", id), ("ok", .bool(true))] + r).encoded()))
        }
        func fail(_ e: String) { sink.yield((.ctrl, CBOR.object([("id", id), ("ok", false), ("err", .text(e))]).encoded())) }
        switch m["op"]?.stringValue ?? "" {
        case "info":
            ok([("proto", 0), ("fw", "0.1.0"), ("board", "sim"), ("dev", "sim"), ("bat", nil), ("free_kb", nil),
                ("frame", 182), ("rec", "stopped"), ("auth", true), ("time", nil), ("feat", .array(features))])
        case "route.put":
            let name = m["name"]!.stringValue!
            let sha = m["sha256"]!.bytesValue!
            if let e = refuse[name] { return fail(e) }
            if let r = routes.first(where: { $0.sha == sha }) { return ok([("route", .text(r.id))]) }
            let have = kept[sha]?.count ?? 0
            kept = [sha: kept[sha] ?? Data()]
            offsets.append(have)
            up = (name, m["size"]!.intValue!, sha, 0)
            ok([("xfer", 1), ("offset", .int(have)), ("win", 32)])
        case "route.commit":
            guard let u = up else { return fail("no upload") }
            up = nil
            guard kept[u.sha]?.count == u.size else { return fail("incomplete") }
            kept[u.sha] = nil
            let rid = (u.name as NSString).deletingPathExtension.lowercased()
            if failConversion.contains(u.name) {
                job = CBOR.object([("state", "failed"), ("name", .text(u.name)), ("err", "no route points in the file")])
            } else {
                routes.append((rid, u.name, u.sha))
                job = CBOR.object([("state", "done"), ("name", .text(u.name)), ("route", .text(rid))])
            }
            ok()
        case "route.job":
            ok((job.mapValue ?? []).map { ($0.key, $0.value) })
        case "route.list":
            ok([("routes", .array(routes.map {
                CBOR.object([("id", .text($0.id)), ("name", .text($0.name)), ("dist", 1000), ("asc", nil),
                             ("climbs", 0), ("active", false)])
            }))])
        case "route.del":
            routes.removeAll { $0.id == m["route"]?.stringValue }
            ok()
        default:
            fail("unknown op")
        }
    }
}

final class RouteSyncTests: XCTestCase {
    var dir: URL!

    override func setUpWithError() throws {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("c706-routes-\(UUID().uuidString)")
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: dir)
    }

    func gpx(_ n: Int) -> Data {
        var s = "<?xml version=\"1.0\"?><gpx><trk><trkseg>\n"
        for i in 0..<n { s += "<trkpt lat=\"52.\(6675000 + i)\" lon=\"-0.\(6966000 + i)\"/>\n" }
        return Data((s + "</trkseg></trk></gpx>").utf8)
    }

    func session(_ d: RouteDevice) async -> LinkSession {
        let s = LinkSession(channel: d, requestTimeout: 2)
        await s.start()
        return s
    }

    func testInboxFilesLinksAndSniffing() throws {
        let inbox = try RouteInbox(dir: dir)
        let a = try inbox.addFile(data: gpx(5), name: "Morning Loop.gpx", now: Date(timeIntervalSince1970: 10))
        XCTAssertEqual(a.fmt, "gpx")
        XCTAssertEqual(a.state, .waiting)
        let b = try inbox.addFile(data: gpx(3), name: "route-from-strava", now: Date(timeIntervalSince1970: 20))
        XCTAssertEqual(b.fmt, "gpx")
        XCTAssertEqual(b.name, "route-from-strava.gpx")
        XCTAssertThrowsError(try inbox.addFile(data: Data("hello".utf8), name: "notes.txt")) {
            XCTAssertEqual($0 as? RouteInboxError, .notARoute("notes.txt"))
        }
        XCTAssertThrowsError(try inbox.addFile(data: Data(), name: "x.gpx"))
        let l = try inbox.addLink(URL(string: "https://www.strava.com/routes/3141592653589793")!,
                                  now: Date(timeIntervalSince1970: 30))
        XCTAssertEqual(l.state, .needsFile)
        XCTAssertEqual(l.error, RouteInbox.stravaGuidance)
        let other = try inbox.addLink(URL(string: "https://maps.example.org/r/1")!, now: Date(timeIntervalSince1970: 40))
        XCTAssertNotEqual(other.error, RouteInbox.stravaGuidance)
        XCTAssertTrue(RouteInbox.isStravaRoute(URL(string: "https://strava.app.link/abc")!))
        XCTAssertFalse(RouteInbox.isStravaRoute(URL(string: "https://www.strava.com/activities/1")!))
        // a second RouteInbox on the same folder (the extension and the app) sees the same entries
        let again = try RouteInbox(dir: dir)
        XCTAssertEqual(again.items().map(\.id), [a.id, b.id, l.id, other.id])
        XCTAssertEqual(again.pending().map(\.id), [a.id, b.id])
        XCTAssertEqual(try again.data(of: a), gpx(5))
        again.remove(b.id)
        XCTAssertEqual(inbox.items().count, 3)
    }

    func testRunSendsWaitsAndLists() async throws {
        let inbox = try RouteInbox(dir: dir)
        let a = try inbox.addFile(data: gpx(300), name: "Hills.gpx")
        let b = try inbox.addFile(data: gpx(10), name: "Empty.gpx")
        let c = try inbox.addFile(data: gpx(20), name: "Huge.gpx")
        try inbox.addLink(URL(string: "https://www.strava.com/routes/1")!)
        let d = RouteDevice()
        d.failConversion = ["Empty.gpx"]
        d.refuse = ["Huge.gpx": "no space"]
        let sync = RouteSync(inbox: inbox, poll: 0.01)
        let s = await session(d)
        let report = await sync.run(s)
        XCTAssertNil(report.stoppedBy)
        XCTAssertEqual(report.sent, [a.id: "hills"])
        XCTAssertEqual(Set(report.failed.keys), [b.id, c.id])
        XCTAssertEqual(report.deviceRoutes?.map(\.id), ["hills"])
        let items = Dictionary(uniqueKeysWithValues: inbox.items().map { ($0.id, $0) })
        XCTAssertEqual(items[a.id]?.state, .sent)
        XCTAssertEqual(items[a.id]?.route, "hills")
        XCTAssertEqual(items[b.id]?.error, "The C706 could not use this file: no route points in the file.")
        XCTAssertEqual(items[c.id]?.error, "The C706's storage is full. Delete rides or routes on it.")
        XCTAssertThrowsError(try inbox.data(of: items[a.id]!))      // the bytes went with the route
        // nothing pending: the next run only lists
        let r2 = await sync.run(s)
        XCTAssertEqual(r2.sent, [:])
        XCTAssertEqual(r2.deviceRoutes?.count, 1)
    }

    func testDroppedLinkResumesOnTheNextConnection() async throws {
        let inbox = try RouteInbox(dir: dir)
        let a = try inbox.addFile(data: gpx(400), name: "Long.gpx")
        let d1 = RouteDevice()
        d1.dropAfterChunks = 20
        let sync = RouteSync(inbox: inbox, poll: 0.01)
        let r1 = await sync.run(await session(d1))
        XCTAssertNotNil(r1.stoppedBy)
        XCTAssertEqual(inbox.items().first?.state, .waiting)
        let d2 = RouteDevice()
        d2.kept = d1.kept
        let s2 = await session(d2)
        let r2 = await sync.run(s2)
        XCTAssertNil(r2.stoppedBy)
        XCTAssertEqual(r2.sent, [a.id: "long"])
        XCTAssertEqual(d2.offsets, [19 * 178])
        // already there (e.g. sent from another phone): no bytes
        let b = try inbox.addFile(data: gpx(400), name: "Long again.gpx")
        let r3 = await sync.run(s2)
        XCTAssertEqual(r3.sent, [b.id: "long"])
        XCTAssertEqual(inbox.items().first { $0.id == b.id }?.state, .alreadyThere)
    }

    func testOldFirmwareWithoutRoutes() async throws {
        let inbox = try RouteInbox(dir: dir)
        try inbox.addFile(data: gpx(5), name: "a.gpx")
        let d = RouteDevice()
        d.features = ["rides"]
        let r = await RouteSync(inbox: inbox).run(await session(d))
        XCTAssertEqual(r.stoppedBy, "The C706's firmware does not take routes yet. Update it.")
        XCTAssertEqual(inbox.pending().count, 1)
    }
}
