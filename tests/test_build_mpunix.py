# SPDX-License-Identifier: GPL-3.0-or-later
"""The MicroPython gate: src/c706 under the real MicroPython 1.29 unix port.

Every module of src/c706 is imported in its own `micropython` process
(build/mpunix/micropython from tools/mpunix.sh, or $MICROPYTHON). A module may
only fail on a missing device-only module (machine, esp32, bluetooth, ...;
gfx / c7map / lcd when the binary was built without them); anything else
fails the test. Then every tests/mpy/test_*.py file is run under MicroPython:
each top-level function named test_* is called with no arguments.

Skipped when the binary is missing, unless C706_REQUIRE_MPUNIX=1 (tools/test.sh
sets it).
"""

import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
MPY_TESTS = os.path.join(ROOT, "tests", "mpy")
MP = os.environ.get("MICROPYTHON") or os.path.join(ROOT, "build", "mpunix", "micropython")
REQUIRE = os.environ.get("C706_REQUIRE_MPUNIX") == "1"

# Modules that only exist on the device.
DEVICE_ONLY = {"machine", "esp", "esp32", "network", "bluetooth", "espnow", "neopixel",
               "lcd", "aioble", "ntptime", "webrepl", "dht", "onewire"}
# Native modules that the unix binary may or may not have built in.
NATIVE = ("gfx", "c7map")
TIMEOUT = 30


def _have_binary():
    return os.path.isfile(MP) and os.access(MP, os.X_OK)


def _run(code, timeout=TIMEOUT):
    return subprocess.run([MP, "-X", "heapsize=8m", "-c", code], cwd=ROOT,
                          capture_output=True, text=True, timeout=timeout)


def _path_code():
    # Only src/ goes on the path. sim/hostmods is NOT added: its gfx/c7map are
    # ctypes wrappers for CPython and do not even parse on MicroPython. Under
    # MicroPython the real C bindings are built into the binary (tools/mpunix.sh);
    # until they are, modules that import gfx/c7map are skipped, not failed.
    return "import sys\nsys.path.insert(0, %r)\n" % SRC


def _modules():
    mods = []
    base = os.path.join(SRC, "c706")
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        rel = os.path.relpath(dirpath, SRC).replace(os.sep, ".")
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            if fn == "__init__.py":
                mods.append(rel)
            else:
                mods.append(rel + "." + fn[:-3])
    return mods


def _mpy_tests():
    if not os.path.isdir(MPY_TESTS):
        return []
    return sorted(f for f in os.listdir(MPY_TESTS) if f.startswith("test_") and f.endswith(".py"))


@pytest.fixture(scope="module")
def mp():
    if not _have_binary():
        if REQUIRE:
            pytest.fail("no MicroPython unix port at %s (run tools/mpunix.sh)" % MP)
        pytest.skip("no MicroPython unix port at %s (run tools/mpunix.sh)" % MP)
    r = _run("import sys; print(sys.implementation.name, sys.implementation.version[:2])")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split()[0] == "micropython"
    allowed = set(DEVICE_ONLY)
    for name in NATIVE:
        if _run("import %s" % name).returncode != 0:
            allowed.add(name)
    return allowed


def _output(r):
    # The unix port prints some tracebacks (e.g. a SyntaxError from -c) on
    # stdout, others on stderr: always look at both, and at the exit status.
    return (r.stdout or "") + (r.stderr or "")


def _missing_module(text):
    # MicroPython: "ImportError: no module named 'machine'"
    marker = "ImportError: no module named '"
    i = text.rfind(marker)
    if i < 0:
        return None
    rest = text[i + len(marker):]
    return rest.split("'", 1)[0]


def test_unix_port_is_float32(mp):
    """The gate binary uses single-precision floats, like the ESP32 build."""
    r = _run("print(16777217.0 == 16777216.0)")
    assert r.stdout.strip() == "True", "build the unix port with tools/mpunix.sh (float32)"


def test_gate_catches_cpython_only_syntax(mp):
    """Dict unpacking in a literal is valid CPython and a SyntaxError on
    MicroPython 1.29 (it boot-looped the rowing computer); the gate must see it."""
    r = _run("d = {**{'a': 1}}\n")
    assert r.returncode != 0
    assert "SyntaxError" in _output(r)


@pytest.mark.parametrize("mod", _modules())
def test_import_under_micropython(mp, mod):
    r = _run(_path_code() + "import %s\n" % mod)
    if r.returncode == 0:
        return
    missing = _missing_module(_output(r))
    if missing is not None and missing.split(".")[0] in mp:
        pytest.skip("%s needs device-only module %r" % (mod, missing))
    pytest.fail("import %s failed under MicroPython:\n%s%s" % (mod, r.stdout, r.stderr))


@pytest.mark.parametrize("fname", _mpy_tests())
def test_mpy_tests(mp, fname):
    runner = _path_code() + (
        "sys.path.insert(0, %r)\n"
        "import %s as t\n"
        "n = 0\n"
        "for k in sorted(dir(t)):\n"
        "    if k.startswith('test_'):\n"
        "        getattr(t, k)()\n"
        "        n += 1\n"
        "print('ran', n)\n"
    ) % (MPY_TESTS, fname[:-3])
    r = _run(runner, timeout=120)
    assert r.returncode == 0, "%s failed under MicroPython:\n%s%s" % (fname, r.stdout, r.stderr)
