// SPDX-License-Identifier: GPL-3.0-or-later
//
// The rides on the phone: one FIT file per ride plus an index with each
// ride's Strava state, under the app's Application Support directory:
//
//   <dir>/index.json                     {"v": 1, "rides": [RideRecord]}
//   <dir>/<device>/<ride id>.fit         complete, CRC-checked files
//   <dir>/<device>/<ride id>.fit.part    bytes of an interrupted download
//   <dir>/<device>/profile.json          the rider's profile from profile.get
//
// A ride merged on the device arrives as a new ride that names its parts
// (link-protocol.md 3.5, decision 261230-160000-152): the parts this phone
// holds are marked `mergedInto` and keep their files; lists show the merged
// ride only.
//
// A ride whose type was changed on the device (link-protocol.md 3.5,
// "Changed rides", decision 261230-182200-162) is fetched again and its file
// replaced (`replace`): the same record, the new bytes, CRC-32 and type; the
// old CRC-32 is kept in `formerCRC32s`, so the copies made for the rider can
// tell an untouched copy of the old file from one the rider changed.
//
// Files and the index are written atomically (write to a temporary file,
// then rename), so a crash or a kill in the background never leaves half a
// ride or half an index. The index survives app restarts; that is what makes
// the upload queue persistent.
import C706Protocol
import C706Rides
import Foundation

public struct StravaState: Codable, Sendable, Equatable {
    public enum Status: String, Codable, Sendable {
        /// Queued; goes up when Strava is connected and reachable.
        case waiting
        /// Uploaded, Strava still processing (`uploadID` set).
        case processing
        case uploaded
        /// Strava already had this ride.
        case duplicate
        /// Strava rejected the file; only "Upload again" retries.
        case failed
    }

    public var status: Status
    public var attempts: Int
    public var nextAttempt: Date?
    public var lastError: String?
    public var uploadID: Int64?
    public var activityID: Int64?
    public var updated: Date?

    public init(status: Status = .waiting, attempts: Int = 0, nextAttempt: Date? = nil, lastError: String? = nil,
                uploadID: Int64? = nil, activityID: Int64? = nil, updated: Date? = nil) {
        self.status = status
        self.attempts = attempts
        self.nextAttempt = nextAttempt
        self.lastError = lastError
        self.uploadID = uploadID
        self.activityID = activityID
        self.updated = updated
    }

    public var isPending: Bool { status == .waiting || status == .processing }
}

public struct RideRecord: Codable, Sendable, Equatable, Identifiable {
    /// The device's ride id, e.g. 20261228-101500 (local start time).
    public var ride: String
    /// The device's `info.dev`.
    public var device: String
    /// UTC seconds.
    public var start: Int64?
    public var duration: Int?
    public var distance: Int?
    public var size: Int
    public var crc32: UInt32
    public var downloaded: Date
    /// ride.ack succeeded, so the device will not offer the ride again.
    public var ackedOnDevice: Bool
    public var strava: StravaState
    /// The file holds less than the ride recorded (the row's `gaps`): shown
    /// as "Saved with gaps". nil in records written before the key existed.
    public var gaps: Bool?
    /// A ride merged on the device: the ids of the rides it replaces.
    public var parts: [String]?
    /// This ride was merged into the ride with this id (same device): its
    /// file stays on the phone, lists show the merged ride instead.
    public var mergedInto: String?
    /// The ride type (`RideRow.type`: road, gravel, mtb, ebike, emtb,
    /// indoor), from the device's row. nil for a ride from before ride types
    /// and in records written before the key existed.
    public var type: String?
    /// The CRC-32s of earlier versions of this ride's file, oldest first:
    /// the ride was changed on the device (its type) and fetched again.
    public var formerCRC32s: [UInt32]?

    public var id: String { "\(device)/\(ride)" }

    /// `type` when this app knows it.
    public var rideType: RideType? { type.flatMap(RideType.init(rawValue:)) }

    public var hasGaps: Bool { gaps ?? false }
    /// Replaced by a merged ride: not listed, not copied for the rider.
    public var isMergedAway: Bool { mergedInto != nil }

    /// The external_id sent with the upload: stable per device and ride.
    public var externalID: String { "c706-\(device)-\(ride)" }
    public var filename: String { "\(ride).fit" }
}

public enum RideStoreError: Error, Equatable {
    case badRideID(String)
    case missingFile(String)
}

