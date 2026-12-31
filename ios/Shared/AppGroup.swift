// SPDX-License-Identifier: GPL-3.0-or-later
//
// The App Group the app shares with its share extension (decision
// 261229-082555-53). The group must exist in the Apple developer portal and
// be assigned to both App IDs (uk.co.aquarat.mp-oss-cycling-computer and
// .share); the entitlements come from project.yml.
import C706Sync
import Foundation
import UniformTypeIdentifiers

enum AppGroup {
    static let id = "group.uk.co.aquarat.mp-oss-cycling-computer"

    /// <group container>/RouteInbox, or nil when the group is not provisioned.
    static func routeInboxDirectory() -> URL? {
        FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: id)?
            .appendingPathComponent("RouteInbox", isDirectory: true)
    }

    /// The shared inbox; without the group (not provisioned yet) the app
    /// falls back to its own folder, which the extension cannot reach.
    static func routeInbox(fallback: URL? = nil) -> RouteInbox? {
        if let d = routeInboxDirectory(), let i = try? RouteInbox(dir: d) { return i }
        if let f = fallback { return try? RouteInbox(dir: f) }
        return nil
    }

    /// <group container>/Destinations: places shared to the app, on their
    /// way to the C706 (decision 261230-160000-150). Without the group the
    /// app falls back to its own folder, which the extension cannot reach.
    static func destinationStore(fallback: URL? = nil) -> DestinationStore? {
        if let d = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: id)?
            .appendingPathComponent("Destinations", isDirectory: true), let s = try? DestinationStore(dir: d) { return s }
        if let f = fallback { return try? DestinationStore(dir: f) }
        return nil
    }
}

/// Route file types, declared in the app's Info.plist (UTImportedTypeDeclarations).
enum RouteTypes {
    static let gpx = UTType(importedAs: "com.topografix.gpx", conformingTo: .xml)
    static let fit = UTType(importedAs: "com.garmin.fit", conformingTo: .data)
    static let all: [UTType] = [gpx, fit]
}
