// SPDX-License-Identifier: GPL-3.0-or-later
//
// Places shared to the app (decision 261230-160000-150): the link forms in
// tables of made-up examples in the shapes Google Maps, Apple Maps and geo:
// URIs use (public landmarks only), text and vCards, the resolver with a
// fake fetcher and a fake geocoder (no network), and which shares count as
// places.
import Foundation
import XCTest
@testable import C706Sync

final class FakeGeocoder: PlaceGeocoding, @unchecked Sendable {
    private let lock = NSLock()
    var places: [String: GeocodedPlace] = [:]
    var unreachable = false
    private(set) var asked: [(String, PlaceCoordinate?)] = []

    func geocode(_ query: String, near: PlaceCoordinate?) async throws -> GeocodedPlace? {
        try lock.withLock {
            asked.append((query, near))
            if unreachable { throw URLError(.notConnectedToInternet) }
            return places[query]
        }
    }
}

final class PlaceLinkTests: XCTestCase {
    func at(_ lat: Double, _ lon: Double) -> PlaceCoordinate { PlaceCoordinate(lat: lat, lon: lon)! }

    func assertNear(_ a: PlaceCoordinate?, _ lat: Double, _ lon: Double, _ what: String,
                    file: StaticString = #filePath, line: UInt = #line) {
        guard let a else { return XCTFail("no position: \(what)", file: file, line: line) }
        XCTAssertEqual(a.lat, lat, accuracy: 1e-6, what, file: file, line: line)
        XCTAssertEqual(a.lon, lon, accuracy: 1e-6, what, file: file, line: line)
    }

    struct Case {
        var link: String
        var place: (Double, Double)?
        var viewport: (Double, Double)?
        var name: String?
        var query: String?
        var fetch = false
    }

    func check(_ cases: [Case], file: StaticString = #filePath, line: UInt = #line) {
        for c in cases {
            guard let url = URL(string: c.link) else { XCTFail("not a URL: \(c.link)", file: file, line: line); continue }
            let info = PlaceLinks.read(url)
            if let p = c.place {
                assertNear(info.place, p.0, p.1, c.link, file: file, line: line)
            } else {
                XCTAssertNil(info.place, c.link, file: file, line: line)
            }
            if let v = c.viewport {
                assertNear(info.viewport, v.0, v.1, "viewport of " + c.link, file: file, line: line)
            } else {
                XCTAssertNil(info.viewport, "viewport of " + c.link, file: file, line: line)
            }
            XCTAssertEqual(info.name, c.name, "name of " + c.link, file: file, line: line)
            XCTAssertEqual(info.query, c.query, "query of " + c.link, file: file, line: line)
            XCTAssertEqual(info.needsFetch, c.fetch, "fetch of " + c.link, file: file, line: line)
        }
    }

    // MARK: Link forms

