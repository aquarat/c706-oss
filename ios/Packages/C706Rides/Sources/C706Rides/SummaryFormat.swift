// SPDX-License-Identifier: GPL-3.0-or-later
//
// Figures in the rider's units, written as the C706 writes them
// (c706.telemetry.units.format) and in the C706's order (the tiles of
// c706.ui.pages.summary). The units are the device's profile's when the app
// has read it (`profile.get`), else the phone's region.
import Foundation

public enum Quantity: Sendable {
    case speed, distance, altitude, power, hr, cadence, temperature, energy, duration
}

public struct RideUnits: Equatable, Codable, Sendable {
    public enum System: String, Codable, Sendable { case metric, imperial }

    public var distance: System
    public var altitude: System
    public var temperature: System
    public var clock24: Bool

    public init(distance: System, altitude: System, temperature: System, clock24: Bool) {
        self.distance = distance
        self.altitude = altitude
        self.temperature = temperature
        self.clock24 = clock24
    }

    /// The device profile's units: one system for everything, as on the C706.
    public init(profileUnits: String?, clock: String?) {
        let s: System = profileUnits == "imperial" ? .imperial : .metric
        self.init(distance: s, altitude: s, temperature: s, clock24: clock != "12h")
    }

    public static let metric = RideUnits(distance: .metric, altitude: .metric, temperature: .metric, clock24: true)
    public static let imperial = RideUnits(distance: .imperial, altitude: .imperial, temperature: .imperial, clock24: true)

    /// The phone's region: the US imperial throughout; the UK miles and feet
    /// with °C; elsewhere metric. Clock from the region's time format.
    public static func from(locale: Locale) -> RideUnits {
        let fmt = DateFormatter.dateFormat(fromTemplate: "j", options: 0, locale: locale) ?? "H"
        let clock24 = !fmt.contains("a")
        switch locale.measurementSystem {
        case .us:
            return RideUnits(distance: .imperial, altitude: .imperial, temperature: .imperial, clock24: clock24)
        case .uk:
            return RideUnits(distance: .imperial, altitude: .imperial, temperature: .metric, clock24: clock24)
        default:
            return RideUnits(distance: .metric, altitude: .metric, temperature: .metric, clock24: clock24)
        }
    }
}

/// One figure: a label, the value as text and its unit.
public struct Tile: Equatable, Sendable, Identifiable {
    public var label: String
    public var text: String
    public var suffix: String
    public var id: String { label }

    public init(_ label: String, _ text: String, _ suffix: String) {
        self.label = label
        self.text = text
        self.suffix = suffix
    }

    /// For VoiceOver: "Distance, 25.40 kilometres".
    public var spoken: String {
        if text == SummaryFormat.none { return "\(label), no value" }
        let unit = SummaryFormat.spokenUnit(suffix)
        return unit.isEmpty ? "\(label), \(text)" : "\(label), \(text) \(unit)"
    }
}

public enum SummaryFormat {
    public static let none = "--"
    static let mpsToKMH = 3.6
    static let mpsToMPH = 2.2369363
    static let mPerMi = 1609.344
    static let mToFt = 3.2808399
    public static let sep = " \u{00b7} "

    /// "%.Nf", without "-0" (units._fix).
    static func fix(_ v: Double, _ d: Int) -> String {
        var s = String(format: "%.\(d)f", v)
        if s.hasPrefix("-"), Double(s) == 0 { s.removeFirst() }
        return s
    }

    /// Rounded half away from zero (units._int).
    static func int(_ v: Double) -> String { String(Summaries.roundHalfAway(v)) }

    static func mmss(_ s: Double) -> String {
        let t = Int(s + 0.5)
        return String(format: "%d:%02d", t / 60, t % 60)
    }

    static func hmmss(_ s: Double) -> String {
        let t = Int(s + 0.5)
        return String(format: "%d:%02d:%02d", t / 3600, (t / 60) % 60, t % 60)
    }

    public static func unit(_ q: Quantity, _ u: RideUnits) -> String {
        switch q {
        case .speed: return u.distance == .imperial ? "mph" : "km/h"
        case .distance: return u.distance == .imperial ? "mi" : "km"
        case .altitude: return u.altitude == .imperial ? "ft" : "m"
        case .power: return "W"
        case .hr: return "bpm"
        case .cadence: return "rpm"
        case .temperature: return u.temperature == .imperial ? "\u{00b0}F" : "\u{00b0}C"
        case .energy: return "kcal"
        case .duration: return ""
        }
    }

    /// (text, unit) of a value in base units (units.format with the default
    /// unit of the quantity).
    public static func format(_ q: Quantity, _ value: Double?, _ u: RideUnits) -> (String, String) {
        let suf = unit(q, u)
        guard let v = value, v.isFinite else { return (none, suf) }
        switch q {
        case .speed:
            return (fix(v * (u.distance == .imperial ? mpsToMPH : mpsToKMH), 1), suf)
        case .distance:
            let x = v / (u.distance == .imperial ? mPerMi : 1000.0)
            return (x < 99.995 ? fix(x, 2) : fix(x, 1), suf)
        case .altitude:
            return (int(u.altitude == .imperial ? v * mToFt : v), suf)
        case .temperature:
            return (int(u.temperature == .imperial ? v * 1.8 + 32 : v), suf)
        case .power, .hr, .cadence, .energy:
            return (int(v), suf)
        case .duration:
            let d = max(v, 0)
            return (d < 3599.5 ? mmss(d) : hmmss(d), suf)
        }
    }

