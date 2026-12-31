// SPDX-License-Identifier: GPL-3.0-or-later
//
// The destination ops (link-protocol.md 3.10): the requests byte for byte as
// in the vectors, the typed results and events, the name the device keeps,
// paging of nav.recent, and the ride list's `gaps` and `parts` keys (3.5).
import Foundation
import XCTest
@testable import C706Protocol

final class NavTests: XCTestCase {
    func session(_ d: FakeDevice) async throws -> LinkSession {
        let s = LinkSession(channel: d, requestTimeout: 2)
        await s.start()
        _ = try await s.hello()
        return s
    }

    func navDevice() -> FakeDevice {
        let d = FakeDevice()
        d.features = ["rides", "logs", "mint", "routes", "events", "nav"]
        return d
    }

    /// The client's requests of the vectors' destination session, built with
    /// the client's own builders, equal the vectors' bytes.
    func testRequestsEqualTheVectors() throws {
        let v = try loadVectors()
        let ex = v["sessions"]!.array[6]["exchanges"]!.array
        func vector(_ id: Int64) -> String {
            ex.first(where: { $0["dir"]?.string == "c2d" && $0["decoded"]?["id"]?.int == id })!["hex"]!.string!
        }
        XCTAssertEqual(hexString(ControlRequest.navStatus.encoded(id: 2)), vector(2))
        XCTAssertEqual(hexString(ControlRequest.navGoto(lat: 515_883_000, lon: -600_000, name: "Tottenham Hale station")
                .encoded(id: 3)), vector(3))
        XCTAssertEqual(hexString(ControlRequest.navRecent().encoded(id: 7)), vector(7))
        XCTAssertEqual(hexString(ControlRequest.navGoto(lat: 515_362_000, lon: -392_000, name: "Victoria Park, Hackney",
                                                         go: true).encoded(id: 8)), vector(8))
        XCTAssertEqual(hexString(ControlRequest.navCancel.encoded(id: 9)), vector(9))
        XCTAssertEqual(hexString(ControlRequest.navGoto(lat: 515_883_000, lon: -600_000).encoded(id: 14)), vector(14))
        XCTAssertEqual(hexString(ControlRequest.navRecent(offset: 1).encoded(id: 25)), vector(25))
    }

    func testStatusParsing() throws {
        let preview = try NavStatus(CBOR.object([("id", 5), ("ok", true), ("nav", "preview"), ("name", "Kew Gardens"),
                                                 ("dist", 12_400), ("line", true)]))
        XCTAssertEqual(preview, NavStatus(state: "preview", name: "Kew Gardens", distance: 12_400, line: true))
        XCTAssertEqual(preview.kind, .preview)
        XCTAssertTrue(preview.isPending)
        XCTAssertFalse(preview.isGuiding)
        let crow = try NavStatus(CBOR.object([("nav", "crow"), ("name", "Start"), ("left", 950)]))
        XCTAssertEqual(crow.kind, .crow)
        XCTAssertTrue(crow.isGuiding)
        XCTAssertEqual(crow.left, 950)
        // states and reasons added later are kept as text
        let later = try NavStatus(CBOR.object([("nav", "paused"), ("err", "tunnel")]))
        XCTAssertEqual(later.kind, .other)
        XCTAssertEqual(later.state, "paused")
        XCTAssertEqual(later.error, "tunnel")
        XCTAssertFalse(later.isPending)
        XCTAssertThrowsError(try NavStatus(CBOR.object([("ok", true)])))
        XCTAssertThrowsError(try NavStatus(CBOR.object([("nav", 3)])))
        for (state, kind) in [("idle", NavStatus.Kind.idle), ("waiting", .waiting), ("searching", .searching),
                              ("failed", .failed), ("following", .following)] {
            XCTAssertEqual(NavStatus(state: state).kind, kind)
        }
    }

    func testEvents() {
        XCTAssertEqual(LinkEvent(CBOR.object([("evt", "nav"), ("state", "preview"), ("name", "Kew Gardens"),
                                              ("dist", 12_400)]).encoded()),
                       .nav(NavStatus(state: "preview", name: "Kew Gardens", distance: 12_400)))
        XCTAssertEqual(LinkEvent(CBOR.object([("evt", "nav"), ("state", "failed"), ("name", "Kew Gardens"),
                                              ("err", "no way")]).encoded()),
                       .nav(NavStatus(state: "failed", name: "Kew Gardens", error: "no way")))
        XCTAssertEqual(LinkEvent(CBOR.object([("evt", "nav"), ("state", "idle")]).encoded()), .nav(NavStatus(state: "idle")))
        XCTAssertNil(LinkEvent(CBOR.object([("evt", "nav")]).encoded()))
        XCTAssertEqual(LinkEvent(CBOR.object([("evt", "nav_arrived"), ("name", "Kew Gardens")]).encoded()),
                       .navArrived(name: "Kew Gardens"))
        XCTAssertEqual(LinkEvent(CBOR.object([("evt", "nav_arrived")]).encoded()), .navArrived(name: nil))
        // ride_saved with and without the gaps key
        XCTAssertEqual(LinkEvent(CBOR.object([("evt", "ride_saved"), ("ride", "20261230-071500"), ("size", 9),
                                              ("gaps", true)]).encoded()),
                       .rideSaved(ride: "20261230-071500", size: 9, gaps: true))
        XCTAssertEqual(LinkEvent(CBOR.object([("evt", "ride_saved"), ("ride", "20261230-071500"), ("size", 9)]).encoded()),
                       .rideSaved(ride: "20261230-071500", size: 9, gaps: false))
    }