    func testGoogleLinks() {
        check([
            // a place page: the place is !3d!4d, @ is only the map's centre
            Case(link: "https://www.google.com/maps/place/Tower+Bridge/@51.5054564,-0.0779495,17z/data=!3m1!4b1!4m6!3m5!1s0x4876034:0x4b6a9!8m2!3d51.5054564!4d-0.0753565!16zL20vMDd0?entry=ttu",
                 place: (51.5054564, -0.0753565), viewport: (51.5054564, -0.0779495), name: "Tower Bridge", query: "Tower Bridge"),
            // a country domain, a percent-encoded name
            Case(link: "https://www.google.co.uk/maps/place/Royal%20Observatory%20Greenwich/@51.4769,-0.0031,16z/data=!4m5!3m4!1s0x0:0x1!8m2!3d51.4768531!4d-0.0005",
                 place: (51.4768531, -0.0005), viewport: (51.4769, -0.0031), name: "Royal Observatory Greenwich",
                 query: "Royal Observatory Greenwich"),
            // a dropped pin: the path part is the position in degrees, minutes and seconds
            Case(link: "https://www.google.com/maps/place/51%C2%B030'03.4%22N+0%C2%B007'28.6%22W/@51.5009,-0.1272,17z/data=!3m1!4b1!4m4!3m3!8m2!3d51.5009444!4d-0.1246111",
                 place: (51.5009444, -0.1246111), viewport: (51.5009, -0.1272)),
            // the same without the data block: the path part gives it
            Case(link: "https://www.google.com/maps/place/51%C2%B030'03.4%22N+0%C2%B007'28.6%22W/",
                 place: (51.5009444, -0.1246111)),
            Case(link: "https://www.google.com/maps/place/51.5007292,-0.1246254", place: (51.5007292, -0.1246254)),
            // only the map's centre
            Case(link: "https://www.google.com/maps/@48.8583701,2.2944813,15z", viewport: (48.8583701, 2.2944813)),
            // a place page by name, no position in the address: the page is loaded
            Case(link: "https://www.google.com/maps/place/Kew+Gardens/data=!4m2!3m1!1s0x48760e:0x5f7c?entry=gps",
                 name: "Kew Gardens", query: "Kew Gardens", fetch: true),
            Case(link: "https://www.google.com/maps/place/Kew+Gardens/@51.4787,-0.2956,15z", viewport: (51.4787, -0.2956),
                 name: "Kew Gardens", query: "Kew Gardens", fetch: true),
            // ?q= forms
            Case(link: "https://www.google.com/maps?q=51.5007292,-0.1246254", place: (51.5007292, -0.1246254)),
            Case(link: "https://maps.google.com/?q=loc:48.8583701,2.2944813", place: (48.8583701, 2.2944813)),
            Case(link: "https://maps.google.com/maps?q=Eiffel+Tower,+Paris&ll=48.8566,2.3522&z=12",
                 viewport: (48.8566, 2.3522), name: "Eiffel Tower, Paris", query: "Eiffel Tower, Paris"),
            Case(link: "https://maps.google.com/?q=Brandenburg+Gate&ftid=0x47a851c6:0x1c2f", name: "Brandenburg Gate",
                 query: "Brandenburg Gate", fetch: true),
            Case(link: "https://maps.google.com/?cid=1234567890123456789", fetch: true),
            // the documented Maps URLs
            Case(link: "https://www.google.com/maps/search/?api=1&query=47.5951518%2C-122.3316393",
                 place: (47.5951518, -122.3316393)),
            Case(link: "https://www.google.com/maps/search/?api=1&query=Table+Mountain&query_place_id=ChIJabc",
                 name: "Table Mountain", query: "Table Mountain"),
            Case(link: "https://www.google.com/maps/search/Colosseum/@41.8902,12.4922,16z", viewport: (41.8902, 12.4922),
                 name: "Colosseum", query: "Colosseum"),
            Case(link: "https://www.google.com/maps/dir/?api=1&destination=-33.9628,18.4098&travelmode=bicycling",
                 place: (-33.9628, 18.4098)),
            Case(link: "https://www.google.com/maps/@?api=1&map_action=map&center=-33.9249,18.4241&zoom=12",
                 viewport: (-33.9249, 18.4241)),
            // directions: the last stop
            Case(link: "https://www.google.com/maps/dir/Hyde+Park/Regent's+Park/@51.52,-0.17,14z/data=!4m14!4m13!1m5!1m1!1s0x1:0x2!2m2!1d-0.1657!2d51.5073!1m5!1m1!1s0x3:0x4!2m2!1d-0.1534!2d51.5313!3e1",
                 place: (51.5313, -0.1534), viewport: (51.52, -0.17), name: "Regent's Park", query: "Regent's Park"),
            // short links: nothing to read, follow them
            Case(link: "https://maps.app.goo.gl/AbCdEf123456", fetch: true),
            Case(link: "https://goo.gl/maps/AbCdEf", fetch: true),
            // Google's consent page: the link behind it is read, not loaded
            Case(link: "https://consent.google.com/m?continue=https%3A%2F%2Fwww.google.com%2Fmaps%2Fplace%2FTower%2BBridge%2Fdata%3D!4m2!3m1!1s0x1%3A0x2!8m2!3d51.5054564!4d-0.0753565&gl=GB&m=0&pc=m&hl=en&src=1",
                 place: (51.5054564, -0.0753565), name: "Tower Bridge", query: "Tower Bridge"),
            // not Google Maps
            Case(link: "https://www.google.com/search?q=51.5,-0.1"),
            Case(link: "https://maps.google.example.com/?q=51.5,-0.1"),
        ])
    }

    func testAppleLinks() {
        check([
            // a place shared from Apple Maps (the older form)
            Case(link: "https://maps.apple.com/?address=Tower%20Bridge%20Rd,%20London,%20SE1%202UP,%20England&auid=1234567890&ll=51.505500,-0.075400&lsp=9902&q=Tower%20Bridge&t=m",
                 place: (51.5055, -0.0754), name: "Tower Bridge",
                 query: "Tower Bridge, Tower Bridge Rd, London, SE1 2UP, England"),
            // the unified Maps URLs
            Case(link: "https://maps.apple.com/place?address=Champ%20de%20Mars%2C%2075007%20Paris%2C%20France&coordinate=48.858370%2C2.294481&name=Eiffel%20Tower&place-id=I1234ABCD&map=explore",
                 place: (48.85837, 2.294481), name: "Eiffel Tower",
                 query: "Eiffel Tower, Champ de Mars, 75007 Paris, France"),
            // a dropped pin
            Case(link: "https://maps.apple.com/?ll=51.500729,-0.124625&q=Dropped%20Pin&t=m", place: (51.500729, -0.124625),
                 name: "Dropped Pin", query: "Dropped Pin"),
            Case(link: "https://maps.apple.com/place?coordinate=-33.962800,18.409800&name=Marked%20Location",
                 place: (-33.9628, 18.4098), name: "Marked Location"),
            // a search: only where the map looked
            Case(link: "https://maps.apple.com/?q=Brandenburg+Gate&sll=52.5163,13.3777", viewport: (52.5163, 13.3777),
                 name: "Brandenburg Gate", query: "Brandenburg Gate"),
            Case(link: "https://maps.apple.com/search?query=Colosseum&center=41.8902,12.4922", viewport: (41.8902, 12.4922),
                 name: "Colosseum", query: "Colosseum"),
            // directions
            Case(link: "https://maps.apple.com/?daddr=51.4769,-0.0005&dirflg=b", place: (51.4769, -0.0005)),
            Case(link: "https://maps.apple.com/directions?destination=Kew%20Gardens%2C%20Richmond&mode=cycling",
                 name: "Kew Gardens, Richmond", query: "Kew Gardens, Richmond"),
            Case(link: "maps://?ll=51.5055,-0.0754&q=Tower+Bridge", place: (51.5055, -0.0754), name: "Tower Bridge",
                 query: "Tower Bridge"),
            // the short link
            Case(link: "https://maps.apple/p/AbC~dEfGh12", fetch: true),
        ])
    }

