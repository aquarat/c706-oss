// SPDX-License-Identifier: GPL-3.0-or-later
//
// The main screen: connection state, sync progress, and the rides on the
// phone. Each ride's file can be saved or shared (Save to Files, AirDrop);
// "Select" shares several. The Strava state shows only when this build has
// Strava credentials (the Strava client is deferred, 261228-181031-09).
import C706Rides
import C706Sync
import Strava
import SwiftUI

struct RidesView: View {
    @EnvironmentObject var model: AppModel
    @EnvironmentObject var library: RideLibrary
    @State private var showSettings = false
    @State private var selecting = false
    @State private var selection = Set<String>()
    @AppStorage(AppModel.keepInFilesKey) private var keepInFiles = true

    var body: some View {
        NavigationStack {
            List(selection: $selection) {
                Section {
                    LinkStatusRow()
                    if let p = model.progress {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("Downloading ride \(p.index) of \(p.count)")
                            ProgressView(value: Double(p.received), total: Double(max(p.total, 1)))
                        }
                    }
                    if let problem = model.lastSyncProblem {
                        Text(problem).font(.footnote).foregroundStyle(.secondary)
                    }
                    if let note = model.changedNote {
                        Text(note).font(.footnote).foregroundStyle(.secondary)
                    }
                    if model.stravaConfigured && !model.stravaConnected {
                        Button("Connect Strava") { showSettings = true }
                    }
                }
                if model.rides.isEmpty {
                    EmptyRidesSection(paired: model.everConnected)
                } else {
                    Section {
                        NavigationLink {
                            TotalsView()
                        } label: {
                            TotalsRow(week: library.totals(model.rides).first?.total, units: library.units)
                        }
                    }
                }
                Section {
                    ForEach(model.rides) { ride in
                        NavigationLink(value: ride.id) {
                            RideListRow(ride: ride, summary: library.summaries[ride.id], units: library.units,
                                        showStrava: model.stravaConfigured)
                        }
                        .contextMenu { RideActions(ride: ride) }
                    }
                } header: {
                    if !model.rides.isEmpty { Text("Rides") }
                } footer: {
                    if !model.rides.isEmpty && keepInFiles {
                        Text("The ride files are also in the Files app: On My iPhone › C706 › Rides.")
                    }
                }
            }
            .environment(\.editMode, .constant(selecting ? .active : .inactive))
            .navigationTitle("C706")
            .navigationDestination(for: String.self) { id in
                if let r = model.rides.first(where: { $0.id == id }) { RideDetailView(ride: r) }
            }
            .toolbar {
                if selecting {
                    ToolbarItem(placement: .topBarLeading) {
                        Button("Done") {
                            selecting = false
                            selection.removeAll()
                        }
                    }
                    ToolbarItemGroup(placement: .topBarTrailing) {
                        Button(selection.count == model.rides.count ? "Select None" : "Select All") {
                            if selection.count == model.rides.count {
                                selection.removeAll()
                            } else {
                                selection = Set(model.rides.map(\.id))
                            }
                        }
                        Button {
                            model.share(model.rides.filter { selection.contains($0.id) })
                        } label: {
                            Image(systemName: "square.and.arrow.up")
                        }
                        .disabled(selection.isEmpty)
                        .accessibilityLabel("Save or share the selected rides")
                    }
                } else {
                    ToolbarItem(placement: .topBarLeading) {
                        Menu {
                            Button { selecting = true } label: {
                                Label("Select Rides", systemImage: "checkmark.circle")
                            }
                            Button { model.share(model.rides) } label: {
                                Label("Save or Share All Rides", systemImage: "square.and.arrow.up.on.square")
                            }
                        } label: {
                            Image(systemName: "ellipsis.circle")
                        }
                        .disabled(model.rides.isEmpty)
                        .accessibilityLabel("Ride files")
                    }
                    ToolbarItem(placement: .topBarTrailing) {
                        Button { showSettings = true } label: { Image(systemName: "gearshape") }
                            .accessibilityLabel("Settings")
                    }
                }
            }
            .sheet(isPresented: $showSettings) {
                SettingsView().environmentObject(model).environmentObject(library)
            }
            // a sync now when the C706 is connected, else a new search for it
            .refreshable { await model.refresh() }
        }
    }
}

