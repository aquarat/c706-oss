# The save note (0xFF06) stays in a partial part; a merged file has none

- Status: accepted
- Decided by: agent (ride-merge session); the owner's concern is import compatibility
- Date: 2026-12-30

## Context

Decision 261230-121500-120: a file that holds less than its ride says so itself, with one
message of the manufacturer-specific number 0xFF06 before its session. The history and the
phone link read `gaps` from it in the last bytes of the file. fitdecode accepts such a file;
import into Strava and Garmin Connect is untested. The question was whether a standard FIT
mechanism could carry the same fact, and what a merged file should carry.

## Decision

- **A merged file carries no private message.** The parts' save notes are dropped. What they
  said is in the file in standard form: the stretch without records lies between a timer
  `stop_all` and a timer `start`, the session's totals are worked out from the records that
  are there, and elapsed time minus timer time is the time not recorded
  (261230-135100-143). Its `gaps` is false.
- **A part that is not merged keeps its note**; that part of decision 261230-121500-120
  stands. The standard candidates were looked at:
  - *Timer events* say that the timer stood between two points of the record stream. In a
    partial part the missing stretch lies before the file's first record (the ride began in
    an earlier file, or without one), or what is missing is a lap or an event that could not
    be built. There is no stretch inside the file to bracket, and nothing in the last bytes
    for the history and the link to read.
  - *The session's own fields* could say it only by not matching the records (timer time
    against the number of records), which a reader learns by scanning the whole file. That
    scan is what the note saves, and the mismatch is the defect (01b), not a statement.
  - *Developer fields* are standard and could hold the two numbers. They need a
    `developer_data_id` and a `field_description` message and a session definition with the
    developer flag, which every reader of the session then has to step through: more that an
    importer can trip over than one message it is required to skip, and our tail readers
    (`fit.find_message`, `fit.retime`) would have to learn developer fields to find a
    session at all.
  - Message numbers 0xFF00 to 0xFFFE are reserved by the FIT profile for the manufacturer,
    and decoders skip numbers they do not know.
- **The way to a file without it is the merge**: it turns a partial part and its other part
  into one file with standard content only.

## Why

No standard field or event states "this file holds fewer records than its session describes"
where a reader of the file's end finds it. Replacing one skippable message by a different
session layout would add import risk to buy nothing the history or the link can read.

## Consequences

- A partial part with no other part to merge with (the first file never opened, or a lap that
  could not be written) keeps its note and its whole-ride totals. A rewrite of a single file
  ("make this part standard") is not built; the merge code could do it.
- Still untested: import of a partial part (with the note) and of a merged file into Strava
  and Garmin Connect. If an importer refuses the note, the next step is that single-file
  rewrite, not a private field elsewhere.
