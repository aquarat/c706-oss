# SPDX-License-Identifier: GPL-3.0-or-later
"""The QEMU board variant and the QEMU tooling, without running QEMU.

MAGENE_C706_QEMU must differ from MAGENE_C706 only in its console; the QEMU
partition table only in ota_1; the SD card image must be a valid FAT32
volume holding the files given. tests/test_qemu_selftest.py boots the image.
"""

import os
import re
import shutil
import struct
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOARDS = os.path.join(ROOT, "firmware", "boards")
REAL = os.path.join(BOARDS, "MAGENE_C706")
QEMU_BOARD = os.path.join(BOARDS, "MAGENE_C706_QEMU")
QEMU_DIR = os.path.join(ROOT, "firmware", "qemu")

sys.path.insert(0, QEMU_DIR)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import mkfat  # noqa: E402
import qemu  # noqa: E402


def _manifest_calls(board_dir):
    """Run a board manifest with stand-ins for the manifest API; returns the
    calls with every path made absolute (as manifestfile.py does)."""
    calls = []
    pv = {"BOARD_DIR": board_dir, "PORT_DIR": "/PORT", "MPY_DIR": "/MPY"}

    def res(p):
        for k, v in pv.items():
            p = p.replace("$(%s)" % k, v)
        return os.path.normpath(os.path.join(board_dir, p))

    def freeze(path, files=None, **kw):
        calls.append(("freeze", res(path), tuple(files or ())))

    def include(path, **kw):
        calls.append(("include", res(path)))

    def require(name, **kw):
        calls.append(("require", name))

    def package(name, files=None, base_path=".", **kw):
        calls.append(("package", name, res(base_path)))

    with open(os.path.join(board_dir, "manifest.py")) as f:
        exec(f.read(), {"freeze": freeze, "include": include, "require": require,
                        "package": package, "module": lambda *a, **k: None})
    return calls


def test_manifest_freezes_the_same_as_the_real_board():
    assert _manifest_calls(QEMU_BOARD) == _manifest_calls(REAL)


def _kv(path):
    out = {}
    with open(path) as f:
        for ln in f:
            ln = ln.strip()
            if ln and not ln.startswith("#"):
                k, _, v = ln.partition("=")
                out[k] = v
    return out


def test_sdkconfig_qemu_changes_only_the_console():
    for k in _kv(os.path.join(QEMU_BOARD, "sdkconfig.qemu")):
        assert k.startswith("CONFIG_ESP_CONSOLE_"), k


def test_cmake_uses_the_real_board_fragments_then_qemu():
    def defaults(path):
        with open(path) as f:
            text = f.read()
        block = re.search(r"set\(SDKCONFIG_DEFAULTS(.*?)\)", text, re.S).group(1)
        return [ln.strip() for ln in block.splitlines() if ln.strip()]

    real = defaults(os.path.join(REAL, "mpconfigboard.cmake"))
    q = defaults(os.path.join(QEMU_BOARD, "mpconfigboard.cmake"))
    want = [x.replace("${MICROPY_BOARD_DIR}/sdkconfig.board",
                      "${MICROPY_BOARD_DIR}/../MAGENE_C706/sdkconfig.board") for x in real]
    assert q == want + ["${MICROPY_BOARD_DIR}/sdkconfig.qemu"]


def test_mpconfigboard_h_includes_the_real_one():
    with open(os.path.join(QEMU_BOARD, "mpconfigboard.h")) as f:
        text = f.read()
    assert '#include "../MAGENE_C706/mpconfigboard.h"' in text
    assert re.search(r"#define MICROPY_HW_UART_REPL\s+\(1\)", text)


def _csv(path):
    rows = []
    with open(path) as f:
        for ln in f:
            ln = ln.split("#")[0].strip()
            if ln:
                rows.append([c.strip() for c in ln.split(",")])
    return rows


def test_qemu_partition_table_differs_only_in_ota_1():
    real = _csv(os.path.join(REAL, "partitions-c706.csv"))
    q = _csv(os.path.join(QEMU_DIR, "partitions-qemu.csv"))
    assert [r[:4] for r in q] == [r[:4] for r in real]
    for a, b in zip(real, q):
        if a[0] != "ota_1":
            assert a == b
    for r in q:
        assert int(r[3], 0) + int(r[4], 0) <= 16 * 1024 * 1024, r


