# ANT+ is preferred to BLE between two sources of the same kind; one meter alone is unchanged

- Status: accepted (note, 2026-12-30: the owner's "Don't change the way the power meter behaves" quoted in Context was about negative power on the power bar only, not a rule for power meters: decision 261230-231200-184; the precedence here stands)
- Decided by: owner
- Date: 2026-12-30

## Context

Owner: "generally you can prefer ANT+ sensors over BLE. I will usually use ANT+ because it's
a broadcast and simpler protocol... but some sensors will only work over BLE."

Until now the arbiter (`c706.sensors.arbiter`) let whichever source had a channel first keep
it against another source of equal priority: a Quarq or a heart-rate strap heard over both
radios was read over the radio that connected first. Decision 261230-114800-122 made a
silent BLE sensor's assumed values give way to a source that measures; it did not rank two
sources that both measure. The owner's earlier rule "Don't change the way the power meter
behaves" stands for a single meter.

## Decision

- **Between two sources of the same kind for one telemetry channel, the ANT+ source is
  used.** It takes the channel from a BLE owner at once.
- **BLE is used when it is the only source, or when the ANT+ source has put nothing for 3 s**
  (the arbiter's hold: silent, out of range, switched off). It gives the channel back as soon
  as the ANT+ source is heard again.
- **The kind of source ranks before the radio.** A dedicated speed or cadence sensor
  (priority 2) beats a value derived by a power meter or reported by an e-bike (priority 1),
  whatever the radios. For `power` and `hr` every source is one kind: an ANT+ meter wins with
  any of its pages (their priorities only rank one meter's pages against each other).
- Two sources of the same kind and the same radio: the owner keeps the channel, as before.
- Assumed values of a silent BLE sensor (decision 122) are as before.
- **With one source for a channel nothing changes.**

## Why

- The owner's preference, and the reason given: an ANT+ sensor broadcasts whether or not
  anyone listens, so the unit taking it costs the sensor nothing, and it leaves the sensor's
  single BLE connection to a phone or the maker's app.
- A fixed rule ends the dependence on which radio connected first, which differed from ride
  to ride.
- Kind before radio keeps the existing meaning of the priorities: a cadence sensor measures
  cadence, a power meter derives it.

## Consequences

- This amends decision 261230-114800-122's consequence "with two it is the one that sends":
  with two meters that both send, `SensorManager.power_source()` (and so "Zero offset") is
  the ANT+ one. It also changes decision 261228-011036-19's case of an ANT+ and a BLE meter
  connected together: the ANT+ meter feeds `power` whenever it sends.
- When the ANT+ source drops for more than 3 s the value comes from BLE until ANT+ is heard,
  then from ANT+ again: one switch each way, no flip-flop while both send.
- **Proof that one meter is unchanged** (`tests/test_sensors_radio_pref.py`): 4,000 random
  puts of one source (every channel and priority, assumed values, gaps longer than the hold)
  through the arbiter and through its `accept()` as it was on d64a085, for an ANT+ and a BLE
  source and six seeds each, give the same results, the same telemetry puts at the same
  times and the same owners; the same with the real ANT+ power decoder (pages 0x10, 0x12,
  0x13, dropped events, a coast, 15 s out of range). The existing sensor tests pass
  unchanged.
- Untested on the C706 and with real sensors on both radios.
