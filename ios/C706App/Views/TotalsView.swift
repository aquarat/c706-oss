// SPDX-License-Identifier: GPL-3.0-or-later
//
// Totals of the rides on this phone, as the C706's Menu > Rides > Totals
// counts them: this week (from Monday), this month, this year and all rides;
// rides, distance, moving time and ascent; then per ride type. A ride counts
// on the day it started, in its own time zone (C706Rides.RideTotals).
import C706Rides
import SwiftUI

struct TotalsView: View {
    @EnvironmentObject var model: AppModel
    @EnvironmentObject var library: RideLibrary

    var body: some View {
        let u = library.units
        List {
            ForEach(library.totals(model.rides), id: \.period) { p in
                Section {
                    TileGrid(tiles: TotalsView.tiles(p.total, u))
                    if p.total.rides > 0 {
                        ForEach(Array(p.byType.enumerated()), id: \.offset) { _, row in
                            HStack {
                                Label(row.type?.label ?? "Type not set", systemImage: row.type?.symbol ?? "questionmark.circle")
                                Spacer()
                                Text(TotalsView.line(row.total, u))
                                    .font(.subheadline.monospacedDigit())
                                    .foregroundStyle(.secondary)
                                    .multilineTextAlignment(.trailing)
                            }
                            .accessibilityElement(children: .combine)
                        }
                    }
                } header: {
                    Text(p.period.title)
                }
            }
            Section {
            } footer: {
                Text("Weeks start on Monday. A ride counts on the day it started, in the time zone it was recorded in. Rides merged on the C706 count once.")
            }
        }
        .navigationTitle("Totals")
        .navigationBarTitleDisplayMode(.inline)
    }

    static func tiles(_ t: Total, _ u: RideUnits) -> [Tile] {
        let d = SummaryFormat.format(.distance, t.dist, u)
        let m = SummaryFormat.format(.duration, t.moving, u)
        let a = SummaryFormat.format(.altitude, t.ascent, u)
        return [Tile("Rides", "\(t.rides)", ""), Tile("Distance", d.0, d.1), Tile("Moving time", m.0, m.1),
                Tile("Ascent", a.0, a.1)]
    }

    /// "3 rides · 85.20 km · 3:10:00"
    static func line(_ t: Total, _ u: RideUnits) -> String {
        [t.rides == 1 ? "1 ride" : "\(t.rides) rides", SummaryFormat.text(.distance, t.dist, u),
         SummaryFormat.format(.duration, t.moving, u).0].joined(separator: SummaryFormat.sep)
    }
}
