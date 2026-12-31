// SPDX-License-Identifier: GPL-3.0-or-later
//
// A ride's summary worked out from its FIT file the way the C706 does it
// (src/c706/record/history.py): from the session and activity messages when
// the file has a session (`from_session`), else rebuilt from the records
// (`Derive`, `recorder._Rebuild`, a "partial" summary). The same rounding,
// so the phone shows the figures the device shows for the same file.
import Foundation

/// A ride's figures in base units (s, m, m/s, W, bpm, rpm, kcal, kJ, °C);
/// nil when the ride has no such value.
public struct RideSummary: Codable, Equatable, Sendable {
    public var id: String
    /// UTC seconds of the session's start.
    public var start: Int?
    /// The ride's UTC offset in minutes (from the activity message, else from
    /// the id, which is the local start time).
    public var tz: Int
    /// Totals rebuilt from the records (the file has no session).
    public var partial: Bool
    /// The file holds less than the ride (the C706's save note).
    public var gaps: Bool
    public var size: Int?
    public var elapsed: Int?
    public var timer: Int?
    public var moving: Int?
    public var dist: Int?
    public var ascent: Int?
    public var descent: Int?
    public var speedAvg: Double?
    public var speedMax: Double?
    public var powerAvg: Int?
    public var powerMax: Int?
    public var np: Int?
    public var work: Int?
    public var hrAvg: Int?
    public var hrMax: Int?
    public var cadAvg: Int?
    public var cadMax: Int?
    public var kcal: Int?
    public var laps: Int?
    public var tss: Double?
    public var intensity: Double?
    public var altMax: Int?
    public var tempAvg: Int?
    public var tempMax: Int?
    public var type: RideType?

    public init(id: String) {
        self.id = id
        tz = 0
        partial = false
        gaps = false
    }

    /// Local seconds of the start (its own offset), as summary.local_of.
    public var localStart: Int? { start.map { $0 + tz * 60 } }
}

/// One record of the file in the units the FIT file stores.
public struct RideSample: Equatable, Sendable {
    public var timestamp: Int?           // FIT seconds
    public var lat: Double?              // degrees
    public var lon: Double?
    public var distance: Int?            // cm
    public var altitude: Int?            // (m + 500) x 5
    public var speed: Int?               // mm/s
    public var hr: Int?                  // bpm
    public var cadence: Int?             // rpm
    public var power: Int?               // W
    public var temperature: Int?         // °C

    public var altitudeM: Double? { altitude.map { Double($0) / 5.0 - 500.0 } }
}

public struct RideLap: Equatable, Sendable {
    public var index: Int
    public var startTime: Int?           // FIT seconds
    public var elapsed: Int?             // s
    public var timer: Int?               // s
    public var dist: Int?                // m
    public var speedAvg: Double?         // m/s
    public var hrAvg: Int?
    public var powerAvg: Int?
    public var ascent: Int?
}

public struct RideEvent: Equatable, Sendable {
    public var timestamp: Int?           // FIT seconds
    public var event: Int?               // 0 timer, 9 lap, 42/43 gears, ...
    public var type: Int?                // 0 start, 1 stop, 3 marker, 4 stop_all

    public var isTimerStart: Bool { event == 0 && type == 0 }
    public var isTimerStop: Bool { event == 0 && (type == 1 || type == 4) }
}

/// The rider's zone references the file was recorded with (zones_target).
public struct ZonesTarget: Equatable, Sendable {
    public var maxHR: Int?
    public var thresholdHR: Int?
    public var ftp: Int?
    /// 1: % of max HR, 3: % of LTHR (FIT hr_zone_calc).
    public var hrCalc: Int?
}

/// The C706's save note: the file holds `records` records of the `seconds`
/// the ride recorded.
public struct SaveNote: Equatable, Sendable {
    public var records: Int
    public var seconds: Int
    public var failedWrites: Int?
}

/// A ride's FIT file read for the summary screen.
public struct RideFile: Sendable {
    public var id: String
    public var size: Int
    public var fit: FITFile
    public var summary: RideSummary
    public var samples: [RideSample]
    public var laps: [RideLap]
    public var events: [RideEvent]
    public var sessions: Int
    public var zonesTarget: ZonesTarget?
    public var saveNote: SaveNote?
    /// Seconds in HR zones 0..5 and power zones 0..7 from the session, when
    /// the file has them.
    public var hrZoneSeconds: [Int]?
    public var powerZoneSeconds: [Int]?
    /// The sport message's sport / sub_sport.
    public var sport: (Int?, Int?)

