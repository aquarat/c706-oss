# Phone pairing: LE Secure Connections, bonding, DisplayOnly passkey, only in a pairing window

- Status: accepted
- Decided by: agent (phone link builder session)
- Date: 2026-12-28

## Context

AMS (and ANCS later) need an encrypted, bonded link with the iPhone (261227-224543-05). The
C706 has a screen and five keys. The choice was between Just Works (no MITM protection) and
a passkey shown on the C706 (IO capability DisplayOnly, MITM). Earlier notes
(companion-app.md, 261227-225652-01, 261228-132924-33) assumed numeric comparison
(DisplayYesNo), which is also MITM-protected.

## Decision

- `configure_security(bond=True, le_secure=True, mitm=True, io=IO_DISPLAY_ONLY)`: with the
  iPhone (KeyboardDisplay) this is LE Secure Connections passkey entry. The C706 draws a fresh
  random six-digit passkey (`os.urandom`) for each pairing and shows it large; the rider types
  it on the iPhone.
- New bonds are accepted only while Menu > Phone > Pair phone is open (2 minutes). Outside it
  a pairing request gets no passkey, the link is dropped and a banner says where to start
  pairing. Restoring encryption with existing keys needs no window.

## Why

- Just Works lets anything in range during the window bond silently and then control the
  music and, with ANCS, read the rider's notifications. MITM protection costs one step.
- Passkey entry needs no input on the C706: nothing to confirm with a key or a touch (gloves,
  touch lock), and a habitual "yes" cannot accept someone else's pairing, as a quick press of
  C could with numeric comparison. iOS shows its standard code prompt.
- Both give an authenticated LTK, so what the link protocol relies on (encrypted and bonded,
  261228-132924-33) holds either way; only the wording "numeric comparison" in those notes is
  out of date.

## Consequences

- The pairing screen (c706.phone.menu.PairScreen) shows the passkey; the rider has 60 s to
  type it.
- A rider who forgets the C706 only on the iPhone sees "Phone pairing refused" until they use
  Pair phone; MicroPython's binding then replaces our old keys (repeat pairing).
- Untested on hardware: iOS's prompt with a DisplayOnly accessory, and the passkey action
  tuples of the real binding.
