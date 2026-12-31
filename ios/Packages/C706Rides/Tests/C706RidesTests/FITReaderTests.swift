// SPDX-License-Identifier: GPL-3.0-or-later
//
// The FIT reader on files built here byte by byte: both byte orders,
// developer fields, compressed timestamp headers, invalid values, arrays,
// strings, a cut-off file and a damaged CRC.
import Foundation
import XCTest
@testable import C706Rides

/// A minimal FIT writer for the tests.
struct FITBuilder {
    var body: [UInt8] = []

    mutating func define(local: UInt8, global: UInt16, fields: [(UInt8, UInt8, UInt8)], big: Bool = false,
                         dev: [(UInt8, UInt8, UInt8)] = []) {
        body.append(0x40 | (dev.isEmpty ? 0 : 0x20) | local)
        body.append(0)
        body.append(big ? 1 : 0)
        if big { body += [UInt8(global >> 8), UInt8(global & 0xFF)] } else { body += [UInt8(global & 0xFF), UInt8(global >> 8)] }
        body.append(UInt8(fields.count))
        for f in fields { body += [f.0, f.1, f.2] }
        if !dev.isEmpty {
            body.append(UInt8(dev.count))
            for f in dev { body += [f.0, f.1, f.2] }
        }
    }

    mutating func data(local: UInt8, _ bytes: [UInt8]) {
        body.append(local)
        body += bytes
    }

    mutating func compressed(local: UInt8, offset: UInt8, _ bytes: [UInt8]) {
        body.append(0x80 | (local << 5) | (offset & 0x1F))
        body += bytes
    }

    func file(declare: Bool = true, crc: Bool = true) -> Data {
        var h: [UInt8] = [14, 0x20, 0x00, 0x08]
        let n = UInt32(declare ? body.count : 0)
        h += [UInt8(n & 0xFF), UInt8((n >> 8) & 0xFF), UInt8((n >> 16) & 0xFF), UInt8(n >> 24)]
        h += Array(".FIT".utf8)
        let hc = FIT.crc16(h)
        h += [UInt8(hc & 0xFF), UInt8(hc >> 8)]
        var all = h + body
        if crc {
            let c = FIT.crc16(all)
            all += [UInt8(c & 0xFF), UInt8(c >> 8)]
        }
        return Data(all)
    }
}

func le(_ v: UInt64, _ n: Int) -> [UInt8] { (0..<n).map { UInt8((v >> (8 * UInt64($0))) & 0xFF) } }
func be(_ v: UInt64, _ n: Int) -> [UInt8] { le(v, n).reversed() }

final class FITReaderTests: XCTestCase {
    func testCRC16MatchesTheFITSDKCheckValue() {
        // The FIT SDK's CRC of "123456789" (CRC-16/ARC).
        XCTAssertEqual(FIT.crc16(Array("123456789".utf8)), 0xBB3D)
    }

