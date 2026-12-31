# SPDX-License-Identifier: GPL-3.0-or-later
"""Persistent crash and fault log: a fixed-size ring of records that survives
resets, so a crash during a ride can be read afterwards.

Where it lives (first that works):
  1. <root>/c706/logs/crash.ring on the eMMC: two 512-byte state copies, then
     SLOTS records of SLOT bytes (65 KB in all, created once).
  2. The vendor's 64 KB `coredump` flash partition (unused by this firmware:
     no core dump to flash is configured): blocks 0/1 state, blocks 2..15 one
     record each (14 records). Only when the eMMC did not mount.
  3. RAM only (records are printed and lost at reset).

Record (one slot): "C7CL <seq> <len> <crc16>\n" + JSON, zero padded. JSON keys:
seq, kind, msg, boot (boot number), up_ms, utc (or null), tb (traceback text,
trimmed from the front to fit), data (dict), sup (records suppressed by the
rate limit since the previous one), mem (free heap bytes or null).

Kinds: reset (a reset other than a clean power-on, with the cause; or a power
loss without a clean shutdown), panic (a native crash: see below), exception,
task (a task died), low_memory, note. Brown-out and a software reset show up
as `reset` records with their cause on the next boot.

Native crashes (decision 261228-213515-44): a panic, abort, assert, stack
overflow or interrupt / task watchdog leaves a 312-byte record in RTC memory
(c706sys, firmware/cmodules/c706sys/mod_c706sys.c). boot() turns it into one
`panic` record (reset cause, exception cause, PC, backtrace, task names, the
abort text, ELF SHA prefix, uptime, the crashed boot's number, the previous
heartbeat) in place of the `reset` record, then clears it. Decode the
addresses with addr2line on the ELF whose SHA-256 starts with data.elf
(tools/bringup.py crashlog prints the command).

Records the boot logic (c706_boot) writes while no eMMC is mounted (the app
gave up after repeated failures) go to the coredump partition ring; boot() on
the eMMC copies records it has not seen from there (`[flash]` prefix).

The state copy holds the boot count, boots per reset cause, `clean` (False
while running, True after clean_shutdown()), `last` (the last heartbeat:
uptime, UTC, battery, free heap) and the total suppressed count. A heartbeat
writes it every HEARTBEAT_S (eMMC) or FLASH_HEARTBEAT_S (flash), so after an
unexpected reset the previous run's last battery voltage and uptime are known.

Rate limit: at most BURST records, refilled one per REFILL_MS; the same
kind + message again within SAME_MS is suppressed. Suppressed records are
counted, never written.

Hooks the firmware calls (docs/design/diag.md, "Hook points"):
    cl = crashlog.open_log(hal.storage_root, hal.clock)   # after the eMMC mount
    cl.boot()                                  # records the reset cause
    crashlog.install(asyncio loop)             # task deaths via the loop's handler
    task(cl.monitor(sample))                   # heartbeat + low-memory watch
    crashlog.record_exception(e, "app")        # c706_boot's except branch
    crashlog.note_fallback(msg)                # c706_boot: staying in the REPL
    cl.clean_shutdown()                        # in hal.power_off_ready()
"""

import json

from c706 import compat
from c706.compat import ticks_diff

MAGIC = "C7CL"
STATE_MAGIC = "C7CS"
SLOTS = 32
SLOT = 2048
STATE = 512
FILE = "c706/logs/crash.ring"
PART_LABEL = "coredump"
PART_BLOCK = 4096

BURST = 8
REFILL_MS = 30000
SAME_MS = 60000
HEARTBEAT_S = 60
FLASH_HEARTBEAT_S = 600
LOW_MEM_BYTES = 48 * 1024
LOW_INTERNAL_BYTES = 16 * 1024    # IDF internal RAM (NimBLE, drivers, task stacks)
MEM_CHECK_S = 5
FLASH_IMPORT_MAX = 8

# esp_reset_reason_t (ESP-IDF 5.4)
IDF_REASONS = ("unknown", "power_on", "external", "software", "panic", "int_watchdog",
               "task_watchdog", "watchdog", "deep_sleep", "brownout", "sdio", "usb",
               "jtag", "efuse", "power_glitch", "cpu_lockup")

