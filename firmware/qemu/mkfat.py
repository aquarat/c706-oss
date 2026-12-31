# SPDX-License-Identifier: GPL-3.0-or-later
"""Make a FAT32 disk image (no partition table) for QEMU's SD card.

    python3 mkfat.py OUT.img [--size-mb 64] [--file DEST=SRC ...]

DEST is a path on the card ("c706/config/settings.json"); directories are
made as needed. Names that fit 8.3 are stored as short names (lower case kept
through the NT case flags, as Windows does), others with VFAT long-name
entries. Files are contiguous. Pure Python, so it runs on the host, in CI and
in the build container (which has no mkfs.fat).
The image size must be a power of two for QEMU's SD card model.
"""

import struct
import sys

SECTOR = 512
RESERVED = 32
NFATS = 2
EOC = 0x0FFFFFFF


class Dir:
    def __init__(self, name, parent):
        self.name = name
        self.parent = parent
        self.entries = []  # (name, obj) obj: Dir or bytes
        self.cluster = 0

    def sub(self, name):
        for n, o in self.entries:
            if n == name and isinstance(o, Dir):
                return o
        d = Dir(name, self)
        self.entries.append((name, d))
        return d


_SFN_OK = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789$%'-_@~`!(){}^#&")


def _short(name):
    """(8.3 name bytes, NT case flags) when name fits 8.3 as it is, else None."""
    base, _, ext = name.partition(".")
    if not base or len(base) > 8 or len(ext) > 3 or "." in ext:
        return None
    for part in (base, ext):
        if part != part.lower() and part != part.upper():
            return None
        if any(ch not in _SFN_OK for ch in part.upper()):
            return None
    flags = 0
    if base != base.upper():
        flags |= 0x08
    if ext and ext != ext.upper():
        flags |= 0x10
    raw = base.upper().ljust(8).encode() + ext.upper().ljust(3).encode()
    return raw, flags


def _alias(name, taken):
    """A NAME~N.EXT short name for a long name, unique among taken."""
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    stem = "".join(c for c in stem.upper() if c in _SFN_OK) or "X"
    ext = "".join(c for c in ext.upper() if c in _SFN_OK)[:3]
    for n in range(1, 100):
        tail = "~%d" % n
        raw = (stem[:8 - len(tail)] + tail).ljust(8).encode() + ext.ljust(3).encode()
        if raw not in taken:
            return raw
    raise ValueError("too many similar names: %r" % name)


def _lfn_entries(name, raw):
    """VFAT long-name entries (in on-disk order) for name, tied to short name raw."""
    s = 0
    for b in raw:
        s = (((s & 1) << 7) + (s >> 1) + b) & 0xFF
    units = list(name.encode("utf-16-le"))
    chars = [units[i] | units[i + 1] << 8 for i in range(0, len(units), 2)]
    chars.append(0)
    while len(chars) % 13:
        chars.append(0xFFFF)
    n = len(chars) // 13
    out = []
    for i in range(n):
        part = chars[13 * i:13 * i + 13]
        seq = (i + 1) | (0x40 if i == n - 1 else 0)
        e = struct.pack("<B5HBBB6HH2H", seq, *part[:5], 0x0F, 0, s, *part[5:11], 0, *part[11:13])
        out.append(e)
    return b"".join(reversed(out))


def _entry(raw, attr, flags, cluster, size):
    return struct.pack("<11sBBBHHHHHHHI", raw, attr, flags, 0, 0, 0x5821, 0x5821,
                       cluster >> 16, 0, 0x5821, cluster & 0xFFFF, size)


