// SPDX-License-Identifier: GPL-3.0-or-later
//
// Destination ops of the link protocol (docs/design/link-protocol.md 3.10,
// `feat` tag `nav`): the client names a place, the device finds the way,
// shows its preview with Go / Cancel and guides. Every op answers at once;
// what happens afterwards arrives as `nav` and `nav_arrived` events and
// through `nav.status`.
import Foundation

public enum NavLimits {
    /// The device keeps this many characters of a name (it cuts, not refuses).
    public static let maxName = 48
    /// 1e-7 degrees.
    public static let maxLat = 900_000_000
    public static let maxLon = 1_800_000_000
    /// The `feat` tag of a device that takes destinations.
    public static let feature = "nav"

    public static func isValid(lat: Int, lon: Int) -> Bool {
        (-maxLat...maxLat).contains(lat) && (-maxLon...maxLon).contains(lon)
    }

    /// A name as the device keeps it: trimmed and cut to 48 characters
    /// (Unicode scalars, as the device counts them); nil when nothing is left.
    public static func deviceName(_ name: String?) -> String? {
        guard let t = name?.trimmingCharacters(in: .whitespacesAndNewlines), !t.isEmpty else { return nil }
        var s = String.UnicodeScalarView()
        for u in t.unicodeScalars.prefix(maxName) { s.append(u) }
        let cut = String(s).trimmingCharacters(in: .whitespacesAndNewlines)
        return cut.isEmpty ? nil : cut
    }
}

extension ControlRequest {
    /// `lat` and `lon` in 1e-7 degrees. `name` goes as given (see
    /// `NavLimits.deviceName`); `go: true` asks for guidance without the
    /// preview, which the device honours only when the ride is stopped.
    public static func navGoto(lat: Int, lon: Int, name: String? = nil, go: Bool? = nil) -> ControlRequest {
        var a: [(String, CBOR)] = [("lat", .int(lat)), ("lon", .int(lon))]
        if let name { a.append(("name", .text(name))) }
        if let go { a.append(("go", .bool(go))) }
        return ControlRequest("nav.goto", a)
    }

    public static let navStatus = ControlRequest("nav.status")
    public static let navCancel = ControlRequest("nav.cancel")

    public static func navRecent(offset: Int? = nil) -> ControlRequest {
        ControlRequest("nav.recent", offset.map { [("offset", .int($0))] } ?? [])
    }
}

/// The navigation state as `nav.status` and the `nav` event give it. States
/// and `err` values this client does not know are kept as text.
public struct NavStatus: Sendable, Equatable {
    public enum Kind: Sendable, Equatable {
        case idle, waiting, searching, preview, failed, following, crow
        /// A state added after this client was written.
        case other
    }

    /// The device's word: `idle`, `waiting`, `searching`, `preview`, `failed`,
    /// `following`, `crow`.
    public var state: String
    public var name: String?
    /// 0..100 while searching (`nav.status` only).
    public var percent: Int?
    /// The plan's length in metres (preview).
    public var distance: Int?
    /// The plan is a straight line: no route was searched.
    public var line: Bool
    /// Metres to go (`nav.status` only, while guiding).
    public var left: Int?
    /// Why there is no plan (failed).
    public var error: String?

    public init(state: String, name: String? = nil, percent: Int? = nil, distance: Int? = nil, line: Bool = false,
                left: Int? = nil, error: String? = nil) {
        self.state = state
        self.name = name
        self.percent = percent
        self.distance = distance
        self.line = line
        self.left = left
        self.error = error
    }

    /// From a `nav.status` result (`key` "nav") or a `nav` event ("state").
    public init(_ v: CBOR, key: String = "nav") throws {
        state = try field(v, key) { $0.stringValue }
        name = v["name"]?.stringValue
        percent = v["pct"]?.intValue
        distance = v["dist"]?.intValue
        line = v["line"]?.boolValue ?? false
        left = v["left"]?.intValue
        error = v["err"]?.stringValue
    }

    public var kind: Kind {
        switch state {
        case "idle": return .idle
        case "waiting": return .waiting
        case "searching": return .searching
        case "preview": return .preview
        case "failed": return .failed
        case "following": return .following
        case "crow": return .crow
        default: return .other
        }
    }

    /// A request waits on the device (for a fix, the search, or the rider).
    public var isPending: Bool {
        switch kind {
        case .waiting, .searching, .preview, .failed: return true
        default: return false
        }
    }

    /// The device guides to a destination.
    public var isGuiding: Bool { kind == .following || kind == .crow }
}

/// A row of `nav.recent`: a place the rider started guidance to.
public struct NavPlace: Sendable, Equatable, Codable, Hashable {
    /// 1e-7 degrees.
    public var lat: Int
    public var lon: Int
    public var name: String
    /// Unix time the guidance last started there; 0 when the device had no time.
    public var time: Int64

    public init(lat: Int, lon: Int, name: String, time: Int64) {
        self.lat = lat
        self.lon = lon
        self.name = name
        self.time = time
    }

    public init(_ v: CBOR) throws {
        lat = try field(v, "lat") { $0.intValue }
        lon = try field(v, "lon") { $0.intValue }
        name = v["name"]?.stringValue ?? ""
        time = v["t"]?.int64Value ?? 0
    }
}

public struct NavRecentPage: Sendable, Equatable {
    public var places: [NavPlace]
    public var next: Int?

    public init(_ v: CBOR) throws {
        guard let rows = v["places"]?.arrayValue else { throw LinkError.malformed("field places") }
        places = try rows.map(NavPlace.init)
        next = try optionalField(v, "next") { $0.intValue }
    }
}

extension LinkSession {
    /// Hands the device a destination and returns the state right after
    /// (usually `searching`; a client accepts any). The name is cut to the
    /// device's 48 characters, and further when the request would not fit
    /// the link's frame (long names in scripts that need several bytes a
    /// character on a small BLE frame).
    @discardableResult
    public func navGoto(lat: Int, lon: Int, name: String? = nil, go: Bool? = nil) async throws -> String {
        var n = NavLimits.deviceName(name)
        let frame = max(info?.frame ?? Link.minFrame, Link.minFrame)
        while let cur = n, ControlRequest.navGoto(lat: lat, lon: lon, name: cur, go: go).encoded(id: UInt16.max).count > frame {
            let shorter = String(cur.dropLast()).trimmingCharacters(in: .whitespacesAndNewlines)
            n = shorter.isEmpty ? nil : shorter
        }
        let r = try await request(.navGoto(lat: lat, lon: lon, name: n, go: go))
        return r["nav"]?.stringValue ?? ""
    }

    public func navStatus() async throws -> NavStatus {
        try NavStatus(try await request(.navStatus).body)
    }

    /// Stops a search, closes a preview or a failure, or else ends the
    /// guidance to a destination. Answers ok with nothing to cancel.
    public func navCancel() async throws {
        try await request(.navCancel)
    }

    /// All pages of `nav.recent`, newest first.
    public func navRecent() async throws -> [NavPlace] {
        var out: [NavPlace] = []
        var offset: Int? = nil
        while true {
            let page = try NavRecentPage(try await request(.navRecent(offset: offset)).body)
            out += page.places
            guard let n = page.next else { return out }
            if let o = offset, n <= o { return out }
            offset = n
        }
    }
}