# ---- the panic record of c706sys (mod_c706sys.c, "panic capture") -------------------

PANIC_MAGIC = b"C7PN"
PANIC_VERSION = 1
PANIC_FMT = "<IHHIIqIIIIBBBB8s96s16s16s32II"
PANIC_SIZE = 312
PANIC_CRC_LEN = 308
CF_PSEUDO = 0x01
CF_ABORT = 0x02
CF_FULL = 0x04
CF_BT_CORRUPT = 0x08
CF_BT_MORE = 0x10

# Xtensa EXCCAUSE names (IDF 5.4 port/arch/xtensa/panic_arch.c, panic_arch_fill_info)
EXC_NAMES = (
    "IllegalInstruction", "Syscall", "InstructionFetchError", "LoadStoreError",
    "Level1Interrupt", "Alloca", "IntegerDivideByZero", "PCValue",
    "Privileged", "LoadStoreAlignment", "res", "res",
    "InstrPDAddrError", "LoadStorePIFDataError", "InstrPIFAddrError", "LoadStorePIFAddrError",
    "InstTLBMiss", "InstTLBMultiHit", "InstFetchPrivilege", "res",
    "InstrFetchProhibited", "res", "res", "res",
    "LoadStoreTLBMiss", "LoadStoreTLBMultihit", "LoadStorePrivilege", "res",
    "LoadProhibited", "StoreProhibited", "res", "res",
    "Cp0Dis", "Cp1Dis", "Cp2Dis", "Cp3Dis", "Cp4Dis", "Cp5Dis", "Cp6Dis", "Cp7Dis")
# PANIC_RSN_* (panicHandler path; same file, panic_soc_fill_info)
PSEUDO_NAMES = (
    "Unknown reason", "Unhandled debug exception", "Double exception",
    "Unhandled kernel exception", "Coprocessor exception", "Interrupt wdt timeout on CPU0",
    "Interrupt wdt timeout on CPU1", "Cache disabled but cached memory region accessed")

_READ = object()


def crc32(buf, crc=0):
    """zlib CRC-32 (what mod_c706sys.c computes)."""
    try:
        import binascii
        f = getattr(binascii, "crc32", None)
    except ImportError:
        f = None
    if f is not None:
        return f(bytes(buf), crc) & 0xFFFFFFFF
    c = crc ^ 0xFFFFFFFF
    for b in bytes(buf):
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ (0xEDB88320 if c & 1 else 0)
    return c ^ 0xFFFFFFFF


def _cstr(b):
    b = bytes(b)
    i = b.find(b"\x00")
    if i >= 0:
        b = b[:i]
    try:
        return b.decode("utf-8", "replace")
    except UnicodeError:        # MicroPython checks and does not replace
        return "".join([chr(x) if 32 <= x < 127 else "?" for x in b])


def panic_reason(flags, cause):
    if flags & CF_ABORT:
        return "abort"
    if flags & CF_PSEUDO:
        return PSEUDO_NAMES[cause] if 0 <= cause < len(PSEUDO_NAMES) else "Unknown reason"
    return EXC_NAMES[cause] if 0 <= cause < len(EXC_NAMES) else "Unknown"


