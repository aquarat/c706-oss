// swift-tools-version:6.0
// SPDX-License-Identifier: GPL-3.0-or-later
//
// Third-party services the companion app talks to. Only Strava for now:
// - Strava: API client (OAuth code exchange and refresh, uploads, rate
//   limits, Keychain token store). Foundation only; runs and is tested on Linux.
// - StravaWebAuth: the iOS sign-in sheet (ASWebAuthenticationSession), iOS only.
import PackageDescription

let package = Package(
    name: "Integrations",
    platforms: [.iOS(.v18), .macOS(.v15)],
    products: [
        .library(name: "Strava", targets: ["Strava"]),
        .library(name: "StravaWebAuth", targets: ["StravaWebAuth"]),
    ],
    targets: [
        .target(name: "Strava"),
        .target(name: "StravaWebAuth", dependencies: ["Strava"],
                swiftSettings: [.swiftLanguageMode(.v5)]),
        .testTarget(name: "StravaTests", dependencies: ["Strava"]),
    ]
)
