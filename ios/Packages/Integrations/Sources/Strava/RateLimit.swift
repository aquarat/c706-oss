// SPDX-License-Identifier: GPL-3.0-or-later
//
// Strava's rate limits: every response carries
//   X-RateLimit-Limit: <15-minute limit>,<daily limit>
//   X-RateLimit-Usage: <15-minute usage>,<daily usage>
// and the same pair as X-ReadRateLimit-* for read (GET) requests. The
// 15-minute windows reset at :00, :15, :30 and :45; the daily one at midnight
// UTC. A 429 means a limit is used up. The client stops sending until the
// window that is full has reset, instead of hammering the API.
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public struct RateLimitState: Sendable, Equatable {
    public var shortLimit: Int?
    public var shortUsage: Int?
    public var dailyLimit: Int?
    public var dailyUsage: Int?

    public init(shortLimit: Int? = nil, shortUsage: Int? = nil, dailyLimit: Int? = nil, dailyUsage: Int? = nil) {
        self.shortLimit = shortLimit
        self.shortUsage = shortUsage
        self.dailyLimit = dailyLimit
        self.dailyUsage = dailyUsage
    }

    static func pair(_ s: String?) -> (Int, Int)? {
        guard let s else { return nil }
        let parts = s.split(separator: ",").map { Int($0.trimmingCharacters(in: .whitespaces)) }
        guard parts.count >= 2, let a = parts[0], let b = parts[1] else { return nil }
        return (a, b)
    }

    init?(limit: String?, usage: String?) {
        guard let l = RateLimitState.pair(limit), let u = RateLimitState.pair(usage) else { return nil }
        self.init(shortLimit: l.0, shortUsage: u.0, dailyLimit: l.1, dailyUsage: u.1)
    }

    var shortFull: Bool {
        if let l = shortLimit, let u = shortUsage { return u >= l }
        return false
    }

    var dailyFull: Bool {
        if let l = dailyLimit, let u = dailyUsage { return u >= l }
        return false
    }
}

public struct RateLimiter: Sendable {
    public private(set) var overall = RateLimitState()
    public private(set) var read = RateLimitState()
    public private(set) var blockedUntil: Date?

    public init() {}

    static func nextQuarterHour(after now: Date) -> Date {
        let t = now.timeIntervalSince1970
        return Date(timeIntervalSince1970: (floor(t / 900) + 1) * 900)
    }

    static func nextUTCMidnight(after now: Date) -> Date {
        let t = now.timeIntervalSince1970
        return Date(timeIntervalSince1970: (floor(t / 86400) + 1) * 86400)
    }

    /// Nil when a request may go out now, else when it may.
    public func waitUntil(now: Date) -> Date? {
        guard let b = blockedUntil, b > now else { return nil }
        return b
    }

    /// Updates the state from a response. `isRead` is true for GET requests.
    public mutating func record(_ response: HTTPURLResponse, isRead: Bool, now: Date) {
        if let s = RateLimitState(limit: response.value(forHTTPHeaderField: "X-RateLimit-Limit"),
                                  usage: response.value(forHTTPHeaderField: "X-RateLimit-Usage")) {
            overall = s
        }
        if let s = RateLimitState(limit: response.value(forHTTPHeaderField: "X-ReadRateLimit-Limit"),
                                  usage: response.value(forHTTPHeaderField: "X-ReadRateLimit-Usage")) {
            read = s
        }
        var until: Date?
        let states = isRead ? [overall, read] : [overall]
        if states.contains(where: { $0.dailyFull }) {
            until = RateLimiter.nextUTCMidnight(after: now)
        } else if states.contains(where: { $0.shortFull }) {
            until = RateLimiter.nextQuarterHour(after: now)
        }
        if response.statusCode == 429 && until == nil {
            // A 429 without usable headers: wait for the next 15-minute window.
            until = RateLimiter.nextQuarterHour(after: now)
        }
        if let until {
            blockedUntil = max(until, blockedUntil ?? until)
        } else if let b = blockedUntil, b <= now {
            blockedUntil = nil
        }
    }
}