struct LinkStatusRow: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        HStack {
            Image(systemName: icon).foregroundStyle(color)
            VStack(alignment: .leading) {
                Text(title)
                if let detail { Text(detail).font(.footnote).foregroundStyle(.secondary) }
            }
        }
    }

    private var title: String {
        switch model.link {
        case .idle: return "Not connected"
        case .bluetoothOff: return "Bluetooth is off"
        case .bluetoothUnauthorized: return "Bluetooth access is not allowed"
        case .searching: return "Looking for the C706"
        case .connecting: return "Waiting for the C706"
        case .connected(let via): return "C706 connected (\(via))"
        }
    }

    private var detail: String? {
        if case .connecting(let d) = model.link, let d { return d }
        if case .bluetoothUnauthorized = model.link { return "Allow Bluetooth for C706 in iOS Settings." }
        if let d = model.device {
            var parts = ["Firmware \(d.fw)"]
            if let b = d.battery { parts.append("battery \(b) %") }
            return parts.joined(separator: ", ")
        }
        if let t = model.lastSync { return "Last sync \(t.formatted(date: .abbreviated, time: .shortened))" }
        return nil
    }

    private var icon: String {
        if case .connected = model.link { return "checkmark.circle.fill" }
        return "antenna.radiowaves.left.and.right"
    }

    private var color: Color {
        if case .connected = model.link { return .green }
        return .secondary
    }
}

struct RideListRow: View {
    let ride: RideRecord
    var summary: RideSummary?
    var units: RideUnits = .metric
    var showStrava = true

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(alignment: .firstTextBaseline) {
                Text(RideFormat.title(ride)).font(.headline)
                Spacer(minLength: 8)
                if let t = summary?.type ?? ride.type.flatMap(RideType.init(rawValue:)) {
                    Label(t.short, systemImage: t.symbol)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .labelStyle(.titleAndIcon)
                }
            }
            Text(summary.map { RideFormat.figures($0, units) } ?? RideFormat.summary(ride))
                .font(.subheadline)
                .foregroundStyle(.secondary)
            if let note = RideFormat.fileNote(ride) {
                Text(note).font(.footnote).foregroundStyle(ride.hasGaps ? Color.orange : Color.secondary)
            }
            if showStrava || ride.strava.activityID != nil {
                Text(RideFormat.stravaLine(ride)).font(.footnote).foregroundStyle(RideFormat.stravaColor(ride))
            }
        }
        .accessibilityElement(children: .combine)
    }
}

/// "This week: 3 rides · 85.20 km", opening the totals.
struct TotalsRow: View {
    let week: Total?
    let units: RideUnits

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Label("Totals", systemImage: "sum")
            if let w = week {
                Text("This week: " + TotalsView.line(w, units))
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
        .accessibilityElement(children: .combine)
    }
}

/// The Rides tab before any ride is on the phone: how the C706 pairs and
/// what happens after.
struct EmptyRidesSection: View {
    let paired: Bool

    var body: some View {
        Section {
            if paired {
                Text("No rides on this phone yet. A ride downloads here when it is saved on the C706 and the C706 is connected.")
            } else {
                VStack(alignment: .leading, spacing: 8) {
                    Label("Pair the C706", systemImage: "antenna.radiowaves.left.and.right")
                        .font(.headline)
                    Text("1. Turn the C706 on and keep it near this phone, with Bluetooth on.")
                    Text("2. When the C706 is found, iOS asks for a code: enter the six digits the C706 shows.")
                    Text("3. After that the C706 connects by itself whenever it is near, also when the app is closed, and finished rides download here.")
                    Text("Pull down to search again.")
                        .foregroundStyle(.secondary)
                }
                .font(.subheadline)
            }
        }
    }
}

