// SPDX-License-Identifier: GPL-3.0-or-later
//
// Totals by week, month, year and all rides, as the C706 counts them
// (c706.record.history.History.totals, decision 261229-165631-76): rides,
// distance, moving time and ascent; weeks start on Monday; each ride falls
// on the day of its own local start (its own UTC offset, so a ride before a
// daylight-saving change keeps its day), "now" in the phone's offset. The
// phone adds totals per ride type.
import Foundation

/// Gregorian dates on integer day numbers (Howard Hinnant's algorithms, as
/// history.days_from_civil and recorder.civil on the device).
public enum RideCalendar {
    public static func daysFromCivil(_ y0: Int, _ m: Int, _ d: Int) -> Int {
        let y = m <= 2 ? y0 - 1 : y0
        let era = (y >= 0 ? y : y - 399) / 400
        let yoe = y - era * 400
        let mp = m > 2 ? m - 3 : m + 9
        let doy = (153 * mp + 2) / 5 + d - 1
        let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy
        return era * 146097 + doe - 719468
    }

    /// (year, month, day, hour, minute, second) of seconds since 1970 (UTC or local).
    public static func civil(_ s: Int) -> (year: Int, month: Int, day: Int, hour: Int, minute: Int, second: Int) {
        let days = Summaries.floorDiv(s, 86400)
        let rem = s - days * 86400
        let z = days + 719468
        let era = (z >= 0 ? z : z - 146096) / 146097
        let doe = z - era * 146097
        let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365
        var y = yoe + era * 400
        let doy = doe - (365 * yoe + yoe / 4 - yoe / 100)
        let mp = (5 * doy + 2) / 153
        let d = doy - (153 * mp + 2) / 5 + 1
        let m = mp < 10 ? mp + 3 : mp - 9
        if m <= 2 { y += 1 }
        return (y, m, d, rem / 3600, (rem / 60) % 60, rem % 60)
    }

    /// A ride's UTC offset in minutes from its id and UTC start (history.tz_from_id).
    public static func tzFromID(_ id: String, start: Int?) -> Int { Summaries.tzFromID(id, start: start) }

    /// Local seconds of a ride id's start (YYYYMMDD-HHMMSS…), as history.id_local.
    public static func idLocal(_ id: String) -> Int? {
        let c = Array(id.utf8)
        guard c.count >= 15, c[8] == UInt8(ascii: "-") else { return nil }
        func num(_ a: Int, _ b: Int) -> Int? {
            var v = 0
            for i in a..<b {
                guard c[i] >= 48, c[i] <= 57 else { return nil }
                v = v * 10 + Int(c[i] - 48)
            }
            return v
        }
        guard let y = num(0, 4), let mo = num(4, 6), let d = num(6, 8), let h = num(9, 11),
              let mi = num(11, 13), let s = num(13, 15), (1...12).contains(mo), (1...31).contains(d) else { return nil }
        return daysFromCivil(y, mo, d) * 86400 + h * 3600 + mi * 60 + s
    }

}

/// What the totals need of one ride.
public struct TotalsRide: Codable, Equatable, Sendable {
    public var id: String
    public var start: Int?               // UTC s
    public var tz: Int                   // min
    public var moving: Int?
    public var dist: Int?
    public var ascent: Int?
    public var type: RideType?

    public init(id: String, start: Int?, tz: Int, moving: Int?, dist: Int?, ascent: Int?, type: RideType?) {
        self.id = id
        self.start = start
        self.tz = tz
        self.moving = moving
        self.dist = dist
        self.ascent = ascent
        self.type = type
    }

    public init(_ s: RideSummary) {
        self.init(id: s.id, start: s.start, tz: s.tz, moving: s.moving, dist: s.dist, ascent: s.ascent, type: s.type)
    }
}

public struct Total: Equatable, Sendable {
    public var rides = 0
    public var dist = 0
    public var moving = 0
    public var ascent = 0

    public init() {}

    mutating func add(_ r: TotalsRide) {
        rides += 1
        dist += r.dist ?? 0
        moving += r.moving ?? 0
        ascent += r.ascent ?? 0
    }
}

public enum TotalsPeriod: String, CaseIterable, Sendable {
    case week, month, year, all

    public var title: String {
        switch self {
        case .week: return "This week"
        case .month: return "This month"
        case .year: return "This year"
        case .all: return "All rides"
        }
    }
}

public struct PeriodTotals: Sendable {
    public var period: TotalsPeriod
    public var total: Total
    /// Per ride type, in RideType order, then the rides without a type (nil).
    public var byType: [(type: RideType?, total: Total)]
}

public enum RideTotals {
    /// 2000-01-02: before this the time is not known and only "all" counts
    /// (the device's rule).
    static let knownAfter = 946_684_800 + 86400

    /// Totals for this week (from Monday), month, year and all rides, at
    /// UTC `now` with the phone's offset `tzMin` (minutes).
    public static func compute(_ rides: [TotalsRide], now: Int?, tzMin: Int) -> [PeriodTotals] {
        let known = now.map { $0 > knownAfter } ?? false
        var wk0 = 0, m0 = 0, m1 = 0, y0 = 0, y1 = 0
        if known, let now {
            let loc = now + tzMin * 60
            let today = Summaries.floorDiv(loc, 86400)
            wk0 = today - ((today + 3) % 7 + 7) % 7
            let c = RideCalendar.civil(loc)
            m0 = RideCalendar.daysFromCivil(c.year, c.month, 1)
            m1 = RideCalendar.daysFromCivil(c.month == 12 ? c.year + 1 : c.year, c.month == 12 ? 1 : c.month + 1, 1)
            y0 = RideCalendar.daysFromCivil(c.year, 1, 1)
            y1 = RideCalendar.daysFromCivil(c.year + 1, 1, 1)
        }
        var totals: [TotalsPeriod: (Total, [RideType?: Total])] = [:]
        for p in TotalsPeriod.allCases { totals[p] = (Total(), [:]) }
        func add(_ p: TotalsPeriod, _ r: TotalsRide) {
            var (t, by) = totals[p]!
            t.add(r)
            var bt = by[r.type] ?? Total()
            bt.add(r)
            by[r.type] = bt
            totals[p] = (t, by)
        }
        for r in rides {
            add(.all, r)
            guard known, let start = r.start, start != 0 else { continue }
            let day = Summaries.floorDiv(start + r.tz * 60, 86400)
            if wk0 <= day && day < wk0 + 7 { add(.week, r) }
            if m0 <= day && day < m1 { add(.month, r) }
            if y0 <= day && day < y1 { add(.year, r) }
        }
        let order: [RideType?] = RideType.allCases.map { Optional($0) } + [nil]
        return TotalsPeriod.allCases.map { p in
            let (t, by) = totals[p]!
            return PeriodTotals(period: p, total: t,
                                byType: order.compactMap { k in by[k].map { (k, $0) } })
        }
    }
}
