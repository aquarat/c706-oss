// SPDX-License-Identifier: GPL-3.0-or-later
//
// The client side of the link protocol over any transport: one request with
// an id outstanding at a time, per-request deadlines (rowing D83: never wait
// for ever on a link that only looks connected), bulk transfers with credit
// acks, gap recovery and resume, events, and the TCP authentication.
import Foundation

public enum LinkKind: String, Sendable {
    case ble
    case tcp
}

/// One connected link: BLE (CoreBluetooth) or TCP. Frames are whole protocol
/// frames; the TCP channel adds and strips the record header.
public protocol LinkChannel: Sendable {
    var kind: LinkKind { get }
    /// Sends one frame. `withResponse` asks BLE for a Write Request (used for
    /// requests with an id); otherwise a Write Command. TCP ignores it.
    func send(_ chan: LinkChan, _ frame: Data, withResponse: Bool) async throws
    /// Incoming frames, in order. Finishes when the link drops. One consumer.
    var incoming: AsyncStream<(LinkChan, Data)> { get }
    func close() async
}

public actor LinkSession {
    public let channel: LinkChannel
    public nonisolated let events: AsyncStream<LinkEvent>
    private let eventSink: AsyncStream<LinkEvent>.Continuation
    public private(set) var info: DeviceInfo?
    public private(set) var isClosed = false

    let requestTimeout: Double
    let transferIdleTimeout: Double
    let ackRepeat: Double

    private var nextID: UInt16 = 1
    private var busy = false
    private var waiters: [CheckedContinuation<Void, Never>] = []
    private var pending: Pending?
    private var transfer: Transfer?
    private var upload: Upload?
    private var readerTask: Task<Void, Never>?
    private var writerTask: Task<Void, Never>?
    /// Outgoing control frames, written one after another by a single task so
    /// requests and acks keep their order.
    private let outbox: AsyncStream<Outgoing>
    private let outSink: AsyncStream<Outgoing>.Continuation

    struct Outgoing: Sendable {
        let frame: Data
        let withResponse: Bool
        let id: UInt16?
    }

    struct Pending {
        let id: UInt16
        let request: ControlRequest
        let prefix: Data
        let cont: CheckedContinuation<ControlResponse, Error>
    }

    /// A route upload in progress (section 7.1): chunks sent, the latest
    /// chunk the device acknowledged, and the task waiting for credit.
    struct Upload {
        let xfer: UInt8
        var sent = 0
        var acked = -1
        var aborted: String?
        var timedOut = false
        var waiter: CheckedContinuation<Void, Never>?
    }

    struct Transfer {
        var receiver: BulkReceiver
        var cont: CheckedContinuation<Data, Error>?
        var outcome: Result<Data, Error>?
        var lastChunk: ContinuousClock.Instant
        var lastAckSent: ContinuousClock.Instant
        var progress: (@Sendable (Int, Int) -> Void)?
        var watchdog: Task<Void, Never>?
    }

    public init(channel: LinkChannel, requestTimeout: Double = 10, transferIdleTimeout: Double = 15,
                ackRepeat: Double = 1) {
        self.channel = channel
        self.requestTimeout = requestTimeout
        self.transferIdleTimeout = transferIdleTimeout
        self.ackRepeat = ackRepeat
        (events, eventSink) = AsyncStream<LinkEvent>.makeStream(bufferingPolicy: .bufferingNewest(32))
        (outbox, outSink) = AsyncStream<Outgoing>.makeStream()
    }

    /// Starts reading and writing frames. Call once, before the first request.
    public func start() {
        guard readerTask == nil else { return }
        let stream = channel.incoming
        readerTask = Task { [weak self] in
            for await (chan, frame) in stream {
                guard let self else { return }
                await self.handle(chan, frame)
            }
            await self?.linkEnded()
        }
        let ch = channel
        let out = outbox
        writerTask = Task { [weak self] in
            for await o in out {
                do {
                    try await ch.send(.ctrl, o.frame, withResponse: o.withResponse)
                } catch {
                    if let id = o.id { await self?.failPending(id, error) }
                }
            }
        }
    }

    public func close() async {
        await channel.close()
        linkEnded()
    }

    // MARK: Incoming

    private func handle(_ chan: LinkChan, _ frame: Data) {
        switch chan {
        case .ctrl: handleCtrl(frame)
        case .bulk: handleBulk(frame)
        case .status: if let e = LinkEvent(frame) { eventSink.yield(e) }
        }
    }

    private func handleCtrl(_ frame: Data) {
        // A device ack of an upload: {"op": "ack", "xfer", "seq"}, no id.
        if upload != nil, let v = try? CBOR.decode(frame), v["id"] == nil, v["op"]?.stringValue == "ack" {
            deviceAck(v)
            return
        }
        guard let p = pending else { return }
        let resp: ControlResponse
        do {
            resp = try ControlResponse(parsing: frame)
        } catch {
            return
        }
        // id 0 answers a request the device could not parse.
        guard resp.id == Int(p.id) || (resp.id == 0 && !resp.ok) else { return }
        pending = nil
        if resp.ok && p.request.startsTransfer {
            // Install the receiver before the next frame is read: the first
            // chunks follow the response immediately.
            do {
                let start = try TransferStart(resp.body)
                let now = ContinuousClock.now
                transfer?.watchdog?.cancel()
                transfer = Transfer(receiver: try BulkReceiver(start: start, prefix: p.prefix),
                                    cont: nil, outcome: nil, lastChunk: now, lastAckSent: now)
                startWatchdog()
            } catch {
                p.cont.resume(throwing: error)
                return
            }
        }
        if resp.ok {
            p.cont.resume(returning: resp)
        } else {
            p.cont.resume(throwing: LinkError.device(resp.err ?? "unknown"))
        }
    }

    private func handleBulk(_ frame: Data) {
        if let u = upload, let c = try? BulkChunk(parsing: frame), c.xfer == u.xfer, c.isAbort {
            upload?.aborted = String(decoding: c.payload, as: UTF8.self)
            wakeUpload()
            return
        }
        guard var t = transfer, t.outcome == nil, let chunk = try? BulkChunk(parsing: frame) else { return }
        let step = t.receiver.consume(chunk)
        if step == .stale { return }
        t.lastChunk = ContinuousClock.now
        transfer = t
        switch step {
        case .stale: return
        case .progress(let ack):
            t.progress?(t.receiver.received, t.receiver.start.size)
            if let ack { sendAck(xfer: t.receiver.start.xfer, seq: ack) }
        case .done(let data):
            t.progress?(data.count, data.count)
            finishTransfer(.success(data))
        case .gap:
            finishTransfer(.failure(LinkError.transferInterrupted(partial: t.receiver.data, reason: "gap")))
        case .aborted(let reason):
            finishTransfer(.failure(LinkError.transferInterrupted(partial: t.receiver.data, reason: reason)))
        case .corrupt:
            finishTransfer(.failure(LinkError.crcMismatch))
        }
    }

    private func sendAck(xfer: UInt8, seq: UInt16) {
        if transfer != nil { transfer!.lastAckSent = ContinuousClock.now }
        outSink.yield(Outgoing(frame: ControlRequest.ack(xfer: xfer, seq: seq).encoded(id: nil),
                               withResponse: false, id: nil))
    }

    private func finishTransfer(_ outcome: Result<Data, Error>) {
        guard var t = transfer, t.outcome == nil else { return }
        t.watchdog?.cancel()
        t.watchdog = nil
        if let c = t.cont {
            c.resume(with: outcome)
            transfer = nil
        } else {
            t.outcome = outcome
            transfer = t
        }
    }

    private func startWatchdog() {
        let step = min(ackRepeat, 0.25)
        transfer?.watchdog = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: UInt64(step * 1_000_000_000))
                guard let self, !Task.isCancelled else { return }
                await self.watchdogTick()
            }
        }
    }

    private func watchdogTick() {
        guard var t = transfer, t.outcome == nil else { return }
        let now = ContinuousClock.now
        let quiet = now - t.lastChunk
        if quiet > .seconds(transferIdleTimeout) {
            finishTransfer(.failure(LinkError.transferInterrupted(partial: t.receiver.data, reason: "timeout")))
            return
        }
        if quiet > .seconds(ackRepeat), now - t.lastAckSent > .seconds(ackRepeat),
           let seq = t.receiver.repeatAck() {
            transfer = t
            sendAck(xfer: t.receiver.start.xfer, seq: seq)
        }
    }

    private func linkEnded() {
        guard !isClosed else { return }
        isClosed = true
        if let p = pending {
            pending = nil
            p.cont.resume(throwing: LinkError.disconnected)
        }
        if let t = transfer, t.outcome == nil {
            finishTransfer(.failure(LinkError.transferInterrupted(partial: t.receiver.data, reason: "disconnected")))
        }
        wakeUpload()
        eventSink.finish()
        outSink.finish()
        readerTask?.cancel()
        let w = waiters
        waiters = []
        for c in w { c.resume() }
    }

    // MARK: Requests

    private func acquire() async {
        if !busy {
            busy = true
            return
        }
        await withCheckedContinuation { waiters.append($0) }
    }

    private func release() {
        if waiters.isEmpty {
            busy = false
        } else {
            waiters.removeFirst().resume()
        }
    }

    private func expire(_ id: UInt16) {
        guard let p = pending, p.id == id else { return }
        pending = nil
        p.cont.resume(throwing: LinkError.timeout(p.request.op))
    }

    /// Sends one request and waits for its answer; the caller holds the lock.
    private func send(_ r: ControlRequest, prefix: Data = Data(), timeout: Double? = nil) async throws -> ControlResponse {
        guard !isClosed else { throw LinkError.disconnected }
        let id = nextID
        nextID = nextID == UInt16.max ? 1 : nextID + 1
        let frame = r.encoded(id: id)
        let limit = timeout ?? requestTimeout
        let timer = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(limit * 1_000_000_000))
            if Task.isCancelled { return }
            await self?.expire(id)
        }
        defer { timer.cancel() }
        return try await withCheckedThrowingContinuation { cont in
            pending = Pending(id: id, request: r, prefix: prefix, cont: cont)
            outSink.yield(Outgoing(frame: frame, withResponse: true, id: id))
        }
    }

    private func failPending(_ id: UInt16, _ error: Error) {
        guard let p = pending, p.id == id else { return }
        pending = nil
        p.cont.resume(throwing: (error as? LinkError) ?? LinkError.disconnected)
    }

    /// One request; throws LinkError.device(err) when the device says ok: false.
    @discardableResult
    public func request(_ r: ControlRequest, timeout: Double? = nil) async throws -> ControlResponse {
        precondition(!r.startsTransfer, "use fetch for transfer ops")
        await acquire()
        defer { release() }
        return try await send(r, timeout: timeout)
    }

    // MARK: Transfers

    private func awaitTransfer() async throws -> Data {
        guard let t = transfer else { throw LinkError.disconnected }
        if let o = t.outcome {
            transfer = nil
            return try o.get()
        }
        return try await withCheckedThrowingContinuation { cont in
            transfer?.cont = cont
        }
    }

    /// Fetches a whole object with `ride.get`/`logs.get`. `resume` is a prefix
    /// already held (from an interrupted earlier attempt). Gaps are repaired by
    /// cancelling and asking again from the bytes held; a CRC mismatch starts
    /// once more from 0. Throws transferInterrupted (with the bytes so far)
    /// when the link drops or the device aborts.
    public func fetch(_ make: @Sendable (Int?) -> ControlRequest, resume: Data = Data(),
                      progress: (@Sendable (Int, Int) -> Void)? = nil) async throws -> (Data, TransferStart) {
        await acquire()
        defer { release() }
        var held = resume
        var gaps = 0
        var restarts = 0
        while true {
            let req = make(held.isEmpty ? nil : held.count)
            let resp = try await send(req, prefix: held)
            guard let t = transfer else { throw LinkError.malformed("no transfer") }
            let start = t.receiver.start
            transfer?.progress = progress
            progress?(held.count, start.size)
            _ = resp
            do {
                let data = try await awaitTransfer()
                return (data, start)
            } catch LinkError.transferInterrupted(let partial, let reason) where reason == "gap" && gaps < 5 {
                gaps += 1
                held = partial
                _ = try? await send(.xferCancel)
            } catch LinkError.crcMismatch where restarts < 1 {
                restarts += 1
                held = Data()
                _ = try? await send(.xferCancel)
            }
        }
    }

    // MARK: Session steps

    /// `info`; refuses a device whose protocol version this client does not know.
    @discardableResult
    public func hello(frame: Int? = nil) async throws -> DeviceInfo {
        let r = try await request(.info(frame: frame))
        let i = try DeviceInfo(r.body)
        guard i.proto == Link.proto else { throw LinkError.unsupportedProtocol(i.proto) }
        info = i
        return i
    }

    /// The TCP handshake of section 5. Verifies the device's MAC too.
    /// `cnonce` is for test vectors only; normally it is random.
    public func authenticate(key: [UInt8], cnonce fixed: [UInt8]? = nil) async throws {
        await acquire()
        defer { release() }
        let ch = try await send(.authChallenge)
        guard let nonce = ch["nonce"]?.bytesValue, nonce.count == 16 else { throw LinkError.malformed("nonce") }
        let cnonce = fixed ?? LinkAuth.randomBytes(16)
        let mac = LinkAuth.clientMAC(key: key, nonce: Array(nonce), cnonce: cnonce)
        let pr = try await send(.authProve(kid: LinkAuth.kid(of: key), cnonce: cnonce, mac: mac))
        guard let dmac = pr["mac"]?.bytesValue,
              HMACSHA256.equal(Array(dmac), LinkAuth.deviceMAC(key: key, nonce: Array(nonce), cnonce: cnonce)) else {
            throw LinkError.authFailed
        }
    }

    public func setTime(now: Date = Date(), timeZone: TimeZone = .current) async throws {
        try await request(.timeSet(now: now, timeZone: timeZone))
    }

    public func status() async throws -> DeviceStatus {
        try DeviceStatus(try await request(.status).body)
    }

    /// All pages of `ride.list`.
    public func listRides(unsynced: Bool = false) async throws -> [RideRow] {
        var out: [RideRow] = []
        var offset: Int? = nil
        while true {
            let page = try RidePage(try await request(.rideList(offset: offset, unsynced: unsynced ? true : nil)).body)
            out += page.rides
            guard let n = page.next else { return out }
            if let o = offset, n <= o { return out }
            offset = n
        }
    }

    /// A ride's FIT file, with its CRC-32 as the device reported it.
    public func fetchRide(_ id: String, resume: Data = Data(),
                          progress: (@Sendable (Int, Int) -> Void)? = nil) async throws -> (Data, UInt32) {
        let (data, start) = try await fetch({ .rideGet(id, offset: $0) }, resume: resume, progress: progress)
        return (data, start.crc32)
    }

    public func ackRide(_ id: String, crc32: UInt32) async throws {
        try await request(.rideAck(id, crc32: crc32))
    }

    /// The rider's profile (`profile.get`); nil when the device's firmware
    /// does not have the op (`unknown op`). Other errors are thrown.
    public func profile() async throws -> DeviceProfile? {
        do {
            return DeviceProfile(try await request(.profileGet).body)
        } catch LinkError.device("unknown op") {
            return nil
        }
    }

    // MARK: Route upload (sections 3.9 and 7.1)

    /// Uploads a route file: `route.put`, the chunks within the device's
    /// credit window, `route.commit`. An interrupted upload (device ABORT, no
    /// ack for `ackTimeout` s, `incomplete`, `hash mismatch`) is put again,
    /// which resumes from the bytes the device kept, up to `attempts` times.
    /// A dropped link throws `disconnected`: call again on the next session
    /// to resume. Then poll `waitForRouteJob()` for the conversion.
    public func putRoute(_ data: Data, name: String, fmt: String? = nil, ackTimeout: Double = 5,
                         attempts: Int = 5, progress: (@Sendable (Int, Int) -> Void)? = nil) async throws -> RouteUploadResult {
        await acquire()
        defer { release() }
        let sha = SHA256.hash([UInt8](data))
        var tries = 0
        while true {
            let resp = try await send(.routePut(name: name, size: data.count, sha256: sha, fmt: fmt))
            switch try RoutePutStart(resp.body) {
            case .exists(let route):
                return .alreadyOnDevice(route)
            case .upload(let xfer, let offset, let window):
                do {
                    try await sendChunks(data, from: offset, xfer: xfer, window: window, ackTimeout: ackTimeout,
                                         progress: progress)
                    _ = try await send(.routeCommit)
                    return .committed
                } catch let e as LinkError {
                    let again: Bool
                    switch e {
                    case .uploadInterrupted, .device("incomplete"), .device("hash mismatch"): again = true
                    default: again = false
                    }
                    tries += 1
                    if !again || tries >= attempts { throw e }
                }
            }
        }
    }

    private func sendChunks(_ data: Data, from offset: Int, xfer: UInt8, window: Int, ackTimeout: Double,
                            progress: (@Sendable (Int, Int) -> Void)?) async throws {
        upload = Upload(xfer: xfer)
        defer {
            let w = upload?.waiter
            upload = nil
            w?.resume()
        }
        let frame = max(info?.frame ?? Link.minFrame, Link.minFrame)
        let pmax = frame - Link.chunkHeader
        var pos = offset
        progress?(pos, data.count)
        while true {
            guard !isClosed else { throw LinkError.disconnected }
            guard let u = upload else { throw LinkError.disconnected }
            if let r = u.aborted { throw LinkError.uploadInterrupted(r) }
            if pos >= data.count && u.acked == u.sent - 1 { return }
            if pos < data.count && u.sent <= u.acked + window {
                let end = min(pos + pmax, data.count)
                let chunk = BulkChunk(seq: UInt16(truncatingIfNeeded: u.sent),
                                      flags: end == data.count ? Link.flagLast : 0, xfer: xfer,
                                      payload: data.subdata(in: pos..<end))
                upload?.sent += 1
                pos = end
                try await channel.send(.bulk, chunk.encoded(), withResponse: false)
                progress?(pos, data.count)
                continue
            }
            await waitForCredit(ackTimeout)
            if let u2 = upload, u2.timedOut, u2.aborted == nil {
                throw LinkError.uploadInterrupted("timeout")
            }
        }
    }

    private func waitForCredit(_ timeout: Double) async {
        let before = upload?.acked
        let timer = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(timeout * 1_000_000_000))
            if Task.isCancelled { return }
            await self?.creditTimeout(before)
        }
        defer { timer.cancel() }
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            if upload == nil || isClosed { c.resume() } else { upload?.waiter = c }
        }
    }

    private func creditTimeout(_ before: Int?) {
        guard let u = upload, u.acked == before else { return }
        upload?.timedOut = true
        wakeUpload()
    }

    private func deviceAck(_ v: CBOR) {
        guard let u = upload, v["xfer"]?.intValue == Int(u.xfer), let seq = v["seq"]?.intValue else { return }
        let last = u.sent - 1
        let k = last - ((last - seq) & 0xFFFF)
        if k > u.acked { upload?.acked = k }
        wakeUpload()
    }

    private func wakeUpload() {
        guard let w = upload?.waiter else { return }
        upload?.waiter = nil
        w.resume()
    }
}

// MARK: Routes (section 3.9)

extension LinkSession {
    /// All pages of `route.list`.
    public func listRoutes() async throws -> [RouteRow] {
        var out: [RouteRow] = []
        var offset: Int? = nil
        while true {
            let page = try RoutePage(try await request(.routeList(offset: offset)).body)
            out += page.routes
            guard let n = page.next else { return out }
            if let o = offset, n <= o { return out }
            offset = n
        }
    }

    public func routeJob() async throws -> RouteJob {
        try RouteJob(try await request(.routeJob).body)
    }

    public func deleteRoute(_ id: String) async throws {
        try await request(.routeDel(id))
    }

    /// Polls `route.job` until the conversion is no longer running.
    public func waitForRouteJob(timeout: Double = 300, poll: Double = 1) async throws -> RouteJob {
        let end = ContinuousClock.now + .milliseconds(Int(timeout * 1000))
        while true {
            let j = try await routeJob()
            if j.state != .converting { return j }
            if ContinuousClock.now > end { throw LinkError.timeout("route.job") }
            try await Task.sleep(nanoseconds: UInt64(poll * 1_000_000_000))
        }
    }
}
