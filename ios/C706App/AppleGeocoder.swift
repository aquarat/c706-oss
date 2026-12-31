// SPDX-License-Identifier: GPL-3.0-or-later
//
// Apple's geocoder for places shared without a position (decision
// 261230-160000-150): one request per place with the place's name and
// address, to Apple. It runs only when neither the link nor its page gave a
// position, and its result waits for the rider's "Send". The app does not
// use the phone's own position: the only hint is the centre of the map the
// shared link shows, when it has one.
import C706Sync
import CoreLocation

struct AppleGeocoder: PlaceGeocoding {
    func geocode(_ query: String, near: PlaceCoordinate?) async throws -> GeocodedPlace? {
        let region = near.map {
            CLCircularRegion(center: CLLocationCoordinate2D(latitude: $0.lat, longitude: $0.lon), radius: 25_000,
                             identifier: "c706.near")
        }
        let marks: [CLPlacemark]
        do {
            marks = try await CLGeocoder().geocodeAddressString(query, in: region)
        } catch let e as CLError where e.code == .geocodeFoundNoResult || e.code == .geocodeFoundPartialResult {
            return nil
        }
        guard let mark = marks.first, let location = mark.location,
              let c = PlaceCoordinate(lat: location.coordinate.latitude, lon: location.coordinate.longitude) else {
            return nil
        }
        var parts: [String] = []
        for p in [mark.name, mark.locality, mark.country] {
            if let p, !p.isEmpty, !parts.contains(p) { parts.append(p) }
        }
        return GeocodedPlace(name: parts.isEmpty ? nil : parts.joined(separator: ", "), coordinate: c)
    }
}
