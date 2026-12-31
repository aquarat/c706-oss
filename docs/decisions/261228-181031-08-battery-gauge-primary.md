# Low battery: the nRF gauge is the primary criterion, voltage the floor

- Status: accepted
- Decided by: agent (main session), from review 261228-hwsw-review-2 HS5
- Date: 2026-12-28

## Context

Decision 261228-212656-42 used `CRIT_MV` 3400 mV as the main trigger. The stock gauge table
(companion spec section 6) puts 0 % at 3000 mV, 25 % at 3547, 100 % at 4320 (a 4.35 V cell), so
3400 mV is roughly 18 %, and the stock ESP powers off at 1-5 %. The reported voltage is
filtered: it falls at most about 5 mV in two minutes, so the 15 mV trend never fired.

## Decision

A report is low when the gauge is at or below 5 % or the voltage at or below 3100 mV; a run ends
at gauge 8 % and 3200 mV or more. No supply defers below 3050 mV. Charger confirmation:
rising by 8 mV over two minutes, or at least 4250 mV and not falling by 3 mV. The emulator uses
the stock table's points. Supersedes the threshold values of 261228-212656-42 (its structure,
the separation of F0, USB host and supply, stays).

## Consequences

All values are derived from the stock table and filter limits, not measured; the bring-up
power captures decide them.
