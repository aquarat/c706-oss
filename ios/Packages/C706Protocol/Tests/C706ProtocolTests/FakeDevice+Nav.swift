// SPDX-License-Identifier: GPL-3.0-or-later
//
// The fake device's destination ops (link-protocol.md 3.10), offered when
// `features` has "nav": goto with the device's checks and its 48-character
// cut, status, cancel, recent in pages. The search itself is not played:
// a test sets `nav` and sends events as it needs them.
import Foundation
@testable import C706Protocol

extension FakeDevice {
    func navOp(_ op: String, _ m: CBOR) -> Result<[(String, CBOR)], DeviceErr>? {
        guard op.hasPrefix("nav."), features.contains("nav") else { return nil }
        switch op {
        case "nav.goto":
            guard case .some(let la) = m["lat"]?.intValue, case .some(let lo) = m["lon"]?.intValue,
                  NavLimits.isValid(lat: la, lon: lo) else { return .failure(DeviceErr(err: "bad request")) }
            if let n = m["name"], n.stringValue == nil { return .failure(DeviceErr(err: "bad request")) }
            if let g = m["go"], g.boolValue == nil { return .failure(DeviceErr(err: "bad request")) }
            if navBusy { return .failure(DeviceErr(err: "busy")) }
            let name = String(String.UnicodeScalarView((m["name"]?.stringValue ?? "").unicodeScalars.prefix(48)))
            nav = CBOR.object([("nav", "searching"), ("name", .text(name.isEmpty ? "Map point" : name)), ("pct", 0)])
            return .success([("nav", "searching")])
        case "nav.status":
            return .success((nav.mapValue ?? []).map { ($0.key, $0.value) })
        case "nav.cancel":
            nav = CBOR.object([("nav", "idle")])
            return .success([])
        case "nav.recent":
            let off = m["offset"]?.intValue ?? 0
            let page = Array(navRecent.dropFirst(off).prefix(navPageSize))
            var res: [(String, CBOR)] = [("places", .array(page))]
            if off + page.count < navRecent.count { res.append(("next", .int(off + page.count))) }
            return .success(res)
        default:
            return nil
        }
    }
}
