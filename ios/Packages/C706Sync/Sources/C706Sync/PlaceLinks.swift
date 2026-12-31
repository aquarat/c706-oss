// SPDX-License-Identifier: GPL-3.0-or-later
//
// Places shared to the app (decision 261230-160000-150): what a share from
// Google Maps or Apple Maps, a geo: URI, a vCard or plain text says about a
// place. Pure functions, no network: the link forms that carry a position
// are read here; short links and pages are followed by PlaceResolver, which
// uses these functions on every hop.
//
// The forms (docs/design/routing.md "The phone side", ios-app.md
// "Destinations"); none of them is documented by Google, and Apple
// documents only its own URL parameters, so every reader is tolerant:
//
//   Google   .../maps/place/<name>/@<lat>,<lon>,17z/data=...!3d<lat>!4d<lon>
//            the place is !3d!4d; @ is only the map's centre
//            ?q=<lat>,<lon>   ?query=   ?ll=   ?destination=   /place/<lat>,<lon>
//            /maps/search/?api=1&query=...   ?q=<name>&ftid=...   ?cid=...
//            maps.app.goo.gl/<code>, goo.gl/maps/<code>   (short: follow)
//            consent.google.com/...?continue=<the long link>
//   Apple    maps.apple.com/?ll=<lat>,<lon>&q=<name>   /place?coordinate=..&name=..
//            ?address=   ?daddr=   &sll= / center= (the map's centre)
//            maps.apple/p/<code>   (short: follow)
//   geo:     geo:<lat>,<lon>   geo:0,0?q=<lat>,<lon>(<label>)   geo:0,0?q=<text>
//   text     "51.5055, -0.0754"   "51.5055 N, 0.0754 W"   51°30'19.8"N 0°04'31.4"W
//   vCard    FN, ADR, GEO and URL lines (Apple Maps shares one for a place)
import Foundation

/// A position in degrees (WGS 84). Never out of range, and never exactly
/// 0, 0, which links use for "no position".
public struct PlaceCoordinate: Equatable, Hashable, Sendable {
    public var lat: Double
    public var lon: Double

    public init?(lat: Double, lon: Double) {
        guard lat.isFinite, lon.isFinite, abs(lat) <= 90, abs(lon) <= 180, !(lat == 0 && lon == 0) else { return nil }
        self.lat = lat
        self.lon = lon
    }

    /// From the link protocol's integers (1e-7 degrees).
    public init?(latE7: Int, lonE7: Int) {
        self.init(lat: Double(latE7) / 1e7, lon: Double(lonE7) / 1e7)
    }

    public var latE7: Int { Int((lat * 1e7).rounded()) }
    public var lonE7: Int { Int((lon * 1e7).rounded()) }

    /// Metres to another position (great circle on a sphere).
    public func distance(to o: PlaceCoordinate) -> Double {
        let r = 6_371_000.0
        let p1 = lat * .pi / 180, p2 = o.lat * .pi / 180
        let dp = p2 - p1, dl = (o.lon - lon) * .pi / 180
        let a = sin(dp / 2) * sin(dp / 2) + cos(p1) * cos(p2) * sin(dl / 2) * sin(dl / 2)
        return 2 * r * asin(min(1, a.squareRoot()))
    }

    /// "51.50550, -0.07540"
    public var text: String { String(format: "%.5f, %.5f", lat, lon) }
}

/// What one link says about a place.
public struct PlaceLinkInfo: Equatable, Sendable {
    /// The place's own position.
    public var place: PlaceCoordinate?
    /// The centre of the map the link shows: near the place, not the place.
    public var viewport: PlaceCoordinate?
    public var name: String?
    /// Text for the geocoder (a name, an address) when there is no position.
    public var query: String?
    /// A short link, or a page whose address carries no position: load it.
    public var needsFetch = false

    public init(place: PlaceCoordinate? = nil, viewport: PlaceCoordinate? = nil, name: String? = nil,
                query: String? = nil, needsFetch: Bool = false) {
        self.place = place
        self.viewport = viewport
        self.name = name
        self.query = query
        self.needsFetch = needsFetch
    }
}