    func testGeoLinks() {
        check([
            Case(link: "geo:51.5055,-0.0754", place: (51.5055, -0.0754)),
            Case(link: "geo:48.85837,2.294481,330;u=35", place: (48.85837, 2.294481)),
            Case(link: "geo:51.5055,-0.0754?z=17", place: (51.5055, -0.0754)),
            Case(link: "geo:0,0?q=51.5055,-0.0754(Tower%20Bridge)", place: (51.5055, -0.0754), name: "Tower Bridge"),
            Case(link: "geo:0,0?q=Table+Mountain", name: "Table Mountain", query: "Table Mountain"),
            Case(link: "geo:0,0"),
            Case(link: "geo:91,0"),
            Case(link: "geo:51.5,181"),
        ])
        // other schemes say nothing
        XCTAssertEqual(PlaceLinks.read(URL(string: "strava://routes/1")!), PlaceLinkInfo())
        XCTAssertEqual(PlaceLinks.read(URL(string: "https://example.com/?ll=51.5,-0.07")!), PlaceLinkInfo())
    }

    func testMapLinkHosts() {
        let yes = ["https://maps.app.goo.gl/x", "https://goo.gl/maps/x", "https://www.google.com/maps/place/X",
                   "https://google.com/maps?q=1,2", "https://maps.google.de/?q=x", "https://www.google.com.au/maps/@1,2,3z",
                   "https://www.google.co.za/maps/place/X", "https://maps.apple.com/?ll=1,2", "https://maps.apple/p/x",
                   "geo:1,2", "maps://?q=x",
                   "https://consent.google.com/m?continue=https%3A%2F%2Fwww.google.com%2Fmaps%2Fplace%2FX"]
        for s in yes { XCTAssertTrue(PlaceLinks.isMapLink(URL(string: s)!), s) }
        let no = ["https://www.google.com/search?q=x", "https://goo.gl/abc", "https://www.strava.com/routes/1",
                  "https://strava.app.link/x", "https://example.com/maps/place/X", "https://google.evil.com/maps",
                  "https://www.google.com.evil.co/maps", "https://notgoogle.com/maps", "https://maps.apple.com.evil.org/",
                  "https://consent.google.com/m?continue=https%3A%2F%2Fwww.google.com%2Fsearch", "mailto:a@example.com"]
        for s in no { XCTAssertFalse(PlaceLinks.isMapLink(URL(string: s)!), s) }
        XCTAssertTrue(PlaceLinks.isGoogleHost("www.google.de"))
        XCTAssertTrue(PlaceLinks.isGoogleHost("google.com.br"))
        XCTAssertFalse(PlaceLinks.isGoogleHost("google.photos.com"))
        XCTAssertFalse(PlaceLinks.isGoogleHost("maps.app.goo.gl"))
    }

    // MARK: Text

