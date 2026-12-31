// SPDX-License-Identifier: GPL-3.0-or-later
//
// The app's state and wiring: BLE central (or a TCP link to the simulator),
// one LinkSession per connection, the SyncEngine, the RideStore, the
// Strava upload queue, and the routes waiting to go to the device
// (RouteInbox in the App Group, RouteSync after each ride sync; route links
// through RouteLinkLoader and strava.com's web export), the places on their
// way to the device as destinations (DestinationStore in the App Group,
// PlaceResolver, DestinationSync after the routes), and the
// copies of ride files for the rider (share sheet, Files, a picked folder;
// RideExport and RideMirror). Kept thin on purpose: the logic lives in the Swift
// packages, which are tested on Linux; this file builds only in Xcode.
import C706Protocol
import C706Sync
import C706Transport
import Foundation
import Strava
import StravaWebAuth
import SwiftUI
import UIKit
import WebKit

@MainActor
final class AppModel: ObservableObject {
    static let shared = AppModel()

    enum LinkState: Equatable {
        case idle
        case bluetoothOff
        case bluetoothUnauthorized
        case searching
        case connecting(String?)
        case connected(String)
    }

    enum Tab: Hashable {
        case rides, routes, destinations
    }

    /// The rides the lists show: without the parts of rides merged on the
    /// device (decision 261230-160000-152), which stay on the phone.
    @Published private(set) var rides: [RideRecord] = []
    /// Every ride on the phone, merged-away parts included.
    private var allRides: [RideRecord] = []
    @Published var tab: Tab = .rides
    @Published private(set) var link: LinkState = .idle
    @Published private(set) var device: DeviceInfo?
    @Published private(set) var progress: SyncProgress?
    @Published private(set) var lastSync: Date?
    @Published private(set) var lastSyncProblem: String?
    /// Rides the C706 changed (their type) whose copies were replaced in
    /// the last sync: "Ride type changed on the C706: E-bike."
    @Published private(set) var changedNote: String?
    @Published private(set) var stravaAthlete: String?
    @Published private(set) var stravaConnected = false
    @Published var message: String?
    @Published private(set) var deviceRoutes: [RouteRow] = []
    @Published private(set) var routeItems: [RouteItem] = []
    @Published private(set) var routeProgress: RouteSyncProgress?
    @Published private(set) var routeProblem: String?
    /// The "Route link" sheet (RoutesView presents it).
    @Published var linkSheet: RouteLinkRequest?
    /// Said once the link sheet has closed (an alert cannot show over it).
    private var afterLinkSheet: String?
    /// Ride files staged for the share sheet (MainView presents it).
    @Published var sharing: ShareItems?
    @Published private(set) var filesProblem: String?
    @Published private(set) var folderName: String?
    @Published private(set) var folderProblem: String?
    /// Places on their way to the C706 and those sent or kept, newest first.
    @Published private(set) var destinations: [DestinationItem] = []
    /// The C706's navigation state (nil: not read on this connection).
    @Published private(set) var navStatus: NavStatus?
    /// The name of the destination just reached (a `nav_arrived` event).
    @Published private(set) var navArrived: String?
    /// The connected C706's `info` has no `nav` feature.
    @Published private(set) var navUnsupported = false
    @Published private(set) var navProblem: String?
    @Published private(set) var deviceRecent: [NavPlace] = []
    /// A C706 is connected and takes the destination ops: on a BLE link
    /// from the start of the connection (before the rides have downloaded),
    /// over TCP once the sync has authenticated the session.
    @Published private(set) var navConnected = false
    private var navSession: LinkSession?
    private var resolverRunning = false

    let store: RideStore
    let queue: UploadQueue
    let engine: SyncEngine
    let strava: StravaClient
    let central: BLECentral
    let routeInbox: RouteInbox?
    let routeSync: RouteSync?
    let linkLoader = RouteLinkLoader(fetcher: URLSessionLinkFetcher())
    let destinationStore: DestinationStore?
    let destinationSync: DestinationSync?
    /// Reads a shared place: the link itself, then the map site it names,
    /// then Apple's geocoder. No other requests (ios-app.md "Destinations").
    let placeResolver = PlaceResolver(fetcher: URLSessionLinkFetcher(), geocoder: AppleGeocoder())
    private var session: LinkSession?
    private var sessionTask: Task<Void, Never>?
    #if os(iOS)
    private let authenticator = StravaWebAuthenticator()
    #endif

