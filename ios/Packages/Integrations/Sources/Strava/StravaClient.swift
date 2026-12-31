// SPDX-License-Identifier: GPL-3.0-or-later
//
// Strava API v3 client: OAuth code exchange and refresh, FIT upload
// (POST /uploads, data_type=fit, external_id), polling GET /uploads/{id},
// duplicate detection, rate-limit headers and deauthorisation.
// https://developers.strava.com/docs/authentication/
// https://developers.strava.com/docs/uploads/
// https://developers.strava.com/docs/rate-limits/
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public enum UploadOutcome: Sendable, Equatable {
    /// Strava created the activity.
    case created(activityID: Int64)
    /// Strava already has this ride; the id is the existing activity when Strava named it.
    case duplicate(activityID: Int64?)

    public var activityID: Int64? {
        switch self {
        case .created(let id): return id
        case .duplicate(let id): return id
        }
    }
}

public actor StravaClient {
    public nonisolated let config: StravaConfig
    let store: StravaTokenStore
    let transport: HTTPTransport
    let now: @Sendable () -> Date
    let sleep: @Sendable (Double) async throws -> Void
    public private(set) var limiter = RateLimiter()
    private var refreshTask: Task<StravaTokens, Error>?

    public init(config: StravaConfig, store: StravaTokenStore,
                transport: HTTPTransport = URLSessionTransport(),
                now: @escaping @Sendable () -> Date = { Date() },
                sleep: @escaping @Sendable (Double) async throws -> Void = { seconds in
                    try await Task.sleep(nanoseconds: UInt64(max(0, seconds) * 1_000_000_000))
                }) {
        self.config = config
        self.store = store
        self.transport = transport
        self.now = now
        self.sleep = sleep
    }

    // MARK: Connection state

    public func tokens() -> StravaTokens? { try? store.load() }

    public var isConnected: Bool { tokens() != nil }

    // MARK: OAuth

    /// The URL to open in ASWebAuthenticationSession. `state` is a random
    /// value the callback must echo.
    public nonisolated func authorizeURL(state: String) -> URL {
        var c = URLComponents(url: config.authorizeURL, resolvingAgainstBaseURL: false)!
        c.queryItems = [
            URLQueryItem(name: "client_id", value: config.clientID),
            URLQueryItem(name: "redirect_uri", value: config.redirectURI),
            URLQueryItem(name: "response_type", value: "code"),
            URLQueryItem(name: "approval_prompt", value: "auto"),
            URLQueryItem(name: "scope", value: config.scope),
            URLQueryItem(name: "state", value: state),
        ]
        return c.url!
    }

    /// Parses the redirect (c706://localhost/strava?state=..&code=..&scope=..)
    /// and exchanges the code for tokens, which are stored.
    @discardableResult
    public func completeAuthorization(callback: URL, expectedState: String) async throws -> StravaTokens {
        let items = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems ?? []
        func item(_ n: String) -> String? { items.first(where: { $0.name == n })?.value }
        guard item("state") == expectedState else { throw StravaError.stateMismatch }
        if item("error") != nil { throw StravaError.authorizationDenied }
        guard let code = item("code"), !code.isEmpty else { throw StravaError.authorizationDenied }
        let scope = item("scope")
        if let scope, !scope.split(separator: ",").contains("activity:write") {
            // The rider unticked "upload activities" on Strava's consent page.
            throw StravaError.authorizationDenied
        }
        var tokens = try await tokenRequest([
            ("client_id", config.clientID), ("client_secret", config.clientSecret),
            ("code", code), ("grant_type", "authorization_code"),
        ], previous: nil)
        tokens.scope = scope
        try store.save(tokens)
        return tokens
    }

    /// Forgets the tokens here and asks Strava to revoke them (best effort:
    /// the local tokens go even if Strava cannot be reached).
    public func disconnect() async {
        if let t = tokens() {
            var req = URLRequest(url: config.deauthorizeURL)
            req.httpMethod = "POST"
            req.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
            req.httpBody = formURLEncoded([("access_token", t.accessToken)])
            _ = try? await transport.send(req)
        }
        refreshTask?.cancel()
        refreshTask = nil
        try? store.clear()
    }

    private func tokenRequest(_ fields: [(String, String)], previous: StravaTokens?) async throws -> StravaTokens {
        guard config.isConfigured else { throw StravaError.notConfigured }
        var req = URLRequest(url: config.tokenURL)
        req.httpMethod = "POST"
        req.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        req.httpBody = formURLEncoded(fields)
        let (data, resp) = try await send(req, isRead: false)
        switch resp.statusCode {
        case 200..<300: return try StravaTokens(tokenResponse: data, previous: previous)
        case 400, 401, 403: throw StravaError.notConnected
        case 429: throw StravaError.rateLimited(until: limiter.waitUntil(now: now()) ?? now().addingTimeInterval(900))
        default: throw StravaError.transient("token endpoint returned \(resp.statusCode)")
        }
    }

    /// A current access token, refreshed when it is about to expire. Concurrent
    /// callers share one refresh.
    func accessToken(forceRefresh: Bool = false) async throws -> String {
        guard config.isConfigured else { throw StravaError.notConfigured }
        guard let t = tokens() else { throw StravaError.notConnected }
        if !forceRefresh && !t.needsRefresh(now: now()) { return t.accessToken }
        if let running = refreshTask { return try await running.value.accessToken }
        let task = Task { () throws -> StravaTokens in
            try await self.tokenRequest([
                ("client_id", self.config.clientID), ("client_secret", self.config.clientSecret),
                ("refresh_token", t.refreshToken), ("grant_type", "refresh_token"),
            ], previous: t)
        }
        refreshTask = task
        defer { refreshTask = nil }
        do {
            let fresh = try await task.value
            try store.save(fresh)
            return fresh.accessToken
        } catch StravaError.notConnected {
            // Strava refused the refresh token: access was revoked.
            try? store.clear()
            throw StravaError.notConnected
        }
    }

    // MARK: Requests

    private func send(_ req: URLRequest, isRead: Bool) async throws -> (Data, HTTPURLResponse) {
        if let until = limiter.waitUntil(now: now()) { throw StravaError.rateLimited(until: until) }
        let result: (Data, HTTPURLResponse)
        do {
            result = try await transport.send(req)
        } catch let e as StravaError {
            throw e
        } catch {
            throw StravaError.transient(String(describing: error))
        }
        limiter.record(result.1, isRead: isRead, now: now())
        return result
    }

    /// Sends an authorised request; on 401 refreshes once and retries.
    private func authorized(_ build: () -> URLRequest, isRead: Bool) async throws -> (Data, HTTPURLResponse) {
        var token = try await accessToken()
        for attempt in 0..<2 {
            var req = build()
            req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            let (data, resp) = try await send(req, isRead: isRead)
            if resp.statusCode == 401 && attempt == 0 {
                token = try await accessToken(forceRefresh: true)
                continue
            }
            if resp.statusCode == 401 { throw StravaError.notConnected }
            if resp.statusCode == 429 {
                throw StravaError.rateLimited(until: limiter.waitUntil(now: now()) ?? now().addingTimeInterval(900))
            }
            if resp.statusCode >= 500 { throw StravaError.transient("Strava returned \(resp.statusCode)") }
            return (data, resp)
        }
        throw StravaError.notConnected
    }

    // MARK: Uploads

    /// POST /uploads with a FIT file. `name` nil lets Strava name the activity.
    public func upload(fit: Data, filename: String, externalID: String, name: String? = nil,
                       description: String? = nil) async throws -> UploadStatus {
        var form = MultipartForm()
        form.add("data_type", "fit")
        form.add("external_id", externalID)
        if let name { form.add("name", name) }
        if let description { form.add("description", description) }
        form.addFile("file", filename: filename, contentType: "application/octet-stream", data: fit)
        let body = form.finished()
        let url = config.apiBase.appendingPathComponent("uploads")
        let (data, resp) = try await authorized({
            var r = URLRequest(url: url)
            r.httpMethod = "POST"
            r.setValue(form.contentType, forHTTPHeaderField: "Content-Type")
            r.httpBody = body
            return r
        }, isRead: false)
        return try uploadResponse(data, resp)
    }

    /// GET /uploads/{id}.
    public func uploadStatus(id: Int64) async throws -> UploadStatus {
        let url = config.apiBase.appendingPathComponent("uploads").appendingPathComponent(String(id))
        let (data, resp) = try await authorized({ URLRequest(url: url) }, isRead: true)
        return try uploadResponse(data, resp)
    }

    private func uploadResponse(_ data: Data, _ resp: HTTPURLResponse) throws -> UploadStatus {
        let json = try? StravaJSON.object(data)
        if (200..<300).contains(resp.statusCode), let json {
            return try UploadStatus(json: json)
        }
        // 4xx: either an upload object with an error, or Strava's fault format
        // {"message": ..., "errors": [...]}.
        if let json, json["id"] != nil, let s = try? UploadStatus(json: json) { return s }
        let message = (json?["message"] as? String) ?? "HTTP \(resp.statusCode)"
        var detail = message
        if let errors = json?["errors"] as? [[String: Any]] {
            let parts = errors.map { e in
                [e["resource"], e["field"], e["code"]].compactMap { $0 as? String }.joined(separator: " ")
            }
            if !parts.isEmpty { detail += ": " + parts.joined(separator: "; ") }
        }
        if detail.lowercased().contains("duplicate") {
            return UploadStatus(id: 0, error: detail)
        }
        throw StravaError.uploadRejected(detail)
    }

    /// Polls an upload until Strava has made the activity, found a duplicate
    /// or rejected the file. Strava asks for at most one poll a second; the
    /// average processing time is about eight seconds.
    public func waitForUpload(_ first: UploadStatus, maxWait: Double = 90) async throws -> UploadOutcome {
        var status = first
        var waited = 0.0
        var step = 2.0
        while true {
            if let id = status.activityID { return .created(activityID: id) }
            if status.isDuplicate { return .duplicate(activityID: status.duplicateActivityID) }
            if let e = status.error { throw StravaError.uploadRejected(e) }
            if waited >= maxWait { throw StravaError.stillProcessing(uploadID: status.id) }
            try await sleep(step)
            waited += step
            step = min(step + 1, 5)
            status = try await uploadStatus(id: status.id)
        }
    }

    /// Upload, then wait for the result.
    public func uploadAndWait(fit: Data, filename: String, externalID: String, name: String? = nil,
                              maxWait: Double = 90) async throws -> UploadOutcome {
        let first = try await upload(fit: fit, filename: filename, externalID: externalID, name: name)
        return try await waitForUpload(first, maxWait: maxWait)
    }

    public nonisolated static func activityURL(_ id: Int64) -> URL {
        URL(string: "https://www.strava.com/activities/\(id)")!
    }
}
