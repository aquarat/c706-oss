# TCP sessions authenticate with HMAC-SHA256; keys are minted over the bonded BLE link

- Status: accepted
- Decided by: agent (companion link builder session)
- Date: 2026-12-28

## Context

Over BLE the link is encrypted and bonded (numeric comparison on the C706's screen), so the
app needs no application-layer authentication there. TCP (simulator, later Wi-Fi) has no link
security. `companion-app.md` 5.2 proposed a key minted over BLE and an HMAC challenge.

## Decision

- `auth.mint` answers only on a BLE session that is encrypted **and** bonded: 32 random bytes
  (`os.urandom`), `kid = SHA-256(key)[:8]`. The device keeps at most 4 keys in
  `<root>/c706/config/link_keys.json` (hex, written atomically; the oldest is dropped);
  `auth.revoke` removes one or all.
- TCP: `auth.challenge` (16-byte nonce, single use) then `auth.prove {kid, cnonce, mac}` with
  `mac = HMAC-SHA256(key, "c706-link-v0 client\0" | nonce | cnonce)`; the device answers with
  the device-labelled MAC, so the client knows the device holds the key too. HMAC is written
  out over `hashlib.sha256` (MicroPython has no `hmac` module).
- A published development key (`SHA-256("c706-link development key v0")`) is accepted only
  where the caller enables it: the simulator's and the unix port's servers. The device's GATT
  setup creates the engine without it.

## Why

The phone already holds a bond, so minting over it costs the rider nothing and needs no code on
the screen. Mutual HMAC is enough for a LAN path with tens of bytes of code on the device.

## Consequences

- After authentication the TCP bytes are neither encrypted nor MACed: v0 assumes a trusted LAN
  or localhost. A Wi-Fi fast path in an untrusted network would need per-frame MACs or TLS.
- Keys sit in plain hex on the eMMC (as the BLE bond store does), because HMAC needs the key
  itself; anyone with the device's storage can read them.
- The app stores the key in its Keychain per device and must mint again after the rider
  clears keys (`auth.revoke`) or the device storage.