    var stravaConfigured: Bool { strava.config.isConfigured }

    /// Settings keys. "Keep a copy in Files" is on unless turned off.
    static let keepInFilesKey = "c706.files.keepCopy"
    static let folderBookmarkKey = "c706.files.folderBookmark"
    var keepInFiles: Bool { UserDefaults.standard.object(forKey: AppModel.keepInFilesKey) as? Bool ?? true }

    /// <Documents>/Rides: shown in the Files app as On My iPhone > C706 > Rides
    /// (UIFileSharingEnabled and LSSupportsOpeningDocumentsInPlace in project.yml).
    let filesMirror: RideMirror
    /// The state of the copies into the picked folder (the folder comes from a bookmark).
    let folderStateFile: URL
    private var copying = false
    private var copyAgain = false
    private var restoreAgain = false

    private init() {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let dir = support.appendingPathComponent("C706/rides", isDirectory: true)
        // A store that cannot be opened is a programming or disk error; start
        // empty in a temporary folder rather than not at all.
        store = (try? RideStore(directory: dir))
            ?? (try! RideStore(directory: FileManager.default.temporaryDirectory.appendingPathComponent("C706")))
        strava = StravaClient(config: AppModel.stravaConfig(), store: KeychainTokenStore())
        queue = UploadQueue(store: store, uploader: nil)
        engine = SyncEngine(store: store, queue: queue)
        central = BLECentral()
        routeInbox = AppGroup.routeInbox(fallback: support.appendingPathComponent("C706/route-inbox", isDirectory: true))
        routeSync = routeInbox.map { RouteSync(inbox: $0) }
        destinationStore = AppGroup.destinationStore(fallback: support.appendingPathComponent("C706/destinations", isDirectory: true))
        destinationSync = destinationStore.map { DestinationSync(store: $0) }
        let documents = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        filesMirror = RideMirror(destination: documents.appendingPathComponent("Rides", isDirectory: true),
                                 stateFile: store.directory.appendingPathComponent("mirror-files.json"))
        folderStateFile = store.directory.appendingPathComponent("mirror-folder.json")
        folderName = resolveFolder()?.lastPathComponent
        deviceRecent = destinationStore?.deviceRecent() ?? []

        RideLibrary.shared.attach(directory: store.directory)
        // the units and zones of the C706 last connected, until it connects again
        Task {
            if let p = await self.store.latestProfile() { RideLibrary.shared.setProfile(p.profile) }
        }
        Task { await self.store.setOnChange { recs in Task { @MainActor in AppModel.shared.setRides(recs) } } }
        Task {
            await self.engine.setProgressHandler { p in Task { @MainActor in AppModel.shared.progress = p } }
        }
        if let rs = routeSync {
            Task { await rs.setProgressHandler { p in Task { @MainActor in AppModel.shared.routeProgress = p } } }
        }
        reloadRouteItems()
        reloadDestinations()
        central.onState = { state, detail in
            Task { @MainActor in AppModel.shared.bleState(state, detail) }
        }
        central.onLink = { channel in
            Task { @MainActor in AppModel.shared.run(channel, tcpKey: nil) }
        }
        Task { await self.refreshStrava() }
    }

    static func stravaConfig() -> StravaConfig {
        let b = Bundle.main
        func value(_ k: String) -> String { (b.object(forInfoDictionaryKey: k) as? String) ?? "" }
        let redirect = value("C706StravaRedirectURI")
        return StravaConfig(clientID: value("C706StravaClientID"), clientSecret: value("C706StravaClientSecret"),
                            redirectURI: redirect.isEmpty ? "c706://localhost/strava" : redirect)
    }

    // MARK: Lifecycle

    func start() {
        central.start()
        kickUploads()
        saveCopies()
        takeSharedPlaces()
    }

    private func setRides(_ recs: [RideRecord]) {
        allRides = recs
        rides = recs.filter { !$0.isMergedAway }
        RideLibrary.shared.update(rides, store: store)
    }