def parse_panic(buf):
    """The c706sys panic record -> dict, {"valid": False, ...} when damaged, or
    None when there is none (wrong magic or length)."""
    if buf is None:
        return None
    buf = bytes(buf)
    if len(buf) != PANIC_SIZE or buf[:4] != PANIC_MAGIC:
        return None
    import struct
    v = struct.unpack(PANIC_FMT, buf)
    if v[1] != PANIC_VERSION or v[2] != PANIC_SIZE:
        return {"valid": False, "why": "version %d size %d" % (v[1], v[2])}
    if crc32(buf[:PANIC_CRC_LEN]) != v[-1]:
        return {"valid": False, "why": "crc"}
    flags = v[4]
    n = v[11]
    if n > 32:
        n = 32
    bt = ["0x%08x" % a for a in v[18:18 + n]]
    d = {"valid": True, "count": v[3], "flags": flags,
         "reason": panic_reason(flags, v[7]),
         "exccause": v[7], "pseudo": bool(flags & CF_PSEUDO),
         "pc": "0x%08x" % v[6], "excvaddr": "0x%08x" % v[8], "sp": "0x%08x" % v[9],
         "core": v[10], "task": _cstr(v[16]),
         "other_task": _cstr(v[17]) if v[12] != 0xFF else None,
         "details": _cstr(v[15]) or None,
         "elf": "".join(["%02x" % x for x in bytes(v[14])]) if flags & CF_FULL else None,
         "up_ms": v[5] // 1000 if v[5] > 0 else None,
         "bt": bt, "bt_corrupt": bool(flags & CF_BT_CORRUPT), "bt_more": bool(flags & CF_BT_MORE),
         "full": bool(flags & CF_FULL)}
    return d


def _c706sys():
    try:
        return __import__("c706sys")
    except ImportError:
        return None


def read_panic():
    """The panic record left by the previous run (parsed), or None."""
    m = _c706sys()
    fn = getattr(m, "crash_read", None) if m is not None else None
    if fn is None:
        return None
    try:
        return parse_panic(fn())
    except (OSError, ValueError, TypeError):
        return None


def clear_panic():
    m = _c706sys()
    fn = getattr(m, "crash_clear", None) if m is not None else None
    if fn is not None:
        try:
            fn()
        except OSError:
            pass


def firmware_id():
    """{"app": c706 version, "mpy": MicroPython build, "elf": first 16 hex digits of
    the ELF SHA-256} of the running image; elf None where unknown."""
    try:
        from c706 import VERSION
    except ImportError:
        VERSION = None
    out = {"app": VERSION, "mpy": None, "elf": None}
    try:
        import os
        out["mpy"] = os.uname().version
    except (AttributeError, ImportError):
        pass
    m = _c706sys()
    fn = getattr(m, "app_elf_sha", None) if m is not None else None
    if fn is not None:
        try:
            out["elf"] = fn()[:16]
        except (OSError, TypeError):
            pass
    return out


def heap_internal():
    """(free, min_free, largest) of the IDF's internal RAM, or None off the device."""
    m = _c706sys()
    fn = getattr(m, "heap_info", None) if m is not None else None
    if fn is None:
        return None
    try:
        return tuple(fn())
    except (OSError, TypeError):
        return None


def panic_message(p, cause=None):
    """One line for a parsed panic record."""
    if not p.get("valid"):
        return "panic record damaged (%s)" % p.get("why")
    what = p.get("reason")
    where = " at %s" % p.get("pc")
    if cause == "task_watchdog":
        what = "task watchdog"
    elif what == "abort" and p.get("details"):
        # the abort text names its own PC; the record's PC is inside panic_abort()
        what = p["details"]
        if len(what) > 90:
            what = what[:90]
        where = ""
    msg = "%s%s in %s" % (what, where, p.get("task") or "?")
    if cause:
        msg += " (reset: %s)" % cause
    if p.get("count", 1) > 1:
        msg += ", %d panics" % p["count"]
    return msg


def _crc(buf):
    from c706.devices.nrf import crc16_xmodem
    return crc16_xmodem(buf)


def reset_cause():
    """(name, raw) of the last reset. raw is the ESP-IDF esp_reset_reason()
    number when the firmware exposes it (c706sys.reset_reason(), see the hook
    request in docs/design/diag.md), else None; then name comes from
    machine.reset_cause(), which folds brown-out into power-on and panic into
    hard reset."""
    raw = None
    for modname in ("c706sys", "esp32"):
        try:
            mod = __import__(modname)
        except ImportError:
            continue
        fn = getattr(mod, "reset_reason", None)
        if fn is not None:
            try:
                raw = int(fn())
            except (OSError, ValueError, TypeError):
                raw = None
            break
    if raw is not None:
        name = IDF_REASONS[raw] if 0 <= raw < len(IDF_REASONS) else "reason_%d" % raw
        return name, raw
    try:
        import machine
    except ImportError:
        return "host", None
    fn = getattr(machine, "reset_cause", None)
    if fn is None:
        return "host", None
    c = fn()
    names = {}
    for attr, nm in (("PWRON_RESET", "power_on"), ("HARD_RESET", "hard"),
                     ("WDT_RESET", "watchdog"), ("DEEPSLEEP_RESET", "deep_sleep"),
                     ("SOFT_RESET", "soft")):
        v = getattr(machine, attr, None)
        if v is not None:
            names[v] = nm
    return names.get(c, "cause_%d" % c), None


