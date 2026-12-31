# A destination's name is kept to 48 characters and 80 bytes

- Status: accepted
- Decided by: agent (review fixes, navigation), within decision 261230-135000-130
- Date: 2026-12-30

## Context

Decision 261230-135000-130 and link-protocol.md 3.10 keep 48 characters of a destination's
name. The link's smallest frame is 160 bytes, and `nav.status`, a `nav.recent` row and the
`nav` event carry the name. Forty-eight characters of three bytes each (Japanese, Chinese,
Korean) are 144 bytes: `nav.status` and `nav.recent` answered `too big` at that frame and the
event was not sent, against "at least one row per page" (review finding nav-7, reproduced).

## Decision

- A name is cut to **48 characters and 80 bytes of UTF-8**, whichever is less, at a
  character boundary (`compat.clip_text`): in `nav.goto` (the engine), in the navigation
  core (`guide.clip_name`, also for names read back from `nav.json`) and in the rows of
  `nav.recent`.
- 80 bytes hold 48 Latin letters, 40 characters of two bytes, 26 of three or 20 of four.
- With 80 bytes the largest reply that carries a name (a `nav.recent` row with 32-bit `id`,
  `t` and `next`) is 144 bytes: 16 to spare for a longer request id or a later field.

## Why

One limit where the name is stored keeps the screen, the recent list and the link saying the
same thing. Cutting only in the replies would have made the link's name differ from the one
on the screen; a larger smallest frame would break clients that negotiated 160.

## Consequences

- **`nav.goto` changes for names longer than 80 bytes:** the name that `nav.status`, the
  `nav` events and `nav.recent` give back is shorter than before for scripts of more than one
  byte per character. A client that matches the echoed name against what it sent has to
  compare the cut form, as it already had to for names over 48 characters.
- The title of the preview shows at most 26 CJK characters, which is more than its line
  holds.
- Also with this change, not a decision: `t` in a `nav.recent` row is 0 when the device's
  record is damaged (it answered `internal`, finding nav-11), and the unused `err` text
  "no pack" is gone from the code (it was never sent and never in the protocol's table).
