// SPDX-License-Identifier: GPL-3.0-or-later
//
// Route links typed or pasted on the Routes tab (decision
// 261229-205643-103): what a link is (a Strava route, a Strava short link,
// another Strava page, any other web link), the Strava route id, the URL of
// strava.com's own GPX export for it, which web responses are route files,
// and names for downloaded files. Pure functions, no network; the app's web
// view and the link loader (RouteLinkLoader) use them.
import C706Protocol
import Foundation

public enum RouteLinkInput: Equatable, Sendable {
    /// strava.com/routes/<id> (also www., and the app's `strava://routes/<id>`).
    case stravaRoute(id: String)
    /// strava.app.link/<code>: the Strava app's share link, which redirects
    /// to the route.
    case stravaShortLink(URL)
    /// A strava.com page that is not a route (an activity, a profile).
    case stravaOther(URL)
    /// Any other https link: may be a GPX or FIT file.
    case web(URL)
}

public enum RouteLinks {
    public static let notALink = "That is not a link. Paste a link that starts with https://."
    public static let stravaNotARoute =
        "This Strava link is not a route. Copy the link of a route (strava.com/routes/…)."

    /// The link in what the rider typed or pasted. Strava's share text
    /// ("Check out my route on Strava! https://strava.app.link/…") works:
    /// the first http(s) link in the text is used; a bare "strava.com/routes/1"
    /// gets https://. http becomes https (iOS loads only https by default).
    public static func parse(_ text: String) -> RouteLinkInput? {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        var candidate: Substring?
        if let r = t.range(of: "https://", options: .caseInsensitive) ?? t.range(of: "http://", options: .caseInsensitive) {
            candidate = t[r.lowerBound...].split(whereSeparator: { $0.isWhitespace || $0 == "\"" || $0 == "<" || $0 == ">" }).first
        } else if !t.isEmpty, !t.contains(where: \.isWhitespace), t.contains(".") {
            candidate = Substring("https://" + t)
        }
        guard var s = candidate.map(String.init) else { return nil }
        while let last = s.last, ".,;)!?".contains(last) { s.removeLast() }
        if s.lowercased().hasPrefix("http://") { s = "https://" + s.dropFirst("http://".count) }
        guard let url = URL(string: s), let host = url.host, !host.isEmpty, host.contains(".") else { return nil }
        return classify(url)
    }

    /// What an http(s) link is; nil for other schemes.
    public static func classify(_ url: URL) -> RouteLinkInput? {
        if let id = stravaRouteID(url) { return .stravaRoute(id: id) }
        let scheme = url.scheme?.lowercased()
        guard scheme == "https" || scheme == "http" else { return nil }
        if isStravaShortLink(url) { return .stravaShortLink(url) }
        if isStravaHost(url) { return .stravaOther(url) }
        return .web(url)
    }

    /// The route id of strava.com/routes/<id> (any strava.com host, any
    /// path with "routes/<digits>", e.g. /routes/1/export_gpx) and of
    /// strava://routes/<id>. nil for /routes/new and other pages.
    public static func stravaRouteID(_ url: URL) -> String? {
        let scheme = url.scheme?.lowercased()
        var parts: [String]
        if scheme == "strava" {
            parts = [url.host ?? ""] + url.path.split(separator: "/").map(String.init)
        } else if scheme == "https" || scheme == "http", isStravaHost(url) {
            parts = url.path.split(separator: "/").map(String.init)
        } else {
            return nil
        }
        parts = parts.filter { !$0.isEmpty }
        for (i, p) in parts.enumerated() where p.lowercased() == "routes" && i + 1 < parts.count {
            if isRouteID(parts[i + 1]) { return parts[i + 1] }
        }
        return nil
    }

    /// A route id found in a page's text (a short link's landing page
    /// carries the route's URL in its markup or script, often with escaped
    /// slashes).
    public static func stravaRouteID(inText text: String) -> String? {
        let t = text.replacingOccurrences(of: "\\/", with: "/")
            .replacingOccurrences(of: "%2F", with: "/")
            .replacingOccurrences(of: "%2f", with: "/")
            .replacingOccurrences(of: "%3A", with: ":")
            .replacingOccurrences(of: "%3a", with: ":")
        for marker in ["strava.com/routes/", "strava://routes/"] {
            var from = t.startIndex
            while let r = t.range(of: marker, options: .caseInsensitive, range: from..<t.endIndex) {
                let digits = t[r.upperBound...].prefix(while: { $0.isASCII && $0.isNumber })
                if isRouteID(String(digits)) { return String(digits) }
                from = r.upperBound
            }
        }
        return nil
    }

    public static func isStravaShortLink(_ url: URL) -> Bool {
        url.host?.lowercased() == "strava.app.link"
    }

    /// strava.com or one of its subdomains.
    public static func isStravaHost(_ url: URL) -> Bool {
        guard let h = url.host?.lowercased() else { return false }
        return h == "strava.com" || h.hasSuffix(".strava.com")
    }

    public static func stravaRouteURL(id: String) -> URL {
        URL(string: "https://www.strava.com/routes/\(id)")!
    }

    /// strava.com's own GPX export of a route (the website's "Export GPX";
    /// needs the website's sign-in, not an API key).
    public static func stravaExportURL(id: String) -> URL {
        URL(string: "https://www.strava.com/routes/\(id)/export_gpx")!
    }

    /// A strava.com sign-in page (or another strava.com host than www, such
    /// as a separate sign-in host).
    public static func isStravaSignIn(_ url: URL) -> Bool {
        guard isStravaHost(url), let h = url.host?.lowercased() else { return false }
        if h != "strava.com" && h != "www.strava.com" { return true }
        let first = url.path.split(separator: "/").first.map { $0.lowercased() } ?? ""
        return signInPaths.contains(first)
    }

