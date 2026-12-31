// SPDX-License-Identifier: GPL-3.0-or-later
//
// The reader, the summary, the figures, the graphs and the totals against
// the C706's own results for the same files: tests/fixtures/ride_summary/
// (FIT files written with the device's code, expected.json from the
// device's history, summary, ride_graphs and series modules; made by
// make_fixtures.py, kept in step by tests/test_ride_summary_fixtures.py).
import Foundation
import XCTest
@testable import C706Rides

func fixtureDir() throws -> URL {
    if let repo = ProcessInfo.processInfo.environment["C706_REPO"], !repo.isEmpty {
        let d = URL(fileURLWithPath: repo).appendingPathComponent("tests/fixtures/ride_summary")
        if FileManager.default.fileExists(atPath: d.appendingPathComponent("expected.json").path) { return d }
    }
    var dir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    for _ in 0..<8 {
        let d = dir.appendingPathComponent("tests/fixtures/ride_summary")
        if FileManager.default.fileExists(atPath: d.appendingPathComponent("expected.json").path) { return d }
        dir = dir.deletingLastPathComponent()
    }
    throw XCTSkip("tests/fixtures/ride_summary/expected.json not found")
}

final class FixtureTests: XCTestCase {
    var dir: URL!
    var expected: [String: Any] = [:]
    var files: [String: [String: Any]] = [:]

    override func setUpWithError() throws {
        dir = try fixtureDir()
        let d = try Data(contentsOf: dir.appendingPathComponent("expected.json"))
        expected = try XCTUnwrap(JSONSerialization.jsonObject(with: d) as? [String: Any])
        files = try XCTUnwrap(expected["files"] as? [String: [String: Any]])
    }

    func ride(_ name: String) throws -> (RideFile, [String: Any]) {
        let e = try XCTUnwrap(files[name], name)
        let data = try Data(contentsOf: dir.appendingPathComponent(name))
        XCTAssertEqual(data.count, e["size"] as? Int, name)
        let r = try RideFile(data: data, id: try XCTUnwrap(e["id"] as? String))
        return (r, e)
    }

    static func int(_ v: Any?) -> Int? { (v as? NSNumber)?.intValue }
    static func dbl(_ v: Any?) -> Double? { (v as? NSNumber)?.doubleValue }

    // MARK: the reader

    func testEveryFixtureIsListed() throws {
        let fits = try FileManager.default.contentsOfDirectory(atPath: dir.path).filter { $0.hasSuffix(".fit") }
        XCTAssertEqual(Set(fits), Set(files.keys))
        XCTAssertGreaterThanOrEqual(fits.count, 12)
    }

    func testReaderCountsAsTheIndependentReader() throws {
        for name in files.keys.sorted() {
            let (r, e) = try ride(name)
            let f = try XCTUnwrap(e["fit"] as? [String: Any])
            XCTAssertEqual(r.fit.crcValid, f["crc_ok"] as? Bool, name)
            XCTAssertFalse(r.fit.truncated, name)
            XCTAssertEqual(r.fit.headerSize, f["header_size"] as? Int, name)
            XCTAssertEqual(r.fit.dataSize, f["data_size"] as? Int, name)
            let counts = try XCTUnwrap(f["messages"] as? [String: Int])
            var mine: [String: Int] = [:]
            for m in r.fit.messages { mine[String(m.global), default: 0] += 1 }
            XCTAssertEqual(mine, counts, name)
            XCTAssertEqual(r.samples.count, f["records"] as? Int, name)
            XCTAssertEqual(r.laps.count, f["laps"] as? Int, name)
            XCTAssertEqual(r.events.count, f["events"] as? Int, name)
            XCTAssertEqual(r.sessions, f["sessions"] as? Int, name)
            XCTAssertEqual(r.samples.filter { $0.lat != nil && $0.lon != nil }.count, f["records_with_position"] as? Int, name)
            XCTAssertEqual(r.track.count, f["records_with_position"] as? Int, name)
            let ebike = r.fit.all(FIT.record).filter { m in (117...120).contains { m[UInt8($0)] != nil } }.count
            XCTAssertEqual(ebike, f["records_with_ebike"] as? Int, name)
            XCTAssertEqual(r.samples.first?.timestamp, f["first_record_ts"] as? Int, name)
            XCTAssertEqual(r.samples.last?.timestamp, f["last_record_ts"] as? Int, name)
            if let te = f["timer_events"] as? [[Int]] {
                let mine = r.events.filter { $0.event == 0 }.map { [$0.timestamp ?? -1, 0, $0.type ?? -1] }
                XCTAssertEqual(mine, te, name)
            }
            let sp = try XCTUnwrap(f["sport"] as? [String: Int])
            XCTAssertEqual(r.sport.0, sp["sport"], name)
            XCTAssertEqual(r.sport.1, sp["sub_sport"], name)
            XCTAssertEqual(r.fit.bigEndianDefinitions, f["big_endian_definitions"] as? Int, name)
            if let note = f["save_note"] as? [String: Any] {
                XCTAssertEqual(r.saveNote?.records, note["records"] as? Int, name)
                XCTAssertEqual(r.saveNote?.seconds, note["seconds"] as? Int, name)
                XCTAssertEqual(r.saveNote?.failedWrites, note["write_errors"] as? Int, name)
            } else {
                XCTAssertNil(r.saveNote, name)
            }
            if let dev = f["developer"] as? [String: Any] {
                XCTAssertEqual(r.fit.developerFields, (dev["fields"] as? [Any])?.count, name)
                XCTAssertEqual(r.fit.all(FIT.developerDataID).count, dev["data_ids"] as? Int, name)
                XCTAssertEqual(r.fit.all(FIT.fieldDescription).count, dev["field_descriptions"] as? Int, name)
                XCTAssertEqual(r.fit.all(FIT.record).filter { $0.developerBytes > 0 }.count,
                               dev["records_with_dev_data"] as? Int, name)
            } else {
                XCTAssertEqual(r.fit.developerFields, 0, name)
            }
            if let z = e["zones_s"] as? [String: Any] {
                XCTAssertEqual(r.hrZoneSeconds, (z["hr"] as? [NSNumber])?.map { Int($0.doubleValue.rounded()) }, name)
                XCTAssertEqual(r.powerZoneSeconds, (z["power"] as? [NSNumber])?.map { Int($0.doubleValue.rounded()) }, name)
            } else {
                XCTAssertNil(r.hrZoneSeconds, name)
            }
        }
    }

