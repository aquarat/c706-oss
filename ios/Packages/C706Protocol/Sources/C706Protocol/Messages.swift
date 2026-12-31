// SPDX-License-Identifier: GPL-3.0-or-later
//
// Control messages (section 2.1 and 3 of docs/design/link-protocol.md) and the
// typed results the app uses.
import Foundation

public enum LinkError: Error, Equatable, Sendable {
    /// The device answered {"ok": false, "err": ...}. Known values are in
    /// section 3.8; unknown ones are shown as they are.
    case device(String)
    case malformed(String)
    case timeout(String)
    case disconnected
    case unsupportedProtocol(Int)
    /// The device's reply MAC in auth.prove was wrong.
    case authFailed
    /// A transfer stopped before its end. `partial` holds the contiguous bytes
    /// received from the start of the object, for resuming.
    case transferInterrupted(partial: Data, reason: String)
    case crcMismatch
    /// A route upload stopped: the device sent ABORT (`gap`, `size`,
    /// `no space`, `io`) or no device ack came in time (`timeout`). The device
    /// keeps the bytes it took; route.put again resumes.
    case uploadInterrupted(String)
}

public struct ControlRequest: Sendable, Equatable {
    public var op: String
    public var args: [CBORPair]

    public init(_ op: String, _ args: [(String, CBOR)] = []) {
        self.op = op
        self.args = args.map { CBORPair($0.0, $0.1) }
    }

    /// `{"id", "op", args...}`; without `id` for messages that get no answer (ack).
    public func encoded(id: UInt16?) -> Data {
        var pairs: [CBORPair] = []
        if let id { pairs.append(CBORPair("id", .unsigned(UInt64(id)))) }
        pairs.append(CBORPair("op", .text(op)))
        pairs += args
        return CBOR.map(pairs).encoded()
    }

    // MARK: v0 requests

    public static func info(frame: Int? = nil) -> ControlRequest {
        ControlRequest("info", frame.map { [("frame", .int($0))] } ?? [])
    }

    public static let status = ControlRequest("status")

    public static func timeSet(unixMs: Int64, tzOffsetS: Int?, tz: String?) -> ControlRequest {
        var a: [(String, CBOR)] = [("unix_ms", .int64(unixMs))]
        if let tzOffsetS { a.append(("tz_offset_s", .int(tzOffsetS))) }
        if let tz { a.append(("tz", .text(tz))) }
        return ControlRequest("time.set", a)
    }

    public static func timeSet(now: Date, timeZone: TimeZone) -> ControlRequest {
        timeSet(unixMs: Int64((now.timeIntervalSince1970 * 1000).rounded(.down)),
                tzOffsetS: timeZone.secondsFromGMT(for: now), tz: timeZone.identifier)
    }

    public static func rideList(offset: Int? = nil, unsynced: Bool? = nil) -> ControlRequest {
        var a: [(String, CBOR)] = []
        if let offset { a.append(("offset", .int(offset))) }
        if let unsynced { a.append(("unsynced", .bool(unsynced))) }
        return ControlRequest("ride.list", a)
    }

    public static func rideGet(_ ride: String, offset: Int? = nil) -> ControlRequest {
        var a: [(String, CBOR)] = [("ride", .text(ride))]
        if let offset { a.append(("offset", .int(offset))) }
        return ControlRequest("ride.get", a)
    }

    public static func rideAck(_ ride: String, crc32: UInt32? = nil) -> ControlRequest {
        var a: [(String, CBOR)] = [("ride", .text(ride))]
        if let crc32 { a.append(("crc32", .unsigned(UInt64(crc32)))) }
        return ControlRequest("ride.ack", a)
    }

    public static func rideDel(_ ride: String, crc32: UInt32? = nil, force: Bool? = nil) -> ControlRequest {
        var a: [(String, CBOR)] = [("ride", .text(ride))]
        if let crc32 { a.append(("crc32", .unsigned(UInt64(crc32)))) }
        if let force { a.append(("force", .bool(force))) }
        return ControlRequest("ride.del", a)
    }

    public static func logsGet(offset: Int? = nil) -> ControlRequest {
        ControlRequest("logs.get", offset.map { [("offset", .int($0))] } ?? [])
    }

    public static let xferCancel = ControlRequest("xfer.cancel")

    /// The rider's settings that matter to a client (units, clock, heart
    /// rate and power zones). Newer than v0 and without a `feat` tag: a
    /// device without it answers `unknown op`.
    public static let profileGet = ControlRequest("profile.get")

