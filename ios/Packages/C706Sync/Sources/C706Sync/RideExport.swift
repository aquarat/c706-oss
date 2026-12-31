// SPDX-License-Identifier: GPL-3.0-or-later
//
// Getting ride FIT files out of the app, for the rider to keep in Files /
// iCloud Drive or upload to Strava themselves (decisions 261229-175639-89
// to -91):
//
// - `RideExport.fileName` turns a ride into a friendly file name,
//   "C706 2026-12-29 0715.fit", from the ride id (the device's local start
//   time), so a folder of rides sorts by date.
// - `RideExport.stage` copies rides under those names into a fresh folder in
//   the temporary directory for the share sheet. The stored files keep their
//   names; the store and its index never change.
// - `RideMirror` keeps a destination folder (the app's Documents/Rides, which
//   the Files app shows, or a folder the rider picked) supplied with a copy
//   of every ride. A small state file remembers which rides were copied, so a
//   copy the rider deletes or moves is not put back on the next sync.
//   A ride changed on the device (its type; the store replaced its file) has
//   its copy replaced too, but only a copy this mirror made that still has
//   the old bytes: the state keeps the CRC-32 of the bytes each copy got.
//
// On APFS (iOS) `FileManager.copyItem` makes a clone, which shares the
// file's blocks until one side changes, so the copies cost little space.
import C706Protocol
import Foundation
#if canImport(Glibc)
import Glibc
#elseif canImport(Darwin)
import Darwin
#endif

public enum RideExport {
    /// "C706 2026-12-29 0715.fit" for ride 20261229-071500; a ride id with a
    /// counter (20261229-071500-2) keeps it ("C706 2026-12-29 0715-2.fit").
    /// An id in another shape is used as it is.
    public static func fileName(_ r: RideRecord) -> String {
        baseName(r.ride) + ".fit"
    }

    static func baseName(_ ride: String) -> String {
        let c = Array(ride)
        guard c.count >= 15, c[8] == "-", c[0..<8].allSatisfy(\.isASCIIDigit),
              c[9..<15].allSatisfy(\.isASCIIDigit) else {
            return "C706 " + ride
        }
        let s = String(c[0..<4]) + "-" + String(c[4..<6]) + "-" + String(c[6..<8]) + " " + String(c[9..<13])
        let rest = String(c[15...])
        return "C706 " + s + rest
    }

    /// `name`, or "name (2).ext", "name (3).ext", ... until `taken` says no.
    public static func uniqueName(_ name: String, taken: (String) -> Bool) -> String {
        if !taken(name) { return name }
        let ext = (name as NSString).pathExtension
        let stem = (name as NSString).deletingPathExtension
        var n = 2
        while true {
            let candidate = ext.isEmpty ? "\(stem) (\(n))" : "\(stem) (\(n)).\(ext)"
            if !taken(candidate) { return candidate }
            n += 1
        }
    }

    /// Copies the rides' files into a new folder under `base` with friendly,
    /// distinct names and returns their URLs, in the order given. Earlier
    /// staging folders under `base` are removed first, so the temporary
    /// directory holds one export at most. A ride whose file is missing is
    /// left out; no file at all is `RideStoreError.missingFile`.
    public static func stage(_ records: [RideRecord], source: (RideRecord) -> URL, in base: URL) throws -> [URL] {
        let fm = FileManager.default
        if fm.fileExists(atPath: base.path) { try fm.removeItem(at: base) }
        let dir = base.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: dir, withIntermediateDirectories: true)
        var used = Set<String>()
        var out: [URL] = []
        for r in records {
            let src = source(r)
            guard fm.fileExists(atPath: src.path) else { continue }
            let name = uniqueName(fileName(r)) { used.contains($0.lowercased()) }
            used.insert(name.lowercased())
            let dst = dir.appendingPathComponent(name)
            try fm.copyItem(at: src, to: dst)
            out.append(dst)
        }
        if out.isEmpty, let first = records.first { throw RideStoreError.missingFile(first.id) }
        return out
    }
}

/// What one `RideMirror.run` did.
public struct MirrorReport: Sendable, Equatable {
    /// Ride id (`RideRecord.id`) -> the file it was copied to in this run.
    public var copied: [String: URL] = [:]
    /// Rides merged away on the device whose copy was removed in this run
    /// (the merged ride's copy is there instead).
    public var removed: [String] = []
    /// Rides already in the destination with the same bytes, now remembered.
    public var matched: [String] = []
    /// Rides changed on the device whose copy was replaced in this run by the
    /// new file (the copy was this mirror's and still had the old bytes).
    public var replaced: [String] = []
    /// Rides changed on the device whose copy was left alone: the rider
    /// changed it (other bytes).
    public var keptAsIs: [String] = []
    /// Ride id -> plain-text reason; these are tried again on the next run.
    public var failed: [String: String] = [:]
    /// The destination itself could not be used (nothing was copied).
    public var problem: String?

