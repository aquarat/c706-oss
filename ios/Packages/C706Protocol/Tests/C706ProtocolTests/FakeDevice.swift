// SPDX-License-Identifier: GPL-3.0-or-later
//
// An in-process device that speaks the link protocol well enough to test the
// client engine, with switches for the faults the engine must survive.
import Foundation
@testable import C706Protocol

final class FakeDevice: LinkChannel, @unchecked Sendable {
    let kind: LinkKind
    let incoming: AsyncStream<(LinkChan, Data)>
    private let sink: AsyncStream<(LinkChan, Data)>.Continuation
    private let lock = NSLock()

    var rides: [(id: String, data: Data, synced: Bool)] = []
    var frame = 182
    var window = 16
    var pageSize = 2
    var proto = 0
    var key = LinkAuth.developmentKey
    var badDeviceMAC = false
    var silentOps: Set<String> = []
    /// Drop the chunk with this seq once (a gap).
    var dropSeqOnce: UInt16?
    /// Flip a payload byte in the first transfer (CRC mismatch once).
    var corruptOnce = false
    /// Abort the transfer with this reason after this many chunks.
    var abortAfter: (Int, String)?
    /// End the link after this many chunks.
    var disconnectAfter: Int?
    // Ride types ("Changed rides", 3.5).
    /// The `type` of a ride's row, by ride id; none for older files.
    var types: [String: String] = [:]
    /// Rides rewritten after an acknowledgement (`changed: true` in the row).
    var changedRides: Set<String> = []
    /// After this many chunks of a transfer, the rider changes the ride's
    /// type on the device: the file gets these bytes and type, the transfer
    /// ends with ABORT `changed`, and `ride_changed` is sent (once).
    var retypeDuringTransfer: (after: Int, type: String, data: Data)?
    /// The `profile.get` result map; nil: firmware without the op.
    var profile: CBOR?

    // Routes (FakeDevice+Routes.swift).
    var routes: [(id: String, name: String, sha: Data)] = []
    var partials: [Data: Data] = [:]
    var upload: (xfer: UInt8, name: String, size: Int, sha: Data, seq: UInt16, stopped: Bool, since: Int)?
    var uploadWindow = 32
    /// Abort the upload with this reason when this many chunks arrived (once).
    var uploadAbortAfter: (Int, String)?
    /// End the link when this many upload chunks arrived (once).
    var uploadDisconnectAfter: Int?
    /// Send no device acks (the client's credit wait times out).
    var withholdAcks = false
    /// route.job answers "converting" this many times before "done".
    var convertPolls = 2
    var job: CBOR = CBOR.object([("state", "idle")])
    // Destinations (FakeDevice+Nav.swift).
    var features: [CBOR] = ["rides", "logs", "mint"]
    var nav: CBOR = CBOR.object([("nav", "idle")])
    var navRecent: [CBOR] = []
    var navPageSize = 2
    var navBusy = false

    private(set) var uploadChunks = 0
    var putOffsets: [Int] = []

    private(set) var sent: [CBOR] = []
    private(set) var acks: [(UInt8, UInt16)] = []
    private var nonce: [UInt8]?
    private var xferCounter: UInt8 = 0
    private var authenticated = false
    private(set) var closed = false

    init(kind: LinkKind = .ble) {
        self.kind = kind
        (incoming, sink) = AsyncStream<(LinkChan, Data)>.makeStream()
        authenticated = kind == .ble
    }

    func emit(_ chan: LinkChan, _ frame: Data) { sink.yield((chan, frame)) }

    var polls = 0
    var currentXfer: UInt8 { xferCounter }
    func nextXfer() { xferCounter = xferCounter == 255 ? 1 : xferCounter + 1 }
    func uploadChunksInc() { uploadChunks += 1 }

    func endLink() {
        closed = true
        sink.finish()
    }

    func event(_ m: CBOR) { emit(.status, m.encoded()) }