    func testDeviceName() {
        XCTAssertEqual(NavLimits.deviceName("  Kew Gardens \n"), "Kew Gardens")
        XCTAssertNil(NavLimits.deviceName("   "))
        XCTAssertNil(NavLimits.deviceName(nil))
        let long = "Tottenham Hale station, Ferry Lane, Tottenham Hale, London N17 9LR"
        XCTAssertEqual(NavLimits.deviceName(long), "Tottenham Hale station, Ferry Lane, Tottenham Ha")
        // 48 characters as the device counts them, not bytes
        let kanji = String(repeating: "\u{6771}", count: 60)
        XCTAssertEqual(NavLimits.deviceName(kanji)?.unicodeScalars.count, 48)
        XCTAssertTrue(NavLimits.isValid(lat: 900_000_000, lon: -1_800_000_000))
        XCTAssertFalse(NavLimits.isValid(lat: 900_000_001, lon: 0))
        XCTAssertFalse(NavLimits.isValid(lat: 0, lon: 1_800_000_001))
    }

    func testGotoStatusCancelAgainstTheFake() async throws {
        let d = navDevice()
        let s = try await session(d)
        let long = "Tottenham Hale station, Ferry Lane, Tottenham Hale, London N17 9LR"
        let st = try await s.navGoto(lat: 515_883_000, lon: -600_000, name: long)
        XCTAssertEqual(st, "searching")
        // the request carried the name already cut to the device's 48
        XCTAssertEqual(d.requests.last?["name"]?.stringValue, "Tottenham Hale station, Ferry Lane, Tottenham Ha")
        let status = try await s.navStatus()
        XCTAssertEqual(status.name, "Tottenham Hale station, Ferry Lane, Tottenham Ha")
        try await s.navCancel()
        let idle = try await s.navStatus()
        XCTAssertEqual(idle.kind, .idle)
        // no name: the key is left out
        try await s.navGoto(lat: 1, lon: 2, name: "  ")
        XCTAssertNil(d.requests.last?["name"])
        XCTAssertNil(d.requests.last?["go"])
        d.navBusy = true
        do {
            try await s.navGoto(lat: 1, lon: 2)
            XCTFail("not busy")
        } catch let e as LinkError {
            XCTAssertEqual(e, .device("busy"))
        }
    }

    /// A name that needs three bytes a character does not fit a 182-byte
    /// frame at 48 characters: it is cut until the request fits.
    func testGotoFitsTheFrame() async throws {
        let d = navDevice()
        d.frame = 160
        let s = try await session(d)
        try await s.navGoto(lat: 356_812_000, lon: 1_397_671_000, name: String(repeating: "\u{6771}", count: 60))
        let sent = d.requests.last!
        XCTAssertLessThanOrEqual(sent.encoded().count, 160)
        let name = sent["name"]!.stringValue!
        XCTAssertGreaterThan(name.count, 30)
        XCTAssertLessThan(name.count, 48)
    }

    func testFirmwareWithoutNav() async throws {
        let s = try await session(FakeDevice())
        do {
            _ = try await s.navStatus()
            XCTFail("no error")
        } catch let e as LinkError {
            XCTAssertEqual(e, .device("unknown op"))
        }
    }

    func testRecentPages() async throws {
        let d = navDevice()
        let names = ["Tower Bridge", "Kew Gardens", "Greenwich Observatory", "Alexandra Palace", "Richmond Park"]
        d.navRecent = names.enumerated().map { i, n in
            CBOR.object([("lat", .int(515_000_000 + i)), ("lon", .int(-1_000_000 - i)), ("name", .text(n)),
                         ("t", .int(1_798_453_200 - i * 3600))])
        }
        let s = try await session(d)
        let all = try await s.navRecent()
        XCTAssertEqual(all.map(\.name), names)
        XCTAssertEqual(all[1], NavPlace(lat: 515_000_001, lon: -1_000_001, name: "Kew Gardens", time: 1_798_449_600))
        XCTAssertEqual(d.requests.filter { $0["op"] == "nav.recent" }.count, 3)
        d.navRecent = []
        let none = try await s.navRecent()
        XCTAssertEqual(none, [])
        // a row without a name or a time still parses
        XCTAssertEqual(try NavPlace(CBOR.object([("lat", 1), ("lon", -2)])), NavPlace(lat: 1, lon: -2, name: "", time: 0))
        XCTAssertThrowsError(try NavPlace(CBOR.object([("lat", 1)])))
        XCTAssertThrowsError(try NavRecentPage(CBOR.object([("ok", true)])))
    }

    func testRideRowGapsAndParts() throws {
        let plain = try RideRow(CBOR.object([("id", "20261230-071500"), ("start", 1_798_614_900), ("dur", 3600),
                                             ("dist", 30_000), ("size", 9000), ("synced", false)]))
        XCTAssertFalse(plain.gaps)
        XCTAssertEqual(plain.parts, [])
        let gaps = try RideRow(CBOR.object([("id", "20261230-071500"), ("start", nil), ("dur", nil), ("dist", nil),
                                            ("size", 9000), ("synced", false), ("gaps", true)]))
        XCTAssertTrue(gaps.gaps)
        let merged = try RideRow(CBOR.object([("id", "20261230-071500-1"), ("start", 1_798_614_900), ("dur", 7200),
                                              ("dist", 60_000), ("size", 18_000), ("synced", false),
                                              ("parts", ["20261230-071500", "20261230-093000", "../x", 7])]))
        XCTAssertEqual(merged.parts, ["20261230-071500", "20261230-093000"])
        XCTAssertEqual(merged, RideRow(id: "20261230-071500-1", start: 1_798_614_900, duration: 7200, distance: 60_000,
                                       size: 18_000, synced: false, parts: ["20261230-071500", "20261230-093000"]))
    }
}