    public init() {}
}

/// Keeps a folder supplied with a copy of every ride (see the file comment).
/// Not an actor: the app calls it off the main thread, one run at a time per
/// destination, inside whatever access the destination needs
/// (security scope, file coordination).
public struct RideMirror: Sendable {
    public let destination: URL
    public let stateFile: URL

    public init(destination: URL, stateFile: URL) {
        self.destination = destination
        self.stateFile = stateFile
    }

    struct State: Codable {
        var v: Int
        /// Ride id -> file name in the destination.
        var saved: [String: String]
        /// Ride id -> CRC-32 of the bytes the copy got (absent in a state
        /// written before changed rides; then the ride's only file).
        var crc: [String: UInt32]?
    }

    func state() -> State {
        guard let data = try? Data(contentsOf: stateFile),
              let s = try? JSONDecoder().decode(State.self, from: data) else { return State(v: 1, saved: [:]) }
        return s
    }

    /// Ride id -> file name of every ride copied (or found) so far.
    public func saved() -> [String: String] {
        state().saved
    }

    /// Forgets which rides were copied (a new destination folder).
    public func reset() {
        try? FileManager.default.removeItem(at: stateFile)
    }

    /// Copies every ride not copied before. With `restoreMissing`, rides
    /// copied before whose file is no longer in the destination are copied
    /// again ("Copy all rides again").
    ///
    /// A ride that was merged into another on the device (`mergedInto`) is
    /// not copied, and once the merged ride's copy is in the destination the
    /// part's copy is removed, so the folder does not show the ride twice:
    /// only a copy this mirror made and that still has the ride's bytes; a
    /// file the rider changed or renamed is left alone. The phone keeps the
    /// part's file in its own store.
    ///
    /// A ride whose file changed (the store replaced it: the record's CRC-32
    /// is not the one its copy got) has its copy replaced, through a hidden
    /// part file, when the copy still has the bytes this mirror put there
    /// (its CRC-32 is the one in the state, or one of the record's
    /// `formerCRC32s`); a copy the rider changed or removed is left as it is.
    @discardableResult
    public func run(_ records: [RideRecord], source: (RideRecord) -> URL, restoreMissing: Bool = false) -> MirrorReport {
        var report = MirrorReport()
        let fm = FileManager.default
        do {
            try fm.createDirectory(at: destination, withIntermediateDirectories: true)
        } catch {
            report.problem = "The folder could not be opened."
            return report
        }
        let st = state()
        var saved = st.saved
        var crcs = st.crc ?? [:]
        var changed = false
        // Oldest first, so "(2)" goes to the later of two rides with one name.
        for r in records.sorted(by: { $0.ride < $1.ride }) where !r.isMergedAway {
            if let name = saved[r.id] {
                let copy = destination.appendingPathComponent(name)
                let there = fm.fileExists(atPath: copy.path)
                if crcs[r.id] != r.crc32, !(crcs[r.id] == nil && (r.formerCRC32s ?? []).isEmpty) {
                    // the ride's file changed since its copy was made
                    if there {
                        let old = Set((r.formerCRC32s ?? []) + (crcs[r.id].map { [$0] } ?? []))
                        let now = RideMirror.crc(of: copy, size: r.size)
                        if let now, old.contains(now) {
                            do {
                                try replaceCopy(copy, with: source(r))
                                report.replaced.append(r.id)
                            } catch {
                                report.failed[r.id] = "The ride's copy could not be replaced by the changed file."
                                continue    // tried again next run
                            }
                        } else if now != r.crc32 {
                            report.keptAsIs.append(r.id)
                        }
                    }
                    crcs[r.id] = r.crc32
                    changed = true
                } else if crcs[r.id] == nil {
                    // a state from before: the copy got the ride's only file
                    crcs[r.id] = r.crc32
                    changed = true
                }
                if !restoreMissing || there { continue }
            }
            let src = source(r)
            guard fm.fileExists(atPath: src.path) else {
                report.failed[r.id] = "The ride's file is missing on this phone."
                continue
            }
            do {
                let (name, existed) = try place(src, name: RideExport.fileName(r))
                saved[r.id] = name
                crcs[r.id] = r.crc32
                changed = true
                if existed {
                    report.matched.append(r.id)
                } else {
                    report.copied[r.id] = destination.appendingPathComponent(name)
                }
            } catch {
                report.failed[r.id] = "The ride could not be copied."
            }
        }
        for r in records where r.isMergedAway {
            guard let name = saved[r.id], let merged = r.mergedInto, saved["\(r.device)/\(merged)"] != nil else { continue }
            let copy = destination.appendingPathComponent(name)
            let src = source(r)
            // the part's bytes, or the bytes its copy got before the part changed
            let own = fm.fileExists(atPath: src.path) && RideMirror.sameBytes(src, copy, size: RideMirror.fileSize(src))
                || crcs[r.id].map { RideMirror.crc(of: copy, size: r.size) == $0 } == true
            if fm.fileExists(atPath: copy.path), own {
                guard (try? fm.removeItem(at: copy)) != nil else { continue }    // tried again next run
                report.removed.append(r.id)
            }
            saved[r.id] = nil
            crcs[r.id] = nil
            changed = true
        }
        if changed {
            do {
                try fm.createDirectory(at: stateFile.deletingLastPathComponent(), withIntermediateDirectories: true)
                let data = try JSONEncoder.sorted.encode(State(v: 1, saved: saved, crc: crcs))
                try data.write(to: stateFile, options: .atomic)
            } catch {
                // The copies are made; without the state they are found again
                // by content on the next run, so nothing is duplicated.
                report.problem = "The list of copied rides could not be saved."
            }
        }
        return report
    }

