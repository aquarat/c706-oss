#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# iOS CI steps (the CI's iOS workflow), runnable on any Mac with Xcode too:
# ios/scripts/ci.sh [step...] (no steps: tools swift build, in order). Adapted from another
# iOS app by the same author.
#   tools  Xcode version, xcodegen (installed if missing)
#   swift  swift test in each package (the Apple-only paths too: Network.framework, Keychain)
#   build  the app with its share extension for the Simulator, unsigned
#   archive  an unsigned device archive, checked by ios/scripts/check-archive.py
#            (identifier, build number, encryption key, icon, privacy manifest);
#            not in the default list
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
export PATH="/opt/homebrew/bin:$HOME/.local/bin:$PATH"
log() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }

tools() {
    xcodebuild -version
    command -v xcodegen >/dev/null || brew install xcodegen
    xcodegen --version
}

swift_tests() {
    for p in C706Protocol C706Transport Integrations C706Sync C706Rides; do
        log "swift test: $p"
        swift test --package-path "$ROOT/ios/Packages/$p" --scratch-path "$ROOT/build/spm/$p"
    done
}

build() {
    cd "$ROOT/ios"
    log "App + share extension (Simulator, unsigned)"
    xcodegen generate -q
    xcodebuild -project C706.xcodeproj -scheme C706 -configuration Debug \
        -destination 'generic/platform=iOS Simulator' -derivedDataPath "$ROOT/build/sim" \
        CODE_SIGNING_ALLOWED=NO -quiet build
    local app
    app="$(find "$ROOT/build/sim/Build/Products" -maxdepth 2 -name C706.app | head -1)"
    [ -d "$app/PlugIns/C706Share.appex" ] || { echo "the share extension is missing from the app"; exit 1; }
    log "Built: $(basename "$app") with $(ls "$app/PlugIns" | tr '\n' ' ')"
}

archive() {
    cd "$ROOT/ios"
    log "Device archive (unsigned) and checks"
    xcodegen generate -q
    local out="$ROOT/build/archive"
    rm -rf "$out/C706.xcarchive"
    xcodebuild -project C706.xcodeproj -scheme C706 -configuration Release \
        -destination 'generic/platform=iOS' -derivedDataPath "$out/derived" \
        -archivePath "$out/C706.xcarchive" ARCHS=arm64 CURRENT_PROJECT_VERSION=1 \
        CODE_SIGNING_ALLOWED=NO -quiet archive
    local bundle
    bundle=$(sed -n 's/^BUNDLE=//p' "$ROOT/ios/scripts/testflight.sh")
    python3 -B "$ROOT/ios/scripts/check-archive.py" \
        "$out/C706.xcarchive/Products/Applications/C706.app" 1 --bundle-id "$bundle"
}

steps=("$@")
[ ${#steps[@]} -gt 0 ] || steps=(tools swift build)
for s in "${steps[@]}"; do
    case "$s" in
        tools) tools ;;
        swift) swift_tests ;;
        build) build ;;
        archive) archive ;;
        *) echo "unknown step: $s" >&2; exit 2 ;;
    esac
done
