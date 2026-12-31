#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Distribution signing on a throwaway CI machine (the signed iOS release workflow).

Adapted from another iOS app by the same author, for the C706 app and its share extension. Imports an existing Apple Distribution certificate (key + certificate
files, from CI secrets) into a new keychain, and installs App Store profiles
"C706 AppStore <bundle id>" for the app and the share extension: the existing ones if they
cover that certificate, else new ones (via the App Store Connect API). Prints the settings
for ios/scripts/testflight.sh as KEY=value lines (for $GITHUB_ENV):
  C706_SIGN_IDENTITY, C706_SIGN_KEYCHAIN, C706_PROFILE_APP, C706_PROFILE_SHARE

Environment: ASC_KEY_PATH, ASC_KEY_ID, ASC_ISSUER_ID (App Store Connect API key),
DIST_KEY_PATH (PEM private key), DIST_CERT_PATH (DER certificate), BUNDLE_ID (the app's;
the extension is BUNDLE_ID.share), and RUNNER_TEMP (where the keychain goes). Never
creates or revokes certificates, and only replaces profiles with its own names. Stdlib,
openssl and security only (no pip). The App Group capability comes with the App IDs
(set in the developer portal), so the generated profiles carry it.
"""
import base64
import hashlib
import json
import os
import pathlib
import plistlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

OPENSSL = "/usr/bin/openssl"  # LibreSSL: its PKCS#12 files import into the keychain
PROFILE_DIRS = [pathlib.Path.home() / "Library/MobileDevice/Provisioning Profiles",
                pathlib.Path.home() / "Library/Developer/Xcode/UserData/Provisioning Profiles"]


def log(msg):
    print(f"==> {msg}", file=sys.stderr, flush=True)


def run(*cmd, input=None):
    return subprocess.run(cmd, input=input, capture_output=True, check=True).stdout


class Asc:
    def __init__(self, key_path, key_id, issuer):
        self.key_path, self.key_id, self.issuer = key_path, key_id, issuer

    def token(self):
        b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=")  # noqa: E731
        # issued a minute back: a runner VM clock slightly ahead of Apple's made one call of a
        # run fail with 401 NOT_AUTHORIZED (2026-12-29)
        now = int(time.time())
        msg = b64(json.dumps({"alg": "ES256", "kid": self.key_id, "typ": "JWT"}).encode()) + b"." + \
            b64(json.dumps({"iss": self.issuer, "iat": now - 60, "exp": now + 900,
                            "aud": "appstoreconnect-v1"}).encode())
        der = run(OPENSSL, "dgst", "-sha256", "-sign", self.key_path, input=msg)
        # DER ECDSA signature -> raw r || s (JWS)
        def integer(i):
            assert der[i] == 2
            n = der[i + 1]
            return der[i + 2:i + 2 + n], i + 2 + n
        r, i = integer(2)
        s, _ = integer(i)
        sig = r.lstrip(b"\0").rjust(32, b"\0") + s.lstrip(b"\0").rjust(32, b"\0")
        return (msg + b"." + b64(sig)).decode()

    def call(self, method, path, body=None, retry=True):
        req = urllib.request.Request("https://api.appstoreconnect.apple.com" + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": "Bearer " + self.token(),
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code == 401 and retry:
                log(f"App Store Connect API {method} {path}: 401, retrying once with a new token")
                time.sleep(2)
                return self.call(method, path, body, retry=False)
            sys.exit(f"App Store Connect API {method} {path}: HTTP {e.code}\n{e.read().decode()[:2000]}")

    def all(self, path):
        out = []
        while path:
            d = self.call("GET", path)
            out += d.get("data", [])
            nxt = d.get("links", {}).get("next")
            path = nxt.replace("https://api.appstoreconnect.apple.com", "") if nxt else None
        return out


def keychain(tmp: pathlib.Path) -> pathlib.Path:
    kc = tmp / "c706-signing.keychain-db"
    pw = run(OPENSSL, "rand", "-hex", "24").decode().strip()
    run("security", "create-keychain", "-p", pw, str(kc))
    run("security", "set-keychain-settings", str(kc))  # no auto-lock
    run("security", "unlock-keychain", "-p", pw, str(kc))
    current = [l.strip().strip('"') for l in run("security", "list-keychains", "-d", "user").decode().splitlines()
               if l.strip()]
    run("security", "list-keychains", "-d", "user", "-s", str(kc), *current)
    (tmp / "keychain-password").write_text(pw)
    return kc


def import_identity(kc, key_path, cert_path, tmp) -> str:
    pw = (tmp / "keychain-password").read_text()
    pem = tmp / "dist-cert.pem"
    run(OPENSSL, "x509", "-inform", "DER", "-in", cert_path, "-out", str(pem))
    p12, p12_pw = tmp / "dist.p12", run(OPENSSL, "rand", "-hex", "16").decode().strip()
    run(OPENSSL, "pkcs12", "-export", "-inkey", key_path, "-in", str(pem), "-out", str(p12),
        "-passout", "pass:" + p12_pw, "-name", "C706 distribution")
    run("security", "import", str(p12), "-k", str(kc), "-P", p12_pw, "-T", "/usr/bin/codesign", "-T", "/usr/bin/security")
    run("security", "set-key-partition-list", "-S", "apple-tool:,apple:,codesign:", "-s", "-k", pw, str(kc))
    p12.unlink()
    # The identity is only valid with Apple's WWDR intermediate (G3, G4...), which a fresh
    # machine may lack: fetch the one that issued this certificate.
    issuer = run(OPENSSL, "x509", "-in", str(pem), "-noout", "-issuer").decode()
    gen = re.search(r"OU\s*=\s*(G\d+)", issuer)
    if gen:
        wwdr = tmp / f"AppleWWDRCA{gen.group(1)}.cer"
        urllib.request.urlretrieve(f"https://www.apple.com/certificateauthority/AppleWWDRCA{gen.group(1)}.cer", wwdr)
        subprocess.run(["security", "import", str(wwdr), "-k", str(kc)], capture_output=True)  # fails if present
    sha1 = hashlib.sha1(pathlib.Path(cert_path).read_bytes()).hexdigest().upper()
    if sha1 not in run("security", "find-identity", "-v", "-p", "codesigning", str(kc)).decode():
        # Why not (no secrets: names, dates, fingerprints and whether the key matches).
        log(run(OPENSSL, "x509", "-in", str(pem), "-noout", "-subject", "-issuer", "-enddate").decode())
        cert_pub = run(OPENSSL, "x509", "-in", str(pem), "-noout", "-pubkey")
        key_pub = run(OPENSSL, "pkey", "-in", key_path, "-pubout")
        log(f"key matches certificate: {cert_pub.strip() == key_pub.strip()}")
        log(run("security", "find-identity", "-p", "codesigning", str(kc)).decode())
        sys.exit("the certificate and key do not form a valid signing identity")
    return sha1


def install(content: bytes) -> str:
    start, end = content.index(b"<?xml"), content.index(b"</plist>") + len(b"</plist>")
    uuid = plistlib.loads(content[start:end])["UUID"]
    for d in PROFILE_DIRS:
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{uuid}.mobileprovision").write_bytes(content)
    return uuid


def profile(asc, identifier, cert_id) -> str:
    bundles = [b for b in asc.all(f"/v1/bundleIds?filter[identifier]={identifier}&limit=200")
               if b["attributes"]["identifier"] == identifier]
    if not bundles:
        sys.exit(f"bundle ID {identifier} is not registered (register it in the developer portal)")
    name = f"C706 AppStore {identifier}"
    for p in asc.all(f"/v1/profiles?filter[name]={urllib.parse.quote(name)}&limit=200"):
        if p["attributes"]["name"] != name:
            continue
        if p["attributes"].get("profileState") == "ACTIVE" and \
                cert_id in {c["id"] for c in asc.all(f"/v1/profiles/{p['id']}/certificates?limit=200")}:
            content = p["attributes"].get("profileContent") or \
                asc.call("GET", f"/v1/profiles/{p['id']}")["data"]["attributes"]["profileContent"]
            log(f"Installed profile '{name}' ({install(base64.b64decode(content))})")
            return name
        log(f"Replacing profile '{name}'")
        asc.call("DELETE", f"/v1/profiles/{p['id']}")
    d = asc.call("POST", "/v1/profiles", {"data": {
        "type": "profiles", "attributes": {"name": name, "profileType": "IOS_APP_STORE"},
        "relationships": {"bundleId": {"data": {"type": "bundleIds", "id": bundles[0]["id"]}},
                          "certificates": {"data": [{"type": "certificates", "id": cert_id}]}}}})
    log(f"Created profile '{name}' ({install(base64.b64decode(d['data']['attributes']['profileContent']))})")
    return name


def main():
    env = os.environ
    tmp = pathlib.Path(env.get("RUNNER_TEMP") or env["TMPDIR"]) / "c706-signing"
    tmp.mkdir(mode=0o700, parents=True, exist_ok=True)
    asc = Asc(env["ASC_KEY_PATH"], env["ASC_KEY_ID"], env["ASC_ISSUER_ID"])
    kc = keychain(tmp)
    sha1 = import_identity(kc, env["DIST_KEY_PATH"], env["DIST_CERT_PATH"], tmp)
    der = pathlib.Path(env["DIST_CERT_PATH"]).read_bytes()
    certs = [c for c in asc.all("/v1/certificates?limit=200")
             if base64.b64decode(c["attributes"].get("certificateContent") or "") == der]
    if not certs:
        sys.exit("the distribution certificate is not (or no longer) valid in this team")
    log(f"Distribution certificate {certs[0]['id']} ({sha1})")
    bundle = env["BUNDLE_ID"]
    print(f"C706_SIGN_IDENTITY={sha1}")
    print(f"C706_SIGN_KEYCHAIN={kc}")
    print(f"C706_PROFILE_APP={profile(asc, bundle, certs[0]['id'])}")
    print(f"C706_PROFILE_SHARE={profile(asc, bundle + '.share', certs[0]['id'])}")


if __name__ == "__main__":
    main()