    func testCoordinatesInText() {
        let found: [(String, Double, Double)] = [
            ("51.5055, -0.0754", 51.5055, -0.0754),
            ("51.5055,-0.0754", 51.5055, -0.0754),
            ("51.5055 -0.0754", 51.5055, -0.0754),
            ("Tower Bridge 51.50550, -0.07540 (south tower)", 51.5055, -0.0754),
            ("-33.9628; 18.4098", -33.9628, 18.4098),
            ("51.5055° N, 0.0754° W", 51.5055, -0.0754),
            ("33.9628 S 18.4098 E", -33.9628, 18.4098),
            ("N 48.8584, E 2.2945", 48.8584, 2.2945),
            ("51°30'19.8\"N 0°04'31.4\"W", 51.5055, -0.0753889),
            ("33° 57′ 46.1″ S, 18° 24′ 35.3″ E", -33.9628056, 18.4098056),
        ]
        for (text, lat, lon) in found {
            assertNear(PlaceLinks.coordinate(inText: text), lat, lon, text)
        }
        let none = ["Flat 3, 20 High Street", "London N1, W1", "10 Downing Street, London SW1A 2AA", "51.5, -0.07",
                    "call 020 7946 0000", "1.2.3.4", "91.0000, 0.0000", "51.5055, 181.0000", "0.000, 0.000", ""]
        for text in none { XCTAssertNil(PlaceLinks.coordinate(inText: text), text) }
        // link parameters are stricter about shape, looser about decimals
        assertNear(PlaceLinks.coordinate(strict: " 51.5 , -0.07 "), 51.5, -0.07, "strict")
        assertNear(PlaceLinks.coordinate(strict: "52,13"), 52, 13, "strict whole degrees")
        XCTAssertNil(PlaceLinks.coordinate(strict: "51.5,-0.07,12"))
        XCTAssertNil(PlaceLinks.coordinate(strict: "Kew 51.5,-0.07"))
        XCTAssertNil(PlaceLinks.coordinate(inText: "Kew 51.5055, -0.0754", exact: true))
        // the integers of the link protocol and back
        let c = at(51.5883, -0.06)
        XCTAssertEqual(c.latE7, 515_883_000)
        XCTAssertEqual(c.lonE7, -600_000)
        XCTAssertEqual(PlaceCoordinate(latE7: 515_883_000, lonE7: -600_000), c)
        XCTAssertEqual(c.text, "51.58830, -0.06000")
        XCTAssertEqual(at(51.5055, -0.0754).distance(to: at(51.5055, -0.0754)), 0, accuracy: 0.01)
        // Tower Bridge to the Greenwich observatory: about 5.8 km
        XCTAssertEqual(at(51.5055, -0.0754).distance(to: at(51.4769, -0.0005)), 6090, accuracy: 150)
    }

    func testLinksInText() {
        XCTAssertEqual(PlaceLinks.links(in: "Tower Bridge\nhttps://maps.app.goo.gl/AbC123?g_st=ic.").map(\.absoluteString),
                       ["https://maps.app.goo.gl/AbC123?g_st=ic"])
        XCTAssertEqual(PlaceLinks.links(in: "see (http://maps.apple.com/?ll=51.5055,-0.0754) and geo:48.8584,2.2945!")
            .map(\.absoluteString), ["https://maps.apple.com/?ll=51.5055,-0.0754", "geo:48.8584,2.2945"])
        XCTAssertEqual(PlaceLinks.links(in: "maps.app.goo.gl/AbC123 or www.google.com/maps/place/Kew+Gardens")
            .map(\.absoluteString), ["https://maps.app.goo.gl/AbC123", "https://www.google.com/maps/place/Kew+Gardens"])
        XCTAssertEqual(PlaceLinks.links(in: "item1.URL;type=pref:https://maps.apple.com/?q=Kew").map(\.absoluteString),
                       ["https://maps.apple.com/?q=Kew"])
        XCTAssertEqual(PlaceLinks.links(in: "example.com/x and 51.5055, -0.0754 and nothing.else"), [])
        // the same link twice is one
        XCTAssertEqual(PlaceLinks.links(in: "geo:1.5,2.5 geo:1.5,2.5").count, 1)
    }

    func testScanShares() {
        // Google Maps on iOS: the name as text and the short link
        let google = PlaceLinks.scan("Tower Bridge\nhttps://maps.app.goo.gl/AbC123")
        XCTAssertEqual(google.urls.map(\.absoluteString), ["https://maps.app.goo.gl/AbC123"])
        XCTAssertEqual(google.name, "Tower Bridge")
        XCTAssertEqual(google.query, "Tower Bridge")
        XCTAssertNil(google.coordinate)
        // name, address, link; the same text twice (the share's text and its title)
        let long = PlaceLinks.scan("Kew Gardens\nKew Gardens, Richmond, London TW9 3AE\nhttps://maps.app.goo.gl/x\nKew Gardens")
        XCTAssertEqual(long.name, "Kew Gardens")
        XCTAssertEqual(long.query, "Kew Gardens, Richmond, London TW9 3AE")
        // only a position
        let bare = PlaceLinks.scan("51.5055, -0.0754")
        XCTAssertEqual(bare.coordinate, at(51.5055, -0.0754))
        XCTAssertNil(bare.name)
        XCTAssertNil(bare.query)
        XCTAssertEqual(bare.urls, [])
        // a name and a position on separate lines
        let named = PlaceLinks.scan("Cutty Sark\n51.4828, -0.0096")
        XCTAssertEqual(named.name, "Cutty Sark")
        XCTAssertEqual(named.coordinate, at(51.4828, -0.0096))
        // an address typed by hand
        let typed = PlaceLinks.scan("  10 Downing Street, London  ")
        XCTAssertEqual(typed.name, "10 Downing Street, London")
        XCTAssertEqual(typed.query, "10 Downing Street, London")
        XCTAssertNil(typed.coordinate)
        XCTAssertEqual(PlaceLinks.scan(" \n "), PlaceShare())
    }