    func testRecordsInBothByteOrdersWithDeveloperFieldsAndCompressedTimestamps() throws {
        var b = FITBuilder()
        // file_id
        b.define(local: 0, global: 0, fields: [(0, 1, 0x00), (4, 4, 0x86)])
        b.data(local: 0, [4] + le(1_000_000_000, 4))
        // developer_data_id and field_description pass as ordinary messages
        b.define(local: 1, global: 207, fields: [(3, 1, 0x02)])
        b.data(local: 1, [0])
        b.define(local: 2, global: 206, fields: [(0, 1, 0x02), (1, 1, 0x02), (2, 1, 0x02), (3, 8, 0x07)])
        b.data(local: 2, [0, 0, 0x84] + Array("Smo2\0\0\0\0".utf8))
        // records: timestamp, hr, power, little-endian, with a 2-byte developer field
        b.define(local: 3, global: 20, fields: [(253, 4, 0x86), (3, 1, 0x02), (7, 2, 0x84)], dev: [(0, 2, 0)])
        b.data(local: 3, le(1_000_000_000, 4) + [120] + le(200, 2) + [0xAA, 0xBB])
        b.data(local: 3, le(1_000_000_001, 4) + [0xFF] + le(0xFFFF, 2) + [0xAA, 0xBB])   // invalid hr, power
        // the same record layout big-endian under another local number
        b.define(local: 4, global: 20, fields: [(253, 4, 0x86), (3, 1, 0x02), (7, 2, 0x84)], big: true)
        b.data(local: 4, be(1_000_000_002, 4) + [125] + be(250, 2))
        // a compressed timestamp header on local 3: offset 3 -> ...003 with the low 5 bits replaced
        let base: UInt64 = 1_000_000_002
        let off = UInt8((base + 1) & 0x1F)
        b.compressed(local: 3, offset: off, [0xFF, 0xFF, 0xFF, 0xFF] + [126] + le(260, 2) + [1, 2])
        // local 3 redefined as an event
        b.define(local: 3, global: 21, fields: [(253, 4, 0x86), (0, 1, 0x00), (1, 1, 0x00)])
        b.data(local: 3, le(1_000_000_004, 4) + [0, 4])
        let f = try FIT.read(b.file())
        XCTAssertEqual(f.crcValid, true)
        XCTAssertFalse(f.truncated)
        XCTAssertEqual(f.developerFields, 1)
        XCTAssertEqual(f.bigEndianDefinitions, 1)
        XCTAssertEqual(f.compressedTimestamps, 1)
        let recs = f.all(FIT.record)
        XCTAssertEqual(recs.count, 4)
        XCTAssertEqual(recs[0].int(3), 120)
        XCTAssertEqual(recs[0].int(7), 200)
        XCTAssertEqual(recs[0].developerBytes, 2)
        XCTAssertNil(recs[1].int(3))
        XCTAssertNil(recs[1].int(7))
        XCTAssertEqual(recs[2].int(253), 1_000_000_002)
        XCTAssertEqual(recs[2].int(7), 250)
        XCTAssertEqual(recs[3].int(253), 1_000_000_003)
        XCTAssertEqual(recs[3].int(7), 260)
        XCTAssertEqual(f.last(FIT.event)?.int(1), 4)
        XCTAssertEqual(f.first(FIT.fieldDescription)?[3]?.string, "Smo2")
    }

    func testCompressedTimestampRollsOver() throws {
        var b = FITBuilder()
        b.define(local: 0, global: 20, fields: [(253, 4, 0x86), (3, 1, 0x02)])
        let t: UInt64 = 0x3B9A_CA1E                 // low 5 bits 30
        b.data(local: 0, le(t, 4) + [100])
        b.define(local: 1, global: 20, fields: [(3, 1, 0x02)])
        b.compressed(local: 1, offset: 2, [101])      // 30 -> 2: the next 32-second block
        let f = try FIT.read(b.file())
        let r = f.all(FIT.record)
        XCTAssertEqual(r[1].int(253), Int(t) - 30 + 32 + 2)
    }

    func testArraysSignedValuesAndFloats() throws {
        var b = FITBuilder()
        b.define(local: 0, global: 18, fields: [(65, 12, 0x86), (52, 2, 0x83), (57, 1, 0x01), (99, 4, 0x88)])
        b.data(local: 0, le(1000, 4) + le(0xFFFF_FFFF, 4) + le(3000, 4) + le(UInt64(UInt16(bitPattern: -150)), 2)
               + [UInt8(bitPattern: -5)] + le(UInt64(Float(2.5).bitPattern), 4))
        let f = try FIT.read(b.file())
        let s = try XCTUnwrap(f.last(FIT.session))
        XCTAssertEqual(s[65], .ints([1000, nil, 3000]))
        XCTAssertEqual(s.int(52), -150)
        XCTAssertEqual(s.int(57), -5)
        XCTAssertEqual(s.double(99), 2.5)
    }

    func testCutOffFileKeepsWhatWasRead() throws {
        var b = FITBuilder()
        b.define(local: 0, global: 20, fields: [(253, 4, 0x86), (3, 1, 0x02)])
        b.data(local: 0, le(1_000_000_000, 4) + [100])
        b.data(local: 0, le(1_000_000_001, 4))        // cut in the middle
        let f = try FIT.read(b.file(declare: false, crc: false))
        XCTAssertTrue(f.truncated)
        XCTAssertNil(f.crcValid)
        XCTAssertEqual(f.all(FIT.record).count, 1)
    }

