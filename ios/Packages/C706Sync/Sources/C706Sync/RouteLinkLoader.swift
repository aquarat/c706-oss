// SPDX-License-Identifier: GPL-3.0-or-later
//
// Turns a link the rider typed or pasted into what the app does with it
// (decision 261229-205643-103): a GPX or FIT file to add, a Strava route to
// load through strava.com's web export (StravaExportFlow, in the app's web
// view), a link to keep with a note, or a plain problem. Redirects are
// followed here, one hop at a time, so a Strava short link stops at the
// route id (even when the next hop is `strava://routes/<id>`) and tests drive
// the whole policy with a fake fetcher, without network.
import C706Protocol
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// One response, redirects not followed.
public struct FetchedResponse: Sendable, Equatable {
    public var status: Int
    /// Header names lowercased.
    public var headers: [String: String]
    public var body: Data

    public init(status: Int, headers: [String: String] = [:], body: Data = Data()) {
        self.status = status
        self.headers = Dictionary(headers.map { ($0.key.lowercased(), $0.value) }, uniquingKeysWith: { a, _ in a })
        self.body = body
    }
}

public enum LinkFetchError: Error, Equatable {
    /// The body is longer than the limit.
    case tooLarge
}

public protocol LinkFetching: Sendable {
    /// One GET of `url` without following redirects; throws
    /// LinkFetchError.tooLarge past `maxBytes`, or the transport's error.
    func fetch(_ url: URL, maxBytes: Int) async throws -> FetchedResponse
}

public enum RouteLinkOutcome: Equatable, Sendable {
    /// A GPX or FIT file: add it to the inbox under `name`.
    case file(data: Data, name: String)
    /// Load through strava.com's web export: a route URL, or a short link the
    /// web view resolves itself when it could not be resolved here.
    case strava(URL)
    /// Not a route file: keep the link with the inbox's note.
    case keepLink(URL)
    /// Nothing added; tell the rider.
    case problem(String)
}

public struct RouteLinkLoader: Sendable {
    public let fetcher: LinkFetching
    public var maxHops = 8

    public init(fetcher: LinkFetching) {
        self.fetcher = fetcher
    }

    /// What to do with the text from the "Route link" field.
    public func load(_ text: String) async -> RouteLinkOutcome {
        guard let input = RouteLinks.parse(text) else { return .problem(RouteLinks.notALink) }
        switch input {
        case .stravaRoute(let id):
            return .strava(RouteLinks.stravaRouteURL(id: id))
        case .stravaOther:
            return .problem(RouteLinks.stravaNotARoute)
        case .stravaShortLink(let url):
            do {
                switch try await follow(url) {
                case .stravaRoute(let id): return .strava(RouteLinks.stravaRouteURL(id: id))
                case .httpStatus(let s) where s == 404 || s == 410:
                    return .problem("The Strava link does not exist (HTTP \(s)).")
                case .tooManyRedirects: return .problem(RouteLinkLoader.tooManyRedirects)
                case .file(let data, let name): return .file(data: data, name: name)
                // The landing page may need a browser (script) to reach the
                // route: let the web view try.
                case .page, .httpStatus, .tooLarge: return .strava(url)
                }
            } catch {
                return .problem(RouteLinkLoader.describe(error))
            }
        case .web(let url):
            do {
                switch try await follow(url) {
                case .file(let data, let name): return .file(data: data, name: name)
                case .stravaRoute(let id): return .strava(RouteLinks.stravaRouteURL(id: id))
                case .page: return .keepLink(url)
                case .httpStatus(let s): return .problem("The link could not be loaded (HTTP \(s)).")
                case .tooLarge: return .problem(RouteLinkLoader.tooLarge)
                case .tooManyRedirects: return .problem(RouteLinkLoader.tooManyRedirects)
                }
            } catch {
                return .problem(RouteLinkLoader.describe(error))
            }
        }
    }

    public static let tooLarge = "The file at the link is larger than the C706 takes (16 MB)."
    public static let tooManyRedirects = "The link redirects too many times."

    public static func describe(_ error: Error) -> String {
        if (error as? LinkFetchError) == .tooLarge { return tooLarge }
        if let u = error as? URLError {
            switch u.code {
            case .notConnectedToInternet, .networkConnectionLost, .dataNotAllowed:
                return "The link could not be loaded: this phone is offline."
            case .timedOut: return "The link could not be loaded: the server did not answer in time."
            case .cannotFindHost, .dnsLookupFailed: return "The link could not be loaded: its server was not found."
            case .appTransportSecurityRequiresSecureConnection, .secureConnectionFailed,
                 .serverCertificateUntrusted, .serverCertificateHasBadDate, .serverCertificateNotYetValid,
                 .serverCertificateHasUnknownRoot:
                return "The link could not be loaded: no secure connection to its server."
            default: break
            }
        }
        return "The link could not be loaded: \(error.localizedDescription)"
    }

