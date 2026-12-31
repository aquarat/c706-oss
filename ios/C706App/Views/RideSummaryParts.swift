// SPDX-License-Identifier: GPL-3.0-or-later
//
// Pieces of a ride's summary screen: the figures as two-column tiles (one
// column at the accessibility text sizes), the route map, the time in zones
// and the colours of the zones. System colours and text styles only, so dark
// mode and Dynamic Type follow the phone.
import C706Rides
import MapKit
import SwiftUI

/// Figures in tiles, two per row as on the C706.
struct TileGrid: View {
    let tiles: [Tile]
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let cols = Array(repeating: GridItem(.flexible(), alignment: .topLeading), count: typeSize.isAccessibilitySize ? 1 : 2)
        LazyVGrid(columns: cols, alignment: .leading, spacing: 14) {
            ForEach(tiles) { t in TileView(tile: t) }
        }
        .padding(.vertical, 4)
    }
}

struct TileView: View {
    let tile: Tile

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(tile.label.uppercased())
                .font(.caption)
                .foregroundStyle(.secondary)
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                Text(tile.text)
                    .font(.title2.weight(.semibold))
                    .monospacedDigit()
                if !tile.suffix.isEmpty {
                    Text(tile.suffix)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(tile.spoken)
    }
}

/// The ride's track on Apple Maps. MapKit loads the map tiles of the shown
/// area from Apple; nothing else is sent (no search, no geocoding, the
/// phone's own position is not shown or asked for).
struct RideMapView: View {
    let track: [(lat: Double, lon: Double)]

    var body: some View {
        let coords = track.map { CLLocationCoordinate2D(latitude: $0.lat, longitude: $0.lon) }
        Map(initialPosition: .rect(RideMapView.rect(coords)), interactionModes: [.pan, .zoom]) {
            MapPolyline(coordinates: coords)
                .stroke(.blue, style: StrokeStyle(lineWidth: 4, lineCap: .round, lineJoin: .round))
            if let first = coords.first {
                Annotation("Start", coordinate: first) {
                    Circle().fill(.green).frame(width: 12, height: 12).overlay(Circle().stroke(.white, lineWidth: 2))
                }
            }
            if let last = coords.last {
                Annotation("Finish", coordinate: last) {
                    Circle().fill(.red).frame(width: 12, height: 12).overlay(Circle().stroke(.white, lineWidth: 2))
                }
            }
        }
        .mapStyle(.standard(pointsOfInterest: .excludingAll))
        .mapControls { MapScaleView() }
        .accessibilityLabel("Map of the ride's route")
    }

    static func rect(_ c: [CLLocationCoordinate2D]) -> MKMapRect {
        var r = MKMapRect.null
        for p in c {
            let pt = MKMapPoint(p)
            r = r.union(MKMapRect(x: pt.x, y: pt.y, width: 0, height: 0))
        }
        let pad = max(r.size.width, r.size.height) * 0.12 + 500
        return r.insetBy(dx: -pad, dy: -pad)
    }
}

enum ZoneColors {
    static func color(_ k: ZoneKind, _ z: Int) -> Color {
        let hr: [Color] = [.gray.opacity(0.6), .gray, .blue, .green, .orange, .red]
        let pw: [Color] = [.gray.opacity(0.6), .gray, .blue, .green, .yellow, .orange, .red, .purple]
        let a = k == .hr ? hr : pw
        return a[min(max(z, 0), a.count - 1)]
    }
}

/// Time in each zone, as the C706 counted it during the ride (the file's
/// session), with a bar per zone.
struct ZoneTimeView: View {
    let kind: ZoneKind
    let seconds: [Int]

    var body: some View {
        let total = max(seconds.reduce(0, +), 1)
        VStack(alignment: .leading, spacing: 6) {
            ForEach(Array(seconds.enumerated()), id: \.offset) { z, s in
                if s > 0 || z > 0 {
                    HStack(spacing: 8) {
                        Text("Z\(z)")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(.secondary)
                            .frame(minWidth: 26, alignment: .leading)
                        Text(z < kind.names.count ? kind.names[z] : "")
                            .font(.subheadline)
                            .frame(minWidth: 90, alignment: .leading)
                        GeometryReader { g in
                            RoundedRectangle(cornerRadius: 3)
                                .fill(ZoneColors.color(kind, z))
                                .frame(width: max(2, g.size.width * CGFloat(s) / CGFloat(total)))
                        }
                        .frame(height: 10)
                        Text(SummaryFormat.format(.duration, s, .metric).0)
                            .font(.subheadline.monospacedDigit())
                            .frame(minWidth: 56, alignment: .trailing)
                    }
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel("Zone \(z), \(z < kind.names.count ? kind.names[z] : ""), \(SummaryFormat.longDuration(s)), \(s * 100 / total) percent")
                }
            }
        }
        .padding(.vertical, 4)
    }
}
