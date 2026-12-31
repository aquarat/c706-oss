#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Adapted from c606-oss tools/flash_poc.py (GPL-3.0-or-later, c606-oss authors):
# partition-table scan, ota_0 / otadata backup, write to ota_0, erase otadata,
# reset. Changes: restore also writes the otadata backup back (c606-oss only
# erased otadata, which boots an older vendor ota_0 if the vendor had been
# running from ota_1), the slot otadata selected is recorded before erasing,
# the image header is checked (ESP32-S3, DIO, 80 MHz, 32 MB) and backups carry
# a JSON record with SHA-256s that restore verifies.
"""Install the C706 MicroPython app into a vendor OTA slot, and restore.

Never touches the bootloader, partition table, NVS, phy_init, coredump or the
slot it does not write.

  tools/flash.py check   --image firmware/out/c706-micropython.bin [--slot ota_1]
  tools/flash.py flash   -p /dev/ttyACM0 [--image IMG] [--slot ota_1] [--backup-dir DIR]
  tools/flash.py restore -p /dev/ttyACM0 --from DIR/backup-<stamp>.json
  tools/flash.py info    -p /dev/ttyACM0          (partition table + otadata slot)

flash: reads the partition table from the device (the table on the device is
authoritative), checks the image, backs up the target slot and otadata (plus a
JSON record), writes the image to the target slot, selects it and resets.

  --slot other (default; decision 261228-181031-05): the vendor application
  stays in the slot it runs from (ota_0 on the owner's C706, N73 1.967) and
  the image goes into the other slot (ota_1 there); --slot ota_1 names it. otadata gets one new entry, in the
  sector that does not hold the current one, with the next sequence number
  that selects ota_1 (state "undefined": no rollback logic of the vendor
  bootloader is relied on). Refused when otadata already selects the target
  slot (it holds the running vendor application) unless --overwrite-running.
  Going back is one otadata write (restore); the vendor app is never touched.
  (Until 2026-12-28 the tool wrote ota_0 and erased otadata, as c606-oss did.)

restore: writes every region of the backup record back (the target slot and
otadata), so the device boots the slot the vendor firmware had selected.

esptool: `python -m esptool` with this interpreter (pip install esptool into
.venv), or --esptool "CMD ..." for any other command (e.g. a container).
--fake-flash FILE runs everything against a file that stands in for the 32 MB
flash (tests, dry runs without a device).
"""

import argparse
import binascii
import hashlib
import json
import os
import shlex
import struct
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_IMAGE = os.path.join(ROOT, "firmware", "out", "c706-micropython.bin")
DEFAULT_CSV = os.path.join(ROOT, "firmware", "boards", "MAGENE_C706", "partitions-c706.csv")

# ESP image header (esp_image_format.h)
IMAGE_MAGIC = 0xE9
CHIP_ID_ESP32S3 = 9
FLASH_MODES = {0: "QIO", 1: "QOUT", 2: "DIO", 3: "DOUT"}
FLASH_SIZES = {0: "1MB", 1: "2MB", 2: "4MB", 3: "8MB", 4: "16MB", 5: "32MB", 6: "64MB", 7: "128MB"}
FLASH_FREQS = {0x0: "40m", 0x1: "26m", 0x2: "20m", 0xF: "80m"}
APP_DESC_MAGIC = 0xABCD5432

# What the C706 vendor bootloader and flash need (vendor header byte 3 = 0x5f).
EXPECT = {"chip_id": CHIP_ID_ESP32S3, "flash_mode": "DIO", "flash_size": "32MB", "flash_freq": "80m"}

PT_MAGIC = b"\xaa\x50"
PT_SCAN = [0x8000, 0x7000, 0x9000] + list(range(0, 0x10000, 0x1000))
TYPES = {"app": 0x00, "data": 0x01}
SUBTYPES = {
    0x00: {"factory": 0x00, "test": 0x20},
    0x01: {"ota": 0x00, "phy": 0x01, "nvs": 0x02, "coredump": 0x03, "nvs_keys": 0x04,
           "efuse": 0x05, "undefined": 0x06, "esphttpd": 0x80, "fat": 0x81,
           "spiffs": 0x82, "littlefs": 0x83},
}
OTA_ENTRY = struct.Struct("<I20sII")  # ota_seq, seq_label, ota_state, crc
SECTOR = 0x1000


class FlashError(Exception):
    pass


# --- partition tables ---------------------------------------------------------

