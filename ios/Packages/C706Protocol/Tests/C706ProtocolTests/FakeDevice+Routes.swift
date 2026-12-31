// SPDX-License-Identifier: GPL-3.0-or-later
//
// The fake device's route ops (link-protocol.md 3.9 and 7.1): uploads with
// device acks, partial files kept for a resume, duplicates by SHA-256, a
// conversion that takes a few route.job polls, delete.
import Foundation
@testable import C706Protocol

struct DeviceErr: Error { let err: String }

extension FakeDevice {
    func routeOp(_ op: String, _ m: CBOR) -> Result<[(String, CBOR)], DeviceErr>? {
        switch op {
        case "route.list":
            let rows = routes.map { r in
                CBOR.object([("id", .text(r.id)), ("name", .text(r.name)), ("dist", 12000), ("asc", 150),
                             ("climbs", 1), ("active", false)])
            }
            let off = m["offset"]?.intValue ?? 0
            let page = Array(rows.dropFirst(off).prefix(pageSize))
            var res: [(String, CBOR)] = [("routes", .array(page))]
            if off + page.count < rows.count { res.append(("next", .int(off + page.count))) }
            return .success(res)
        case "route.put":
            guard let name = m["name"]?.stringValue, let size = m["size"]?.intValue,
                  let sha = m["sha256"]?.bytesValue, sha.count == 32 else { return .failure(DeviceErr(err: "bad request")) }
            let fmt = m["fmt"]?.stringValue ?? RouteLimits.format(ofName: name)
            guard let fmt, RouteLimits.formats.contains(fmt) else { return .failure(DeviceErr(err: "bad format")) }
            if let r = routes.first(where: { $0.sha == sha }) { return .success([("route", .text(r.id))]) }
            if job["state"]?.stringValue == "converting" { return .failure(DeviceErr(err: "busy")) }
            var have = partials[sha] ?? Data()
            if have.count > size { have = Data() }
            partials = [sha: have]
            nextXfer()
            let x = currentXfer
            upload = (x, name, size, sha, 0, false, 0)
            putOffsets.append(have.count)
            return .success([("xfer", .int(Int(x))), ("offset", .int(have.count)), ("win", .int(uploadWindow))])
        case "route.commit":
            guard let u = upload else { return .failure(DeviceErr(err: "no upload")) }
            upload = nil
            let data = partials[u.sha] ?? Data()
            if data.count != u.size { return .failure(DeviceErr(err: "incomplete")) }
            if Data(SHA256.hash([UInt8](data))) != u.sha {
                partials[u.sha] = nil
                return .failure(DeviceErr(err: "hash mismatch"))
            }
            partials[u.sha] = nil
            let base = (u.name as NSString).deletingPathExtension.lowercased()
                .map { $0.isLetter || $0.isNumber ? String($0) : "-" }.joined()
            let id = base.isEmpty ? "route" : base
            if String(decoding: data.prefix(5), as: UTF8.self) == "<bad>" {
                job = CBOR.object([("state", "converting"), ("name", .text(u.name)), ("pct", 0),
                                   ("_fail", "no route points in the file")])
            } else {
                job = CBOR.object([("state", "converting"), ("name", .text(u.name)), ("pct", 0), ("_route", .text(id)),
                                   ("_sha", .bytes(u.sha))])
            }
            polls = 0
            return .success([])
        case "route.job":
            if job["state"]?.stringValue == "converting" {
                polls += 1
                if polls > convertPolls {
                    let name = job["name"]!
                    if let e = job["_fail"] {
                        job = CBOR.object([("state", "failed"), ("name", name), ("err", e)])
                    } else {
                        let id = job["_route"]!.stringValue!
                        routes.append((id, name.stringValue!, job["_sha"]!.bytesValue!))
                        job = CBOR.object([("state", "done"), ("name", name), ("route", .text(id))])
                    }
                } else {
                    return .success([("state", "converting"), ("name", job["name"]!), ("pct", .int(polls * 30))])
                }
            }
            return .success((job.mapValue ?? []).map { ($0.key, $0.value) })
        case "route.del":
            guard let id = m["route"]?.stringValue, RouteRow.isValidID(id) else {
                return .failure(DeviceErr(err: "bad request"))
            }
            guard let i = routes.firstIndex(where: { $0.id == id }) else { return .failure(DeviceErr(err: "not found")) }
            routes.remove(at: i)
            return .success([])
        default:
            return navOp(op, m)
        }
    }

    /// A client chunk (called with the lock held).
    func bulkIn(_ frame: Data) {
        guard let c = try? BulkChunk(parsing: frame), var u = upload, c.xfer == u.xfer, !u.stopped else { return }
        uploadChunksInc()
        if let (n, reason) = uploadAbortAfter, uploadChunks == n {
            uploadAbortAfter = nil
            u.stopped = true
            upload = u
            emit(.bulk, BulkChunk(seq: u.seq, flags: 0x03, xfer: u.xfer, payload: Data(reason.utf8)).encoded())
            return
        }
        if let n = uploadDisconnectAfter, uploadChunks == n {
            uploadDisconnectAfter = nil
            endLink()
            return
        }
        guard c.seq == u.seq else {
            u.stopped = true
            upload = u
            emit(.bulk, BulkChunk(seq: u.seq, flags: 0x03, xfer: u.xfer, payload: Data("gap".utf8)).encoded())
            return
        }
        var have = partials[u.sha] ?? Data()
        have.append(c.payload)
        partials[u.sha] = have
        u.seq &+= 1
        u.since += 1
        upload = u
        if c.isLast || u.since >= uploadWindow / 2 {
            upload?.since = 0
            if !withholdAcks {
                emit(.ctrl, CBOR.object([("op", "ack"), ("xfer", .int(Int(u.xfer))),
                                         ("seq", .int(Int(u.seq &- 1)))]).encoded())
            }
        }
    }
}