    func testScanVCard() {
        // Apple Maps shares a vCard for a place: escaped commas, folded lines
        let card = """
        BEGIN:VCARD\r
        VERSION:3.0\r
        PRODID:-//Apple Inc.//iOS 26.0//EN\r
        N:;Tower Bridge;;;\r
        FN:Tower Bridge\r
        item1.ADR;type=WORK;type=pref:;;Tower Bridge Rd;London;;SE1 2UP;United Kingdom\r
        item2.URL;type=pref:https://maps.apple.com/?address=Tower%20Bridge%20Rd\\,%20London&ll=51.505500\\,-0.0
         75400&q=Tower Bridge\r
        END:VCARD\r

        """
        let s = PlaceLinks.scan(card)
        XCTAssertEqual(s.name, "Tower Bridge")
        XCTAssertEqual(s.query, "Tower Bridge, Tower Bridge Rd, London, SE1 2UP, United Kingdom")
        XCTAssertEqual(s.urls.count, 1)
        assertNear(s.urls.first.map(PlaceLinks.read)?.place, 51.5055, -0.0754, "the vCard's link")
        // a vCard with a GEO line and no link (both the 3.0 and the 4.0 form)
        let geo = PlaceLinks.scan("BEGIN:VCARD\nVERSION:3.0\nFN:Cutty Sark\nGEO:51.4828;-0.0096\nEND:VCARD")
        XCTAssertEqual(geo.coordinate, at(51.4828, -0.0096))
        XCTAssertEqual(geo.name, "Cutty Sark")
        XCTAssertEqual(PlaceLinks.scan("BEGIN:VCARD\nVERSION:4.0\nFN:Cutty Sark\nGEO:geo:51.4828,-0.0096\nEND:VCARD").coordinate,
                       at(51.4828, -0.0096))
        // text beside the card is read too
        let both = PlaceLinks.scan("https://maps.apple.com/?ll=48.8584,2.2945&q=Eiffel%20Tower\nBEGIN:VCARD\nFN:Eiffel Tower\nEND:VCARD")
        XCTAssertEqual(both.urls.count, 1)
        XCTAssertEqual(both.name, "Eiffel Tower")
    }

    func testPages() {
        // a place page whose markup carries the place's long link
        let google = """
        <html><head><title>Kew Gardens - Google Maps</title>
        <meta content="https://maps.google.com/maps/api/staticmap?center=51.4787%2C-0.2956&amp;zoom=15&amp;size=256x256" property="og:image">
        <meta content="Kew Gardens · Richmond, London TW9 3AE" property="og:title">
        </head><body><script>window.APP_INITIALIZATION_STATE=[["https://www.google.com/maps/place/Kew+Gardens/@51.4787,-0.2956,15z/data\\u003d!4m6!3m5!1s0x1:0x2!8m2!3d51.4787438!4d-0.2955085"]];</script></body></html>
        """
        let g = PlaceLinks.read(page: google)
        assertNear(g.place, 51.4787438, -0.2955085, "google page")
        assertNear(g.viewport, 51.4787, -0.2956, "google page centre")
        XCTAssertEqual(g.name, "Kew Gardens")
        XCTAssertEqual(g.query, "Kew Gardens, Richmond, London TW9 3AE")
        // only the preview image: the marker is the place, the centre is not
        let marker = PlaceLinks.read(page: "<meta property=\"og:image\" content=\"https://maps.google.com/maps/api/staticmap?center=48.86%2C2.29&zoom=16&markers=48.8583701%2C2.2944813&sensor=false\">")
        assertNear(marker.place, 48.8583701, 2.2944813, "marker")
        assertNear(marker.viewport, 48.86, 2.29, "centre")
        let centre = PlaceLinks.read(page: "<meta property=\"og:image\" content=\"https://maps.google.com/maps/api/staticmap?center=48.86%2C2.29&zoom=16\"><title>Google Maps</title>")
        XCTAssertNil(centre.place)
        assertNear(centre.viewport, 48.86, 2.29, "centre only")
        XCTAssertNil(centre.name)
        // a consent or error page says nothing
        XCTAssertEqual(PlaceLinks.read(page: "<html><title>Before you continue</title><body>cookies</body></html>"), PlaceLinkInfo())
        XCTAssertEqual(PlaceLinks.read(page: ""), PlaceLinkInfo())
    }