def _num(s):
    s = s.strip()
    mult = 1
    if s[-1:] in ("K", "k"):
        mult, s = 1024, s[:-1]
    elif s[-1:] in ("M", "m"):
        mult, s = 1024 * 1024, s[:-1]
    return int(s, 0) * mult


def parse_csv(path):
    """Partition CSV -> {name: dict(type, sub, off, size)} (offsets must be given)."""
    ents = {}
    with open(path) as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            cols = [c.strip() for c in line.split(",")]
            name, typ, sub, off, size = cols[:5]
            t = TYPES[typ] if typ in TYPES else _num(typ)
            if sub.startswith("ota_") and t == 0:
                s = 0x10 + int(sub[4:])
            elif sub in SUBTYPES.get(t, {}):
                s = SUBTYPES[t][sub]
            else:
                s = _num(sub)
            ents[name] = dict(type=t, sub=s, off=_num(off), size=_num(size))
    return ents


def build_parttable(ents):
    """Binary partition table (no MD5 entry), padded to 0xC00 with 0xFF."""
    out = b""
    for name, e in ents.items():
        out += PT_MAGIC + struct.pack("<BBII", e["type"], e["sub"], e["off"], e["size"])
        out += name.encode()[:16].ljust(16, b"\0") + struct.pack("<I", 0)
    return out.ljust(0xC00, b"\xff")


def parse_parttable(data):
    """Find the table in the first 64 KB. Returns (base, {name: entry}) or (None, {})."""
    for base in PT_SCAN:
        if data[base:base + 2] != PT_MAGIC:
            continue
        ents = {}
        p = base
        while data[p:p + 2] == PT_MAGIC:
            typ, sub, off, size = struct.unpack("<BBII", data[p + 2:p + 12])
            name = data[p + 12:p + 28].split(b"\0")[0].decode(errors="replace")
            ents[name] = dict(type=typ, sub=sub, off=off, size=size)
            p += 32
        return base, ents
    return None, {}


def app_slot(ents, name="ota_0"):
    if name == "ota_0":
        e = ents.get("ota_0") or ents.get("factory") or ents.get("app0")
    else:
        e = ents.get(name)
    if not e or e["type"] != 0:
        raise FlashError("no %s app partition in the partition table" % name)
    return e


def slot_index(name):
    if not name.startswith("ota_") or not name[4:].isdigit():
        raise FlashError("--slot must be ota_N, not %s" % name)
    return int(name[4:])


def otadata_part(ents):
    for e in ents.values():
        if e["type"] == 1 and e["sub"] == 0:
            return e
    return None


def ota_app_count(ents):
    return sum(1 for e in ents.values() if e["type"] == 0 and 0x10 <= e["sub"] < 0x20)


# --- otadata --------------------------------------------------------------------

def ota_entry(seq, state=0xFFFFFFFF):
    """One otadata select entry as the IDF writes it."""
    crc = binascii.crc32(struct.pack("<I", seq), 0xFFFFFFFF) & 0xFFFFFFFF
    return OTA_ENTRY.pack(seq, b"\xff" * 20, state, crc)


def otadata_selected(data, n_ota):
    """Which ota_N the bootloader would pick from this otadata, or None (-> ota_0/factory)."""
    best = None
    for i in range(2):
        chunk = data[i * SECTOR:i * SECTOR + OTA_ENTRY.size]
        if len(chunk) < OTA_ENTRY.size:
            continue
        seq, _label, _state, crc = OTA_ENTRY.unpack(chunk)
        if seq == 0xFFFFFFFF:
            continue
        if crc != binascii.crc32(struct.pack("<I", seq), 0xFFFFFFFF) & 0xFFFFFFFF:
            continue
        if best is None or seq > best:
            best = seq
    if best is None or n_ota == 0:
        return None
    return (best - 1) % n_ota


