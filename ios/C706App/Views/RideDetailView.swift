// SPDX-License-Identifier: GPL-3.0-or-later
//
// A ride's screen: the summary the C706 shows for it (Menu > Rides > the
// ride), worked out on the phone from the ride's FIT file (C706Rides): the
// heading, the route on a map, the figures in the C706's order, the graphs,
// the time in zones; then the file, merged parts, sharing and Strava.
import C706Rides
import C706Sync
import Strava
import SwiftUI

struct RideDetailView: View {
    @EnvironmentObject var model: AppModel
    @EnvironmentObject var library: RideLibrary
    let ride: RideRecord
    @AppStorage(AppModel.keepInFilesKey) private var keepInFiles = true
    @AppStorage(RideLibrary.mapsKey) private var showMaps = true
    @State private var file: RideFile? = nil
    @State private var series: RideSeries? = nil
    @State private var loaded = false

    var body: some View {
        let u = library.units
        List {
            if let f = file {
                summarySections(f, u)
            } else if !loaded {
                Section { ProgressView("Reading the ride file") }
            } else {
                Section {
                    Text("The ride's file could not be read on this phone.")
                        .foregroundStyle(.secondary)
                }
            }
            Section {
                LabeledContent("Ride type", value: RideType.label(of: file?.summary.type?.rawValue ?? ride.type))
            } footer: {
                Text("The ride type is set on the C706: Menu › Rides › the ride › Ride type. After a change there, the C706 sends the ride again and this phone replaces its copy.")
            }
            Section("File") {
                if let st = file?.summary.start {
                    LabeledContent("Start (UTC)", value: RideDetailView.utc(st))
                }
                LabeledContent("File", value: RideExport.fileName(ride))
                LabeledContent("File size", value: ByteCountFormatter.string(fromByteCount: Int64(ride.size), countStyle: .file))
                LabeledContent("Device", value: ride.device)
                LabeledContent("Downloaded", value: ride.downloaded.formatted(date: .abbreviated, time: .shortened))
                LabeledContent("Removed from the device's sync list", value: ride.ackedOnDevice ? "Yes" : "Not yet")
                if file?.summary.partial == true {
                    Text("Totals from the records: the file has no session message.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
            if ride.hasGaps {
                Section("Saved with gaps") {
                    Text("The C706 could not store part of this ride. The totals above are the whole ride's; the file's track and samples have gaps.")
                        .font(.footnote)
                }
            }
            if let names = ride.parts, !names.isEmpty {
                Section {
                    ForEach(model.mergedParts(of: ride)) { part in
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(RideFormat.title(part))
                                Text(RideFormat.summary(part)).font(.footnote).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button { model.share([part]) } label: { Image(systemName: "square.and.arrow.up") }
                                .buttonStyle(.borderless)
                                .accessibilityLabel("Save or share this part's FIT file")
                        }
                    }
                } header: {
                    Text("Merged ride")
                } footer: {
                    Text(mergedFooter(names.count))
                }
            }
            Section {
                Button { model.share([ride]) } label: {
                    Label("Save or Share FIT File", systemImage: "square.and.arrow.up")
                }
            } footer: {
                Text(fileFooter)
            }
            if model.stravaConfigured || ride.strava.activityID != nil {
                Section("Strava") {
                    Text(RideFormat.stravaLine(ride)).foregroundStyle(RideFormat.stravaColor(ride))
                    if ride.strava.attempts > 0 {
                        LabeledContent("Attempts", value: "\(ride.strava.attempts)")
                    }
                    if let next = ride.strava.nextAttempt, ride.strava.isPending {
                        LabeledContent("Next attempt", value: next.formatted(date: .omitted, time: .shortened))
                    }
                    if let a = ride.strava.activityID {
                        Link("Open in Strava", destination: StravaClient.activityURL(a))
                    }
                    if model.stravaConfigured {
                        Button("Upload again") { model.uploadAgain(ride) }
                    }
                }
            }
        }
        .navigationTitle(RideFormat.title(ride))
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button { model.share([ride]) } label: { Image(systemName: "square.and.arrow.up") }
                    .accessibilityLabel("Share the FIT file")
            }
        }
        // read again when the C706 changed the ride (a new copy, another CRC)
        .task(id: ride.crc32) {
            let f = await library.load(ride, store: model.store)
            file = f
            series = f.flatMap { r in RideSeries.build(r) }
            loaded = true
        }
    }

