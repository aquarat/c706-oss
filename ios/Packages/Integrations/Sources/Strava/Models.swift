// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation

/// The app's Strava API application. The client id and secret are injected at
/// build time (ios/Config/Secrets.xcconfig, never committed) and read from the
/// app's Info.plist; see docs/design/ios-app.md, "Secrets".
public struct StravaConfig: Sendable, Equatable {
    public var clientID: String
    public var clientSecret: String
    /// Custom-scheme callback, e.g. c706://localhost/strava. Its host must be
    /// the Authorization Callback Domain of the Strava API application
    /// (Strava also accepts "localhost").
    public var redirectURI: String
    public var scope: String
    public var authorizeURL: URL
    public var apiBase: URL
    public var tokenURL: URL
    public var deauthorizeURL: URL

    public init(clientID: String, clientSecret: String, redirectURI: String,
                scope: String = "read,activity:write",
                authorizeURL: URL = URL(string: "https://www.strava.com/oauth/mobile/authorize")!,
                apiBase: URL = URL(string: "https://www.strava.com/api/v3")!,
                tokenURL: URL = URL(string: "https://www.strava.com/oauth/token")!,
                deauthorizeURL: URL = URL(string: "https://www.strava.com/oauth/deauthorize")!) {
        self.clientID = clientID
        self.clientSecret = clientSecret
        self.redirectURI = redirectURI
        self.scope = scope
        self.authorizeURL = authorizeURL
        self.apiBase = apiBase
        self.tokenURL = tokenURL
        self.deauthorizeURL = deauthorizeURL
    }

    /// True when both credentials were injected at build time.
    public var isConfigured: Bool {
        !clientID.isEmpty && !clientSecret.isEmpty && !clientID.hasPrefix("$(")
    }

    /// The URL scheme of `redirectURI`, for ASWebAuthenticationSession.
    public var callbackScheme: String? { URL(string: redirectURI)?.scheme }
}

public struct StravaTokens: Codable, Sendable, Equatable {
    public var accessToken: String
    public var refreshToken: String
    /// Unix seconds.
    public var expiresAt: Int
    public var scope: String?
    public var athleteID: Int?
    public var athleteName: String?

    public init(accessToken: String, refreshToken: String, expiresAt: Int, scope: String? = nil,
                athleteID: Int? = nil, athleteName: String? = nil) {
        self.accessToken = accessToken
        self.refreshToken = refreshToken
        self.expiresAt = expiresAt
        self.scope = scope
        self.athleteID = athleteID
        self.athleteName = athleteName
    }

    /// Strava access tokens last six hours; refresh a minute early.
    public func needsRefresh(now: Date) -> Bool {
        Double(expiresAt) - 60 <= now.timeIntervalSince1970
    }
}

/// What GET /uploads/{id} and POST /uploads return.
public struct UploadStatus: Sendable, Equatable {
    public var id: Int64
    public var externalID: String?
    public var status: String?
    public var error: String?
    public var activityID: Int64?

    public init(id: Int64, externalID: String? = nil, status: String? = nil, error: String? = nil,
                activityID: Int64? = nil) {
        self.id = id
        self.externalID = externalID
        self.status = status
        self.error = error
        self.activityID = activityID
    }

    init(json: [String: Any]) throws {
        guard let id = StravaJSON.int64(json["id"]) else { throw StravaError.badResponse("upload has no id") }
        self.id = id
        externalID = json["external_id"] as? String
        status = json["status"] as? String
        error = json["error"] as? String
        activityID = StravaJSON.int64(json["activity_id"])
    }

    public var isProcessing: Bool { error == nil && activityID == nil }

    /// The activity a duplicate upload refers to, when Strava names it, e.g.
    /// "ride.fit duplicate of activity 1234567890" or
    /// "ride.fit duplicate of <a href='/activities/1234567890'>...</a>".
    public var duplicateActivityID: Int64? {
        guard let error, error.lowercased().contains("duplicate") else { return nil }
        return StravaJSON.duplicateActivityID(in: error)
    }

    public var isDuplicate: Bool { error?.lowercased().contains("duplicate") == true }
}

public enum StravaError: Error, Equatable, Sendable {
    /// No credentials were built into the app.
    case notConfigured
    /// No account connected, or Strava refused the refresh token (revoked):
    /// the rider has to connect again.
    case notConnected
    case authorizationDenied
    case stateMismatch
    /// Strava's rate limit is used up until the given time.
    case rateLimited(until: Date)
    /// Strava rejected the file (not a duplicate). Retrying the same file will fail again.
    case uploadRejected(String)
    /// The upload is still processing after the polling budget.
    case stillProcessing(uploadID: Int64)
    /// Network trouble or a server error; worth retrying later.
    case transient(String)
    case badResponse(String)
}

enum StravaJSON {
    static func int64(_ v: Any?) -> Int64? {
        switch v {
        case let n as Int64: return n
        case let n as Int: return Int64(n)
        case let n as NSNumber: return n.int64Value
        case let s as String: return Int64(s)
        default: return nil
        }
    }

    static func object(_ data: Data) throws -> [String: Any] {
        guard let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw StravaError.badResponse("not a JSON object")
        }
        return o
    }

    static func duplicateActivityID(in text: String) -> Int64? {
        // The first run of 5+ digits after the word "duplicate".
        guard let r = text.range(of: "duplicate", options: .caseInsensitive) else { return nil }
        var digits = ""
        for ch in text[r.upperBound...] {
            if ch.isASCII && ch.isNumber {
                digits.append(ch)
            } else if digits.count >= 5 {
                break
            } else {
                digits = ""
            }
        }
        return digits.count >= 5 ? Int64(digits) : nil
    }
}

public extension StravaTokens {
    init(tokenResponse data: Data, previous: StravaTokens? = nil) throws {
        let o = try StravaJSON.object(data)
        guard let access = o["access_token"] as? String,
              let refresh = o["refresh_token"] as? String,
              let expires = StravaJSON.int64(o["expires_at"]) else {
            throw StravaError.badResponse("token response is missing fields")
        }
        var name = previous?.athleteName
        var athleteID = previous?.athleteID
        if let a = o["athlete"] as? [String: Any] {
            athleteID = StravaJSON.int64(a["id"]).map { Int($0) } ?? athleteID
            let parts = [a["firstname"] as? String, a["lastname"] as? String].compactMap { $0 }.filter { !$0.isEmpty }
            if !parts.isEmpty { name = parts.joined(separator: " ") }
        }
        self.init(accessToken: access, refreshToken: refresh, expiresAt: Int(expires),
                  scope: previous?.scope, athleteID: athleteID, athleteName: name)
    }
}