/// What a whole share (links, text, a vCard) says.
public struct PlaceShare: Equatable, Sendable {
    /// The links in it, in order: map links, geo: URIs, other web links.
    public var urls: [URL] = []
    /// The first line of text that is not a link (Google Maps puts the
    /// place's name there), or a vCard's name.
    public var name: String?
    /// The text without its links, for the geocoder: name and address.
    public var query: String?
    /// A position written out in the text, or a vCard's GEO.
    public var coordinate: PlaceCoordinate?
}

public enum PlaceLinks {
    static let number = #"[+-]?\d+(?:\.\d+)?"#

    // MARK: Hosts

    /// google.com, www.google.de, maps.google.co.uk, google.com.au ...
    public static func isGoogleHost(_ host: String) -> Bool {
        var labels = host.lowercased().split(separator: ".").map(String.init)
        if let f = labels.first, f == "www" || f == "maps" || f == "consent" { labels.removeFirst() }
        guard labels.first == "google" else { return false }
        let tld = Array(labels.dropFirst())
        func letters(_ s: String, _ r: ClosedRange<Int>) -> Bool {
            r.contains(s.count) && s.allSatisfy { $0.isASCII && $0.isLetter }
        }
        switch tld.count {
        case 1: return letters(tld[0], 2...3)
        case 2: return (tld[0] == "co" || tld[0] == "com") && letters(tld[1], 2...2)
        default: return false
        }
    }

    /// A Google Maps page: maps.google.<tld>/..., or <www.>google.<tld>/maps...
    public static func isGoogleMaps(_ url: URL) -> Bool {
        guard let host = url.host?.lowercased(), isGoogleHost(host), !host.hasPrefix("consent.") else { return false }
        if host.hasPrefix("maps.") { return true }
        let path = url.path.lowercased()
        return path == "/maps" || path.hasPrefix("/maps/")
    }

    /// Google's consent page (EU and UK without cookies): its `continue`
    /// parameter holds the link it stands in front of.
    public static func isGoogleConsent(_ url: URL) -> Bool {
        guard let host = url.host?.lowercased() else { return false }
        return host.hasPrefix("consent.") && isGoogleHost(host)
    }

    public static func isAppleMaps(_ url: URL) -> Bool {
        url.host?.lowercased() == "maps.apple.com"
    }

    /// maps.app.goo.gl/<code>, goo.gl/maps/<code>, maps.apple/p/<code>.
    public static func isShortLink(_ url: URL) -> Bool {
        guard let host = url.host?.lowercased() else { return false }
        if host == "maps.app.goo.gl" || host == "maps.apple" { return true }
        return host == "goo.gl" && url.path.lowercased().hasPrefix("/maps")
    }

    /// A link this app reads a place from (and may load): a map site's
    /// link, a short link to one, a geo: URI.
    public static func isMapLink(_ url: URL) -> Bool {
        switch (url.scheme ?? "").lowercased() {
        case "geo", "maps": return true
        case "https", "http":
            if isShortLink(url) || isGoogleMaps(url) || isAppleMaps(url) { return true }
            if isGoogleConsent(url), let c = consentTarget(url) { return isMapLink(c) }
            return false
        default: return false
        }
    }

    /// The link behind Google's consent page.
    public static func consentTarget(_ url: URL) -> URL? {
        guard isGoogleConsent(url), let c = queryItems(url)["continue"] else { return nil }
        return URL(string: c)
    }

    // MARK: Links

    /// What the link itself says, without loading anything.
    public static func read(_ url: URL) -> PlaceLinkInfo {
        switch (url.scheme ?? "").lowercased() {
        case "geo": return readGeo(url)
        case "maps": return readApple(url)
        case "https", "http": break
        default: return PlaceLinkInfo()
        }
        if let target = consentTarget(url) { return read(target) }
        if isShortLink(url) { return PlaceLinkInfo(needsFetch: true) }
        if isGoogleMaps(url) { return readGoogle(url) }
        if isAppleMaps(url) { return readApple(url) }
        return PlaceLinkInfo()
    }

