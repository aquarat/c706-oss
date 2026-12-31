# On the phone a merged ride replaces its parts in the lists; the parts' files are kept; "Saved with gaps"

- Status: accepted
- Decided by: agent (iOS destinations, branch `ios-destinations`), following link-protocol.md
  3.5 "Merged rides" (261230-135000-142, 261230-135100-143) and 261230-121500-120
- Date: 2026-12-30

## Context

A ride merged on the device arrives as a new, unsynced ride whose row names its `parts`; the
device leaves it to the client what happens to copies of the parts. A row or `ride_saved`
event with `gaps` marks a file that holds less than its ride. The phone keeps rides in its
own store, and copies them for the rider into the Files app and a picked folder
(261229-175639-90, -91).

## Decision

- **Rides tab:** the parts this phone holds are marked `mergedInto` and no longer listed;
  the merged ride shows "Merged from N rides" and lists its parts on its own screen, each
  with "Save or share". **The parts' files stay in the app's store:** the phone deletes no
  ride data it downloaded.
- **Files copy and picked folder:** a part is no longer copied, and once the merged ride's
  copy is in the folder the part's copy is removed, but only a copy this app made that still
  has the ride's bytes. A file the rider changed, renamed or moved is left alone.
- **An interrupted download of a part** is dropped: the device no longer has the ride.
- **`gaps`** is kept on the ride (`RideRecord.gaps`) and shown as "Saved with gaps" in the
  list and with one explaining sentence on the ride's screen. The ride is otherwise handled
  like any other.
- **Strava is not built for this** (the client is deferred, 261228-181031-09): the rule
  "a merged-away part is not uploaded; before a merged ride goes up, check whether a part
  was uploaded already and ask" is a comment in `UploadQueue.pass()`.
- The new keys of the index (`gaps`, `parts`, `mergedInto`) are optional, so an index
  written by an earlier build still reads.

## Why

Hiding and keeping is reversible; deleting downloaded rides is not. The folders are the
rider's view of the rides, so there the merged ride takes the parts' place, and comparing
bytes makes sure only the app's own untouched copy goes.

## Consequences

- A build with Strava credentials would upload a merged ride although a part is on Strava
  already, until the rule is built.
- `parts` is read at the sync that brings the merged ride (the device loses the key when
  its index is rebuilt): a phone that first syncs after such a rebuild keeps showing the
  parts it holds beside the merged ride.