    /// The rider changes a finished ride's type on the device: the same id
    /// and size, other bytes; `changed` when it had been acknowledged; the
    /// event `ride_changed`.
    func retype(_ id: String, to type: String, data: Data, event sendEvent: Bool = true) {
        lock.withLock { retypeLocked(id, to: type, data: data) }
        if sendEvent { event(.object([("evt", "ride_changed"), ("ride", .text(id)), ("size", .int(data.count)),
                                      ("type", .text(type))])) }
    }

    private func retypeLocked(_ id: String, to type: String, data: Data) {
        guard let i = rides.firstIndex(where: { $0.id == id }) else { return }
        precondition(rides[i].data.count == data.count, "a changed ride keeps its size")
        rides[i].data = data
        types[id] = type
        if rides[i].synced { changedRides.insert(id) }
    }

    func close() async {
        closed = true
        sink.finish()
    }

    var requests: [CBOR] { lock.withLock { sent } }

    func send(_ chan: LinkChan, _ frame: Data, withResponse: Bool) async throws {
        guard !closed else { throw LinkError.disconnected }
        if chan == .bulk {
            lock.withLock { bulkIn(frame) }
            return
        }
        guard chan == .ctrl else { return }
        let m = try CBOR.decode(frame)
        lock.withLock { sent.append(m) }
        let op = m["op"]?.stringValue ?? ""
        if op == "ack" {
            lock.withLock { acks.append((UInt8(m["xfer"]!.intValue!), UInt16(m["seq"]!.intValue!))) }
            return
        }
        guard let id = m["id"]?.intValue else { return }
        if silentOps.contains(op) { return }
        func ok(_ results: [(String, CBOR)] = []) {
            let head: [(String, CBOR)] = [("id", .int(id)), ("ok", .bool(true))]
            emit(.ctrl, CBOR.object(head + results).encoded())
        }
        func fail(_ err: String) {
            emit(.ctrl, CBOR.object([("id", .int(id)), ("ok", false), ("err", .text(err))]).encoded())
        }
        if !authenticated && !["info", "auth.challenge", "auth.prove"].contains(op) {
            return fail("unauthorized")
        }
        switch op {
        case "info":
            ok([("proto", .int(proto)), ("fw", "0.1.0"), ("board", "sim"), ("dev", "sim"), ("bat", 80),
                ("free_kb", nil), ("frame", .int(self.frame)), ("rec", "stopped"), ("auth", .bool(authenticated)),
                ("time", nil), ("feat", .array(features))])
        case "time.set":
            ok()
        case "status":
            ok([("rec", "stopped"), ("rides", .int(rides.count)),
                ("unsynced", .int(rides.filter { !$0.synced }.count)), ("free_kb", nil), ("bat", nil)])
        case "ride.list":
            let unsynced = m["unsynced"]?.boolValue ?? false
            let rows = rides.filter { !unsynced || !$0.synced }
            let offset = m["offset"]?.intValue ?? 0
            let page = Array(rows.dropFirst(offset).prefix(pageSize))
            var res: [(String, CBOR)] = [("rides", .array(page.map { r in
                var row: [(String, CBOR)] = [("id", .text(r.id)), ("start", 1_798_452_300), ("dur", 3600),
                                             ("dist", 30000), ("size", .int(r.data.count)), ("synced", .bool(r.synced))]
                if let t = types[r.id] { row.append(("type", .text(t))) }
                if changedRides.contains(r.id) { row.append(("changed", true)) }
                return CBOR.object(row)
            }))]
            if offset + page.count < rows.count { res.append(("next", .int(offset + page.count))) }
            ok(res)
        case "ride.get":
            guard let rid = m["ride"]?.stringValue, let r = rides.first(where: { $0.id == rid }) else {
                return fail("not found")
            }
            let offset = m["offset"]?.intValue ?? 0
            if offset > r.data.count { return fail("bad offset") }
            xferCounter = xferCounter == 255 ? 1 : xferCounter + 1
            let x = xferCounter
            ok([("xfer", .int(Int(x))), ("size", .int(r.data.count)),
                ("crc32", .unsigned(UInt64(CRC32.checksum(r.data)))), ("offset", .int(offset)), ("win", .int(window))])
            sendChunks(Data(r.data[offset...]), xfer: x, ride: rid)
        case "ride.ack":
            guard let rid = m["ride"]?.stringValue, let i = rides.firstIndex(where: { $0.id == rid }) else {
                return fail("not found")
            }
            if let c = m["crc32"]?.uintValue, UInt32(c) != CRC32.checksum(rides[i].data) { return fail("crc mismatch") }
            rides[i].synced = true
            // only an acknowledgement of the file as it is now clears `changed`
            if m["crc32"] != nil { changedRides.remove(rid) }
            ok()
        case "profile.get":
            guard let p = profile else { return fail("unknown op") }
            ok(p.mapValue?.map { ($0.key, $0.value) } ?? [])
        case "xfer.cancel":
            ok()
        case "auth.challenge":
            let n = LinkAuth.randomBytes(16)
            nonce = n
            ok([("nonce", .bytes(Data(n))), ("dev", "sim")])
        case "auth.prove":
            guard let n = nonce else { return fail("no challenge") }
            nonce = nil
            let cn = Array(m["cnonce"]!.bytesValue!)
            guard Array(m["kid"]!.bytesValue!) == LinkAuth.kid(of: key) else { return fail("unknown key") }
            guard Array(m["mac"]!.bytesValue!) == LinkAuth.clientMAC(key: key, nonce: n, cnonce: cn) else {
                return fail("bad mac")
            }
            authenticated = true
            var mac = LinkAuth.deviceMAC(key: key, nonce: n, cnonce: cn)
            if badDeviceMAC { mac[0] ^= 1 }
            ok([("mac", .bytes(Data(mac)))])
        default:
            if let r = routeOp(op, m) {
                switch r {
                case .success(let results): ok(results)
                case .failure(let e): fail(e.err)
                }
            } else {
                fail("unknown op")
            }
        }
    }