    public static func format(_ q: Quantity, _ value: Int?, _ u: RideUnits) -> (String, String) {
        format(q, value.map(Double.init), u)
    }

    /// "12.3 km", or "--" alone.
    public static func text(_ q: Quantity, _ value: Double?, _ u: RideUnits) -> String {
        let (t, s) = format(q, value, u)
        return s.isEmpty || t == none ? t : "\(t) \(s)"
    }

    public static func text(_ q: Quantity, _ value: Int?, _ u: RideUnits) -> String {
        text(q, value.map(Double.init), u)
    }

    static func tile(_ label: String, _ q: Quantity, _ v: Double?, _ u: RideUnits) -> Tile {
        let (t, s) = format(q, v, u)
        return Tile(label, t, s)
    }

    static func tile(_ label: String, _ q: Quantity, _ v: Int?, _ u: RideUnits) -> Tile {
        tile(label, q, v.map(Double.init), u)
    }

    /// The figures of a ride's summary in the C706's order (summary.tiles):
    /// the most wanted first; power, heart rate, cadence and calories only
    /// when the ride had them. The first four are the device's first screen.
    public static func tiles(_ s: RideSummary, _ u: RideUnits) -> [Tile] {
        var out = [tile("Distance", .distance, s.dist, u), tile("Moving time", .duration, s.moving, u),
                   tile("Avg speed", .speed, s.speedAvg, u), tile("Ascent", .altitude, s.ascent, u)]
        let pw = s.powerAvg != nil
        let hr = s.hrAvg != nil
        if pw {
            out.append(tile("Avg power", .power, s.powerAvg, u))
            out.append(tile("Norm. power", .power, s.np, u))
        }
        if hr { out.append(tile("Avg HR", .hr, s.hrAvg, u)) }
        if let k = s.kcal, k != 0 { out.append(tile("Calories", .energy, k, u)) }
        out.append(tile("Ride time", .duration, s.timer, u))
        out.append(tile("Elapsed time", .duration, s.elapsed, u))
        out.append(tile("Max speed", .speed, s.speedMax, u))
        out.append(tile("Descent", .altitude, s.descent, u))
        if pw {
            out.append(tile("Max power", .power, s.powerMax, u))
            out.append(Tile("Work", s.work.map { String($0) } ?? none, "kJ"))
            if let tss = s.tss {
                out.append(Tile("TSS", String(Int(tss + 0.5)), ""))
                out.append(Tile("IF", s.intensity.map { String(format: "%.2f", $0) } ?? none, ""))
            }
        }
        if hr { out.append(tile("Max HR", .hr, s.hrMax, u)) }
        if s.cadAvg != nil { out.append(tile("Avg cadence", .cadence, s.cadAvg, u)) }
        out.append(Tile("Laps", s.laps.map { String($0) } ?? none, ""))
        return out
    }

    /// The device shows this many tiles before the graphs (summary.GRAPHS_AFTER rows of two).
    public static let firstScreen = 8

    static let days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    static let months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

    /// HH:MM (or 7:05am) of local seconds (summary.clock_text).
    public static func clock(_ loc: Int, _ u: RideUnits) -> String {
        let t = ((loc % 86400) + 86400) % 86400
        var h = t / 3600
        let m = (t / 60) % 60
        if !u.clock24 {
            let ap = h < 12 ? "am" : "pm"
            h %= 12
            if h == 0 { h = 12 }
            return String(format: "%d:%02d", h, m) + ap
        }
        return String(format: "%02d:%02d", h, m)
    }

    /// "Tue 29 Dec 2026" of local seconds (summary.date_text).
    public static func date(_ loc: Int, year: Bool = true, weekday: Bool = true) -> String {
        let c = RideCalendar.civil(loc)
        var t = "\(c.day) \(months[c.month - 1])"
        if weekday {
            let wd = ((Summaries.floorDiv(loc, 86400) + 3) % 7 + 7) % 7
            t = days[wd] + " " + t
        }
        if year { t += " \(c.year)" }
        return t
    }

    /// (date line, time line) of a summary's heading (summary.head_texts):
    /// "Tue 29 Dec 2026" and "10:00 – 11:02 · Road · <route>".
    public static func heading(_ s: RideSummary, _ u: RideUnits, route: String? = nil) -> (String, String) {
        guard let loc = s.localStart else { return ("Date not known", route ?? "") }
        var sub = clock(loc, u)
        if let el = s.elapsed, el != 0 { sub += " \u{2013} " + clock(loc + el, u) }
        if let t = s.type { sub += sep + t.short }
        if let route, !route.isEmpty { sub += sep + route }
        return (date(loc), sub)
    }

    /// "1 h 2 min", "45 min", "40 s": a duration for totals and VoiceOver.
    public static func longDuration(_ s: Int) -> String {
        if s >= 3600 { return "\(s / 3600) h \((s / 60) % 60) min" }
        if s >= 60 { return "\(s / 60) min" }
        return "\(s) s"
    }

    static func spokenUnit(_ s: String) -> String {
        switch s {
        case "km": return "kilometres"
        case "mi": return "miles"
        case "m": return "metres"
        case "ft": return "feet"
        case "km/h": return "kilometres per hour"
        case "mph": return "miles per hour"
        case "W": return "watts"
        case "bpm": return "beats per minute"
        case "rpm": return "revolutions per minute"
        case "kcal": return "kilocalories"
        case "kJ": return "kilojoules"
        case "\u{00b0}C": return "degrees Celsius"
        case "\u{00b0}F": return "degrees Fahrenheit"
        default: return s
        }
    }
}