    /// A C706 was connected to this app before (the Rides tab's first
    /// launch text explains pairing until then).
    var everConnected: Bool { central.knownPeripheral != nil || lastSync != nil || !allRides.isEmpty }

    /// Pull to refresh: a sync now on the connected C706, else a new search
    /// for it; the Strava queue either way.
    func refresh() async {
        if let s = session {
            await syncOnce(s, tcpKey: nil)
        } else {
            central.start()
            await queue.process()
        }
    }

    /// The rides a merged ride replaced that this phone holds, oldest first.
    func mergedParts(of ride: RideRecord) -> [RideRecord] {
        allRides.filter { $0.device == ride.device && $0.mergedInto == ride.ride }.sorted { $0.ride < $1.ride }
    }

    func kickUploads() {
        Task {
            await queue.process()
        }
    }

    private func bleState(_ s: BLECentral.State, _ detail: String?) {
        switch s {
        case .off: link = .bluetoothOff
        case .unauthorized: link = .bluetoothUnauthorized
        case .unsupported: link = .bluetoothOff
        case .searching: link = .searching
        case .connecting: link = .connecting(detail)
        case .connected: link = .connected("Bluetooth")
        }
        if s != .connected { device = nil }
    }

    // MARK: Sessions

    /// Runs the sync on a new link, then follows its events (ride_saved
    /// starts another sync) until the link drops. Asks iOS for background
    /// time, so a sync and its uploads finish after a background relaunch.
    func run(_ channel: LinkChannel, tcpKey: [UInt8]?) {
        sessionTask?.cancel()
        sessionTask = Task {
            let bg = UIApplication.shared.beginBackgroundTask(withName: "c706.sync") {}
            defer { UIApplication.shared.endBackgroundTask(bg) }
            let session = LinkSession(channel: channel)
            await session.start()
            // A waiting place goes first: it is one small request, and the
            // C706 can search while the rides download. Over TCP the session
            // is authenticated by the sync, so there it goes afterwards.
            if tcpKey == nil {
                navSession = session
                navConnected = true
                await syncDestinations(session)
            }
            await syncOnce(session, tcpKey: tcpKey)
            self.session = session
            navSession = session
            navConnected = true
            await sendRoutes(session)
            await syncDestinations(session)
            for await event in session.events {
                if Task.isCancelled { break }
                switch event {
                case .rideChanged(let ride, _, let type):
                    // the rider changed the ride's type on the C706: its copy is replaced
                    let more = UIApplication.shared.beginBackgroundTask(withName: "c706.sync.changed") {}
                    let report = await engine.rideChanged(session, ride: ride, type: type)
                    await handle(report, full: false)
                    UIApplication.shared.endBackgroundTask(more)
                case .rideSaved(let ride, _, let gaps):
                    let more = UIApplication.shared.beginBackgroundTask(withName: "c706.sync.event") {}
                    await syncOnce(session, tcpKey: nil)
                    // the event's flag, should the ride's row not have carried it
                    if gaps, let dev = device?.dev { try? await store.setGaps(device: dev, ride: ride) }
                    UIApplication.shared.endBackgroundTask(more)
                case .routeAdded, .routeFailed:
                    refreshDeviceRoutes()
                    // a place that waited for the route import ("busy")
                    sendDestinationsNow()
                case .nav(let status):
                    setNav(status)
                    // a place enters the device's recent list when guidance starts
                    if status.isGuiding { refreshNavRecent() }
                case .navArrived(let name):
                    navArrived = name ?? ""
                default:
                    break
                }
            }
            if self.session === session { self.session = nil }
            if channel.kind == .tcp { link = .idle }
            device = nil
            if navSession === session {
                navSession = nil
                navConnected = false
                navStatus = nil
                navArrived = nil
                navUnsupported = false
                navProblem = nil
            }
        }
    }

    private func syncOnce(_ session: LinkSession, tcpKey: [UInt8]?) async {
        let report = await engine.sync(session, tcpKey: tcpKey)
        await handle(report, full: true)
    }

