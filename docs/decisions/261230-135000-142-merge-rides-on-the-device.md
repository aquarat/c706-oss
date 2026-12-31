# Parts of a ride stay separate files; the device merges them when asked

- Status: accepted
- Decided by: owner (parts as distinct files, a merge tool on the device); agent (ride-merge session) for where it is offered, the guard and the unreadable parts
- Date: 2026-12-30

## Context

A ride whose file has to be opened again (a storage fault mid-ride, a restart, a power cut and
the repair after it) ends up as two or more finished FIT files. The later file of a ride that
went on after a storage fault carries the whole ride's totals; the earlier one is recovered as
a ride of its own (external review 01b, 01c, left open by decision 261230-121500-120). The
alternative was one ride identity in the recorder: a second file that knows it belongs to the
first.

## Decision

- **The recorder is not changed** (owner: "If we store them as distinct files and then build a
  utility to merge them, then this is fine"). A file is written and finished as before; a part
  is a ride like any other until the rider merges it.
- **A merge tool on the device** (owner: "a tool on the device to merge the individual files
  into one large fit file"), in Menu > Rides. What it writes is in 261230-135100-143.
- **Where it is offered:**
  - On a ride's detail: "Merge with previous ride" and "Merge with next ride", for the ride
    next to it in the history when the two do not overlap and the gap between them is at most
    12 hours (`merge.OFFER_GAP_S`).
  - The detail says "Continues the previous ride" / "Continued in the next ride" when the files
    themselves show it: the later file's session began before that file did, inside the
    earlier one (`merge.linked`, read from the first 512 and last 4,096 bytes of each file).
    Such a pair is offered whatever the gap.
  - A prompt, "This ride is in 2 parts", when a ride is saved and the ride before it was cut
    off and recovered at this start, at most 12 hours earlier (`ride_merge.after_ride`). Not
    in the critical-battery shutdown and not at power-off.
  - A prompt, "A ride is in 2 parts", after the start-up repair when a recovered ride and the
    ride after it are two files of one ride (`ride_merge.after_repair`). The earlier file of a
    ride split by a storage fault is finished only by that repair, so this is the first moment
    both parts exist.
- **The guard.** Every path ends on one confirmation screen: each ride's start and recorded
  time, the gap between them, "More than an hour apart" when it is, then Merge or Cancel. The
  prompts open that screen; they do not start a merge. Rides that overlap in time are not
  offered and not merged.
- **More than two parts: by repeating.** The merged ride offers the next one. The merge itself
  takes any number of parts (`Merge(root, ids)`), and merging three in one go or in two steps
  gives the same records, laps, events and session (one rare order aside, 261230-135100-143).
- **Unreadable parts are listed.** The `<name>.fit.bad` files the repair keeps (a `.part` in
  which no message can be read) show as "Unreadable parts" above the rides when there are any:
  date and time from the name, size, delete after a confirmation. The Wi-Fi web app lists
  them under the rides with Download and Delete (`GET` / `DELETE /api/rides/<name>.fit.bad`).
  They are not offered over the phone link and cannot be merged.

## Why

- The owner chose the tool over the redesign: the recorder's write path was just reworked and
  tested (decisions 261230-121500-120 and -121), and a merge that runs afterwards cannot lose
  a ride that is being recorded.
- A fixed gap limit instead of a guess at intent: 12 hours covers one outing with a long stop
  and keeps yesterday's ride out of the list of offers. The files' own evidence overrides it.
- One confirmation with the facts, because a merge removes the parts: the rider sees which
  two rides and how far apart before anything is written.
- Repeating keeps the screens to one action per neighbour; selecting a run would need a new
  list mode for a case (three or more parts) that needs two faults in one ride.

## Consequences

- Until merged, a ride split by a storage fault is still two entries, the later one with the
  whole ride's totals and "Part of the ride is not in the file" (decision 261230-121500-120).
  After the merge it is one, with totals from its records (01b, 01c closed by the tool).
- A cut-off ride and the ride recorded after it are merged only if the rider says so: the
  device cannot know whether the second is the same outing.
- Opening a ride's detail reads the first and last bytes of up to three files (six small
  reads), and only when the history's summaries put a neighbour within 12 hours.
- Untested on the C706: every screen and the merge itself (host tests and the MicroPython
  unix port only).
