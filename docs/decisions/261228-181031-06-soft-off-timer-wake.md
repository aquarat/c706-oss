# Soft off: if the power stays on after a power-off, deep sleep with a timer wake

- Status: accepted
- Decided by: agent (main session), from reviews 261228-reliability-review-2 R3 and
  261228-first-flash-review-2 F2
- Date: 2026-12-28

## Context

The power-off frame to the stock nRF is from the C606 and the companion spec, not from this unit.
If the nRF ignores it, the ESP sat in the REPL feeding the watchdog until the cell was empty
(R3); the crash-loop fallback's deep sleep without a wake source left the USB port gone and
esptool unable to connect until the nRF power-cycled the ESP (F2).

## Decision

After the app powers off (`device_main()` returns "off"), c706_boot waits 30 s in the REPL. If the
ESP still runs and no USB host is connected, it sends the power-off frame again and deep-sleeps
for 60 s with an "off" flag in RTC memory (a real power cut clears it). Each wake listens 1.5 s:
a USB host keeps the REPL up (and the countdown restarts when it goes), key A on the nRF link
(click or hold) starts the app, anything else repeats the frame and sleeps again. The crash-loop
power-off uses the same path.

## Consequences

- A unit whose nRF ignores the power-off costs about 1-2 mA instead of about 40 mA, and is never
  more than a minute away from USB or key A. Pressing A to start it can take up to a minute in
  that case; whether the frame works is a first-trial check.
- Nothing is sent to the nRF during the 1.5 s listen.