def mem_free():
    try:
        import gc
        return gc.mem_free()
    except (ImportError, AttributeError):
        return None


def format_exc(e):
    """Traceback text of an exception on MicroPython and CPython."""
    import sys
    pe = getattr(sys, "print_exception", None)
    if pe is not None:
        try:
            import io
            s = io.StringIO()
            pe(e, s)
            return s.getvalue()
        except (ImportError, OSError, TypeError):
            pass
    try:
        import traceback
        return "".join(traceback.format_exception(type(e), e, e.__traceback__))
    except (ImportError, AttributeError):
        return repr(e)


def pack(seq, doc, size, magic=MAGIC):
    """One slot: header line + JSON, zero padded to size; tb trimmed to fit."""
    while True:
        payload = json.dumps(doc).encode()
        line = ("%s %d %d %04x\n" % (magic, seq, len(payload), _crc(payload))).encode()
        n = len(line) + len(payload)
        if n <= size:
            return line + payload + bytes(size - n)
        tb = doc.get("tb")
        if tb and len(tb) > 16:
            over = n - size
            cut = over + 16 if over + 16 < len(tb) else len(tb) - 16
            doc["tb"] = "..." + tb[cut + 3:]
            continue
        msg = doc.get("msg") or ""
        if len(msg) > 40:
            doc["msg"] = msg[:40]
            continue
        doc["data"] = None
        payload = json.dumps(doc).encode()
        line = ("%s %d %d %04x\n" % (magic, seq, len(payload), _crc(payload))).encode()
        if len(line) + len(payload) > size:
            raise ValueError("record does not fit")


def unpack(buf, magic=MAGIC):
    """(seq, doc) of a slot, or None when empty, torn or foreign."""
    buf = bytes(buf)
    nl = buf.find(b"\n", 0, 48)
    if nl < 0:
        return None
    try:
        parts = buf[:nl].decode().split(" ")
    except (UnicodeError, ValueError):
        return None
    if len(parts) != 4 or parts[0] != magic:
        return None
    try:
        seq = int(parts[1])
        n = int(parts[2])
        crc = int(parts[3], 16)
    except ValueError:
        return None
    payload = buf[nl + 1:nl + 1 + n]
    if len(payload) != n or _crc(payload) != crc:
        return None
    try:
        return seq, json.loads(payload)
    except ValueError:
        return None


# ---- stores -------------------------------------------------------------------


class FileStore:
    """The ring in one preallocated file (FAT on the eMMC, or any filesystem)."""

    kind = "file"

    def __init__(self, path, slots=SLOTS, slot=SLOT, state=STATE):
        self.path = path
        self.slots = slots
        self.slot_size = slot
        self.state_size = state
        size = 2 * state + slots * slot
        if compat.file_size(path) != size:
            d = path.rsplit("/", 1)[0]
            compat.makedirs(d)
            f = open(path, "wb")
            try:
                chunk = bytes(4096)
                left = size
                while left > 0:
                    k = 4096 if left > 4096 else left
                    f.write(chunk[:k])
                    left -= k
                compat.fsync(f)
            finally:
                f.close()

    def _read(self, off, n):
        f = open(self.path, "rb")
        try:
            f.seek(off)
            return f.read(n)
        finally:
            f.close()

    def _write(self, off, data):
        f = open(self.path, "r+b")
        try:
            f.seek(off)
            f.write(data)
            compat.fsync(f)
        finally:
            f.close()

    def read_state(self, i):
        return self._read(i * self.state_size, self.state_size)

    def write_state(self, i, data):
        self._write(i * self.state_size, data)

    def read_slot(self, i):
        return self._read(2 * self.state_size + i * self.slot_size, self.slot_size)

    def write_slot(self, i, data):
        self._write(2 * self.state_size + i * self.slot_size, data)


