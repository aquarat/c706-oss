// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation
import XCTest
@testable import C706Protocol

func hex(_ s: String) -> Data {
    var out = Data()
    var it = s.filter { !$0.isWhitespace }.makeIterator()
    while let a = it.next(), let b = it.next() {
        out.append(UInt8(String([a, b]), radix: 16)!)
    }
    return out
}

func hexString<S: Sequence>(_ d: S) -> String where S.Element == UInt8 {
    d.map { String(format: "%02x", $0) }.joined()
}

final class CBORTests: XCTestCase {
    // RFC 8949 Appendix A examples within the link subset.
    func testRFCExamples() throws {
        let cases: [(CBOR, String)] = [
            (0, "00"), (1, "01"), (10, "0a"), (23, "17"), (24, "1818"), (25, "1819"),
            (100, "1864"), (1000, "1903e8"), (1_000_000, "1a000f4240"),
            (.unsigned(1_000_000_000_000), "1b000000e8d4a51000"),
            (.unsigned(UInt64.max), "1bffffffffffffffff"),
            (-1, "20"), (-10, "29"), (-100, "3863"), (-1000, "3903e7"),
            (false, "f4"), (true, "f5"), (nil, "f6"),
            (.bytes(Data()), "40"), (.bytes(hex("01020304")), "4401020304"),
            ("", "60"), ("a", "6161"), ("IETF", "6449455446"), ("\"\\", "62225c"),
            ("\u{00fc}", "62c3bc"), ("\u{6c34}", "63e6b0b4"),
            ([], "80"), ([1, 2, 3], "83010203"), ([1, [2, 3], [4, 5]], "8301820203820405"),
            (.map([]), "a0"),
            (.object([("a", 1), ("b", [2, 3])]), "a26161016162820203"),
            (["a", .object([("b", "c")])], "826161a161626163"),
            (.double(1.1), "fb3ff199999999999a"),
        ]
        for (value, h) in cases {
            XCTAssertEqual(hexString(value.encoded()), h, "encode \(value)")
            XCTAssertEqual(try CBOR.decode(hex(h)), value, "decode \(h)")
        }
    }

    func testFloatsDecodeButAreNotIntegers() throws {
        XCTAssertEqual(try CBOR.decode(hex("fa47c35000")), .double(100000.0))
        XCTAssertEqual(try CBOR.decode(hex("fb7e37e43c8800759c")), .double(1.0e+300))
        XCTAssertNil(try CBOR.decode(hex("fa3f800000")).intValue)
    }

    func testTwentyFiveItemArray() throws {
        let a = CBOR.array((1...25).map { CBOR.int($0) })
        XCTAssertEqual(hexString(a.encoded()),
                       "98190102030405060708090a0b0c0d0e0f101112131415161718181819")
    }

    func testRejects() {
        let bad = [
            "5f42010243030405ff", // indefinite bytes
            "c074323031332d30332d32315432303a30343a30305a", // tag
            "0102", // trailing
            "62c3", // truncated
            "9bffffffffffffffff", // huge length
            "62c328", // invalid UTF-8
            "f93c00", // half float
            "f7", // undefined
            "a10102", // non-text key
            "a2616101616102", // duplicate key
            "f0", // simple value 16
        ]
        for h in bad {
            XCTAssertThrowsError(try CBOR.decode(hex(h)), h)
        }
    }

    func testDepthLimit() throws {
        // Depth 8 nested arrays inside the top level are fine, 9 are not
        // (the firmware's MAX_DEPTH = 8, counted from the top item at 0).
        XCTAssertNoThrow(try CBOR.decode(Data(repeating: 0x81, count: 8) + Data([0x00])))
        XCTAssertThrowsError(try CBOR.decode(Data(repeating: 0x81, count: 9) + Data([0x00])))
    }

    func testAccessors() throws {
        let m: CBOR = .object([("id", 7), ("ok", true), ("name", "x"), ("neg", -5)])
        XCTAssertEqual(m["id"]?.intValue, 7)
        XCTAssertEqual(m["id"]?.uintValue, 7)
        XCTAssertNil(m["neg"]?.uintValue)
        XCTAssertEqual(m["ok"]?.boolValue, true)
        XCTAssertEqual(m["name"]?.stringValue, "x")
        XCTAssertEqual(m["neg"]?.intValue, -5)
        XCTAssertNil(m["missing"])
        let m2 = m.setting("id", 8).setting("extra", nil)
        XCTAssertEqual(m2["id"]?.intValue, 8)
        XCTAssertEqual(m2.mapValue?.last?.key, "extra")
    }
}

final class ChecksumTests: XCTestCase {
    func testCRC32() {
        XCTAssertEqual(CRC32.checksum(Array("123456789".utf8)), 0xCBF4_3926)
        XCTAssertEqual(CRC32.checksum([UInt8]()), 0)
        var c = CRC32()
        c.update(Array("12345".utf8))
        c.update(Array("6789".utf8))
        XCTAssertEqual(c.value, 0xCBF4_3926)
    }

    func testSHA256() {
        XCTAssertEqual(hexString(SHA256.hash([UInt8]())),
                       "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
        XCTAssertEqual(hexString(SHA256.hash(Array("abc".utf8))),
                       "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        XCTAssertEqual(hexString(SHA256.hash(Array("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq".utf8))),
                       "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1")
        XCTAssertEqual(hexString(SHA256.hash([UInt8](repeating: 0x61, count: 1_000_000))),
                       "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0")
    }

    // RFC 4231 test cases 1, 2 and 6.
    func testHMAC() {
        XCTAssertEqual(hexString(HMACSHA256.mac(key: [UInt8](repeating: 0x0b, count: 20), message: Array("Hi There".utf8))),
                       "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7")
        XCTAssertEqual(hexString(HMACSHA256.mac(key: Array("Jefe".utf8), message: Array("what do ya want for nothing?".utf8))),
                       "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843")
        XCTAssertEqual(hexString(HMACSHA256.mac(key: [UInt8](repeating: 0xaa, count: 131),
                                                message: Array("Test Using Larger Than Block-Size Key - Hash Key First".utf8))),
                       "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54")
        XCTAssertTrue(HMACSHA256.equal([1, 2, 3], [1, 2, 3]))
        XCTAssertFalse(HMACSHA256.equal([1, 2, 3], [1, 2, 4]))
        XCTAssertFalse(HMACSHA256.equal([1, 2], [1, 2, 3]))
    }
}
