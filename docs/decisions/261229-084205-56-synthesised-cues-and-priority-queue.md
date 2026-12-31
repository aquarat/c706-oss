# Sound cues synthesised once into PSRAM; a small priority queue where radar cuts in

- Status: accepted
- Decided by: agent (audio alerts session)
- Date: 2026-12-29

## Context

Cues must be short, distinct, cheap to make, never stall the UI or radio tasks, and a radar
warning must not wait behind a lap beep. The vendor plays WAV and MP3 prompts from the eMMC
(`/AUDIO/`), which needs a decoder and files we do not ship.

## Decision

- **Cues are note lists** (`c706.sound.cues.CUES`: frequency, length, gap, level, decay) in two
  timbres: a sine for soft cues and a sine plus a third harmonic ("bright") for warnings, which
  sounds louder on a small speaker at the same peak. Patterns: rising for start / resume,
  falling for pause / end, a double for laps, an urgent rising triplet for a vehicle, higher and
  quicker for a fast one, a soft chime for clear, tick-tick-tone (low left, high right) for turns,
  a fanfare for the end of a route, a slow low rise and a high-low-high for climbs, two soft low
  notes for reminders. The table is in [audio.md](../design/audio.md). Every cue is at most
  600 ms; radar cues at most 400 ms.
- **Synthesis** (`c706.sound.synth`): integer-only, a 256-entry wavetable read by a 24-bit
  phase accumulator, 4 ms attack and 12 ms release ramps (no clicks), peaks at -2 dBFS. Each
  cue is rendered once, on first use, into a 96 KB pool outside the GC heap
  (`c706.maps.arena.buffer`, PSRAM on the device; about 3 s of cues), yielding to the loop
  every 256 samples. When a new cue does not fit, the pool is emptied and refilled on use.
  The volume is applied in the codec, so a rendered cue serves every volume.
- **Queue** (`c706.sound.Sound`): at most four waiting cues, highest priority first (radar >
  warnings > information > key clicks), oldest first within a priority; a waiting cue older than
  3 s is dropped; the same cue is never queued twice, and a vehicle cue and the clear chime
  replace each other. A cue with a higher priority than the one playing cuts it short. Key
  clicks never wait.
- **Task:** `audio`, supervised like the others (c706.main); it sleeps on an `asyncio.Event`
  while the device is closed.

## Why

A handful of notes per cue costs nothing to store and is easy to tune; rendering once keeps
the per-sample Python loop off the hot path (measured on the MicroPython unix port: 352 bytes
allocated to render 8.3 KB of PCM, 32 bytes for a muted cue). Pre-emption by priority is what
riders expect from radar units, and dropping stale cues avoids a beep that no longer matches
what is on screen.

## Consequences

- The first time a cue plays it is rendered (about 300 ms of samples; time on the ESP32
  unmeasured), so its start can lag slightly; later plays come from the pool.
- The simulator's `SimAudio` records each cue (name, samples, volume, completed) and can write
  WAV files (`python -m sim.run --wav DIR`) to listen to the cues on a computer.