    func testUndefinedLocalStops() throws {
        var b = FITBuilder()
        b.data(local: 5, [1, 2, 3])
        let f = try FIT.read(b.file())
        XCTAssertTrue(f.truncated)
        XCTAssertTrue(f.messages.isEmpty)
    }

    func testDamagedCRC() throws {
        var b = FITBuilder()
        b.define(local: 0, global: 20, fields: [(3, 1, 0x02)])
        b.data(local: 0, [100])
        var d = b.file()
        d[d.count - 1] ^= 0xFF
        XCTAssertEqual(try FIT.read(d).crcValid, false)
    }

    func testNotFIT() {
        XCTAssertThrowsError(try FIT.read(Data("hello, this is not a FIT file".utf8)))
        XCTAssertThrowsError(try FIT.read(Data([14, 0, 0])))
    }

    func testSaveNoteMeansGapsAndASessionGivesTheSummary() throws {
        var b = FITBuilder()
        b.define(local: 0, global: 20, fields: [(253, 4, 0x86), (5, 4, 0x86), (6, 2, 0x84), (3, 1, 0x02)])
        for i in 0..<10 { b.data(local: 0, le(UInt64(1_000_000_000 + i), 4) + le(UInt64(i * 500), 4) + le(5000, 2) + [130]) }
        b.define(local: 1, global: 0xFF06, fields: [(253, 4, 0x86), (0, 4, 0x86), (1, 4, 0x86), (2, 2, 0x84), (3, 4, 0x86)])
        b.data(local: 1, le(1_000_000_010, 4) + le(10, 4) + le(20, 4) + le(1, 2) + le(0xC706_F170, 4))
        b.define(local: 2, global: 18, fields: [(253, 4, 0x86), (2, 4, 0x86), (7, 4, 0x86), (8, 4, 0x86), (9, 4, 0x86),
                                                 (5, 1, 0x00), (6, 1, 0x00), (16, 1, 0x02)])
        b.data(local: 2, le(1_000_000_010, 4) + le(1_000_000_000, 4) + le(20_400, 4) + le(19_600, 4) + le(9_049, 4)
               + [2, 28, 131])
        let r = try RideFile(data: b.file(), id: "20011013-000000")
        XCTAssertEqual(r.saveNote, SaveNote(records: 10, seconds: 20, failedWrites: 1))
        XCTAssertTrue(r.summary.gaps)
        XCTAssertFalse(r.summary.partial)
        XCTAssertEqual(r.summary.elapsed, 20)          // 20.4 s
        XCTAssertEqual(r.summary.timer, 20)            // 19.6 s rounds up
        XCTAssertEqual(r.summary.dist, 90)             // 90.49 m
        XCTAssertEqual(r.summary.type, .ebike)
        XCTAssertEqual(r.summary.hrAvg, 131)
        XCTAssertEqual(r.samples.count, 10)
    }

    func testRideTypesFromFIT() {
        XCTAssertEqual(RideType.fromFIT(sport: 2, subSport: 7), .road)
        XCTAssertEqual(RideType.fromFIT(sport: 2, subSport: 46), .gravel)
        XCTAssertEqual(RideType.fromFIT(sport: 2, subSport: 8), .mtb)
        XCTAssertEqual(RideType.fromFIT(sport: 2, subSport: 28), .ebike)
        XCTAssertEqual(RideType.fromFIT(sport: 2, subSport: 47), .emtb)
        XCTAssertEqual(RideType.fromFIT(sport: 2, subSport: 6), .indoor)
        XCTAssertNil(RideType.fromFIT(sport: 2, subSport: 0))
        XCTAssertNil(RideType.fromFIT(sport: 1, subSport: 7))
        XCTAssertEqual(RideType.fromFIT(sport: 21, subSport: nil), .ebike)
        XCTAssertEqual(RideType.fromFIT(sport: 21, subSport: 8), .emtb)
        XCTAssertEqual(RideType.label(of: nil), "Not set")
        XCTAssertEqual(RideType.label(of: "emtb"), "E-mountain bike")
        XCTAssertEqual(RideType.label(of: "tandem"), "tandem")
    }
}