    func testTheSaveNoteFileIsSavedWithGapsAndTheMergedFileIsNot() throws {
        XCTAssertTrue(try ride("partial.fit").0.summary.gaps)
        XCTAssertNotNil(try ride("partial.fit").0.saveNote)
        let m = try ride("merged.fit").0
        XCTAssertFalse(m.summary.gaps)
        // the join: a timer stop_all and a start between the parts
        XCTAssertTrue(m.events.contains { $0.event == 0 && $0.type == 4 })
        XCTAssertEqual(m.laps.map(\.index), [0, 1, 2])
        XCTAssertTrue(try ride("nosession.fit").0.summary.partial)
    }

    func testEveryRideType() throws {
        let want: [String: RideType?] = ["type_road.fit": .road, "type_gravel.fit": .gravel, "type_mtb.fit": .mtb,
                                         "type_ebike.fit": .ebike, "type_emtb.fit": .emtb, "type_indoor.fit": .indoor,
                                         "type_none.fit": nil]
        for (name, t) in want {
            let r = try ride(name).0
            XCTAssertEqual(r.summary.type, t, name)
        }
        XCTAssertTrue(try ride("type_indoor.fit").0.track.isEmpty)
    }

    // MARK: the summary

    /// The summary against the device's (Derive's result, and the record
    /// Menu > Rides keeps), field by field.
    func testSummaryAsTheDevice() throws {
        for name in files.keys.sorted() {
            let (r, e) = try ride(name)
            for key in ["derived", "summary"] {
                let d = try XCTUnwrap(e[key] as? [String: Any], name)
                let s = r.summary
                func eq(_ mine: Int?, _ k: String, line: UInt = #line) {
                    XCTAssertEqual(mine, FixtureTests.int(d[k]), "\(name) \(key).\(k)", line: line)
                }
                func eqd(_ mine: Double?, _ k: String, line: UInt = #line) {
                    let want = FixtureTests.dbl(d[k])
                    if let mine, let want {
                        XCTAssertEqual(mine, want, accuracy: 1e-9, "\(name) \(key).\(k)", line: line)
                    } else {
                        XCTAssertEqual(mine == nil, want == nil, "\(name) \(key).\(k): \(String(describing: mine)) / \(String(describing: want))", line: line)
                    }
                }
                XCTAssertEqual(s.id, d["id"] as? String, name)
                eq(s.start, "start")
                eq(s.tz, "tz")
                XCTAssertEqual(s.partial, d["partial"] as? Bool, "\(name) partial")
                XCTAssertEqual(s.gaps, d["gaps"] as? Bool, "\(name) gaps")
                eq(s.size, "size")
                eq(s.elapsed, "elapsed")
                eq(s.timer, "timer")
                eq(s.moving, "moving")
                eq(s.dist, "dist")
                eq(s.ascent, "ascent")
                eq(s.descent, "descent")
                eqd(s.speedAvg, "speed_avg")
                eqd(s.speedMax, "speed_max")
                eq(s.powerAvg, "power_avg")
                eq(s.powerMax, "power_max")
                eq(s.np, "np")
                eq(s.work, "work")
                eq(s.hrAvg, "hr_avg")
                eq(s.hrMax, "hr_max")
                eq(s.cadAvg, "cad_avg")
                eq(s.cadMax, "cad_max")
                eq(s.kcal, "kcal")
                eq(s.laps, "laps")
                eqd(s.tss, "tss")
                eqd(s.intensity, "if")
                eq(s.altMax, "alt_max")
                eq(s.tempAvg, "temp_avg")
                eq(s.tempMax, "temp_max")
                XCTAssertEqual(s.type?.rawValue, d["type"] as? String, "\(name) type")
            }
        }
    }

