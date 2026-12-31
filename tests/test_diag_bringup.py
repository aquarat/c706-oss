# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/bringup.py: backup gate, restore, raw REPL file transfer, summary
against docs/hardware/c706.md, crash log decoding. No device is touched:
flash commands run on a fake flash file, the REPL on an exec()-based stand-in."""

import json
import os
import struct
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
for p in (ROOT, TOOLS, os.path.join(ROOT, "src")):
    if p not in sys.path:
        sys.path.insert(0, p)

import bringup  # noqa: E402
import bringup_repl  # noqa: E402
import bringup_summary  # noqa: E402
import flash  # noqa: E402

CSV = os.path.join(ROOT, "firmware", "boards", "MAGENE_C706", "partitions-c706.csv")
SIZE = 0x2000000
OTA0 = 0x20000
OTADATA = 0xD000


def make_image(size=64 * 1024):
    hdr = bytes([0xE9, 1, 2, 0x5F]) + struct.pack("<I", 0x40378000)
    ext = bytes([0xEE, 0, 0, 0]) + struct.pack("<HBHH", 9, 0, 0, 0xFFFF) + b"\0" * 4 + b"\x01"
    seg = struct.pack("<II", 0x3C000020, 256)
    desc = struct.pack("<II", flash.APP_DESC_MAGIC, 0) + b"\0" * 8
    desc += b"1.0".ljust(32, b"\0") + b"micropython".ljust(32, b"\0")
    desc += b"\0" * 32 + b"v5.4.2".ljust(32, b"\0")
    body = hdr + ext + seg + desc.ljust(256, b"\0")
    return body + b"\x5a" * (size - len(body))


def make_flash(path):
    with open(path, "wb") as f:
        f.truncate(SIZE)
        f.seek(0)
        f.write(b"BOOTLOADER" * 100)
        f.seek(0x8000)
        f.write(flash.build_parttable(flash.parse_csv(CSV)))
        f.seek(OTADATA)
        od = bytearray(b"\xff" * 0x2000)
        od[0:32] = flash.ota_entry(1)
        od[0x1000:0x1020] = flash.ota_entry(2)          # vendor runs from ota_1
        f.write(od)
        f.seek(OTA0)
        f.write(make_image(4096)[:300] + b"VENDOR-OTA0" * 1000)
        f.seek(0xED0000)
        f.write(b"VENDOR-OTA1" * 1000)
    return path


def region(path, off, n):
    with open(path, "rb") as f:
        f.seek(off)
        return f.read(n)


def run(*argv):
    lines = []
    rc = bringup.main(list(argv), echo=lines.append)
    return rc, "\n".join(lines)


@pytest.fixture
def dev(tmp_path):
    fl = make_flash(str(tmp_path / "flash.bin"))
    img = tmp_path / "fw.bin"
    img.write_bytes(make_image())
    return {"flash": fl, "image": str(img), "backups": str(tmp_path / "backups"), "tmp": tmp_path}


def test_flash_refuses_without_backup(dev):
    before = region(dev["flash"], OTA0, 64)
    rc, out = run("flash", "--fake-flash", dev["flash"], "--image", dev["image"],
                  "--backup-root", dev["backups"])
    assert rc == 2 and "run `tools/bringup.py backup` first" in out and "nothing was written" in out
    assert region(dev["flash"], OTA0, 64) == before


def test_backup_verify_flash_restore(dev):
    rc, out = run("backup", "--fake-flash", dev["flash"], "--backup-root", dev["backups"])
    assert rc == 0, out
    d = bringup.find_backup(dev["backups"])
    assert d is not None and bringup.verify_backup(d) == []
    man = json.load(open(os.path.join(d, "manifest.json")))
    assert man["otadata_selected"] == "ota_1" and man["reads"][0] == man["reads"][1] == man["sha256"]
    assert set(man["regions"]) >= {"bootloader", "partition-table", "nvs", "otadata", "phy_init",
                                   "coredump", "ota_0", "ota_1"}
    assert man["regions"]["ota_1"]["offset"] == 0xED0000
    assert not any(n.startswith("read-") for n in os.listdir(d))       # one copy kept
    vendor_ota0 = region(dev["flash"], OTA0, 0xEA6000)
    rc, out = run("flash", "--fake-flash", dev["flash"], "--image", dev["image"],
                  "--backup-root", dev["backups"])
    assert rc == 0, out
    assert region(dev["flash"], OTA0, 64) == make_image()[:64]
    assert flash.otadata_selected(region(dev["flash"], OTADATA, 0x2000), 2) == 0    # ota_1 kept
    assert region(dev["flash"], 0xED0000, 11) == b"VENDOR-OTA1"
    rc, out = run("restore", "--fake-flash", dev["flash"], "--backup-root", dev["backups"])
    assert rc == 0, out
    assert "verified ota_0" in out and "verified otadata" in out
    assert region(dev["flash"], OTA0, 0xEA6000) == vendor_ota0
    od = region(dev["flash"], OTADATA, 0x2000)
    assert flash.otadata_selected(od, 2) == 1


def test_corrupt_backup_blocks_flash(dev):
    run("backup", "--fake-flash", dev["flash"], "--backup-root", dev["backups"])
    d = bringup.find_backup(dev["backups"])
    with open(os.path.join(d, "ota_0.bin"), "r+b") as f:
        f.write(b"X")
    assert bringup.find_backup(dev["backups"]) is None
    rc, out = run("flash", "--fake-flash", dev["flash"], "--image", dev["image"],
                  "--backup-root", dev["backups"], "--backup", d)
    assert rc == 2 and "does not verify" in out


def test_backup_of_another_device_is_refused(dev, tmp_path):
    run("backup", "--fake-flash", dev["flash"], "--backup-root", dev["backups"])
    other = make_flash(str(tmp_path / "other.bin"))
    with open(other, "r+b") as f:
        f.write(b"OTHERBOOT")
    rc, out = run("flash", "--fake-flash", other, "--image", dev["image"],
                  "--backup-root", dev["backups"])
    assert rc == 2 and "differ from backup" in out


class FlakyTool(flash.FakeEsptool):
    """The first full read returns a flipped byte, like a marginal USB link."""

    def __init__(self, path, bad_reads=(0,)):
        flash.FakeEsptool.__init__(self, path, echo=lambda m: None)
        self.n = 0
        self.bad = bad_reads

    def read(self, off, size, out):
        flash.FakeEsptool.read(self, off, size, out)
        if size == SIZE:
            if self.n in self.bad:
                with open(out, "r+b") as f:
                    f.seek(0x123456 + self.n)
                    f.write(b"\xa5")
            self.n += 1


def test_flaky_read_gets_a_third_read(dev):
    d = bringup.take_backup(FlakyTool(dev["flash"]), dev["backups"], echo=lambda m: None)
    man = json.load(open(os.path.join(d, "manifest.json")))
    assert len(man["reads"]) == 3 and man["reads"].count(man["sha256"]) == 2
    assert bringup.verify_backup(d) == []


def test_no_two_reads_agree(dev):
    with pytest.raises(bringup.BringupError, match="no two flash reads agree"):
        bringup.take_backup(FlakyTool(dev["flash"], (0, 1, 2)), dev["backups"], echo=lambda m: None)


def test_restore_full_and_everything(dev):
    run("backup", "--fake-flash", dev["flash"], "--backup-root", dev["backups"])
    original = region(dev["flash"], 0, SIZE)
    run("flash", "--fake-flash", dev["flash"], "--image", dev["image"], "--backup-root", dev["backups"])
    with open(dev["flash"], "r+b") as f:          # the crash log wrote to coredump
        f.seek(0x10000)
        f.write(b"C7CS 1 2 abcd\n{}")
    rc, out = run("restore", "--full", "--fake-flash", dev["flash"], "--backup-root", dev["backups"])
    assert rc == 0, out
    assert region(dev["flash"], 0, SIZE) == original
    rc, out = run("restore", "--everything", "--fake-flash", dev["flash"], "--backup-root", dev["backups"])
    assert rc == 2 and "--yes-everything" in out


# ---- raw REPL ---------------------------------------------------------------------------


def test_raw_repl_list_get_and_checksum(tmp_path):
    root = tmp_path / "sd"
    (root / "c706" / "diag" / "cap").mkdir(parents=True)
    (root / "c706" / "logs").mkdir()
    blob = os.urandom(5000)
    (root / "c706" / "diag" / "cap" / "nrf-x.txt").write_bytes(blob)
    (root / "c706" / "diag" / "last-selftest.json").write_text('{"facts": {}}')
    devc = bringup_repl.ExecDevice()
    r = bringup_repl.RawRepl(devc)
    r.enter()
    files = sorted(r.listdir(str(root) + "/c706"))
    assert sorted(os.path.basename(p) for p, _ in files) == ["last-selftest.json", "nrf-x.txt"]
    assert dict((os.path.basename(p), n) for p, n in files)["nrf-x.txt"] == 5000
    got = bringup.pull(r, str(tmp_path / "out"), str(root), delete=True, echo=lambda m: None)
    assert len(got) == 2
    assert (tmp_path / "out" / "c706" / "diag" / "cap" / "nrf-x.txt").read_bytes() == blob
    assert not (root / "c706" / "diag" / "cap" / "nrf-x.txt").exists()      # --delete: captures only
    assert (root / "c706" / "diag" / "last-selftest.json").exists()
    with pytest.raises(bringup_repl.ReplError, match="ZeroDivisionError"):
        r.exec("1/0\n")


def test_selftest_over_the_repl_with_a_stub_device(tmp_path, monkeypatch):
    import c706.diag as D
    seen = {}

    def fake_run(**opts):
        seen.update(opts)
        print("C706DIAG-STEP nrf pass 10 ms")
        print("C706DIAG-REPORT " + json.dumps({"stamp": "x", "fw": "0.1.0", "board": "c706",
                                               "facts": {"nrf_alive": True, "nrf_frames": 9,
                                                         "nrf_bad_crc": 0, "flash_size": 1 << 25},
                                               "steps": [{"name": "nrf", "status": "pass"}]}))

    monkeypatch.setattr(D, "run", fake_run)
    devc = bringup_repl.ExecDevice()
    lines = []
    rc = bringup.main(["selftest", "--out", str(tmp_path), "--remote-root", str(tmp_path / "none"),
                       "--steps", "nrf,gnss"], echo=lines.append, transport=devc)
    assert rc == 0, lines
    assert seen["steps"] == ("nrf", "gnss") and seen["usb_host"] is True and seen["interactive"]
    text = "\n".join(lines)
    assert "C706DIAG-STEP nrf pass" in text
    assert "confirmed    soc-flash" in text and "confirmed    nrf-link" in text


# ---- summary -----------------------------------------------------------------------------


def test_summary_verdicts():
    facts = {"flash_size": 16 << 20, "psram_bytes_est": 8 << 20, "nrf_alive": True,
             "nrf_frames": 100, "nrf_bad_crc": 0, "gnss_baud": 9600, "gnss_first_nmea_ms": 900,
             "keys_clicked": ["A", "B", "C"], "touch_checksum_counts": {"sum": 3, "sum+2": 9, "other": 0},
             "nrf_fw": "0.43.1", "es8311_on_i2c0": False, "status_f0_usb": 3}
    rows = dict((r["id"], r) for r in bringup_summary.summarize({"facts": facts}))
    assert rows["soc-flash"]["verdict"] == "contradicted"
    assert rows["soc-psram"]["verdict"] == "confirmed"
    assert rows["gnss"]["verdict"] == "contradicted"
    assert rows["keys"]["verdict"] == "contradicted"
    assert rows["touch-checksum"]["verdict"] == "contradicted"
    assert rows["q-nrf-fw"]["verdict"] == "found" and "0.43.1" in rows["q-nrf-fw"]["detail"]
    assert rows["audio"]["verdict"] == "found"
    assert rows["q-charging"]["verdict"] == "found"
    assert rows["emmc"]["verdict"] == "not tested"
    text = bringup_summary.format_summary({"facts": facts, "steps": []})
    assert text.index("contradicted") < text.index("confirmed")


def test_selftest_sim_end_to_end(tmp_path):
    lines = []
    rc = bringup.main(["selftest", "--sim", "--out", str(tmp_path), "--gnss-fix-s", "40"],
                      echo=lines.append)
    assert rc == 0
    text = "\n".join(lines)
    assert "Against docs/hardware/c706.md:" in text
    for ident in ("nrf-link", "battery", "rtc", "imu", "gnss", "keys", "display", "touch", "ant"):
        assert any(ln.strip().startswith("confirmed") and " %s " % ident in ln
                   for ln in text.splitlines()), ident
    assert "Simulator run:" in text
    out = [p for p in os.listdir(str(tmp_path))]
    rep = json.load(open(os.path.join(str(tmp_path), out[0], "report.json")))
    assert rep["counts"].get("fail", 0) == 0


# ---- crash log --------------------------------------------------------------------------


def test_decode_crashlog_file_and_flash(tmp_path):
    from c706 import compat
    from c706.diag import crashlog as CL
    sys.path.insert(0, os.path.join(ROOT, "tests"))
    from test_diag_crashlog import FakePartition
    clk = compat.ManualClock(1767225600, 0)
    cl = CL.open_log(str(tmp_path), clk)
    cl.boot("panic", 4)
    data = open(os.path.join(str(tmp_path), CL.FILE), "rb").read()
    summary, recs = bringup.decode_crashlog(data, "file")
    assert summary["boots"] == {"panic": 1} and recs[0]["msg"] == "reset: panic"
    part = FakePartition()
    cl = CL.open_log(None, clk, part=part)
    cl.boot("brownout", 9)
    summary, recs = bringup.decode_crashlog(bytes(part.mem), "flash")
    assert recs[0]["data"]["cause"] == "brownout"
    CL.close()


def test_decode_nrf_names():
    from c706.devices.nrf import build_frame
    f1 = build_frame(4, 0x00, bytes((0x52, 0xFF, 0xFF, 0xFF, 0xF7, 0x10, 0x64, 0xFF)))
    f2 = build_frame(2, 0x10, bytes((0xE2, 2, 0, 0, 0, 1, 0, 0)))
    text = "# header\n10 < %s\n12 < %s\n20 > %s\n" % (
        " ".join("%02X" % b for b in f1[:5]), " ".join("%02X" % b for b in f1[5:]),
        " ".join("%02X" % b for b in f2))
    frames = bringup.decode_nrf_text(text)
    assert [f["name"] for f in frames] == ["battery 4343 mV 100 %", "control E2 02 00 val 1"]


def test_otadata_only_restore_boots_the_vendor_slot_again(dev, tmp_path):
    # review 261228-first-flash-review-2 F1: going back is one otadata write
    with open(dev["flash"], "r+b") as f:          # the owner's unit: vendor in ota_0
        f.seek(OTADATA)
        od = bytearray(b"\xff" * 0x2000)
        od[0:32] = flash.ota_entry(1)
        f.write(od)
    assert run("backup", "--fake-flash", dev["flash"], "--backup-root", dev["backups"])[0] == 0
    vendor = region(dev["flash"], OTA0, 0x10000)
    rc, out = run("flash", "--fake-flash", dev["flash"], "--image", dev["image"],
                  "--backup-root", dev["backups"])
    assert rc == 0, out
    assert flash.otadata_selected(region(dev["flash"], OTADATA, 0x2000), 2) == 1
    rc, out = run("restore", "--otadata-only", "--fake-flash", dev["flash"],
                  "--backup-root", dev["backups"])
    assert rc == 0, out
    assert "restoring otadata from" in out and "verified otadata" in out
    assert flash.otadata_selected(region(dev["flash"], OTADATA, 0x2000), 2) == 0
    assert region(dev["flash"], OTA0, 0x10000) == vendor
