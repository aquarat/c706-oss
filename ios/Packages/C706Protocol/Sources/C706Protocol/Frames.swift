// SPDX-License-Identifier: GPL-3.0-or-later
//
// Constants and frame layouts of the link protocol
// (docs/design/link-protocol.md; firmware: src/c706/link/frames.py).
//
//   bulk chunk:  seq:u16 LE | flags:u8 | xfer:u8 | payload
//   TCP record:  chan:u8 | len:u16 LE | frame[len]
import Foundation

public enum Link {
    public static let proto = 0

    public static let serviceUUID = "c7060001-f053-481f-9931-6e4d3f33ea11"
    public static let ctrlUUID = "c7060002-f053-481f-9931-6e4d3f33ea11"
    public static let bulkUUID = "c7060003-f053-481f-9931-6e4d3f33ea11"
    public static let statusUUID = "c7060004-f053-481f-9931-6e4d3f33ea11"

    public static let tcpPort: UInt16 = 7060

    public static let chunkHeader = 4
    public static let flagLast: UInt8 = 0x01
    public static let flagAbort: UInt8 = 0x02

    public static let minFrame = 160
    public static let bleMaxFrame = 512
    public static let tcpMaxFrame = 4096
}

public enum LinkChan: UInt8, Sendable {
    case ctrl = 1
    case bulk = 2
    case status = 3
}

public struct BulkChunk: Equatable, Sendable {
    public var seq: UInt16
    public var flags: UInt8
    public var xfer: UInt8
    public var payload: Data

    public init(seq: UInt16, flags: UInt8, xfer: UInt8, payload: Data = Data()) {
        self.seq = seq
        self.flags = flags
        self.xfer = xfer
        self.payload = payload
    }

    public var isLast: Bool { flags & Link.flagLast != 0 }
    public var isAbort: Bool { flags & Link.flagAbort != 0 }

    public func encoded() -> Data {
        var out = Data([UInt8(seq & 0xFF), UInt8(seq >> 8), flags, xfer])
        out.append(payload)
        return out
    }

    public init(parsing frame: Data) throws {
        let b = [UInt8](frame)
        guard b.count >= Link.chunkHeader else { throw LinkError.malformed("chunk too short") }
        seq = UInt16(b[0]) | UInt16(b[1]) << 8
        flags = b[2]
        xfer = b[3]
        payload = Data(b[Link.chunkHeader...])
    }
}

public enum TCPRecord {
    public static func encode(_ chan: LinkChan, _ frame: Data) -> Data {
        precondition(!frame.isEmpty && frame.count <= 0xFFFF)
        var out = Data([chan.rawValue, UInt8(frame.count & 0xFF), UInt8(frame.count >> 8)])
        out.append(frame)
        return out
    }
}

/// Incremental TCP record parser. `feed` throws on a zero or oversized length
/// or an unknown channel; the caller then closes the connection.
public struct TCPRecordParser: Sendable {
    var buffer = [UInt8]()
    let maxLength: Int

    public init(maxLength: Int = Link.tcpMaxFrame) { self.maxLength = maxLength }

    public mutating func feed(_ data: Data) throws -> [(LinkChan, Data)] {
        buffer.append(contentsOf: data)
        var out: [(LinkChan, Data)] = []
        var p = 0
        while buffer.count - p >= 3 {
            let n = Int(buffer[p + 1]) | Int(buffer[p + 2]) << 8
            guard let chan = LinkChan(rawValue: buffer[p]), n >= 1, n <= maxLength else {
                throw LinkError.malformed("bad record")
            }
            if buffer.count - p - 3 < n { break }
            out.append((chan, Data(buffer[(p + 3)..<(p + 3 + n)])))
            p += 3 + n
        }
        if p > 0 { buffer.removeFirst(p) }
        return out
    }
}

/// TCP session keys and the HMAC challenge-response (section 5).
public enum LinkAuth {
    static let clientLabel = Array("c706-link-v0 client".utf8) + [0]
    static let deviceLabel = Array("c706-link-v0 device".utf8) + [0]

    /// The public development key the simulator and the unix port accept.
    public static let developmentKey = SHA256.hash(Array("c706-link development key v0".utf8))

    public static func kid(of key: [UInt8]) -> [UInt8] { Array(SHA256.hash(key).prefix(8)) }

    public static func clientMAC(key: [UInt8], nonce: [UInt8], cnonce: [UInt8]) -> [UInt8] {
        HMACSHA256.mac(key: key, message: clientLabel + nonce + cnonce)
    }

    public static func deviceMAC(key: [UInt8], nonce: [UInt8], cnonce: [UInt8]) -> [UInt8] {
        HMACSHA256.mac(key: key, message: deviceLabel + nonce + cnonce)
    }

    public static func randomBytes(_ n: Int) -> [UInt8] {
        var g = SystemRandomNumberGenerator()
        return (0..<n).map { _ in UInt8.random(in: 0...255, using: &g) }
    }
}
