// SPDX-License-Identifier: GPL-3.0-or-later
//
// The client side of the route ops (link-protocol.md 3.9, 7.1) against the
// fake device: upload within the credit window, commit, job polling, list,
// duplicates, resume after an abort and after a dropped link, credit timeout,
// device errors, delete; and the helpers.
import Foundation
import XCTest
@testable import C706Protocol

func sampleGPX(_ n: Int) -> Data {
    var s = "<?xml version=\"1.0\"?>\n<gpx><trk><name>Loop</name><trkseg>\n"
    for i in 0..<n { s += "<trkpt lat=\"52.\(6675000 + i * 7)\" lon=\"-0.\(6966000 + i * 11)\"/>\n" }
    return Data((s + "</trkseg></trk></gpx>\n").utf8)
}

final class RouteTests: XCTestCase {
    func session(_ d: FakeDevice) async throws -> LinkSession {
        let s = LinkSession(channel: d, requestTimeout: 2)
        await s.start()
        _ = try await s.hello()
        return s
    }

    func testUploadCommitJobListDelete() async throws {
        let d = FakeDevice()
        let s = try await session(d)
        let gpx = sampleGPX(200)
        let seen = Box<[Int]>([])
        let r = try await s.putRoute(gpx, name: "Hills Loop.gpx") { got, _ in seen.mutate { $0.append(got) } }
        XCTAssertEqual(r, .committed)
        XCTAssertEqual(seen.value.last, gpx.count)
        XCTAssertEqual(d.uploadChunks, (gpx.count + 177) / 178)
        let j = try await s.waitForRouteJob(timeout: 5, poll: 0.01)
        XCTAssertEqual(j, RouteJob(state: .done, name: "Hills Loop.gpx", route: "hills-loop"))
        let rows = try await s.listRoutes()
        XCTAssertEqual(rows.map(\.id), ["hills-loop"])
        XCTAssertEqual(rows[0].ascent, 150)
        // the same file again: nothing sent
        let again = try await s.putRoute(gpx, name: "Copy.gpx")
        XCTAssertEqual(again, .alreadyOnDevice("hills-loop"))
        XCTAssertEqual(d.uploadChunks, (gpx.count + 177) / 178)
        try await s.deleteRoute("hills-loop")
        let left = try await s.listRoutes()
        XCTAssertEqual(left, [])
        do {
            try await s.deleteRoute("hills-loop")
            XCTFail("deleted twice")
        } catch let e as LinkError {
            XCTAssertEqual(e, .device("not found"))
        }
        let puts = d.requests.filter { $0["op"]?.stringValue == "route.put" }
        XCTAssertEqual(puts.first?["sha256"]?.bytesValue, Data(SHA256.hash([UInt8](gpx))))
        XCTAssertNil(puts.first?["fmt"])
    }

    func testTheClientKeepsToTheWindow() async throws {
        let d = FakeDevice()
        d.uploadWindow = 4
        let s = try await session(d)
        let gpx = sampleGPX(120)
        _ = try await s.putRoute(gpx, name: "a.gpx")
        // Every chunk arrived in order (the fake aborts on a gap) and the
        // device never had more than `win` unacknowledged: with win 4 and an
        // ack every 2 chunks the upload completes only if the client waited.
        XCTAssertEqual(d.uploadChunks, (gpx.count + 177) / 178)
        XCTAssertEqual(d.partials.count, 0)
    }

    func testAbortResumesFromTheDevicesOffset() async throws {
        let d = FakeDevice()
        d.uploadAbortAfter = (5, "gap")
        let s = try await session(d)
        let gpx = sampleGPX(200)
        let r = try await s.putRoute(gpx, name: "b.gpx")
        XCTAssertEqual(r, .committed)
        XCTAssertEqual(d.putOffsets, [0, 4 * 178])
        let j = try await s.waitForRouteJob(timeout: 5, poll: 0.01)
        XCTAssertEqual(j.state, .done)
    }

