// SPDX-License-Identifier: GPL-3.0-or-later
//
// Route links (decision 261229-205643-103): parsing, Strava route ids and
// export URLs, response classification, file names, the link loader's
// redirect policy with a fake fetcher, and the Strava web export flow. No
// network: nothing here reaches strava.com or any other server.
import C706Protocol
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
import XCTest
@testable import C706Sync

/// Answers from a table, by URL; records the URLs asked for.
final class FakeFetcher: LinkFetching, @unchecked Sendable {
    private let lock = NSLock()
    var replies: [String: Result<FetchedResponse, Error>] = [:]
    private(set) var asked: [String] = []

    func reply(_ url: String, _ status: Int, headers: [String: String] = [:], body: String = "") {
        replies[url] = .success(FetchedResponse(status: status, headers: headers, body: Data(body.utf8)))
    }

    func reply(_ url: String, data: Data, headers: [String: String] = [:]) {
        replies[url] = .success(FetchedResponse(status: 200, headers: headers, body: data))
    }

    func fetch(_ url: URL, maxBytes: Int) async throws -> FetchedResponse {
        let r = lock.withLock { () -> Result<FetchedResponse, Error>? in
            asked.append(url.absoluteString)
            return replies[url.absoluteString]
        }
        guard let r else { throw URLError(.cannotFindHost) }
        let resp = try r.get()
        if resp.body.count > maxBytes { throw LinkFetchError.tooLarge }
        return resp
    }
}

let sampleGPX = """
<?xml version="1.0" encoding="UTF-8"?>
<gpx creator="StravaGPX" version="1.1" xmlns="http://www.topografix.com/GPX/1/1">
 <metadata><name>Box Hill &amp; back</name></metadata>
 <trk><name>Box Hill &amp; back</name><trkseg><trkpt lat="51.5" lon="-0.1"><ele>10</ele></trkpt></trkseg></trk>
</gpx>
"""

let fitHeader = Data([0x0E, 0x10, 0x43, 0x08, 0x00, 0x00, 0x00, 0x00, 0x2E, 0x46, 0x49, 0x54, 0x00, 0x00])

final class RouteLinkTests: XCTestCase {
    func u(_ s: String) -> URL { URL(string: s)! }

    // MARK: Parsing and ids

    func testParse() {
        XCTAssertEqual(RouteLinks.parse("https://www.strava.com/routes/3141592653589793"),
                       .stravaRoute(id: "3141592653589793"))
        XCTAssertEqual(RouteLinks.parse("  strava.com/routes/42 \n"), .stravaRoute(id: "42"))
        XCTAssertEqual(RouteLinks.parse("http://www.strava.com/routes/42?share_sig=AB12"), .stravaRoute(id: "42"))
        XCTAssertEqual(RouteLinks.parse("Check out my route on Strava! https://strava.app.link/AbC12xY"),
                       .stravaShortLink(u("https://strava.app.link/AbC12xY")))
        XCTAssertEqual(RouteLinks.parse("See https://www.strava.com/routes/7."), .stravaRoute(id: "7"))
        XCTAssertEqual(RouteLinks.parse("https://www.strava.com/activities/123"),
                       .stravaOther(u("https://www.strava.com/activities/123")))
        XCTAssertEqual(RouteLinks.parse("https://www.strava.com/routes/new"),
                       .stravaOther(u("https://www.strava.com/routes/new")))
        XCTAssertEqual(RouteLinks.parse("http://example.org/a/ride.gpx"), .web(u("https://example.org/a/ride.gpx")))
        XCTAssertNil(RouteLinks.parse(""))
        XCTAssertNil(RouteLinks.parse("my favourite route"))
        XCTAssertNil(RouteLinks.parse("ftp://example.org/x.gpx"))
        XCTAssertNil(RouteLinks.parse("localhost"))
    }

