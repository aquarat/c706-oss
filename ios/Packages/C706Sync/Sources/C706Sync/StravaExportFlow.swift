// SPDX-License-Identifier: GPL-3.0-or-later
//
// Loading a Strava route through strava.com's own GPX export in the app's
// web view (decision 261229-205643-103): no Strava API, no API key. The web
// view keeps the website's sign-in in its own data store; this app never
// sees or stores the password. This is the web view's policy, kept here so
// it is tested on Linux; the app's StravaWebLoader only forwards WebKit's
// delegate calls to it and does what it answers.
//
//   start: export URL (or a short link the web view resolves)
//   export answers with a file        -> download, check the bytes, done
//   export lands on a sign-in page    -> the rider signs in (page shown)
//   after signing in, a strava.com page -> load the export again (at most 3)
//   export lands on another page      -> failed (private, deleted, not shared)
import C706Protocol
import Foundation

public struct StravaExportFlow: Sendable, Equatable {
    public enum Phase: Sendable, Equatable {
        /// A short link is open; no route id yet.
        case resolving
        /// The export URL is loading.
        case loading
        /// A sign-in page (or a third-party sign-in) is shown to the rider.
        case signingIn
        /// strava.com answered with a file; it is downloading.
        case downloading
        case done
        case failed(String)
    }

    public enum Action: Sendable, Equatable {
        case allow
        case cancel
        /// Cancel this navigation and load the URL instead.
        case load(URL)
    }

    public enum ResponseAction: Sendable, Equatable {
        case allow
        case download
    }

    public private(set) var phase: Phase
    public private(set) var routeID: String?
    /// The first URL to load.
    public let start: URL
    private var exports = 0
    private var signedInSinceExport = false

    public static let maxExports = 3

    public static let notAvailable =
        "strava.com did not send a GPX file for this route. The route may be private, deleted or not shared with the signed-in Strava account."
    public static let notFound = "strava.com has no route at this link, or the route is private."
    public static let notARoute = "The link did not lead to a Strava route."
    public static let notGPX = "strava.com sent a file that is not a GPX route."

    public init(link: URL) {
        if let id = RouteLinks.stravaRouteID(link) {
            routeID = id
            phase = .loading
            start = RouteLinks.stravaExportURL(id: id)
            exports = 1
        } else {
            routeID = nil
            phase = .resolving
            start = link
        }
    }

    public var isFinished: Bool {
        switch phase {
        case .done, .failed: return true
        default: return false
        }
    }

    public var exportURL: URL? { routeID.map { RouteLinks.stravaExportURL(id: $0) } }

    /// A navigation the page or the rider starts. Other apps are never
    /// opened (`strava://`, App Store links); a route URL seen while
    /// resolving a short link switches to its export.
    public mutating func navigation(to url: URL, mainFrame: Bool) -> Action {
        if phase == .done { return .cancel }
        if phase == .resolving, let id = RouteLinks.stravaRouteID(url) {
            routeID = id
            phase = .loading
            exports = 1
            signedInSinceExport = false
            return .load(RouteLinks.stravaExportURL(id: id))
        }
        switch url.scheme?.lowercased() {
        case "https", "http", "about", "blob", "data": return .allow
        default: return .cancel
        }
    }

    /// A response arrives. A main-frame route file becomes a download.
    public mutating func response(url: URL?, mainFrame: Bool, mimeType: String?,
                                  contentDisposition: String?) -> ResponseAction {
        guard mainFrame, !isFinished, phase != .downloading else { return .allow }
        if RouteLinks.isRouteFileResponse(mimeType: mimeType, contentDisposition: contentDisposition, url: url) {
            phase = .downloading
            return .download
        }
        return .allow
    }

    /// A main-frame page finished loading. Returns a URL to load next.
    public mutating func pageLoaded(_ url: URL, status: Int?) -> URL? {
        switch phase {
        case .done, .failed, .downloading:
            return nil
        case .resolving:
            if RouteLinks.isStravaSitePage(url) {
                phase = .failed(StravaExportFlow.notARoute)
            }
            // Another host (the short link's landing page) may still move on
            // by script; a sign-in page waits for the rider.
            return nil
        case .loading, .signingIn:
            if !RouteLinks.isStravaSitePage(url) {
                // A strava.com sign-in page, or another host (Sign in with
                // Apple, Google, Facebook): the rider is signing in.
                phase = .signingIn
                signedInSinceExport = true
                return nil
            }
            if signedInSinceExport, exports < StravaExportFlow.maxExports, let next = exportURL {
                exports += 1
                signedInSinceExport = false
                phase = .loading
                return next
            }
            phase = .failed(status == 404 || status == 410 ? StravaExportFlow.notFound : StravaExportFlow.notAvailable)
            return nil
        }
    }

    /// The downloaded bytes: "gpx" or "fit" when they are a route (phase
    /// done), else nil (phase failed).
    public mutating func downloaded(_ data: Data) -> String? {
        guard data.count <= RouteLimits.maxSize else {
            phase = .failed("The file from strava.com is larger than the C706 takes (16 MB).")
            return nil
        }
        guard let fmt = RouteLinks.routeFormat(sniffing: data) else {
            phase = .failed(StravaExportFlow.notGPX)
            return nil
        }
        phase = .done
        return fmt
    }

    public mutating func downloadFailed(_ description: String) {
        guard !isFinished else { return }
        phase = .failed("The download from strava.com stopped: \(description)")
    }

    /// A main-frame load failed. Cancellations and the interruption WebKit
    /// reports when a response turns into a download, or a navigation is
    /// cancelled or replaced, are not failures.
    public mutating func loadFailed(domain: String, code: Int, description: String) {
        if StravaExportFlow.isBenign(domain: domain, code: code) { return }
        switch phase {
        case .done, .failed, .downloading: return
        default: phase = .failed("strava.com could not be reached: \(description)")
        }
    }

    public static func isBenign(domain: String, code: Int) -> Bool {
        // NSURLErrorCancelled; WebKitErrorFrameLoadInterruptedByPolicyChange.
        (domain == "NSURLErrorDomain" && code == -999) || (domain == "WebKitErrorDomain" && code == 102)
    }
}