    func testWhichSharesArePlaces() {
        XCTAssertTrue(PlaceLinks.isPlaceShare(urls: ["https://maps.app.goo.gl/AbC"], texts: ["Tower Bridge"]))
        XCTAssertTrue(PlaceLinks.isPlaceShare(urls: [], texts: ["Tower Bridge https://maps.app.goo.gl/AbC"]))
        XCTAssertTrue(PlaceLinks.isPlaceShare(urls: ["https://maps.apple.com/?ll=51.5055,-0.0754&q=Tower%20Bridge"], texts: []))
        XCTAssertTrue(PlaceLinks.isPlaceShare(urls: [], texts: ["geo:51.5055,-0.0754"]))
        XCTAssertTrue(PlaceLinks.isPlaceShare(urls: [], texts: ["BEGIN:VCARD\nFN:Tower Bridge\nEND:VCARD"]))
        XCTAssertTrue(PlaceLinks.isPlaceShare(urls: [], texts: ["51.5055, -0.0754"]))
        XCTAssertTrue(PlaceLinks.isPlaceShare(urls: [], texts: ["10 Downing Street, London"]))
        // a caption beside a file is not an address; a position in it still counts
        XCTAssertFalse(PlaceLinks.isPlaceShare(urls: [], texts: ["Sunday loop"], textAlone: false))
        XCTAssertTrue(PlaceLinks.isPlaceShare(urls: [], texts: ["meet at 51.5055, -0.0754"], textAlone: false))
        // route links stay with the Routes tab
        XCTAssertFalse(PlaceLinks.isPlaceShare(urls: ["https://www.strava.com/routes/123"], texts: []))
        XCTAssertFalse(PlaceLinks.isPlaceShare(urls: ["https://strava.app.link/AbC"], texts: ["Check out my route on Strava!"]))
        XCTAssertFalse(PlaceLinks.isPlaceShare(urls: [], texts: ["Check out my route on Strava! https://strava.app.link/AbC"]))
        XCTAssertFalse(PlaceLinks.isPlaceShare(urls: ["https://example.com/route.gpx"], texts: []))
        XCTAssertFalse(PlaceLinks.isPlaceShare(urls: [], texts: []))
        XCTAssertFalse(PlaceLinks.isPlaceShare(urls: [], texts: [String(repeating: "word ", count: 100)]))
    }

    // MARK: The resolver

    func resolver(_ f: FakeFetcher = FakeFetcher(), _ g: FakeGeocoder? = FakeGeocoder()) -> PlaceResolver {
        PlaceResolver(fetcher: f, geocoder: g)
    }

    func found(_ r: PlaceResolution, file: StaticString = #filePath, line: UInt = #line) -> ResolvedPlace? {
        if case .found(let p) = r { return p }
        XCTFail("not found: \(r)", file: file, line: line)
        return nil
    }

    func testAPositionInTheLinkNeedsNoNetwork() async {
        let f = FakeFetcher()
        let g = FakeGeocoder()
        let r = resolver(f, g)
        let apple = found(await r.resolve("https://maps.apple.com/?ll=51.505500,-0.075400&q=Tower%20Bridge&t=m"))
        XCTAssertEqual(apple, ResolvedPlace(name: "Tower Bridge", coordinate: at(51.5055, -0.0754), source: .link))
        XCTAssertEqual(apple?.needsConfirmation, false)
        // the share's own text names the place
        let google = found(await r.resolve("Tower Bridge, London\nhttps://www.google.com/maps/place/Tower+Bridge/@51.5,-0.08,17z/data=!8m2!3d51.5054564!4d-0.0753565"))
        XCTAssertEqual(google?.name, "Tower Bridge, London")
        assertNear(google?.coordinate, 51.5054564, -0.0753565, "the place, not the centre")
        let geo = found(await r.resolve("geo:48.85837,2.294481"))
        XCTAssertEqual(geo, ResolvedPlace(name: nil, coordinate: at(48.85837, 2.294481), source: .link))
        let text = found(await r.resolve("Cutty Sark\n51.4828, -0.0096"))
        XCTAssertEqual(text, ResolvedPlace(name: "Cutty Sark", coordinate: at(51.4828, -0.0096), source: .text))
        XCTAssertEqual(f.asked, [])
        XCTAssertTrue(g.asked.isEmpty)
    }

    func testShortLinkResolvedByItsRedirect() async {
        let f = FakeFetcher()
        f.reply("https://maps.app.goo.gl/AbC123", 302, headers: [
            "Location": "https://www.google.com/maps/place/Tower+Bridge/@51.5054564,-0.0779495,17z/data=!4m6!3m5!1s0x1:0x2!8m2!3d51.5054564!4d-0.0753565?entry=gps"])
        let g = FakeGeocoder()
        let p = found(await resolver(f, g).resolve("Tower Bridge\nhttps://maps.app.goo.gl/AbC123"))
        XCTAssertEqual(p, ResolvedPlace(name: "Tower Bridge", coordinate: at(51.5054564, -0.0753565), source: .link))
        XCTAssertEqual(f.asked, ["https://maps.app.goo.gl/AbC123"])     // one request, the long page is not loaded
        XCTAssertTrue(g.asked.isEmpty)
        // without a name in the share, the link's own
        let q = found(await resolver(f, g).resolve("https://maps.app.goo.gl/AbC123"))
        XCTAssertEqual(q?.name, "Tower Bridge")
        // Apple's short link
        f.reply("https://maps.apple/p/AbC~dEf", 301, headers: [
            "Location": "https://maps.apple.com/place?address=Champ%20de%20Mars&coordinate=48.858370,2.294481&name=Eiffel%20Tower&place-id=I1"])
        let a = found(await resolver(f, g).resolve("https://maps.apple/p/AbC~dEf"))
        XCTAssertEqual(a, ResolvedPlace(name: "Eiffel Tower", coordinate: at(48.85837, 2.294481), source: .link))
    }

