// SPDX-License-Identifier: GPL-3.0-or-later
//
// A ride's graphs as the C706 draws them (c706.record.series, decision
// 261229-172517-84; the screens in c706.ui.ride_graphs, 261229-172517-85):
// heart rate, power, elevation, temperature and speed, each averaged into
// `width` columns by ride time (the record's index: one record per running
// second) and by distance, with each channel's minimum, mean and maximum
// over all records. Stored units as on the device: bpm, W, 0.5 m, 0.1 °C,
// cm/s; `noData` for a column without data.
import Foundation

public enum RideChannel: Int, CaseIterable, Sendable {
    case hr = 0, power, alt, temp, speed

    public var label: String {
        switch self {
        case .hr: return "Heart rate"
        case .power: return "Power"
        case .alt: return "Elevation"
        case .temp: return "Temperature"
        case .speed: return "Speed"
        }
    }

    /// Stored value = base unit x scale.
    public var scale: Double {
        switch self {
        case .hr, .power: return 1
        case .alt: return 2
        case .temp: return 10
        case .speed: return 100
        }
    }

    /// The plot starts at zero (ride_graphs.FROM_ZERO).
    public var fromZero: Bool { self == .power || self == .speed }

    /// Smallest span of the value axis, stored units (ride_graphs.MIN_SPAN).
    public var minSpan: Int {
        switch self {
        case .hr: return 20
        case .power: return 100
        case .alt: return 60
        case .temp: return 50
        case .speed: return 500
        }
    }

    /// The quantity for formatting a value of this channel.
    public var quantity: Quantity {
        switch self {
        case .hr: return .hr
        case .power: return .power
        case .alt: return .altitude
        case .temp: return .temperature
        case .speed: return .speed
        }
    }

    /// The channels the device offers graphs of for a summary
    /// (ride_graphs.channels; every summary read from a file has the
    /// altitude and temperature fields).
    public static func offered(_ s: RideSummary) -> [RideChannel] {
        var out: [RideChannel] = []
        if s.hrAvg != nil { out.append(.hr) }
        if s.powerAvg != nil { out.append(.power) }
        if s.altMax != nil { out.append(.alt) }
        if s.tempAvg != nil { out.append(.temp) }
        if s.speedAvg != nil { out.append(.speed) }
        return out
    }
}

public struct RideSeries: Equatable, Sendable {
    public static let noData = -32768
    /// The device's plot width.
    public static let deviceWidth = 268

    public var width: Int
    public var records: Int
    /// Seconds the time axis spans (the summary's timer time).
    public var n: Int
    /// Metres the distance axis spans (0: no distance axis).
    public var dist: Int
    /// Per channel: columns by time / by distance (nil: not recorded, or no
    /// distance axis), (min, mean, max) over all records.
    public var t: [[Int]?]
    public var d: [[Int]?]
    public var stats: [(min: Int, mean: Int, max: Int)?]
    /// The other axis at each column: distance in 10 m on the time axis,
    /// ride time in 10 s on the distance axis.
    public var tDist: [Int]
    public var dTime: [Int]?

    public func has(_ c: RideChannel) -> Bool { t[c.rawValue] != nil }

    public static func == (a: RideSeries, b: RideSeries) -> Bool {
        a.width == b.width && a.records == b.records && a.n == b.n && a.dist == b.dist && a.t == b.t
            && a.d == b.d && a.tDist == b.tDist && a.dTime == b.dTime
            && a.stats.map { $0.map { [$0.min, $0.mean, $0.max] } } == b.stats.map { $0.map { [$0.min, $0.mean, $0.max] } }
    }