class PartStore:
    """The ring in a raw flash partition (esp32.Partition-like object with
    readblocks / writeblocks / ioctl and 4 KB blocks): blocks 0 and 1 hold the
    state copies, every further block one record (written with erase)."""

    kind = "flash"

    def __init__(self, part, block=PART_BLOCK):
        self.part = part
        self.block = block
        n = part.ioctl(4, 0)
        if n < 3:
            raise OSError("partition too small")
        self.slots = n - 2
        self.slot_size = block
        self.state_size = block
        self._buf = bytearray(block)

    def _read(self, blk):
        self.part.readblocks(blk, self._buf)
        return bytes(self._buf)

    def _write(self, blk, data):
        if len(data) < self.block:
            data = bytes(data) + b"\xff" * (self.block - len(data))
        self.part.writeblocks(blk, data)

    def read_state(self, i):
        return self._read(i)

    def write_state(self, i, data):
        self._write(i, data)

    def read_slot(self, i):
        return self._read(2 + i)

    def write_slot(self, i, data):
        self._write(2 + i, data)


class MemStore:
    """RAM only: used when neither the eMMC nor the flash partition is there."""

    kind = "ram"

    def __init__(self, slots=8, slot=SLOT, state=STATE):
        self.slots = slots
        self.slot_size = slot
        self.state_size = state
        self.mem_state = [bytes(state), bytes(state)]
        self.mem = [bytes(slot) for _ in range(slots)]

    def read_state(self, i):
        return self.mem_state[i]

    def write_state(self, i, data):
        self.mem_state[i] = bytes(data)

    def read_slot(self, i):
        return self.mem[i]

    def write_slot(self, i, data):
        self.mem[i] = bytes(data)


def find_partition(label=PART_LABEL):
    """The vendor's coredump partition as an esp32.Partition, or None."""
    try:
        import esp32
    except ImportError:
        return None
    try:
        found = esp32.Partition.find(esp32.Partition.TYPE_DATA, label=label)
    except (OSError, AttributeError, TypeError):
        return None
    if not found:
        return None
    p = found[0]
    info = p.info()
    # data / coredump (subtype 3), 64 KB as in the vendor table
    if info[0] != 1 or info[1] != 3 or info[3] != 0x10000:
        return None
    return p


# ---- the log ----------------------------------------------------------------------


