# SPDX-License-Identifier: GPL-3.0-or-later
"""ios/scripts/check-archive.py on a made-up app bundle (no Xcode needed: without xcrun the
required-reason scan is skipped with a note)."""

import importlib.util
import os
import plistlib

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "check_archive", os.path.join(ROOT, "ios", "scripts", "check-archive.py"))
ca = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ca)

BUNDLE = "org.example.c706"


def make_app(tmp_path, **info_changes):
    app = tmp_path / "C706.app"
    (app / "PlugIns" / "C706Share.appex").mkdir(parents=True)
    info = {"CFBundleIdentifier": BUNDLE, "CFBundleVersion": "7", "CFBundleExecutable": "C706",
            "ITSAppUsesNonExemptEncryption": False,
            "CFBundleIcons": {"CFBundlePrimaryIcon": {"CFBundleIconName": "AppIcon"}}}
    info.update(info_changes)
    (app / "Info.plist").write_bytes(plistlib.dumps(info))
    (app / "Assets.car").write_bytes(b"car")
    (app / "C706").write_bytes(b"\xcf\xfa\xed\xfe")
    (app / "PrivacyInfo.xcprivacy").write_bytes(plistlib.dumps({
        "NSPrivacyAccessedAPITypes": [{"NSPrivacyAccessedAPIType":
                                       "NSPrivacyAccessedAPICategoryUserDefaults",
                                       "NSPrivacyAccessedAPITypeReasons": ["CA92.1"]}]}))
    (app / "PlugIns" / "C706Share.appex" / "Info.plist").write_bytes(
        plistlib.dumps({"CFBundleIdentifier": BUNDLE + ".share"}))
    return app


@pytest.fixture(autouse=True)
def no_xcrun(monkeypatch):
    monkeypatch.setattr(ca, "imported_symbols", lambda exe: None)


def test_a_good_app_passes(tmp_path):
    errors, notes = ca.check(str(make_app(tmp_path)), "7", BUNDLE)
    assert errors == []
    assert notes == ["xcrun not found: required-reason APIs not checked"]


@pytest.mark.parametrize("change, words", [
    ({"CFBundleIdentifier": "org.example.other"}, "bundle identifier"),
    ({"CFBundleVersion": "8"}, "build number"),
    ({"ITSAppUsesNonExemptEncryption": "NO"}, "Boolean false"),
    ({"CFBundleIcons": {}}, "AppIcon"),
])
def test_info_plist_problems(tmp_path, change, words):
    errors, _ = ca.check(str(make_app(tmp_path, **change)), "7", BUNDLE)
    assert len(errors) == 1 and words in errors[0]


def test_missing_manifest_icon_and_extension(tmp_path):
    app = make_app(tmp_path)
    os.remove(app / "PrivacyInfo.xcprivacy")
    os.remove(app / "Assets.car")
    os.remove(app / "PlugIns" / "C706Share.appex" / "Info.plist")
    os.rmdir(app / "PlugIns" / "C706Share.appex")
    errors, _ = ca.check(str(app), "7", BUNDLE)
    assert any("PrivacyInfo.xcprivacy is missing" in e for e in errors)
    assert any("Assets.car" in e for e in errors)
    assert any("C706Share.appex is missing" in e for e in errors)


def test_required_reason_categories(tmp_path, monkeypatch):
    monkeypatch.setattr(ca, "imported_symbols",
                        lambda exe: {"_OBJC_CLASS_$_NSUserDefaults", "_mach_absolute_time", "_open"})
    errors, notes = ca.check(str(make_app(tmp_path)), "7", BUNDLE)
    assert notes == []
    assert len(errors) == 1 and "SystemBootTime" in errors[0] and "_mach_absolute_time" in errors[0]


def test_the_real_manifest_parses():
    manifests = [os.path.join(d, f) for d, _, files in os.walk(os.path.join(ROOT, "ios"))
                 for f in files if f == "PrivacyInfo.xcprivacy"]
    assert manifests
    for m in manifests:
        with open(m, "rb") as f:
            assert "NSPrivacyAccessedAPITypes" in plistlib.load(f)
