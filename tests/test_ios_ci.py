# SPDX-License-Identifier: GPL-3.0-or-later
"""iOS CI wiring (decisions 261229-190000-88, 261230-223800-182): the push-time workflow
uses no secrets and runs on hosted runners where it is public, the release workflow runs only
from main or an ios-v* tag, and the names the signing script prints are the ones
testflight.sh and project.yml read."""

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*p):
    with open(os.path.join(ROOT, *p)) as f:
        return f.read()


def test_push_workflow_has_no_secrets():
    text = read(".github", "workflows", "ios.yml")
    assert not re.search(r"secrets\.", text)
    assert "runs-on: macos-" in text
    assert "run: ios/scripts/ci.sh archive" in text


def test_testflight_checks_the_archive():
    tf = read("ios", "scripts", "testflight.sh")
    # the public copy's line (a "# public:" comment here)
    assert 'BUNDLE_ID=$BUNDLE python3 -B "$ROOT/ios/scripts/check-archive.py" "$APP" "$BUILD"' in tf


def test_signing_names_match():
    printed = set(re.findall(r'print\(f"(C706_[A-Z_]+)=', read("ios", "scripts", "ci-signing.py")))
    assert printed == {"C706_SIGN_IDENTITY", "C706_SIGN_KEYCHAIN", "C706_PROFILE_APP", "C706_PROFILE_SHARE"}
    tf = read("ios", "scripts", "testflight.sh")
    for name in printed:
        assert "$" + name in tf or "${" + name in tf
    proj = read("ios", "project.yml")
    assert "PROVISIONING_PROFILE_SPECIFIER: $(C706_PROFILE_APP)" in proj
    assert "PROVISIONING_PROFILE_SPECIFIER: $(C706_PROFILE_SHARE)" in proj
    base = read("ios", "Config", "Base.xcconfig")
    assert "C706_PROFILE_APP =" in base and '#include? "Local.xcconfig"' in base
    assert "Config/Local.xcconfig" in read("ios", ".gitignore")


def test_bundle_ids_agree():
    proj = read("ios", "project.yml")
    app = re.search(r"PRODUCT_BUNDLE_IDENTIFIER: (\S+)\n\s+PRODUCT_NAME: C706\n", proj).group(1)
    assert "PRODUCT_BUNDLE_IDENTIFIER: %s.share" % app in proj
    assert "BUNDLE=%s\n" % app in read("ios", "scripts", "testflight.sh")
    assert "group.%s" % app in proj
