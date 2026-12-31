// SPDX-License-Identifier: GPL-3.0-or-later
//
// Destinations (decisions 261230-160000-150 and -151): what the C706 is
// doing with the place it has (its `nav` state, with Cancel), the places
// from this phone that still need something (a position, the rider's
// "Send", the C706 to connect), a field for a link or coordinates, and the
// recent destinations of the C706 and this phone with "Send again". Places
// arrive from other apps' share sheets (the share extension) and from the
// field here. The C706 finds the route and shows the preview with Go /
// Cancel; this app only names the place.
import C706Protocol
import C706Sync
import SwiftUI
import UIKit

struct DestinationsView: View {
    @EnvironmentObject var model: AppModel
    @State private var entry = ""

    var body: some View {
        NavigationStack {
            List {
                Section("On the C706") {
                    NavStateRows()
                }
                if !model.openDestinations.isEmpty {
                    Section("From this phone") {
                        ForEach(model.openDestinations) { item in DestinationItemRow(item: item) }
                    }
                }
                Section {
                    TextField("Map link or coordinates", text: $entry, axis: .vertical)
                        .lineLimit(1...4)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    HStack {
                        Button("Paste") {
                            if let s = UIPasteboard.general.string { entry = s }
                        }
                        Spacer()
                        Button("Add") { add() }
                            .disabled(entry.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                    .buttonStyle(.borderless)
                } header: {
                    Text("Add a place")
                } footer: {
                    Text("Paste a Google Maps or Apple Maps link, or coordinates such as 51.5055, -0.0754, or share a place to C706 from a maps app. A short link is opened to read the place's position; a place without a position is looked up by name with Apple's geocoder. Places stay on this phone and the C706.")
                }
                Section("Recent") {
                    if model.recentDestinations.isEmpty {
                        Text("Places sent to the C706 and its own recent destinations show here.")
                            .foregroundStyle(.secondary)
                    }
                    ForEach(model.recentDestinations) { row in RecentDestinationRow(row: row) }
                }
            }
            .navigationTitle("Destinations")
            .refreshable { model.refreshDestinations() }
            // While this tab shows: a search's progress and the distance to go.
            .task(id: model.navPollSeconds) {
                guard let every = model.navPollSeconds else { return }
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: UInt64(every) * 1_000_000_000)
                    if Task.isCancelled { break }
                    await model.pollNav()
                }
            }
        }
    }

    private func add() {
        if model.addPlace(entry) { entry = "" }
    }
}

/// The C706's navigation state in the app's words, and Cancel.
struct NavStateRows: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        if !model.navConnected {
            Text("Connect the C706 to send places to it and to see what it is navigating to.")
                .foregroundStyle(.secondary)
        } else if model.navUnsupported {
            Text("This C706's firmware does not support destinations. Update the firmware.")
                .foregroundStyle(.secondary)
        } else if let status = model.navStatus {
            NavStatusRow(status: status, arrived: model.navArrived)
            if NavText.summary(status).canCancel {
                Button("Cancel on the C706", role: .destructive) { model.cancelNav() }
            }
        } else {
            Text("Reading the C706's navigation state").foregroundStyle(.secondary)
        }
        if let problem = model.navProblem {
            Text(problem).font(.footnote).foregroundStyle(.secondary)
        }
    }
}

struct NavStatusRow: View {
    let status: NavStatus
    let arrived: String?

    var body: some View {
        let summary = NavText.summary(status)
        VStack(alignment: .leading, spacing: 4) {
            if status.kind == .idle, let arrived {
                Text(arrived.isEmpty ? "Arrived" : "Arrived at \(arrived)").font(.headline)
            } else {
                Text(summary.title).font(.headline)
            }
            if let detail = summary.detail {
                Text(detail).font(.subheadline).foregroundStyle(.secondary)
            }
            if status.kind == .searching, let p = status.percent {
                ProgressView(value: Double(min(max(p, 0), 100)), total: 100)
            }
        }
    }
}

/// A place that still needs something: its position, the rider's "Send",
/// or the C706.
struct DestinationItemRow: View {
    @EnvironmentObject var model: AppModel
    let item: DestinationItem

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(item.title).font(.headline)
            if let c = item.coordinate {
                Text(c.text).font(.caption).foregroundStyle(.secondary)
            }
            HStack(spacing: 6) {
                if item.state == .shared { ProgressView().controlSize(.small) }
                Text(NavText.itemState(item, connected: model.navConnected))
                    .font(.footnote)
                    .foregroundStyle(item.state == .unresolved ? Color.red : Color.secondary)
            }
            HStack(spacing: 20) {
                if item.state == .confirm {
                    Button("Send to the C706") { model.sendDestination(item.id) }
                }
                if item.state == .unresolved {
                    Button("Try again") { model.retryDestination(item.id) }
                }
                if item.state == .queued {
                    Button("Cancel") { model.cancelDestination(item.id) }
                }
                Button("Remove", role: .destructive) { model.removeDestination(item.id) }
            }
            .buttonStyle(.borderless)
            .font(.footnote)
        }
    }
}

struct RecentDestinationRow: View {
    @EnvironmentObject var model: AppModel
    let row: RecentDestination

    var body: some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text(row.name).font(.headline)
                Text(detail).font(.footnote).foregroundStyle(.secondary)
            }
            Spacer()
            Button("Send again") { model.sendAgain(row) }
                .buttonStyle(.borderless)
                .font(.footnote)
        }
        .swipeActions {
            // the C706's own list has no delete; the phone's entries do
            if let id = row.itemID, !row.onDevice {
                Button("Remove", role: .destructive) { model.removeDestination(id) }
            }
        }
    }

    private var detail: String {
        var parts = [row.onDevice ? "Navigated to on the C706" : "From this phone"]
        if let when = row.when { parts.append(when.formatted(date: .abbreviated, time: .shortened)) }
        return parts.joined(separator: " · ")
    }
}
