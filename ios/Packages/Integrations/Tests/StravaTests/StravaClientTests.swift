// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
import XCTest
@testable import Strava

final class TestClock: @unchecked Sendable {
    private let lock = NSLock()
    private var t: Date
    private(set) var sleeps: [Double] = []
    init(_ t: Date) { self.t = t }
    var now: Date { lock.lock(); defer { lock.unlock() }; return t }
    func advance(_ s: Double) {
        lock.lock(); defer { lock.unlock() }
        t = t.addingTimeInterval(s)
        sleeps.append(s)
    }
}

let config = StravaConfig(clientID: "12345", clientSecret: "test-secret", redirectURI: "c706://localhost/strava")
// 2026-12-28 10:05:00 UTC
let t0 = Date(timeIntervalSince1970: 1_798_452_300)

func makeClient(tokens: StravaTokens?, clock: TestClock, cfg: StravaConfig = config) -> (StravaClient, InMemoryTokenStore) {
    let store = InMemoryTokenStore(tokens)
    let client = StravaClient(config: cfg, store: store, transport: URLSessionTransport(session: MockURLProtocol.session()),
                              now: { clock.now }, sleep: { s in clock.advance(s) })
    return (client, store)
}

func validTokens(_ clock: TestClock) -> StravaTokens {
    StravaTokens(accessToken: "access-1", refreshToken: "refresh-1",
                 expiresAt: Int(clock.now.timeIntervalSince1970) + 3600, scope: "read,activity:write")
}

func form(_ d: Data) -> [String: String] {
    var out: [String: String] = [:]
    for pair in String(decoding: d, as: UTF8.self).split(separator: "&") {
        let kv = pair.split(separator: "=", maxSplits: 1).map { String($0).removingPercentEncoding ?? String($0) }
        if kv.count == 2 { out[kv[0]] = kv[1] }
    }
    return out
}

let uploadCreated = #"{"id": 987654321, "id_str": "987654321", "external_id": "c706-ride-1.fit", "error": null, "status": "Your activity is still being processed.", "activity_id": null}"#
let uploadReady = #"{"id": 987654321, "external_id": "c706-ride-1.fit", "error": null, "status": "Your activity is ready.", "activity_id": 11223344556}"#
let uploadDuplicate = #"{"id": 987654321, "external_id": "c706-ride-1.fit", "error": "c706-ride-1.fit duplicate of <a href='/activities/11223344000' target='_blank'>Morning Ride</a>", "status": "There was an error processing your activity.", "activity_id": null}"#
let uploadBroken = #"{"id": 987654321, "external_id": "c706-ride-1.fit", "error": "Improperly formatted data.", "status": "There was an error processing your activity.", "activity_id": null}"#
let tokenReply = #"{"token_type": "Bearer", "expires_at": 1798473900, "expires_in": 21600, "refresh_token": "refresh-2", "access_token": "access-2", "athlete": {"id": 42, "firstname": "Test", "lastname": "Rider"}}"#

final class StravaAuthTests: XCTestCase {
    func testAuthorizeURL() {
        let clock = TestClock(t0)
        let (client, _) = makeClient(tokens: nil, clock: clock)
        let url = client.authorizeURL(state: "abc")
        let c = URLComponents(url: url, resolvingAgainstBaseURL: false)!
        XCTAssertEqual(c.scheme, "https")
        XCTAssertEqual(c.host, "www.strava.com")
        XCTAssertEqual(c.path, "/oauth/mobile/authorize")
        let q = Dictionary(uniqueKeysWithValues: c.queryItems!.map { ($0.name, $0.value!) })
        XCTAssertEqual(q["client_id"], "12345")
        XCTAssertEqual(q["redirect_uri"], "c706://localhost/strava")
        XCTAssertEqual(q["response_type"], "code")
        XCTAssertEqual(q["approval_prompt"], "auto")
        XCTAssertEqual(q["scope"], "read,activity:write")
        XCTAssertEqual(q["state"], "abc")
        XCTAssertEqual(config.callbackScheme, "c706")
    }

