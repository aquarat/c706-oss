#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Archives the C706 app (with its share extension), signs it for distribution and uploads
# it to TestFlight. Adapted from another iOS app by the same author.
#   ios/scripts/testflight.sh             archive, check, upload
#   ios/scripts/testflight.sh --no-upload archive, check, export an .ipa only
# Needs the App Store Connect API key in the environment (ASC_KEY_ID, ASC_ISSUER_ID,
# ASC_KEY_PATH) and the app record in App Store Connect.
# Signing: manual on CI when ios/scripts/ci-signing.py has set C706_SIGN_IDENTITY,
# C706_SIGN_KEYCHAIN, C706_PROFILE_APP and C706_PROFILE_SHARE; otherwise automatic (a Mac
# with Xcode signed in, DEVELOPMENT_TEAM in ios/Config/Local.xcconfig).
set -eu
cd "$(dirname "$0")/.."
ROOT=$(cd .. && pwd)
# Homebrew's rsync breaks Xcode's IPA packaging ("Copy failed"): use the system tools,
# with Homebrew after them for xcodegen.
export PATH=/usr/bin:/bin:/usr/sbin:/sbin:$PATH:/opt/homebrew/bin
OUT="${C706_TESTFLIGHT_OUT:-${TMPDIR:-/tmp}/c706-testflight}"
BUNDLE=uk.co.aquarat.mp-oss-cycling-computer
# UTC timestamp: always increases, even when the same commit is uploaded again.
BUILD=$(date -u +%Y%m%d%H%M)
TEAM=$(sed -n 's/^DEVELOPMENT_TEAM *= *//p' Config/Local.xcconfig 2>/dev/null || true)
[ -n "$TEAM" ] || { echo "DEVELOPMENT_TEAM is not set in ios/Config/Local.xcconfig"; exit 1; }
AUTH="-authenticationKeyPath $ASC_KEY_PATH -authenticationKeyID $ASC_KEY_ID -authenticationKeyIssuerID $ASC_ISSUER_ID"
rm -rf "$OUT" && mkdir -p "$OUT"
if [ -n "${C706_SIGN_IDENTITY:-}" ]; then
  # CI: the archive is signed for distribution directly (no development certificate).
  # Unlocked in an earlier step's process, which doesn't last: codesign then fails with
  # errSecInternalComponent. The password sits next to the keychain (ci-signing.py).
  KCDIR=$(dirname "$C706_SIGN_KEYCHAIN")
  KCPW=$(cat "$KCDIR/keychain-password")
  security unlock-keychain -p "$KCPW" "$C706_SIGN_KEYCHAIN"
  security set-keychain-settings "$C706_SIGN_KEYCHAIN"
  # First run (2026-12-29) failed in codesign with "unable to build chain to self-signed
  # root" and errSecInternalComponent although the earlier app's two fixes were in: import Apple's
  # WWDR intermediate (fetched by ci-signing.py) into this keychain again, let codesign at
  # the key again, keep the keychain in the search list, and sign a scratch file first so a
  # failure shows its cause before a 1-minute archive.
  for c in "$KCDIR"/AppleWWDRCA*.cer; do
    [ -f "$c" ] && security import "$c" -k "$C706_SIGN_KEYCHAIN" >/dev/null 2>&1 || true
  done
  security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$KCPW" "$C706_SIGN_KEYCHAIN" >/dev/null
  case "$(security list-keychains -d user)" in
    *"$C706_SIGN_KEYCHAIN"*) ;;
    *) security list-keychains -d user -s "$C706_SIGN_KEYCHAIN" $(security list-keychains -d user | tr -d '"') ;;
  esac
  # The runner is a fresh VM per job whose jobs run in a "Background" launchd session with
  # no login keychain and no default keychain (signing-diag.sh, 2026-12-29); the chain
  # verifies, but codesign then fails with errSecInternalComponent. Make this keychain the
  # default when there is none (the VM is thrown away after the job).
  if ! security default-keychain -d user >/dev/null 2>&1; then
    security default-keychain -d user -s "$C706_SIGN_KEYCHAIN"
    echo "default keychain set to the signing keychain (none before)"
  fi
  security find-identity -v -p codesigning "$C706_SIGN_KEYCHAIN"
  security find-certificate -a -c "Worldwide Developer Relations" "$C706_SIGN_KEYCHAIN" 2>/dev/null \
    | sed -n 's/.*"labl"<blob>="\(.*\)"/  intermediate: \1/p'
  printf 'c706 signing check\n' > "$OUT/sign-check.txt"
  # On some fresh runner VMs codesign fails like this for a while and on others not at all
  # (2026-12-29: one run signed, the next did not, same commit): retry for about a minute,
  # unlocking again each time, before giving up.
  tries=0
  until codesign -f -s "$C706_SIGN_IDENTITY" --keychain "$C706_SIGN_KEYCHAIN" "$OUT/sign-check.txt"; do
    tries=$((tries + 1))
    [ "$tries" -lt 6 ] || break
    echo "codesign check failed (try $tries), again in 10 s"
    sleep 10
    security unlock-keychain -p "$KCPW" "$C706_SIGN_KEYCHAIN"
    security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$KCPW" "$C706_SIGN_KEYCHAIN" >/dev/null
  done
  if [ "$tries" -ge 6 ]; then
    echo "codesign cannot use the distribution identity; diagnostics (no secrets):"
    sh "$ROOT/ios/scripts/signing-diag.sh" "$C706_SIGN_KEYCHAIN" "${DIST_CERT_PATH:-}" || true
    exit 1
  fi
  echo "codesign check passed"
  SIGN="CODE_SIGN_STYLE=Manual CODE_SIGN_IDENTITY=$C706_SIGN_IDENTITY OTHER_CODE_SIGN_FLAGS=--keychain=$C706_SIGN_KEYCHAIN"
  EXPORT_SIGNING="<key>signingStyle</key><string>manual</string>
  <key>signingCertificate</key><string>$C706_SIGN_IDENTITY</string>
  <key>provisioningProfiles</key><dict>
    <key>$BUNDLE</key><string>$C706_PROFILE_APP</string>
    <key>$BUNDLE.share</key><string>$C706_PROFILE_SHARE</string>
  </dict>"
