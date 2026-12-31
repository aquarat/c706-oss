// SPDX-License-Identifier: GPL-3.0-or-later
//
// A ride's graphs (decision 261229-172517-85 on the C706): heart rate,
// power, elevation, temperature and speed over ride time or distance, from
// the same columns the C706 draws (C706Rides.RideSeries), with the minimum,
// average and maximum above. Heart rate and power show the rider's zones
// behind the line when the app has the C706's profile. Touching the graph
// puts a reading line there (time, value, distance).
import C706Rides
import Charts
import SwiftUI

/// One point of a graph in display units.
struct GraphPoint: Identifiable {
    let id: Int
    let x: Double             // s, or m on the distance axis
    let y: Double
}

enum GraphAxis: String, CaseIterable, Identifiable {
    case time = "Time"
    case distance = "Distance"
    var id: String { rawValue }
}

struct GraphData {
    let channel: RideChannel
    let series: RideSeries
    let units: RideUnits

    /// A stored value in the units shown.
    func display(_ v: Int) -> Double {
        let base = Double(v) / channel.scale
        switch channel {
        case .speed: return base * (units.distance == .imperial ? 2.2369363 : 3.6)
        case .alt: return units.altitude == .imperial ? base * 3.2808399 : base
        case .temp: return units.temperature == .imperial ? base * 1.8 + 32 : base
        case .hr, .power: return base
        }
    }

    var unit: String {
        switch channel {
        case .speed: return units.distance == .imperial ? "mph" : "km/h"
        default: return SummaryFormat.unit(channel.quantity, units)
        }
    }

    /// A value as the C706 writes it, with its unit.
    func text(_ v: Int) -> String {
        let base = Double(v) / channel.scale
        return SummaryFormat.text(channel.quantity, base, units)
    }

    func columns(_ axis: GraphAxis) -> [Int]? {
        axis == .distance ? series.d[channel.rawValue] : series.t[channel.rawValue]
    }

    func points(_ axis: GraphAxis) -> [GraphPoint] {
        guard let cols = columns(axis) else { return [] }
        let w = Double(series.width)
        let span = axis == .distance ? Double(series.dist) : Double(series.n)
        return cols.enumerated().compactMap { i, v in
            v == RideSeries.noData ? nil : GraphPoint(id: i, x: (Double(i) + 0.5) * span / w, y: display(v))
        }
    }

    /// The value axis as the C706 picks it, in display units.
    func domain(_ axis: GraphAxis) -> ClosedRange<Double> {
        let r = RideSeries.valueRange(channel, columns(axis) ?? [])
        let a = display(r.lo), b = display(r.hi)
        return min(a, b)...max(max(a, b), min(a, b) + 0.001)
    }

    var stats: (min: Int, mean: Int, max: Int)? { series.stats[channel.rawValue] }

    /// "1:05" (h:mm) or "5:40" (m:ss) of ride seconds, as the graph's axis.
    static func clock(_ s: Double) -> String {
        let t = Int(s)
        return t < 3600 ? String(format: "%d:%02d", t / 60, t % 60) : String(format: "%d:%02d", t / 3600, (t / 60) % 60)
    }

    func xText(_ x: Double, _ axis: GraphAxis) -> String {
        axis == .time ? GraphData.clock(x) : SummaryFormat.text(.distance, x, units)
    }

    /// The other axis at a column: the distance at a time, the time at a distance.
    func otherText(_ i: Int, _ axis: GraphAxis) -> String? {
        if axis == .time {
            let v = series.tDist[min(max(i, 0), series.width - 1)]
            return v == RideSeries.noData ? nil : SummaryFormat.text(.distance, Double(v) * 10, units)
        }
        guard let d = series.dTime else { return nil }
        let v = d[min(max(i, 0), series.width - 1)]
        return v == RideSeries.noData ? nil : GraphData.clock(Double(v) * 10)
    }

    var zoneKind: ZoneKind? {
        switch channel {
        case .hr: return .hr
        case .power: return .power
        default: return nil
        }
    }

    var summaryForVoiceOver: String {
        guard let s = stats else { return "\(channel.label): no data" }
        return "\(channel.label): minimum \(text(s.min)), average \(text(s.mean)), maximum \(text(s.max))"
    }
}

struct GraphChart: View {
    let data: GraphData
    let axis: GraphAxis
    let zones: RideZones?
    var compact = false
    @Binding var selection: Double?