public actor RideStore {
    public nonisolated let directory: URL
    private var rides: [String: RideRecord] = [:]
    private var onChange: (@Sendable ([RideRecord]) -> Void)?

    public init(directory: URL) throws {
        self.directory = directory
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let index = directory.appendingPathComponent("index.json")
        if let data = try? Data(contentsOf: index) {
            let doc = try RideStore.decoder.decode(Index.self, from: data)
            for r in doc.rides { rides[r.id] = r }
        }
    }

    struct Index: Codable {
        var v: Int
        var rides: [RideRecord]
    }

    static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.dateDecodingStrategy = .iso8601
        return d
    }()

    static let encoder: JSONEncoder = {
        let e = JSONEncoder()
        e.dateEncodingStrategy = .iso8601
        e.outputFormatting = [.sortedKeys]
        return e
    }()

    public func setOnChange(_ f: (@Sendable ([RideRecord]) -> Void)?) {
        onChange = f
        f?(records())
    }

    /// Newest first. Every ride on the phone, the parts of merged rides too.
    public func records() -> [RideRecord] {
        rides.values.sorted { ($0.start ?? 0, $0.ride) > ($1.start ?? 0, $1.ride) }
    }

    /// The rides a merged ride replaced that this phone holds, oldest first.
    public func parts(of id: String) -> [RideRecord] {
        guard let m = rides[id] else { return [] }
        return rides.values.filter { $0.device == m.device && $0.mergedInto == m.ride }.sorted { $0.ride < $1.ride }
    }

    public func record(_ id: String) -> RideRecord? { rides[id] }

    public func record(device: String, ride: String) -> RideRecord? {
        rides["\(RideStore.safeDevice(device))/\(ride)"]
    }

    /// Device ids become directory names: keep [A-Za-z0-9_-] only.
    public static func safeDevice(_ dev: String) -> String {
        let s = String(dev.unicodeScalars.map { CharacterSet.alphanumerics.contains($0) && $0.isASCII || $0 == "-" || $0 == "_" ? Character($0) : "_" })
        return s.isEmpty ? "device" : String(s.prefix(32))
    }

    private func folder(_ device: String) throws -> URL {
        let u = directory.appendingPathComponent(RideStore.safeDevice(device), isDirectory: true)
        try FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)
        return u
    }

    private func checked(_ ride: String) throws -> String {
        guard RideRow.isValidID(ride) else { throw RideStoreError.badRideID(ride) }
        return ride
    }

    public nonisolated func fitURL(_ r: RideRecord) -> URL {
        directory.appendingPathComponent(r.device, isDirectory: true).appendingPathComponent(r.filename)
    }

    public func fitData(_ id: String) throws -> Data {
        guard let r = rides[id] else { throw RideStoreError.missingFile(id) }
        do {
            return try Data(contentsOf: fitURL(r))
        } catch {
            throw RideStoreError.missingFile(id)
        }
    }

    // MARK: Partial downloads

    public func partial(device: String, ride: String) -> Data {
        guard let ride = try? checked(ride), let f = try? folder(device) else { return Data() }
        return (try? Data(contentsOf: f.appendingPathComponent("\(ride).fit.part"))) ?? Data()
    }

    public func savePartial(device: String, ride: String, data: Data) throws {
        let f = try folder(device).appendingPathComponent("\(try checked(ride)).fit.part")
        if data.isEmpty {
            try? FileManager.default.removeItem(at: f)
        } else {
            try data.write(to: f, options: .atomic)
        }
    }

    // MARK: Complete rides

    /// Stores a complete, CRC-checked ride and queues it for Strava.
    @discardableResult
    public func add(device: String, row: RideRowInfo, data: Data, crc32: UInt32, now: Date) throws -> RideRecord {
        let ride = try checked(row.id)
        let dev = RideStore.safeDevice(device)
        let f = try folder(dev)
        try data.write(to: f.appendingPathComponent("\(ride).fit"), options: .atomic)
        try? FileManager.default.removeItem(at: f.appendingPathComponent("\(ride).fit.part"))
        var rec = RideRecord(ride: ride, device: dev, start: row.start, duration: row.duration, distance: row.distance,
                             size: data.count, crc32: crc32, downloaded: now, ackedOnDevice: false,
                             strava: StravaState(status: .waiting, updated: now))
        if row.gaps { rec.gaps = true }
        if !row.parts.isEmpty { rec.parts = row.parts }
        rec.type = row.type
        rides[rec.id] = rec
        markParts(device: dev, parts: row.parts, into: ride)
        try save()
        return rec
    }

    /// A ride merged on the device replaces the rides in `parts`: those
    /// this phone holds are marked (their files stay), and the bytes of an
    /// interrupted download of one are dropped, since the device no longer
    /// has it. Returns the record ids marked now.
    @discardableResult
    public func markMerged(device: String, parts: [String], into merged: String) throws -> [String] {
        let marked = markParts(device: RideStore.safeDevice(device), parts: parts, into: merged)
        if !marked.isEmpty { try save() }
        return marked
    }

    @discardableResult
    private func markParts(device dev: String, parts: [String], into merged: String) -> [String] {
        var marked: [String] = []
        for p in parts where p != merged && RideRow.isValidID(p) {
            try? FileManager.default.removeItem(at: directory.appendingPathComponent(dev, isDirectory: true)
                .appendingPathComponent("\(p).fit.part"))
            let key = "\(dev)/\(p)"
            guard let have = rides[key], have.mergedInto != merged else { continue }
            rides[key]!.mergedInto = merged
            marked.append(key)
        }
        return marked
    }

    /// The ride was changed on the device (its type): its file is replaced by
    /// the new, CRC-checked bytes, atomically. The record keeps its Strava
    /// state, merge keys and download time; the old CRC-32 goes to
    /// `formerCRC32s`; `type` is the new file's (nil: not known yet). An
    /// interrupted download of the old bytes is dropped.
    @discardableResult
    public func replace(device: String, ride: String, data: Data, crc32: UInt32, type: String?) throws -> RideRecord {
        let ride = try checked(ride)
        let dev = RideStore.safeDevice(device)
        let key = "\(dev)/\(ride)"
        guard var rec = rides[key] else { throw RideStoreError.missingFile(key) }
        let f = try folder(dev)
        try data.write(to: f.appendingPathComponent("\(ride).fit"), options: .atomic)
        try? FileManager.default.removeItem(at: f.appendingPathComponent("\(ride).fit.part"))
        if rec.crc32 != crc32 {
            var former = rec.formerCRC32s ?? []
            former.removeAll { $0 == rec.crc32 || $0 == crc32 }
            former.append(rec.crc32)
            rec.formerCRC32s = Array(former.suffix(16))
        }
        rec.crc32 = crc32
        rec.size = data.count
        rec.type = type
        rides[key] = rec
        try save()
        return rec
    }

    /// The ride's type, from the device's row, when the file is known to be
    /// the same (a record stored before the key existed).
    public func setType(device: String, ride: String, type: String) throws {
        let key = "\(RideStore.safeDevice(device))/\(ride)"
        guard rides[key] != nil, rides[key]!.type != type else { return }
        rides[key]!.type = type
        try save()
    }

    // MARK: Profile

    /// The rider's profile as last read from the device, or nil.
    public func profile(device: String) -> StoredProfile? {
        let u = directory.appendingPathComponent(RideStore.safeDevice(device), isDirectory: true)
            .appendingPathComponent("profile.json")
        guard let data = try? Data(contentsOf: u) else { return nil }
        return try? RideStore.decoder.decode(StoredProfile.self, from: data)
    }

    /// The most recently read profile of any device on this phone.
    public func latestProfile() -> StoredProfile? {
        let fm = FileManager.default
        guard let dirs = try? fm.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil) else { return nil }
        return dirs.compactMap { profile(device: $0.lastPathComponent) }.max { $0.read < $1.read }
    }

    /// Keeps the profile read from the device (atomic write).
    @discardableResult
    public func saveProfile(_ p: DeviceProfile, device: String, now: Date) throws -> StoredProfile {
        let dev = RideStore.safeDevice(device)
        let stored = StoredProfile(device: dev, read: now, profile: p)
        let data = try RideStore.encoder.encode(stored)
        try data.write(to: try folder(dev).appendingPathComponent("profile.json"), options: .atomic)
        return stored
    }

    /// The device said the ride's file holds less than the ride (a
    /// `ride_saved` event with `gaps`, or its row).
    public func setGaps(device: String, ride: String) throws {
        let key = "\(RideStore.safeDevice(device))/\(ride)"
        guard rides[key] != nil, rides[key]!.gaps != true else { return }
        rides[key]!.gaps = true
        try save()
    }

    public func setStrava(_ id: String, _ state: StravaState) throws {
        guard rides[id] != nil else { return }
        rides[id]!.strava = state
        try save()
    }

    public func setAcked(_ id: String) throws {
        guard rides[id] != nil, !rides[id]!.ackedOnDevice else { return }
        rides[id]!.ackedOnDevice = true
        try save()
    }

    private func save() throws {
        let data = try RideStore.encoder.encode(Index(v: 1, rides: records()))
        try data.write(to: directory.appendingPathComponent("index.json"), options: .atomic)
        onChange?(records())
    }
}

/// The ride fields the store keeps (a subset of the link's RideRow, so the
/// store does not depend on how the row was obtained).
public struct RideRowInfo: Sendable, Equatable {
    public var id: String
    public var start: Int64?
    public var duration: Int?
    public var distance: Int?
    public var gaps: Bool
    public var parts: [String]
    public var type: String?

    public init(id: String, start: Int64? = nil, duration: Int? = nil, distance: Int? = nil, gaps: Bool = false,
                parts: [String] = [], type: String? = nil) {
        self.id = id
        self.start = start
        self.duration = duration
        self.distance = distance
        self.gaps = gaps
        self.parts = parts
        self.type = type
    }

    public init(_ row: RideRow) {
        self.init(id: row.id, start: row.start, duration: row.duration, distance: row.distance, gaps: row.gaps,
                  parts: row.parts, type: row.type)
    }
}

/// The rider's profile as the phone keeps it per device
/// (`<dir>/<device>/profile.json`): `{"device", "read", "profile"}`.
public struct StoredProfile: Codable, Sendable, Equatable {
    /// The device's folder name (`RideStore.safeDevice` of `info.dev`).
    public var device: String
    /// When it was read from the device.
    public var read: Date
    public var profile: DeviceProfile
}