/// "Save or share FIT file" (the share sheet: Save to Files, AirDrop, other
/// apps), and with Strava set up "Open in Strava" and "Upload again".
struct RideActions: View {
    @EnvironmentObject var model: AppModel
    let ride: RideRecord

    var body: some View {
        Button { model.share([ride]) } label: { Label("Save or Share FIT File", systemImage: "square.and.arrow.up") }
        if let a = ride.strava.activityID {
            Link(destination: StravaClient.activityURL(a)) { Label("Open in Strava", systemImage: "arrow.up.right.square") }
        }
        if model.stravaConfigured {
            Button { model.uploadAgain(ride) } label: { Label("Upload again", systemImage: "arrow.clockwise") }
        }
    }
}

enum RideFormat {
    static func startDate(_ r: RideRecord) -> Date? {
        if let s = r.start { return Date(timeIntervalSince1970: TimeInterval(s)) }
        // The id is the local start time, YYYYMMDD-HHMMSS.
        let f = DateFormatter()
        f.dateFormat = "yyyyMMdd-HHmmss"
        return f.date(from: String(r.ride.prefix(15)))
    }

    static func title(_ r: RideRecord) -> String {
        guard let d = startDate(r) else { return r.ride }
        return d.formatted(date: .abbreviated, time: .shortened)
    }

    /// Distance, moving time and ascent from the ride's summary, as the
    /// C706's ride list has them.
    static func figures(_ s: RideSummary, _ u: RideUnits) -> String {
        var parts = [SummaryFormat.text(.distance, s.dist, u), SummaryFormat.format(.duration, s.moving, u).0]
        if let a = s.ascent { parts.append(SummaryFormat.text(.altitude, a, u)) }
        if let p = s.powerAvg {
            parts.append(SummaryFormat.text(.power, p, u))
        } else if let h = s.hrAvg {
            parts.append(SummaryFormat.text(.hr, h, u))
        }
        return parts.joined(separator: " \u{00b7} ")
    }

    static func summary(_ r: RideRecord) -> String {
        var parts: [String] = []
        if let m = r.distance {
            parts.append(Measurement(value: Double(m) / 1000, unit: UnitLength.kilometers)
                .formatted(.measurement(width: .abbreviated, usage: .road, numberFormatStyle: .number.precision(.fractionLength(1)))))
        }
        if let s = r.duration {
            parts.append(Duration.seconds(s).formatted(.time(pattern: .hourMinuteSecond)))
        }
        parts.append(ByteCountFormatter.string(fromByteCount: Int64(r.size), countStyle: .file))
        return parts.joined(separator: " · ")
    }

    /// "Saved with gaps" (the file holds less than the ride recorded;
    /// decision 261230-121500-120) and "Merged from 2 rides" (merged on the
    /// C706; 261230-135000-142), or nil for any other ride.
    static func fileNote(_ r: RideRecord) -> String? {
        var parts: [String] = []
        if r.hasGaps { parts.append("Saved with gaps") }
        if let n = r.parts?.count, n > 0 { parts.append(n == 1 ? "Merged ride" : "Merged from \(n) rides") }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    static func stravaLine(_ r: RideRecord) -> String {
        let s = r.strava
        switch s.status {
        case .uploaded: return "On Strava"
        case .duplicate: return s.activityID != nil ? "Already on Strava" : "Already on Strava (duplicate)"
        case .processing: return "Uploaded, Strava is processing it"
        case .failed: return s.lastError ?? "Upload failed"
        case .waiting:
            if let e = s.lastError { return e }
            return "Waiting to upload to Strava"
        }
    }

    static func stravaColor(_ r: RideRecord) -> Color {
        switch r.strava.status {
        case .uploaded, .duplicate: return .green
        case .failed: return .red
        default: return .secondary
        }
    }
}
