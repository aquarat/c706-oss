# Map installer: Menu > Maps, cancel deletes partial files, "Finish later" and dropouts keep them

- Status: accepted
- Decided by: owner (the cancel rule, resumable downloads, storage shown before approval);
  agent (map installer session) for the rest
- Date: 2026-12-30

## Context

The owner: "a map install sub-menu on the device which allows connecting to a wifi network to
list and download maps from a cloudflare resource … allow the user to select packs to download
and visualise the storage usage if the download is approved"; "whatever downloader approach is
used it needs to be reliable and resumable (so there should be an option to cancel an in
flight download which then deletes the partial file downloads)"; "a user won't download maps
while cycling".

## Decision

- **Menu > Maps**, after Routes: Install or update maps, Installed maps (select one to delete
  it), Wi-Fi networks (the saved ones, Forget), Storage, and when there is something to resume
  or clear: Resume download, Partial downloads.
- **Flow:** the pack list joins the strongest saved network in range by itself (else asks for
  one: network list, password on the keyboard), gets the catalogue and shows the packs under
  their group headings with size, date and state. C or a tap ticks packs; "Download" opens the
  confirm screen with the storage bar (used now, this download, free after); Start opens the
  download screen. Leaving the pack list turns Wi-Fi off. The list ends with the map data
  notice from the catalogue's own fields ("© OpenStreetMap contributors").
- **The owner's cancel rule:** cancelling deletes the partial files of the batch (the file in
  flight and any part left by earlier dropouts of packs still to come). Packs of the batch
  that are complete stay installed, and so do complete files of the pack in flight.
- **Everything else keeps the partial file:** a dropout (retried by itself with back-off 1, 2,
  4, 8, 15, 30 s; given up after 8 attempts in a row without a byte), "Finish later", a ride
  starting, the battery falling below 10 % without a charger, a full disk, the menus closing
  after a UI restart, a power loss. The batch is kept in `c706/maps/queue.json` and Menu > Maps
  offers "Resume download".
- During a download A, B, C and the Cancel button all open the same choice: Keep downloading
  (preselected), Finish later, Cancel download. Nothing leaves the screen by accident.
- **Storage:** a download must fit beside the files it replaces (they go only when the new one
  is complete) with 32 MB left free for rides and logs; otherwise "Not enough storage: N
  short" and no Start.
- **Battery:** below 20 % without a confirmed supply the confirm screen asks for a charger and
  does not start; a running download stops below 10 %.
- **Screen:** the backlight dims 30 s after the last input during a download, also with the
  dim timeout switched off (`PowerPolicy.dim_hold`); the auto power-off timer is held off.
- **The map and elevation packs are closed while the pack list is up** (from its opening,
  not only during a download) and opened again when it is left, or right after a delete
  (`ui.pages.map.release_packs` / `reload_packs`, `Nav.dem_changed`), so the map shows new,
  updated and removed packs without a restart. If a pack cannot be opened, "Restart to load
  the maps?" is offered.
- A partial file is hashed again once before it is resumed after a restart, in 8 KB steps
  between frames; a resume within the same session keeps the running hash.

## Why

- Cancel means the rider no longer wants the batch: leaving 500 MB of it on the eMMC would be
  the surprise. A dropout or a flat battery is not a decision, so nothing is thrown away.
  "Finish later" covers the rider who has to leave.
- The storage check uses the worst case (old and new file side by side) because the swap
  happens only after the new file's hash is right; a failed update never costs the map that
  was there.
- The packs are closed for the whole session, not per file: FAT has no protection against
  replacing an open file, each open pack holds 8 KB of the internal RAM that Wi-Fi and TLS
  need (measured: 47 KB free with the station on instead of 31 KB), and the map page is not on
  screen meanwhile.

## Consequences

- An update of a 673 MB pack needs 673 MB free plus the reserve. Deleting the old pack first
  is the way out on a full device (the confirm screen says how much is short).
- Untested on hardware: a real download end to end (owner's check, with their Wi-Fi).