class CrashLog:
    def __init__(self, store, clock=None, log=None):
        self.store = store
        self.clock = clock
        self.log = log
        self.seq = 0
        self.state = {}
        self.state_seq = 0
        self.suppressed = 0
        self.written = 0
        self._tokens = BURST
        self._refill = None
        self._same = {}
        self._low = False
        self._ilow = False
        self._boot_ms = self._ticks()
        self._last_hb = None
        self._load()

    # ---- helpers

    def _ticks(self):
        if self.clock is not None:
            return self.clock.ticks_ms()
        return compat.ticks_ms()

    def _utc(self):
        if self.clock is not None and hasattr(self.clock, "utc"):
            try:
                t = self.clock.utc()
                return None if t is None else int(t)
            except (TypeError, ValueError):
                return None
        return None

    def _print(self, msg):
        if self.log is not None:
            self.log("crashlog: " + msg)

    def _load(self):
        best = None
        for i in range(2):
            try:
                r = unpack(self.store.read_state(i), STATE_MAGIC)
            except OSError:
                r = None
            if r is not None and (best is None or r[0] > best[0]):
                best = r
        if best is not None:
            self.state_seq, self.state = best
        if not isinstance(self.state, dict):
            self.state = {}
        top = 0
        for i in range(self.store.slots):
            try:
                r = unpack(self.store.read_slot(i))
            except OSError:
                r = None
            if r is not None and r[0] > top:
                top = r[0]
        self.seq = top

    def _save_state(self):
        self.state_seq += 1
        self.state["sup_total"] = self.state.get("sup_total", 0)
        try:
            data = pack(self.state_seq, self.state, self.store.state_size, STATE_MAGIC)
        except ValueError:
            self.state["last"] = None
            data = pack(self.state_seq, self.state, self.store.state_size, STATE_MAGIC)
        try:
            self.store.write_state(self.state_seq & 1, data)
            return True
        except OSError as e:
            self._print("state write failed: %r" % (e,))
            return False

    def _allow(self, kind, msg, now):
        if self._refill is None:
            self._refill = now
        el = ticks_diff(now, self._refill)
        if el >= REFILL_MS:
            add = el // REFILL_MS
            self._tokens = min(BURST, self._tokens + add)
            self._refill = compat.ticks_add(self._refill, add * REFILL_MS)
        sig = kind + ":" + (msg or "")[:60]
        last = self._same.get(sig)
        if last is not None and ticks_diff(now, last) < SAME_MS:
            return False
        if self._tokens <= 0:
            return False
        self._tokens -= 1
        if len(self._same) > 32:
            self._same = {}
        self._same[sig] = now
        return True

    # ---- API

    @property
    def kind(self):
        return self.store.kind

    def record(self, kind, msg, tb=None, data=None, force=False):
        """Write one record; False when rate-limited or the write failed."""
        now = self._ticks()
        if not force and not self._allow(kind, msg, now):
            self.suppressed += 1
            self.state["sup_total"] = self.state.get("sup_total", 0) + 1
            return False
        self.seq += 1
        doc = {"seq": self.seq, "kind": kind, "msg": msg, "boot": self.state.get("boot", 0),
               "up_ms": ticks_diff(now, self._boot_ms), "utc": self._utc(), "tb": tb,
               "data": data, "sup": self.suppressed, "mem": mem_free()}
        self._print("%s: %s" % (kind, msg))
        try:
            self.store.write_slot((self.seq - 1) % self.store.slots,
                                  pack(self.seq, doc, self.store.slot_size))
        except (OSError, ValueError) as e:
            self._print("write failed: %r" % (e,))
            return False
        self.suppressed = 0
        self.written += 1
        return True

    def record_exception(self, e, kind="exception", where=None):
        msg = repr(e)
        if where:
            msg = where + ": " + msg
        return self.record(kind, msg, tb=format_exc(e))

    def boot(self, cause=None, raw=None, fw=None, panic=_READ):
        """Count this boot; record a native crash the previous run left
        (`panic`: parsed record, default read from c706sys) as one `panic`
        record, else the reset unless it was a clean power-on. Returns the
        message written, or None."""
        if cause is None:
            cause, raw = reset_cause()
        if fw is None:
            fw = firmware_id()
        st = self.state
        prev_clean = st.get("clean", True)
        last = st.get("last")
        prev_boot = st.get("boot", 0)
        st["boot"] = prev_boot + 1
        boots = st.get("boots")
        if not isinstance(boots, dict):
            boots = {}
        boots[cause] = boots.get(cause, 0) + 1
        st["boots"] = boots
        st["clean"] = False
        st["cause"] = cause
        st["fw"] = fw
        self._save_state()
        try:
            self.import_flash()
        except Exception as e:      # an import must never stop the boot record
            self._print("flash import failed: %r" % (e,))
        if panic is _READ:
            panic = read_panic()
        if panic is not None:
            msg = panic_message(panic, cause)
            data = {"cause": cause, "raw": raw, "prev_clean": prev_clean, "last": last,
                    "crashed_boot": prev_boot, "fw": fw}
            for k in panic:
                data[k] = panic[k]
            data["elf_match"] = (panic.get("elf") == fw.get("elf")
                                 if panic.get("elf") and fw.get("elf") else None)
            ok = self.record("panic", msg, data=data, force=True)
            if ok and self.store.kind != "ram":
                clear_panic()
            return msg
        if cause == "power_on" and prev_clean:
            return None
        if cause == "power_on":
            msg = "power lost without a clean shutdown (battery, brown-out or key reset)"
        else:
            msg = "reset: %s" % cause
        self.record("reset", msg, data={"cause": cause, "raw": raw, "prev_clean": prev_clean,
                                        "last": last, "crashed_boot": prev_boot, "fw": fw},
                    force=True)
        return msg

    def import_flash(self, part=None):
        """Copy records of the coredump partition ring not seen before into this
        (eMMC) log, at most FLASH_IMPORT_MAX, as `[flash] ` records. Returns
        the number copied."""
        if self.store.kind != "file":
            return 0
        p = part if part is not None else find_partition()
        if p is None:
            return 0
        try:
            fl = CrashLog(PartStore(p))
        except OSError:
            return 0
        seen = self.state.get("flash_seq", 0)
        new = [r for r in fl.records() if r.get("seq", 0) > seen]
        if not new:
            return 0
        n = 0
        for r in new[-FLASH_IMPORT_MAX:]:
            data = r.get("data")
            if not isinstance(data, dict):
                data = {}
            data["flash_seq"] = r.get("seq")
            data["flash_boot"] = r.get("boot")
            if self.record(r.get("kind") or "note", "[flash] %s" % (r.get("msg"),),
                           tb=r.get("tb"), data=data, force=True):
                n += 1
        self.state["flash_seq"] = new[-1].get("seq", seen)
        self._save_state()
        return n

    def heartbeat(self, extra=None):
        last = {"up_s": ticks_diff(self._ticks(), self._boot_ms) // 1000,
                "utc": self._utc(), "mem": mem_free()}
        hi = heap_internal()
        if hi is not None:
            last["ifree"] = hi[0]
            last["imin"] = hi[1]
        if extra:
            for k in extra:
                last[k] = extra[k]
        self.state["last"] = last
        self._last_hb = self._ticks()
        return self._save_state()

    def clean_shutdown(self):
        self.state["clean"] = True
        return self._save_state()

    def records(self):
        out = []
        for i in range(self.store.slots):
            try:
                r = unpack(self.store.read_slot(i))
            except OSError:
                r = None
            if r is not None:
                out.append(r[1])
        out.sort(key=lambda d: d.get("seq", 0))
        return out

    def summary(self):
        recs = self.records()
        out = {"store": self.store.kind, "boot": self.state.get("boot", 0),
               "boots": self.state.get("boots"), "clean": self.state.get("clean"),
               "cause": self.state.get("cause"), "last": self.state.get("last"),
               "fw": self.state.get("fw"),
               "records": len(recs), "sup_total": self.state.get("sup_total", 0),
               "recent": [{"seq": r.get("seq"), "kind": r.get("kind"), "msg": r.get("msg"),
                           "boot": r.get("boot")} for r in recs[-5:]]}
        panics = [r for r in recs if r.get("kind") == "panic"]
        out["panics"] = len(panics)
        if panics:
            p = panics[-1]
            d = p.get("data") or {}
            out["last_panic"] = {"seq": p.get("seq"), "msg": p.get("msg"),
                                 "pc": d.get("pc"), "task": d.get("task"),
                                 "bt": (d.get("bt") or [])[:8], "elf": d.get("elf"),
                                 "elf_match": d.get("elf_match")}
        return out

    def check_memory(self, low=LOW_MEM_BYTES, low_internal=LOW_INTERNAL_BYTES):
        """Record low_memory once when the GC heap or the IDF's internal RAM
        falls below its threshold (again after it recovered to twice that)."""
        free = mem_free()
        if free is not None:
            if free < low and not self._low:
                self._low = True
                self.record("low_memory", "free heap %d bytes" % free, data={"free": free})
            elif free > 2 * low:
                self._low = False
        hi = heap_internal()
        if hi is not None:
            if hi[0] < low_internal and not self._ilow:
                self._ilow = True
                self.record("low_memory", "free internal RAM %d bytes" % hi[0],
                            data={"ifree": hi[0], "imin": hi[1], "ilargest": hi[2]})
            elif hi[0] > 2 * low_internal:
                self._ilow = False
        return free

    async def monitor(self, sample=None, period_s=None, low=LOW_MEM_BYTES):
        """Heartbeat every period_s (default by store) and a free-heap check
        every MEM_CHECK_S. sample() -> dict of extra values (battery ...)."""
        import asyncio
        if period_s is None:
            period_s = FLASH_HEARTBEAT_S if self.store.kind == "flash" else HEARTBEAT_S
        n = period_s - MEM_CHECK_S      # first heartbeat after MEM_CHECK_S, then every period_s
        while True:
            await asyncio.sleep(MEM_CHECK_S)
            n += MEM_CHECK_S
            try:
                self.check_memory(low)
                if n >= period_s:
                    n = 0
                    extra = None
                    if sample is not None:
                        try:
                            extra = sample()
                        except Exception as e:      # a broken sampler must not stop the log
                            extra = {"sample_error": repr(e)}
                    self.heartbeat(extra)
            except OSError:
                pass