    /// series.Build over the file's records; timer and dist from the summary.
    /// nil for a file without records.
    public static func build(_ file: RideFile, width w: Int = deviceWidth) -> RideSeries? {
        let records = file.samples
        if records.isEmpty || w <= 0 { return nil }
        let n = (file.summary.timer ?? 0) > 0 ? file.summary.timer! : 1
        let distCM = (file.summary.dist ?? 0) > 0 ? file.summary.dist! * 100 : 0
        let nc = RideChannel.allCases.count
        var ts = Array(repeating: Array(repeating: 0, count: w), count: nc + 1)
        var tc = ts
        var ds = distCM > 0 ? ts : []
        var dc = ds
        var mn = Array(repeating: 32767, count: nc)
        var mx = Array(repeating: -32768, count: nc)
        var sm = Array(repeating: 0, count: nc)
        var cnt = Array(repeating: 0, count: nc)
        var dist = 0
        for (i, r) in records.enumerated() {
            var tb = i * w / n
            if tb >= w { tb = w - 1 }
            if let x = r.distance { dist = x }
            var db = -1
            if distCM > 0 {
                db = dist * w / distCM
                if db >= w { db = w - 1 }
                if db < 0 { db = 0 }
            }
            let v: [Int?] = [r.hr, r.power, r.altitude.map { Summaries.floorDiv($0 * 2 + 2, 5) - 1000 },
                             r.temperature.map { $0 * 10 }, r.speed.map { Summaries.floorDiv($0, 10) }]
            for c in 0..<nc {
                guard let x = v[c] else { continue }
                ts[c][tb] += x
                tc[c][tb] += 1
                if db >= 0 {
                    ds[c][db] += x
                    dc[c][db] += 1
                }
                if x < mn[c] { mn[c] = x }
                if x > mx[c] { mx[c] = x }
                sm[c] += x
                cnt[c] += 1
            }
            ts[nc][tb] += Summaries.floorDiv(dist, 1000)
            tc[nc][tb] += 1
            if db >= 0 {
                ds[nc][db] += i / 10
                dc[nc][db] += 1
            }
        }
        let tail = records.count < w ? w / records.count + 1 : 0
        var t: [[Int]?] = Array(repeating: nil, count: nc)
        var d: [[Int]?] = Array(repeating: nil, count: nc)
        var stats: [(min: Int, mean: Int, max: Int)?] = Array(repeating: nil, count: nc)
        for c in 0..<nc where cnt[c] > 0 {
            stats[c] = (mn[c], sm[c] / cnt[c], mx[c])
            t[c] = columns(ts[c], tc[c], w, tail)
            if distCM > 0 { d[c] = columns(ds[c], dc[c], w, tail) }
        }
        return RideSeries(width: w, records: records.count, n: n, dist: distCM / 100, t: t, d: d, stats: stats,
                          tDist: columns(ts[nc], tc[nc], w, tail),
                          dTime: distCM > 0 ? columns(ds[nc], dc[nc], w, tail) : nil)
    }

    /// series._columns: column means (toward zero); a column without data
    /// after the first with data takes the one before, up to `tail` columns
    /// past the last; the start stays noData.
    static func columns(_ sums: [Int], _ counts: [Int], _ w: Int, _ tail: Int) -> [Int] {
        var out = Array(repeating: noData, count: w)
        var first = -1
        var last = -1
        for i in 0..<w where counts[i] > 0 {
            let m = sums[i] / counts[i]
            out[i] = min(max(m, -32767), 32767)
            if first < 0 { first = i }
            last = i
        }
        if first >= 0 {
            let end = last + tail < w ? last + tail : w - 1
            var prev = out[first]
            for i in first...end {
                if counts[i] > 0 { prev = out[i] } else { out[i] = prev }
            }
        }
        return out
    }

    /// The value axis of a graph (GraphScreen.vrange), stored units.
    public static func valueRange(_ c: RideChannel, _ vals: [Int]) -> (lo: Int, hi: Int) {
        var lo = 32767
        var hi = -32768
        for v in vals where v != noData {
            lo = min(lo, v)
            hi = max(hi, v)
        }
        if hi < lo { return (0, 1) }
        if c.fromZero && lo > 0 { lo = 0 }
        var span = hi - lo
        if span < c.minSpan {
            let extra = c.minSpan - span
            if c.fromZero {
                hi += extra
            } else {
                lo -= extra / 2
                hi += extra - extra / 2
            }
            span = hi - lo
        }
        let pad = span / 16 + 1
        if !(c.fromZero && lo == 0) { lo -= pad }
        hi += pad
        return (lo, hi)
    }
}