    /// keepMessages: false drops the decoded messages once the samples,
    /// laps and events are taken (less memory for a long ride on screen).
    public init(data: Data, id: String, keepMessages: Bool = true) throws {
        var f = try FIT.read(data)
        self.id = id
        size = data.count
        fit = f
        var samples: [RideSample] = []
        var laps: [RideLap] = []
        var events: [RideEvent] = []
        var sessions = 0
        var zt: ZonesTarget?
        var note: SaveNote?
        var sport: (Int?, Int?) = (nil, nil)
        for m in f.messages {
            switch m.global {
            case FIT.record:
                samples.append(RideFile.sample(m))
            case FIT.lap:
                laps.append(RideLap(index: laps.count, startTime: m.int(2), elapsed: Summaries.ms(m.int(7)),
                                    timer: Summaries.ms(m.int(8)), dist: m.int(9).map { ($0 + 50) / 100 },
                                    speedAvg: m.int(13).map { Double($0) / 1000.0 }, hrAvg: m.int(15),
                                    powerAvg: m.int(19), ascent: m.int(21)))
            case FIT.event:
                events.append(RideEvent(timestamp: m.int(253), event: m.int(0), type: m.int(1)))
            case FIT.session:
                sessions += 1
            case FIT.zonesTarget:
                zt = ZonesTarget(maxHR: m.int(1), thresholdHR: m.int(2), ftp: m.int(3), hrCalc: m.int(5))
            case FIT.sport:
                sport = (m.int(0), m.int(1))
            case FIT.saveNote:
                if m[3]?.int == FIT.saveMagic, let n = m.int(0), let t = m.int(1) {
                    note = SaveNote(records: n, seconds: t, failedWrites: m.int(2))
                }
            default:
                break
            }
        }
        self.samples = samples
        self.laps = laps
        self.events = events
        self.sessions = sessions
        zonesTarget = zt
        saveNote = note
        self.sport = sport
        if let s = f.last(FIT.session) {
            summary = Summaries.fromSession(s, activity: f.last(FIT.activity), id: id, size: data.count)
            summary.gaps = note != nil
            hrZoneSeconds = s[65]?.ints.map { $0.map { Int(clamping: (($0 ?? 0) + 500) / 1000) } }
            powerZoneSeconds = s[68]?.ints.map { $0.map { Int(clamping: (($0 ?? 0) + 500) / 1000) } }
        } else {
            summary = Summaries.rebuild(f, id: id, size: data.count)
            hrZoneSeconds = nil
            powerZoneSeconds = nil
        }
        if !keepMessages {
            f.messages = []
            fit = f
        }
    }

    static func sample(_ m: FITMessage) -> RideSample {
        let semi = 180.0 / 2_147_483_648.0
        return RideSample(timestamp: m.int(253), lat: m.int(0).map { Double($0) * semi },
                          lon: m.int(1).map { Double($0) * semi }, distance: m.int(5),
                          altitude: m.int(2), speed: m.int(6), hr: m.int(3), cadence: m.int(4),
                          power: m.int(7), temperature: m.int(13))
    }

    /// The positions of the records, in order.
    public var track: [(lat: Double, lon: Double)] {
        samples.compactMap { s in
            guard let la = s.lat, let lo = s.lon, abs(la) <= 90, abs(lo) <= 180 else { return nil }
            return (la, lo)
        }
    }

    /// At most `limit` positions, evenly picked, the first and last kept.
    public func track(limit: Int) -> [(lat: Double, lon: Double)] {
        let t = track
        guard t.count > limit, limit >= 2 else { return t }
        var out: [(lat: Double, lon: Double)] = []
        out.reserveCapacity(limit)
        for i in 0..<limit { out.append(t[i * (t.count - 1) / (limit - 1)]) }
        return out
    }
}

enum Summaries {
    /// (v + 500) // 1000 of milliseconds: seconds, as history._s.
    static func ms(_ v: Int?) -> Int? { v.map { floorDiv($0 + 500, 1000) } }

    static func floorDiv(_ a: Int, _ b: Int) -> Int {
        let q = a / b
        return (a % b != 0 && (a < 0) != (b < 0)) ? q - 1 : q
    }

    /// Python's int(v + 0.5) for v >= 0, -int(-v + 0.5) below (recorder._clip
    /// without the limits).
    static func roundHalfAway(_ v: Double) -> Int {
        v >= 0 ? Int(v + 0.5) : -Int(-v + 0.5)
    }