    /// What a sync (`full`) or the refetch after a `ride_changed` event did.
    private func handle(_ report: SyncReport, full: Bool) async {
        if full {
            device = report.device
            lastSync = Date()
            if let p = report.profile {
                RideLibrary.shared.setProfile(p)
            } else if report.profileUnsupported {
                RideLibrary.shared.setProfileUnsupported()
            }
        }
        if full || report.stoppedBy != nil { lastSyncProblem = report.stoppedBy }
        for c in report.replaced { RideLibrary.shared.forget(id: c.id) }
        if !report.replaced.isEmpty {
            changedNote = report.replaced.map(\.message).joined(separator: " ")
        } else if full {
            changedNote = nil
        }
        if !report.downloaded.isEmpty || !report.replaced.isEmpty { await saveCopiesNow() }
        await queue.process()
        await scheduleRefresh()
    }

    /// Development: the desktop simulator over TCP (python -m sim.run, port 7060),
    /// with the public development key.
    func connectTCP(host: String, port: UInt16) {
        link = .connecting("TCP \(host):\(port)")
        Task {
            do {
                let ch = try await TCPLink.connect(host: host, port: port)
                link = .connected("TCP \(host):\(port)")
                run(ch, tcpKey: LinkAuth.developmentKey)
            } catch {
                link = .idle
                message = "Could not connect to \(host):\(port)."
            }
        }
    }

    func forgetDevice() {
        central.forget()
        device = nil
        message = "Device forgotten. Also forget it in iOS Settings, Bluetooth, before pairing again."
    }

    // MARK: Routes

    /// Sends the waiting route files and reads the device's route list.
    private func sendRoutes(_ s: LinkSession) async {
        guard let rs = routeSync else { return }
        let r = await rs.run(s)
        if let rows = r.deviceRoutes { deviceRoutes = rows }
        routeProblem = r.stoppedBy
        reloadRouteItems()
    }

    func sendRoutesNow() {
        guard let s = session, routeInbox?.pending().isEmpty == false else { return }
        Task { await sendRoutes(s) }
    }

    func reloadRouteItems() {
        routeItems = (routeInbox?.items() ?? []).reversed()
    }

    func refreshDeviceRoutes() {
        guard let s = session else { return }
        Task {
            if let rows = try? await s.listRoutes() { deviceRoutes = rows }
        }
    }

    /// Files from the document picker, "Open in" or another app's share sheet.
    func importRoutes(_ urls: [URL]) {
        guard let inbox = routeInbox else {
            message = "Routes cannot be stored on this phone (no storage folder)."
            return
        }
        var added = 0
        var problems: [String] = []
        for url in urls {
            do {
                let data = try AppModel.readCoordinated(url)
                try inbox.addFile(data: data, name: url.lastPathComponent)
                added += 1
            } catch RouteInboxError.notARoute(let n) {
                problems.append("\(n) is not a GPX or FIT file.")
            } catch RouteInboxError.tooLarge {
                problems.append("\(url.lastPathComponent) is larger than the C706 takes (16 MB).")
            } catch {
                problems.append("\(url.lastPathComponent) could not be read.")
            }
            // iOS copies files opened from other apps into Documents/Inbox.
            if url.path.contains("/Documents/Inbox/") { try? FileManager.default.removeItem(at: url) }
        }
        reloadRouteItems()
        if !problems.isEmpty {
            message = problems.joined(separator: "\n")
        } else if added > 0 && session == nil {
            message = added == 1 ? "The route goes to the C706 when it connects."
                : "The routes go to the C706 when it connects."
        }
        sendRoutesNow()
    }

    /// Reads a file handed over by the picker or "Open in". With
    /// LSSupportsOpeningDocumentsInPlace the URL can be the original file in
    /// another app's or iCloud Drive's storage: security-scoped, and
    /// possibly not downloaded yet, so the read is coordinated (which
    /// downloads it first). Copies in Documents/Inbox read the same way.
    nonisolated static func readCoordinated(_ url: URL) throws -> Data {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        var coordinationError: NSError?
        var result: Result<Data, Error> = .failure(CocoaError(.fileReadUnknown))
        NSFileCoordinator().coordinate(readingItemAt: url, options: .withoutChanges, error: &coordinationError) { u in
            result = Result { try Data(contentsOf: u) }
        }
        if let coordinationError { throw coordinationError }
        return try result.get()
    }