# ---- module-level access -----------------------------------------------------------

_active = None


def get():
    return _active


def open_log(root=None, clock=None, log=None, flash=True, part=None):
    """Open the log on the eMMC (root), else the coredump partition, else RAM."""
    global _active
    store = None
    if root:
        try:
            store = FileStore(compat.join(root, FILE))
        except OSError:
            store = None
    if store is None and flash:
        p = part if part is not None else find_partition()
        if p is not None:
            try:
                store = PartStore(p)
            except OSError:
                store = None
    if store is None:
        store = MemStore()
    _active = CrashLog(store, clock=clock, log=log)
    return _active


def close():
    global _active
    _active = None


def record(kind, msg, tb=None, data=None):
    cl = _active
    if cl is None:
        return False
    try:
        return cl.record(kind, msg, tb, data)
    except Exception:       # the crash path must never raise
        return False


def _fallback_log():
    """The open log, else one on /sd (when mounted) or the coredump partition."""
    cl = _active
    if cl is None:
        root = "/sd" if compat.isdir("/sd/c706") else None
        cl = open_log(root)
    return cl


def record_exception(e, kind="exception", where=None):
    """For except branches (c706_boot): opens a log on /sd or flash if none is open."""
    try:
        cl = _fallback_log()
        return cl.record_exception(e, kind, where)
    except Exception:
        return False


