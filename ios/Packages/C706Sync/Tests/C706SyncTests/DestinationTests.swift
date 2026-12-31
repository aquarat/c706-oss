// SPDX-License-Identifier: GPL-3.0-or-later
//
// Destinations on their way to the C706 (decision 261230-160000-151): the
// store in the App Group folder, the queue (one place waits at a time), the
// run on a connection against a fake device, the device's states and
// reasons in the app's words, and the recent list merged from the device's
// and the phone's.
import C706Protocol
import Foundation
import XCTest
@testable import C706Sync

/// A device with info and the destination ops. A test moves `nav` and sends
/// events itself; goto sets "searching" unless a refusal is set.
final class NavDevice: LinkChannel, @unchecked Sendable {
    let kind = LinkKind.ble
    let incoming: AsyncStream<(LinkChan, Data)>
    private let sink: AsyncStream<(LinkChan, Data)>.Continuation
    private let lock = NSLock()
    var features: [CBOR] = ["rides", "routes", "nav"]
    var nav: [(String, CBOR)] = [("nav", "idle")]
    var recent: [CBOR] = []
    var refuse: String?
    var silent: Set<String> = []
    private var _sent: [CBOR] = []
    var sent: [CBOR] { lock.withLock { _sent } }
    var gotos: [CBOR] { sent.filter { $0["op"] == "nav.goto" } }

    init() { (incoming, sink) = AsyncStream<(LinkChan, Data)>.makeStream() }

    func close() async { sink.finish() }

    func event(_ m: CBOR) { sink.yield((.status, m.encoded())) }

    func send(_ chan: LinkChan, _ frame: Data, withResponse: Bool) async throws {
        let m = try CBOR.decode(frame)
        lock.withLock { _sent.append(m) }
        guard let id = m["id"] else { return }
        let op = m["op"]?.stringValue ?? ""
        if silent.contains(op) { return }
        func ok(_ r: [(String, CBOR)] = []) {
            let head: [(String, CBOR)] = [("id", id), ("ok", .bool(true))]
            sink.yield((.ctrl, CBOR.object(head + r).encoded()))
        }
        func fail(_ e: String) { sink.yield((.ctrl, CBOR.object([("id", id), ("ok", false), ("err", .text(e))]).encoded())) }
        if op != "info", op.hasPrefix("nav."), !features.contains("nav") { return fail("unknown op") }
        switch op {
        case "info":
            ok([("proto", 0), ("fw", "0.1.0"), ("board", "sim"), ("dev", "sim"), ("bat", nil), ("free_kb", nil),
                ("frame", 182), ("rec", "stopped"), ("auth", true), ("time", nil), ("feat", .array(features))])
        case "nav.goto":
            if let e = refuse { return fail(e) }
            nav = [("nav", "searching"), ("name", m["name"] ?? "Map point"), ("pct", 0)]
            ok([("nav", "searching")])
        case "nav.status":
            ok(nav)
        case "nav.cancel":
            nav = [("nav", "idle")]
            ok()
        case "nav.recent":
            ok([("places", .array(recent))])
        default:
            fail("unknown op")
        }
    }
}

final class DestinationTests: XCTestCase {
    var dir: URL!
    let t0 = Date(timeIntervalSince1970: 1_798_650_000)

