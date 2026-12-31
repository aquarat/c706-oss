# SPDX-License-Identifier: GPL-3.0-or-later
"""src/c706 must run on MicroPython 1.29, whose str lacks several CPython
methods. str.capitalize() in the sensor detail screen crashed the UI task on
the owner's C706 (2026-12-28) although every CPython test passed. This scans
the firmware sources for the missing methods (checked against the unix port's
str: capitalize, title, casefold, swapcase, zfill, ljust, rjust, expandtabs,
isalnum and the is* predicates below)."""

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MISSING = ("capitalize", "title", "casefold", "swapcase", "zfill", "ljust", "rjust",
           "expandtabs", "isalnum", "istitle", "isprintable", "isidentifier", "isdecimal",
           "isnumeric", "format_map", "maketrans", "translate")
PAT = re.compile(r"\.(%s)\(" % "|".join(MISSING))


def _sources():
    for base in (os.path.join(ROOT, "src", "c706"),
                 os.path.join(ROOT, "firmware", "boards", "MAGENE_C706", "modules")):
        for d, _dirs, files in os.walk(base):
            for f in files:
                if f.endswith(".py"):
                    yield os.path.join(d, f)


def test_no_cpython_only_str_methods():
    bad = []
    for p in _sources():
        with open(p, encoding="utf-8") as fh:
            for n, line in enumerate(fh, 1):
                code = line.split("#", 1)[0]
                if PAT.search(code):
                    bad.append("%s:%d: %s" % (os.path.relpath(p, ROOT), n, line.strip()))
    assert not bad, "\n".join(bad)


def test_cap():
    from c706 import compat
    assert compat.cap("searching") == "Searching" and compat.cap("") == "" and compat.cap(None) is None