    enum Hop: Equatable {
        case file(Data, String)
        case stravaRoute(String)
        case page
        case httpStatus(Int)
        case tooLarge
        case tooManyRedirects
    }

    /// Follows redirects from `start` until a route id, a route file, a
    /// page or an error. A page's text is searched for a route id only when
    /// the chain went through Strava (a short link's landing page).
    func follow(_ start: URL) async throws -> Hop {
        var url = start
        var viaStrava = RouteLinks.isStravaShortLink(start) || RouteLinks.isStravaHost(start)
        var hops = 0
        while true {
            if let id = RouteLinks.stravaRouteID(url) { return .stravaRoute(id) }
            let scheme = url.scheme?.lowercased()
            guard scheme == "https" || scheme == "http" else { return .page }
            let r: FetchedResponse
            do {
                r = try await fetcher.fetch(url, maxBytes: RouteLimits.maxSize)
            } catch LinkFetchError.tooLarge {
                return .tooLarge
            }
            if (300..<400).contains(r.status), let loc = r.headers["location"],
               let next = URL(string: loc, relativeTo: url)?.absoluteURL {
                hops += 1
                if hops > maxHops { return .tooManyRedirects }
                url = next
                viaStrava = viaStrava || RouteLinks.isStravaShortLink(next) || RouteLinks.isStravaHost(next)
                continue
            }
            guard (200..<300).contains(r.status) else { return .httpStatus(r.status) }
            if let fmt = RouteLinks.routeFormat(sniffing: r.body) {
                let name = RouteLinks.fileName(for: r.body, format: fmt, fromStrava: false,
                                               suggested: RouteLinks.dispositionFilename(r.headers["content-disposition"]),
                                               url: url, fallback: "route")
                return .file(r.body, name)
            }
            if viaStrava, let id = RouteLinks.stravaRouteID(inText: String(decoding: r.body.prefix(2 * 1024 * 1024), as: UTF8.self)) {
                return .stravaRoute(id)
            }
            return .page
        }
    }
}

/// LinkFetching over URLSession: redirects refused (the loader follows them
/// itself), the body capped while it arrives. No cookies, no cache.
public final class URLSessionLinkFetcher: LinkFetching, @unchecked Sendable {
    private let configuration: URLSessionConfiguration

    public init(configuration: URLSessionConfiguration? = nil) {
        let c = configuration ?? URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 30
        c.httpShouldSetCookies = false
        c.httpCookieAcceptPolicy = .never
        c.requestCachePolicy = .reloadIgnoringLocalCacheData
        self.configuration = c
    }

    public func fetch(_ url: URL, maxBytes: Int) async throws -> FetchedResponse {
        let delegate = FetchDelegate(maxBytes: maxBytes)
        let session = URLSession(configuration: configuration, delegate: delegate, delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        return try await withCheckedThrowingContinuation { cont in
            delegate.start(cont)
            var req = URLRequest(url: url)
            req.httpMethod = "GET"
            session.dataTask(with: req).resume()
        }
    }
}

private final class FetchDelegate: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private let lock = NSLock()
    private let maxBytes: Int
    private var cont: CheckedContinuation<FetchedResponse, Error>?
    private var response: HTTPURLResponse?
    private var body = Data()
    private var tooLarge = false

    init(maxBytes: Int) { self.maxBytes = maxBytes }

    func start(_ c: CheckedContinuation<FetchedResponse, Error>) {
        lock.lock(); cont = c; lock.unlock()
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        lock.lock()
        self.response = response as? HTTPURLResponse
        let big = response.expectedContentLength > Int64(maxBytes)
        if big { tooLarge = true }
        lock.unlock()
        completionHandler(big ? .cancel : .allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        lock.lock()
        body.append(data)
        let big = body.count > maxBytes
        if big { tooLarge = true }
        lock.unlock()
        if big { dataTask.cancel() }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        lock.lock()
        let c = cont
        cont = nil
        let resp = response ?? (task.response as? HTTPURLResponse)
        let big = tooLarge
        let data = body
        lock.unlock()
        guard let c else { return }
        if big {
            c.resume(throwing: LinkFetchError.tooLarge)
        } else if let error {
            c.resume(throwing: error)
        } else if let resp {
            var headers: [String: String] = [:]
            for (k, v) in resp.allHeaderFields {
                if let k = k as? String, let v = v as? String { headers[k.lowercased()] = v }
            }
            c.resume(returning: FetchedResponse(status: resp.statusCode, headers: headers, body: data))
        } else {
            c.resume(throwing: URLError(.badServerResponse))
        }
    }
}