    static func readGoogle(_ url: URL) -> PlaceLinkInfo {
        var info = PlaceLinkInfo()
        let whole = url.absoluteString.removingPercentEncoding ?? url.absoluteString
        let segments = url.path.split(separator: "/").map { clean(String($0).replacingOccurrences(of: "+", with: " ")) }
        let isDirections = segments.contains("dir")
        // The place's own position in the data block; for directions the
        // last stop (!1d<lon>!2d<lat>).
        if let g = groups("!3d(\(number))!4d(\(number))", in: whole) {
            info.place = coordinate(g[0], g[1])
        }
        if info.place == nil, isDirections, let g = groups("!1d(\(number))!2d(\(number))", in: whole, last: true) {
            info.place = coordinate(g[1], g[0])
        }
        if let g = groups("@(\(number)),(\(number))", in: whole) {
            info.viewport = coordinate(g[0], g[1])
        }
        let items = queryItems(url)
        for key in ["q", "query", "destination", "daddr"] {
            guard let v = items[key], !v.isEmpty else { continue }
            take(v, into: &info)
            break
        }
        if info.viewport == nil {
            for key in ["ll", "center", "sll"] {
                if let v = items[key], let c = coordinate(strict: v) { info.viewport = c; break }
            }
        }
        // /maps/place/<name or position>/..., /maps/search/<text>/..., /maps/dir/<from>/<to>/...
        if let i = segments.firstIndex(where: { $0 == "place" || $0 == "search" }), i + 1 < segments.count {
            let s = segments[i + 1]
            if !s.hasPrefix("@"), !s.hasPrefix("data=") { take(s, into: &info) }
        } else if let i = segments.firstIndex(of: "dir") {
            let stops = segments[(i + 1)...].prefix { !$0.hasPrefix("@") && !$0.hasPrefix("data=") }
            if let last = stops.last { take(last, into: &info) }
        }
        if info.place == nil {
            // A place page whose address has no position (a share by name,
            // ?cid=, ?ftid=): the page itself may carry it.
            info.needsFetch = segments.contains("place") || items["cid"] != nil || items["ftid"] != nil
        }
        return info
    }

    static func readApple(_ url: URL) -> PlaceLinkInfo {
        var info = PlaceLinkInfo()
        let items = queryItems(url)
        for key in ["coordinate", "ll"] {
            if let v = items[key], let c = coordinate(strict: v) { info.place = c; break }
        }
        for key in ["daddr", "destination", "q", "query"] {
            guard let v = items[key], !v.isEmpty else { continue }
            take(v, into: &info)
            break
        }
        if let n = items["name"], !n.isEmpty { info.name = clean(n) }
        if let a = items["address"], !a.isEmpty {
            // the address finds the place better than its name alone
            let name = info.name ?? ""
            info.query = name.isEmpty || a.lowercased().hasPrefix(name.lowercased() + ",") ? clean(a) : name + ", " + clean(a)
        }
        for key in ["sll", "center", "near"] {
            if let v = items[key], let c = coordinate(strict: v) { info.viewport = c; break }
        }
        return info
    }

    /// geo:<lat>,<lon>[,<alt>][;u=..][?z=..&q=..]. Android's form
    /// geo:0,0?q=<lat>,<lon>(<label>) and geo:0,0?q=<text> too.
    static func readGeo(_ url: URL) -> PlaceLinkInfo {
        var info = PlaceLinkInfo()
        var rest = url.absoluteString
        guard rest.lowercased().hasPrefix("geo:") else { return info }
        rest.removeFirst(4)
        var query = ""
        if let q = rest.firstIndex(of: "?") {
            query = String(rest[rest.index(after: q)...])
            rest = String(rest[..<q])
        }
        let nums = (rest.split(separator: ";").first.map(String.init) ?? "").split(separator: ",").map(String.init)
        if nums.count >= 2 { info.place = coordinate(nums[0], nums[1]) }
        for pair in query.split(separator: "&") {
            let kv = pair.split(separator: "=", maxSplits: 1).map(String.init)
            guard kv.count == 2, kv[0].lowercased() == "q" else { continue }
            var v = clean(decode(kv[1]))
            if let open = v.firstIndex(of: "(") {
                var label = String(v[v.index(after: open)...])
                if label.hasSuffix(")") { label.removeLast() }
                v = clean(String(v[..<open]))
                if !clean(label).isEmpty { info.name = clean(label) }
            }
            if let c = coordinate(strict: v) {
                info.place = info.place ?? c
            } else if !v.isEmpty {
                info.name = info.name ?? v
                info.query = v
            }
        }
        return info
    }

