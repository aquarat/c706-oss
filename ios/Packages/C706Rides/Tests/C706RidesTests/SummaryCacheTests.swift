// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation
import XCTest
@testable import C706Rides

final class SummaryCacheTests: XCTestCase {
    func tempDir() -> URL {
        let d = FileManager.default.temporaryDirectory.appendingPathComponent("c706rides-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        return d
    }

    func testCachedUntilTheFileChangesAndKeptOnDisk() async throws {
        let src = try fixtureDir()
        let d = tempDir()
        let fit = d.appendingPathComponent("ride.fit")
        try FileManager.default.copyItem(at: src.appendingPathComponent("type_road.fit"), to: fit)
        let url = d.appendingPathComponent("summaries.json")
        let c = SummaryCache(url: url)
        let a = await c.summary(id: "dev/20261223-110000", ride: "20261223-110000", file: fit)
        XCTAssertEqual(a?.type, .road)
        XCTAssertEqual(a?.id, "20261223-110000")
        await c.save()
        // a second cache reads the entry without the file being parsed again
        let c2 = SummaryCache(url: url)
        let cached = await c2.cached(id: "dev/20261223-110000", file: fit)
        XCTAssertEqual(cached, a)
        // the C706 changed the ride: same size, other bytes, a new modification time
        try FileManager.default.removeItem(at: fit)
        try FileManager.default.copyItem(at: src.appendingPathComponent("type_gravel.fit"), to: fit)
        try FileManager.default.setAttributes([.modificationDate: Date().addingTimeInterval(60)], ofItemAtPath: fit.path)
        let stale = await c2.cached(id: "dev/20261223-110000", file: fit)
        XCTAssertNil(stale)
        let b = await c2.summary(id: "dev/20261223-110000", ride: "20261223-110000", file: fit)
        XCTAssertEqual(b?.type, .gravel)
        await c2.keep(only: [])
        let gone = await c2.cached(id: "dev/20261223-110000", file: fit)
        XCTAssertNil(gone)
        let missing = await c2.summary(id: "x", ride: "x", file: d.appendingPathComponent("none.fit"))
        XCTAssertNil(missing)
    }
}