    private func sendChunks(_ body: Data, xfer: UInt8, ride: String? = nil) {
        let size = frame - Link.chunkHeader
        var seq: UInt16 = 0
        var p = body.startIndex
        var count = 0
        repeat {
            let end = min(p + size, body.endIndex)
            var payload = Data(body[p..<end])
            let last = end == body.endIndex
            if corruptOnce && !payload.isEmpty {
                corruptOnce = false
                payload[payload.startIndex] ^= 0xFF
            }
            if let ride, let r = retypeDuringTransfer, count == r.after {
                retypeDuringTransfer = nil
                retypeLocked(ride, to: r.type, data: r.data)
                emit(.status, CBOR.object([("evt", "ride_changed"), ("ride", .text(ride)), ("size", .int(r.data.count)),
                                           ("type", .text(r.type))]).encoded())
                emit(.bulk, BulkChunk(seq: seq, flags: 0x03, xfer: xfer, payload: Data("changed".utf8)).encoded())
                return
            }
            if let (n, reason) = abortAfter, count == n {
                abortAfter = nil
                emit(.bulk, BulkChunk(seq: seq, flags: 0x03, xfer: xfer, payload: Data(reason.utf8)).encoded())
                return
            }
            if let n = disconnectAfter, count == n {
                sink.finish()
                closed = true
                return
            }
            if dropSeqOnce == seq {
                dropSeqOnce = nil
            } else {
                emit(.bulk, BulkChunk(seq: seq, flags: last ? Link.flagLast : 0, xfer: xfer, payload: payload).encoded())
            }
            seq &+= 1
            count += 1
            p = end
        } while p < body.endIndex
        if body.isEmpty { return }
    }
}

func sampleFIT(_ n: Int, seed: UInt8 = 7) -> Data {
    Data((0..<n).map { UInt8(truncatingIfNeeded: $0 &* 31 &+ Int(seed)) })
}