    func testCodeExchangeStoresTokens() async throws {
        MockURLProtocol.reset { _ in .json(200, tokenReply) }
        let clock = TestClock(t0)
        let (client, store) = makeClient(tokens: nil, clock: clock)
        let cb = URL(string: "c706://localhost/strava?state=s1&code=thecode&scope=read,activity:write")!
        let t = try await client.completeAuthorization(callback: cb, expectedState: "s1")
        XCTAssertEqual(t.accessToken, "access-2")
        XCTAssertEqual(t.athleteName, "Test Rider")
        XCTAssertEqual(t.athleteID, 42)
        XCTAssertEqual(try store.load(), t)
        let req = MockURLProtocol.requests.last!
        XCTAssertEqual(req.method, "POST")
        XCTAssertEqual(req.url.absoluteString, "https://www.strava.com/oauth/token")
        let f = form(req.body)
        XCTAssertEqual(f["grant_type"], "authorization_code")
        XCTAssertEqual(f["code"], "thecode")
        XCTAssertEqual(f["client_id"], "12345")
        XCTAssertEqual(f["client_secret"], "test-secret")
    }

    func testCallbackRejections() async {
        MockURLProtocol.reset { _ in .json(200, tokenReply) }
        let clock = TestClock(t0)
        let (client, store) = makeClient(tokens: nil, clock: clock)
        let cases: [(String, StravaError)] = [
            ("c706://localhost/strava?state=other&code=x&scope=activity:write", .stateMismatch),
            ("c706://localhost/strava?state=s1&error=access_denied", .authorizationDenied),
            ("c706://localhost/strava?state=s1&code=x&scope=read", .authorizationDenied),
        ]
        for (u, expected) in cases {
            do {
                _ = try await client.completeAuthorization(callback: URL(string: u)!, expectedState: "s1")
                XCTFail("accepted \(u)")
            } catch let e as StravaError {
                XCTAssertEqual(e, expected, u)
            } catch {
                XCTFail("\(error)")
            }
        }
        XCTAssertNil(try store.load())
        XCTAssertTrue(MockURLProtocol.requests.isEmpty)
    }

    func testNotConfigured() async {
        let clock = TestClock(t0)
        let empty = StravaConfig(clientID: "", clientSecret: "", redirectURI: "c706://localhost/strava")
        let (client, _) = makeClient(tokens: validTokens(clock), clock: clock, cfg: empty)
        do {
            _ = try await client.upload(fit: Data([1]), filename: "a.fit", externalID: "a")
            XCTFail()
        } catch let e as StravaError {
            XCTAssertEqual(e, .notConfigured)
        } catch { XCTFail("\(error)") }
        let unexpanded = StravaConfig(clientID: "$(STRAVA_CLIENT_ID)", clientSecret: "x", redirectURI: "c706://localhost/strava")
        XCTAssertFalse(unexpanded.isConfigured)
    }

    func testExpiredTokenIsRefreshedFirst() async throws {
        MockURLProtocol.reset { r in
            if r.url.path == "/oauth/token" { return .json(200, tokenReply) }
            return .json(201, uploadCreated)
        }
        let clock = TestClock(t0)
        var old = validTokens(clock)
        old.expiresAt = Int(t0.timeIntervalSince1970) + 30 // inside the one-minute margin
        old.athleteName = "Kept Name"
        let (client, store) = makeClient(tokens: old, clock: clock)
        _ = try await client.upload(fit: Data([1, 2, 3]), filename: "a.fit", externalID: "a")
        let reqs = MockURLProtocol.requests
        XCTAssertEqual(reqs.count, 2)
        XCTAssertEqual(form(reqs[0].body)["grant_type"], "refresh_token")
        XCTAssertEqual(form(reqs[0].body)["refresh_token"], "refresh-1")
        XCTAssertEqual(reqs[1].headers["Authorization"], "Bearer access-2")
        let saved = try store.load()!
        XCTAssertEqual(saved.refreshToken, "refresh-2")
        XCTAssertEqual(saved.scope, "read,activity:write")
    }

