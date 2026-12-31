// SPDX-License-Identifier: GPL-3.0-or-later
//
// A FIT file reader (Garmin's Flexible and Interoperable Data Transfer
// protocol): the header, definition and data messages in either byte order,
// compressed timestamp headers, developer fields (their bytes are stepped
// over; developer_data_id and field_description are read as ordinary
// messages) and the file CRC. It reads any FIT file; what the C706 writes is
// described in src/c706/record/recorder.py and docs/design/telemetry.md.
//
// Field values follow the device's reader (src/c706/record/fit.py,
// `_unpack_fields`): a field whose value is the base type's invalid value is
// left out, so `msg[n]` is nil for it. Arrays (a field whose size is a
// multiple of its base type's size) are kept as `.ints` with nil for invalid
// elements; the device's reader leaves them out, the phone reads them (time
// in zones).
import Foundation

/// One decoded field value.
public enum FITValue: Equatable, Sendable {
    case int(Int64)
    case double(Double)
    case string(String)
    case ints([Int64?])
    case doubles([Double?])

    public var int: Int64? {
        switch self {
        case .int(let v): return v
        case .double(let d): return d.isFinite ? Int64(d) : nil
        default: return nil
        }
    }

    public var double: Double? {
        switch self {
        case .int(let v): return Double(v)
        case .double(let d): return d
        default: return nil
        }
    }

    public var string: String? {
        if case .string(let s) = self { return s }
        return nil
    }

    public var ints: [Int64?]? {
        switch self {
        case .ints(let a): return a
        case .int(let v): return [v]
        default: return nil
        }
    }
}

/// A data message: its global number and its fields by field number.
public struct FITMessage: Sendable, Equatable {
    public var global: UInt16
    public var fields: [UInt8: FITValue]
    /// Bytes of developer fields this message carried (stepped over).
    public var developerBytes: Int

    public init(global: UInt16, fields: [UInt8: FITValue], developerBytes: Int = 0) {
        self.global = global
        self.fields = fields
        self.developerBytes = developerBytes
    }

    public subscript(_ n: UInt8) -> FITValue? { fields[n] }
    public func int(_ n: UInt8) -> Int? { fields[n]?.int.map { Int(clamping: $0) } }
    public func double(_ n: UInt8) -> Double? { fields[n]?.double }
}

public enum FITReadError: Error, Equatable, Sendable {
    /// Not a FIT file (no ".FIT" in the header, or the header is too short).
    case notFIT
}

/// The messages of a FIT file and what the reader found about the file itself.
public struct FITFile: Sendable {
    public var headerSize: Int
    public var protocolVersion: Int
    public var profileVersion: Int
    /// The data size the header declares.
    public var dataSize: Int
    /// The file's CRC (the two bytes after the data) matches; nil when the
    /// header declares no size or the file is shorter than it says.
    public var crcValid: Bool?
    public var messages: [FITMessage]
    /// The reader stopped before the end of the data: a message was cut off,
    /// or used a local number with no definition. Everything before it is in
    /// `messages`.
    public var truncated: Bool
    /// Developer field definitions seen (in definition messages).
    public var developerFields: Int
    /// Definitions in big-endian byte order seen.
    public var bigEndianDefinitions: Int
    /// Data messages that had a compressed timestamp header.
    public var compressedTimestamps: Int

    public func all(_ global: UInt16) -> [FITMessage] { messages.filter { $0.global == global } }
    public func last(_ global: UInt16) -> FITMessage? { messages.last { $0.global == global } }
    public func first(_ global: UInt16) -> FITMessage? { messages.first { $0.global == global } }
}

public enum FIT {
    /// Seconds from 1970-01-01 to the FIT epoch, 1989-12-31T00:00:00Z.
    public static let epochUnix = 631_065_600

    // Global message numbers the summary uses.
    public static let fileID: UInt16 = 0
    public static let zonesTarget: UInt16 = 7
    public static let sport: UInt16 = 12
    public static let session: UInt16 = 18
    public static let lap: UInt16 = 19
    public static let record: UInt16 = 20
    public static let event: UInt16 = 21
    public static let deviceInfo: UInt16 = 23
    public static let activity: UInt16 = 34
    public static let fieldDescription: UInt16 = 206
    public static let developerDataID: UInt16 = 207
    /// The C706's save note (decision 261230-121500-120): manufacturer
    /// range, skipped by other readers. Fields: 0 records in the file,
    /// 1 seconds the ride recorded, 2 failed writes, 3 magic.
    public static let saveNote: UInt16 = 0xFF06
    public static let saveMagic: Int64 = 0xC706_F170

