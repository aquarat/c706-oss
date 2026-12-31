#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Signing diagnostics for the CI runner, run by testflight.sh when codesign cannot use the
# distribution identity. Prints names, dates and fingerprints only, never key material.
#   signing-diag.sh KEYCHAIN [DER_CERT]
KC=$1
CERT=$2
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
echo "== date and session"
date -u
sw_vers 2>/dev/null | tr '\n' ' '; echo
id -un
launchctl managername 2>/dev/null || echo "managername: n/a"
echo "== keychains"
security list-keychains -d user
security default-keychain -d user
security show-keychain-info "$KC" 2>&1
echo "== certificate"
if [ -n "$CERT" ] && [ -f "$CERT" ]; then
  openssl x509 -inform DER -in "$CERT" -noout -subject -issuer -startdate -enddate -fingerprint -sha1
  openssl x509 -inform DER -in "$CERT" -out "${TMPDIR:-/tmp}/c706-diag-cert.pem"
  echo "-- verify-cert (codeSign policy, this keychain + system)"
  security verify-cert -c "${TMPDIR:-/tmp}/c706-diag-cert.pem" -p codeSign -k "$KC" 2>&1 | tail -3
  security verify-cert -c "${TMPDIR:-/tmp}/c706-diag-cert.pem" -p codeSign 2>&1 | tail -3
fi
echo "== WWDR intermediates (keychain, then system)"
for k in "$KC" /Library/Keychains/System.keychain; do
  echo "-- $k"
  security find-certificate -a -c "Worldwide Developer Relations" -p "$k" 2>/dev/null \
    | awk '/BEGIN/{n++} {print > ("/tmp/c706-wwdr-" n ".pem")}'
  for f in /tmp/c706-wwdr-*.pem; do
    [ -f "$f" ] || continue
    openssl x509 -in "$f" -noout -subject -enddate 2>/dev/null
    rm -f "$f"
  done
done
echo "-- Apple Root CA in the system roots"
security find-certificate -c "Apple Root CA" /System/Library/Keychains/SystemRootCertificates.keychain >/dev/null 2>&1 \
  && echo present || echo MISSING
echo "== can a throwaway self-signed identity sign here?"
T=$(mktemp -d "${TMPDIR:-/tmp}/c706-diag.XXXXXX")
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=c706 diag" \
  -addext "extendedKeyUsage=codeSigning" -addext "keyUsage=digitalSignature" \
  -keyout "$T/k.pem" -out "$T/c.pem" >/dev/null 2>&1
openssl pkcs12 -export -inkey "$T/k.pem" -in "$T/c.pem" -out "$T/i.p12" -passout pass:x -name "c706 diag" >/dev/null 2>&1
security create-keychain -p x "$T/d.keychain-db"
security unlock-keychain -p x "$T/d.keychain-db"
security import "$T/i.p12" -k "$T/d.keychain-db" -P x -T /usr/bin/codesign >/dev/null 2>&1
security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k x "$T/d.keychain-db" >/dev/null 2>&1
[ -s "$T/c.pem" ] && [ -s "$T/i.p12" ] || echo "self-signed: could not make the test identity (openssl)"
echo test > "$T/f.txt"
codesign -f -s "c706 diag" --keychain "$T/d.keychain-db" "$T/f.txt" 2>&1 && echo "self-signed: codesign works" \
  || echo "self-signed: codesign FAILS too (runner session or keychain service problem)"
security delete-keychain "$T/d.keychain-db" 2>/dev/null
rm -rf "$T"
