# iPhone media control via AMS and ANCS; no Bluetooth audio relay

- Status: accepted
- Decided by: owner (rides with an iPhone, 2026-12-27), agent (feasibility)
- Date: 2026-12-27

## Context

The owner floated using the C706 as a Bluetooth proxy: the phone streams music to the device,
the device relays it to headphones, and shows and controls the current track. Later: turn
prompts and radar alerts.

## Decision

- **No audio relay.** Streaming music needs Bluetooth Classic (A2DP sink towards the phone and
  A2DP source towards the headphones). The ESP32-S3 has Bluetooth LE only, and the nRF
  coprocessor is used for ANT+ (and is an nRF5x, which has no Classic radio either). LE Audio
  would need an LE Audio radio and LE Audio on both phone and headphones; not possible here.
- **Media control over BLE with Apple Media Service (AMS):** the device, paired with the iPhone,
  shows title, artist, playback state and position, and sends play/pause, next, previous and
  volume up/down. The music keeps playing from the phone straight to the headphones.
- **Notifications with ANCS** (calls, messages) come with the same pairing.
- **Audio cues** (turn prompts, radar warnings) use the C706's own ES8311 codec and speaker,
  once that is brought up.
- Radar alerts come from ANT+ radar (device type 40, e.g. Garmin Varia) through the nRF.

## Why

AMS and ANCS are built into iOS and need no companion app. They give the owner most of what the
proxy idea was for (seeing and controlling music while riding) on hardware that can do it.

## Consequences

The BLE stack runs a peripheral role (for the phone) beside the central role (for sensors).
AMS and ANCS require an encrypted, bonded link, so bonding keys must be stored persistently.