    func testShortLinkThroughSeveralRedirectsToAPage() async {
        // the short link gives a ?q=&ftid= link, that a place link without a
        // position, and the page carries it
        let f = FakeFetcher()
        f.reply("https://maps.app.goo.gl/KewKew", 302, headers: ["Location": "https://maps.google.com/?q=Kew+Gardens&ftid=0x1:0x2&entry=gps"])
        f.reply("https://maps.google.com/?q=Kew+Gardens&ftid=0x1:0x2&entry=gps", 302,
                headers: ["Location": "/maps/place/Kew+Gardens/data=!4m2!3m1!1s0x1:0x2?entry=gps"])
        f.reply("https://maps.google.com/maps/place/Kew+Gardens/data=!4m2!3m1!1s0x1:0x2?entry=gps", 200,
                body: "<html><script>\"https://www.google.com/maps/place/Kew+Gardens/@51.4787,-0.2956,15z/data=!4m6!3m5!1s0x1:0x2!8m2!3d51.4787438!4d-0.2955085\"</script></html>")
        let g = FakeGeocoder()
        let p = found(await resolver(f, g).resolve("https://maps.app.goo.gl/KewKew"))
        XCTAssertEqual(p, ResolvedPlace(name: "Kew Gardens", coordinate: at(51.4787438, -0.2955085), source: .page))
        XCTAssertEqual(f.asked.count, 3)
        XCTAssertTrue(g.asked.isEmpty)
    }

    func testConsentPageIsReadNotLoaded() async {
        let f = FakeFetcher()
        f.reply("https://maps.app.goo.gl/Consent", 302, headers: ["Location": "https://www.google.com/maps/place/Kew+Gardens/data=!4m2!3m1!1s0x1:0x2"])
        f.reply("https://www.google.com/maps/place/Kew+Gardens/data=!4m2!3m1!1s0x1:0x2", 302, headers: [
            "Location": "https://consent.google.com/m?continue=https://www.google.com/maps/place/Kew%2BGardens/data%3D!4m2!3m1!1s0x1:0x2&gl=GB"])
        let g = FakeGeocoder()
        g.places["Kew Gardens"] = GeocodedPlace(name: "Kew Gardens, Richmond", coordinate: at(51.4787, -0.2955))
        let p = found(await resolver(f, g).resolve("https://maps.app.goo.gl/Consent"))
        // no position anywhere: the name goes to the geocoder, and the rider confirms
        XCTAssertEqual(p?.source, .geocoder)
        XCTAssertEqual(p?.name, "Kew Gardens")
        XCTAssertEqual(p?.needsConfirmation, true)
        XCTAssertEqual(p?.note?.contains("Apple's geocoder (Kew Gardens, Richmond)"), true)
        XCTAssertEqual(f.asked.count, 2)                               // the consent host was never asked
        XCTAssertFalse(f.asked.contains { $0.contains("consent.google.com") })
        // a consent link that carries the position needs no geocoder
        f.reply("https://maps.app.goo.gl/Consent2", 302, headers: [
            "Location": "https://consent.google.com/m?continue=https%3A%2F%2Fwww.google.com%2Fmaps%2Fplace%2FKew%2BGardens%2Fdata%3D!8m2!3d51.4787438!4d-0.2955085"])
        let q = found(await resolver(f, g).resolve("https://maps.app.goo.gl/Consent2"))
        XCTAssertEqual(q, ResolvedPlace(name: "Kew Gardens", coordinate: at(51.4787438, -0.2955085), source: .link))
    }