    /// history.tz_from_id: the id is the local start time; the difference to
    /// the UTC start rounded to 15 minutes, 0 beyond 14 hours.
    static func tzFromID(_ id: String, start: Int?) -> Int {
        guard let loc = RideCalendar.idLocal(id), let start, start != 0 else { return 0 }
        let d = loc - start
        let q = d >= 0 ? (d + 450) / 900 : -((-d + 450) / 900)
        if q > 56 || q < -56 { return 0 }
        return q * 15
    }

    /// history.from_session.
    static func fromSession(_ f: FITMessage, activity act: FITMessage?, id: String, size: Int?) -> RideSummary {
        var s = RideSummary(id: id)
        if let st = f.int(2), st != 0 { s.start = st + FIT.epochUnix }
        var tz: Int?
        if let act, let ts = act.int(253), let lt = act.int(5), ts != 0, lt != 0, lt != ts {
            let d = lt - ts
            tz = d >= 0 ? (d + 30) / 60 : -((-d + 30) / 60)
        }
        s.tz = tz ?? tzFromID(id, start: s.start)
        s.size = size
        s.elapsed = ms(f.int(7))
        s.timer = ms(f.int(8))
        s.moving = ms(f.int(59))
        s.dist = f.int(9).map { floorDiv($0 + 50, 100) }
        s.ascent = f.int(22)
        s.descent = f.int(23)
        s.speedAvg = f.int(14).map { Double($0) / 1000.0 }
        s.speedMax = f.int(15).map { Double($0) / 1000.0 }
        s.powerAvg = f.int(20)
        s.powerMax = f.int(21)
        s.np = f.int(34)
        s.work = f.int(48).map { floorDiv($0 + 500, 1000) }
        s.hrAvg = f.int(16)
        s.hrMax = f.int(17)
        s.cadAvg = f.int(18)
        s.cadMax = f.int(19)
        if let k = f.int(11), k != 0 { s.kcal = k }
        s.laps = f.int(26)
        s.tss = f.int(35).map { Double($0) / 10.0 }
        s.intensity = f.int(36).map { Double($0) / 1000.0 }
        s.altMax = f.int(50).map { floorDiv($0 + 2, 5) - 500 }
        s.tempAvg = f.int(57)
        s.tempMax = f.int(58)
        s.type = RideType.fromFIT(sport: f.int(5), subSport: f.int(6))
        return s
    }

