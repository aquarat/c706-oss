# `route.job` reports the session's own upload once it has committed one

- Status: accepted
- Decided by: agent (xfail clean-up session; the owner approved fixing the leftover review
  findings and may overrule this)
- Date: 2026-12-30

## Context

External review 261230, finding 31d. `route.job` answered with the device's latest
conversion from any source (link-protocol.md 3.9). A link upload that failed to convert,
followed by a Wi-Fi upload whose conversion started before the client's next `route.job`,
was reported to the link client as the Wi-Fi file's `done`: the phone showed its route as
sent when it was not on the device.

## Decision

- A link session remembers the import job of its last `route.commit`. **`route.job` in that
  session answers with that job** (`converting` while it runs or waits in the import queue,
  then `done` or `failed`) until the session commits another upload.
- A session that has not committed an upload gets the device's latest conversion, as
  before (a client that connects while a USB or Wi-Fi import runs can still show it).
- The request and the answer's fields are unchanged.

## Why

- The client polls `route.job` right after its own `route.commit` to learn what became of
  that file; any other answer is a wrong answer for it. The job object already exists
  (the engine makes it for the import queue), so keeping it in the session costs one field.
- Keeping the old answer for a session without an upload leaves the iOS app's and
  `tools/c706sync.py`'s other uses alone.

## Consequences

- The iOS app and `tools/c706sync.py` need no change: both poll after `route.commit` until
  the state is not `converting`.
- A dropped link loses the session's job; a new session's `route.job` is the device's latest
  conversion, as before (the phone then finds the route by `route.list`, or `route.put`
  answers `route` for a file already there).
- An upload queued behind another conversion reports `converting` with `pct` 0 until its
  turn (before, the client saw the other file's progress under the other file's name).
- Test: finding 31d's test in `tests/test_triage_maps_link.py`.