    public static func ack(xfer: UInt8, seq: UInt16) -> ControlRequest {
        ControlRequest("ack", [("xfer", .unsigned(UInt64(xfer))), ("seq", .unsigned(UInt64(seq)))])
    }

    public static let authChallenge = ControlRequest("auth.challenge")

    public static func authProve(kid: [UInt8], cnonce: [UInt8], mac: [UInt8]) -> ControlRequest {
        ControlRequest("auth.prove", [("kid", .bytes(Data(kid))), ("cnonce", .bytes(Data(cnonce))),
                                      ("mac", .bytes(Data(mac)))])
    }

    public static func authMint(name: String? = nil) -> ControlRequest {
        ControlRequest("auth.mint", name.map { [("name", .text($0))] } ?? [])
    }

    public static func authRevoke(kid: [UInt8]? = nil) -> ControlRequest {
        ControlRequest("auth.revoke", kid.map { [("kid", .bytes(Data($0)))] } ?? [])
    }

    /// Ops whose successful response starts a bulk transfer.
    public var startsTransfer: Bool { op == "ride.get" || op == "logs.get" }
}

public struct ControlResponse: Sendable, Equatable {
    public var id: Int
    public var ok: Bool
    public var err: String?
    /// The whole response map.
    public var body: CBOR

    public init(parsing frame: Data) throws {
        let v: CBOR
        do { v = try CBOR.decode(frame) } catch { throw LinkError.malformed("response is not CBOR") }
        guard v.mapValue != nil, let id = v["id"]?.intValue, let ok = v["ok"]?.boolValue else {
            throw LinkError.malformed("response without id/ok")
        }
        self.id = id
        self.ok = ok
        err = v["err"]?.stringValue
        body = v
    }

    public subscript(key: String) -> CBOR? { body[key] }
}

func field<T>(_ v: CBOR, _ key: String, _ get: (CBOR) -> T?) throws -> T {
    guard let f = v[key], let t = get(f) else { throw LinkError.malformed("field \(key)") }
    return t
}

/// `uint or null` and absent fields both read as nil.
func optionalField<T>(_ v: CBOR, _ key: String, _ get: (CBOR) -> T?) throws -> T? {
    guard let f = v[key], !f.isNull else { return nil }
    guard let t = get(f) else { throw LinkError.malformed("field \(key)") }
    return t
}

public struct DeviceInfo: Sendable, Equatable {
    public var proto: Int
    public var fw: String
    public var board: String
    public var dev: String
    public var battery: Int?
    public var freeKB: Int?
    public var frame: Int
    public var rec: String
    public var auth: Bool
    public var time: Int64?
    public var features: [String]

    public init(_ v: CBOR) throws {
        proto = try field(v, "proto") { $0.intValue }
        fw = try field(v, "fw") { $0.stringValue }
        board = try field(v, "board") { $0.stringValue }
        dev = try field(v, "dev") { $0.stringValue }
        battery = try optionalField(v, "bat") { $0.intValue }
        freeKB = try optionalField(v, "free_kb") { $0.intValue }
        frame = try field(v, "frame") { $0.intValue }
        rec = try field(v, "rec") { $0.stringValue }
        auth = try field(v, "auth") { $0.boolValue }
        time = try optionalField(v, "time") { $0.int64Value }
        features = (v["feat"]?.arrayValue ?? []).compactMap(\.stringValue)
    }
}

public struct DeviceStatus: Sendable, Equatable {
    public var rec: String
    public var rides: Int
    public var unsynced: Int
    public var freeKB: Int?
    public var battery: Int?

    public init(_ v: CBOR) throws {
        rec = try field(v, "rec") { $0.stringValue }
        rides = try field(v, "rides") { $0.intValue }
        unsynced = try field(v, "unsynced") { $0.intValue }
        freeKB = try optionalField(v, "free_kb") { $0.intValue }
        battery = try optionalField(v, "bat") { $0.intValue }
    }
}

