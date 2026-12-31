// SPDX-License-Identifier: GPL-3.0-or-later
//
// Routes: the routes on the C706 (swipe to delete), the files and links from
// this phone with their state, and a + menu: a route link (a Strava route,
// loaded through strava.com's GPX export, or a link to a GPX or FIT file;
// RouteLinkSheet) or the document picker for GPX or FIT files. Files also
// arrive from other apps' share sheets (the share extension) and "Open in";
// a kept Strava link offers "Load from Strava".
import C706Protocol
import C706Sync
import SwiftUI

struct RoutesView: View {
    @EnvironmentObject var model: AppModel
    @State private var picking = false

    var body: some View {
        NavigationStack {
            List {
                if let p = model.routeProgress {
                    Section {
                        VStack(alignment: .leading, spacing: 4) {
                            if p.converting {
                                Text("The C706 is converting \(p.name)")
                                ProgressView()
                            } else {
                                Text("Sending \(p.name)")
                                ProgressView(value: Double(p.sent), total: Double(max(p.total, 1)))
                            }
                        }
                    }
                }
                if let problem = model.routeProblem {
                    Section { Text(problem).font(.footnote).foregroundStyle(.secondary) }
                }
                Section("On the C706") {
                    if model.device == nil && model.deviceRoutes.isEmpty {
                        Text("Connect the C706 to see its routes.").foregroundStyle(.secondary)
                    } else if model.deviceRoutes.isEmpty {
                        Text("No routes on the C706.").foregroundStyle(.secondary)
                    }
                    ForEach(model.deviceRoutes) { r in DeviceRouteRow(route: r) }
                        .onDelete { offsets in
                            let ids = offsets.map { model.deviceRoutes[$0].id }
                            for id in ids { model.deleteDeviceRoute(id) }
                        }
                }
                Section("From this phone") {
                    if model.routeItems.isEmpty {
                        Text("Tap + to add a Strava route link or pick a GPX or FIT file, or share a file to C706 from another app.")
                            .foregroundStyle(.secondary)
                    }
                    ForEach(model.routeItems) { item in RouteItemRow(item: item) }
                        .onDelete { offsets in
                            let ids = offsets.map { model.routeItems[$0].id }
                            for id in ids { model.removeRouteItem(id) }
                        }
                }
            }
            .navigationTitle("Routes")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Button { model.openRouteLink() } label: {
                            Label("Strava route link…", systemImage: "link")
                        }
                        Button { picking = true } label: {
                            Label("GPX or FIT file…", systemImage: "doc")
                        }
                    } label: {
                        Image(systemName: "plus")
                    }
                    .accessibilityLabel("Add a route")
                }
            }
            .fileImporter(isPresented: $picking, allowedContentTypes: RouteTypes.all,
                          allowsMultipleSelection: true) { result in
                if case .success(let urls) = result { model.importRoutes(urls) }
            }
            .sheet(item: $model.linkSheet, onDismiss: { model.linkSheetClosed() }) { request in
                RouteLinkSheet(request: request)
                    .environmentObject(model)
            }
            .refreshable {
                model.reloadRouteItems()
                model.refreshDeviceRoutes()
            }
        }
    }
}

struct DeviceRouteRow: View {
    let route: RouteRow

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text(route.name).font(.headline)
                if route.active {
                    Text("Loaded").font(.caption).foregroundStyle(.green)
                }
            }
            Text(RouteFormat.summary(route)).font(.subheadline).foregroundStyle(.secondary)
        }
    }
}

struct RouteItemRow: View {
    @EnvironmentObject var model: AppModel
    let item: RouteItem

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(item.kind == .link ? "Route link" : item.name).font(.headline)
            if item.kind == .link {
                Text(item.name).font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            Text(RouteFormat.state(item)).font(.footnote).foregroundStyle(RouteFormat.color(item))
            if item.kind == .link, let s = item.url, let url = URL(string: s) {
                HStack(spacing: 16) {
                    if RouteInbox.isStravaLink(item) {
                        Button("Load from Strava") { model.openRouteLink(item) }
                            .buttonStyle(.borderless)
                    }
                    Link("Open the link", destination: url)
                        .buttonStyle(.borderless)
                }
                .font(.footnote)
            }
        }
    }
}

enum RouteFormat {
    static func summary(_ r: RouteRow) -> String {
        var parts = [Measurement(value: Double(r.distance) / 1000, unit: UnitLength.kilometers)
            .formatted(.measurement(width: .abbreviated, usage: .road,
                                    numberFormatStyle: .number.precision(.fractionLength(1))))]
        if let a = r.ascent {
            parts.append(Measurement(value: Double(a), unit: UnitLength.meters)
                .formatted(.measurement(width: .abbreviated, usage: .asProvided)) + " up")
        }
        if r.climbs > 0 { parts.append(r.climbs == 1 ? "1 climb" : "\(r.climbs) climbs") }
        return parts.joined(separator: " · ")
    }

    static func state(_ i: RouteItem) -> String {
        switch i.state {
        case .waiting: return "Waiting for the C706"
        case .converting: return "Sent; the C706 is converting it"
        case .sent: return "On the C706"
        case .alreadyThere: return "Already on the C706"
        case .failed: return i.error ?? "Not sent"
        // Strava links show today's note (entries kept before "Load from
        // Strava" carry the older export advice).
        case .needsFile: return RouteInbox.isStravaLink(i) ? RouteInbox.stravaGuidance : (i.error ?? RouteInbox.linkNote)
        }
    }

    static func color(_ i: RouteItem) -> Color {
        switch i.state {
        case .sent, .alreadyThere: return .green
        case .failed: return .red
        default: return .secondary
        }
    }
}