    static let signInPaths: Set<String> = [
        "login", "logout", "session", "sessions", "register", "signup", "sign_up", "oauth", "auth",
        "password", "passwords", "reset_password", "forgot_password", "password_reset", "verify",
        "verification", "two_factor", "mfa", "otp", "account_recovery", "magic_link",
    ]

    /// strava.com or www.strava.com and not a sign-in page: a page the
    /// website shows when the rider is signed in (or a public page).
    public static func isStravaSitePage(_ url: URL) -> Bool {
        guard let h = url.host?.lowercased(), h == "strava.com" || h == "www.strava.com" else { return false }
        return !isStravaSignIn(url)
    }

    /// Whether a web response is a route file to download rather than a
    /// page to show: an attachment, a GPX or FIT media type, or XML / binary
    /// from an export_gpx URL. The bytes are checked afterwards.
    public static func isRouteFileResponse(mimeType: String?, contentDisposition: String?, url: URL?) -> Bool {
        if let d = contentDisposition?.lowercased().trimmingCharacters(in: .whitespaces), d.hasPrefix("attachment") {
            return true
        }
        let mime = (mimeType ?? "").lowercased()
        if fileTypes.contains(mime) { return true }
        if let path = url?.path.lowercased(), path.hasSuffix("/export_gpx") {
            return mime.contains("xml") || mime.hasSuffix("octet-stream")
        }
        return false
    }

    static let fileTypes: Set<String> = [
        "application/gpx+xml", "application/gpx", "application/vnd.ant.fit", "application/fit",
        "application/x-fit", "application/vnd.garmin.fit",
    ]

    /// "gpx" or "fit" when the bytes are one: a FIT header (".FIT" at byte
    /// 8), or a `<gpx` element near the start. Stricter than
    /// RouteLimits.format(sniffing:) (which takes any XML), because a web
    /// link may return an XML or HTML page.
    public static func routeFormat(sniffing data: Data) -> String? {
        let head = [UInt8](data.prefix(4096))
        if head.count >= 12, Array(head[8..<12]) == [0x2E, 0x46, 0x49, 0x54] { return "fit" }
        let text = String(decoding: head, as: UTF8.self)
        if text.range(of: "<gpx", options: .caseInsensitive) != nil
            || text.range(of: ":gpx ", options: .caseInsensitive) != nil {
            return "gpx"
        }
        return nil
    }

    /// The first `<name>` of a GPX (the route's or track's name), unescaped.
    public static func gpxName(_ data: Data) -> String? {
        let text = String(decoding: data.prefix(256 * 1024), as: UTF8.self)
        guard let open = text.range(of: "<name>"),
              let close = text.range(of: "</name>", range: open.upperBound..<text.endIndex) else { return nil }
        var s = String(text[open.upperBound..<close.lowerBound])
        if s.hasPrefix("<![CDATA["), s.hasSuffix("]]>") {
            s = String(s.dropFirst(9).dropLast(3))
        } else {
            for (e, c) in [("&lt;", "<"), ("&gt;", ">"), ("&quot;", "\""), ("&apos;", "'"), ("&#39;", "'"), ("&amp;", "&")] {
                s = s.replacingOccurrences(of: e, with: c)
            }
        }
        s = s.replacingOccurrences(of: "/", with: "-").replacingOccurrences(of: ":", with: "-")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return s.isEmpty ? nil : s
    }

    /// The file name in a Content-Disposition header (filename* first).
    public static func dispositionFilename(_ header: String?) -> String? {
        guard let header else { return nil }
        var plain: String?
        for part in header.split(separator: ";") {
            let kv = part.split(separator: "=", maxSplits: 1).map { $0.trimmingCharacters(in: .whitespaces) }
            guard kv.count == 2 else { continue }
            let key = kv[0].lowercased()
            var value = kv[1]
            if key == "filename*" {
                if let r = value.range(of: "''") { value = String(value[r.upperBound...]) }
                if let v = value.removingPercentEncoding, !v.isEmpty { return clean(v) }
            } else if key == "filename" {
                if value.hasPrefix("\""), value.hasSuffix("\""), value.count >= 2 {
                    value = String(value.dropFirst().dropLast())
                }
                plain = value
            }
        }
        return plain.flatMap(clean)
    }

    private static func clean(_ name: String) -> String? {
        let n = (name as NSString).lastPathComponent.trimmingCharacters(in: .whitespacesAndNewlines)
        return n.isEmpty || n == "/" ? nil : n
    }

    /// The name a downloaded route file is kept under (the device's
    /// 64-character limit and the format's extension applied): for a Strava
    /// export the GPX's own name first (Strava's file name is the same name
    /// with underscores), for other links the server's file name, then the
    /// link's last path part, then the GPX name, then `fallback`.
    public static func fileName(for data: Data, format: String, fromStrava: Bool, suggested: String?,
                                url: URL?, fallback: String) -> String {
        var candidates: [String?] = []
        let fromURL = url.flatMap { u -> String? in
            let last = u.lastPathComponent
            return last.isEmpty || last == "/" || last.lowercased() == "export_gpx" ? nil : last.removingPercentEncoding ?? last
        }
        if fromStrava {
            candidates = [gpxName(data), suggested.flatMap(clean)]
        } else {
            candidates = [suggested.flatMap(clean), fromURL, gpxName(data)]
        }
        let base = candidates.compactMap { $0 }.first { !$0.isEmpty } ?? fallback
        return RouteLimits.deviceName(base, format: format)
    }
}

extension RouteLinks {
    static func isRouteID(_ s: String) -> Bool {
        !s.isEmpty && s.count <= 20 && s.allSatisfy { $0.isASCII && $0.isNumber }
    }
}