    /// A URL handed to the app: a file to import, a map link or geo: URI
    /// (a place for the Destinations tab), or a link to keep (a Strava
    /// route link then offers "Load from Strava").
    func open(_ url: URL) {
        if url.isFileURL {
            importRoutes([url])
            return
        }
        if PlaceLinks.isMapLink(url) {
            if addPlace(url.absoluteString) { tab = .destinations }
            return
        }
        guard url.scheme == "https" || url.scheme == "http", let inbox = routeInbox else { return }
        if (try? inbox.addLink(url)) != nil { reloadRouteItems() }
    }

    // MARK: Route links (decision 261229-205643-103)

    /// Opens the "Route link" sheet: empty from the + menu, or for a kept
    /// Strava link ("Load from Strava"), which it loads straight away.
    func openRouteLink(_ item: RouteItem? = nil) {
        if let item, let url = item.url {
            linkSheet = RouteLinkRequest(text: url, replacing: item.id, autoStart: true)
        } else {
            linkSheet = RouteLinkRequest()
        }
    }

    /// The link from the sheet. A file is added (in place of the kept link
    /// it came from, if any) and a link that is not a route file is kept;
    /// the sheet handles the Strava web export and problems.
    func loadRouteLink(_ text: String, replacing: String?) async -> RouteLinkOutcome {
        guard let inbox = routeInbox else { return .problem("Routes cannot be stored on this phone (no storage folder).") }
        if PlaceLinks.links(in: text).contains(where: PlaceLinks.isMapLink) {
            // a place, not a route: it belongs to the Destinations tab
            return addPlace(text) ? .problem("That link is a place on a map, not a route. It is now on the Destinations tab.")
                : .problem("That link is a place on a map, not a route.")
        }
        let outcome = await linkLoader.load(text)
        switch outcome {
        case .file(let data, let name):
            if let problem = addLoadedRoute(data, name: name, replacing: replacing) { return .problem(problem) }
        case .keepLink(let url):
            if replacing != nil { return .problem("The link does not lead to a GPX or FIT file.") }
            if (try? inbox.addLink(url)) != nil {
                reloadRouteItems()
                afterLinkSheet = "The link does not lead to a GPX or FIT file. It is kept in the list."
            }
        case .strava, .problem:
            break
        }
        return outcome
    }

    /// A route file from a link or the Strava export. Returns a problem to
    /// show in the sheet, or nil when the file was added.
    @discardableResult
    func addLoadedRoute(_ data: Data, name: String, replacing: String?) -> String? {
        guard let inbox = routeInbox else { return "Routes cannot be stored on this phone (no storage folder)." }
        let item: RouteItem
        do {
            if let replacing {
                item = try inbox.replaceLink(replacing, data: data, name: name)
            } else {
                item = try inbox.addFile(data: data, name: name)
            }
        } catch RouteInboxError.tooLarge {
            return RouteLinkLoader.tooLarge
        } catch RouteInboxError.notARoute, RouteInboxError.empty {
            return "The link does not lead to a GPX or FIT file."
        } catch {
            return "The route could not be stored on this phone."
        }
        reloadRouteItems()
        afterLinkSheet = session == nil ? "\(item.name) goes to the C706 when it connects." : nil
        sendRoutesNow()
        return nil
    }

    func linkSheetClosed() {
        if let m = afterLinkSheet {
            afterLinkSheet = nil
            message = m
        }
    }

    /// Removes strava.com's cookies and storage from the app's web view (the
    /// sign-in used for "Load from Strava").
    func signOutOfStravaWebsite() {
        let store = WKWebsiteDataStore.default()
        let types = WKWebsiteDataStore.allWebsiteDataTypes()
        store.fetchDataRecords(ofTypes: types) { records in
            let strava = records.filter { $0.displayName.lowercased().contains("strava") }
            store.removeData(ofTypes: types, for: strava) {
                Task { @MainActor in AppModel.shared.message = "Signed out of strava.com in C706." }
            }
        }
    }

    func deleteDeviceRoute(_ id: String) {
        guard let s = session else {
            message = "Connect the C706 to delete routes on it."
            return
        }
        Task {
            do {
                try await s.deleteRoute(id)
                deviceRoutes.removeAll { $0.id == id }
            } catch {
                message = "The route was not deleted. \(SyncEngine.describe(error))"
            }
        }
    }

    func removeRouteItem(_ id: String) {
        routeInbox?.remove(id)
        reloadRouteItems()
    }