    func testUnauthorizedRetriesOnceAfterRefresh() async throws {
        MockURLProtocol.reset { r in
            if r.url.path == "/oauth/token" { return .json(200, tokenReply) }
            if r.headers["Authorization"] == "Bearer access-1" { return .json(401, #"{"message":"Authorization Error"}"#) }
            return .json(201, uploadCreated)
        }
        let clock = TestClock(t0)
        let (client, _) = makeClient(tokens: validTokens(clock), clock: clock)
        let s = try await client.upload(fit: Data([1]), filename: "a.fit", externalID: "a")
        XCTAssertEqual(s.id, 987_654_321)
        XCTAssertEqual(MockURLProtocol.requests.map(\.url.path), ["/api/v3/uploads", "/oauth/token", "/api/v3/uploads"])
    }

    func testRevokedRefreshTokenDisconnects() async throws {
        MockURLProtocol.reset { r in
            if r.url.path == "/oauth/token" { return .json(400, #"{"message":"Bad Request","errors":[{"resource":"RefreshToken","field":"refresh_token","code":"invalid"}]}"#) }
            return .json(401, #"{"message":"Authorization Error"}"#)
        }
        let clock = TestClock(t0)
        let (client, store) = makeClient(tokens: validTokens(clock), clock: clock)
        do {
            _ = try await client.uploadStatus(id: 1)
            XCTFail()
        } catch let e as StravaError {
            XCTAssertEqual(e, .notConnected)
        }
        XCTAssertNil(try store.load())
        let connected = await client.isConnected
        XCTAssertFalse(connected)
    }

    func testDisconnectRevokesAndClears() async throws {
        MockURLProtocol.reset { _ in .json(200, "{}") }
        let clock = TestClock(t0)
        let (client, store) = makeClient(tokens: validTokens(clock), clock: clock)
        await client.disconnect()
        XCTAssertNil(try store.load())
        let r = MockURLProtocol.requests.last!
        XCTAssertEqual(r.url.absoluteString, "https://www.strava.com/oauth/deauthorize")
        XCTAssertEqual(form(r.body)["access_token"], "access-1")
    }

    func testDisconnectClearsEvenOffline() async throws {
        MockURLProtocol.reset { _ in Reply(status: 599) }
        let clock = TestClock(t0)
        let (client, store) = makeClient(tokens: validTokens(clock), clock: clock)
        await client.disconnect()
        XCTAssertNil(try store.load())
    }
}

final class StravaUploadTests: XCTestCase {
    func testUploadMultipartAndPollToActivity() async throws {
        let polls = Counter()
        MockURLProtocol.reset { r in
            if r.method == "POST" { return .json(201, uploadCreated) }
            return polls.next() < 2 ? .json(200, uploadCreated) : .json(200, uploadReady)
        }
        let clock = TestClock(t0)
        let (client, _) = makeClient(tokens: validTokens(clock), clock: clock)
        let fit = Data([0x0E, 0x10, 0xD9, 0x07, 0, 0, 0, 0, 0x2E, 0x46, 0x49, 0x54])
        let outcome = try await client.uploadAndWait(fit: fit, filename: "c706-ride-1.fit", externalID: "c706-ride-1.fit")
        XCTAssertEqual(outcome, .created(activityID: 11_223_344_556))
        XCTAssertEqual(outcome.activityID, 11_223_344_556)

        let reqs = MockURLProtocol.requests
        XCTAssertEqual(reqs.count, 4)
        let post = reqs[0]
        XCTAssertEqual(post.url.absoluteString, "https://www.strava.com/api/v3/uploads")
        XCTAssertEqual(post.headers["Authorization"], "Bearer access-1")
        let ct = post.headers["Content-Type"]!
        XCTAssertTrue(ct.hasPrefix("multipart/form-data; boundary="))
        let boundary = String(ct.dropFirst("multipart/form-data; boundary=".count))
        let body = post.body
        let text = String(decoding: body, as: UTF8.self)
        XCTAssertTrue(text.contains("name=\"data_type\"\r\n\r\nfit\r\n"))
        XCTAssertTrue(text.contains("name=\"external_id\"\r\n\r\nc706-ride-1.fit\r\n"))
        XCTAssertTrue(text.contains("name=\"file\"; filename=\"c706-ride-1.fit\""))
        XCTAssertFalse(text.contains("name=\"name\""))
        XCTAssertNotNil(body.range(of: fit))
        XCTAssertTrue(text.hasSuffix("--\(boundary)--\r\n"))
        for r in reqs.dropFirst() {
            XCTAssertEqual(r.method, "GET")
            XCTAssertEqual(r.url.absoluteString, "https://www.strava.com/api/v3/uploads/987654321")
        }
        // Polls are at least a second apart.
        XCTAssertEqual(clock.sleeps, [2, 3, 4])
    }

    func testDuplicateIsReportedWithExistingActivity() async throws {
        MockURLProtocol.reset { r in
            r.method == "POST" ? .json(201, uploadCreated) : .json(200, uploadDuplicate)
        }
        let clock = TestClock(t0)
        let (client, _) = makeClient(tokens: validTokens(clock), clock: clock)
        let outcome = try await client.uploadAndWait(fit: Data([1]), filename: "a.fit", externalID: "a")
        XCTAssertEqual(outcome, .duplicate(activityID: 11_223_344_000))
    }

    func testDuplicateInPostResponse() async throws {
        MockURLProtocol.reset { _ in .json(400, #"{"message":"Bad Request","errors":[{"resource":"Upload","field":"file","code":"duplicate of activity 5555555555"}]}"#) }
        let clock = TestClock(t0)
        let (client, _) = makeClient(tokens: validTokens(clock), clock: clock)
        let outcome = try await client.uploadAndWait(fit: Data([1]), filename: "a.fit", externalID: "a")
        XCTAssertEqual(outcome, .duplicate(activityID: 5_555_555_555))
        XCTAssertEqual(MockURLProtocol.requests.count, 1)
    }

    func testRejectedFile() async throws {
        MockURLProtocol.reset { r in
            r.method == "POST" ? .json(201, uploadCreated) : .json(200, uploadBroken)
        }
        let clock = TestClock(t0)
        let (client, _) = makeClient(tokens: validTokens(clock), clock: clock)
        do {
            _ = try await client.uploadAndWait(fit: Data([1]), filename: "a.fit", externalID: "a")
            XCTFail()
        } catch let e as StravaError {
            XCTAssertEqual(e, .uploadRejected("Improperly formatted data."))
        }
    }

    func testEmptyFileRejectedByPost() async throws {
        MockURLProtocol.reset { _ in .json(400, #"{"message":"Bad Request","errors":[{"resource":"Upload","field":"data","code":"empty"}]}"#) }
        let clock = TestClock(t0)
        let (client, _) = makeClient(tokens: validTokens(clock), clock: clock)
        do {
            _ = try await client.upload(fit: Data(), filename: "a.fit", externalID: "a")
            XCTFail()
        } catch let e as StravaError {
            XCTAssertEqual(e, .uploadRejected("Bad Request: Upload data empty"))
        }
    }

    func testStillProcessingAfterBudget() async throws {
        MockURLProtocol.reset { _ in .json(200, uploadCreated) }
        let clock = TestClock(t0)
        let (client, _) = makeClient(tokens: validTokens(clock), clock: clock)
        let first = UploadStatus(id: 987_654_321, status: "Your activity is still being processed.")
        do {
            _ = try await client.waitForUpload(first, maxWait: 20)
            XCTFail()
        } catch let e as StravaError {
            XCTAssertEqual(e, .stillProcessing(uploadID: 987_654_321))
        }
        XCTAssertGreaterThanOrEqual(clock.sleeps.reduce(0, +), 20)
        XCTAssertTrue(clock.sleeps.allSatisfy { $0 >= 1 && $0 <= 5 })
    }

    func testNetworkFailureIsTransient() async throws {
        MockURLProtocol.reset { _ in Reply(status: 599) }
        let clock = TestClock(t0)
        let (client, _) = makeClient(tokens: validTokens(clock), clock: clock)
        do {
            _ = try await client.upload(fit: Data([1]), filename: "a.fit", externalID: "a")
            XCTFail()
        } catch let e as StravaError {
            guard case .transient = e else { return XCTFail("\(e)") }
        }
    }

    func testServerErrorIsTransient() async throws {
        MockURLProtocol.reset { _ in .json(503, #"{"message":"Service Unavailable"}"#) }
        let clock = TestClock(t0)
        let (client, _) = makeClient(tokens: validTokens(clock), clock: clock)
        do {
            _ = try await client.upload(fit: Data([1]), filename: "a.fit", externalID: "a")
            XCTFail()
        } catch let e as StravaError {
            guard case .transient = e else { return XCTFail("\(e)") }
        }
    }
}

final class StravaRateLimitTests: XCTestCase {
    func testFullShortWindowBlocksUntilQuarterHour() async throws {
        MockURLProtocol.reset { _ in
            .json(201, uploadCreated, headers: ["X-RateLimit-Limit": "200,2000", "X-RateLimit-Usage": "200,350"])
        }
        let clock = TestClock(t0) // 10:05 UTC
        let (client, _) = makeClient(tokens: validTokens(clock), clock: clock)
        _ = try await client.upload(fit: Data([1]), filename: "a.fit", externalID: "a")
        do {
            _ = try await client.upload(fit: Data([1]), filename: "b.fit", externalID: "b")
            XCTFail()
        } catch let e as StravaError {
            XCTAssertEqual(e, .rateLimited(until: Date(timeIntervalSince1970: 1_798_452_900))) // 10:15
        }
        XCTAssertEqual(MockURLProtocol.requests.count, 1, "the blocked request was not sent")
        let limiter = await client.limiter
        XCTAssertEqual(limiter.overall, RateLimitState(shortLimit: 200, shortUsage: 200, dailyLimit: 2000, dailyUsage: 350))

        clock.advance(600) // 10:15
        MockURLProtocol.reset { _ in
            .json(201, uploadCreated, headers: ["X-RateLimit-Limit": "200,2000", "X-RateLimit-Usage": "1,351"])
        }
        _ = try await client.upload(fit: Data([1]), filename: "b.fit", externalID: "b")
        let after = await client.limiter
        XCTAssertNil(after.blockedUntil)
    }

    func test429WithFullDayBlocksUntilMidnight() async throws {
        MockURLProtocol.reset { _ in
            .json(429, #"{"message":"Rate Limit Exceeded"}"#,
                  headers: ["X-RateLimit-Limit": "200,2000", "X-RateLimit-Usage": "12,2000"])
        }
        let clock = TestClock(t0)
        let (client, _) = makeClient(tokens: validTokens(clock), clock: clock)
        do {
            _ = try await client.upload(fit: Data([1]), filename: "a.fit", externalID: "a")
            XCTFail()
        } catch let e as StravaError {
            XCTAssertEqual(e, .rateLimited(until: Date(timeIntervalSince1970: 1_798_502_400))) // 2026-12-29 00:00
        }
    }

    func testReadLimitAppliesToPolls() async throws {
        MockURLProtocol.reset { _ in
            .json(200, uploadCreated, headers: [
                "X-RateLimit-Limit": "200,2000", "X-RateLimit-Usage": "10,100",
                "X-ReadRateLimit-Limit": "100,1000", "X-ReadRateLimit-Usage": "100,500",
            ])
        }
        let clock = TestClock(t0)
        let (client, _) = makeClient(tokens: validTokens(clock), clock: clock)
        _ = try await client.uploadStatus(id: 1)
        let l = await client.limiter
        XCTAssertEqual(l.waitUntil(now: clock.now), Date(timeIntervalSince1970: 1_798_452_900))
    }

    func test429WithoutHeaders() {
        var l = RateLimiter()
        let r = HTTPURLResponse(url: URL(string: "https://x")!, statusCode: 429, httpVersion: nil, headerFields: [:])!
        l.record(r, isRead: false, now: t0)
        XCTAssertEqual(l.waitUntil(now: t0), Date(timeIntervalSince1970: 1_798_452_900))
        XCTAssertNil(l.waitUntil(now: Date(timeIntervalSince1970: 1_798_452_900)))
    }
}

final class StravaParsingTests: XCTestCase {
    func testDuplicateIDs() {
        XCTAssertEqual(StravaJSON.duplicateActivityID(in: "x.fit duplicate of activity 1234567890"), 1_234_567_890)
        XCTAssertEqual(StravaJSON.duplicateActivityID(in: "x.fit duplicate of <a href='/activities/987654'>Ride 2</a>"), 987_654)
        XCTAssertNil(StravaJSON.duplicateActivityID(in: "duplicate"))
        XCTAssertNil(StravaJSON.duplicateActivityID(in: "Improperly formatted data 1234567"))
        XCTAssertEqual(StravaClient.activityURL(42).absoluteString, "https://www.strava.com/activities/42")
    }

    func testTokenCodable() throws {
        let t = StravaTokens(accessToken: "a", refreshToken: "r", expiresAt: 5, scope: "s", athleteID: 1, athleteName: "n")
        let back = try JSONDecoder().decode(StravaTokens.self, from: JSONEncoder().encode(t))
        XCTAssertEqual(back, t)
        XCTAssertTrue(t.needsRefresh(now: Date(timeIntervalSince1970: 0)))
    }
}

final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var n = 0
    func next() -> Int {
        lock.lock(); defer { lock.unlock() }
        n += 1
        return n - 1
    }
}