def _fat_read(img, path):
    """Minimal FAT32 reader for the test: contents of path, or None."""
    bps, spc, rsvd, nfats = struct.unpack_from("<HBHB", img, 11)
    fatsz = struct.unpack_from("<I", img, 36)[0]
    rootc = struct.unpack_from("<I", img, 44)[0]
    data0 = (rsvd + nfats * fatsz) * bps
    csize = bps * spc

    def chain(c):
        while c < 0x0FFFFFF8:
            yield c
            c = struct.unpack_from("<I", img, rsvd * bps + 4 * c)[0] & 0x0FFFFFFF

    def read(c):
        return b"".join(img[data0 + (x - 2) * csize:data0 + (x - 1) * csize] for x in chain(c))

    cluster = rootc
    parts = path.split("/")
    for i, name in enumerate(parts):
        d = read(cluster)
        base, _, ext = name.upper().partition(".")
        want = base.ljust(8).encode() + ext.ljust(3).encode()
        for off in range(0, len(d), 32):
            e = d[off:off + 32]
            if e[0] == 0:
                return None
            if e[:11] == want:
                c = struct.unpack_from("<H", e, 20)[0] << 16 | struct.unpack_from("<H", e, 26)[0]
                size = struct.unpack_from("<I", e, 28)[0]
                if i == len(parts) - 1:
                    return read(c)[:size] if c else b""
                cluster = c
                break
        else:
            return None
    return None


def test_mkfat_image_holds_the_files(tmp_path):
    data = bytes(range(256)) * 300
    img = mkfat.make(64, [("c706/maps/oakham.c7m", data),
                          ("c706/config/settings.json", b'{"theme": "night"}'),
                          ("c706/config/pages.json", b"[]")])
    assert len(img) == 64 * 1024 * 1024
    assert img[510:512] == b"\x55\xAA" and img[82:87] == b"FAT32"
    assert _fat_read(img, "c706/maps/oakham.c7m") == data
    # long names get NAME~N.EXT aliases next to their VFAT entries
    assert _fat_read(img, "c706/config/settin~1.jso") == b'{"theme": "night"}'
    assert _fat_read(img, "c706/config/pages~1.jso") == b"[]"
    assert _fat_read(img, "c706/nothing") is None
    fsck = shutil.which("fsck.fat")
    if fsck:
        p = tmp_path / "sd.img"
        p.write_bytes(img)
        r = subprocess.run([fsck, "-n", "-l", str(p)], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
        # fsck.fat shows short names in upper case (it ignores the NT case flags)
        assert "/C706/CONFIG/settings.json (SETTIN~1.JSO)" in r.stdout
        assert "/C706/MAPS/OAKHAM.C7M" in r.stdout


def test_mkfat_names():
    assert mkfat._short("oakham.c7m") == (b"OAKHAM  C7M", 0x18)
    assert mkfat._short("C706") == (b"C706       ", 0)
    assert mkfat._short("settings.json") is None
    assert mkfat._short("a b") is None
    assert mkfat._alias("settings.json", set()) == b"SETTIN~1JSO"
    assert mkfat._alias("settings.json", {b"SETTIN~1JSO"}) == b"SETTIN~2JSO"
    with pytest.raises(ValueError):
        mkfat.make(3, [])


def test_selfcheck_scene_is_deterministic_on_the_host():
    lib = os.path.join(ROOT, "build", "host", "libc706gfx.so")
    if not os.path.exists(os.environ.get("C706_GFXLIB", lib)):
        pytest.skip("host library not built (tools/hostlib.sh)")
    assert qemu.host_gfx_reference() == qemu.host_gfx_reference()


def test_frozen_module_list_names_c706_modules(tmp_path):
    names = qemu.frozen_modules(str(tmp_path))  # no build there: falls back to src/
    assert "c706_boot" in names and "c706.main" in names and "c706.hal.device" in names
    fake = tmp_path / "frozen_content.c"
    fake.write_text('const char mp_frozen_names[] = {\n "main.py\\0"\n "c706_boot.py\\0"\n'
                    ' "c706/__init__.py\\0"\n "c706/app.py\\0"\n "x.mpy\\0"\n};\n')
    assert qemu.frozen_modules(str(tmp_path)) == ["c706_boot", "c706", "c706.app"]


def test_boot_verdict():
    ev = {"panics": 0, "starts": 1, "tracebacks": 0, "repl": False, "seconds": 20,
          "policy_repl": False, "errors": []}
    assert qemu.boot_verdict(ev, True)[0]
    assert not qemu.boot_verdict(dict(ev, panics=1), True)[0]
    assert not qemu.boot_verdict(dict(ev, starts=3, tracebacks=3), True)[0]
    nosd = dict(ev, starts=3, tracebacks=3, repl=True, policy_repl=True,
                errors=["TypeError: x"])
    ok, why = qemu.boot_verdict(nosd, False)
    assert ok and "TypeError" in why
    assert qemu.boot_verdict(ev, False)[0]          # app runs without a card: fine too
    assert not qemu.boot_verdict(dict(nosd, policy_repl=False), False)[0]