    // MARK: Destinations (decisions 261230-160000-150 and -151)

    /// Places that still need the rider or the C706, newest first.
    var openDestinations: [DestinationItem] { destinations.filter(\.isOpen) }

    /// The C706's recent destinations merged with what this phone sent or kept.
    var recentDestinations: [RecentDestination] {
        RecentDestinations.merge(device: deviceRecent, phone: destinations)
    }

    /// How often the Destinations tab reads `nav.status` while it shows:
    /// a search's progress, the distance to go. nil: nothing to follow.
    var navPollSeconds: Int? {
        guard navConnected, !navUnsupported, let st = navStatus else { return nil }
        switch st.kind {
        case .waiting, .searching: return 2
        case .following, .crow: return 15
        default: return nil
        }
    }

    func reloadDestinations() {
        destinations = (destinationStore?.items() ?? []).reversed()
    }

    /// Looks for places the share extension added (at launch and whenever
    /// the app becomes active), shows the Destinations tab for them, finds
    /// their positions and sends the newest.
    func takeSharedPlaces() {
        reloadDestinations()
        guard destinations.contains(where: { $0.state == .shared }) else {
            // nothing new: a place that still waits (an earlier attempt
            // failed on a link that stayed up) gets another go
            sendDestinationsNow()
            return
        }
        if !resolverRunning { tab = .destinations }
        resolveShared()
    }

    /// Resolves the entries that are still "as shared", oldest first, so
    /// the newest ends up as the one that waits for the C706.
    private func resolveShared() {
        guard !resolverRunning, let store = destinationStore else { return }
        resolverRunning = true
        Task {
            // An entry whose result could not be stored (or that was removed
            // meanwhile) is left for the next run; one put back to "as
            // shared" by "Try again" during this run is taken up again.
            var failed = Set<String>()
            while let item = store.items().first(where: { $0.state == .shared && !failed.contains($0.id) }) {
                let found = await placeResolver.resolve(item.raw)
                if (try? store.apply(found, to: item.id)) == nil { failed.insert(item.id) }
                reloadDestinations()
            }
            resolverRunning = false
            sendDestinationsNow()
        }
    }

    /// A link, coordinates or an address typed or pasted in the app.
    @discardableResult
    func addPlace(_ text: String) -> Bool {
        guard let store = destinationStore else {
            message = "Places cannot be stored on this phone (no storage folder)."
            return false
        }
        do {
            try store.add(raw: text)
        } catch DestinationStoreError.tooLong {
            message = "That text is too long for a place."
            return false
        } catch {
            message = "Nothing to add. Paste a map link or coordinates."
            return false
        }
        reloadDestinations()
        resolveShared()
        return true
    }

    /// The destination step of a connection: the waiting place goes out,
    /// then the C706's state and recent destinations are read.
    private func syncDestinations(_ s: LinkSession) async {
        guard let ds = destinationSync else { return }
        let r = await ds.run(s)
        if r.skipped { return }
        navUnsupported = r.unsupported
        navProblem = r.problem
        if r.sent != nil { navArrived = nil }
        if let st = r.status { setNav(st) }
        if let rows = r.recent { deviceRecent = rows }
        reloadDestinations()
    }

    /// Sends the waiting place now, when there is one and the C706 is connected.
    func sendDestinationsNow() {
        reloadDestinations()
        guard let s = navSession, destinations.contains(where: { $0.state == .queued }) else { return }
        Task { await syncDestinations(s) }
    }

    private func setNav(_ status: NavStatus) {
        navStatus = status
        if status.kind != .idle { navArrived = nil }
    }

    /// One `nav.status` (the Destinations tab's timer; the pull to refresh).
    func pollNav() async {
        guard let s = navSession, !navUnsupported else { return }
        if let st = try? await s.navStatus() { setNav(st) }
    }

    func refreshNavRecent() {
        guard let s = navSession, !navUnsupported else { return }
        Task {
            if let rows = try? await s.navRecent() {
                deviceRecent = rows
                destinationStore?.setDeviceRecent(rows)
            }
        }
    }

    func refreshDestinations() {
        takeSharedPlaces()
        guard let s = navSession else { return }
        Task { await syncDestinations(s) }
    }

