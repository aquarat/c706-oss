// SPDX-License-Identifier: GPL-3.0-or-later
//
// Routes every request of a test URLSession to a closure, so the Strava client
// is tested without network access.
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import Strava

struct Recorded: Sendable {
    let method: String
    let url: URL
    let headers: [String: String]
    let body: Data
}

struct Reply: Sendable {
    var status: Int
    var headers: [String: String] = [:]
    var body: Data = Data()

    static func json(_ status: Int, _ s: String, headers: [String: String] = [:]) -> Reply {
        var h = headers
        h["Content-Type"] = "application/json"
        return Reply(status: status, headers: h, body: Data(s.utf8))
    }
}

final class MockURLProtocol: URLProtocol {
    nonisolated(unsafe) static var handler: (@Sendable (Recorded) -> Reply)?
    nonisolated(unsafe) static var log: [Recorded] = []
    static let lock = NSLock()

    static func reset(_ h: @escaping @Sendable (Recorded) -> Reply) {
        lock.lock(); defer { lock.unlock() }
        handler = h
        log = []
    }

    static var requests: [Recorded] {
        lock.lock(); defer { lock.unlock() }
        return log
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var body = request.httpBody ?? Data()
        if body.isEmpty, let stream = request.httpBodyStream {
            stream.open()
            var buf = [UInt8](repeating: 0, count: 65536)
            while stream.hasBytesAvailable {
                let n = stream.read(&buf, maxLength: buf.count)
                if n <= 0 { break }
                body.append(buf, count: n)
            }
            stream.close()
        }
        let rec = Recorded(method: request.httpMethod ?? "GET", url: request.url!,
                           headers: request.allHTTPHeaderFields ?? [:], body: body)
        MockURLProtocol.lock.lock()
        MockURLProtocol.log.append(rec)
        let h = MockURLProtocol.handler
        MockURLProtocol.lock.unlock()
        let reply = h?(rec) ?? Reply(status: 599)
        if reply.status == 599 {
            client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
            return
        }
        let resp = HTTPURLResponse(url: request.url!, statusCode: reply.status, httpVersion: "HTTP/1.1",
                                   headerFields: reply.headers)!
        client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: reply.body)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}

    static func session() -> URLSession {
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [MockURLProtocol.self]
        return URLSession(configuration: c)
    }
}