    /// FIT CRC-16 (as fit.crc16 on the device).
    public static func crc16<S: Sequence>(_ bytes: S, start: UInt16 = 0) -> UInt16 where S.Element == UInt8 {
        let tab: [UInt16] = [0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
                             0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400]
        var crc = start
        for b in bytes {
            var t = tab[Int(crc & 0xF)]
            crc = (crc >> 4) & 0x0FFF
            crc = crc ^ t ^ tab[Int(b & 0xF)]
            t = tab[Int(crc & 0xF)]
            crc = (crc >> 4) & 0x0FFF
            crc = crc ^ t ^ tab[Int((b >> 4) & 0xF)]
        }
        return crc
    }

    private struct FieldDef {
        var num: UInt8
        var size: Int
        var base: UInt8
    }

    private struct Definition {
        var global: UInt16
        var bigEndian: Bool
        var fields: [FieldDef]
        var developerSize: Int
        var size: Int
    }

    /// (size in bytes, signed, float, invalid pattern) of a base type number
    /// (the low 5 bits of the base type byte).
    private static func baseInfo(_ b: UInt8) -> (size: Int, signed: Bool, float: Bool, invalid: UInt64)? {
        switch b & 0x1F {
        case 0x00: return (1, false, false, 0xFF)              // enum
        case 0x01: return (1, true, false, 0x7F)               // sint8
        case 0x02: return (1, false, false, 0xFF)              // uint8
        case 0x03: return (2, true, false, 0x7FFF)             // sint16
        case 0x04: return (2, false, false, 0xFFFF)            // uint16
        case 0x05: return (4, true, false, 0x7FFF_FFFF)        // sint32
        case 0x06: return (4, false, false, 0xFFFF_FFFF)       // uint32
        case 0x08: return (4, false, true, 0xFFFF_FFFF)        // float32
        case 0x09: return (8, false, true, 0xFFFF_FFFF_FFFF_FFFF) // float64
        case 0x0A: return (1, false, false, 0)                 // uint8z
        case 0x0B: return (2, false, false, 0)                 // uint16z
        case 0x0C: return (4, false, false, 0)                 // uint32z
        case 0x0D: return (1, false, false, 0xFF)              // byte
        case 0x0E: return (8, true, false, 0x7FFF_FFFF_FFFF_FFFF) // sint64
        case 0x0F: return (8, false, false, 0xFFFF_FFFF_FFFF_FFFF) // uint64
        case 0x10: return (8, false, false, 0)                 // uint64z
        default: return nil
        }
    }

    private static func raw(_ d: [UInt8], _ p: Int, _ n: Int, _ big: Bool) -> UInt64 {
        var v: UInt64 = 0
        if big {
            for i in 0..<n { v = (v << 8) | UInt64(d[p + i]) }
        } else {
            for i in (0..<n).reversed() { v = (v << 8) | UInt64(d[p + i]) }
        }
        return v
    }

    private static func scalar(_ r: UInt64, _ info: (size: Int, signed: Bool, float: Bool, invalid: UInt64)) -> FITValue? {
        if r == info.invalid { return nil }
        if info.float {
            let d = info.size == 4 ? Double(Float(bitPattern: UInt32(truncatingIfNeeded: r))) : Double(bitPattern: r)
            return d.isFinite ? .double(d) : nil
        }
        if info.signed {
            let shift = UInt64(64 - 8 * info.size)
            return .int(Int64(bitPattern: r << shift) >> Int64(shift))
        }
        if r > UInt64(Int64.max) { return nil }
        return .int(Int64(r))
    }

    private static func decode(_ d: [UInt8], _ p: Int, _ f: FieldDef, _ big: Bool) -> FITValue? {
        if f.base & 0x1F == 0x07 {                      // string, NUL-terminated
            var end = p
            while end < p + f.size && d[end] != 0 { end += 1 }
            if end == p { return nil }
            return .string(String(decoding: d[p..<end], as: UTF8.self))
        }
        guard let info = baseInfo(f.base), f.size > 0 else { return nil }
        if f.size == info.size { return scalar(raw(d, p, info.size, big), info) }
        if f.size % info.size != 0 { return nil }       // not a whole number of values: skipped
        let n = f.size / info.size
        if info.float {
            var out: [Double?] = []
            for i in 0..<n { out.append(scalar(raw(d, p + i * info.size, info.size, big), info)?.double) }
            return out.allSatisfy({ $0 == nil }) ? nil : .doubles(out)
        }
        var out: [Int64?] = []
        for i in 0..<n {
            if case .int(let v)? = scalar(raw(d, p + i * info.size, info.size, big), info) {
                out.append(v)
            } else {
                out.append(nil)
            }
        }
        return out.allSatisfy({ $0 == nil }) ? nil : .ints(out)
    }