    override func setUpWithError() throws {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("c706-dest-\(UUID().uuidString)")
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: dir)
    }

    func session(_ d: NavDevice) async -> LinkSession {
        let s = LinkSession(channel: d, requestTimeout: 1)
        await s.start()
        return s
    }

    func at(_ lat: Double, _ lon: Double) -> PlaceCoordinate { PlaceCoordinate(lat: lat, lon: lon)! }

    func place(_ name: String?, _ lat: Double, _ lon: Double, _ source: ResolvedPlace.Source = .link,
               note: String? = nil) -> PlaceResolution {
        .found(ResolvedPlace(name: name, coordinate: at(lat, lon), source: source, note: note))
    }

    // MARK: The store

    func testSharedItemIsResolvedAndQueued() throws {
        let store = try DestinationStore(dir: dir)
        let item = try store.add(raw: "  Tower Bridge\nhttps://maps.app.goo.gl/AbC123 \n", now: t0)
        XCTAssertEqual(item.state, .shared)
        XCTAssertEqual(item.raw, "Tower Bridge\nhttps://maps.app.goo.gl/AbC123")
        XCTAssertEqual(item.title, "Tower Bridge")
        XCTAssertTrue(item.isOpen)
        XCTAssertNil(store.queued())

        let queued = try store.apply(place("Tower Bridge", 51.5054564, -0.0753565), to: item.id, now: t0 + 1)
        XCTAssertEqual(queued?.state, .queued)
        XCTAssertEqual(queued?.lat, 515_054_564)
        XCTAssertEqual(queued?.lon, -753_565)
        XCTAssertEqual(queued?.name, "Tower Bridge")
        XCTAssertEqual(queued?.source, .link)
        XCTAssertEqual(store.queued()?.id, item.id)
        // a second instance on the same folder (the app after the extension) sees it
        XCTAssertEqual(try DestinationStore(dir: dir).items(), [queued!])
        XCTAssertThrowsError(try store.add(raw: " \n ")) { XCTAssertEqual($0 as? DestinationStoreError, .empty) }
        XCTAssertThrowsError(try store.add(raw: String(repeating: "x", count: 9000))) {
            XCTAssertEqual($0 as? DestinationStoreError, .tooLong)
        }
        XCTAssertNil(try store.apply(place("x", 1, 2), to: "missing"))
    }

    func testOnlyOnePlaceWaitsAtATime() throws {
        let store = try DestinationStore(dir: dir)
        let a = try store.add(raw: "geo:51.5055,-0.0754", now: t0)
        let b = try store.add(raw: "geo:48.8584,2.2945", now: t0 + 10)
        try store.apply(place("Tower Bridge", 51.5055, -0.0754), to: a.id, now: t0 + 1)
        try store.apply(place("Eiffel Tower", 48.8584, 2.2945), to: b.id, now: t0 + 11)
        // the newer place took the queue; the older one is kept, not lost
        XCTAssertEqual(store.queued()?.id, b.id)
        XCTAssertEqual(store.item(a.id)?.state, .kept)
        // "Send again" on the older one swaps them
        try store.queue(a.id, now: t0 + 20)
        XCTAssertEqual(store.queued()?.id, a.id)
        XCTAssertEqual(store.item(b.id)?.state, .kept)
        // cancelling takes it out of the queue and keeps it in the list
        try store.cancel(a.id, now: t0 + 30)
        XCTAssertNil(store.queued())
        XCTAssertEqual(store.item(a.id)?.state, .kept)
        XCTAssertEqual(store.items().count, 2)
        // an entry without a position cannot be queued
        let c = try store.add(raw: "Somewhere", now: t0 + 40)
        XCTAssertNil(try store.queue(c.id))
        XCTAssertNil(store.queued())
        store.remove(a.id)
        XCTAssertEqual(store.items().map(\.id), [b.id, c.id])
    }

    func testLookedUpPlacesWaitForTheRider() throws {
        let store = try DestinationStore(dir: dir)
        let item = try store.add(raw: "10 Downing Street, London", now: t0)
        let r = try store.apply(place("10 Downing Street, London", 51.5034, -0.1276, .geocoder,
                                      note: "Looked up by name. Check it before sending."), to: item.id, now: t0 + 1)
        XCTAssertEqual(r?.state, .confirm)
        XCTAssertEqual(r?.note, "Looked up by name. Check it before sending.")
        XCTAssertNil(store.queued())
        XCTAssertEqual(NavText.itemState(r!, connected: true), "Looked up by name. Check it before sending.")
        // the rider's "Send"
        let q = try store.queue(item.id, now: t0 + 2)
        XCTAssertEqual(q?.state, .queued)
        XCTAssertNil(q?.note)
        XCTAssertEqual(NavText.itemState(q!, connected: false), "Waiting for the C706 to connect")
        XCTAssertEqual(NavText.itemState(q!, connected: true), "Sending to the C706")
    }

    func testNotFoundIsKeptForARetry() throws {
        let store = try DestinationStore(dir: dir)
        let item = try store.add(raw: "https://maps.app.goo.gl/Off", now: t0)
        let r = try store.apply(.notFound("The link could not be loaded: this phone is offline."), to: item.id, now: t0 + 1)
        XCTAssertEqual(r?.state, .unresolved)
        XCTAssertEqual(r?.raw, "https://maps.app.goo.gl/Off")
        XCTAssertEqual(NavText.itemState(r!, connected: true), "The link could not be loaded: this phone is offline.")
        XCTAssertTrue(r!.isOpen)
        try store.retry(item.id, now: t0 + 2)
        XCTAssertEqual(store.item(item.id)?.state, .shared)
        XCTAssertNil(store.item(item.id)?.note)
        XCTAssertEqual(store.item(item.id)?.title, "https://maps.app.goo.gl/Off")
    }

    func testHistoryIsPrunedOpenEntriesAreNot() throws {
        let store = try DestinationStore(dir: dir)
        for i in 0..<(DestinationStore.maxHistory + 5) {
            let it = try store.add(raw: "geo:51.\(1000 + i),-0.1", now: t0 + Double(i))
            try store.apply(place("Place \(i)", 51.0 + Double(i) / 100, -0.1), to: it.id, now: t0 + Double(i))
            try store.cancel(it.id, now: t0 + Double(i))
        }
        let open = try store.add(raw: "Somewhere unknown", now: t0 - 1000)
        store.prune()
        let left = store.items()
        XCTAssertEqual(left.filter { !$0.isOpen }.count, DestinationStore.maxHistory)
        XCTAssertNotNil(left.first { $0.id == open.id })
        XCTAssertNil(left.first { $0.name == "Place 0" })
        XCTAssertNotNil(left.first { $0.name == "Place \(DestinationStore.maxHistory + 4)" })
    }

    // MARK: The run on a connection

    func testQueuedPlaceIsSentOnceOnConnection() async throws {
        let store = try DestinationStore(dir: dir)
        let item = try store.add(raw: "Tottenham Hale station\nhttps://maps.app.goo.gl/x", now: t0)
        try store.apply(place("Tottenham Hale station", 51.5883, -0.06), to: item.id, now: t0)
        let d = NavDevice()
        d.recent = [CBOR.object([("lat", 515_362_000), ("lon", -392_000), ("name", "Victoria Park, Hackney"),
                                 ("t", 1_798_366_800)])]
        let sentAt = t0 + 60
        let sync = DestinationSync(store: store, now: { sentAt })
        let s = await session(d)
        let r = await sync.run(s)
        XCTAssertNil(r.problem)
        XCTAssertFalse(r.unsupported)
        XCTAssertEqual(r.sent, item.id)
        XCTAssertEqual(r.status, NavStatus(state: "searching", name: "Tottenham Hale station", percent: 0))
        XCTAssertEqual(r.recent, [NavPlace(lat: 515_362_000, lon: -392_000, name: "Victoria Park, Hackney",
                                           time: 1_798_366_800)])
        // the request as link-protocol.md 3.10 shows it: integers, the name, no `go`
        XCTAssertEqual(d.gotos.count, 1)
        XCTAssertEqual(d.gotos[0]["lat"], .int(515_883_000))
        XCTAssertEqual(d.gotos[0]["lon"], .int(-600_000))
        XCTAssertEqual(d.gotos[0]["name"], "Tottenham Hale station")
        XCTAssertNil(d.gotos[0]["go"])
        let sentItem = store.item(item.id)
        XCTAssertEqual(sentItem?.state, .sent)
        XCTAssertEqual(sentItem?.sent, t0 + 60)
        XCTAssertEqual(NavText.itemState(sentItem!, connected: true), "Sent to the C706")
        // the device's recents are kept for the list while it is away
        XCTAssertEqual(store.deviceRecent(), r.recent)

        // the next connection sends nothing again
        let d2 = NavDevice()
        let r2 = await sync.run(await session(d2))
        XCTAssertNil(r2.sent)
        XCTAssertEqual(d2.gotos.count, 0)
        XCTAssertEqual(r2.status?.kind, .idle)
        XCTAssertEqual(store.deviceRecent(), [])
    }

    func testFirmwareWithoutDestinationsKeepsThePlaceQueued() async throws {
        let store = try DestinationStore(dir: dir)
        let item = try store.add(raw: "geo:51.5055,-0.0754", now: t0)
        try store.apply(place("Tower Bridge", 51.5055, -0.0754), to: item.id, now: t0)
        let d = NavDevice()
        d.features = ["rides", "routes"]
        let sync = DestinationSync(store: store)
        let r = await sync.run(await session(d))
        XCTAssertTrue(r.unsupported)
        XCTAssertNil(r.status)
        XCTAssertNil(r.sent)
        XCTAssertFalse(d.sent.contains { ($0["op"]?.stringValue ?? "").hasPrefix("nav.") })
        XCTAssertEqual(store.item(item.id)?.state, .queued)
        XCTAssertEqual(store.item(item.id)?.note, DestinationSync.unsupported)
        // after a firmware update the same place goes out
        let d2 = NavDevice()
        let r2 = await sync.run(await session(d2))
        XCTAssertEqual(r2.sent, item.id)
        XCTAssertNil(store.item(item.id)?.note)
    }

    func testBusyKeepsItQueuedAndBadRequestEndsIt() async throws {
        let store = try DestinationStore(dir: dir)
        let item = try store.add(raw: "geo:51.5055,-0.0754", now: t0)
        try store.apply(place("Tower Bridge", 51.5055, -0.0754), to: item.id, now: t0)
        let d = NavDevice()
        d.refuse = "busy"
        let sync = DestinationSync(store: store)
        let s = await session(d)
        let r = await sync.run(s)
        XCTAssertEqual(r.problem, DestinationSync.busy)
        XCTAssertNil(r.sent)
        XCTAssertEqual(r.status?.kind, .idle)                       // the state is still read
        XCTAssertEqual(store.item(item.id)?.state, .queued)
        XCTAssertEqual(store.item(item.id)?.note, DestinationSync.busy)
        // the import finished: the next run sends it
        d.refuse = nil
        let r2 = await sync.run(s)
        XCTAssertEqual(r2.sent, item.id)
        XCTAssertEqual(store.item(item.id)?.state, .sent)

        let other = try store.add(raw: "geo:48.8584,2.2945", now: t0 + 5)
        try store.apply(place("Eiffel Tower", 48.8584, 2.2945), to: other.id, now: t0 + 5)
        d.refuse = "bad request"
        let r3 = await sync.run(s)
        XCTAssertNil(r3.sent)
        XCTAssertEqual(store.item(other.id)?.state, .kept)
        XCTAssertEqual(store.item(other.id)?.note, "The C706 refused the place (bad request).")
        XCTAssertNil(store.queued())
    }

    func testDroppedLinkLeavesThePlaceQueued() async throws {
        let store = try DestinationStore(dir: dir)
        let item = try store.add(raw: "geo:51.5055,-0.0754", now: t0)
        try store.apply(place("Tower Bridge", 51.5055, -0.0754), to: item.id, now: t0)
        let d = NavDevice()
        d.silent = ["nav.goto"]
        let sync = DestinationSync(store: store)
        let r = await sync.run(await session(d))
        XCTAssertEqual(r.problem, "The C706 did not answer in time.")
        XCTAssertEqual(store.item(item.id)?.state, .queued)
        XCTAssertNil(store.item(item.id)?.sent)
    }

    func testARunDuringARunGoesRoundAgain() async throws {
        let store = try DestinationStore(dir: dir)
        let a = try store.add(raw: "geo:51.5055,-0.0754", now: t0)
        try store.apply(place("Tower Bridge", 51.5055, -0.0754), to: a.id, now: t0)
        let d = NavDevice()
        let sync = DestinationSync(store: store)
        let s = await session(d)
        async let first = sync.run(s)
        async let second = sync.run(s)
        let reports = await [first, second]
        // whichever did the work, the place went once (the other stood
        // aside, or ran afterwards and found nothing waiting)
        XCTAssertLessThanOrEqual(reports.filter(\.skipped).count, 1)
        XCTAssertEqual(reports.compactMap(\.sent), [a.id])
        XCTAssertEqual(d.gotos.count, 1)
        XCTAssertEqual(store.item(a.id)?.state, .sent)
    }

    func testCancelOnTheDevice() async throws {
        let store = try DestinationStore(dir: dir)
        let d = NavDevice()
        d.nav = [("nav", "preview"), ("name", "Tower Bridge"), ("dist", 7812)]
        let sync = DestinationSync(store: store)
        let s = await session(d)
        _ = try await s.hello()
        let after = try await sync.cancel(s)
        XCTAssertEqual(after.kind, .idle)
        XCTAssertEqual(d.sent.filter { $0["op"] == "nav.cancel" }.count, 1)
    }

    // MARK: States in words

    func testStatesInPlainWords() {
        func s(_ st: NavStatus) -> NavSummary { NavText.summary(st) }
        XCTAssertEqual(s(NavStatus(state: "idle")), NavSummary(title: "No destination on the C706", canCancel: false))
        XCTAssertEqual(s(NavStatus(state: "waiting", name: "Kew Gardens")).title, "Waiting for GPS")
        XCTAssertEqual(s(NavStatus(state: "searching", name: "Kew Gardens", percent: 40)).title, "Finding a route (40 %)")
        XCTAssertEqual(s(NavStatus(state: "searching", name: "Kew Gardens")).title, "Finding a route")
        let preview = s(NavStatus(state: "preview", name: "Kew Gardens", distance: 7812))
        XCTAssertEqual(preview.title, "Route ready: 7.8 km")
        XCTAssertEqual(preview.detail, "Check the C706: Go or Cancel. To Kew Gardens.")
        XCTAssertTrue(preview.canCancel)
        let line = s(NavStatus(state: "preview", name: "Kew Gardens", distance: 950, line: true))
        XCTAssertEqual(line.title, "Straight line ready: 950 m")
        XCTAssertEqual(line.detail?.hasPrefix("Check the C706: Go or Cancel."), true)
        let failed = s(NavStatus(state: "failed", name: "Romford station", error: "too long"))
        XCTAssertEqual(failed.title, "No route to Romford station")
        XCTAssertEqual(failed.detail, "The route is too long for the C706 to work out. The C706 offers a straight line instead, or Cancel.")
        XCTAssertEqual(s(NavStatus(state: "following", name: "Kew Gardens", left: 7812)).title,
                       "Following the route to Kew Gardens, 7.8 km to go")
        XCTAssertEqual(s(NavStatus(state: "following", name: "Kew Gardens")).title, "Following the route to Kew Gardens")
        XCTAssertEqual(s(NavStatus(state: "crow", name: "Start", left: 120_400)).title, "Straight line to Start, 120 km to go")
        XCTAssertEqual(s(NavStatus(state: "following")).title, "Following the route to the destination")
        // a state added later is shown as the device's word, and can be cancelled
        XCTAssertEqual(s(NavStatus(state: "paused", name: "Kew Gardens")),
                       NavSummary(title: "The C706 reports \"paused\"", detail: "Kew Gardens", canCancel: true))
    }

    func testEveryDocumentedReasonHasItsOwnWords() {
        // link-protocol.md 3.10: the fixed set of `err` values
        let documented = ["too long", "no way", "no road", "hotspot", "wifi", "memory", "busy", "data", "failed"]
        let texts = documented.map { NavText.reason($0) }
        XCTAssertEqual(Set(texts).count, documented.count)
        for t in texts {
            XCTAssertFalse(t.contains("gave the reason"), t)
            XCTAssertTrue(t.hasSuffix("."), t)
        }
        XCTAssertEqual(NavText.reason("hotspot"), "The C706's Wi-Fi hotspot is on. Turn the hotspot off to find a route.")
        XCTAssertEqual(NavText.reason("no way"), "There is no way there on roads and paths open to bicycles.")
        XCTAssertEqual(NavText.reason(nil), NavText.reason("failed"))
        // a reason added later is passed on as text
        XCTAssertEqual(NavText.reason("tunnel"), "The C706 gave the reason \"tunnel\".")
        XCTAssertEqual(NavText.distance(0), "0 m")
        XCTAssertEqual(NavText.distance(999), "999 m")
        XCTAssertEqual(NavText.distance(1000), "1.0 km")
        XCTAssertEqual(NavText.distance(12_340), "12.3 km")
        XCTAssertEqual(NavText.distance(250_600), "251 km")
    }

    // MARK: Recent

    func testRecentMergesTheDevicesListWithThePhones() throws {
        let store = try DestinationStore(dir: dir)
        func sent(_ name: String, _ lat: Double, _ lon: Double, at t: Double, state: DestinationItem.State = .sent) throws -> String {
            let it = try store.add(raw: "geo:\(lat),\(lon)", now: t0 + t)
            var q = try store.apply(place(name, lat, lon), to: it.id, now: t0 + t)!
            q.state = state
            q.sent = state == .sent ? t0 + t : nil
            try store.update(q)
            return it.id
        }
        // sent and ridden: also in the device's list (40 m away: the same place)
        let hale = try sent("Tottenham Hale station", 51.5883, -0.06, at: 100)
        // sent, never started on the device
        let kew = try sent("Kew Gardens", 51.4787, -0.2955, at: 300)
        // the same place sent twice: one row, the newer
        _ = try sent("Kew Gardens (old)", 51.4788, -0.2956, at: 50)
        // cancelled before it went out
        let cutty = try sent("Cutty Sark", 51.4828, -0.0096, at: 200, state: .kept)
        // not history: still waiting, or without a position
        _ = try store.add(raw: "Somewhere", now: t0 + 400)
        let device = [
            NavPlace(lat: 515_886_000, lon: -602_000, name: "Tottenham Hale station", time: Int64(t0.timeIntervalSince1970) + 500),
            NavPlace(lat: 515_362_000, lon: -392_000, name: "Victoria Park, Hackney", time: Int64(t0.timeIntervalSince1970) + 250),
            NavPlace(lat: 514_000_000, lon: -1_000_000, name: "", time: 0),
        ]
        let rows = RecentDestinations.merge(device: device, phone: store.items())
        XCTAssertEqual(rows.map(\.name), ["Tottenham Hale station", "Kew Gardens", "Victoria Park, Hackney", "Cutty Sark",
                                          "Map point"])
        XCTAssertEqual(rows.map(\.onDevice), [true, false, true, false, true])
        XCTAssertEqual(rows.map(\.itemID), [hale, kew, nil, cutty, nil])
        // the device's row keeps the device's position and time
        XCTAssertEqual(rows[0].lat, 515_886_000)
        XCTAssertEqual(rows[0].when, t0 + 500)
        XCTAssertNil(rows[4].when)
        XCTAssertEqual(Set(rows.map(\.id)).count, rows.count)
        // nothing from the device (never connected): the phone's own, newest first
        XCTAssertEqual(RecentDestinations.merge(device: [], phone: store.items()).map(\.name),
                       ["Kew Gardens", "Cutty Sark", "Tottenham Hale station"])
        XCTAssertEqual(RecentDestinations.merge(device: device, phone: store.items(), limit: 2).count, 2)
        XCTAssertEqual(RecentDestinations.merge(device: [], phone: []), [])
    }

    func testSendAgainFromADeviceRow() throws {
        let store = try DestinationStore(dir: dir)
        let waiting = try store.add(raw: "geo:48.8584,2.2945", now: t0)
        try store.apply(place("Eiffel Tower", 48.8584, 2.2945), to: waiting.id, now: t0)
        let again = try store.addQueued(name: "Victoria Park, Hackney", lat: 515_362_000, lon: -392_000, now: t0 + 5)
        XCTAssertEqual(again.state, .queued)
        XCTAssertEqual(again.title, "Victoria Park, Hackney")
        XCTAssertEqual(store.queued()?.id, again.id)
        XCTAssertEqual(store.item(waiting.id)?.state, .kept)
        // without a name the position is the title
        let bare = try store.addQueued(name: nil, lat: 515_055_000, lon: -754_000, now: t0 + 6)
        XCTAssertEqual(bare.title, "51.50550, -0.07540")
        XCTAssertNil(bare.name)
    }
}