def otadata_select(data, idx, n_ota):
    """otadata bytes (both sectors) that make the bootloader pick ota_<idx>:
    the sector holding the highest valid entry is kept, the other gets the
    next sequence number s with (s - 1) % n_ota == idx. Returns (bytes, seq)."""
    if n_ota <= idx:
        raise FlashError("the table has %d OTA slots, no ota_%d" % (n_ota, idx))
    data = bytearray(bytes(data[:2 * SECTOR]).ljust(2 * SECTOR, b"\xff"))
    best, best_i = 0, None
    for i in range(2):
        seq, _label, _state, crc = OTA_ENTRY.unpack(bytes(data[i * SECTOR:i * SECTOR + OTA_ENTRY.size]))
        if seq == 0xFFFFFFFF:
            continue
        if crc != binascii.crc32(struct.pack("<I", seq), 0xFFFFFFFF) & 0xFFFFFFFF:
            continue
        if best_i is None or seq > best:
            best, best_i = seq, i
    seq = best + 1
    while (seq - 1) % n_ota != idx:
        seq += 1
    w = 0 if best_i is None else 1 - best_i
    data[w * SECTOR:(w + 1) * SECTOR] = ota_entry(seq).ljust(SECTOR, b"\xff")
    return bytes(data), seq


# --- image check ----------------------------------------------------------------

def _cstr(b):
    return b.split(b"\0")[0].decode(errors="replace")


def image_info(data):
    if len(data) < 24 or data[0] != IMAGE_MAGIC:
        raise FlashError("not an ESP app image (magic %#x)" % (data[0] if data else 0))
    info = {
        "segments": data[1],
        "flash_mode": FLASH_MODES.get(data[2], "?%d" % data[2]),
        "flash_size": FLASH_SIZES.get(data[3] >> 4, "?%d" % (data[3] >> 4)),
        "flash_freq": FLASH_FREQS.get(data[3] & 0xF, "?%d" % (data[3] & 0xF)),
        "chip_id": struct.unpack_from("<H", data, 12)[0],
        "hash_appended": data[23] == 1,
        "size": len(data),
    }
    # esp_app_desc_t sits at the start of the first segment (24-byte header +
    # 8-byte segment header).
    if len(data) >= 32 + 256 and struct.unpack_from("<I", data, 32)[0] == APP_DESC_MAGIC:
        d = 32
        info["app_version"] = _cstr(data[d + 16:d + 48])
        info["project_name"] = _cstr(data[d + 48:d + 80])
        info["idf_ver"] = _cstr(data[d + 112:d + 144])
    return info


def check_image(data, slot_size, slot="ota_0"):
    """Return (info, problems)."""
    info = image_info(data)
    problems = []
    for k, v in EXPECT.items():
        if info[k] != v:
            problems.append("%s is %s, the C706 needs %s" % (k, info[k], v))
    if info["size"] > slot_size:
        problems.append("image is %d bytes, %s holds %d" % (info["size"], slot, slot_size))
    info["slot_size"] = slot_size
    info["slot_free"] = slot_size - info["size"]
    return info, problems


# --- esptool --------------------------------------------------------------------

class Esptool:
    """Runs esptool against a serial port."""

    def __init__(self, port, cmd=None, no_stub=False, echo=print):
        self.port = port
        self.base = shlex.split(cmd) if cmd else [sys.executable, "-m", "esptool"]
        self.no_stub = no_stub
        self.echo = echo

    def _run(self, *args, after="no_reset"):
        cmd = self.base + ["--chip", "esp32s3", "-p", self.port, "--after", after]
        if self.no_stub:
            cmd.append("--no-stub")
        cmd += list(args)
        self.echo("+ " + " ".join(shlex.quote(c) for c in cmd))
        subprocess.run(cmd, check=True)

    def read(self, off, size, out):
        self._run("read_flash", hex(off), hex(size), out)

    def write(self, off, path):
        self._run("write_flash", hex(off), path)

    def erase(self, off, size):
        self._run("erase_region", hex(off), hex(size))

    def reset(self):
        self._run("chip_id", after="hard_reset")


class FakeEsptool:
    """Same interface on a file that stands in for the flash (tests, rehearsal)."""

    def __init__(self, path, echo=print):
        self.path = path
        self.echo = echo
        self.log = []
        self.resets = 0

    def _io(self, off, size=None, data=None):
        with open(self.path, "r+b") as f:
            f.seek(off)
            if data is None:
                return f.read(size)
            f.write(data)
        return None

    def read(self, off, size, out):
        self.log.append(("read", off, size))
        self.echo("fake: read_flash %#x %#x -> %s" % (off, size, out))
        with open(out, "wb") as f:
            f.write(self._io(off, size))

    def write(self, off, path):
        with open(path, "rb") as f:
            data = f.read()
        self.log.append(("write", off, len(data)))
        self.echo("fake: write_flash %#x %s (%d bytes)" % (off, path, len(data)))
        # esptool erases whole 4 KB sectors before writing
        end = (off + len(data) + SECTOR - 1) // SECTOR * SECTOR
        self._io(off, data=data + b"\xff" * (end - off - len(data)))

    def erase(self, off, size):
        if off % SECTOR or size % SECTOR:
            raise FlashError("erase_region needs 4 KB alignment")
        self.log.append(("erase", off, size))
        self.echo("fake: erase_region %#x %#x" % (off, size))
        self._io(off, data=b"\xff" * size)

    def reset(self):
        self.resets += 1
        self.log.append(("reset",))
        self.echo("fake: hard reset")


