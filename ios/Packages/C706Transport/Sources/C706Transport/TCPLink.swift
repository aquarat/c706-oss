// SPDX-License-Identifier: GPL-3.0-or-later
//
// The link over TCP (docs/design/link-protocol.md, section 1.2): records
// `chan:u8 | len:u16 LE | frame`. Used for the desktop simulator, the iOS
// Simulator (no Bluetooth) and later Wi-Fi. TCP has no link security: the
// caller authenticates the session with LinkSession.authenticate(key:).
//
// TCPLink.connect uses Network.framework on Apple platforms and POSIX sockets
// elsewhere. POSIXTCPChannel builds on both, so Linux tests exercise it.
import C706Protocol
import Dispatch
import Foundation
#if canImport(Glibc)
import Glibc
#elseif canImport(Musl)
import Musl
#elseif canImport(Darwin)
import Darwin
#endif
#if canImport(Network)
import Network
#endif

public enum TCPLinkError: Error, Equatable {
    case resolve(String)
    case connect(String)
    case timeout
    case closed
}

public enum TCPLink {
    /// Connects to `host:port` (default port 7060).
    public static func connect(host: String, port: UInt16 = Link.tcpPort, timeout: Double = 5) async throws -> LinkChannel {
        #if canImport(Network)
        return try await NWTCPChannel.connect(host: host, port: port, timeout: timeout)
        #else
        return try await POSIXTCPChannel.connect(host: host, port: port, timeout: timeout)
        #endif
    }
}

// MARK: - POSIX sockets

public final class POSIXTCPChannel: LinkChannel, @unchecked Sendable {
    public let kind = LinkKind.tcp
    public let incoming: AsyncStream<(LinkChan, Data)>
    private let sink: AsyncStream<(LinkChan, Data)>.Continuation
    private let fd: Int32
    private let lock = NSLock()
    private var isClosed = false

    init(fd: Int32) {
        self.fd = fd
        (incoming, sink) = AsyncStream<(LinkChan, Data)>.makeStream()
        let t = Thread { [self] in self.readLoop() }
        t.name = "c706.tcp.read"
        t.start()
    }

    public static func connect(host: String, port: UInt16, timeout: Double = 5) async throws -> POSIXTCPChannel {
        try await withCheckedThrowingContinuation { cont in
            DispatchQueue.global().async {
                do {
                    cont.resume(returning: POSIXTCPChannel(fd: try openSocket(host: host, port: port, timeout: timeout)))
                } catch {
                    cont.resume(throwing: error)
                }
            }
        }
    }

    static func openSocket(host: String, port: UInt16, timeout: Double) throws -> Int32 {
        var hints = addrinfo()
        hints.ai_family = AF_UNSPEC
        #if canImport(Glibc) || canImport(Musl)
        hints.ai_socktype = Int32(SOCK_STREAM.rawValue)
        #else
        hints.ai_socktype = SOCK_STREAM
        #endif
        var res: UnsafeMutablePointer<addrinfo>?
        let rc = getaddrinfo(host, String(port), &hints, &res)
        guard rc == 0, let first = res else { throw TCPLinkError.resolve(host) }
        defer { freeaddrinfo(first) }
        var lastError = "no address"
        var ai: UnsafeMutablePointer<addrinfo>? = first
        while let a = ai {
            ai = a.pointee.ai_next
            let fd = socket(a.pointee.ai_family, a.pointee.ai_socktype, a.pointee.ai_protocol)
            if fd < 0 { continue }
            if connectWithTimeout(fd, a.pointee.ai_addr, a.pointee.ai_addrlen, timeout) {
                var one: Int32 = 1
                // TCP_NODELAY (1 on Linux and Darwin): frames are small.
                _ = setsockopt(fd, Int32(IPPROTO_TCP), 1, &one, socklen_t(MemoryLayout<Int32>.size))
                #if canImport(Darwin)
                _ = setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size))
                #endif
                return fd
            }
            lastError = String(cString: strerror(errno))
            _ = sysClose(fd)
        }
        throw TCPLinkError.connect(lastError)
    }

    static func connectWithTimeout(_ fd: Int32, _ addr: UnsafeMutablePointer<sockaddr>?, _ len: socklen_t,
                                   _ timeout: Double) -> Bool {
        let flags = fcntl(fd, F_GETFL, 0)
        _ = fcntl(fd, F_SETFL, flags | O_NONBLOCK)
        defer { _ = fcntl(fd, F_SETFL, flags) }
        if sysConnect(fd, addr, len) == 0 { return true }
        guard errno == EINPROGRESS else { return false }
        var p = pollfd(fd: fd, events: Int16(POLLOUT), revents: 0)
        guard poll(&p, 1, Int32(timeout * 1000)) == 1 else {
            errno = ETIMEDOUT
            return false
        }
        var err: Int32 = 0
        var l = socklen_t(MemoryLayout<Int32>.size)
        _ = getsockopt(fd, SOL_SOCKET, SO_ERROR, &err, &l)
        if err != 0 { errno = err }
        return err == 0
    }

    private func readLoop() {
        var parser = TCPRecordParser()
        var buf = [UInt8](repeating: 0, count: 65536)
        while true {
            let n = buf.withUnsafeMutableBytes { read(fd, $0.baseAddress, $0.count) }
            if n < 0 && errno == EINTR { continue }
            if n <= 0 { break }
            do {
                for r in try parser.feed(Data(buf[0..<n])) { sink.yield(r) }
            } catch {
                break
            }
        }
        lock.withLock { isClosed = true }
        sink.finish()
        _ = shutdown(fd, Int32(SHUT_RDWR))
        _ = sysClose(fd)
    }

    public func send(_ chan: LinkChan, _ frame: Data, withResponse: Bool) async throws {
        let record = [UInt8](TCPRecord.encode(chan, frame))
        try lock.withLock {
            guard !isClosed else { throw TCPLinkError.closed }
            var sent = 0
            while sent < record.count {
                #if canImport(Darwin)
                let flags: Int32 = 0
                #else
                let flags = Int32(MSG_NOSIGNAL)
                #endif
                let n = record.withUnsafeBytes { sysSend(fd, $0.baseAddress! + sent, record.count - sent, flags) }
                if n < 0 && errno == EINTR { continue }
                guard n > 0 else { throw TCPLinkError.closed }
                sent += n
            }
        }
    }

    public func close() async {
        let was = lock.withLock { isClosed }
        // Unblocks the read loop, which then closes the descriptor.
        if !was { _ = shutdown(fd, Int32(SHUT_RDWR)) }
    }
}

