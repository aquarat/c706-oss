// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation
import XCTest
@testable import C706Sync

final class RideExportTests: XCTestCase {
    func record(_ ride: String, device: String = "sim") -> RideRecord {
        RideRecord(ride: ride, device: device, start: nil, duration: nil, distance: nil, size: 0, crc32: 0,
                   downloaded: fixedNow, ackedOnDevice: true, strava: StravaState())
    }

    /// A store with rides, returning it and its records.
    func store(_ rides: [(String, String, Data)]) async throws -> (RideStore, [RideRecord]) {
        let s = try RideStore(directory: tempDir())
        for (dev, id, data) in rides {
            try await s.add(device: dev, row: RideRowInfo(id: id), data: data, crc32: 0, now: fixedNow)
        }
        return (s, await s.records())
    }

    func names(_ dir: URL) -> [String] {
        ((try? FileManager.default.contentsOfDirectory(atPath: dir.path)) ?? []).sorted()
    }

    func testFileNames() {
        XCTAssertEqual(RideExport.fileName(record("20261229-071500")), "C706 2026-12-29 0715.fit")
        XCTAssertEqual(RideExport.fileName(record("20261229-071559-2")), "C706 2026-12-29 0715-2.fit")
        XCTAssertEqual(RideExport.fileName(record("odd")), "C706 odd.fit")
        XCTAssertEqual(RideExport.fileName(record("2026122x-071500")), "C706 2026122x-071500.fit")
    }

    func testUniqueName() {
        let taken: Set = ["a.fit", "a (2).fit", "b"]
        XCTAssertEqual(RideExport.uniqueName("c.fit") { taken.contains($0) }, "c.fit")
        XCTAssertEqual(RideExport.uniqueName("a.fit") { taken.contains($0) }, "a (3).fit")
        XCTAssertEqual(RideExport.uniqueName("b") { taken.contains($0) }, "b (2)")
    }

    func testStageCopiesUnderFriendlyNamesAndLeavesTheStoreAlone() async throws {
        // Two devices with a ride starting in the same minute.
        let (s, recs) = try await store([("sim", "20261229-071500", fit(100)), ("c706b", "20261229-071530", fit(50, 3)),
                                         ("sim", "20261228-180000", fit(70, 5))])
        let base = tempDir().appendingPathComponent("export")
        let urls = try RideExport.stage(recs, source: s.fitURL, in: base)
        XCTAssertEqual(urls.map(\.lastPathComponent),
                       ["C706 2026-12-29 0715.fit", "C706 2026-12-29 0715 (2).fit", "C706 2026-12-28 1800.fit"])
        XCTAssertEqual(try Data(contentsOf: urls[2]), fit(70, 5))
        XCTAssertEqual(try Data(contentsOf: urls[0]), try Data(contentsOf: s.fitURL(recs[0])))
        // The stored files keep their names.
        XCTAssertTrue(FileManager.default.fileExists(atPath: s.fitURL(recs[0]).path))
        XCTAssertEqual(s.fitURL(recs[2]).lastPathComponent, "20261228-180000.fit")

        // A second export replaces the first staging folder.
        let again = try RideExport.stage([recs[2]], source: s.fitURL, in: base)
        XCTAssertEqual(names(base).count, 1)
        XCTAssertFalse(FileManager.default.fileExists(atPath: urls[0].path))
        XCTAssertEqual(again.map(\.lastPathComponent), ["C706 2026-12-28 1800.fit"])
    }

    func testStageSkipsMissingFilesAndFailsWhenNoneAreLeft() async throws {
        let (s, recs) = try await store([("sim", "20261229-071500", fit(100))])
        let ghost = record("20261201-120000")
        let base = tempDir().appendingPathComponent("export")
        let urls = try RideExport.stage([ghost] + recs, source: s.fitURL, in: base)
        XCTAssertEqual(urls.map(\.lastPathComponent), ["C706 2026-12-29 0715.fit"])
        XCTAssertThrowsError(try RideExport.stage([ghost], source: s.fitURL, in: base)) {
            XCTAssertEqual($0 as? RideStoreError, .missingFile("sim/20261201-120000"))
        }
    }
}