def read_table(tool, tmpdir):
    pt = os.path.join(tmpdir, "pt.bin")
    tool.read(0, 0x10000, pt)
    with open(pt, "rb") as f:
        base, ents = parse_parttable(f.read())
    if base is None:
        raise FlashError("no partition table in the first 64 KB; refusing to guess")
    return base, ents


def read_region(tool, tmpdir, e, name):
    p = os.path.join(tmpdir, name + ".bin")
    tool.read(e["off"], e["size"], p)
    with open(p, "rb") as f:
        return f.read()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def print_table(base, ents, echo=print):
    echo("partition table @ %#x:" % base)
    for n, e in ents.items():
        echo("  %-16s type=%d sub=%#04x off=%#09x size=%#09x" % (n, e["type"], e["sub"], e["off"], e["size"]))


# --- commands -------------------------------------------------------------------

def cmd_check(a, echo=print):
    with open(a.image, "rb") as f:
        data = f.read()
    slot = app_slot(parse_csv(a.partitions), a.slot)
    info, problems = check_image(data, slot["size"], a.slot)
    echo("%s: %d bytes, %s %d bytes (%.1f %% used, %d free)" % (
        a.image, info["size"], a.slot, slot["size"], 100.0 * info["size"] / slot["size"],
        info["slot_free"]))
    echo("  chip_id=%d flash=%s %s %s idf=%s" % (
        info["chip_id"], info["flash_mode"], info["flash_freq"], info["flash_size"], info.get("idf_ver", "?")))
    if a.info_out:
        meta = dict(kv.split("=", 1) for kv in (a.meta or []))
        rec = dict(info)
        rec["sha256"] = sha256(data)
        rec["file"] = os.path.basename(a.image)
        rec["partition"] = a.slot
        rec["partition_offset"] = slot["off"]
        rec.update(meta)
        with open(a.info_out, "w") as f:
            json.dump(rec, f, indent=2, sort_keys=True)
            f.write("\n")
    if problems:
        for p in problems:
            echo("ERROR: " + p)
        return 1
    return 0


def cmd_info(a, tool, echo=print):
    with tempfile.TemporaryDirectory() as td:
        base, ents = read_table(tool, td)
        print_table(base, ents, echo)
        od = otadata_part(ents)
        if od:
            sel = otadata_selected(read_region(tool, td, od, "otadata"), ota_app_count(ents))
            echo("otadata selects: %s" % ("ota_%d" % sel if sel is not None else "nothing (bootloader boots ota_0)"))
    return 0