def make(size_mb=64, files=()):
    total = size_mb * 1024 * 1024 // SECTOR
    # one sector per cluster; FAT size: 4 bytes per cluster plus the two reserved
    fat_sectors = 1
    while True:
        clusters = total - RESERVED - NFATS * fat_sectors
        need = ((clusters + 2) * 4 + SECTOR - 1) // SECTOR
        if need <= fat_sectors:
            break
        fat_sectors = need
    if clusters < 65525:
        raise ValueError("too small for FAT32")
    data0 = RESERVED + NFATS * fat_sectors

    root = Dir("", None)
    for dest, data in files:
        parts = dest.strip("/").split("/")
        d = root
        for p in parts[:-1]:
            d = d.sub(p)
        d.entries.append((parts[-1], data))

    fat = {0: 0x0FFFFFF8, 1: EOC}
    blobs = {}  # cluster -> bytes
    nxt = [2]

    def alloc(nbytes):
        n = max(1, (nbytes + SECTOR - 1) // SECTOR)
        first = nxt[0]
        for i in range(n):
            fat[first + i] = first + i + 1 if i < n - 1 else EOC
        nxt[0] += n
        return first, n

    def name_dir(d):
        """Short name, case flags and long-name entries for each entry of d."""
        taken = set()
        d.names = []
        for n, o in d.entries:
            s = _short(n)
            if s is not None and s[0] not in taken:
                raw, flags, lfn = s[0], s[1], b""
            else:
                raw = _alias(n, taken)
                flags, lfn = 0, _lfn_entries(n, raw)
            taken.add(raw)
            d.names.append((raw, flags, lfn))
            if isinstance(o, Dir):
                name_dir(o)

    def lay_dir(d):
        size = 32 * (2 if d.parent is not None else 1)  # . and .., or the label
        size += sum(32 + len(lfn) for _, _, lfn in d.names) + 32  # + end marker
        d.cluster, _ = alloc(size)
        for _, o in d.entries:
            if isinstance(o, Dir):
                lay_dir(o)

    name_dir(root)

    def lay_files(d):
        for i, (n, o) in enumerate(d.entries):
            if isinstance(o, Dir):
                lay_files(o)
            elif len(o):
                c, _ = alloc(len(o))
                blobs[c] = o
                d.entries[i] = (n, (o, c))
            else:
                d.entries[i] = (n, (o, 0))

    lay_dir(root)
    lay_files(root)

    def dir_bytes(d):
        out = b""
        if d.parent is not None:
            pc = d.parent.cluster if d.parent.parent is not None else 0
            out += _entry(b".          ", 0x10, 0, d.cluster, 0)
            out += _entry(b"..         ", 0x10, 0, pc, 0)
        else:
            out += _entry(b"C706QEMU   ", 0x08, 0, 0, 0)
        for (n, o), (raw, flags, lfn) in zip(d.entries, d.names):
            out += lfn
            if isinstance(o, Dir):
                out += _entry(raw, 0x10, flags, o.cluster, 0)
                blobs[o.cluster] = dir_bytes(o)
            else:
                data, c = o
                out += _entry(raw, 0x20, flags, c, len(data))
        return out

    blobs[root.cluster] = dir_bytes(root)
    if nxt[0] - 2 > clusters:
        raise ValueError("files do not fit")

    img = bytearray(total * SECTOR)
    bpb = struct.pack(
        "<3s8sHBHBHHBHHHIIIHHIHH12sBBBI11s8s",
        b"\xEB\x58\x90", b"MSWIN4.1", SECTOR, 1, RESERVED, NFATS, 0, 0, 0xF8, 0,
        32, 64, 0, total, fat_sectors, 0, 0, 2, 1, 6, b"\0" * 12,
        0x80, 0, 0x29, 0xC7060001, b"C706QEMU   ", b"FAT32   ")
    boot = bytearray(SECTOR)
    boot[:len(bpb)] = bpb
    boot[510:512] = b"\x55\xAA"
    free = clusters - (nxt[0] - 2)
    fsinfo = bytearray(SECTOR)
    struct.pack_into("<I", fsinfo, 0, 0x41615252)
    struct.pack_into("<III", fsinfo, 484, 0x61417272, free, nxt[0])
    struct.pack_into("<I", fsinfo, 508, 0xAA550000)
    for base in (0, 6):
        img[base * SECTOR:(base + 1) * SECTOR] = boot
        img[(base + 1) * SECTOR:(base + 2) * SECTOR] = fsinfo
    fatb = bytearray(fat_sectors * SECTOR)
    for c, v in fat.items():
        struct.pack_into("<I", fatb, 4 * c, v)
    for i in range(NFATS):
        off = (RESERVED + i * fat_sectors) * SECTOR
        img[off:off + len(fatb)] = fatb
    for c, data in blobs.items():
        off = (data0 + c - 2) * SECTOR
        img[off:off + len(data)] = data
    return img


def main(argv):
    out = None
    size = 64
    files = []
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--size-mb":
            size = int(argv[i + 1])
            i += 2
        elif a == "--file":
            dest, src = argv[i + 1].split("=", 1)
            with open(src, "rb") as f:
                files.append((dest, f.read()))
            i += 2
        elif out is None:
            out = a
            i += 1
        else:
            print(__doc__)
            return 2
    if out is None or size & (size - 1):
        print(__doc__)
        return 2
    img = make(size, files)
    with open(out, "wb") as f:
        f.write(img)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
