// SPDX-License-Identifier: GPL-3.0-or-later
//
// Figures written as the C706 writes them (c706.telemetry.units), zones,
// and the calendar helpers.
import Foundation
import XCTest
@testable import C706Rides

final class FormatTests: XCTestCase {
    func text(_ q: Quantity, _ v: Double?, _ u: RideUnits = .metric) -> String {
        let (t, s) = SummaryFormat.format(q, v, u)
        return s.isEmpty ? t : t + " " + s
    }

    func testUnitsAsOnTheDevice() {
        XCTAssertEqual(text(.distance, 25400), "25.40 km")
        XCTAssertEqual(text(.distance, 99994), "99.99 km")
        XCTAssertEqual(text(.distance, 99995), "100.0 km")
        XCTAssertEqual(text(.distance, 1609.344, .imperial), "1.00 mi")
        XCTAssertEqual(text(.speed, 7.0), "25.2 km/h")
        XCTAssertEqual(text(.speed, 7.0, .imperial), "15.7 mph")
        XCTAssertEqual(text(.altitude, 100, .imperial), "328 ft")
        XCTAssertEqual(text(.altitude, -0.4), "0 m")
        XCTAssertEqual(text(.altitude, -0.5), "-1 m")
        XCTAssertEqual(text(.temperature, 20, .imperial), "68 \u{00b0}F")
        XCTAssertEqual(text(.duration, 59), "0:59")
        XCTAssertEqual(text(.duration, 3599), "59:59")
        XCTAssertEqual(text(.duration, 3600), "1:00:00")
        XCTAssertEqual(text(.duration, 36000 + 61), "10:01:01")
        XCTAssertEqual(text(.duration, -5), "0:00")
        XCTAssertEqual(text(.power, nil), "-- W")
        XCTAssertEqual(SummaryFormat.text(.power, nil as Double?, .metric), "--")
    }

    func testHeadingAndClock() {
        var s = RideSummary(id: "20261229-110000")
        s.start = 1_798_538_400                     // 2026-12-29 10:00 UTC
        s.tz = 60
        s.elapsed = 3720
        s.type = .emtb
        let (d, t) = SummaryFormat.heading(s, .metric, route: "Loop")
        XCTAssertEqual(d, "Tue 29 Dec 2026")
        XCTAssertEqual(t, "11:00 \u{2013} 12:02 \u{00b7} E-MTB \u{00b7} Loop")
        var u = RideUnits.metric
        u.clock24 = false
        XCTAssertEqual(SummaryFormat.clock(0, u), "12:00am")
        XCTAssertEqual(SummaryFormat.clock(13 * 3600 + 5 * 60, u), "1:05pm")
        XCTAssertEqual(SummaryFormat.heading(RideSummary(id: "x"), .metric).0, "Date not known")
    }

    func testUnitsFromProfileAndLocale() {
        XCTAssertEqual(RideUnits(profileUnits: "imperial", clock: "12h"),
                       RideUnits(distance: .imperial, altitude: .imperial, temperature: .imperial, clock24: false))
        XCTAssertEqual(RideUnits(profileUnits: nil, clock: nil), .metric)
        XCTAssertEqual(RideUnits.from(locale: Locale(identifier: "en_US")).distance, .imperial)
        XCTAssertEqual(RideUnits.from(locale: Locale(identifier: "en_US")).temperature, .imperial)
        XCTAssertEqual(RideUnits.from(locale: Locale(identifier: "de_DE")).distance, .metric)
    }

    func testZones() {
        let z = RideZones(hr: [93, 111, 130, 148, 167], power: [110, 150, 180, 210, 240, 300])
        XCTAssertEqual(z.zone(.hr, 0), 0)
        XCTAssertEqual(z.zone(.hr, 92), 0)
        XCTAssertEqual(z.zone(.hr, 93), 1)
        XCTAssertEqual(z.zone(.hr, 180), 5)
        XCTAssertEqual(z.zone(.power, 0), 0)
        XCTAssertEqual(z.zone(.power, 50), 1)
        XCTAssertEqual(z.zone(.power, 110), 2)
        XCTAssertEqual(z.zone(.power, 400), 7)
        XCTAssertEqual(z.bands(.hr).count, 6)
        XCTAssertEqual(z.bands(.power).first?.lo, 0)
        XCTAssertNil(z.bands(.power).last?.hi)
        XCTAssertNil(RideZones(hr: [1, 2], power: nil).hr)
        XCTAssertNil(RideZones(hr: nil, power: nil).zone(.hr, 100))
    }

    func testCalendar() {
        XCTAssertEqual(RideCalendar.daysFromCivil(1970, 1, 1), 0)
        XCTAssertEqual(RideCalendar.daysFromCivil(2000, 3, 1), 11017)
        let c = RideCalendar.civil(1_798_538_400)
        XCTAssertEqual([c.year, c.month, c.day, c.hour], [2026, 12, 29, 10])
        XCTAssertEqual(RideCalendar.idLocal("20261229-110000"), 1_798_542_000)
        XCTAssertNil(RideCalendar.idLocal("20261329-110000"))
        XCTAssertNil(RideCalendar.idLocal("ride"))
        XCTAssertEqual(Summaries.tzFromID("20261229-110000", start: 1_798_538_400), 60)
        XCTAssertEqual(Summaries.tzFromID("20261229-110000", start: 1_798_538_400 - 20 * 3600), 0)
    }

    func testValueRangeAsTheDeviceGraph() {
        XCTAssertEqual(RideSeries.valueRange(.power, [100, 200, RideSeries.noData]).lo, 0)
        let r = RideSeries.valueRange(.hr, [140, 145])
        XCTAssertEqual(r.hi - r.lo, 20 + 2 * (20 / 16 + 1))
        XCTAssertEqual(RideSeries.valueRange(.alt, [RideSeries.noData]).hi, 1)
    }
}