    /// Cancel on the C706: stops its search, closes its preview or failure,
    /// or ends the guidance (`nav.cancel`).
    func cancelNav() {
        guard let s = navSession, let ds = destinationSync else {
            message = "Connect the C706 to cancel on it."
            return
        }
        Task {
            do {
                setNav(try await ds.cancel(s))
            } catch {
                message = "Not cancelled. \(SyncEngine.describe(error))"
            }
        }
    }

    /// "Send to the C706" on a place that waited for the rider, and "Send
    /// again" on one sent or kept before.
    func sendDestination(_ id: String) {
        _ = try? destinationStore?.queue(id)
        sendDestinationsNow()
    }

    func sendAgain(_ row: RecentDestination) {
        if let id = row.itemID {
            _ = try? destinationStore?.queue(id)
        } else {
            _ = try? destinationStore?.addQueued(name: row.name, lat: row.lat, lon: row.lon)
        }
        sendDestinationsNow()
    }

    /// Takes a place out of the queue; it stays under Recent.
    func cancelDestination(_ id: String) {
        try? destinationStore?.cancel(id)
        reloadDestinations()
    }

    func retryDestination(_ id: String) {
        try? destinationStore?.retry(id)
        reloadDestinations()
        resolveShared()
    }

    func removeDestination(_ id: String) {
        destinationStore?.remove(id)
        reloadDestinations()
    }

    // MARK: Ride files for the rider (decisions 261229-175639-89 to -91)

    /// Stages the rides' files under friendly names ("C706 2026-12-29
    /// 0715.fit") in the temporary directory and opens the share sheet:
    /// Save to Files (iCloud Drive), AirDrop, other apps.
    func share(_ recs: [RideRecord]) {
        guard !recs.isEmpty else { return }
        let store = self.store
        let base = FileManager.default.temporaryDirectory.appendingPathComponent("Ride export", isDirectory: true)
        Task {
            do {
                let urls = try await Task.detached {
                    try RideExport.stage(recs, source: { store.fitURL($0) }, in: base)
                }.value
                sharing = ShareItems(urls: urls)
            } catch {
                message = recs.count == 1 ? "The ride's file is missing on this phone."
                    : "The rides' files could not be prepared."
            }
        }
    }

    /// Copies rides not copied yet into Files (Documents/Rides) and the
    /// picked folder. With `restoreMissing`, copies deleted there come back.
    func saveCopies(restoreMissing: Bool = false) {
        Task { await saveCopiesNow(restoreMissing: restoreMissing) }
    }

    func saveCopiesNow(restoreMissing: Bool = false) async {
        if copying {
            // the run in progress goes round once more
            copyAgain = true
            restoreAgain = restoreAgain || restoreMissing
            return
        }
        copying = true
        defer { copying = false }
        var restoreMissing = restoreMissing
        repeat {
            if copyAgain {
                restoreMissing = restoreAgain
                copyAgain = false
                restoreAgain = false
            }
            let restore = restoreMissing
            let store = self.store
            let recs = await store.records()
            if keepInFiles {
                let m = filesMirror
                let r = await Task.detached {
                    m.run(recs, source: { store.fitURL($0) }, restoreMissing: restore)
                }.value
                filesProblem = r.problem ?? AppModel.failedText(r)
            }
            if let folder = resolveFolder() {
                let state = folderStateFile
                let r = await Task.detached {
                    AppModel.copy(recs, to: folder, stateFile: state, source: { store.fitURL($0) },
                                  restoreMissing: restore)
                }.value
                folderProblem = r.problem ?? AppModel.failedText(r)
            } else {
                folderProblem = UserDefaults.standard.data(forKey: AppModel.folderBookmarkKey) == nil ? nil
                    : "The folder cannot be found. Choose it again in Settings."
            }
        } while copyAgain
    }

    nonisolated static func failedText(_ r: MirrorReport) -> String? {
        switch r.failed.count {
        case 0: return nil
        case 1: return r.failed.values.first
        default: return "\(r.failed.count) rides could not be copied. They are tried again later."
        }
    }

