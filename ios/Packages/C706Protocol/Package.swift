// swift-tools-version:6.0
// SPDX-License-Identifier: GPL-3.0-or-later
//
// The C706 companion link protocol: CBOR subset, control messages, bulk
// transfers, TCP framing, CRC32 and the TCP session authentication. Pure Swift
// and Foundation only, so the same code and tests run on Linux and Apple
// platforms.
import PackageDescription

let package = Package(
    name: "C706Protocol",
    platforms: [.iOS(.v18), .macOS(.v15)],
    products: [
        .library(name: "C706Protocol", targets: ["C706Protocol"]),
    ],
    targets: [
        .target(name: "C706Protocol"),
        .testTarget(name: "C706ProtocolTests", dependencies: ["C706Protocol"]),
    ]
)