final class RideMirrorTests: XCTestCase {
    func setUpMirror() async throws -> (RideStore, RideMirror, URL) {
        let s = try RideStore(directory: tempDir())
        let docs = tempDir().appendingPathComponent("Documents/Rides", isDirectory: true)
        let m = RideMirror(destination: docs, stateFile: s.directory.appendingPathComponent("files-mirror.json"))
        return (s, m, docs)
    }

    func add(_ s: RideStore, _ id: String, _ data: Data, device: String = "sim") async throws {
        try await s.add(device: device, row: RideRowInfo(id: id), data: data, crc32: 0, now: fixedNow)
    }

    func names(_ dir: URL) -> [String] {
        ((try? FileManager.default.contentsOfDirectory(atPath: dir.path)) ?? []).sorted()
    }

    func testCopiesNewRidesOnceAndRespectsDeletions() async throws {
        let (s, m, docs) = try await setUpMirror()
        try await add(s, "20261228-180000", fit(70))
        var r = m.run(await s.records(), source: s.fitURL)
        XCTAssertNil(r.problem)
        XCTAssertEqual(r.copied.keys.sorted(), ["sim/20261228-180000"])
        XCTAssertEqual(names(docs), ["C706 2026-12-28 1800.fit"])
        XCTAssertEqual(try Data(contentsOf: docs.appendingPathComponent("C706 2026-12-28 1800.fit")), fit(70))

        // A new ride after the next sync: only that one is copied.
        try await add(s, "20261229-071500", fit(100, 2))
        r = m.run(await s.records(), source: s.fitURL)
        XCTAssertEqual(r.copied.keys.sorted(), ["sim/20261229-071500"])
        XCTAssertEqual(names(docs), ["C706 2026-12-28 1800.fit", "C706 2026-12-29 0715.fit"])

        // The rider deletes a copy in Files: it stays deleted.
        try FileManager.default.removeItem(at: docs.appendingPathComponent("C706 2026-12-28 1800.fit"))
        r = m.run(await s.records(), source: s.fitURL)
        XCTAssertTrue(r.copied.isEmpty)
        XCTAssertEqual(names(docs), ["C706 2026-12-29 0715.fit"])

        // ... until "copy all again".
        r = m.run(await s.records(), source: s.fitURL, restoreMissing: true)
        XCTAssertEqual(r.copied.keys.sorted(), ["sim/20261228-180000"])
        XCTAssertEqual(names(docs), ["C706 2026-12-28 1800.fit", "C706 2026-12-29 0715.fit"])

        // (No part files were left behind: the listings above are exact.) The state
        // survives a new mirror value.
        let m2 = RideMirror(destination: docs, stateFile: m.stateFile)
        XCTAssertEqual(m2.saved(), ["sim/20261228-180000": "C706 2026-12-28 1800.fit",
                                    "sim/20261229-071500": "C706 2026-12-29 0715.fit"])
    }

