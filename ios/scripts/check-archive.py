#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check an archived C706.app for what App Store Connect would refuse, before any upload.

    ios/scripts/check-archive.py PATH/TO/C706.app BUILD [--bundle-id ID]

The bundle identifier comes from --bundle-id or $BUNDLE_ID. Checks, each reported in words:
- CFBundleIdentifier and CFBundleVersion are the expected ones;
- ITSAppUsesNonExemptEncryption is the Boolean false (a string "NO" is not accepted);
- the app has its icon (CFBundleIcons -> AppIcon and a compiled Assets.car);
- PrivacyInfo.xcprivacy is there, parses, and declares a reason for every category of
  Apple's "required reason" APIs that the executable imports (read with `xcrun nm -u`;
  skipped with a note where xcrun is missing, e.g. on Linux);
- the share extension C706Share.appex is inside with the identifier <bundle id>.share.
Exit status 0 when every check passes, 1 otherwise. Standard library only.
"""

import argparse
import os
import plistlib
import shutil
import subprocess
import sys

# Required-reason API categories and imported symbols that put an app in them (Apple's
# "Describing use of required reason API"; the symbols Swift and Foundation bring in).
CATEGORIES = {
    "NSPrivacyAccessedAPICategoryFileTimestamp": (
        "_stat", "_fstat", "_lstat", "_fstatat", "_getattrlist", "_fgetattrlist", "_getattrlistat",
        "_getattrlistbulk", "_NSFileCreationDate", "_NSFileModificationDate",
        "_NSURLContentModificationDateKey", "_NSURLCreationDateKey"),
    "NSPrivacyAccessedAPICategorySystemBootTime": ("_mach_absolute_time",),
    "NSPrivacyAccessedAPICategoryDiskSpace": (
        "_statfs", "_fstatfs", "_statvfs", "_fstatvfs", "_NSFileSystemFreeSize", "_NSFileSystemSize",
        "_NSURLVolumeAvailableCapacityKey", "_NSURLVolumeAvailableCapacityForImportantUsageKey"),
    "NSPrivacyAccessedAPICategoryUserDefaults": ("_OBJC_CLASS_$_NSUserDefaults",),
}


def read_plist(path):
    with open(path, "rb") as f:
        return plistlib.load(f)


def imported_symbols(executable):
    """Undefined (imported) symbols of the executable, or None without xcrun."""
    if not shutil.which("xcrun"):
        return None
    out = subprocess.run(["xcrun", "nm", "-u", executable], capture_output=True, text=True)
    if out.returncode != 0:
        raise SystemExit("nm failed on %s: %s" % (executable, out.stderr.strip()))
    return {line.strip() for line in out.stdout.splitlines() if line.strip()}


def declared_categories(manifest):
    found = set()
    for entry in manifest.get("NSPrivacyAccessedAPITypes", []):
        if entry.get("NSPrivacyAccessedAPITypeReasons"):
            found.add(entry.get("NSPrivacyAccessedAPIType"))
    return found


def check(app, build, bundle_id):
    errors, notes = [], []
    info = read_plist(os.path.join(app, "Info.plist"))
    got = info.get("CFBundleIdentifier")
    if got != bundle_id:
        errors.append("the bundle identifier is %r, not %r" % (got, bundle_id))
    if info.get("CFBundleVersion") != build:
        errors.append("the build number is %r, not %r" % (info.get("CFBundleVersion"), build))
    if info.get("ITSAppUsesNonExemptEncryption") is not False:
        errors.append("ITSAppUsesNonExemptEncryption must be the Boolean false")
    primary = info.get("CFBundleIcons", {}).get("CFBundlePrimaryIcon", {})
    if primary.get("CFBundleIconName") != "AppIcon":
        errors.append("CFBundleIcons names no AppIcon")
    if not os.path.isfile(os.path.join(app, "Assets.car")):
        errors.append("there is no compiled asset catalogue (Assets.car), so no app icon")

    manifest_path = os.path.join(app, "PrivacyInfo.xcprivacy")
    manifest = None
    if not os.path.isfile(manifest_path):
        errors.append("PrivacyInfo.xcprivacy is missing")
    else:
        try:
            manifest = read_plist(manifest_path)
        except (plistlib.InvalidFileException, ValueError) as e:
            errors.append("PrivacyInfo.xcprivacy does not parse: %s" % e)

    executable = os.path.join(app, info.get("CFBundleExecutable", os.path.basename(app)[:-4]))
    symbols = imported_symbols(executable) if os.path.isfile(executable) else set()
    if symbols is None:
        notes.append("xcrun not found: required-reason APIs not checked")
    elif manifest is not None:
        declared = declared_categories(manifest)
        for category, names in sorted(CATEGORIES.items()):
            used = sorted(set(names) & symbols)
            if used and category not in declared:
                errors.append("the executable uses %s (%s) but PrivacyInfo.xcprivacy gives no "
                              "reason for it" % (category.replace("NSPrivacyAccessedAPICategory", ""),
                                                 ", ".join(used)))

    ext = os.path.join(app, "PlugIns", "C706Share.appex")
    if not os.path.isdir(ext):
        errors.append("the share extension C706Share.appex is missing")
    else:
        ext_id = read_plist(os.path.join(ext, "Info.plist")).get("CFBundleIdentifier")
        if ext_id != bundle_id + ".share":
            errors.append("the share extension's identifier is %r, not %r" % (ext_id, bundle_id + ".share"))
    return errors, notes


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("app")
    ap.add_argument("build")
    ap.add_argument("--bundle-id", default=os.environ.get("BUNDLE_ID"))
    a = ap.parse_args(argv)
    if not a.bundle_id:
        ap.error("give --bundle-id or set BUNDLE_ID")
    errors, notes = check(a.app.rstrip("/"), a.build, a.bundle_id)
    for n in notes:
        print("note: " + n)
    if errors:
        print("%s %s would be refused:" % (os.path.basename(a.app.rstrip("/")), a.build))
        for e in errors:
            print("- " + e)
        return 1
    print("%s %s: identifier, build number, encryption declaration, icon, privacy manifest and "
          "share extension checked" % (os.path.basename(a.app.rstrip("/")), a.build))
    return 0


if __name__ == "__main__":
    sys.exit(main())
