# SRAM AXS gears, batteries and buttons over ANT+ shifting (device type 34)

- Status: accepted
- Decided by: agent (SRAM AXS / Quarq implementation session)
- Date: 2026-12-28

## Context

The owner rides SRAM AXS and uses the extra AXS buttons to change pages on their current
computer. A head unit can reach AXS over ANT+ (shifting profile, device type 34) or over BLE.
Research (docs/research/sram-axs-quarq.md): SRAM's own pairing guide pairs head units to the
rear derailleur as an ANT+ shifting sensor; Wahoo and COROS document mapping AXS buttons to
"ANT+ Function 1/2/3" in the SRAM AXS app; Garmin added AXS button control after the ANT+
Shifting Rev 2 profile (May 2024) introduced function-set events (page 2). Nothing ties AXS to
the ANT+ Controls profile (type 16), in which the head unit would have to be the channel master,
something the vendor nRF firmware is not known to offer. Over BLE, gears need an encrypted
proprietary bond (reverse-engineered by others, needs the derailleur's button held) and
buttons do not go over BLE at all.

## Decision

- Read AXS on the existing ANT+ type-34 channel: page 1 gears, page 2 function-set events as
  remote buttons ("axs:f<n>", press single / double / long), page 3 function-set config,
  page 5 API level, pages 0x4E/0x4F/0x52 per component; ask each component for its battery
  with common page 70.
- No ANT+ Controls (type 16) channel and no BLE link to AXS. BLE adverts of AXS components
  are parsed passively for battery only (c706.ble.axs_adv), for later use.
- The page 2 layout is not confirmed by a capture of a real groupset; it lives in one table
  in c706/devices/axs.py, and the firmware can log raw pages (menu "Record ANT+ pages") and
  show every event live (menu "Learn a button") to confirm or correct it on the owner's bike.

## Consequences

- One paired sensor gives gears, batteries and buttons; nothing new is needed in the nRF.
- The owner must assign the AXS buttons to "ANT+ Function n" in the SRAM AXS app (as for a
  Wahoo or Garmin), and the groupset firmware must support Rev 2 (2024 or later).
- If the capture shows that the vendor nRF does not forward page 2, or SRAM sends buttons
  another way, only the decoder table changes; controls and menus stay.