    @ViewBuilder
    private func summarySections(_ f: RideFile, _ u: RideUnits) -> some View {
        let s = f.summary
        let head = SummaryFormat.heading(s, u)
        let tiles = SummaryFormat.tiles(s, u)
        let first = Array(tiles.prefix(SummaryFormat.firstScreen))
        let rest = Array(tiles.dropFirst(SummaryFormat.firstScreen))
        Section {
            VStack(alignment: .leading, spacing: 4) {
                Text(head.0).font(.title3.weight(.semibold))
                Text(head.1).font(.subheadline).foregroundStyle(.secondary)
            }
            .accessibilityElement(children: .combine)
            if showMaps {
                let track = f.track(limit: 2000)
                if track.count >= 2 {
                    RideMapView(track: track)
                        .frame(height: 220)
                        .listRowInsets(EdgeInsets())
                }
            }
            TileGrid(tiles: first)
        }
        if let ser = series {
            let chans = RideChannel.offered(s).filter { ser.has($0) }
            if !chans.isEmpty {
                Section {
                    ForEach(chans, id: \.rawValue) { c in
                        let data = GraphData(channel: c, series: ser, units: u)
                        NavigationLink {
                            RideGraphView(data: data, zones: library.zones, zonesNote: zonesNote)
                        } label: {
                            GraphRow(data: data)
                        }
                    }
                } header: {
                    Text("Graphs")
                }
            }
        }
        if let hz = f.hrZoneSeconds, hz.reduce(0, +) > 0 {
            Section("Time in heart rate zones") { ZoneTimeView(kind: .hr, seconds: hz) }
        }
        if let pz = f.powerZoneSeconds, pz.reduce(0, +) > 0 {
            Section("Time in power zones") { ZoneTimeView(kind: .power, seconds: pz) }
        }
        if !rest.isEmpty {
            Section("More figures") { TileGrid(tiles: rest) }
        }
    }

    /// Why a heart rate or power graph has no zones behind it.
    private var zonesNote: String? {
        if library.zones != nil { return "Zones from the C706's rider profile." }
        if library.profileUnsupported {
            return "No zones: this C706's firmware does not send its rider profile. Update the firmware."
        }
        return "No zones: the C706's rider profile is read when it connects."
    }

    static func utc(_ s: Int) -> String {
        let c = RideCalendar.civil(s)
        return String(format: "%04d-%02d-%02d %02d:%02d", c.year, c.month, c.day, c.hour, c.minute)
    }

    /// What happened to the parts of a ride merged on the C706 (decision
    /// 261230-160000-152).
    private func mergedFooter(_ count: Int) -> String {
        let held = model.mergedParts(of: ride).count
        let first = "Merged on the C706 from \(count) rides."
        if held == 0 { return first }
        if held == 1 {
            return first + " One part was downloaded before the merge. It stays on this phone and is listed here only. A copy this app made of it in Files or in a picked folder was removed there."
        }
        return first + " \(held) parts were downloaded before the merge. They stay on this phone and are listed here only. Copies this app made of them in Files or in a picked folder were removed there."
    }

    private var fileFooter: String {
        var s = "Save to Files keeps the ride in iCloud Drive or on this phone."
        if keepInFiles { s += " A copy is also in Files: On My iPhone › C706 › Rides." }
        if !model.stravaConfigured {
            s += " To add the ride to Strava, upload the file at strava.com/upload/select."
        }
        return s
    }
}
