// SPDX-License-Identifier: GPL-3.0-or-later
//
// The CBOR subset of the link protocol (docs/design/link-protocol.md,
// section 9; RFC 8949): integers with the shortest head, byte and text
// strings, arrays, maps with text keys (no duplicates), false/true/null.
// Floats decode from float32/float64 and encode as float64; v0 messages carry
// none. Tags, indefinite lengths, half floats, undefined and other simple
// values are refused, as is nesting deeper than 8 levels. This mirrors the
// firmware's src/c706/link/cbor.py. Maps keep their key order, so an encoded
// message is byte-for-byte what the caller built (the shared test vectors
// depend on that).
import Foundation

public enum CBORError: Error, Equatable, Sendable {
    case truncated
    case unsupported(String)
    case trailingBytes
    case invalidUTF8
    case tooDeep
    case nonTextKey
    case duplicateKey(String)
}

public struct CBORPair: Equatable, Sendable {
    public var key: String
    public var value: CBOR
    public init(_ key: String, _ value: CBOR) {
        self.key = key
        self.value = value
    }
}

public indirect enum CBOR: Equatable, Sendable {
    case unsigned(UInt64)
    /// A negative integer stored as CBOR does: the value is -1 - n.
    case negative(UInt64)
    case bytes(Data)
    case text(String)
    case array([CBOR])
    case map([CBORPair])
    case bool(Bool)
    case null
    case double(Double)

    public static let maxDepth = 8

    // MARK: Constructors

    public static func int(_ v: Int) -> CBOR {
        v >= 0 ? .unsigned(UInt64(v)) : .negative(UInt64(-1 - v))
    }

    public static func int64(_ v: Int64) -> CBOR {
        v >= 0 ? .unsigned(UInt64(v)) : .negative(UInt64(-1 - v))
    }

    /// A map with text keys in the given order.
    public static func object(_ pairs: [(String, CBOR)]) -> CBOR {
        .map(pairs.map { CBORPair($0.0, $0.1) })
    }

    // MARK: Accessors (strict: a float is not an integer)

    public var intValue: Int? {
        switch self {
        case .unsigned(let n): return n <= UInt64(Int.max) ? Int(n) : nil
        case .negative(let n): return n <= UInt64(Int.max) ? -1 - Int(n) : nil
        default: return nil
        }
    }

    public var int64Value: Int64? {
        switch self {
        case .unsigned(let n): return n <= UInt64(Int64.max) ? Int64(n) : nil
        case .negative(let n): return n <= UInt64(Int64.max) ? -1 - Int64(n) : nil
        default: return nil
        }
    }

    /// An unsigned integer (major 0) only.
    public var uintValue: UInt64? {
        if case .unsigned(let n) = self { return n }
        return nil
    }

    public var stringValue: String? {
        if case .text(let s) = self { return s }
        return nil
    }

    public var bytesValue: Data? {
        if case .bytes(let d) = self { return d }
        return nil
    }

    public var boolValue: Bool? {
        if case .bool(let b) = self { return b }
        return nil
    }

    public var arrayValue: [CBOR]? {
        if case .array(let a) = self { return a }
        return nil
    }

    public var mapValue: [CBORPair]? {
        if case .map(let m) = self { return m }
        return nil
    }

    public var isNull: Bool {
        if case .null = self { return true }
        return false
    }

    /// The value under `key` of a map, or nil.
    public subscript(key: String) -> CBOR? {
        guard case .map(let pairs) = self else { return nil }
        for p in pairs where p.key == key { return p.value }
        return nil
    }

    /// A copy of this map with `key` set (replaced in place, or appended).
    public func setting(_ key: String, _ value: CBOR) -> CBOR {
        guard case .map(var pairs) = self else { return self }
        if let i = pairs.firstIndex(where: { $0.key == key }) {
            pairs[i].value = value
        } else {
            pairs.append(CBORPair(key, value))
        }
        return .map(pairs)
    }

    // MARK: Encoding

    public func encoded() -> Data {
        var out = Data()
        encode(into: &out)
        return out
    }

    public func encode(into out: inout Data) {
        switch self {
        case .unsigned(let n): CBOR.head(0, n, &out)
        case .negative(let n): CBOR.head(1, n, &out)
        case .bytes(let d):
            CBOR.head(2, UInt64(d.count), &out)
            out.append(d)
        case .text(let s):
            let u = Data(s.utf8)
            CBOR.head(3, UInt64(u.count), &out)
            out.append(u)
        case .array(let a):
            CBOR.head(4, UInt64(a.count), &out)
            for v in a { v.encode(into: &out) }
        case .map(let m):
            CBOR.head(5, UInt64(m.count), &out)
            for p in m {
                CBOR.text(p.key).encode(into: &out)
                p.value.encode(into: &out)
            }
        case .bool(let b): out.append(b ? 0xF5 : 0xF4)
        case .null: out.append(0xF6)
        case .double(let d):
            out.append(0xFB)
            let b = d.bitPattern
            for s in stride(from: 56, through: 0, by: -8) { out.append(UInt8((b >> UInt64(s)) & 0xFF)) }
        }
    }

    static func head(_ major: UInt8, _ n: UInt64, _ out: inout Data) {
        let m = major << 5
        if n < 24 {
            out.append(m | UInt8(n))
        } else if n <= 0xFF {
            out.append(m | 24)
            out.append(UInt8(n))
        } else if n <= 0xFFFF {
            out.append(m | 25)
            out.append(UInt8(n >> 8))
            out.append(UInt8(n & 0xFF))
        } else if n <= 0xFFFF_FFFF {
            out.append(m | 26)
            for s in stride(from: 24, through: 0, by: -8) { out.append(UInt8((n >> UInt64(s)) & 0xFF)) }
        } else {
            out.append(m | 27)
            for s in stride(from: 56, through: 0, by: -8) { out.append(UInt8((n >> UInt64(s)) & 0xFF)) }
        }
    }

    // MARK: Decoding

    /// Decodes exactly one item that fills `data`.
    public static func decode(_ data: Data) throws -> CBOR {
        var r = Reader(Array(data))
        let v = try r.item(depth: 0)
        if r.pos != r.bytes.count { throw CBORError.trailingBytes }
        return v
    }

    struct Reader {
        let bytes: [UInt8]
        var pos = 0
        init(_ b: [UInt8]) { bytes = b }

        mutating func byte() throws -> UInt8 {
            guard pos < bytes.count else { throw CBORError.truncated }
            defer { pos += 1 }
            return bytes[pos]
        }

        mutating func take(_ n: UInt64) throws -> ArraySlice<UInt8> {
            guard n <= UInt64(bytes.count - pos) else { throw CBORError.truncated }
            let k = Int(n)
            defer { pos += k }
            return bytes[pos..<pos + k]
        }

        mutating func uint(_ info: UInt8) throws -> UInt64 {
            switch info {
            case 0..<24: return UInt64(info)
            case 24: return UInt64(try byte())
            case 25: return try take(2).reduce(0) { $0 << 8 | UInt64($1) }
            case 26: return try take(4).reduce(0) { $0 << 8 | UInt64($1) }
            case 27: return try take(8).reduce(0) { $0 << 8 | UInt64($1) }
            default: throw CBORError.unsupported("additional info \(info)")
            }
        }

        /// Element count of an array or map: each element needs a byte at least.
        mutating func count(_ info: UInt8) throws -> Int {
            let n = try uint(info)
            guard n <= UInt64(bytes.count - pos) else { throw CBORError.truncated }
            return Int(n)
        }

        mutating func item(depth: Int) throws -> CBOR {
            guard depth <= CBOR.maxDepth else { throw CBORError.tooDeep }
            let ib = try byte()
            let major = ib >> 5
            let info = ib & 0x1F
            switch major {
            case 0: return .unsigned(try uint(info))
            case 1: return .negative(try uint(info))
            case 2: return .bytes(Data(try take(try uint(info))))
            case 3:
                let raw = try take(try uint(info))
                guard let s = String(validating: raw, as: UTF8.self) else { throw CBORError.invalidUTF8 }
                return .text(s)
            case 4:
                let n = try count(info)
                var a: [CBOR] = []
                a.reserveCapacity(n)
                for _ in 0..<n { a.append(try item(depth: depth + 1)) }
                return .array(a)
            case 5:
                let n = try count(info)
                var m: [CBORPair] = []
                m.reserveCapacity(n)
                var seen = Set<String>()
                for _ in 0..<n {
                    guard case .text(let k) = try item(depth: depth + 1) else { throw CBORError.nonTextKey }
                    guard seen.insert(k).inserted else { throw CBORError.duplicateKey(k) }
                    m.append(CBORPair(k, try item(depth: depth + 1)))
                }
                return .map(m)
            case 7:
                switch info {
                case 20: return .bool(false)
                case 21: return .bool(true)
                case 22: return .null
                case 26: return .double(Double(Float(bitPattern: UInt32(try uint(26)))))
                case 27: return .double(Double(bitPattern: try uint(27)))
                default: throw CBORError.unsupported("simple value \(info)")
                }
            default:
                throw CBORError.unsupported("major type \(major)")
            }
        }
    }
}

extension CBOR: ExpressibleByIntegerLiteral, ExpressibleByStringLiteral, ExpressibleByBooleanLiteral,
    ExpressibleByArrayLiteral, ExpressibleByNilLiteral {
    public init(integerLiteral value: Int) { self = .int(value) }
    public init(stringLiteral value: String) { self = .text(value) }
    public init(booleanLiteral value: Bool) { self = .bool(value) }
    public init(arrayLiteral elements: CBOR...) { self = .array(elements) }
    public init(nilLiteral: ()) { self = .null }
}
