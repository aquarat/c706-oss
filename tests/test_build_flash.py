# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/flash.py against a fake flash file (no device is ever touched)."""

import hashlib
import importlib.util
import json
import os
import struct

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV = os.path.join(ROOT, "firmware", "boards", "MAGENE_C706", "partitions-c706.csv")

_spec = importlib.util.spec_from_file_location("c706_flash_tool", os.path.join(ROOT, "tools", "flash.py"))
flash = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(flash)

FLASH_SIZE = 0x2000000
OTA0 = 0x20000
OTA0_SIZE = 0xEA6000
OTADATA = 0xD000


def make_image(size=64 * 1024, mode=2, size_freq=0x5F, chip=9, idf="v5.4.2"):
    hdr = bytes([0xE9, 1, mode, size_freq]) + struct.pack("<I", 0x40378000)
    ext = bytes([0xEE, 0, 0, 0]) + struct.pack("<HBHH", chip, 0, 0, 0xFFFF) + b"\0" * 4 + b"\x01"
    assert len(hdr + ext) == 24
    seg = struct.pack("<II", 0x3C000020, 256)
    desc = struct.pack("<II", flash.APP_DESC_MAGIC, 0) + b"\0" * 8
    desc += b"1.0".ljust(32, b"\0") + b"micropython".ljust(32, b"\0")
    desc += b"\0" * 32 + idf.encode().ljust(32, b"\0")
    desc = desc.ljust(256, b"\0")
    body = hdr + ext + seg + desc
    pattern = bytes(range(256)) * ((size - len(body)) // 256 + 1)
    return body + pattern[: size - len(body)]


def make_fake_flash(path, selected_seq=2):
    """Vendor layout: table at 0x8000, otadata selecting ota_1, a 'vendor' ota_0."""
    with open(path, "wb") as f:
        f.truncate(FLASH_SIZE)
        f.seek(0)
        f.write(b"\xff" * 0x10000)
        f.seek(0x8000)
        f.write(flash.build_parttable(flash.parse_csv(CSV)))
        f.seek(OTADATA)
        od = bytearray(b"\xff" * 0x2000)
        if selected_seq is not None:
            od[0:32] = flash.ota_entry(selected_seq - 1)
            od[0x1000:0x1020] = flash.ota_entry(selected_seq)
        f.write(od)
        f.seek(OTA0)
        f.write(b"VENDOR-OTA0" * 4096)
    return path


def region(path, off, size):
    with open(path, "rb") as f:
        f.seek(off)
        return f.read(size)


def run(*argv):
    lines = []
    rc = flash.main(list(argv), echo=lines.append)
    return rc, "\n".join(lines)


def test_board_csv_is_the_vendor_table():
    ents = flash.parse_csv(CSV)
    assert ents["ota_0"] == {"type": 0, "sub": 0x10, "off": OTA0, "size": OTA0_SIZE}
    assert ents["ota_1"]["off"] == 0xED0000
    assert ents["otadata"] == {"type": 1, "sub": 0, "off": OTADATA, "size": 0x2000}
    assert "vfs" not in ents


def test_parttable_roundtrip():
    ents = flash.parse_csv(CSV)
    data = b"\xff" * 0x8000 + flash.build_parttable(ents) + b"\xff" * 0x7400
    base, got = flash.parse_parttable(data)
    assert base == 0x8000
    assert got == ents


def test_otadata_selection():
    od = bytearray(b"\xff" * 0x2000)
    assert flash.otadata_selected(bytes(od), 2) is None
    od[0:32] = flash.ota_entry(1)
    assert flash.otadata_selected(bytes(od), 2) == 0
    od[0x1000:0x1020] = flash.ota_entry(2)
    assert flash.otadata_selected(bytes(od), 2) == 1
    od[0x1000 + 28] ^= 0xFF  # broken CRC: entry ignored
    assert flash.otadata_selected(bytes(od), 2) == 0


def test_image_check_accepts_c706_header():
    info, problems = flash.check_image(make_image(), OTA0_SIZE)
    assert problems == []
    assert info["flash_mode"] == "DIO" and info["flash_size"] == "32MB" and info["flash_freq"] == "80m"
    assert info["idf_ver"] == "v5.4.2"


@pytest.mark.parametrize("kw,word", [
    (dict(mode=0), "flash_mode"),
    (dict(size_freq=0x4F), "flash_size"),
    (dict(size_freq=0x50), "flash_freq"),
    (dict(chip=5), "chip_id"),
])
def test_image_check_rejects_wrong_header(kw, word):
    _info, problems = flash.check_image(make_image(**kw), OTA0_SIZE)
    assert any(p.startswith(word) for p in problems)


def test_image_check_rejects_oversize():
    _info, problems = flash.check_image(make_image(size=8192), 4096)
    assert any("ota_0 holds" in p for p in problems)


def test_flash_then_restore_brings_back_both_regions(tmp_path):
    ff = make_fake_flash(str(tmp_path / "flash.bin"))
    img_path = tmp_path / "app.bin"
    img = make_image(200 * 1024 + 123)
    img_path.write_bytes(img)
    orig_ota0 = region(ff, OTA0, OTA0_SIZE)
    orig_od = region(ff, OTADATA, 0x2000)
    bdir = tmp_path / "backups"

    rc, out = run("flash", "--slot", "ota_0", "--fake-flash", ff, "--image", str(img_path), "--backup-dir", str(bdir))
    assert rc == 0, out
    assert region(ff, OTA0, len(img)) == img
    assert flash.otadata_selected(region(ff, OTADATA, 0x2000), 2) == 0
    assert "runs from ota_1" in out

    recs = sorted(p for p in os.listdir(bdir) if p.endswith(".json"))
    assert len(recs) == 1
    rec_path = bdir / recs[0]
    rec = json.loads(rec_path.read_text())
    assert rec["otadata_selected"] == "ota_1"
    assert rec["regions"]["ota_0"]["sha256"] == hashlib.sha256(orig_ota0).hexdigest()
    assert rec["regions"]["otadata"]["sha256"] == hashlib.sha256(orig_od).hexdigest()
    assert rec["flashed"]["sha256"] == hashlib.sha256(img).hexdigest()

    rc, out = run("restore", "--fake-flash", ff, "--from", str(rec_path))
    assert rc == 0, out
    assert region(ff, OTA0, OTA0_SIZE) == orig_ota0
    assert region(ff, OTADATA, 0x2000) == orig_od
    assert flash.otadata_selected(region(ff, OTADATA, 0x2000), 2) == 1


def test_flash_leaves_everything_else_alone(tmp_path):
    ff = make_fake_flash(str(tmp_path / "flash.bin"))
    with open(ff, "r+b") as f:  # mark nvs, phy_init, coredump and ota_1
        for off in (0x9000, 0xF000, 0x10000, 0xED0000):
            f.seek(off)
            f.write(b"KEEP" * 16)
    before = {off: region(ff, off, 64) for off in (0x0, 0x8000, 0x9000, 0xF000, 0x10000, 0xED0000)}
    img_path = tmp_path / "app.bin"
    img_path.write_bytes(make_image())
    rc, out = run("flash", "--slot", "ota_0", "--fake-flash", ff, "--image", str(img_path), "--no-backup")
    assert rc == 0, out
    for off, data in before.items():
        assert region(ff, off, 64) == data, hex(off)


def test_flash_refuses_bad_image_and_writes_nothing(tmp_path):
    ff = make_fake_flash(str(tmp_path / "flash.bin"))
    img_path = tmp_path / "qio.bin"
    img_path.write_bytes(make_image(mode=0))
    before = region(ff, 0, 0x30000)
    rc, out = run("flash", "--slot", "ota_0", "--fake-flash", ff, "--image", str(img_path), "--backup-dir", str(tmp_path / "b"))
    assert rc == 2 and "flash_mode" in out
    assert region(ff, 0, 0x30000) == before


def test_dry_run_writes_nothing(tmp_path):
    ff = make_fake_flash(str(tmp_path / "flash.bin"))
    img_path = tmp_path / "app.bin"
    img_path.write_bytes(make_image())
    before = region(ff, 0, 0x30000)
    rc, out = run("flash", "--slot", "ota_0", "--fake-flash", ff, "--image", str(img_path), "--dry-run")
    assert rc == 0 and "will write" in out
    assert region(ff, 0, 0x30000) == before


def test_restore_refuses_tampered_backup(tmp_path):
    ff = make_fake_flash(str(tmp_path / "flash.bin"))
    img_path = tmp_path / "app.bin"
    img_path.write_bytes(make_image())
    bdir = tmp_path / "b"
    assert run("flash", "--slot", "ota_0", "--fake-flash", ff, "--image", str(img_path), "--backup-dir", str(bdir))[0] == 0
    rec_path = bdir / [p for p in os.listdir(bdir) if p.endswith(".json")][0]
    rec = json.loads(rec_path.read_text())
    ota0_file = bdir / rec["regions"]["ota_0"]["file"]
    data = bytearray(ota0_file.read_bytes())
    data[100] ^= 1
    ota0_file.write_bytes(bytes(data))
    after_flash = region(ff, OTA0, 0x40000)
    rc, out = run("restore", "--fake-flash", ff, "--from", str(rec_path))
    assert rc == 2 and "SHA-256" in out
    assert region(ff, OTA0, 0x40000) == after_flash


def test_restore_without_otadata_backup_erases_and_warns(tmp_path):
    ff = make_fake_flash(str(tmp_path / "flash.bin"))
    img_path = tmp_path / "app.bin"
    img_path.write_bytes(make_image())
    bdir = tmp_path / "b"
    assert run("flash", "--slot", "ota_0", "--fake-flash", ff, "--image", str(img_path), "--backup-dir", str(bdir))[0] == 0
    rec_path = bdir / [p for p in os.listdir(bdir) if p.endswith(".json")][0]
    rec = json.loads(rec_path.read_text())
    del rec["regions"]["otadata"]
    rec_path.write_text(json.dumps(rec))
    rc, out = run("restore", "--fake-flash", ff, "--from", str(rec_path))
    assert rc == 0 and "WARNING" in out
    assert region(ff, OTADATA, 0x2000) == b"\xff" * 0x2000


def test_needs_port_or_fake(tmp_path):
    rc, out = run("info")
    assert rc == 2 and "-p PORT" in out


def test_built_firmware_passes_check():
    img = os.path.join(ROOT, "firmware", "out", "c706-micropython.bin")
    if not os.path.exists(img):
        pytest.skip("no firmware/out/c706-micropython.bin (tools/build.sh)")
    rc, out = run("check", "--image", img, "--partitions", CSV)
    assert rc == 0, out


# ---- ota_1: the vendor app stays in ota_0 (decision 261228-181031-05) ------------

OTA1 = 0xED0000


def owner_flash(path):
    """The owner's C706 (companion spec section 1): otadata selects ota_0, ota_1 erased."""
    make_fake_flash(path, selected_seq=None)
    with open(path, "r+b") as f:
        f.seek(OTADATA)
        f.write(flash.ota_entry(1))          # one entry, seq 1 -> ota_0
        f.seek(OTA1)
        f.write(b"\xff" * OTA0_SIZE)
    return path


def test_otadata_select_keeps_the_current_entry():
    od = bytearray(b"\xff" * 0x2000)
    od[0:32] = flash.ota_entry(1)
    new, seq = flash.otadata_select(bytes(od), 1, 2)
    assert seq == 2 and new[0:32] == bytes(od[0:32])            # vendor entry kept
    assert flash.otadata_selected(new, 2) == 1
    back, seq2 = flash.otadata_select(new, 0, 2)                 # and back again
    assert seq2 == 3 and flash.otadata_selected(back, 2) == 0
    assert back[0x1000:0x1020] == new[0x1000:0x1020]             # the newer entry kept
    blank, s3 = flash.otadata_select(b"\xff" * 0x2000, 1, 2)
    assert s3 == 2 and flash.otadata_selected(blank, 2) == 1
    with pytest.raises(flash.FlashError):
        flash.otadata_select(bytes(od), 2, 2)


def test_flash_ota1_keeps_vendor_and_restore_selects_it_again(tmp_path):
    ff = owner_flash(str(tmp_path / "flash.bin"))
    img = make_image(300 * 1024 + 7)
    img_path = tmp_path / "app.bin"
    img_path.write_bytes(img)
    vendor = region(ff, OTA0, OTA0_SIZE)
    od0 = region(ff, OTADATA, 0x2000)
    bdir = tmp_path / "b"
    rc, out = run("flash", "--fake-flash", ff, "--image", str(img_path), "--backup-dir", str(bdir))
    assert rc == 0, out
    assert "ota_0 (running now) is not touched" in out
    assert region(ff, OTA1, len(img)) == img
    assert region(ff, OTA0, OTA0_SIZE) == vendor                  # vendor app untouched
    assert flash.otadata_selected(region(ff, OTADATA, 0x2000), 2) == 1
    rec_path = bdir / [p for p in os.listdir(bdir) if p.endswith(".json")][0]
    rec = json.loads(rec_path.read_text())
    assert set(rec["regions"]) == {"ota_1", "otadata"} and rec["flashed"]["slot"] == "ota_1"
    assert rec["otadata_selected"] is None or rec["otadata_selected"] == "ota_0"
    rc, out = run("restore", "--fake-flash", ff, "--from", str(rec_path))
    assert rc == 0, out
    assert region(ff, OTADATA, 0x2000) == od0
    assert flash.otadata_selected(region(ff, OTADATA, 0x2000), 2) == 0
    assert region(ff, OTA0, OTA0_SIZE) == vendor
    assert region(ff, OTA1, 0x1000) == b"\xff" * 0x1000


def test_flash_ota1_refuses_the_running_slot(tmp_path):
    ff = make_fake_flash(str(tmp_path / "flash.bin"))        # otadata selects ota_1
    img_path = tmp_path / "app.bin"
    img_path.write_bytes(make_image())
    before = region(ff, 0, 0x30000)
    rc, out = run("flash", "--slot", "ota_1", "--fake-flash", ff, "--image", str(img_path),
                  "--no-backup")
    assert rc == 2 and "vendor application runs from it" in out
    assert region(ff, 0, 0x30000) == before
    assert region(ff, OTA1, 64) != make_image()[:64]


def test_flash_other_slot_picks_the_one_not_running(tmp_path):
    ff = make_fake_flash(str(tmp_path / "flash.bin"))        # vendor runs from ota_1
    img = make_image()
    img_path = tmp_path / "app.bin"
    img_path.write_bytes(img)
    vendor1 = region(ff, OTA1, 0x10000)
    rc, out = run("flash", "--fake-flash", ff, "--image", str(img_path), "--no-backup")
    assert rc == 0 and "installing into ota_0" in out, out
    assert region(ff, OTA0, len(img)) == img and region(ff, OTA1, 0x10000) == vendor1
    assert flash.otadata_selected(region(ff, OTADATA, 0x2000), 2) == 0


def test_flash_ota1_dry_run_and_check(tmp_path):
    ff = owner_flash(str(tmp_path / "flash.bin"))
    img_path = tmp_path / "app.bin"
    img_path.write_bytes(make_image())
    before = region(ff, 0, 0x30000)
    rc, out = run("flash", "--fake-flash", ff, "--image", str(img_path), "--dry-run")
    assert rc == 0 and "select it in otadata" in out
    assert region(ff, 0, 0x30000) == before
    rc, out = run("check", "--image", str(img_path), "--partitions", CSV)
    assert rc == 0 and "ota_1" in out


def test_a_write_that_wraps_at_16_mb_stops_before_otadata_and_reset(tmp_path, monkeypatch):
    # review 261228-first-flash-review-2 F3: if the loader's write above 16 MB
    # landed in low flash, nothing more is written and the device is not reset
    ff = owner_flash(str(tmp_path / "flash.bin"))
    img = make_image(2 * 1024 * 1024)                  # crosses 0x1000000 from ota_1
    img_path = tmp_path / "app.bin"
    img_path.write_bytes(img)
    od0 = region(ff, OTADATA, 0x2000)
    real_write = flash.FakeEsptool.write

    def wrapping_write(self, off, path):
        real_write(self, off, path)
        if off + os.path.getsize(path) > 0x1000000 and off != OTADATA:
            with open(path, "rb") as f:
                f.seek(0x1000000 - off)
                spill = f.read(0x100)
            self._io(0x0, data=spill)                  # the wrapped tail lands at 0
    monkeypatch.setattr(flash.FakeEsptool, "write", wrapping_write)
    resets = []
    monkeypatch.setattr(flash.FakeEsptool, "reset", lambda self: resets.append(1))
    rc, out = run("flash", "--fake-flash", ff, "--image", str(img_path), "--no-backup")
    assert rc == 2 and "changed while writing" in out and "NOT reset" in out
    assert "above 16 MB" in out
    assert region(ff, OTADATA, 0x2000) == od0 and resets == []