    func testGeocoderForNamesAndAddresses() async {
        let g = FakeGeocoder()
        g.places["10 Downing Street, London"] = GeocodedPlace(name: "10 Downing St, London", coordinate: at(51.5034, -0.1276))
        let f = FakeFetcher()
        let typed = found(await resolver(f, g).resolve("10 Downing Street, London"))
        XCTAssertEqual(typed?.source, .geocoder)
        XCTAssertEqual(typed?.name, "10 Downing Street, London")
        XCTAssertEqual(typed?.coordinate, at(51.5034, -0.1276))
        XCTAssertEqual(typed?.needsConfirmation, true)
        XCTAssertEqual(f.asked, [])
        // the map's centre from the link goes along as a hint
        g.places["Colosseum"] = GeocodedPlace(name: "Colosseum, Rome", coordinate: at(41.8902, 12.4922))
        _ = found(await resolver(f, g).resolve("https://www.google.com/maps/search/Colosseum/@41.89,12.49,16z"))
        XCTAssertEqual(g.asked.last?.0, "Colosseum")
        XCTAssertEqual(g.asked.last?.1, at(41.89, 12.49))
        // a match far from where the link looks is not that place: the centre is used, to confirm
        g.places["Springfield"] = GeocodedPlace(name: "Springfield, Illinois", coordinate: at(39.7817, -89.6501))
        let far = found(await resolver(f, g).resolve("https://www.google.com/maps/search/Springfield/@51.54,-0.01,15z"))
        XCTAssertEqual(far?.source, .viewport)
        XCTAssertEqual(far?.coordinate, at(51.54, -0.01))
        XCTAssertEqual(far?.needsConfirmation, true)
        XCTAssertEqual(far?.note?.contains("centre of the map"), true)
    }

    func testNotFoundSaysWhy() async {
        let f = FakeFetcher()
        let g = FakeGeocoder()
        // the geocoder knows nothing
        let unknown = await resolver(f, g).resolve("Nowhere In Particular")
        XCTAssertEqual(unknown, .notFound("The place's position is not in the link, and Apple's geocoder found nothing for \"Nowhere In Particular\"."))
        // the geocoder cannot be reached
        g.unreachable = true
        let offline = await resolver(f, g).resolve("Kew Gardens")
        XCTAssertEqual(offline, .notFound("The place's position is not in the link, and Apple's geocoder could not be reached to look up \"Kew Gardens\"."))
        // a short link while offline: the link's problem is the one to tell
        f.replies["https://maps.app.goo.gl/Off"] = .failure(URLError(.notConnectedToInternet))
        let link = await resolver(f, g).resolve("Kew Gardens\nhttps://maps.app.goo.gl/Off")
        XCTAssertEqual(link, .notFound("The link could not be loaded: this phone is offline."))
        // a dead short link, nothing else to go on
        f.reply("https://maps.app.goo.gl/Dead", 404)
        let dead = await resolver(f, nil).resolve("https://maps.app.goo.gl/Dead")
        XCTAssertEqual(dead, .notFound("The link could not be loaded (HTTP 404)."))
        // a link that is not a map, and empty input
        let other = await resolver(f, nil).resolve("https://example.com/somewhere")
        XCTAssertEqual(other, .notFound(PlaceResolver.nothingFound))
        let empty = await resolver(f, nil).resolve("  ")
        XCTAssertEqual(empty, .notFound(PlaceResolver.nothingToRead))
        XCTAssertFalse(f.asked.contains { $0.contains("example.com") })
    }

    func testOnlyMapSitesAreLoaded() async {
        // a short link that redirects off the map sites is not followed there
        let f = FakeFetcher()
        f.reply("https://maps.app.goo.gl/Away", 302, headers: ["Location": "https://example.com/landing?ll=51.5,-0.07"])
        f.reply("https://example.com/landing?ll=51.5,-0.07", 200, body: "!3d51.5!4d-0.07")
        let away = await resolver(f, nil).resolve("https://maps.app.goo.gl/Away")
        XCTAssertEqual(away, .notFound(PlaceResolver.nothingFound))
        XCTAssertEqual(f.asked, ["https://maps.app.goo.gl/Away"])
        // http is asked as https
        f.reply("https://maps.app.goo.gl/Plain", 302, headers: ["Location": "http://maps.google.com/?q=51.5055,-0.0754"])
        let plain = found(await resolver(f, nil).resolve("http://maps.app.goo.gl/Plain"))
        XCTAssertEqual(plain?.coordinate, at(51.5055, -0.0754))
        // a redirect loop ends
        f.reply("https://maps.app.goo.gl/Loop", 302, headers: ["Location": "https://maps.app.goo.gl/Loop"])
        let loop = await resolver(f, nil).resolve("https://maps.app.goo.gl/Loop")
        XCTAssertEqual(loop, .notFound(RouteLinkLoader.tooManyRedirects))
        // a page too large to read is passed over
        f.reply("https://maps.app.goo.gl/Big", data: Data(repeating: 0x20, count: 4 * 1024 * 1024))
        let big = await resolver(f, nil).resolve("https://maps.app.goo.gl/Big")
        XCTAssertEqual(big, .notFound(PlaceResolver.nothingFound))
        XCTAssertFalse(PlaceResolver.mayFetch(URL(string: "http://maps.app.goo.gl/x")!))
        XCTAssertFalse(PlaceResolver.mayFetch(URL(string: "https://consent.google.com/m?continue=x")!))
        XCTAssertFalse(PlaceResolver.mayFetch(URL(string: "geo:1,2")!))
    }
}
