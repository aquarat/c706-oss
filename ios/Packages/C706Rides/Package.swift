// swift-tools-version:6.0
// SPDX-License-Identifier: GPL-3.0-or-later
//
// Ride files on the phone: a FIT reader, and the C706's ride summary, graphs
// and totals worked out from the file (docs/design/ios-app.md, "Ride
// summary"). Plain Swift without dependencies, tested on Linux.
import PackageDescription

let package = Package(
    name: "C706Rides",
    platforms: [.iOS(.v18), .macOS(.v15)],
    products: [
        .library(name: "C706Rides", targets: ["C706Rides"]),
    ],
    targets: [
        .target(name: "C706Rides"),
        .testTarget(name: "C706RidesTests", dependencies: ["C706Rides"]),
    ]
)
