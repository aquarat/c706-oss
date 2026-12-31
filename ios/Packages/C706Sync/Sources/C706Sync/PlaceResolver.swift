// SPDX-License-Identifier: GPL-3.0-or-later
//
// Turns what was shared or typed into a destination: a name and a position
// (decision 261230-160000-150). In this order, stopping at the first that
// gives the place's own position:
//
//   1. the links themselves (PlaceLinks.read: !3d!4d, ?q=lat,lon, ll=, geo:)
//   2. a position written in the text or a vCard
//   3. short links and place pages: followed one redirect at a time, each
//      address read as in 1; Google's consent page is not loaded, its
//      `continue` link is read; the final page's text is searched
//   4. the geocoder (Apple's CLGeocoder in the app) on the name and address,
//      near the map's centre when the link gave one: the rider confirms
//   5. the map's centre alone: the rider confirms
//
// Network: step 3 loads only addresses on the map sites the link names
// (Google Maps, Apple Maps and their short-link hosts), over https, without
// cookies; step 4 sends the name and address to Apple. Nothing else, and
// nothing when the link carries the position.
import C706Protocol
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public struct GeocodedPlace: Equatable, Sendable {
    public var name: String?
    public var coordinate: PlaceCoordinate

    public init(name: String?, coordinate: PlaceCoordinate) {
        self.name = name
        self.coordinate = coordinate
    }
}

public protocol PlaceGeocoding: Sendable {
    /// The best match for a name or address, near `near` when given. nil
    /// when there is none; throws when the geocoder cannot be reached.
    func geocode(_ query: String, near: PlaceCoordinate?) async throws -> GeocodedPlace?
}

public struct ResolvedPlace: Equatable, Sendable {
    public enum Source: String, Codable, Sendable {
        /// Written in the link (or in a link it redirects to).
        case link
        /// Written in the shared text or a vCard.
        case text
        /// Found in the map page the link leads to.
        case page
        /// Looked up by name or address.
        case geocoder
        /// Only the centre of the map the link shows.
        case viewport
    }

    public var name: String?
    public var coordinate: PlaceCoordinate
    public var source: Source
    /// What the rider should know before sending (looked-up and rough positions).
    public var note: String?

    public init(name: String?, coordinate: PlaceCoordinate, source: Source, note: String? = nil) {
        self.name = name
        self.coordinate = coordinate
        self.source = source
        self.note = note
    }

    /// The position is not the place's own, as far as the app can tell:
    /// the rider checks it before it goes to the C706.
    public var needsConfirmation: Bool { source == .geocoder || source == .viewport }
}

public enum PlaceResolution: Equatable, Sendable {
    case found(ResolvedPlace)
    /// No position: plain text for the rider. The item is kept for a retry.
    case notFound(String)
}

public struct PlaceResolver: Sendable {
    public let fetcher: LinkFetching
    public let geocoder: PlaceGeocoding?
    public var maxHops = 6
    /// The most page bytes read when looking for a position.
    public var maxPage = 3 * 1024 * 1024
    /// A looked-up place further than this from the map's centre is not
    /// taken for the place the link shows.
    public var maxGeocodeDistance = 50_000.0

    public static let nothingFound =
        "No position was found in what was shared. Share the place again from the map, or paste its coordinates."
    public static let nothingToRead = "Nothing to read. Paste a map link or coordinates such as 51.5055, -0.0754."

    public init(fetcher: LinkFetching, geocoder: PlaceGeocoding?) {
        self.fetcher = fetcher
        self.geocoder = geocoder
    }