def note_fallback(msg, panic=_READ):
    """c706_boot gives up on the app (crash loop) or powers off from the REPL:
    write `msg` as a note to the open log, else to /sd or the coredump
    partition, together with a panic record still waiting in RTC memory (RTC
    memory is lost at power-off; the next boot on the eMMC imports flash
    records). Never raises; True when the note was written."""
    try:
        cl = _fallback_log()
        if panic is _READ:
            panic = read_panic()
        if panic is not None:
            data = {}
            for k in panic:
                data[k] = panic[k]
            data["fw"] = firmware_id()
            if cl.record("panic", panic_message(panic), data=data, force=True) \
                    and cl.store.kind != "ram":
                clear_panic()
        return cl.record("note", msg, force=True)
    except Exception:
        return False


def _handler(loop, context):
    e = context.get("exception")
    fut = context.get("future")
    name = None
    if fut is not None:
        coro = getattr(fut, "coro", None) or getattr(fut, "get_coro", lambda: None)()
        name = getattr(coro, "__name__", None) or repr(coro)
    if e is not None:
        record("task", "task %s died: %r" % (name, e), tb=format_exc(e))
    else:
        record("task", "loop: %s" % context.get("message"))
    try:
        if compat.MICROPYTHON:
            loop.default_exception_handler(loop, context)
        else:
            loop.default_exception_handler(context)
    except Exception:
        print("task error:", context.get("message"), e)


def install(loop=None):
    """Record exceptions of tasks nobody awaits through the loop's handler."""
    import asyncio
    if loop is None:
        loop = asyncio.get_event_loop()
    loop.set_exception_handler(_handler)
    return loop


async def guard(coro, name):
    """Await coro; record an exception escaping it as a task death, then re-raise."""
    import asyncio
    try:
        return await coro
    except asyncio.CancelledError:
        raise
    except Exception as e:
        record("task", "task %s died: %r" % (name, e), tb=format_exc(e))
        raise
