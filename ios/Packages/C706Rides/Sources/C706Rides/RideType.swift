// SPDX-License-Identifier: GPL-3.0-or-later
//
// Ride types as the C706 has them (c706.telemetry.ridetype, decision
// 261230-182000-160): a key, a label, a short label and the FIT sport /
// sub_sport. A file with cycling / generic (every file from before ride
// types) has no type, shown as "Not set".
import Foundation

public enum RideType: String, CaseIterable, Codable, Sendable {
    case road, gravel, mtb, ebike, emtb, indoor

    public var label: String {
        switch self {
        case .road: return "Road"
        case .gravel: return "Gravel"
        case .mtb: return "Mountain bike"
        case .ebike: return "E-bike"
        case .emtb: return "E-mountain bike"
        case .indoor: return "Indoor"
        }
    }

    /// For a narrow place (a list row), as ridetype.short.
    public var short: String {
        switch self {
        case .mtb: return "MTB"
        case .emtb: return "E-MTB"
        default: return label
        }
    }

    public var isEBike: Bool { self == .ebike || self == .emtb }

    /// FIT sub_sport under sport 2 (cycling).
    public var subSport: Int {
        switch self {
        case .road: return 7
        case .gravel: return 46
        case .mtb: return 8
        case .ebike: return 28
        case .emtb: return 47
        case .indoor: return 6
        }
    }

    /// An SF Symbol for the type.
    public var symbol: String {
        switch self {
        case .road, .gravel: return "bicycle"
        case .mtb: return "mountain.2"
        case .ebike, .emtb: return "bolt"
        case .indoor: return "house"
        }
    }

    public static let notSet = "Not set"

    /// The label of a key the link sends ("Not set" for none, the key itself
    /// for one this app does not know yet).
    public static func label(of key: String?) -> String {
        guard let key else { return notSet }
        return RideType(rawValue: key)?.label ?? key
    }

    /// The type a file's sport / sub_sport stand for (ridetype.from_fit):
    /// sport 21 (e_biking) is an e-bike type, E-mountain bike with sub_sport
    /// e_bike_mountain or mountain.
    public static func fromFIT(sport: Int?, subSport: Int?) -> RideType? {
        if sport == 21 { return subSport == 47 || subSport == 8 ? .emtb : .ebike }
        guard sport == 2, let subSport else { return nil }
        return allCases.first { $0.subSport == subSport }
    }
}