    func testTilesAndHeadingAsTheDevice() throws {
        let imperial12 = RideUnits(distance: .imperial, altitude: .imperial, temperature: .imperial, clock24: false)
        for name in files.keys.sorted() {
            let (r, e) = try ride(name)
            for (key, u) in [("tiles_metric", RideUnits.metric), ("tiles_imperial", RideUnits.imperial)] {
                let want = try XCTUnwrap(e[key] as? [[String]], name)
                let mine = SummaryFormat.tiles(r.summary, u).map { [$0.label, $0.text, $0.suffix] }
                XCTAssertEqual(mine, want, "\(name) \(key)")
            }
            XCTAssertEqual(try XCTUnwrap(e["head_metric"] as? [String]), {
                let h = SummaryFormat.heading(r.summary, .metric)
                return [h.0, h.1]
            }(), name)
            XCTAssertEqual(try XCTUnwrap(e["head_imperial_12h"] as? [String]), {
                let h = SummaryFormat.heading(r.summary, imperial12)
                return [h.0, h.1]
            }(), name)
            XCTAssertEqual(RideChannel.offered(r.summary).map(\.rawValue), e["channels"] as? [Int], name)
        }
    }

    // MARK: the graphs

    func testGraphColumnsAsTheDevice() throws {
        let names = ["hr", "power", "alt", "temp", "speed"]
        for name in files.keys.sorted() {
            let (r, e) = try ride(name)
            guard let want = e["series"] as? [String: Any] else {
                XCTAssertNil(RideSeries.build(r), name)
                continue
            }
            let w = try XCTUnwrap(want["w"] as? Int)
            let s = try XCTUnwrap(RideSeries.build(r, width: w), name)
            XCTAssertEqual(s.records, want["records"] as? Int, name)
            XCTAssertEqual(s.n, want["n"] as? Int, name)
            XCTAssertEqual(s.dist, want["dist"] as? Int, name)
            XCTAssertEqual(s.tDist, want["t_dist"] as? [Int], "\(name) t_dist")
            XCTAssertEqual(s.dTime, want["d_time"] as? [Int], "\(name) d_time")
            let chans = try XCTUnwrap(want["channels"] as? [String: Any])
            for (c, cn) in names.enumerated() {
                let ch = chans[cn] as? [String: Any]
                let st = ch?["stats"] as? [Int]
                XCTAssertEqual(s.stats[c].map { [$0.min, $0.mean, $0.max] }, st, "\(name) \(cn) stats")
                XCTAssertEqual(s.t[c], ch?["t"] as? [Int], "\(name) \(cn) t")
                XCTAssertEqual(s.d[c], ch?["d"] as? [Int], "\(name) \(cn) d")
            }
        }
    }

    // MARK: totals

    func testTotalsAsTheDevice() throws {
        let cases = try XCTUnwrap(expected["totals"] as? [[String: Any]])
        XCTAssertFalse(cases.isEmpty)
        for c in cases {
            let name = c["name"] as? String ?? "?"
            let rides = try XCTUnwrap(c["rides"] as? [[String: Any]]).map { r in
                TotalsRide(id: r["id"] as? String ?? "", start: FixtureTests.int(r["start"]), tz: FixtureTests.int(r["tz"]) ?? 0,
                           moving: FixtureTests.int(r["moving"]), dist: FixtureTests.int(r["dist"]),
                           ascent: FixtureTests.int(r["ascent"]), type: (r["type"] as? String).flatMap(RideType.init(rawValue:)))
            }
            let got = RideTotals.compute(rides, now: FixtureTests.int(c["now_utc"]), tzMin: FixtureTests.int(c["tz_min"]) ?? 0)
            let want = try XCTUnwrap(c["expected"] as? [[Any]])
            XCTAssertEqual(got.count, want.count, name)
            for (g, w) in zip(got, want) {
                XCTAssertEqual(g.period.rawValue, w[0] as? String, name)
                XCTAssertEqual([g.total.rides, g.total.dist, g.total.moving, g.total.ascent],
                               w[1...].map { FixtureTests.int($0) ?? -1 }, "\(name) \(g.period)")
                // the per-type totals add up to the period's
                let sum = g.byType.reduce(into: Total()) { acc, t in
                    acc.rides += t.total.rides
                    acc.dist += t.total.dist
                    acc.moving += t.total.moving
                    acc.ascent += t.total.ascent
                }
                XCTAssertEqual(sum, g.total, "\(name) \(g.period) by type")
            }
        }
    }

    func testProfileZonesFromTheFixture() throws {
        let p = try XCTUnwrap(expected["profile"] as? [String: Any])
        let z = RideZones(hr: p["hr_zones"] as? [Int], power: p["power_zones"] as? [Int])
        XCTAssertNotNil(z.hr)
        XCTAssertNotNil(z.power)
        XCTAssertEqual(RideUnits(profileUnits: p["units"] as? String, clock: p["clock"] as? String), .metric)
    }
}