public struct RideRow: Sendable, Equatable, Codable, Hashable {
    public var id: String
    /// Session start, UTC seconds.
    public var start: Int64?
    /// Elapsed time, seconds.
    public var duration: Int?
    /// Metres.
    public var distance: Int?
    public var size: Int
    public var synced: Bool
    /// The file holds less than the ride recorded: storage failed for part
    /// of it, so the totals are the whole ride's and the records are not
    /// (link-protocol.md 3.5). The key is only in such a row.
    public var gaps: Bool
    /// A ride merged on the device: the ids of the rides it replaces
    /// ("Merged rides", 3.5). Empty for any other ride.
    public var parts: [String]
    /// The ride type the file's session names (`road`, `gravel`, `mtb`,
    /// `ebike`, `emtb`, `indoor`; C706Rides' `RideType`). nil for a file written before
    /// ride types, and kept as text when this client does not know the value.
    public var type: String?
    /// The file was rewritten on the device (its type changed) after a
    /// client acknowledged it: fetch it again from 0 and acknowledge with the
    /// new CRC-32 ("Changed rides", 3.5). The key is only in such a row.
    public var changed: Bool

    public init(id: String, start: Int64?, duration: Int?, distance: Int?, size: Int, synced: Bool,
                gaps: Bool = false, parts: [String] = [], type: String? = nil, changed: Bool = false) {
        self.id = id
        self.start = start
        self.duration = duration
        self.distance = distance
        self.size = size
        self.synced = synced
        self.gaps = gaps
        self.parts = parts
        self.type = type
        self.changed = changed
    }

    public init(_ v: CBOR) throws {
        id = try field(v, "id") { $0.stringValue }
        start = try optionalField(v, "start") { $0.int64Value }
        duration = try optionalField(v, "dur") { $0.intValue }
        distance = try optionalField(v, "dist") { $0.intValue }
        size = try field(v, "size") { $0.intValue }
        synced = try field(v, "synced") { $0.boolValue }
        gaps = v["gaps"]?.boolValue ?? false
        // ids in another shape never become file names: left out
        parts = (v["parts"]?.arrayValue ?? []).compactMap(\.stringValue).filter(RideRow.isValidID)
        type = v["type"]?.stringValue
        changed = v["changed"]?.boolValue ?? false
    }

    /// `^[0-9]{8}-[0-9]{6}(-[0-9]{1,3})?$`
    public static func isValidID(_ s: String) -> Bool {
        let parts = s.split(separator: "-", omittingEmptySubsequences: false)
        func digits(_ p: Substring, _ range: ClosedRange<Int>) -> Bool {
            range.contains(p.count) && p.allSatisfy { $0.isASCII && $0.isNumber }
        }
        switch parts.count {
        case 2: return digits(parts[0], 8...8) && digits(parts[1], 6...6)
        case 3: return digits(parts[0], 8...8) && digits(parts[1], 6...6) && digits(parts[2], 1...3)
        default: return false
        }
    }
}

/// The rider's profile on the device (`profile.get`). Every value may be
/// absent: a key the device does not send, or sends with a type or value
/// this client does not expect, is nil here; unknown keys are ignored.
public struct DeviceProfile: Sendable, Equatable, Codable {
    public enum Units: String, Sendable, Codable { case metric, imperial }
    public enum Clock: String, Sendable, Codable {
        case h24 = "24h"
        case h12 = "12h"
    }
    /// How the heart rate zones are set: from the maximum heart rate or
    /// from the lactate threshold.
    public enum HRZoneMode: String, Sendable, Codable { case max, lthr }

    public var units: Units?
    public var clock: Clock?
    public var hrZoneMode: HRZoneMode?
    /// bpm.
    public var maxHR: Int?
    /// Lactate threshold heart rate, bpm.
    public var lthr: Int?
    /// Functional threshold power, W.
    public var ftp: Int?
    /// Upper bounds in bpm of heart rate zones 0 to 4 (five values).
    public var hrZones: [Int]?
    /// Upper bounds in W of power zones 1 to 6 (six values).
    public var powerZones: [Int]?

    public init(units: Units? = nil, clock: Clock? = nil, hrZoneMode: HRZoneMode? = nil, maxHR: Int? = nil,
                lthr: Int? = nil, ftp: Int? = nil, hrZones: [Int]? = nil, powerZones: [Int]? = nil) {
        self.units = units
        self.clock = clock
        self.hrZoneMode = hrZoneMode
        self.maxHR = maxHR
        self.lthr = lthr
        self.ftp = ftp
        self.hrZones = hrZones
        self.powerZones = powerZones
    }

