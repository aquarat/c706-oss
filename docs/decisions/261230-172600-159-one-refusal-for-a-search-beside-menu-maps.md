# A route search beside Menu > Maps: one refusal, "Wi-Fi is on", link `err` `wifi`

- Status: accepted
- Decided by: agent (merge of the review fix branches `fix-review-nav` and `fix-review-net-ride`), within the owner's rule "no route search while the hotspot is on" and decision 261230-164500-153
- Date: 2026-12-30

## Context

The independent review of 2026-12-30 (docs/reviews/261230-fable-review.md, "Unconfirmed")
suspected that a route search and the map installer do not exclude each other. Two fix
sessions worked from the same commit and each closed it:

- `fix-review-nav`: `Guide._refused()` answers `wifi` while the Wi-Fi station is not off or a
  download job runs. Screen: "Wi-Fi is on" / "Leave Menu > Maps to find a route." Link: a new
  `err` value `wifi`, in link-protocol.md and with words in the iPhone app. It left the
  installer's side to the other session.
- `fix-review-net-ride`: `Guide._refused()` answers `maps` while `Installer.active()` (the
  pack list's session is open, or a download runs). Screen: "Maps are being installed" / "Try
  again when Menu > Maps is closed." Link: the existing `busy`. And the installer's side:
  `Installer.refusal()` and the deletion of a pack answer "A route is being found" / "Try
  again when it is done" while `Guide.job` is set (decision 261230-164500-153, one line of
  its decision and one of its consequences).

Merged as they were, a search beside the installer had two reasons with two texts and two
link values, and which one the rider saw depended on whether the station had come up yet.

## Decision

- **One reason, `wifi`,** for a search that is refused because of Menu > Maps: the station is
  not off (`app.station.state`), or `Installer.active()` is true (between the pack list's
  opening and its closing, and while a download job runs).
- **One text:** "Wi-Fi is on" / "Leave Menu > Maps to find a route."
- **One link value:** `err` `wifi` in the `failed` state. `busy` keeps its one meaning for
  `nav`: a route file is being converted.
- The `maps` entries of `guide.ERRORS` and `guide.LINK_ERR` are gone.
- **The installer's side is the net branch's, unchanged in its texts:** the pack list does
  not open and no pack is deleted while a search runs ("A route is being found" / "Try again
  when it is done").
- **"A search runs" is `Guide.searching()`:** a search that is wanted, or one whose thread
  has not come back. `fix-review-nav` made a cancel clear `Guide.job` at once while the
  thread reads its routing pack until its next slice (`Guide._thread`, finding nav-8); the
  net branch's test of `Guide.job` alone would have let the installer in during that time.

## Why

- `wifi` is already in link-protocol.md and the iPhone app has words for it ("The C706 is on
  Wi-Fi in its Maps menu. Leave Menu > Maps on the C706 to find a route."). `busy` on the
  phone says "The C706 is converting a route file", which is wrong for this case.
- "Leave Menu > Maps" is what the rider does in all three cases: leaving the pack list ends
  the session, stops a download (its part is kept) and switches the station off.
- "Maps are being installed" is not true of a rider who is choosing a network or reading the
  pack list.
- The wider condition is kept from both: the session covers the time before the station is
  up and after a join has failed; the station covers Wi-Fi that is on for any other reason.

## Consequences

- Changes one consequence of decision 261230-164500-153: a destination sent by the phone
  while Menu > Maps > Install is open fails with "Wi-Fi is on" and `err` `wifi`, not "Maps
  are being installed" and `busy`. Neither form was in a released build.
- No change to the link protocol beyond `wifi` (added the same day by `fix-review-nav`), and
  none to the iPhone app.
- Seen and not changed: the deletion of a pack asks for a running search when the row is
  tapped, not again when "Delete" is confirmed. A search that starts while the question is
  on the screen (a destination from the phone) is not seen. Installed maps holds no session,
  so the search is not refused either.
- Tests: `tests/test_fable_review_nav.py` (the station, a download and the open list refuse
  a search; a cancelled search keeps the installer out until its thread ends),
  `tests/test_fable_review_net.py` (both directions with the installer's own rule).
- Untested on the C706.