    /// The copy into the picked folder: inside its security scope and a
    /// coordinated write (iCloud Drive and other file providers). Fails when
    /// the folder is gone or unreachable (locked phone, provider offline);
    /// the rides stay pending and the next run tries again.
    nonisolated static func copy(_ recs: [RideRecord], to folder: URL, stateFile: URL,
                                 source: (RideRecord) -> URL, restoreMissing: Bool) -> MirrorReport {
        var report = MirrorReport()
        let scoped = folder.startAccessingSecurityScopedResource()
        defer { if scoped { folder.stopAccessingSecurityScopedResource() } }
        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: folder.path, isDirectory: &isDir), isDir.boolValue else {
            report.problem = "The folder \(folder.lastPathComponent) cannot be reached. The rides are copied when it can."
            return report
        }
        var coordinationError: NSError?
        NSFileCoordinator().coordinate(writingItemAt: folder, options: [], error: &coordinationError) { u in
            report = RideMirror(destination: u, stateFile: stateFile).run(recs, source: source,
                                                                          restoreMissing: restoreMissing)
        }
        if coordinationError != nil {
            report.problem = "The folder \(folder.lastPathComponent) cannot be reached. The rides are copied when it can."
        }
        return report
    }

    /// A folder from the folder picker (Settings): remembered as a bookmark;
    /// the rides on the phone are copied there now, new ones after each sync.
    func chooseFolder(_ url: URL) {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        guard let bookmark = try? url.bookmarkData(options: [], includingResourceValuesForKeys: nil, relativeTo: nil) else {
            message = "The folder could not be remembered."
            return
        }
        UserDefaults.standard.set(bookmark, forKey: AppModel.folderBookmarkKey)
        RideMirror(destination: url, stateFile: folderStateFile).reset()
        folderName = url.lastPathComponent
        folderProblem = nil
        saveCopies()
    }

    func stopFolder() {
        UserDefaults.standard.removeObject(forKey: AppModel.folderBookmarkKey)
        RideMirror(destination: store.directory, stateFile: folderStateFile).reset()
        folderName = nil
        folderProblem = nil
    }

    /// The picked folder from its bookmark; a stale bookmark (folder moved
    /// or renamed) is renewed.
    private func resolveFolder() -> URL? {
        guard let data = UserDefaults.standard.data(forKey: AppModel.folderBookmarkKey) else { return nil }
        var stale = false
        guard let url = try? URL(resolvingBookmarkData: data, options: [], relativeTo: nil,
                                 bookmarkDataIsStale: &stale) else { return nil }
        if stale {
            let scoped = url.startAccessingSecurityScopedResource()
            if let fresh = try? url.bookmarkData(options: [], includingResourceValuesForKeys: nil, relativeTo: nil) {
                UserDefaults.standard.set(fresh, forKey: AppModel.folderBookmarkKey)
            }
            if scoped { url.stopAccessingSecurityScopedResource() }
        }
        folderName = url.lastPathComponent
        return url
    }

    // MARK: Strava

    func refreshStrava() async {
        let t = await strava.tokens()
        stravaConnected = t != nil
        stravaAthlete = t?.athleteName
        let uploader: RideUploader? = (t != nil && strava.config.isConfigured) ? strava : nil
        await queue.setUploader(uploader)
    }

    func connectStrava() {
        #if os(iOS)
        Task {
            do {
                _ = try await authenticator.connect(client: strava)
                await refreshStrava()
                await queue.process()
            } catch StravaError.authorizationDenied {
                message = "Strava access was not granted. Uploads need the permission to upload activities."
            } catch StravaError.notConfigured {
                message = "This build has no Strava credentials."
            } catch {
                message = "Could not connect to Strava."
            }
        }
        #endif
    }

    func disconnectStrava() {
        Task {
            await strava.disconnect()
            await refreshStrava()
        }
    }

    func uploadAgain(_ r: RideRecord) {
        Task {
            try? await queue.retry(r.id)
            await queue.process()
        }
    }

    // MARK: Background refresh (retries of the upload queue)

    func scheduleRefresh() async {
        // Without Strava credentials in the build nothing ever uploads, so no
        // background wake-ups for the queue.
        let due = stravaConfigured ? await queue.nextDue() : nil
        UploadRefresh.schedule(after: due)
    }
}

/// Files for the share sheet.
struct ShareItems: Identifiable {
    let id = UUID()
    let urls: [URL]
}