    func testDroppedLinkThenResumeOnTheNextSession() async throws {
        let d = FakeDevice()
        d.uploadDisconnectAfter = 7
        let s = try await session(d)
        let gpx = sampleGPX(200)
        do {
            _ = try await s.putRoute(gpx, name: "c.gpx")
            XCTFail("no error")
        } catch let e as LinkError {
            XCTAssertEqual(e, .disconnected)
        }
        // a new link to the same device state
        let d2 = FakeDevice()
        d2.partials = d.partials
        let s2 = try await session(d2)
        let r = try await s2.putRoute(gpx, name: "c.gpx")
        XCTAssertEqual(r, .committed)
        XCTAssertEqual(d2.putOffsets, [6 * 178])
    }

    func testNoAckTimesOut() async throws {
        let d = FakeDevice()
        d.withholdAcks = true
        d.uploadWindow = 4
        let s = try await session(d)
        do {
            _ = try await s.putRoute(sampleGPX(200), name: "d.gpx", ackTimeout: 0.1, attempts: 2)
            XCTFail("no error")
        } catch let e as LinkError {
            XCTAssertEqual(e, .uploadInterrupted("timeout"))
        }
        XCTAssertEqual(d.putOffsets.count, 2)            // put again once, resumed
        XCTAssertGreaterThan(d.putOffsets[1], 0)
    }

    func testDeviceErrorsAndAFailedConversion() async throws {
        let d = FakeDevice()
        let s = try await session(d)
        do {
            _ = try await s.putRoute(Data("x".utf8), name: "notes.txt")
            XCTFail("no error")
        } catch let e as LinkError {
            XCTAssertEqual(e, .device("bad format"))
        }
        let bad = Data("<bad></bad>".utf8)
        _ = try await s.putRoute(bad, name: "bad.gpx")
        do {
            _ = try await s.putRoute(sampleGPX(10), name: "other.gpx")
            XCTFail("not busy")
        } catch let e as LinkError {
            XCTAssertEqual(e, .device("busy"))
        }
        let j = try await s.waitForRouteJob(timeout: 5, poll: 0.01)
        XCTAssertEqual(j, RouteJob(state: .failed, name: "bad.gpx", error: "no route points in the file"))
        let idle = try await session(FakeDevice()).routeJob()
        XCTAssertEqual(idle.state, .idle)
    }

    func testEventsAndHelpers() throws {
        XCTAssertEqual(LinkEvent(CBOR.object([("evt", "route_added"), ("route", "a"), ("name", "A")]).encoded()),
                       .routeAdded(route: "a", name: "A"))
        XCTAssertEqual(LinkEvent(CBOR.object([("evt", "route_failed"), ("name", "a.gpx"), ("err", "x")]).encoded()),
                       .routeFailed(name: "a.gpx", error: "x"))
        XCTAssertEqual(RouteLimits.format(ofName: "A.GPX"), "gpx")
        XCTAssertNil(RouteLimits.format(ofName: "a.tcx"))
        XCTAssertEqual(RouteLimits.format(sniffing: Data([0x0E, 0x10, 0, 0, 0, 0, 0, 0, 0x2E, 0x46, 0x49, 0x54])), "fit")
        XCTAssertEqual(RouteLimits.format(sniffing: Data("C7R1....".utf8)), "c7r")
        XCTAssertEqual(RouteLimits.format(sniffing: Data("<?xml version=\"1.0\"?><gpx>".utf8)), "gpx")
        XCTAssertNil(RouteLimits.format(sniffing: Data([0, 1, 2])))
        XCTAssertEqual(RouteLimits.deviceName("Strava Route 123.gpx", format: "gpx"), "Strava Route 123.gpx")
        XCTAssertEqual(RouteLimits.deviceName(String(repeating: "x", count: 100), format: "fit").count, 64)
        XCTAssertEqual(RouteLimits.deviceName("  ", format: "gpx"), "route.gpx")
        XCTAssertTrue(RouteRow.isValidID("hills-loop-2"))
        XCTAssertFalse(RouteRow.isValidID("-a"))
        XCTAssertFalse(RouteRow.isValidID("A"))
        XCTAssertFalse(RouteRow.isValidID(String(repeating: "a", count: 41)))
    }
}

final class Box<T>: @unchecked Sendable {
    private let lock = NSLock()
    private var v: T
    init(_ v: T) { self.v = v }
    var value: T { lock.withLock { v } }
    func mutate(_ f: (inout T) -> Void) { lock.withLock { f(&v) } }
}