    public func resolve(_ raw: String) async -> PlaceResolution {
        let share = PlaceLinks.scan(raw)
        guard !share.urls.isEmpty || share.coordinate != nil || share.query != nil else {
            return .notFound(PlaceResolver.nothingToRead)
        }
        var name = share.name
        var query = share.query
        var viewport: PlaceCoordinate?
        var toFetch: [URL] = []
        // 1. the links themselves
        for url in share.urls {
            let info = PlaceLinks.read(url)
            if let p = info.place {
                return .found(ResolvedPlace(name: name ?? info.name, coordinate: p, source: .link))
            }
            name = name ?? info.name
            query = query ?? info.query
            viewport = viewport ?? info.viewport
            if info.needsFetch { toFetch.append(url) }
        }
        // 2. the text
        if let p = share.coordinate {
            return .found(ResolvedPlace(name: name, coordinate: p, source: .text))
        }
        // 3. short links and place pages
        var problem: String?
        for url in toFetch.prefix(2) {
            switch await follow(url) {
            case .place(let p, let info, let source):
                return .found(ResolvedPlace(name: name ?? info.name, coordinate: p, source: source))
            case .hints(let info):
                name = name ?? info.name
                query = query ?? info.query
                viewport = viewport ?? info.viewport
            case .problem(let text):
                problem = problem ?? text
            }
        }
        // 4. the geocoder
        if let q = query ?? name, let geocoder {
            do {
                if let g = try await geocoder.geocode(q, near: viewport),
                   viewport.map({ $0.distance(to: g.coordinate) <= maxGeocodeDistance }) ?? true {
                    let found = g.name.map { " (\($0))" } ?? ""
                    return .found(ResolvedPlace(
                        name: name ?? g.name, coordinate: g.coordinate, source: .geocoder,
                        note: "The link has no position. This one was looked up by name with Apple's geocoder\(found). Check it before sending."))
                }
                problem = problem ?? "The place's position is not in the link, and Apple's geocoder found nothing for \"\(q)\"."
            } catch {
                problem = problem
                    ?? "The place's position is not in the link, and Apple's geocoder could not be reached to look up \"\(q)\"."
            }
        }
        // 5. the map's centre
        if let v = viewport {
            return .found(ResolvedPlace(
                name: name, coordinate: v, source: .viewport,
                note: "The link gives the centre of the map it shows, not the place itself, so the position may be off. Check it before sending."))
        }
        return .notFound(problem ?? PlaceResolver.nothingFound)
    }

    enum Followed: Equatable {
        case place(PlaceCoordinate, PlaceLinkInfo, ResolvedPlace.Source)
        /// No position; a name, an address or the map's centre perhaps.
        case hints(PlaceLinkInfo)
        case problem(String)
    }

    /// Whether this resolver may load `url`: https on a map site.
    static func mayFetch(_ url: URL) -> Bool {
        guard (url.scheme ?? "").lowercased() == "https" else { return false }
        return PlaceLinks.isShortLink(url) || PlaceLinks.isGoogleMaps(url) || PlaceLinks.isAppleMaps(url)
    }

    func follow(_ start: URL) async -> Followed {
        var url = start
        var seen = PlaceLinkInfo()
        func merge(_ i: PlaceLinkInfo) {
            seen.name = seen.name ?? i.name
            seen.query = seen.query ?? i.query
            seen.viewport = seen.viewport ?? i.viewport
        }
        var hops = 0
        while true {
            if (url.scheme ?? "").lowercased() == "http", var c = URLComponents(url: url, resolvingAgainstBaseURL: false) {
                c.scheme = "https"
                url = c.url ?? url
            }
            // Google's consent page, another site, another app: not loaded.
            guard PlaceResolver.mayFetch(url) else { return .hints(seen) }
            let r: FetchedResponse
            do {
                r = try await fetcher.fetch(url, maxBytes: maxPage)
            } catch LinkFetchError.tooLarge {
                return .hints(seen)
            } catch {
                return .problem(RouteLinkLoader.describe(error))
            }
            if (300..<400).contains(r.status), let loc = r.headers["location"],
               let next = URL(string: loc, relativeTo: url)?.absoluteURL {
                let info = PlaceLinks.read(next)
                if let p = info.place {
                    merge(info)
                    return .place(p, seen, .link)
                }
                merge(info)
                hops += 1
                if hops > maxHops { return .problem(RouteLinkLoader.tooManyRedirects) }
                url = next
                continue
            }
            guard (200..<300).contains(r.status) else {
                return .problem("The link could not be loaded (HTTP \(r.status)).")
            }
            let page = PlaceLinks.read(page: String(decoding: r.body.prefix(maxPage), as: UTF8.self))
            merge(page)
            if let p = page.place { return .place(p, seen, .page) }
            return .hints(seen)
        }
    }
}