    /// Puts `src` into the destination under `name` or the first free
    /// "name (n)". A file already there with the same bytes counts as this
    /// ride (a reinstalled app, or the same folder picked again), so nothing
    /// is duplicated. The copy goes to a hidden part file first and is then
    /// renamed, so a folder synced to iCloud never sees half a ride.
    func place(_ src: URL, name: String) throws -> (String, Bool) {
        let fm = FileManager.default
        let size = RideMirror.fileSize(src)
        var found: String?
        let final = RideExport.uniqueName(name) { candidate in
            let u = destination.appendingPathComponent(candidate)
            guard fm.fileExists(atPath: u.path) else { return false }
            if found == nil, RideMirror.sameBytes(src, u, size: size) { found = candidate; return false }
            return true
        }
        if let found, found == final { return (found, true) }
        let dst = destination.appendingPathComponent(final)
        let part = destination.appendingPathComponent("." + final + ".part")
        if fm.fileExists(atPath: part.path) { try fm.removeItem(at: part) }
        try fm.copyItem(at: src, to: part)
        do {
            try fm.moveItem(at: part, to: dst)
        } catch {
            try? fm.removeItem(at: part)
            throw error
        }
        return (final, false)
    }

    /// Replaces the file at `copy` by `src`'s bytes: a hidden part file
    /// first, then one rename over the old copy.
    func replaceCopy(_ copy: URL, with src: URL) throws {
        let fm = FileManager.default
        let part = copy.deletingLastPathComponent().appendingPathComponent("." + copy.lastPathComponent + ".part")
        if fm.fileExists(atPath: part.path) { try fm.removeItem(at: part) }
        try fm.copyItem(at: src, to: part)
        // rename(2) puts the new file in the old one's place in one step
        guard rename(part.path, copy.path) == 0 else {
            try? fm.removeItem(at: part)
            throw CocoaError(.fileWriteUnknown)
        }
    }

    /// CRC-32 of the file when it has `size` bytes; nil otherwise.
    static func crc(of u: URL, size: Int) -> UInt32? {
        guard fileSize(u) == size, let d = try? Data(contentsOf: u), d.count == size else { return nil }
        return CRC32.checksum(d)
    }

    static func fileSize(_ u: URL) -> Int? {
        try? u.resourceValues(forKeys: [.fileSizeKey]).fileSize
    }

    static func sameBytes(_ a: URL, _ b: URL, size: Int?) -> Bool {
        if let size, let other = fileSize(b), other != size { return false }
        guard let da = try? Data(contentsOf: a), let db = try? Data(contentsOf: b) else { return false }
        return da == db
    }
}

extension JSONEncoder {
    static var sorted: JSONEncoder {
        let e = JSONEncoder()
        e.outputFormatting = [.sortedKeys]
        return e
    }
}

extension Character {
    var isASCIIDigit: Bool { isASCII && isNumber }
}
