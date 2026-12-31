// SPDX-License-Identifier: GPL-3.0-or-later
import C706Protocol
import Foundation
import XCTest
@testable import C706Transport
#if canImport(Glibc)
import Glibc
#elseif canImport(Darwin)
import Darwin
#endif

/// A one-connection loopback server: answers every request with
/// {id, ok: true, op}, sends one status event after the first request, and
/// closes after a "bye" request.
final class LoopbackServer: @unchecked Sendable {
    let port: UInt16
    private let listenFD: Int32

    init() throws {
        let fd = socket(AF_INET, Int32(SOCK_STREAM_VALUE), 0)
        var one: Int32 = 1
        _ = setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, socklen_t(MemoryLayout<Int32>.size))
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let ok = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, len) }
        }
        guard ok == 0, listen(fd, 1) == 0 else { throw TCPLinkError.connect("bind") }
        _ = withUnsafeMutablePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &len) }
        }
        listenFD = fd
        port = UInt16(bigEndian: addr.sin_port)
        let t = Thread { [self] in self.serve() }
        t.start()
    }

    private func send(_ fd: Int32, _ d: Data) {
        let b = [UInt8](d)
        _ = b.withUnsafeBytes { cWrite(fd, $0.baseAddress, b.count) }
    }

    private func serve() {
        let fd = accept(listenFD, nil, nil)
        defer {
            _ = shutdown(fd, Int32(SHUT_RDWR_VALUE))
            _ = cClose(fd)
            _ = cClose(listenFD)
        }
        var parser = TCPRecordParser()
        var buf = [UInt8](repeating: 0, count: 4096)
        var first = true
        while true {
            let n = buf.withUnsafeMutableBytes { read(fd, $0.baseAddress, $0.count) }
            if n <= 0 { return }
            guard let recs = try? parser.feed(Data(buf[0..<n])) else { return }
            for (chan, frame) in recs where chan == .ctrl {
                guard let m = try? CBOR.decode(frame), let id = m["id"], let op = m["op"] else { continue }
                send(fd, TCPRecord.encode(.ctrl, CBOR.object([("id", id), ("ok", true), ("op", op)]).encoded()))
                if first {
                    first = false
                    send(fd, TCPRecord.encode(.status, CBOR.object([("evt", "rec"), ("rec", "running")]).encoded()))
                }
                if op == "bye" { return }
            }
        }
    }
}

#if canImport(Glibc)
let SOCK_STREAM_VALUE = SOCK_STREAM.rawValue
let SHUT_RDWR_VALUE = SHUT_RDWR
func cWrite(_ fd: Int32, _ p: UnsafeRawPointer?, _ n: Int) -> Int { Glibc.write(fd, p, n) }
func cClose(_ fd: Int32) -> Int32 { Glibc.close(fd) }
#else
let SOCK_STREAM_VALUE = SOCK_STREAM
let SHUT_RDWR_VALUE = SHUT_RDWR
func cWrite(_ fd: Int32, _ p: UnsafeRawPointer?, _ n: Int) -> Int { Darwin.write(fd, p, n) }
func cClose(_ fd: Int32) -> Int32 { Darwin.close(fd) }
#endif

final class TCPTests: XCTestCase {
    func testPOSIXChannelRoundTripEventsAndClose() async throws {
        let server = try LoopbackServer()
        let ch = try await POSIXTCPChannel.connect(host: "127.0.0.1", port: server.port, timeout: 2)
        let s = LinkSession(channel: ch, requestTimeout: 2)
        await s.start()
        let r = try await s.request(ControlRequest("status"))
        XCTAssertEqual(r["op"], "status")
        var events = s.events.makeAsyncIterator()
        let e = await events.next()
        XCTAssertEqual(e, .rec("running"))
        // Large frames survive the record framing in pieces.
        let r2 = try await s.request(ControlRequest("x", [("pad", .bytes(Data(repeating: 7, count: 3000)))]))
        XCTAssertEqual(r2["op"], "x")
        _ = try await s.request(ControlRequest("bye"))
        // The server closed: the next request fails as disconnected.
        do {
            try await Task.sleep(nanoseconds: 100_000_000)
            _ = try await s.request(ControlRequest("status"))
            XCTFail()
        } catch let e as LinkError {
            XCTAssertEqual(e, .disconnected)
        }
    }

    func testConnectRefused() async {
        do {
            _ = try await POSIXTCPChannel.connect(host: "127.0.0.1", port: 1, timeout: 1)
            XCTFail()
        } catch {
            XCTAssertTrue(error is TCPLinkError)
        }
    }

    func testDefaultConnectUsesPlatformChannel() async throws {
        let server = try LoopbackServer()
        let ch = try await TCPLink.connect(host: "127.0.0.1", port: server.port, timeout: 2)
        XCTAssertEqual(ch.kind, .tcp)
        let s = LinkSession(channel: ch, requestTimeout: 2)
        await s.start()
        let r = try await s.request(ControlRequest("bye"))
        XCTAssertEqual(r["op"], "bye")
    }
}