    func testMergedRideTakesThePlaceOfItsPartsInTheFolder() async throws {
        let (s, m, docs) = try await setUpMirror()
        try await add(s, "20261230-071500", fit(90))
        try await add(s, "20261230-093000", fit(70, 2))
        try await add(s, "20261230-110000", fit(50, 3))
        try await add(s, "20261229-180000", fit(30, 4))
        _ = m.run(await s.records(), source: s.fitURL)
        XCTAssertEqual(names(docs).count, 4)
        // the rider edited one part's copy (or it is another file under that name)
        try Data("edited".utf8).write(to: docs.appendingPathComponent("C706 2026-12-30 0930.fit"))
        // and deleted another themselves
        try FileManager.default.removeItem(at: docs.appendingPathComponent("C706 2026-12-30 1100.fit"))

        // the merged ride arrives, naming the three parts
        try await s.add(device: "sim", row: RideRowInfo(id: "20261230-071500-1", parts: ["20261230-071500", "20261230-093000",
                                                                                         "20261230-110000"]),
                        data: fit(210, 5), crc32: 0, now: fixedNow)
        let r = m.run(await s.records(), source: s.fitURL)
        XCTAssertNil(r.problem)
        XCTAssertEqual(r.copied.keys.sorted(), ["sim/20261230-071500-1"])
        XCTAssertEqual(r.removed, ["sim/20261230-071500"])
        // the untouched copy of a part is gone, the merged ride is there, the
        // edited file and the unrelated ride stay
        XCTAssertEqual(names(docs), ["C706 2026-12-29 1800.fit", "C706 2026-12-30 0715-1.fit", "C706 2026-12-30 0930.fit"])
        XCTAssertEqual(try Data(contentsOf: docs.appendingPathComponent("C706 2026-12-30 0930.fit")), Data("edited".utf8))
        // the phone still holds the part
        let part = try await s.fitData("sim/20261230-071500")
        XCTAssertEqual(part, fit(90))
        // nothing more on later runs, and "copy all again" does not bring the parts back
        let again = m.run(await s.records(), source: s.fitURL, restoreMissing: true)
        XCTAssertEqual(again.removed, [])
        XCTAssertTrue(again.copied.isEmpty)
        XCTAssertEqual(names(docs).count, 3)
        XCTAssertEqual(m.saved().keys.sorted(), ["sim/20261229-180000", "sim/20261230-071500-1"])

        // a merged ride whose parts were never copied (a new folder): only the merged ride is copied
        let m2 = RideMirror(destination: tempDir().appendingPathComponent("Other"), stateFile: s.directory.appendingPathComponent("other.json"))
        let fresh = m2.run(await s.records(), source: s.fitURL)
        XCTAssertEqual(fresh.copied.keys.sorted(), ["sim/20261229-180000", "sim/20261230-071500-1"])
        XCTAssertEqual(fresh.removed, [])
    }

    func testNameClashesAndFilesAlreadyThere() async throws {
        let (s, m, docs) = try await setUpMirror()
        try FileManager.default.createDirectory(at: docs, withIntermediateDirectories: true)
        // A file of the rider's with the name the ride would get.
        try Data("notes".utf8).write(to: docs.appendingPathComponent("C706 2026-12-29 0715.fit"))
        // The same ride's bytes already there under the next name (state lost: app reinstalled).
        try fit(100).write(to: docs.appendingPathComponent("C706 2026-12-29 0715 (2).fit"))
        try await add(s, "20261229-071500", fit(100))
        try await add(s, "20261229-071530", fit(40, 9), device: "other")

        let r = m.run(await s.records(), source: s.fitURL)
        XCTAssertEqual(r.matched, ["sim/20261229-071500"])
        XCTAssertEqual(r.copied["other/20261229-071530"]?.lastPathComponent, "C706 2026-12-29 0715 (3).fit")
        XCTAssertEqual(names(docs), ["C706 2026-12-29 0715 (2).fit", "C706 2026-12-29 0715 (3).fit",
                                     "C706 2026-12-29 0715.fit"])
        XCTAssertEqual(try Data(contentsOf: docs.appendingPathComponent("C706 2026-12-29 0715.fit")), Data("notes".utf8))

        // A reset (new folder) forgets the state; the run finds the copies by content.
        m.reset()
        XCTAssertTrue(m.saved().isEmpty)
        let again = m.run(await s.records(), source: s.fitURL)
        XCTAssertTrue(again.copied.isEmpty)
        XCTAssertEqual(again.matched.sorted(), ["other/20261229-071530", "sim/20261229-071500"])
        XCTAssertEqual(names(docs).count, 3)
    }

    func testMissingSourceAndUnusableDestination() async throws {
        let (s, m, _) = try await setUpMirror()
        try await add(s, "20261229-071500", fit(100))
        let recs = await s.records()
        try FileManager.default.removeItem(at: s.fitURL(recs[0]))
        var r = m.run(recs, source: s.fitURL)
        XCTAssertEqual(r.failed["sim/20261229-071500"], "The ride's file is missing on this phone.")
        XCTAssertTrue(m.saved().isEmpty)

        // A destination that is a file, not a folder.
        let blocker = tempDir().appendingPathComponent("file")
        try Data().write(to: blocker)
        let bad = RideMirror(destination: blocker.appendingPathComponent("Rides"),
                             stateFile: tempDir().appendingPathComponent("s.json"))
        r = bad.run(recs, source: s.fitURL)
        XCTAssertEqual(r.problem, "The folder could not be opened.")
    }
}