    /// A value that is either a position ("51.5,-0.07", "loc:51.5,-0.07",
    /// degrees with minutes and seconds) or a name / address.
    static func take(_ value: String, into info: inout PlaceLinkInfo) {
        var v = clean(value)
        if v.lowercased().hasPrefix("loc:") { v = clean(String(v.dropFirst(4))) }
        guard !v.isEmpty else { return }
        if let c = coordinate(strict: v) ?? coordinate(inText: v, exact: true) {
            info.place = info.place ?? c
        } else {
            info.name = info.name ?? v
            info.query = info.query ?? v
        }
    }

    // MARK: Pages

    /// What a map page's HTML says (a short link's landing page, a place
    /// page whose address has no position): the place from a `!3d!4d` pair
    /// or the marker of the preview image, the map's centre from that
    /// image, and the page's title. Undocumented and subject to change, so
    /// each part is optional.
    public static func read(page html: String) -> PlaceLinkInfo {
        var info = PlaceLinkInfo()
        let text = html.replacingOccurrences(of: "\\u0021", with: "!")
            .replacingOccurrences(of: "%21", with: "!")
            .replacingOccurrences(of: "\\u003d", with: "=")
            .replacingOccurrences(of: "\\u0026", with: "&")
            .replacingOccurrences(of: "&amp;", with: "&")
        if let g = groups("!3d(\(number))!4d(\(number))", in: text) {
            info.place = coordinate(g[0], g[1])
        }
        if info.place == nil, let g = groups("[?&]markers=(?:[^&\"']*?(?:%7C|\\|))?(\(number))(?:%2C|,)(\(number))", in: text) {
            info.place = coordinate(g[0], g[1])
        }
        if info.place == nil, let g = groups("[?&]coordinate=(\(number))(?:%2C|,)(\(number))", in: text) {
            info.place = coordinate(g[0], g[1])
        }
        if let g = groups("[?&]center=(\(number))(?:%2C|,)(\(number))", in: text) {
            info.viewport = coordinate(g[0], g[1])
        }
        var title: String?
        if let g = groups("<meta[^>]*property=[\"']og:title[\"'][^>]*content=[\"']([^\"']+)[\"']", in: text)
            ?? groups("<meta[^>]*content=[\"']([^\"']+)[\"'][^>]*property=[\"']og:title[\"']", in: text)
            ?? groups("<title[^>]*>([^<]+)</title>", in: text) {
            title = g[0]
        }
        if var t = title {
            for (e, c) in [("&#39;", "'"), ("&quot;", "\""), ("&lt;", "<"), ("&gt;", ">")] {
                t = t.replacingOccurrences(of: e, with: c)
            }
            for suffix in [" - Google Maps", " – Google Maps", " - Apple Maps", " – Apple Maps", " on Apple Maps"] where t.hasSuffix(suffix) {
                t = String(t.dropLast(suffix.count))
            }
            t = clean(t)
            let generic: Set<String> = ["google maps", "apple maps", "maps", "before you continue",
                                        "before you continue to google maps"]
            if !t.isEmpty, !generic.contains(t.lowercased()) {
                info.query = t.replacingOccurrences(of: " · ", with: ", ")
                info.name = clean(t.components(separatedBy: " · ").first ?? t)
            }
        }
        return info
    }

    // MARK: Text

