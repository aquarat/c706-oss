// SPDX-License-Identifier: GPL-3.0-or-later
//
// Integration test against the desktop simulator's TCP link
// (python -m sim.run --link-port 7060, docs/design/link-protocol.md 1.2).
// Runs only when C706_SIM_LINK=host:port is set (tools/ios-test.sh sets it
// with C706_SIM_START=1); otherwise it skips. It does not change the
// simulator's rides (no ride.ack or ride.del with a correct CRC); the route
// test uploads tests/data/route/upload.gpx and deletes the route again; the
// destination test hands the simulator's app a place and cancels it.
import C706Protocol
import Foundation
import XCTest
@testable import C706Transport

final class SimLinkTests: XCTestCase {
    func endpoint() throws -> (String, UInt16) {
        guard let s = ProcessInfo.processInfo.environment["C706_SIM_LINK"], !s.isEmpty else {
            throw XCTSkip("C706_SIM_LINK not set: no simulator to talk to")
        }
        let parts = s.split(separator: ":")
        guard parts.count == 2, let port = UInt16(parts[1]) else {
            XCTFail("C706_SIM_LINK must be host:port, got \(s)")
            throw XCTSkip("bad C706_SIM_LINK")
        }
        return (String(parts[0]), port)
    }

    func testSessionAgainstSimulator() async throws {
        let (host, port) = try endpoint()
        let ch = try await TCPLink.connect(host: host, port: port, timeout: 5)
        let s = LinkSession(channel: ch, requestTimeout: 5, transferIdleTimeout: 10)
        await s.start()

        let info = try await s.hello()
        XCTAssertEqual(info.proto, 0)
        XCTAssertFalse(info.auth, "TCP sessions start unauthenticated")
        do {
            _ = try await s.listRides()
            XCTFail("ride.list before auth")
        } catch let e as LinkError {
            XCTAssertEqual(e, .device("unauthorized"))
        }
        try await s.authenticate(key: LinkAuth.developmentKey)
        let after = try await s.hello()
        XCTAssertTrue(after.auth)
        try await s.setTime()
        let status = try await s.status()
        let rides = try await s.listRides()
        XCTAssertEqual(rides.count, status.rides)
        let unsynced = try await s.listRides(unsynced: true)
        XCTAssertEqual(unsynced.count, status.unsynced)
        print("sim: \(info.board) fw \(info.fw), \(rides.count) rides, \(unsynced.count) unsynced")

        for r in rides.prefix(3) {
            let (data, crc) = try await s.fetchRide(r.id)
            XCTAssertEqual(data.count, r.size, r.id)
            XCTAssertEqual(CRC32.checksum(data), crc, r.id)
            if data.count >= 12 {
                XCTAssertEqual(String(decoding: data[8..<12], as: UTF8.self), ".FIT", r.id)
            }
            // Resume from the middle gives the same file.
            let half = data.prefix(data.count / 2)
            let (again, _) = try await s.fetchRide(r.id, resume: half)
            XCTAssertEqual(again, data, r.id)
            // A wrong CRC is refused and marks nothing.
            do {
                try await s.ackRide(r.id, crc32: crc ^ 1)
                XCTFail()
            } catch let e as LinkError {
                XCTAssertEqual(e, .device("crc mismatch"))
            }
        }
        // BLE-sized frames over TCP.
        let small = try await s.hello(frame: 160)
        XCTAssertEqual(small.frame, 160)
        if let r = rides.first {
            let (data, _) = try await s.fetchRide(r.id)
            XCTAssertEqual(data.count, r.size)
        }
        await s.close()
    }

    func testRouteUploadAgainstSimulator() async throws {
        let (host, port) = try endpoint()
        guard let repo = ProcessInfo.processInfo.environment["C706_REPO"], !repo.isEmpty else {
            throw XCTSkip("C706_REPO not set: no fixture")
        }
        let gpx = try Data(contentsOf: URL(fileURLWithPath: repo + "/tests/data/route/upload.gpx"))
        let ch = try await TCPLink.connect(host: host, port: port, timeout: 5)
        let s = LinkSession(channel: ch, requestTimeout: 5)
        await s.start()
        _ = try await s.hello()
        try await s.authenticate(key: LinkAuth.developmentKey)
        let info = try await s.hello(frame: 182)               // BLE-sized chunks
        guard info.features.contains("routes") else { throw XCTSkip("simulator without route ops") }
        for r in try await s.listRoutes() where r.id == "upload" { try await s.deleteRoute(r.id) }
        let r = try await s.putRoute(gpx, name: "upload.gpx")
        XCTAssertEqual(r, .committed)
        let job = try await s.waitForRouteJob(timeout: 60, poll: 0.2)
        XCTAssertEqual(job.state, .done, job.error ?? "")
        XCTAssertEqual(job.route, "upload")
        let rows = try await s.listRoutes()
        let row = try XCTUnwrap(rows.first { $0.id == "upload" })
        XCTAssertEqual(row.name, "Upload test loop")
        XCTAssertGreaterThan(row.distance, 3900)
        let again = try await s.putRoute(gpx, name: "copy.gpx")
        XCTAssertEqual(again, .alreadyOnDevice("upload"))
        try await s.deleteRoute("upload")
        await s.close()
    }

    /// The destination ops (link-protocol.md 3.10) against the simulator's
    /// running app: the place goes in with the device's own checks, the
    /// state names it, Cancel drops the request, the recent list answers.
    func testDestinationAgainstSimulator() async throws {
        let (host, port) = try endpoint()
        let ch = try await TCPLink.connect(host: host, port: port, timeout: 5)
        let s = LinkSession(channel: ch, requestTimeout: 5)
        await s.start()
        _ = try await s.hello()
        try await s.authenticate(key: LinkAuth.developmentKey)
        let info = try await s.hello(frame: 182)
        guard info.features.contains(NavLimits.feature) else { throw XCTSkip("simulator without destination ops") }
        let name = "Tower Bridge (link test)"
        let first = try await s.navGoto(lat: 515_055_000, lon: -754_000, name: name)
        XCTAssertFalse(first.isEmpty)
        let pending = try await s.navStatus()
        print("sim: nav.goto -> \(first), then \(pending.state)")
        // waiting for a fix, searching, a plan to preview or a refusal: a request either way
        XCTAssertTrue(pending.isPending, pending.state)
        XCTAssertEqual(pending.name, name)
        try await s.navCancel()
        let after = try await s.navStatus()
        XCTAssertFalse(after.isPending, after.state)
        try await s.navCancel()                                 // nothing to cancel: still ok
        // a place is listed when guidance starts, not when it is sent
        let recent = try await s.navRecent()
        XCTAssertFalse(recent.contains { $0.name == name })
        for bad in [ControlRequest.navGoto(lat: 915_883_000, lon: 0), ControlRequest("nav.goto", [("lat", "51.5"), ("lon", "0")])] {
            do {
                try await s.request(bad)
                XCTFail("no error")
            } catch let e as LinkError {
                XCTAssertEqual(e, .device("bad request"))
            }
        }
        await s.close()
    }
}
