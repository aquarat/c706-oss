# nRF link phases, validation and emulator follow stock N74 1.156

- Status: accepted
- Decided by: agent (nRF compatibility session)
- Date: 2026-12-28

## Context

The owner's C706 runs the stock nRF application N74 1.156. The ESP-side link
(`src/c706/devices/nrf.py`) and the simulator's nRF (`sim/nrf_emu.py`) were ported from
c606-oss and encode C606 behaviour: any `E2 02 ..` frame made the link alive (the C606's
type-05 `E2 02 01` ACK does not exist in N74), the identity was a three-byte tuple, F1 samples
had one minimum length, a gyro stream was assumed, keys were read from low bytes, the clock had
no set path, and the emulator sent zero padding, a synthetic ACK, reason 4 always, battery and
F0 every 300 ms, RTC at 5 Hz, a bundled 5 Hz sensor burst, and tore channels down only on the
first exchange. The companion spec (`docs/research/c706-companion-spec.md` §§1, 4-7, 9;
offline analysis of N74 1.142/1.156, 2026-12-28) gives the stock behaviour; none of it is
verified on this unit's wire.

## Decision

- Model link phases unknown → app → reason → guard → ready, plus loader. Only a reason reply in
  exact stock form (`E2 02 00 00 FF <4|5|6 LE16> FF`, type 04) counts; identity and F0 are
  validated separately and accepted in any order. The 8 s ANT guard restarts at every
  accepted reason; `ready()` is the ANT manager's gate.
- The handshake is bounded (16 tries, about 100 s), never repeats once a reason was accepted,
  and skips retries while ANT traffic shows active links, because every power-on exchange
  closes the nRF's radios. A reason we did not ask for (more than 3 s after our request) is a
  peer restart: pending clock sets and key hold state are invalidated and restart handlers run.
- A loader indication (mode 0) suspends all application traffic except the mode query and logs
  a diagnostic. No update path exists in the runtime.
- Sensor frames are validated by subtype and exact length; raw values are kept (magnetometer
  axes and OTP apart, accelerometer counts), converted values are flagged unverified, the gyro
  is unavailable and never synthesised.
- Keys use the full LE16 key and event (event − 0x8000). Existing key handlers get a double
  click as two clicks so c706.input keeps working; raw handlers and a once-per-hold handler are
  available.
- The emulator defaults to profile 1.156 in power state 5 (reason 6) and keeps 1.142 as a
  profile; C606-only behaviour (5 s kill rule, periodic status) remains as options.

## Why

Treating a C606 ACK or a late sensor frame as proof of a fresh exchange, or repeating the
exchange while links are open, tears down ANT/BLE links on the C706; misread F1 lengths and a
synthetic gyro put wrong numbers into telemetry. Validating each page separately keeps a lost
or reordered reply from blocking the link without letting malformed frames through.

## Consequences

- Code that made a test link alive with the C606 ACK must feed `nrf.reason_frame()`.
- The emulator's identity is 1.156 (`fw` tuple (0, 56, 11)); diagnostics that format `link.fw`
  should use `link.identity["version"]`. Battery reports come once a second.
- Key holds start at ~1.26 s in the emulator (was 0.5 s); scripted long presses need ≥ 1.3 s.
- Hardware verification is still required for every wire detail (docs/hardware/c706.md).
