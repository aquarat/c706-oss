# Speaker driver: vendor pins, ES8311 clocked from BCLK, 16 kHz mono through machine.I2S, amplifier off when idle

- Status: accepted
- Decided by: agent (audio alerts session)
- Date: 2026-12-29

## Context

The speaker path was unknown. Analysis of the owner's vendor app image (C706_1.9_oversea
V1.967; [c706-audio.md](../research/c706-audio.md)) found the vendor's ESP-ADF board
configuration: I2S0 with the ESP as master, BCLK GPIO46, WS GPIO44, DOUT GPIO43, DIN GPIO45
(microphone), **no MCLK line** (the ES8311 takes its master clock from BCLK, pre-multiplier
x8), 48 kHz 16-bit, and the amplifier enable on GPIO8, active high, switched on with a
high-low-high pulse. MicroPython 1.29's ESP32 `machine.I2S` has no `mck` argument (the port
leaves MCLK unused) but supports asyncio streams. Nothing has been tested on the unit yet.

## Decision

- **Pins** in `c706.hal.device.AUDIO` (`{"i2s": 0, "sck": 46, "ws": 44, "sd": 43, "pa": 8,
  "rate": 16000}`), marked as from vendor firmware analysis, unverified. GPIO45 (the codec's
  output and the VDD_SPI strap) is never configured. Setting `AUDIO = None` removes
  `hal.audio`.
- **Codec as I2S slave, MCLK from SCLK** (reg 0x01 bit 7, reg 0x02 x8), as the vendor runs it:
  no firmware patch for an MCLK pin, and BCLK = 32 fs (16-bit mono sent in both slots) gives
  the 256 fs the codec's dividers assume at any sample rate. The register sequence follows the
  datasheet's map in the vendor's order (`c706.devices.es8311`, written from scratch).
- **16 kHz, 16-bit mono** instead of the vendor's 48 kHz: cues are tones below 3.2 kHz, so 16
  kHz carries them with a third of the memory, render time and DMA traffic.
- **`machine.I2S` in asyncio mode** (`asyncio.StreamWriter` over the I2S object, 2 KB of DMA
  buffers, 512-byte writes): playback never blocks the loop, and a pre-empted cue stops within
  one write plus the DMA tail (about 80 ms).
- **Power:** `hal.audio.open()` starts I2S (zeros clock the codec), sets up the codec muted at
  its lowest volume, applies the volume, unmutes, then switches the amplifier on with the
  vendor's pulse (interrupts off for the few microseconds) and sends 20 ms of silence before
  the first cue. `close()` mutes, switches the amplifier off, puts the codec in standby and
  releases I2S. The sound task closes the device 1.5 s after the last cue ended, and power-off
  closes it first.
- **GPIO43/44:** the HAL still drives them high before the panel starts (docs/hardware/c706.md;
  the vendor does the same on its variant flag); I2S takes them over
  when a sound plays and the pins stay with the I2S matrix setting afterwards.
- `hal.audio` is made after the touch controller has brought up I2C0 and only when the ES8311
  answers with its chip id (0x83 0x11); otherwise it is None and the app stays silent.

## Why

Following the vendor's clocking and order keeps the first test on hardware close to a
configuration known to work on this board. 16 kHz is enough for beeps. Opening per burst of
cues keeps the amplifier's idle draw and the I2S clocks off for nearly all of a ride.

## Consequences

- The first cue after a quiet spell starts about 25 ms late (set-up and 20 ms of silence).
- After the first sound, GPIO43/44 are no longer plain high outputs; if the panel ever needs
  them high after start-up, close() must restore them (no sign of that: c606-oss never drives
  them).
- Unverified: every pin, the amplifier pulse (a one-wire mode pulse of an unknown part; ours is
  a few microseconds low, the vendor's about 1), the volume levels, and that MicroPython's MONO
  format produces the two-slot 16-bit framing the codec's x8 multiplier needs. The on-device
  plan is in c706-audio.md.