    /// A whole string that is "<lat>,<lon>" (spaces allowed), as link
    /// parameters write it.
    public static func coordinate(strict s: String) -> PlaceCoordinate? {
        guard let g = groups("^\\s*(\(number))\\s*[,;]\\s*(\(number))\\s*$", in: s) else { return nil }
        return coordinate(g[0], g[1])
    }

    /// A position written in text: two decimal numbers with at least three
    /// decimals each ("51.5055, -0.0754"), numbers with N/S and E/W, or
    /// degrees, minutes and seconds. With `exact` the text must be nothing
    /// else. Plain small numbers are not taken: "Flat 3, 20 High Street".
    public static func coordinate(inText text: String, exact: Bool = false) -> PlaceCoordinate? {
        let a = exact ? "^\\s*" : "(?<![\\d.,])"
        let z = exact ? "\\s*$" : "(?![\\d.])"
        let deg = "[°º]?"
        let sec = "(?:\"|″|'')?"
        let min = "['′’]"
        // 51°30'19.8"N 0°04'31.4"W
        if let g = groups("\(a)(\\d{1,2})\\s*[°º]\\s*(\\d{1,2})\\s*\(min)\\s*(\\d{1,2}(?:\\.\\d+)?)\\s*\(sec)\\s*([NS])"
            + "[\\s,;]*(\\d{1,3})\\s*[°º]\\s*(\\d{1,2})\\s*\(min)\\s*(\\d{1,2}(?:\\.\\d+)?)\\s*\(sec)\\s*([EW])\(z)", in: text),
           let la = dms(g[0], g[1], g[2], g[3]), let lo = dms(g[4], g[5], g[6], g[7]) {
            return PlaceCoordinate(lat: la, lon: lo)
        }
        // 51.5055 N, 0.0754 W (decimals needed: "N1, W1" are postcodes)
        if let g = groups("\(a)(\\d{1,2}\\.\\d+)\\s*\(deg)\\s*([NS])[\\s,;]+(\\d{1,3}\\.\\d+)\\s*\(deg)\\s*([EW])\(z)",
                          in: text),
           let la = Double(g[0]), let lo = Double(g[2]) {
            return PlaceCoordinate(lat: sign(g[1]) * la, lon: sign(g[3]) * lo)
        }
        // N 51.5055, W 0.0754
        let word = exact ? a : "(?<![A-Za-z\\d.,])"
        if let g = groups("\(word)([NS])\\s*(\\d{1,2}\\.\\d+)\\s*\(deg)[\\s,;]+([EW])\\s*(\\d{1,3}\\.\\d+)\\s*\(deg)\(z)",
                          in: text),
           let la = Double(g[1]), let lo = Double(g[3]) {
            return PlaceCoordinate(lat: sign(g[0]) * la, lon: sign(g[2]) * lo)
        }
        // 51.5055, -0.0754
        if let g = groups("\(a)([+-]?\\d{1,2}\\.\\d{3,})\\s*\(deg)\\s*[,;\\s]\\s*([+-]?\\d{1,3}\\.\\d{3,})\\s*\(deg)\(z)", in: text) {
            return coordinate(g[0], g[1])
        }
        return nil
    }

    /// The links in a text, in order: every http(s), geo: and maps: link,
    /// and map links written without their scheme ("maps.app.goo.gl/x").
    public static func links(in text: String) -> [URL] {
        var out: [URL] = []
        for token in text.split(whereSeparator: { $0.isWhitespace || $0 == "\"" || $0 == "<" || $0 == ">" }) {
            var s = String(token)
            let lower = s.lowercased()
            var start: String.Index?
            for scheme in ["https://", "http://", "geo:", "maps://", "maps:?"] {
                if let r = lower.range(of: scheme), start == nil || r.lowerBound < start! {
                    start = r.lowerBound
                }
            }
            if let start {
                // the same offset in `s` (lowercasing keeps ASCII offsets; other text precedes rarely)
                let offset = lower.distance(from: lower.startIndex, to: start)
                guard offset <= s.count else { continue }
                s = String(s.dropFirst(offset))
            } else {
                guard s.contains("."), s.contains("/"), let u = URL(string: "https://" + trimmed(s)), isMapLink(u) else { continue }
                s = "https://" + s
            }
            s = trimmed(s)
            if s.lowercased().hasPrefix("http://") { s = "https://" + s.dropFirst("http://".count) }
            guard let url = URL(string: s) else { continue }
            let scheme = (url.scheme ?? "").lowercased()
            if scheme == "https", (url.host ?? "").isEmpty { continue }
            if !out.contains(url) { out.append(url) }
        }
        return out
    }

