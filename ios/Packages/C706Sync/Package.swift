// swift-tools-version:6.0
// SPDX-License-Identifier: GPL-3.0-or-later
//
// Ride sync and the Strava upload queue: the app's logic between the link
// session and the UI, kept out of the app target so it is tested on Linux.
import PackageDescription

let package = Package(
    name: "C706Sync",
    platforms: [.iOS(.v18), .macOS(.v15)],
    products: [
        .library(name: "C706Sync", targets: ["C706Sync"]),
    ],
    dependencies: [
        .package(path: "../C706Protocol"),
        .package(path: "../Integrations"),
        .package(path: "../C706Rides"),
    ],
    targets: [
        .target(name: "C706Sync", dependencies: [
            "C706Protocol",
            .product(name: "Strava", package: "Integrations"),
            .product(name: "C706Rides", package: "C706Rides"),
        ]),
        .testTarget(name: "C706SyncTests", dependencies: [
            "C706Sync", "C706Protocol",
            .product(name: "Strava", package: "Integrations"),
            .product(name: "C706Rides", package: "C706Rides"),
        ]),
    ]
)
