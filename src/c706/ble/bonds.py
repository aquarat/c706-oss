# SPDX-License-Identifier: GPL-3.0-or-later
"""Bond keys in internal flash (docs/design/ble.md, "Bonding";
decision 261228-133018-31).

NimBLE asks for and hands over its keys through _IRQ_GET_SECRET /
_IRQ_SET_SECRET; c706.ble.central.SecretStore keeps them in RAM and the pump
task saves them. BondStore is a SecretStore whose save() goes to internal
flash instead of the eMMC, which may be absent or swapped:

  - on the C706: the ESP32's `nvs` partition through esp32.NVS (namespace
    "c706ble", one blob). NVS writes a new copy of the entry before it erases
    the old one, so a power cut leaves the old or the new blob, never half
    of one (atomic per key);
  - elsewhere (simulator, tests): one JSON file written with
    compat.atomic_write (temp file + rename) in the HAL's `flash_root`.

The document also keeps what the phone link needs across reboots: the
phones bonded through "Pair phone" (address, name), the signature of our
GATT table (Service Changed) and the phones that still have to be told
about a changed table.

    store = BondStore(kv)            kv: NvsKV, FileKV or None (RAM only)
    store.phones -> [{"addr": "aa:bb:..", "name": str}]
    store.add_phone(addr, name)      store.forget_phones(keep=())
    store.has_peer(addr)             keys held for this identity address
    store.gatt / store.sc_pending    table signature, [addr] still to notify
"""

import json

from c706 import compat
from c706.ble import adv as advmod
from c706.ble.central import SecretStore

try:
    import binascii
except ImportError:      # pragma: no cover
    import ubinascii as binascii

NVS_NAMESPACE = "c706ble"
NVS_KEY = "bonds"
BLOB_MAX = 4096          # bytes read back from NVS (4 phones use about 2 KB)
MAX_PHONES = 4
SEC_OUR = 1              # BLE_STORE_OBJ_TYPE_OUR_SEC
SEC_PEER = 2             # BLE_STORE_OBJ_TYPE_PEER_SEC
FILE_NAME = "ble_bonds.json"


class NvsKV:
    """One blob in the ESP32's NVS partition (esp32.NVS)."""

    def __init__(self, namespace=NVS_NAMESPACE, key=NVS_KEY, nvs=None):
        if nvs is None:
            import esp32
            nvs = esp32.NVS(namespace)
        self.nvs = nvs
        self.key = key
        self.where = "nvs:" + namespace

    def read(self):
        buf = bytearray(BLOB_MAX)
        try:
            n = self.nvs.get_blob(self.key, buf)
        except OSError:
            return None
        return bytes(buf[:n]).decode()

    def write(self, text):
        data = text.encode()
        if len(data) > BLOB_MAX:
            raise OSError(27)            # EFBIG
        self.nvs.set_blob(self.key, data)
        self.nvs.commit()

    def erase(self):
        try:
            self.nvs.erase_key(self.key)
            self.nvs.commit()
        except OSError:
            pass


class FileKV:
    """The same document as a file (simulator and host tests)."""

    def __init__(self, path):
        self.path = path
        self.where = path

    def read(self):
        return compat.read_text(self.path)

    def write(self, text):
        d = self.path.rsplit("/", 1)[0] if "/" in self.path else ""
        if d:
            compat.makedirs(d)
        compat.atomic_write(self.path, text)

    def erase(self):
        try:
            compat.remove(self.path)
        except OSError:
            pass


def open_kv(hal=None, log=None):
    """Internal flash for this HAL: NVS on the C706, a file under
    hal.flash_root in the simulator, None (RAM only) otherwise."""
    try:
        import esp32
        if hasattr(esp32, "NVS"):
            return NvsKV()
    except (ImportError, OSError) as e:
        if log is not None and not isinstance(e, ImportError):
            log("bonds: NVS unavailable: %r" % (e,))
    root = getattr(hal, "flash_root", None) if hal is not None else None
    if root:
        return FileKV(compat.join(root, FILE_NAME))
    return None


