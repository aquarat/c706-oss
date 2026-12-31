# Map downloads: the partial file is synced as it grows, HTTPS only, routing packs in c706/maps

- Status: accepted (the text and link value of a search refused beside Menu > Maps: 261230-172600-159)
- Decided by: owner (a download is reliable and resumable, a dropout or power loss keeps the
  partial file and a cancel deletes it; HTTPS only for packs; routing packs in `c706/maps`);
  agent (review fix session) for how
- Date: 2026-12-30

## Context

The independent review of 2026-12-30 (docs/reviews/261230-fable-review.md) found the map
installer breaking three of the owner's rules:

- net-1: a power loss or a power-off mid-download left a 0-byte partial file on FAT and its
  clusters allocated to nothing, up to 673 MB each time, against decision 261230-132800-136
  ("a power loss keeps the partial file");
- net-2: packs could be fetched over plain HTTP (an absolute `http://` address, an `http://`
  `base`, a redirect), against decision 261230-132600-134;
- net-7: the documents and the catalogue tool put routing packs in `c706/routing`, where the
  router does not look.

Three findings are recorded in one file because the review fix was given three record numbers
for three tracks.

## Decision

**The partial file is durable as it grows.**

- `RegionDownload.write()` syncs the file after its first chunk and then every 1 MB
  (`catalog.SYNC_BYTES`). On FatFs a flush writes the directory entry (size, first cluster)
  and FAT32's free count.
- `App.power_off()` stops a running download before the storage is unmounted: the file is
  synced and closed with every byte received.
- A resume starts at what the file holds: the size is read back from the storage after every
  attempt, and a part whose size is not what the job counted is hashed again.
- Cancel deletes the partial files also when it is pressed while the attempt that ends the
  batch is failing (net-4).
- Partial files that can never be resumed (no state, or a file the catalogue no longer lists)
  are deleted when the catalogue arrives.
- A cut inside the rename that installs a finished file can leave the pack and its `.part` as
  two names on one chain of clusters. Both are then removed together and the pack is fetched
  again: removing one alone would leave the other on freed clusters, and a pack is too large
  to copy apart at start-up as decision 261230-164500-154 does for rides.
- **No repair of the file system on the device.** FatFs cannot find or free clusters that
  belong to no file, nor recount FAT32's free count, and the firmware has no USB mass storage
  for a computer's check. The design avoids creating them instead. What a power cut can still
  leave is in docs/design/map-install.md, "Power loss": one cluster at a few sector writes in
  ten thousand, FAT32's free count up to 1 MB too high, and the rest of a chain when the cut
  falls inside the delete of a large file. A check that writes the allocation table from
  Python was not built: a mistake there costs rides, and it could not be tried on the unit.

**HTTPS only.** Nothing is requested from an address that is not `https://`: the catalogue's
own address, every file address the catalogue resolves to (absolute, or through `base`), and
every redirect. The catalogue is refused whole when it names one. The SHA-256 from the
catalogue no longer excuses a plain transfer. This replaces "allowed for hashed files" in the
client's tests and makes decision 134's "no plain fallback" true of the code.

- The exception that stays: one plain `GET /` to the catalogue's host for its `Date` header,
  only when the device has no time at all (or a time before the firmware existed, which a GNSS
  module without a fix or a drained RTC can give), and only after a handshake failed. The date
  goes to the TLS stack's clock and nowhere else; nothing else of the answer is used.
- Changed from decision 134: that date no longer sets the device's clock
  (`hal.clock.set_net`). A device without time takes the `Date` of the catalogue's HTTPS
  answer for that, so only an authenticated server sets it.
- The only switch for plain HTTP is `hal.net.plain_http`, which the C706's HAL does not have
  (the simulator sets it from `C706_SIM_PLAIN_HTTP=1`; the tests' local servers need it).

**Routing packs live in `c706/maps`,** beside the map packs, as `<id>.c7n`: the catalogue's
extra file has `"dir": "c706/maps"` (`mkcatalog.py scan --extra .c7n=routing:c706/maps`).
This corrects the example folder in decision 261230-132700-135, whose format is unchanged.

- The installer treats a `.c7n` beside a map pack as a file of that pack also when it was
  copied over USB, and finishes an interrupted swap of one.
- In `c706/maps` an extra file must be named `<region id>.<ext>`, with an extension other
  than `.c7m`, `.c7d` and `.json`: a catalogue cannot name the installer's records or another
  region's pack (the part of net-3 that was left open). No two files of a catalogue may go to
  one place on the device.
- A route search does not start while the installer's session is open, and the installer does
  not open (nor delete a pack) while a search runs.

**Sizes** in a catalogue are whole numbers of bytes, zero or more; at most 512 regions (net-6).

## Why

- 1 MB between syncs: a sync is three single-sector writes and one read on FAT32, against
  2,048 sectors of data; the network delivers 1 MB in 2.5 to 4.5 s by the figures measured on
  the C706, so the cost is well under 1 % and a power loss costs at most 1 MB of download.
- The first chunk is synced at once because until the directory entry names a first cluster,
  every cluster the file takes is lost by a cut.
- Refusing the whole catalogue for one plain address: the catalogue is the project's own; a
  plain address in it is a publishing mistake or an attack, and a pack list with entries
  silently missing would hide it.
- The clock floor instead of a wider plain-HTTP exception: "no time at all" stays the only
  case that asks port 80.

## Consequences

- Measured on the firmware's FatFs (unix port), FAT16 and FAT32, a power cut after each of 99
  chosen sector writes and after every sector write of a 5.2 MB transfer (10,423 cuts): the
  partial file has the size of its last sync, a new session resumes there, the finished pack
  holds exactly its own clusters; 4 of the 10,423 cuts leave one cluster lost, the rest none.
  Untested on the C706.
- A catalogue that worked over plain HTTP no longer does. The published one
  (`https://c706-packs.aquarat.co.uk/catalog.json`, relative addresses, `.c7n` files with
  `"dir": "c706/maps"` named `<id>.c7n`) is accepted unchanged.
- The simulator needs `C706_SIM_PLAIN_HTTP=1` for a plain local server.
- A destination sent by the phone while Menu > Maps > Install is open fails with "Maps are
  being installed" (link error `busy`).