    /// From the `profile.get` result map; never throws.
    public init(_ v: CBOR) {
        func uint(_ c: CBOR?) -> Int? {
            guard let n = c?.uintValue, n <= UInt64(Int32.max) else { return nil }
            return Int(n)
        }
        func uints(_ key: String, count: Int) -> [Int]? {
            guard let a = v[key]?.arrayValue, a.count == count else { return nil }
            let out = a.compactMap { uint($0) }
            return out.count == count ? out : nil
        }
        units = v["units"]?.stringValue.flatMap(Units.init(rawValue:))
        clock = v["clock"]?.stringValue.flatMap(Clock.init(rawValue:))
        hrZoneMode = v["hr_zone_mode"]?.stringValue.flatMap(HRZoneMode.init(rawValue:))
        maxHR = uint(v["max_hr"])
        lthr = uint(v["lthr"])
        ftp = uint(v["ftp"])
        hrZones = uints("hr_zones", count: 5)
        powerZones = uints("power_zones", count: 6)
    }

    enum CodingKeys: String, CodingKey {
        case units, clock, lthr, ftp
        case hrZoneMode = "hr_zone_mode"
        case maxHR = "max_hr"
        case hrZones = "hr_zones"
        case powerZones = "power_zones"
    }
}

public struct RidePage: Sendable, Equatable {
    public var rides: [RideRow]
    public var next: Int?

    public init(_ v: CBOR) throws {
        guard let rows = v["rides"]?.arrayValue else { throw LinkError.malformed("field rides") }
        rides = try rows.map(RideRow.init)
        next = try optionalField(v, "next") { $0.intValue }
    }
}

public struct TransferStart: Sendable, Equatable {
    public var xfer: UInt8
    public var size: Int
    public var crc32: UInt32
    public var offset: Int
    public var window: Int
    public var codec: String?

    public init(xfer: UInt8, size: Int, crc32: UInt32, offset: Int, window: Int, codec: String? = nil) {
        self.xfer = xfer
        self.size = size
        self.crc32 = crc32
        self.offset = offset
        self.window = window
        self.codec = codec
    }

    public init(_ v: CBOR) throws {
        let x = try field(v, "xfer") { $0.intValue }
        guard (1...255).contains(x) else { throw LinkError.malformed("field xfer") }
        xfer = UInt8(x)
        size = try field(v, "size") { $0.intValue }
        let c = try field(v, "crc32") { $0.uintValue }
        guard c <= 0xFFFF_FFFF else { throw LinkError.malformed("field crc32") }
        crc32 = UInt32(c)
        offset = try field(v, "offset") { $0.intValue }
        window = try field(v, "win") { $0.intValue }
        codec = v["codec"]?.stringValue
        guard offset <= size, size >= 0 else { throw LinkError.malformed("offset beyond size") }
    }
}

public enum LinkEvent: Sendable, Equatable {
    /// A ride was finished and can be fetched; `gaps` as in the ride's row.
    case rideSaved(ride: String, size: Int, gaps: Bool)
    /// The type of a finished ride was changed on the device: same id and
    /// size, other bytes ("Changed rides", 3.5). Fetch it again from 0.
    case rideChanged(ride: String, size: Int?, type: String?)
    case rec(String)
    case routeAdded(route: String, name: String)
    case routeFailed(name: String, error: String)
    /// The navigation state changed (3.10), whoever caused it.
    case nav(NavStatus)
    /// The rider reached the destination; a `nav` event with `idle` follows.
    case navArrived(name: String?)
    case other(String)

    public init?(_ frame: Data) {
        guard let v = try? CBOR.decode(frame), let evt = v["evt"]?.stringValue else { return nil }
        switch evt {
        case "ride_saved":
            guard let r = v["ride"]?.stringValue, let s = v["size"]?.intValue else { return nil }
            self = .rideSaved(ride: r, size: s, gaps: v["gaps"]?.boolValue ?? false)
        case "ride_changed":
            guard let r = v["ride"]?.stringValue else { return nil }
            self = .rideChanged(ride: r, size: v["size"]?.intValue, type: v["type"]?.stringValue)
        case "rec":
            guard let r = v["rec"]?.stringValue else { return nil }
            self = .rec(r)
        case "route_added":
            guard let r = v["route"]?.stringValue, let n = v["name"]?.stringValue else { return nil }
            self = .routeAdded(route: r, name: n)
        case "route_failed":
            guard let n = v["name"]?.stringValue else { return nil }
            self = .routeFailed(name: n, error: v["err"]?.stringValue ?? "")
        case "nav":
            guard let st = try? NavStatus(v, key: "state") else { return nil }
            self = .nav(st)
        case "nav_arrived":
            self = .navArrived(name: v["name"]?.stringValue)
        default:
            self = .other(evt)
        }
    }
}
