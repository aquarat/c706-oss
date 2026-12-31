// SPDX-License-Identifier: GPL-3.0-or-later
//
// Settings: where ride files go (Files, a picked folder), the C706, Strava
// (only offered when the build has credentials), the strava.com sign-in used
// for Strava route links, the simulator.
import SwiftUI
import UniformTypeIdentifiers

struct SettingsView: View {
    @EnvironmentObject var model: AppModel
    @EnvironmentObject var library: RideLibrary
    @Environment(\.dismiss) private var dismiss
    @AppStorage(RideLibrary.mapsKey) private var showMaps = true
    @AppStorage("c706.tcp.host") private var host = "127.0.0.1"
    @AppStorage("c706.tcp.port") private var port = 7060
    @AppStorage(AppModel.keepInFilesKey) private var keepInFiles = true
    @State private var pickFolder = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Toggle("Keep a copy in Files", isOn: $keepInFiles)
                        .onChange(of: keepInFiles) { _, on in if on { model.saveCopies() } }
                    if keepInFiles {
                        Button("Copy all rides again") { model.saveCopies(restoreMissing: true) }
                    }
                    if keepInFiles, let p = model.filesProblem {
                        Text(p).font(.footnote).foregroundStyle(.secondary)
                    }
                } header: {
                    Text("Ride files")
                } footer: {
                    Text("Each ride is copied to On My iPhone › C706 › Rides in the Files app, named by its start time. A copy deleted there stays deleted until \"Copy all rides again\".")
                }

                Section {
                    if let name = model.folderName {
                        LabeledContent("Folder", value: name)
                        if let p = model.folderProblem {
                            Text(p).font(.footnote).foregroundStyle(.secondary)
                        }
                        Button("Choose another folder") { pickFolder = true }
                        Button("Stop saving to this folder", role: .destructive) { model.stopFolder() }
                    } else {
                        Button("Choose a folder") { pickFolder = true }
                    }
                } header: {
                    Text("Save to a folder")
                } footer: {
                    Text("For example a folder in iCloud Drive. The rides on this phone are copied there, then each new ride after it downloads. When the folder cannot be reached (phone locked, offline), the copy is made the next time the app is open.")
                }

                Section {
                    Toggle("Show ride maps", isOn: $showMaps)
                    LabeledContent("Units", value: unitsText)
                    LabeledContent("Zones", value: zonesText)
                } header: {
                    Text("Ride summaries")
                } footer: {
                    Text("Summaries, graphs and totals are worked out on this phone from the ride files. A ride's map is drawn with Apple Maps: the map images of the ride's area load from Apple. Nothing else about a ride leaves this phone. Units and heart rate and power zones come from the C706's rider profile when it connects, otherwise units follow this phone's region.")
                }

                if model.stravaConfigured {
                    Section {
                        if model.stravaConnected {
                            LabeledContent("Connected as", value: model.stravaAthlete ?? "Strava athlete")
                            Button("Disconnect Strava", role: .destructive) { model.disconnectStrava() }
                        } else {
                            Button("Connect Strava") { model.connectStrava() }
                        }
                    } header: {
                        Text("Strava")
                    } footer: {
                        Text("New rides upload automatically. Failed uploads are retried later, also after the app restarts. Powered by Strava.")
                    }
                }

                Section {
                    LabeledContent("Status", value: statusText)
                    if let d = model.device {
                        LabeledContent("Device", value: d.dev)
                        LabeledContent("Firmware", value: d.fw)
                    }
                    Button("Forget this device", role: .destructive) { model.forgetDevice() }
                } header: {
                    Text("C706")
                } footer: {
                    Text("Rides download and the clock is set whenever the C706 connects, also when the app is in the background.")
                }

                Section {
                    TextField("Host", text: $host)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    TextField("Port", value: $port, format: .number.grouping(.never))
                        .keyboardType(.numberPad)
                    Button("Connect over TCP") {
                        model.connectTCP(host: host, port: UInt16(clamping: port))
                        dismiss()
                    }
                } header: {
                    Text("Simulator (development)")
                } footer: {
                    Text("The desktop simulator serves the link on TCP port 7060 with the public development key.")
                }

                if !model.stravaConfigured {
                    Section {
                        Text("To add a ride to Strava, save its file to Files, then upload it at strava.com/upload/select.")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    } header: {
                        Text("Strava")
                    }
                }

                Section {
                    Button("Sign out of strava.com") { model.signOutOfStravaWebsite() }
                } header: {
                    Text("Strava routes")
                } footer: {
                    Text("Strava route links load through strava.com's own GPX export, in C706's web view signed in to strava.com. The sign-in is kept for next time; C706 does not store the password.")
                }

                Section("About") {
                    LabeledContent("Version", value: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "")
                    LabeledContent("Build", value: Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "")
                }
            }
            .navigationTitle("Settings")
            .fileImporter(isPresented: $pickFolder, allowedContentTypes: [.folder]) { result in
                if case .success(let url) = result { model.chooseFolder(url) }
            }
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            }
        }
    }

    private var unitsText: String {
        let u = library.units
        let sys = u.distance == .imperial ? (u.temperature == .metric ? "Miles, feet, °C" : "Imperial") : "Metric"
        return library.unitsFromDevice ? "\(sys), from the C706" : "\(sys), from this phone"
    }

    private var zonesText: String {
        if library.zones != nil { return "From the C706" }
        return library.profileUnsupported ? "Not sent by this firmware" : "Not read yet"
    }

    private var statusText: String {
        switch model.link {
        case .connected(let via): return "Connected (\(via))"
        case .searching: return "Looking for the device"
        case .connecting: return "Waiting for the device"
        case .bluetoothOff: return "Bluetooth is off"
        case .bluetoothUnauthorized: return "Bluetooth not allowed"
        case .idle: return "Not connected"
        }
    }
}