    func testRouteIDs() {
        XCTAssertEqual(RouteLinks.stravaRouteID(u("https://strava.com/routes/12/export_gpx")), "12")
        XCTAssertEqual(RouteLinks.stravaRouteID(u("https://www.strava.com/athletes/9/routes/34")), "34")
        XCTAssertEqual(RouteLinks.stravaRouteID(u("strava://routes/56")), "56")
        XCTAssertNil(RouteLinks.stravaRouteID(u("https://www.strava.com/routes/new")))
        XCTAssertNil(RouteLinks.stravaRouteID(u("https://evilstrava.com/routes/1")))
        XCTAssertNil(RouteLinks.stravaRouteID(u("https://example.org/routes/1")))
        XCTAssertNil(RouteLinks.stravaRouteID(u("https://www.strava.com/routes/123456789012345678901")))
        XCTAssertEqual(RouteLinks.stravaRouteID(inText: #"{"$canonical_url":"https:\/\/www.strava.com\/routes\/3141"}"#), "3141")
        XCTAssertEqual(RouteLinks.stravaRouteID(inText: "location='strava://routes/88?x=1'"), "88")
        XCTAssertEqual(RouteLinks.stravaRouteID(inText: "u=https%3A%2F%2Fwww.strava.com%2Froutes%2F99"), "99")
        XCTAssertNil(RouteLinks.stravaRouteID(inText: "<a href=\"https://www.strava.com/routes/new\">"))
        XCTAssertEqual(RouteLinks.stravaExportURL(id: "5").absoluteString, "https://www.strava.com/routes/5/export_gpx")
        XCTAssertEqual(RouteLinks.stravaRouteURL(id: "5").absoluteString, "https://www.strava.com/routes/5")
    }

    func testSignInAndSitePages() {
        XCTAssertTrue(RouteLinks.isStravaSignIn(u("https://www.strava.com/login")))
        XCTAssertTrue(RouteLinks.isStravaSignIn(u("https://www.strava.com/session")))
        XCTAssertTrue(RouteLinks.isStravaSignIn(u("https://auth.strava.com/anything")))
        XCTAssertFalse(RouteLinks.isStravaSignIn(u("https://www.strava.com/dashboard")))
        XCTAssertTrue(RouteLinks.isStravaSitePage(u("https://www.strava.com/dashboard")))
        XCTAssertTrue(RouteLinks.isStravaSitePage(u("https://strava.com/routes/1")))
        XCTAssertFalse(RouteLinks.isStravaSitePage(u("https://www.strava.com/login")))
        XCTAssertFalse(RouteLinks.isStravaSitePage(u("https://appleid.apple.com/auth/authorize")))
    }

    // MARK: Responses and bytes

    func testFileResponses() {
        XCTAssertTrue(RouteLinks.isRouteFileResponse(mimeType: "text/html",
                                                     contentDisposition: "attachment; filename=\"a.gpx\"", url: nil))
        XCTAssertTrue(RouteLinks.isRouteFileResponse(mimeType: "application/gpx+xml", contentDisposition: nil, url: nil))
        XCTAssertTrue(RouteLinks.isRouteFileResponse(mimeType: "application/xml", contentDisposition: nil,
                                                     url: u("https://www.strava.com/routes/1/export_gpx")))
        XCTAssertTrue(RouteLinks.isRouteFileResponse(mimeType: "application/octet-stream", contentDisposition: nil,
                                                     url: u("https://www.strava.com/routes/1/export_gpx")))
        XCTAssertFalse(RouteLinks.isRouteFileResponse(mimeType: "text/html", contentDisposition: nil,
                                                      url: u("https://www.strava.com/routes/1/export_gpx")))
        XCTAssertFalse(RouteLinks.isRouteFileResponse(mimeType: "text/html", contentDisposition: "inline", url: nil))
        XCTAssertFalse(RouteLinks.isRouteFileResponse(mimeType: "application/xml", contentDisposition: nil,
                                                      url: u("https://example.org/feed")))
    }

    func testSniffing() {
        XCTAssertEqual(RouteLinks.routeFormat(sniffing: Data(sampleGPX.utf8)), "gpx")
        XCTAssertEqual(RouteLinks.routeFormat(sniffing: fitHeader), "fit")
        XCTAssertNil(RouteLinks.routeFormat(sniffing: Data("<?xml version=\"1.0\"?><rss></rss>".utf8)))
        XCTAssertNil(RouteLinks.routeFormat(sniffing: Data("<!DOCTYPE html><html><body>Log In</body></html>".utf8)))
        XCTAssertNil(RouteLinks.routeFormat(sniffing: Data()))
    }

    func testNames() {
        XCTAssertEqual(RouteLinks.gpxName(Data(sampleGPX.utf8)), "Box Hill & back")
        XCTAssertEqual(RouteLinks.gpxName(Data("<gpx><trk><name><![CDATA[A/B <loop>]]></name></trk></gpx>".utf8)),
                       "A-B <loop>")
        XCTAssertNil(RouteLinks.gpxName(Data("<gpx><trk><name> </name></trk></gpx>".utf8)))
        XCTAssertEqual(RouteLinks.dispositionFilename("attachment; filename=\"Box_Hill.gpx\""), "Box_Hill.gpx")
        XCTAssertEqual(RouteLinks.dispositionFilename("attachment; filename=x.gpx; filename*=UTF-8''Caf%C3%A9.gpx"),
                       "Café.gpx")
        XCTAssertEqual(RouteLinks.dispositionFilename("attachment; filename=\"../../etc/x.gpx\""), "x.gpx")
        XCTAssertNil(RouteLinks.dispositionFilename("inline"))
        let gpx = Data(sampleGPX.utf8)
        XCTAssertEqual(RouteLinks.fileName(for: gpx, format: "gpx", fromStrava: true, suggested: "Box_Hill_back.gpx",
                                           url: nil, fallback: "Strava route 1"), "Box Hill & back.gpx")
        XCTAssertEqual(RouteLinks.fileName(for: Data("<gpx></gpx>".utf8), format: "gpx", fromStrava: true,
                                           suggested: nil, url: nil, fallback: "Strava route 1"), "Strava route 1.gpx")
        XCTAssertEqual(RouteLinks.fileName(for: gpx, format: "gpx", fromStrava: false, suggested: nil,
                                           url: u("https://example.org/dl/Hills%20loop.gpx"), fallback: "route"),
                       "Hills loop.gpx")
        // the server says .gpx but the bytes are FIT: the sniffed format wins
        XCTAssertEqual(RouteLinks.fileName(for: fitHeader, format: "fit", fromStrava: false, suggested: "c.gpx",
                                           url: nil, fallback: "route"), "c.fit")
        XCTAssertEqual(RouteLinks.fileName(for: gpx, format: "gpx", fromStrava: false, suggested: nil,
                                           url: u("https://example.org/"), fallback: "route"), "Box Hill & back.gpx")
        let long = String(repeating: "x", count: 100)
        XCTAssertEqual(RouteLinks.fileName(for: gpx, format: "gpx", fromStrava: false, suggested: long + ".gpx",
                                           url: nil, fallback: "route").count, RouteLimits.maxName)
    }

    // MARK: The loader

    func testLoaderStravaLinksNeedNoFetch() async {
        let f = FakeFetcher()
        let loader = RouteLinkLoader(fetcher: f)
        let a = await loader.load("https://www.strava.com/routes/314")
        XCTAssertEqual(a, .strava(u("https://www.strava.com/routes/314")))
        let b = await loader.load("https://www.strava.com/activities/1")
        XCTAssertEqual(b, .problem(RouteLinks.stravaNotARoute))
        let c = await loader.load("not a link")
        XCTAssertEqual(c, .problem(RouteLinks.notALink))
        XCTAssertEqual(f.asked, [])
    }

    func testShortLinkResolvedByRedirect() async {
        let f = FakeFetcher()
        f.reply("https://strava.app.link/AbC", 307, headers: ["Location": "https://www.strava.com/routes/2718?utm=x"])
        let r = await RouteLinkLoader(fetcher: f).load("https://strava.app.link/AbC")
        XCTAssertEqual(r, .strava(u("https://www.strava.com/routes/2718")))
        // the route URL itself is not fetched: the id is enough
        XCTAssertEqual(f.asked, ["https://strava.app.link/AbC"])
    }

    func testShortLinkStopsAtTheAppScheme() async {
        let f = FakeFetcher()
        f.reply("https://strava.app.link/D", 302, headers: ["location": "/d/step2"])
        f.reply("https://strava.app.link/d/step2", 302, headers: ["location": "strava://routes/1618"])
        let r = await RouteLinkLoader(fetcher: f).load("https://strava.app.link/D")
        XCTAssertEqual(r, .strava(u("https://www.strava.com/routes/1618")))
        XCTAssertEqual(f.asked.count, 2)
    }

    func testShortLinkLandingPageWithTheRouteInIt() async {
        let f = FakeFetcher()
        f.reply("https://strava.app.link/E", 200, headers: ["Content-Type": "text/html"],
                body: #"<html><script>var d={"$fallback_url":"https:\/\/www.strava.com\/routes\/4242"};</script></html>"#)
        let r = await RouteLinkLoader(fetcher: f).load("https://strava.app.link/E")
        XCTAssertEqual(r, .strava(u("https://www.strava.com/routes/4242")))
    }

    func testShortLinkWithoutARouteGoesToTheWebView() async {
        let f = FakeFetcher()
        f.reply("https://strava.app.link/F", 200, headers: ["Content-Type": "text/html"], body: "<html>open the app</html>")
        let r = await RouteLinkLoader(fetcher: f).load("https://strava.app.link/F")
        XCTAssertEqual(r, .strava(u("https://strava.app.link/F")))
        f.reply("https://strava.app.link/G", 404)
        let g = await RouteLinkLoader(fetcher: f).load("https://strava.app.link/G")
        XCTAssertEqual(g, .problem("The Strava link does not exist (HTTP 404)."))
    }

    func testDirectFileLinks() async {
        let f = FakeFetcher()
        f.reply("https://example.org/r/download?id=3", 302, headers: ["Location": "https://cdn.example.org/f/abc"])
        f.reply("https://cdn.example.org/f/abc", data: Data(sampleGPX.utf8),
                headers: ["Content-Disposition": "attachment; filename=\"Hills.gpx\"", "Content-Type": "application/octet-stream"])
        let r = await RouteLinkLoader(fetcher: f).load("https://example.org/r/download?id=3")
        XCTAssertEqual(r, .file(data: Data(sampleGPX.utf8), name: "Hills.gpx"))

        f.reply("https://example.org/course", data: fitHeader)
        let fit = await RouteLinkLoader(fetcher: f).load("https://example.org/course")
        XCTAssertEqual(fit, .file(data: fitHeader, name: "course.fit"))
    }

    func testOtherLinksAndProblems() async {
        let f = FakeFetcher()
        // a page that mentions a Strava route is not loaded as one (not via Strava)
        f.reply("https://blog.example.org/post", 200, headers: ["Content-Type": "text/html"],
                body: "<a href=\"https://www.strava.com/routes/1\">my route</a>")
        let page = await RouteLinkLoader(fetcher: f).load("https://blog.example.org/post")
        XCTAssertEqual(page, .keepLink(u("https://blog.example.org/post")))
        // a redirect to a Strava route goes to the web export
        f.reply("https://short.example.org/x", 301, headers: ["Location": "https://www.strava.com/routes/77"])
        let toStrava = await RouteLinkLoader(fetcher: f).load("https://short.example.org/x")
        XCTAssertEqual(toStrava, .strava(u("https://www.strava.com/routes/77")))

        f.reply("https://example.org/gone.gpx", 404)
        let gone = await RouteLinkLoader(fetcher: f).load("https://example.org/gone.gpx")
        XCTAssertEqual(gone, .problem("The link could not be loaded (HTTP 404)."))

        f.reply("https://example.org/loop", 302, headers: ["Location": "https://example.org/loop"])
        let loop = await RouteLinkLoader(fetcher: f).load("https://example.org/loop")
        XCTAssertEqual(loop, .problem(RouteLinkLoader.tooManyRedirects))

        f.replies["https://example.org/huge.gpx"] = .failure(LinkFetchError.tooLarge)
        let huge = await RouteLinkLoader(fetcher: f).load("https://example.org/huge.gpx")
        XCTAssertEqual(huge, .problem(RouteLinkLoader.tooLarge))

        f.replies["https://example.org/offline.gpx"] = .failure(URLError(.notConnectedToInternet))
        let offline = await RouteLinkLoader(fetcher: f).load("https://example.org/offline.gpx")
        XCTAssertEqual(offline, .problem("The link could not be loaded: this phone is offline."))

        // an app link elsewhere is not followed
        f.reply("https://example.org/app", 302, headers: ["Location": "otherapp://open/1"])
        let app = await RouteLinkLoader(fetcher: f).load("https://example.org/app")
        XCTAssertEqual(app, .keepLink(u("https://example.org/app")))
    }

    func testURLSessionFetcherCapsTheBody() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubProtocol.self]
        let fetcher = URLSessionLinkFetcher(configuration: config)
        let ok = try await fetcher.fetch(u("https://stub.invalid/ok.gpx"), maxBytes: 1 << 20)
        XCTAssertEqual(ok.status, 200)
        XCTAssertEqual(ok.headers["content-disposition"], "attachment; filename=\"ok.gpx\"")
        XCTAssertEqual(ok.body, Data(sampleGPX.utf8))
        do {
            _ = try await fetcher.fetch(u("https://stub.invalid/ok.gpx"), maxBytes: 10)
            XCTFail("expected tooLarge")
        } catch {
            XCTAssertEqual(error as? LinkFetchError, .tooLarge)
        }
    }

    // MARK: The Strava web export flow

    func testFlowSignedIn() {
        var flow = StravaExportFlow(link: u("https://www.strava.com/routes/9"))
        XCTAssertEqual(flow.start, u("https://www.strava.com/routes/9/export_gpx"))
        XCTAssertEqual(flow.phase, .loading)
        XCTAssertEqual(flow.navigation(to: flow.start, mainFrame: true), .allow)
        XCTAssertEqual(flow.response(url: flow.start, mainFrame: true, mimeType: "application/gpx+xml",
                                     contentDisposition: "attachment; filename=\"x.gpx\""), .download)
        XCTAssertEqual(flow.phase, .downloading)
        // WebKit reports the interrupted navigation; not a failure
        flow.loadFailed(domain: "WebKitErrorDomain", code: 102, description: "Frame load interrupted")
        XCTAssertEqual(flow.phase, .downloading)
        XCTAssertEqual(flow.downloaded(Data(sampleGPX.utf8)), "gpx")
        XCTAssertEqual(flow.phase, .done)
        XCTAssertTrue(flow.isFinished)
        XCTAssertEqual(flow.navigation(to: u("https://www.strava.com/dashboard"), mainFrame: true), .cancel)
    }

    func testFlowSignInThenExportAgain() {
        var flow = StravaExportFlow(link: u("https://strava.com/routes/9"))
        // not signed in: the export redirects to the sign-in page
        XCTAssertEqual(flow.response(url: u("https://www.strava.com/login"), mainFrame: true, mimeType: "text/html",
                                     contentDisposition: nil), .allow)
        XCTAssertNil(flow.pageLoaded(u("https://www.strava.com/login"), status: 200))
        XCTAssertEqual(flow.phase, .signingIn)
        // Sign in with Apple on another host
        XCTAssertNil(flow.pageLoaded(u("https://appleid.apple.com/auth/authorize?x=1"), status: 200))
        XCTAssertEqual(flow.phase, .signingIn)
        // signed in: Strava shows the dashboard, the flow asks for the export again
        XCTAssertEqual(flow.pageLoaded(u("https://www.strava.com/dashboard"), status: 200),
                       u("https://www.strava.com/routes/9/export_gpx"))
        XCTAssertEqual(flow.phase, .loading)
        XCTAssertEqual(flow.response(url: flow.exportURL, mainFrame: true, mimeType: "application/xml",
                                     contentDisposition: nil), .download)
        XCTAssertEqual(flow.downloaded(Data(sampleGPX.utf8)), "gpx")
        XCTAssertEqual(flow.phase, .done)
    }

    func testFlowPrivateRoute() {
        // signed in, but the export lands on a page (the route's page, the dashboard)
        var flow = StravaExportFlow(link: u("https://www.strava.com/routes/9"))
        XCTAssertNil(flow.pageLoaded(u("https://www.strava.com/dashboard"), status: 200))
        XCTAssertEqual(flow.phase, .failed(StravaExportFlow.notAvailable))
        var missing = StravaExportFlow(link: u("https://www.strava.com/routes/10"))
        XCTAssertEqual(missing.response(url: missing.exportURL, mainFrame: true, mimeType: "text/html",
                                        contentDisposition: nil), .allow)
        XCTAssertNil(missing.pageLoaded(u("https://www.strava.com/routes/10/export_gpx"), status: 404))
        XCTAssertEqual(missing.phase, .failed(StravaExportFlow.notFound))
    }

    func testFlowStopsAfterThreeExports() {
        var flow = StravaExportFlow(link: u("https://www.strava.com/routes/9"))
        for _ in 0..<2 {
            XCTAssertNil(flow.pageLoaded(u("https://www.strava.com/login"), status: 200))
            XCTAssertNotNil(flow.pageLoaded(u("https://www.strava.com/dashboard"), status: 200))
        }
        XCTAssertNil(flow.pageLoaded(u("https://www.strava.com/login"), status: 200))
        XCTAssertNil(flow.pageLoaded(u("https://www.strava.com/dashboard"), status: 200))
        XCTAssertEqual(flow.phase, .failed(StravaExportFlow.notAvailable))
    }

    func testFlowResolvesAShortLinkInTheWebView() {
        var flow = StravaExportFlow(link: u("https://strava.app.link/F"))
        XCTAssertEqual(flow.phase, .resolving)
        XCTAssertEqual(flow.start, u("https://strava.app.link/F"))
        XCTAssertNil(flow.pageLoaded(u("https://strava.app.link/F"), status: 200))
        XCTAssertEqual(flow.phase, .resolving)
        // the landing page's script tries the app: the id is taken, the app not opened
        XCTAssertEqual(flow.navigation(to: u("strava://routes/31"), mainFrame: true),
                       .load(u("https://www.strava.com/routes/31/export_gpx")))
        XCTAssertEqual(flow.routeID, "31")
        XCTAssertEqual(flow.phase, .loading)
        var dead = StravaExportFlow(link: u("https://strava.app.link/G"))
        XCTAssertNil(dead.pageLoaded(u("https://www.strava.com/"), status: 200))
        XCTAssertEqual(dead.phase, .failed(StravaExportFlow.notARoute))
    }

    func testFlowNeverOpensOtherApps() {
        var flow = StravaExportFlow(link: u("https://www.strava.com/routes/9"))
        XCTAssertEqual(flow.navigation(to: u("strava://routes/9"), mainFrame: true), .cancel)
        XCTAssertEqual(flow.navigation(to: u("itms-apps://apps.apple.com/app/id426826309"), mainFrame: true), .cancel)
        XCTAssertEqual(flow.navigation(to: u("about:blank"), mainFrame: false), .allow)
        XCTAssertEqual(flow.phase, .loading)
    }

    func testFlowFailures() {
        var flow = StravaExportFlow(link: u("https://www.strava.com/routes/9"))
        flow.loadFailed(domain: "NSURLErrorDomain", code: -999, description: "cancelled")
        XCTAssertEqual(flow.phase, .loading)
        flow.loadFailed(domain: "NSURLErrorDomain", code: -1009, description: "The Internet connection appears to be offline.")
        XCTAssertEqual(flow.phase, .failed("strava.com could not be reached: The Internet connection appears to be offline."))
        var html = StravaExportFlow(link: u("https://www.strava.com/routes/9"))
        _ = html.response(url: html.exportURL, mainFrame: true, mimeType: nil, contentDisposition: "attachment")
        XCTAssertNil(html.downloaded(Data("<!DOCTYPE html><html></html>".utf8)))
        XCTAssertEqual(html.phase, .failed(StravaExportFlow.notGPX))
        var stopped = StravaExportFlow(link: u("https://www.strava.com/routes/9"))
        _ = stopped.response(url: stopped.exportURL, mainFrame: true, mimeType: "application/gpx+xml", contentDisposition: nil)
        stopped.downloadFailed("The network connection was lost.")
        XCTAssertEqual(stopped.phase, .failed("The download from strava.com stopped: The network connection was lost."))
        // sub-frame responses never download
        var sub = StravaExportFlow(link: u("https://www.strava.com/routes/9"))
        XCTAssertEqual(sub.response(url: u("https://ads.example.org/x"), mainFrame: false,
                                    mimeType: "application/octet-stream", contentDisposition: "attachment"), .allow)
    }

    // MARK: The inbox's kept Strava links

    func testInboxReplacesAKeptLink() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("c706-links-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let inbox = try RouteInbox(dir: dir)
        let link = try inbox.addLink(u("https://strava.app.link/AbC"))
        XCTAssertTrue(RouteInbox.isStravaLink(link))
        XCTAssertEqual(link.error, RouteInbox.stravaGuidance)
        let other = try inbox.addLink(u("https://example.org/page"))
        XCTAssertFalse(RouteInbox.isStravaLink(other))
        XCTAssertEqual(other.error, RouteInbox.linkNote)
        let file = try inbox.replaceLink(link.id, data: Data(sampleGPX.utf8), name: "Box Hill & back.gpx")
        XCTAssertEqual(file.state, .waiting)
        XCTAssertEqual(inbox.items().map(\.id).sorted(), [file.id, other.id].sorted())
        XCTAssertEqual(inbox.pending().map(\.id), [file.id])
    }
}

/// A URLProtocol stub for URLSessionLinkFetcher: one GPX with a file name.
final class StubProtocol: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let body = Data(sampleGPX.utf8)
        let resp = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: "HTTP/1.1",
                                   headerFields: ["Content-Disposition": "attachment; filename=\"ok.gpx\"",
                                                  "Content-Length": "\(body.count)"])!
        client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: body)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