    /// Reads a whole share: what the share extension stored (the links and
    /// texts of the share, one per line; a vCard as it came) or what the
    /// rider typed or pasted.
    public static func scan(_ raw: String) -> PlaceShare {
        var share = PlaceShare()
        var text = raw.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n")
        var lines: [String] = []
        var cardName: String?
        var cardAddress: String?
        if text.range(of: "BEGIN:VCARD", options: .caseInsensitive) != nil {
            // unfold continued lines, then undo the vCard escapes
            text = text.replacingOccurrences(of: "\n ", with: "").replacingOccurrences(of: "\n\t", with: "")
            var inCard = false
            var kept: [String] = []
            for line in text.components(separatedBy: "\n") {
                let upper = line.uppercased()
                if upper.hasPrefix("BEGIN:VCARD") { inCard = true; continue }
                if upper.hasPrefix("END:VCARD") { inCard = false; continue }
                guard inCard else { kept.append(line); continue }
                guard let colon = line.firstIndex(of: ":") else { continue }
                // "item1.ADR;type=WORK" -> ADR
                let head = line[..<colon].split(separator: ";").first.map(String.init) ?? ""
                let key = (head.split(separator: ".").last.map(String.init) ?? head).uppercased()
                let value = String(line[line.index(after: colon)...])
                switch key {
                case "FN":
                    cardName = cardName ?? clean(unescape(value))
                case "ADR":
                    let parts = value.replacingOccurrences(of: "\\;", with: "\u{1}").split(separator: ";")
                        .map { clean(unescape($0.replacingOccurrences(of: "\u{1}", with: ";"))) }
                        .filter { !$0.isEmpty }
                    if !parts.isEmpty { cardAddress = cardAddress ?? parts.joined(separator: ", ") }
                case "GEO":
                    let v = unescape(value)
                    if let c = coordinate(strict: v.lowercased().hasPrefix("geo:") ? String(v.dropFirst(4)) : v) {
                        share.coordinate = share.coordinate ?? c
                    }
                case "URL":
                    // one link to the line, whatever it has in it
                    kept.append(unescape(value).trimmingCharacters(in: .whitespaces).replacingOccurrences(of: " ", with: "%20"))
                default:
                    break
                }
            }
            text = kept.joined(separator: "\n")
        }
        share.urls = links(in: text)
        for line in text.components(separatedBy: "\n") {
            // the line without its links
            let words = line.split(whereSeparator: { $0.isWhitespace }).filter { w in links(in: String(w)).isEmpty }
            let rest = clean(words.joined(separator: " "))
            if !rest.isEmpty, !lines.contains(rest) { lines.append(rest) }
        }
        if share.coordinate == nil {
            for line in lines {
                if let c = coordinate(inText: line) { share.coordinate = c; break }
            }
        }
        // A line that is only a position is not a name.
        let named = lines.filter { coordinate(inText: $0, exact: true) == nil }
        if let n = cardName, !n.isEmpty {
            share.name = n
        } else if let first = named.first {
            share.name = String(first.prefix(120))
        }
        var queryParts = named
        if let a = cardAddress {
            queryParts = [cardName, a].compactMap { $0 }.filter { !$0.isEmpty }
        }
        // "Name" then "Name, street, town": the longer line says it all
        if queryParts.count >= 2, queryParts[1].lowercased().hasPrefix(queryParts[0].lowercased() + ",") { queryParts.removeFirst() }
        let q = clean(queryParts.joined(separator: ", "))
        if !q.isEmpty { share.query = String(q.prefix(300)) }
        return share
    }