def cmd_flash(a, tool, echo=print):
    with open(a.image, "rb") as f:
        img = f.read()
    with tempfile.TemporaryDirectory() as td:
        base, ents = read_table(tool, td)
        print_table(base, ents, echo)
        od = otadata_part(ents)
        n_ota = ota_app_count(ents)
        od_now = read_region(tool, td, od, "otadata-now") if od else None
        running = otadata_selected(od_now, n_ota) if od else None
        running = 0 if running is None else running
        if a.slot == "other":
            if n_ota < 2 or od is None:
                raise FlashError("no second OTA slot and otadata: use --slot ota_0")
            a.slot = "ota_%d" % ((running + 1) % n_ota)
            echo("vendor application runs from ota_%d: installing into %s" % (running, a.slot))
        slot = app_slot(ents, a.slot)
        idx = slot_index(a.slot)
        info, problems = check_image(img, slot["size"], a.slot)
        if problems and not a.force:
            for p in problems:
                echo("ERROR: " + p)
            raise FlashError("image check failed (--force to write anyway)")
        new_od = None
        if od is not None:
            if running == idx and not a.overwrite_running:
                raise FlashError("otadata selects %s: the vendor application runs from it. "
                                 "Use the other slot, or --overwrite-running" % a.slot)
            new_od, seq = otadata_select(od_now, idx, n_ota)
            echo("will write %s (%d bytes) to %s @ %#x and select it in otadata (sequence %d); %s" % (
                a.image, len(img), a.slot, slot["off"], seq,
                "it overwrites the application running now (--overwrite-running)" if running == idx
                else "ota_%d (running now) is not touched" % running))
        elif idx != 0:
            raise FlashError("no otadata partition: the bootloader cannot select %s" % a.slot)
        else:
            echo("will write %s (%d bytes) to %#x (no otadata partition)" % (
                a.image, len(img), slot["off"]))
        end = slot["off"] + len(img)
        if end > 0x1000000:
            echo("NOTE: the image ends at %#x, above 16 MB: the stock bootloader must map 4-byte "
                 "addresses (unverified on this unit; review 261228-first-flash-review-2 F3)" % end)
        if a.dry_run:
            return 0
        # what must not change: bootloader, table, otadata, nvs ... (first 128 KB) and the
        # head of every other app slot (a write that wrapped at 16 MB would hit them)
        guard = [(0, 0x20000)] + [(e["off"], 0x10000) for n, e in ents.items()
                                   if e["type"] == 0 and e["off"] != slot["off"]]
        before = [(o, n, sha256(read_region(tool, td, dict(off=o, size=n), "guard-%x" % o)))
                  for o, n in guard]

        if not a.no_backup:
            os.makedirs(a.backup_dir, exist_ok=True)
            stamp = time.strftime("backup-%Y%m%d-%H%M%S")
            rec = {"stamp": stamp, "partition_table_offset": base, "partitions": ents, "regions": {}}
            if od:
                od_data = read_region(tool, td, od, "otadata")
                sel = otadata_selected(od_data, ota_app_count(ents))
                rec["otadata_selected"] = "ota_%d" % sel if sel is not None else None
                echo("otadata selected: %s" % (rec["otadata_selected"] or "nothing (ota_0)"))
                if sel not in (None, 0):
                    echo("NOTE: the vendor firmware runs from ota_%d; restore puts otadata back so it does again" % sel)
            regions = [(a.slot, slot)] + ([("otadata", od)] if od else [])
            for name, e in regions:
                out = os.path.join(a.backup_dir, "%s-%s.bin" % (stamp, name))
                echo("backup %s -> %s" % (name, out))
                tool.read(e["off"], e["size"], out)
                with open(out, "rb") as f:
                    data = f.read()
                if len(data) != e["size"]:
                    raise FlashError("backup of %s is %d bytes, expected %d" % (name, len(data), e["size"]))
                rec["regions"][name] = {"file": os.path.basename(out), "offset": e["off"],
                                        "size": e["size"], "sha256": sha256(data)}
            if a.full_backup:
                out = os.path.join(a.backup_dir, "%s-full.bin" % stamp)
                echo("full flash backup -> %s (slow)" % out)
                tool.read(0, a.flash_size, out)
                rec["full"] = os.path.basename(out)
            rec["flashed"] = {"file": os.path.basename(a.image), "size": len(img), "sha256": sha256(img),
                              "slot": a.slot}
            rec_path = os.path.join(a.backup_dir, stamp + ".json")
            with open(rec_path, "w") as f:
                json.dump(rec, f, indent=2, sort_keys=True)
                f.write("\n")
            echo("backup record: %s (restore with: tools/flash.py restore -p PORT --from %s)" % (rec_path, rec_path))

        tool.write(slot["off"], a.image)
        for o, n, h in before:          # otadata is written only after this check
            got = sha256(read_region(tool, td, dict(off=o, size=n), "guard2-%x" % o))
            if got != h:
                raise FlashError("flash at %#x changed while writing %s: the device was NOT reset. "
                                 "Restore the whole image from the verified backup "
                                 "(tools/bringup.sh restore -p PORT --everything --yes-everything)"
                                 % (o, a.slot))
        echo("checked: the first 128 KB and the other app slot are unchanged")
        if new_od is not None:
            p = os.path.join(td, "otadata-new.bin")
            with open(p, "wb") as f:
                f.write(new_od)
            tool.write(od["off"], p)
            back = read_region(tool, td, od, "otadata-check")
            if otadata_selected(back, n_ota) != idx:
                raise FlashError("otadata read back does not select %s; the device was not reset. "
                                 "Run restore with the backup record" % a.slot)
        tool.reset()
    echo("done: device reset")
    return 0