    var body: some View {
        let pts = data.points(axis)
        let dom = data.domain(axis)
        let xMax = max(pts.last?.x ?? 1, 1)
        Chart {
            if let k = data.zoneKind, let zones, !compact {
                ForEach(Array(zones.bands(k).enumerated()), id: \.offset) { _, b in
                    let lo = max(Double(b.lo), dom.lowerBound)
                    let hi = min(Double(b.hi ?? Int(dom.upperBound) + 1), dom.upperBound)
                    if hi > lo {
                        RectangleMark(xStart: .value("Start", 0.0), xEnd: .value("End", xMax),
                                      yStart: .value("Low", lo), yEnd: .value("High", hi))
                            .foregroundStyle(ZoneColors.color(k, b.zone).opacity(0.14))
                    }
                }
            }
            ForEach(pts) { p in
                AreaMark(x: .value(axis.rawValue, p.x), yStart: .value("Base", dom.lowerBound),
                         yEnd: .value(data.channel.label, p.y))
                    .foregroundStyle(Color.accentColor.opacity(0.18))
                LineMark(x: .value(axis.rawValue, p.x), y: .value(data.channel.label, p.y))
                    .foregroundStyle(Color.accentColor)
                    .lineStyle(StrokeStyle(lineWidth: compact ? 1.5 : 2))
            }
            if let x = selection, !compact {
                RuleMark(x: .value("Reading", x))
                    .foregroundStyle(.secondary)
            }
        }
        .chartYScale(domain: dom)
        .chartXScale(domain: 0...xMax)
        .chartXAxis {
            AxisMarks(values: .automatic(desiredCount: 4)) { v in
                AxisGridLine()
                AxisValueLabel {
                    if let x = v.as(Double.self) { Text(data.xText(x, axis)) }
                }
            }
        }
        .chartYAxis {
            AxisMarks(position: .leading, values: .automatic(desiredCount: 4))
        }
        .chartXAxis(compact ? .hidden : .visible)
        .chartYAxis(compact ? .hidden : .visible)
        .chartXSelection(value: $selection)
        .accessibilityLabel(data.summaryForVoiceOver)
    }
}

/// The small graph in a ride's summary: the channel's name, its range and
/// a line without axes.
struct GraphRow: View {
    let data: GraphData

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline) {
                Text(data.channel.label).font(.headline)
                Spacer()
                if let s = data.stats {
                    Text("\(data.text(s.min)) – \(data.text(s.max))")
                        .font(.subheadline.monospacedDigit())
                        .foregroundStyle(.secondary)
                }
            }
            GraphChart(data: data, axis: .time, zones: nil, compact: true, selection: .constant(nil))
                .frame(height: 56)
                .allowsHitTesting(false)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(data.summaryForVoiceOver)
        .accessibilityHint("Opens the graph")
    }
}

/// One graph on its own screen.
struct RideGraphView: View {
    let data: GraphData
    let zones: RideZones?
    let zonesNote: String?
    @State private var axis: GraphAxis = .time
    @State private var selection: Double?

    var body: some View {
        List {
            Section {
                if let s = data.stats {
                    HStack {
                        stat("Min", s.min)
                        stat("Avg", s.mean)
                        stat("Max", s.max)
                    }
                }
                if data.series.d[data.channel.rawValue] != nil {
                    Picker("Axis", selection: $axis) {
                        ForEach(GraphAxis.allCases) { Text($0.rawValue).tag($0) }
                    }
                    .pickerStyle(.segmented)
                }
                reading
                GraphChart(data: data, axis: axis, zones: zones, selection: $selection)
                    .frame(minHeight: 260)
                    .padding(.vertical, 4)
            } footer: {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Touch the graph to read a value.")
                    if let zonesNote, data.zoneKind != nil { Text(zonesNote) }
                }
            }
            if let k = data.zoneKind, let zones, zones.bounds(k) != nil {
                Section("Zones") {
                    ForEach(Array(zones.bands(k).enumerated()), id: \.offset) { _, band in
                        HStack {
                            RoundedRectangle(cornerRadius: 2).fill(ZoneColors.color(k, band.zone)).frame(width: 12, height: 12)
                            Text("Z\(band.zone) \(k.names[band.zone])")
                            Spacer()
                            Text(rangeText(band, unit: data.unit))
                                .monospacedDigit()
                                .foregroundStyle(.secondary)
                        }
                        .accessibilityElement(children: .combine)
                    }
                }
            }
        }
        .navigationTitle(data.channel.label)
        .navigationBarTitleDisplayMode(.inline)
    }

    private func rangeText(_ b: (zone: Int, lo: Int, hi: Int?), unit: String) -> String {
        if let hi = b.hi { return "\(b.lo)–\(hi - 1) \(unit)" }
        return "\(b.lo)+ \(unit)"
    }

    private func stat(_ label: String, _ v: Int) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label.uppercased()).font(.caption).foregroundStyle(.secondary)
            Text(data.text(v)).font(.title3.weight(.semibold)).monospacedDigit()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(label), \(data.text(v))")
    }

    @ViewBuilder private var reading: some View {
        if let x = selection, let cols = data.columns(axis) {
            let span = axis == .distance ? Double(data.series.dist) : Double(data.series.n)
            let i = min(max(Int(x / max(span, 1) * Double(data.series.width)), 0), data.series.width - 1)
            let v = cols[i]
            HStack {
                Text(data.xText(x, axis)).monospacedDigit()
                Spacer()
                Text(v == RideSeries.noData ? "--" : data.text(v)).font(.headline).monospacedDigit()
                Spacer()
                if let o = data.otherText(i, axis) { Text(o).monospacedDigit().foregroundStyle(.secondary) }
            }
            .accessibilityElement(children: .combine)
        }
    }
}