    /// Whether what was shared is a place for the Destinations list, not a
    /// route link for the Routes tab: a map link or a geo: URI among the
    /// links or in the text, a vCard, a position written out; or, with
    /// `textAlone`, text without any link at all (an address shared from a
    /// note; not when a file came with it, which makes the text a caption).
    public static func isPlaceShare(urls: [String], texts: [String], textAlone: Bool = true) -> Bool {
        let all = urls.compactMap { URL(string: $0) } + texts.flatMap { links(in: $0) }
        if all.contains(where: isMapLink) { return true }
        if texts.contains(where: { $0.range(of: "BEGIN:VCARD", options: .caseInsensitive) != nil }) { return true }
        if texts.contains(where: { coordinate(inText: $0) != nil }) { return true }
        guard textAlone, all.isEmpty else { return false }
        let text = clean(texts.joined(separator: " "))
        return !text.isEmpty && text.count <= 300
    }

    // MARK: Helpers

    static func coordinate(_ lat: String, _ lon: String) -> PlaceCoordinate? {
        guard let la = Double(lat), let lo = Double(lon) else { return nil }
        return PlaceCoordinate(lat: la, lon: lo)
    }

    static func sign(_ hemisphere: String) -> Double {
        let h = hemisphere.uppercased()
        return h == "S" || h == "W" ? -1 : 1
    }

    static func dms(_ d: String, _ m: String, _ s: String, _ hemisphere: String) -> Double? {
        guard let dd = Double(d), let mm = Double(m), let ss = Double(s), mm < 60, ss < 60 else { return nil }
        return sign(hemisphere) * (dd + mm / 60 + ss / 3600)
    }

    /// The capture groups of the first (or last) match.
    static func groups(_ pattern: String, in text: String, last: Bool = false) -> [String]? {
        guard let re = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]) else { return nil }
        let ns = text as NSString
        let matches = re.matches(in: text, options: [], range: NSRange(location: 0, length: ns.length))
        guard let m = last ? matches.last : matches.first else { return nil }
        return (1..<m.numberOfRanges).map { i in
            let r = m.range(at: i)
            return r.location == NSNotFound ? "" : ns.substring(with: r)
        }
    }

    /// Query parameters, names lowercased, values decoded ("+" is a space).
    /// The first of a repeated name wins.
    static func queryItems(_ url: URL) -> [String: String] {
        var out: [String: String] = [:]
        let abs = url.absoluteString
        guard let q = abs.firstIndex(of: "?") else { return out }
        var query = String(abs[abs.index(after: q)...])
        if let hash = query.firstIndex(of: "#") { query = String(query[..<hash]) }
        for pair in query.split(separator: "&") {
            let kv = pair.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false).map(String.init)
            guard let k = kv.first, !k.isEmpty else { continue }
            let key = decode(k).lowercased()
            if out[key] == nil { out[key] = kv.count > 1 ? decode(kv[1]) : "" }
        }
        return out
    }

    static func decode(_ s: String) -> String {
        let spaced = s.replacingOccurrences(of: "+", with: " ")
        return spaced.removingPercentEncoding ?? spaced
    }

    /// One line, single spaces.
    static func clean(_ s: String) -> String {
        s.split(whereSeparator: { $0.isWhitespace || $0.isNewline }).joined(separator: " ")
    }

    static func unescape(_ s: String) -> String {
        s.replacingOccurrences(of: "\\n", with: " ").replacingOccurrences(of: "\\N", with: " ")
            .replacingOccurrences(of: "\\,", with: ",").replacingOccurrences(of: "\\;", with: ";")
            .replacingOccurrences(of: "\\:", with: ":").replacingOccurrences(of: "\\\\", with: "\\")
    }

    /// Without the punctuation a sentence puts after a link.
    static func trimmed(_ s: String) -> String {
        var t = s
        while let last = t.last, ".,;!?".contains(last) || (last == ")" && !t.contains("(")) { t.removeLast() }
        return t
    }
}