else
  SIGN="-allowProvisioningUpdates $AUTH"
  EXPORT_SIGNING="<key>signingStyle</key><string>automatic</string>"
fi

xcodegen generate -q
# shellcheck disable=SC2086
xcodebuild -project C706.xcodeproj -scheme C706 -configuration Release -destination 'generic/platform=iOS' \
  -archivePath "$OUT/C706.xcarchive" ARCHS=arm64 CURRENT_PROJECT_VERSION="$BUILD" \
  C706_PROFILE_APP="${C706_PROFILE_APP:-}" C706_PROFILE_SHARE="${C706_PROFILE_SHARE:-}" \
  $SIGN -quiet archive

APP="$OUT/C706.xcarchive/Products/Applications/C706.app"
# What App Store Connect would reject (bundle id, build number, encryption key, icons,
# privacy manifest).
BUNDLE_ID=$BUNDLE python3 -B "$ROOT/ios/scripts/check-archive.py" "$APP" "$BUILD"
# The share extension must be inside, carrying the App Group.
EXT="$APP/PlugIns/C706Share.appex"
[ -d "$EXT" ] || { echo "the share extension is missing from the app"; exit 1; }
if [ -n "${C706_SIGN_IDENTITY:-}" ]; then
  for b in "$APP" "$EXT"; do
    codesign --verify --strict "$b"
    codesign -d --entitlements - --xml "$b" > "$OUT/ent.plist"
    grep -q "group.$BUNDLE" "$OUT/ent.plist" || { echo "no App Group in the signature of $b"; exit 1; }
  done
fi

cat > "$OUT/export.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>method</key><string>app-store-connect</string>
  <key>destination</key><string>export</string>
  <key>teamID</key><string>$TEAM</string>
  $EXPORT_SIGNING
  <key>uploadSymbols</key><true/>
</dict></plist>
PLIST
# shellcheck disable=SC2086
xcodebuild -exportArchive -archivePath "$OUT/C706.xcarchive" -exportPath "$OUT/export" \
  -exportOptionsPlist "$OUT/export.plist" -allowProvisioningUpdates $AUTH

if [ "${1:-}" = --no-upload ]; then echo "build $BUILD: $OUT/export/C706.ipa (not uploaded)"; exit 0; fi
# altool finds the key in ~/.appstoreconnect/private_keys.
xcrun altool --upload-app -f "$OUT/export/C706.ipa" -t ios --apiKey "$ASC_KEY_ID" --apiIssuer "$ASC_ISSUER_ID"
echo "build $BUILD uploaded"