def _addr_in(addr, key):
    a = bytes(addr)
    ra = bytes(a[5 - i] for i in range(6))
    k = bytes(key)
    return a in k or ra in k


class BondStore(SecretStore):
    """SecretStore saved to internal flash, with the phone records."""

    def __init__(self, kv=None):
        self.kv = kv
        self.phones = []
        self.gatt = None
        self.sc_pending = []
        self.migrated = False
        self.save_errors = 0
        SecretStore.__init__(self, None)      # calls self.load()

    # ---- persistence ----------------------------------------------------

    def load(self):
        if getattr(self, "kv", None) is None:
            return
        text = self.kv.read()
        if not text:
            return
        try:
            doc = json.loads(text)
            items = []
            for t, k, v in doc.get("secrets", []):
                items.append([int(t), binascii.unhexlify(k), binascii.unhexlify(v)])
            self.items = items
            ph = doc.get("phones", [])
            self.phones = [p for p in ph if isinstance(p, dict) and isinstance(p.get("addr"), str)]
            self.gatt = doc.get("gatt")
            self.sc_pending = [a for a in doc.get("sc_pending", []) if isinstance(a, str)]
            self.migrated = bool(doc.get("migrated"))
        except (ValueError, TypeError, AttributeError, KeyError):
            self.items = []
            self.phones = []

    def document(self):
        return {"version": 1, "migrated": self.migrated, "gatt": self.gatt,
                "sc_pending": self.sc_pending, "phones": self.phones,
                "secrets": [[t, binascii.hexlify(k).decode(), binascii.hexlify(v).decode()]
                            for t, k, v in self.items]}

    def save(self):
        self.dirty = False
        if self.kv is None:
            return False
        try:
            self.kv.write(json.dumps(self.document()))
        except OSError:
            self.save_errors += 1
            return False
        return True

    def migrate_from(self, old):
        """Take the keys of the eMMC store (c706.hal.device.make_ble's
        ble_secrets.json) once, then blank that file so a forgotten bond
        cannot come back from it."""
        if self.migrated:
            return 0
        n = 0
        if old is not None:
            for t, k, v in old.items:
                if self.get(t, 0, k) is None:
                    self.items.append([t, bytes(k), bytes(v)])
                    n += 1
            if old.items and getattr(old, "path", None):
                old.items = []
                old.save()
        self.migrated = True
        self.dirty = True
        return n

    # ---- phones ---------------------------------------------------------

    def has_peer(self, addr):
        for t, k, v in self.items:
            if t == SEC_PEER and _addr_in(addr, k):
                return True
        return False

    def peer_addrs(self):
        """Identity addresses ("aa:bb:..") we hold peer keys for."""
        out = []
        for t, k, v in self.items:
            if t == SEC_PEER and len(k) >= 7:
                le = bytes(k[1:7])
                a = advmod.addr_str(bytes(le[5 - i] for i in range(6)))
                if a not in out:
                    out.append(a)
        return out

    def phone(self, addr):
        for p in self.phones:
            if p["addr"] == addr:
                return p
        return None

    def add_phone(self, addr, name=None):
        p = self.phone(addr)
        if p is None:
            p = {"addr": addr, "name": name or ""}
            self.phones.append(p)
            while len(self.phones) > MAX_PHONES:
                old = self.phones.pop(0)
                self.forget(advmod.addr_bytes(old["addr"]))
        elif name:
            p["name"] = name
        self.dirty = True
        return p

    def forget_phones(self, keep=()):
        """Drop the phone records and every bond key whose address is not in
        `keep` (addresses of paired sensors, "aa:bb:.."). Returns the number of
        keys removed. Keys of a phone that bonded under a resolvable address
        go too, which a per-address forget would miss."""
        keep_b = [advmod.addr_bytes(a) for a in keep]
        out = []
        n = 0
        for e in self.items:
            kept = False
            for a in keep_b:
                if _addr_in(a, e[1]):
                    kept = True
            if kept:
                out.append(e)
            else:
                n += 1
        self.items = out
        self.phones = []
        self.sc_pending = []
        self.dirty = True
        return n
