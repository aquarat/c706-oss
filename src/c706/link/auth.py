# SPDX-License-Identifier: GPL-3.0-or-later
"""TCP session authentication: HMAC-SHA256 challenge-response and the key store.

Protocol: docs/design/link-protocol.md, section 5. Keys are 32 bytes,
kid = SHA-256(key)[:8]. Minted keys live in <root>/c706/config/link_keys.json
(hex, at most MAX_KEYS, oldest dropped), written atomically. The development
key is public and accepted only where the caller enables it (simulator, unix
port), never on a C706.
"""

import hashlib
import json

from c706 import compat

KEYS_FILE = "c706/config/link_keys.json"
MAX_KEYS = 4
LABEL_CLIENT = b"c706-link-v0 client\x00"
LABEL_DEVICE = b"c706-link-v0 device\x00"
DEV_KEY = hashlib.sha256(b"c706-link development key v0").digest()


def _hex(b):
    return "".join("%02x" % x for x in b)


def _unhex(s):
    return bytes(int(s[i:i + 2], 16) for i in range(0, len(s), 2))


def kid_of(key):
    return hashlib.sha256(key).digest()[:8]


def hmac_sha256(key, msg):
    """RFC 2104 HMAC with SHA-256 (MicroPython has no hmac module)."""
    if len(key) > 64:
        key = hashlib.sha256(key).digest()
    key = bytes(key) + b"\x00" * (64 - len(key))
    ipad = bytes(x ^ 0x36 for x in key)
    opad = bytes(x ^ 0x5C for x in key)
    inner = hashlib.sha256(ipad + bytes(msg)).digest()
    return hashlib.sha256(opad + inner).digest()


def client_mac(key, nonce, cnonce):
    return hmac_sha256(key, LABEL_CLIENT + bytes(nonce) + bytes(cnonce))


def device_mac(key, nonce, cnonce):
    return hmac_sha256(key, LABEL_DEVICE + bytes(nonce) + bytes(cnonce))


def equal(a, b):
    """Constant-time comparison of two byte strings."""
    if len(a) != len(b):
        return False
    r = 0
    for i in range(len(a)):
        r |= a[i] ^ b[i]
    return r == 0


def random_bytes(n):
    try:
        import os
        return os.urandom(n)
    except (ImportError, AttributeError, NotImplementedError):
        import random
        return bytes(random.getrandbits(8) for _ in range(n))


class KeyStore:
    """Minted keys. root None: RAM only (nothing persists)."""

    def __init__(self, root=None, dev_key=False):
        self.path = compat.join(root, KEYS_FILE) if root else None
        self.dev_key = dev_key
        self._keys = None

    def _load(self):
        if self._keys is not None:
            return self._keys
        keys = []
        text = compat.read_text(self.path) if self.path else None
        if text:
            try:
                doc = json.loads(text)
                for k in doc.get("keys", []):
                    key = _unhex(k["key"])
                    if len(key) == 32:
                        keys.append({"key": key, "name": k.get("name", ""), "t": k.get("t")})
            except (ValueError, KeyError, TypeError, AttributeError):
                keys = []
        self._keys = keys
        return keys

    def _save(self):
        if not self.path:
            return
        doc = {"v": 1, "keys": [{"kid": _hex(kid_of(k["key"])), "key": _hex(k["key"]),
                                 "name": k["name"], "t": k["t"]} for k in self._keys]}
        compat.makedirs(self.path.rsplit("/", 1)[0])
        compat.atomic_write(self.path, json.dumps(doc))

    def lookup(self, kid):
        kid = bytes(kid)
        if self.dev_key and kid == kid_of(DEV_KEY):
            return DEV_KEY
        for k in self._load():
            if kid_of(k["key"]) == kid:
                return k["key"]
        return None

    def mint(self, name="", t=None):
        keys = self._load()
        key = random_bytes(32)
        keys.append({"key": key, "name": name or "", "t": t})
        while len(keys) > MAX_KEYS:
            keys.pop(0)
        self._save()
        return kid_of(key), key

    def revoke(self, kid=None):
        keys = self._load()
        if kid is None:
            n = len(keys)
            self._keys = []
        else:
            kid = bytes(kid)
            self._keys = [k for k in keys if kid_of(k["key"]) != kid]
            n = len(keys) - len(self._keys)
        if n:
            self._save()
        return n

    def count(self):
        return len(self._load())