    /// Reads a FIT file. Messages are read up to the end of the data the
    /// header declares (or the end of the bytes when it declares none or
    /// more than there is), and up to the first message that is cut off.
    public static func read(_ data: Data) throws -> FITFile {
        let d = [UInt8](data)
        guard d.count >= 12, d[8] == 0x2E, d[9] == 0x46, d[10] == 0x49, d[11] == 0x54 else {
            throw FITReadError.notFIT
        }
        let hs = Int(d[0])
        guard hs >= 12, hs <= d.count else { throw FITReadError.notFIT }
        let declared = Int(raw(d, 4, 4, false))
        var end = d.count
        var crcValid: Bool?
        if declared > 0 && hs + declared + 2 <= d.count {
            end = hs + declared
            let want = UInt16(d[end]) | (UInt16(d[end + 1]) << 8)
            crcValid = crc16(d[0..<end]) == want
        }
        var file = FITFile(headerSize: hs, protocolVersion: Int(d[1]),
                           profileVersion: Int(raw(d, 2, 2, false)), dataSize: declared,
                           crcValid: crcValid, messages: [], truncated: false, developerFields: 0,
                           bigEndianDefinitions: 0, compressedTimestamps: 0)
        var defs: [UInt8: Definition] = [:]
        var lastTimestamp: Int64?
        var pos = hs
        while pos < end {
            let h = d[pos]
            if h & 0x80 != 0 {
                // compressed timestamp header: local 0..3, 5 bits of time offset
                let local = (h >> 5) & 0x03
                guard let def = defs[local], pos + 1 + def.size <= end else { file.truncated = true; break }
                var msg = message(d, pos + 1, def)
                let off = Int64(h & 0x1F)
                if let last = lastTimestamp {
                    var t = (last & ~0x1F) + off
                    if off < (last & 0x1F) { t += 0x20 }
                    lastTimestamp = t
                    msg.fields[253] = .int(t)
                }
                file.compressedTimestamps += 1
                file.messages.append(msg)
                pos += 1 + def.size
                continue
            }
            let local = h & 0x0F
            if h & 0x40 != 0 {
                guard pos + 6 <= end else { file.truncated = true; break }
                let big = d[pos + 2] == 1
                let global = UInt16(raw(d, pos + 3, 2, big))
                let nf = Int(d[pos + 5])
                var p = pos + 6
                guard p + 3 * nf <= end else { file.truncated = true; break }
                var fields: [FieldDef] = []
                var size = 0
                for _ in 0..<nf {
                    let f = FieldDef(num: d[p], size: Int(d[p + 1]), base: d[p + 2])
                    fields.append(f)
                    size += f.size
                    p += 3
                }
                var devSize = 0
                if h & 0x20 != 0 {
                    guard p + 1 <= end else { file.truncated = true; break }
                    let nd = Int(d[p])
                    p += 1
                    guard p + 3 * nd <= end else { file.truncated = true; break }
                    for i in 0..<nd { devSize += Int(d[p + 3 * i + 1]) }
                    file.developerFields += nd
                    p += 3 * nd
                }
                if big { file.bigEndianDefinitions += 1 }
                defs[local] = Definition(global: global, bigEndian: big, fields: fields,
                                         developerSize: devSize, size: size + devSize)
                pos = p
                continue
            }
            guard let def = defs[local], pos + 1 + def.size <= end else { file.truncated = true; break }
            let msg = message(d, pos + 1, def)
            if let t = msg.fields[253]?.int { lastTimestamp = t }
            file.messages.append(msg)
            pos += 1 + def.size
        }
        return file
    }

    private static func message(_ d: [UInt8], _ start: Int, _ def: Definition) -> FITMessage {
        var fields: [UInt8: FITValue] = [:]
        var p = start
        for f in def.fields {
            if let v = decode(d, p, f, def.bigEndian) { fields[f.num] = v }
            p += f.size
        }
        return FITMessage(global: def.global, fields: fields, developerBytes: def.developerSize)
    }
}