    /// Totals of a file without a session, from its records: history.Derive
    /// with recorder._Rebuild, then the rounding of the session message the
    /// recorder would write for them (history.from_acc, no rider profile).
    static func rebuild(_ file: FITFile, id: String, size: Int) -> RideSummary {
        var firstTS: Int?
        var lastTS: Int?
        var sport: (Int, Int)?
        var laps = 0
        var lapTimer = 0
        // the ride's accumulator (telemetry.ride.Acc)
        var startUTC: Int?
        var rec0 = false
        var timerMS = 0
        var elapsedMS = 0
        var movingMS = 0
        var distMM = 0
        var speedMax = 0.0
        var hrSum = 0, hrN = 0, hrMax = 0
        var cadSum = 0, cadNZ = 0, cadMax = 0
        var pwrSum = 0, pwrN = 0, pwrMax = 0, workJ = 0, mkcal = 0
        var npWindow: [Int] = []
        var npMean4 = 0.0, npN = 0
        var ascent = 0.0, descent = 0.0
        var altRef: Double?
        var altMax: Double?
        var tempSum = 0.0, tempN = 0
        var tempMax: Int?
        for m in file.messages {
            let t = m.int(253)
            if let t {
                if firstTS == nil { firstTS = t }
                lastTS = t
            }
            switch m.global {
            case FIT.sport:
                if let sp = m.int(0) { sport = (sp, m.int(1) ?? 0) }
            case FIT.lap:
                if let sp = m.int(25) { sport = (sp, m.int(39) ?? 0) }
                laps += 1
                lapTimer = 0
            case FIT.record:
                guard let t else { continue }
                let u = t + FIT.epochUnix
                let alt = m.int(2).map { Double($0) / 5.0 - 500.0 }
                let spd = m.int(6).map { Double($0) / 1000.0 }
                var up = 0.0, down = 0.0
                if let alt {
                    if let ref = altRef {
                        if alt >= ref + 3.0 {
                            up = alt - ref
                            altRef = alt
                        } else if alt <= ref - 3.0 {
                            down = ref - alt
                            altRef = alt
                        }
                    } else {
                        altRef = alt
                    }
                }
                var x4: Double?
                if let p = m.int(7) {
                    npWindow.append(p)
                    if npWindow.count > 30 { npWindow.removeFirst() }
                    if npWindow.count == 30 {
                        let mean = Double(npWindow.reduce(0, +)) / 30.0
                        x4 = mean * mean * mean * mean
                    }
                }
                if startUTC == nil {
                    startUTC = u
                    rec0 = true
                }
                timerMS += 1000
                lapTimer += 1000
                let e = u - (startUTC ?? u) + (rec0 ? 1 : 0)
                elapsedMS = e > 0 ? e * 1000 : 0
                if let spd, spd >= 0.5 { movingMS += 1000 }
                if let dcm = m.int(5) { distMM = dcm * 10 > 0 ? dcm * 10 : 0 }
                if let spd, spd > speedMax { speedMax = spd }
                if let hr = m.int(3), hr != 0 {
                    hrSum += hr
                    hrN += 1
                    hrMax = max(hrMax, hr)
                }
                if let cad = m.int(4) {
                    cadSum += cad
                    if cad != 0 { cadNZ += 1 }
                    cadMax = max(cadMax, cad)
                }
                if let p = m.int(7) {
                    pwrSum += p
                    pwrN += 1
                    pwrMax = max(pwrMax, p)
                    workJ += p
                    mkcal += Int(Double(p) * 1000.0 / 990.0 + 0.5)
                }
                if let x4 {
                    npN += 1
                    npMean4 += (x4 - npMean4) / Double(npN)
                }
                ascent += up
                descent += down
                if let alt, altMax == nil || alt > altMax! { altMax = alt }
                if let tc = m.int(13) {
                    tempSum += Double(tc)
                    tempN += 1
                    if tempMax == nil || tc > tempMax! { tempMax = tc }
                }
            default:
                break
            }
        }
        if let f = firstTS, let l = lastTS, (l - f) * 1000 > elapsedMS { elapsedMS = (l - f) * 1000 }
        let lapCount = laps + (lapTimer > 0 ? 1 : 0)
        if let f = firstTS { startUTC = f + FIT.epochUnix }

        func clip(_ v: Double?, _ lo: Int, _ hi: Int) -> Int? {
            guard let v else { return nil }
            let r = roundHalfAway(v)
            return r < lo ? lo : r > hi ? hi : r
        }
        func spdField(_ v: Double?) -> Int? {
            guard let v, v >= 0, v < 65.0 else { return nil }
            return Int(v * 1000 + 0.5)
        }
        var s = RideSummary(id: id)
        s.start = startUTC
        s.partial = true
        s.size = size
        s.elapsed = ms(elapsedMS)
        s.timer = ms(timerMS)
        s.moving = ms(movingMS)
        s.dist = floorDiv((distMM + 5) / 10 + 50, 100)
        s.ascent = clip(ascent, 0, 65534)
        s.descent = clip(descent, 0, 65534)
        s.speedAvg = spdField(timerMS >= 1000 ? Double(distMM) / Double(timerMS) : nil).map { Double($0) / 1000.0 }
        s.speedMax = spdField(timerMS > 0 ? speedMax : nil).map { Double($0) / 1000.0 }
        s.hrAvg = clip(hrN > 0 ? Double(hrSum) / Double(hrN) : nil, 0, 254)
        s.hrMax = hrMax == 0 ? nil : hrMax
        s.cadAvg = clip(cadNZ > 0 ? Double(cadSum) / Double(cadNZ) : nil, 0, 254)
        s.cadMax = cadMax == 0 ? nil : cadMax
        s.powerAvg = clip(pwrN > 0 ? Double(pwrSum) / Double(pwrN) : nil, 0, 65534)
        s.powerMax = pwrMax == 0 ? nil : pwrMax
        s.np = clip(npN >= 1 ? npMean4.squareRoot().squareRoot() : nil, 0, 65534)
        s.work = pwrN > 0 ? floorDiv(workJ + 500, 1000) : nil
        if let k = clip(Double(mkcal) / 1000.0, 0, 65534), k != 0 { s.kcal = k }
        s.laps = lapCount
        s.altMax = altMax.map { Int(($0 + 500.0) * 5 + 0.5) }.map { floorDiv($0 + 2, 5) - 500 }
        if let am = altMax, !(am > -500 && am < 12000) { s.altMax = nil }
        s.tempAvg = clip(tempN > 0 ? tempSum / Double(tempN) : nil, -127, 127)
        s.tempMax = tempMax.map { min(max($0, -127), 127) }
        if let sport { s.type = RideType.fromFIT(sport: sport.0, subSport: sport.1) }
        s.tz = tzFromID(id, start: s.start)
        return s
    }
}
