// swift-tools-version:6.0
// SPDX-License-Identifier: GPL-3.0-or-later
//
// Links to the device: TCP (Network.framework on Apple platforms, POSIX
// sockets everywhere, so the tests run on Linux) and BLE (CoreBluetooth,
// Apple platforms only, behind #if canImport(CoreBluetooth)).
// Swift 5 language mode: the CoreBluetooth delegate code is built only by
// Xcode, and strict Swift 6 checking of it cannot be verified on Linux.
import PackageDescription

let package = Package(
    name: "C706Transport",
    platforms: [.iOS(.v18), .macOS(.v15)],
    products: [
        .library(name: "C706Transport", targets: ["C706Transport"]),
    ],
    dependencies: [
        .package(path: "../C706Protocol"),
    ],
    targets: [
        .target(name: "C706Transport", dependencies: ["C706Protocol"]),
        .testTarget(name: "C706TransportTests", dependencies: ["C706Transport", "C706Protocol"]),
    ],
    swiftLanguageModes: [.v5]
)
