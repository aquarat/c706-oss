// SPDX-License-Identifier: GPL-3.0-or-later
//
// Route ops of the link protocol (docs/design/link-protocol.md 3.9): the
// requests, the typed results, and the upload limits. The upload itself (the
// client's bulk chunks within the device's credit window, section 7.1) is in
// LinkSession.putRoute.
import Foundation

public enum RouteLimits {
    /// route.put `size` upper bound.
    public static let maxSize = 16 * 1024 * 1024
    /// route.put `name` length bound (characters).
    public static let maxName = 64
    /// The formats a device converts.
    public static let formats = ["gpx", "fit", "c7r"]

    /// "gpx", "fit" or "c7r" from a file name's extension.
    public static func format(ofName name: String) -> String? {
        let ext = (name as NSString).pathExtension.lowercased()
        return formats.contains(ext) ? ext : nil
    }

    /// The format from the first bytes, for files without a usable extension.
    public static func format(sniffing data: Data) -> String? {
        let head = [UInt8](data.prefix(64))
        if head.count >= 4, Array(head[0..<4]) == [0x43, 0x37, 0x52, 0x31] { return "c7r" }    // C7R1
        if head.count >= 12, Array(head[8..<12]) == [0x2E, 0x46, 0x49, 0x54] { return "fit" }  // .FIT
        let text = String(decoding: head, as: UTF8.self)
        if text.contains("<gpx") || text.contains("<?xml") { return "gpx" }
        return nil
    }

    /// A name the device accepts: at most 64 characters, extension kept.
    public static func deviceName(_ name: String, format: String) -> String {
        var base = (name as NSString).lastPathComponent
        if RouteLimits.format(ofName: base) != nil { base = (base as NSString).deletingPathExtension }
        base = base.trimmingCharacters(in: .whitespacesAndNewlines)
        if base.isEmpty { base = "route" }
        let room = maxName - format.count - 1
        if base.count > room { base = String(base.prefix(room)) }
        return base + "." + format
    }
}

extension ControlRequest {
    public static func routeList(offset: Int? = nil) -> ControlRequest {
        ControlRequest("route.list", offset.map { [("offset", .int($0))] } ?? [])
    }

    public static func routePut(name: String, size: Int, sha256: [UInt8], fmt: String? = nil) -> ControlRequest {
        var a: [(String, CBOR)] = [("name", .text(name)), ("size", .int(size)), ("sha256", .bytes(Data(sha256)))]
        if let fmt { a.append(("fmt", .text(fmt))) }
        return ControlRequest("route.put", a)
    }

    public static let routeCommit = ControlRequest("route.commit")
    public static let routeJob = ControlRequest("route.job")

    public static func routeDel(_ route: String) -> ControlRequest {
        ControlRequest("route.del", [("route", .text(route))])
    }
}

public struct RouteRow: Sendable, Equatable, Codable, Hashable, Identifiable {
    public var id: String
    public var name: String
    /// Metres.
    public var distance: Int
    /// Metres; nil when the route has no elevation.
    public var ascent: Int?
    public var climbs: Int
    /// Loaded for navigation on the device.
    public var active: Bool

    public init(id: String, name: String, distance: Int, ascent: Int?, climbs: Int, active: Bool) {
        self.id = id
        self.name = name
        self.distance = distance
        self.ascent = ascent
        self.climbs = climbs
        self.active = active
    }

    public init(_ v: CBOR) throws {
        id = try field(v, "id") { $0.stringValue }
        name = try field(v, "name") { $0.stringValue }
        distance = try field(v, "dist") { $0.intValue }
        ascent = try optionalField(v, "asc") { $0.intValue }
        climbs = try field(v, "climbs") { $0.intValue }
        active = try field(v, "active") { $0.boolValue }
    }

    /// `^[a-z0-9][a-z0-9-]{0,39}$`
    public static func isValidID(_ s: String) -> Bool {
        guard (1...40).contains(s.count), let first = s.unicodeScalars.first, first != "-" else { return false }
        return s.unicodeScalars.allSatisfy { ("a"..."z").contains($0) || ("0"..."9").contains($0) || $0 == "-" }
    }
}

public struct RoutePage: Sendable, Equatable {
    public var routes: [RouteRow]
    public var next: Int?

    public init(_ v: CBOR) throws {
        guard let rows = v["routes"]?.arrayValue else { throw LinkError.malformed("field routes") }
        routes = try rows.map(RouteRow.init)
        next = try optionalField(v, "next") { $0.intValue }
    }
}

/// The answer to route.put.
public enum RoutePutStart: Sendable, Equatable {
    /// Send bytes [offset, size) with this transfer id within `window` chunks.
    case upload(xfer: UInt8, offset: Int, window: Int)
    /// A route made from a file with this SHA-256 is already on the device.
    case exists(route: String)

    public init(_ v: CBOR) throws {
        if let r = v["route"]?.stringValue {
            self = .exists(route: r)
            return
        }
        let x = try field(v, "xfer") { $0.intValue }
        guard (1...255).contains(x) else { throw LinkError.malformed("field xfer") }
        let off = try field(v, "offset") { $0.intValue }
        let win = try field(v, "win") { $0.intValue }
        guard off >= 0, win >= 1 else { throw LinkError.malformed("field offset/win") }
        self = .upload(xfer: UInt8(x), offset: off, window: win)
    }
}

public struct RouteJob: Sendable, Equatable {
    public enum State: String, Sendable {
        case idle, converting, done, failed
    }

    public var state: State
    public var name: String?
    public var percent: Int?
    public var route: String?
    public var error: String?

    public init(state: State, name: String? = nil, percent: Int? = nil, route: String? = nil, error: String? = nil) {
        self.state = state
        self.name = name
        self.percent = percent
        self.route = route
        self.error = error
    }

    public init(_ v: CBOR) throws {
        let s = try field(v, "state") { $0.stringValue }
        guard let st = State(rawValue: s) else { throw LinkError.malformed("field state") }
        state = st
        name = v["name"]?.stringValue
        percent = v["pct"]?.intValue
        route = v["route"]?.stringValue
        error = v["err"]?.stringValue
    }
}

/// What putRoute did.
public enum RouteUploadResult: Sendable, Equatable {
    /// The bytes are on the device and its conversion started: poll routeJob.
    case committed
    /// The device already has a route made from this file.
    case alreadyOnDevice(String)
}