// Module-qualified libc calls, so they do not clash with methods of the same name.
@inline(__always)
private func sysConnect(_ fd: Int32, _ addr: UnsafeMutablePointer<sockaddr>?, _ len: socklen_t) -> Int32 {
    #if canImport(Glibc)
    return Glibc.connect(fd, addr, len)
    #elseif canImport(Musl)
    return Musl.connect(fd, addr, len)
    #else
    return Darwin.connect(fd, addr, len)
    #endif
}

@inline(__always)
private func sysClose(_ fd: Int32) -> Int32 {
    #if canImport(Glibc)
    return Glibc.close(fd)
    #elseif canImport(Musl)
    return Musl.close(fd)
    #else
    return Darwin.close(fd)
    #endif
}

@inline(__always)
private func sysSend(_ fd: Int32, _ p: UnsafeRawPointer, _ n: Int, _ flags: Int32) -> Int {
    #if canImport(Glibc)
    return Glibc.send(fd, p, n, flags)
    #elseif canImport(Musl)
    return Musl.send(fd, p, n, flags)
    #else
    return Darwin.send(fd, p, n, flags)
    #endif
}

// MARK: - Network.framework

#if canImport(Network)
public final class NWTCPChannel: LinkChannel, @unchecked Sendable {
    public let kind = LinkKind.tcp
    public let incoming: AsyncStream<(LinkChan, Data)>
    private let sink: AsyncStream<(LinkChan, Data)>.Continuation
    private let connection: NWConnection
    private let queue = DispatchQueue(label: "c706.tcp")
    private var parser = TCPRecordParser()

    init(connection: NWConnection) {
        self.connection = connection
        (incoming, sink) = AsyncStream<(LinkChan, Data)>.makeStream()
    }

    public static func connect(host: String, port: UInt16, timeout: Double = 5) async throws -> NWTCPChannel {
        let tcp = NWProtocolTCP.Options()
        tcp.noDelay = true
        let params = NWParameters(tls: nil, tcp: tcp)
        guard let p = NWEndpoint.Port(rawValue: port) else { throw TCPLinkError.connect("port") }
        let conn = NWConnection(host: NWEndpoint.Host(host), port: p, using: params)
        let ch = NWTCPChannel(connection: conn)
        try await ch.open(timeout: timeout)
        return ch
    }

    private func open(timeout: Double) async throws {
        let once = OnceFlag()
        try await withCheckedThrowingContinuation { (cont: CheckedContinuation<Void, Error>) in
            connection.stateUpdateHandler = { [weak self] state in
                switch state {
                case .ready:
                    if once.claim() {
                        cont.resume()
                        self?.receive()
                    }
                case .failed(let e):
                    if once.claim() { cont.resume(throwing: TCPLinkError.connect(String(describing: e))) }
                    self?.sink.finish()
                case .cancelled:
                    if once.claim() { cont.resume(throwing: TCPLinkError.closed) }
                    self?.sink.finish()
                default:
                    break
                }
            }
            connection.start(queue: queue)
            queue.asyncAfter(deadline: .now() + timeout) { [weak self] in
                if once.claim() {
                    cont.resume(throwing: TCPLinkError.timeout)
                    self?.connection.cancel()
                }
            }
        }
    }

    private func receive() {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, complete, error in
            guard let self else { return }
            if let data, !data.isEmpty {
                do {
                    for r in try self.parser.feed(data) { self.sink.yield(r) }
                } catch {
                    self.connection.cancel()
                    return
                }
            }
            if complete || error != nil {
                self.sink.finish()
                self.connection.cancel()
            } else {
                self.receive()
            }
        }
    }

    public func send(_ chan: LinkChan, _ frame: Data, withResponse: Bool) async throws {
        let record = TCPRecord.encode(chan, frame)
        try await withCheckedThrowingContinuation { (cont: CheckedContinuation<Void, Error>) in
            connection.send(content: record, completion: .contentProcessed { error in
                if let error {
                    cont.resume(throwing: TCPLinkError.connect(String(describing: error)))
                } else {
                    cont.resume()
                }
            })
        }
    }

    public func close() async {
        connection.cancel()
    }
}
#endif

/// A flag that can be claimed once, from any thread.
final class OnceFlag: @unchecked Sendable {
    private let lock = NSLock()
    private var done = false

    func claim() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        if done { return false }
        done = true
        return true
    }
}
