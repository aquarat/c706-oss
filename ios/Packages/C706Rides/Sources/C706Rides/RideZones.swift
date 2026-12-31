// SPDX-License-Identifier: GPL-3.0-or-later
//
// Heart-rate and power zones (c706.telemetry.zones): HR zones 0..5 (zone 0
// below zone 1, zone 5 open-ended), power zones 0..7 (zone 0 is 0 W, 1..7 the
// Coggan levels). The bounds come from the device's profile over the link
// (`profile.get`, in bpm and W); without them the app shows no zones on the
// graphs. Time in zones comes from the file's session, as the C706 counted
// it during the ride.
import Foundation

public enum ZoneKind: Sendable {
    case hr, power

    public var names: [String] {
        switch self {
        case .hr: return ["Rest", "Warm up", "Easy", "Aerobic", "Threshold", "Maximum"]
        case .power: return ["Coasting", "Recovery", "Endurance", "Tempo", "Threshold", "VO2max", "Anaerobic",
                             "Neuromuscular"]
        }
    }
}

public struct RideZones: Equatable, Codable, Sendable {
    /// Upper bounds in bpm of HR zones 0..4 (5 values).
    public var hr: [Int]?
    /// Upper bounds in W of power zones 1..6 (6 values).
    public var power: [Int]?

    public init(hr: [Int]?, power: [Int]?) {
        self.hr = hr?.count == 5 ? hr : nil
        self.power = power?.count == 6 ? power : nil
    }

    public func bounds(_ k: ZoneKind) -> [Int]? { k == .hr ? hr : power }

    /// The zone of a value (zones.zone_of), nil without bounds.
    public func zone(_ k: ZoneKind, _ value: Int) -> Int? {
        guard let b = bounds(k) else { return nil }
        switch k {
        case .hr:
            if value <= 0 { return 0 }
            return b.filter { value >= $0 }.count
        case .power:
            if value <= 0 { return 0 }
            return 1 + b.filter { value >= $0 }.count
        }
    }

    /// (zone, lower bound, upper bound or nil for the open top) of each zone
    /// with a range of values, for bands behind a graph. Power zone 0 (0 W)
    /// has none.
    public func bands(_ k: ZoneKind) -> [(zone: Int, lo: Int, hi: Int?)] {
        guard let b = bounds(k) else { return [] }
        switch k {
        case .hr:
            return (0...5).map { z in (z, z == 0 ? 0 : b[z - 1], z < 5 ? b[z] : nil) }
        case .power:
            return (1...7).map { z in (z, z == 1 ? 0 : b[z - 2], z <= 6 ? b[z - 1] : nil) }
        }
    }
}