def cmd_restore(a, tool, echo=print):
    with open(a.from_record) as f:
        rec = json.load(f)
    bdir = os.path.dirname(os.path.abspath(a.from_record))
    with tempfile.TemporaryDirectory() as td:
        base, ents = read_table(tool, td)
        print_table(base, ents, echo)
        od = otadata_part(ents)
        names = [n for n in sorted(rec["regions"]) if n != "otadata"] + ["otadata"]
        plan = []
        for name in names:
            e = od if name == "otadata" else ents.get(name)
            r = rec["regions"].get(name)
            if e is None or r is None:
                continue
            if (r["offset"], r["size"]) != (e["off"], e["size"]):
                raise FlashError("%s on the device (%#x+%#x) differs from the backup (%#x+%#x)" % (
                    name, e["off"], e["size"], r["offset"], r["size"]))
            path = os.path.join(bdir, r["file"])
            with open(path, "rb") as f:
                data = f.read()
            if sha256(data) != r["sha256"] or len(data) != r["size"]:
                raise FlashError("%s does not match its recorded SHA-256 or size" % path)
            plan.append((name, e, path))
        if not any(n.startswith("ota_") for n, _e, _p in plan):
            raise FlashError("backup record has no app slot region")
        if od and not any(n == "otadata" for n, _e, _p in plan):
            echo("WARNING: no otadata backup: otadata will be erased, so the bootloader boots ota_0")
        echo("will restore %s; otadata selected %s at backup time" % (
            ", ".join(n for n, _e, _p in plan), rec.get("otadata_selected") or "nothing (ota_0)"))
        if a.dry_run:
            return 0
        for name, e, path in plan:
            tool.write(e["off"], path)
        if od and not any(n == "otadata" for n, _e, _p in plan):
            tool.erase(od["off"], od["size"])
        tool.reset()
    echo("done: device reset")
    return 0


def make_tool(a, echo=print):
    if a.fake_flash:
        return FakeEsptool(a.fake_flash, echo)
    if not a.port:
        raise FlashError("-p PORT is required (or --fake-flash FILE)")
    return Esptool(a.port, a.esptool, a.no_stub, echo)


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def dev(p):
        p.add_argument("-p", "--port", help="serial port of the device (USB-Serial-JTAG)")
        p.add_argument("--esptool", help="esptool command (default: python -m esptool)")
        p.add_argument("--no-stub", action="store_true", help="pass --no-stub to esptool")
        p.add_argument("--fake-flash", metavar="FILE", help="use FILE as the flash instead of a device")
        p.add_argument("--dry-run", action="store_true", help="read the device, print the plan, write nothing")

    p = sub.add_parser("check", help="check an image (header, size) without a device")
    p.add_argument("--image", default=DEFAULT_IMAGE)
    p.add_argument("--slot", default="ota_1", help="app slot the image is for (default ota_1)")
    p.add_argument("--partitions", default=DEFAULT_CSV)
    p.add_argument("--info-out", metavar="JSON")
    p.add_argument("--meta", action="append", metavar="KEY=VALUE")

    p = sub.add_parser("info", help="print the device's partition table and otadata slot")
    dev(p)

    p = sub.add_parser("flash", help="back up the slot + otadata, write the image, select it")
    dev(p)
    p.add_argument("--image", default=DEFAULT_IMAGE)
    p.add_argument("--slot", default="other",
                   help="other (default: the slot otadata does not select; the vendor app stays "
                        "where it runs), or ota_0 / ota_1")
    p.add_argument("--overwrite-running", action="store_true",
                   help="allow writing the slot otadata selects now")
    p.add_argument("--backup-dir", default="backups")
    p.add_argument("--no-backup", action="store_true")
    p.add_argument("--full-backup", action="store_true", help="also dump the whole flash")
    p.add_argument("--flash-size", type=lambda s: int(s, 0), default=0x2000000)
    p.add_argument("--force", action="store_true", help="write even if the image check fails")

    p = sub.add_parser("restore", help="write the slot and otadata backups back")
    dev(p)
    p.add_argument("--from", dest="from_record", required=True, metavar="BACKUP_JSON")
    return ap


def main(argv=None, echo=print):
    a = build_parser().parse_args(argv)
    try:
        if a.cmd == "check":
            return cmd_check(a, echo)
        tool = make_tool(a, echo)
        if a.cmd == "info":
            return cmd_info(a, tool, echo)
        if a.cmd == "flash":
            return cmd_flash(a, tool, echo)
        return cmd_restore(a, tool, echo)
    except FlashError as e:
        echo("ERROR: %s" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
