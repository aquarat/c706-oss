# Map installer (Menu > Maps)

The C706 joins a Wi-Fi network, gets the catalogue of packs from the project's Cloudflare R2
bucket, lets the rider tick countries, shows what the download does to the storage, and
downloads them: resumable, checked, and cancellable. It also updates and deletes installed
packs. Decisions: 261230-132500-133 (station mode, saved networks, not during a ride),
261230-132600-134 (HTTPS), 261230-132700-135 (the catalogue's multi-file entries),
261230-132800-136 (the flow and the cancel rule), 261230-132900-137 (the keyboard),
261230-133000-138 (packs every six months, the catalogue address), 261230-164500-153 (the
partial file made durable, HTTPS only, routing packs in `c706/maps`), 261230-201000-171 (the
postcode file as an extra file with a version of its own), 261230-204700-167 (the strongest
access point of a name), 261230-204800-168 (the TCP window; Bluetooth stays on),
261230-204900-169 (whole-sector writes, the flow record).

Status: built and tested in the simulator, on CPython and under the MicroPython unix port
(installer and client against a local HTTPS server with faults; the screens pixel for pixel).
On the C706 (verified on hardware 2026-12-30, "On the device" below): the screens draw, the
station starts in the running app, a scan finds networks, an HTTPS download over the device's
loopback interface runs while the app draws, and the memory and speed figures. The
catalogue and the first packs are on the real host since 2026-12-30, and the installer has
listed them and installed the smallest entry from it on the development machine, under the
MicroPython unix port and CPython ("The first packs on the host").
**On the owner's network** (verified on hardware 2026-12-30, "Speed on a real network"): the
owner joined their Wi-Fi with the on-screen keyboard and downloaded at 9 KB/s; the cause was
the access point the unit had joined, and with the changes of that section the installer's
own job runs at about 300 KB/s in the app. Real downloads from the pack host over HTTPS,
their cancel (no partial file left), "Finish later" with "Resume download" and the saved
network joining by itself have run on the unit. **Still untested on the C706:** a whole
pack installed from the host and shown by the map, a resume after a power-off or a
dropout, and the review's power-loss behaviour (tested on the unix port's FatFs and
mbedtls).

| | | | |
|---|---|---|---|
| ![](../../tests/golden/ui/maps_menu.png) | ![](../../tests/golden/ui/maps_list_day.png) | ![](../../tests/golden/ui/maps_confirm.png) | ![](../../tests/golden/ui/maps_download.png) |
| Menu > Maps | the pack list | confirm: the storage bar | downloading |
| ![](../../tests/golden/ui/wifi_networks.png) | ![](../../tests/golden/ui/keyboard_night.png) | ![](../../tests/golden/ui/maps_download_stop.png) | ![](../../tests/golden/ui/maps_installed.png) |
| networks in range | the password | A, B, C or Cancel | installed packs |

Other goldens: `maps_list_night`, `maps_list_button`, `maps_list_need_wifi`, `maps_list_error`,
`maps_confirm_no_room`, `maps_confirm_battery`, `maps_download_retry`, `maps_download_stopped`,
`maps_download_signal`, `maps_download_signal_weak`,
`maps_delete_confirm`, `keyboard_day`, `keyboard_caps`, `keyboard_symbols_keys`,
`keyboard_finger_down`.

## Using it

1. Menu > Maps > Install or update maps. The first time: "Choose a Wi-Fi network", pick one,
   type its password. The network is saved; next time the C706 joins it by itself.
2. The list shows every pack under its region with its size, date and state: nothing, a tick
   and "Installed", "Update", or the percentage already downloaded. Tick packs (C, or a tap).
   The list ends with the map data notice from the catalogue's fields ("© OpenStreetMap
   contributors", shown as the map page's menu shows it; Menu > About names the licence with
   the notices of the installed packs, decision 261229-150617-64).
3. "Download N packs" opens the confirm screen: the packs, the storage bar (used now, this
   download, free after). Start.
4. The download screen shows the whole batch (bytes, percent, speed, time left) and a row per
   pack. A, B, C or the Cancel button ask: Keep downloading, Finish later (the part stays),
   Cancel download (the part is deleted). A lost connection is retried by itself.
5. "Maps installed". Leaving the list turns Wi-Fi off and the map shows the new packs,
   without a restart.

Menu > Maps also has Installed maps (select one to delete it), Wi-Fi networks (select one to
forget it), Storage, and when a batch did not finish "Resume download" and "Partial downloads"
(select to delete them).

## Pieces

| piece | file |
|---|---|
| station calls of `hal.net` | `src/c706/hal/net.py` (C706), `sim/hal_sim.py` `SimNet` |
| joining, saved networks | `src/c706/wifi/station.py` |
| HTTP(S) client | `src/c706/wifi/client.py`, roots in `src/c706/wifi/certs.py` (from `tools/mkcerts.py`) |
| catalogue, `RegionDownload` | `src/c706/maps/catalog.py` |
| entries, storage sums, the download job, the session | `src/c706/maps/install.py` |
| text entry with the keyboard | `src/c706/ui/keyboard.py` |
| network list, saved networks | `src/c706/ui/wifi_menu.py` |
| Menu > Maps and the installer's screens | `src/c706/ui/map_install.py` |
| catalogue generator | `tools/mappack/mkcatalog.py scan` |
| measurements on the device | `tools/net_bench.py`, `tools/map_install_check.py`, `tools/download_bench.py` (the joined network) |

Hooks in shared files: `ui/settings.py` (the "Maps" row after Routes), `config.py`
(`map_catalog_url`), `power.py` (`dim_hold`), `ui/pages/map.py` (`release_packs`,
`reload_packs`, the "No map data" hint).

## When it runs

- **Not during a ride** (running, paused or auto-paused): "End the ride first / Maps are
  installed while no ride is recording". A ride that starts during a download stops it; the
  part stays. Deleting packs is refused during a ride too.
- **Never with the hotspot:** `hal.net` refuses to start the station while the access point is
  on and the other way round; the installer says "Stop the Wi-Fi hotspot first".
- Not while a route is being imported (the import reads the elevation packs).
- **Not beside a route search, either way round** (a suspicion of the review of 2026-12-30,
  confirmed; decision 261230-172600-159). While a search runs, the pack list does not open
  and no pack is deleted: "A route is being found / Try again when it is done"
  (`Installer.refusal()`, `install.searching()`; a cancelled search counts until its thread
  has come back). While the pack list is open, a download runs or the station is on, no
  search starts: the navigation says "Wi-Fi is on / Leave Menu > Maps to find a route." and
  the link's `nav` state is `failed` with `err` `wifi` (`Installer.active()`,
  [routing.md](routing.md), "A destination"). A search reads a routing pack in its own
  thread, the installer replaces and deletes packs, and both want the internal RAM.
- **Battery:** below 20 % with no supply confirmed (`PowerPolicy.supply()`), the confirm
  screen says "Battery at N %: a download needs a charger below 20 %" and has no Start. A
  running download stops below 10 % ("Battery at N %: connect a charger").
- **Wi-Fi is on only while the pack list is on the stack.** Opening it starts the session:
  the map's packs and the elevation set are closed (16 KB of internal RAM for Wi-Fi and TLS,
  and their files may be replaced). Leaving it (A, B, the arrow, a swipe, a UI restart that
  closes the menus) ends the session: tasks cancelled, station off (`esp_wifi_stop()`: radio
  and PHY off), the TLS context dropped, the packs opened again. A download in progress then
  stops as "Finish later" does. The installer's screens have no menu timeout.
- The backlight dims 30 s after the last input while a download runs, also with the dim
  timeout off (`PowerPolicy.dim_hold`); `keep_awake()` once a second holds the auto power-off.
  The job is an asyncio task that yields at every read and every hashing step, so the UI keeps
  drawing and the watchdog (fed by frames) stays fed; only the name lookup and the scan block
  (about 2.5 s for the scan).

## Wi-Fi station

`hal.net` (contract in [architecture.md](architecture.md)): `sta_start()`, `sta_scan()` ->
`[(ssid, rssi, kind)]` (strongest first, one row per name, hidden and undecodable names left
out; kind `open`, `psk` or `enterprise`), `sta_connect(ssid, password)` (returns at once),
`sta_status()` -> `off | idle | connecting | connected | wrong_password | no_network | failed`,
`sta_linked()`, `sta_rssi()`, `sta_channel()`, `sta_ip()`, `sta_stop()`, `set_clock(utc)`,
and for a name with several access points `sta_pinned` and `sta_unpin(ssid)` (below).

On the C706 these are `network.WLAN(STA_IF)` calls. MicroPython's `status()` passes the IDF's
disconnect reason through: 201 and 210-212 are "no such network", 202 "wrong password" (also
given for 205), and a wrong WPA2 password usually ends as 15 or 204 (handshake timeouts) once
the driver's retries are used up; the HAL asks for two retries (`reconnects=2`). The driver
keeps no credentials (MicroPython sets `WIFI_STORAGE_RAM`).

**A name with several access points** (decision 261230-204700-167). The driver joins the
first access point it hears with the name (MicroPython leaves the IDF's `scan_method` at the
fast scan: the lowest channel wins), not the strongest. `sta_scan()` therefore remembers the
address and channel of the strongest access point of every name, and `sta_connect()` asks
for that one (`WLAN.connect(..., bssid=...)`; `sta_pinned`). When it does not answer,
`Station.connect()` forgets it (`sta_unpin`) and joins any access point of the name. The
addresses stay in the HAL object and are never logged; the join's log line has the signal
and the channel ("wifi: joined a network, signal -54 dBm, channel 11").

`c706.wifi.station.Station` (`app.station`):

- `await scan()`, `await connect(ssid, password)`, `await auto_connect()` (the strongest saved
  network in range; the next one when it refuses), `check()` (still joined?), `stop()`.
- Reasons shown to the rider: "Wrong password", "Network not found", "Joined, but the network
  gave no address" (the access point answered, no address in 20 s), "No answer from the
  network", "This kind of network is not supported" (802.1X). A "wrong password" or "not
  found" from the driver is believed after it has lasted 4 s (it is reported while the driver
  still retries).
- **Saved networks:** at most six, newest first, name and password, saved only after a join
  that got an address. One JSON blob in the ESP32's NVS partition (namespace `c706wifi`, at
  most 1.5 KB; the oldest go first), a file under `hal.flash_root` in the simulator. Not on
  the eMMC, where logs and settings are handed out by the web app and the phone link.
  Passwords and network names are never logged.
- A saved network whose password was refused asks for the password again when picked.

## Text entry

`c706.ui.keyboard.TextEntry` (section "Text entry" in [ui.md](ui.md), decision
261230-132900-137): QWERTY with a digit row, upper case and symbol pages, typed on release
with the key under the finger highlighted, D / E / C on the hardware keys. The password
screen uses it masked, 8 to 63 characters.

## Catalogue

Format 1 with optional additions (full text in [maps.md](maps.md), "Catalogue and
downloads"): a region entry may carry `group` and `files` (extra files with a target folder),
the catalogue `groups` and `base`. One entry is the map pack, its `dem` and its extra files;
they install in that order and are removed together.

Extra files in use: the routing pack (`kind` `routing`, `<id>.c7n`) and, for the United
Kingdom, the postcode file (`kind` `postcodes`, `gb.c7p`, [postcodes.md](postcodes.md)).
Both go to `c706/maps`, where an extra file must be named `<region id>.<ext>` (decision
261230-164500-153). The installer does not read either; it fetches, checks, records and
deletes them. An extra file may have a `version` of its own: the postcode file's is the
date of its data, so a rebuild of the maps leaves it alone and new postcode data replaces
only it. **An extra file added to an entry that is already installed** makes the entry
"Update" with that file's size to download; nothing else is fetched (the first case was the
postcode file: 10.2 MB for a unit with the 1.1 GB United Kingdom entry installed).

The catalogue's address is `map_catalog_url` in settings.json; empty means the firmware's
default `https://c706-packs.aquarat.co.uk/catalog.json` (`install.CATALOG_URL`, the project's
R2 bucket). It is fetched past the edge's cache: `Cache-Control: no-cache` and a `?t=<time>`
query (appended with `&` when the address has a query of its own). At most 512 KB; the body
of an answer that is not 200 is not read.

### What is on the device

- `c706/maps/installed.json`: `{"version": 1, "packs": {"<id>": {"name", "version", "files":
  [{"kind", "path", "size", "sha256", "version"}]}}}`, written after each installed file. A
  record whose file is gone or changed in size no longer counts.
- Packs in `c706/maps` without a record (copied over USB) are found by file name: the map
  pack `<id>.c7m`, its elevation pack `<id>.c7d`, its routing pack `<id>.c7n` and its
  postcode file `<id>.c7p` are one pack (one row under Installed maps, one size, deleted
  together). Name and version come from each file's own metadata and they are compared with
  the catalogue by size and version.
- Entry state: **installed** (every file the catalogue lists is there with the same size and
  hash), **update** (the map is there, something differs or is missing: only those files are
  fetched), **partly downloaded** (only `.part` files), else nothing.
- `c706/maps/queue.json`: the entry ids of a batch in progress and the folders it writes to,
  removed when the batch completes or is cancelled. It is what "Resume download" reads.
- **Partial files that can never be resumed are deleted when the catalogue arrives**
  (`Local.sweep`): a `.part` whose `.state` is missing or unreadable, or names a file (SHA-256
  and size) the catalogue no longer lists at that path, for instance after the packs were
  rebuilt. Such a file held up to a pack's size until that pack was chosen again. Each one is
  logged ("maps: removed a partial download that cannot be resumed"). Partial files the
  catalogue still lists stay, whatever their age.

## The download job

`install.Job`, one asyncio task per batch. Files one after another, each through
`maps.catalog.RegionDownload` into `<name>.part` beside its target:

1. A partial file from an earlier session is hashed again once, 8 KB per step with the loop
   running in between ("Checking the part already downloaded"). Within a session the running
   hash is kept, so a retry resumes at once.
2. A partial file that is already complete (power went before the swap) needs no request.
3. `GET` with `Range: bytes=N-`, and `If-Range: <ETag>` when the first answer carried a
   strong ETag (kept in the `.state` file): a file replaced on the server answers 200 from its
   first byte instead of 206 with the rest of another version. 206 with the right offset
   resumes; 200 starts the file again; 416, a 206 at another offset or a hash that fails
   discards the part and starts once more, then gives up ("The file on the server does not
   match the map list"); 401 / 404 / 410 stop the batch ("<file> is not on the server"); a
   length that differs from the catalogue's stops it ("The map list is out of date: get it
   again"); other statuses (500, a plain 503) are retried. **An answer that is the host's bot
   protection or an error page** (the `cf-mitigated` header, a 403, or HTML where a file was
   asked for) stops the batch with "The map server refused the request": it is not retried,
   and the body of an answer that is not the file is never read, let alone stored. The ETag
   is never used as a checksum (large objects have multipart ETags).
4. The reads fill the 8 KB buffer; a full buffer goes to the file and into the SHA-256, in
   whole sectors on a sector boundary of the file (`Job._flush`; "Speed on a real network":
   an odd file offset made every write 9 times slower). A file that ends inside a sector (a
   resume) is brought to the boundary by its first write, and what the buffer holds when an
   attempt ends, at "Finish later" and at power-off is written before the file is closed.
   The file is synced after its first write and then every 1 MB (`catalog.SYNC_BYTES`;
   "Power loss" below). No byte for 20 s ends the attempt (`client.supervised`). The loop
   keeps a flow record (`install.Flow`, "The flow record" below).
5. Size and SHA-256 right: the state file is marked verified, the part renamed over the
   target, the record written. A power loss between the two is finished at the next open
   (`catalog.recover`, `finish_swap`; a cut inside the rename itself: "Power loss").

Failures: the attempt is retried after 1, 2, 4, 8, 15, 30, 30 ... s; attempts that brought
bytes do not count; after 8 in a row without a byte the batch stops with the reason and keeps
the part. Before each attempt the Wi-Fi link is checked and joined again if it dropped. A
write error stops the batch ("Storage full"); what reached the file is hashed again before the
next resume, so a short write cannot corrupt the pack. After every attempt the partial file's
size is read back from the storage (`RegionDownload._settle`): the next `Range` starts at what
the file holds, not at what the job counted, and a difference makes the part be hashed again.

| the batch ends by | partial files | finished packs | queue |
|---|---|---|---|
| Cancel download (the owner's rule), also when it is pressed while the attempt that ends the batch is failing (review net-4) | deleted: the one in flight and those of packs still to come | stay | removed |
| Finish later, a ride starting, low battery, the menus closing | kept | stay | kept |
| dropouts until the limit, a full disk, a missing file | kept | stay | kept |
| power-off by the rider (`App.power_off()` stops the job first: the file is synced and closed before the unmount) | kept, with every byte received | stay | kept |
| power loss, reset | kept up to its last sync: at most 1 MB and the buffer (8 KB) are fetched again | stay | kept |
| completion | none | all | removed |

Complete files of a pack whose later file was cancelled stay too; the pack then shows as
"Update" and wants only the rest.

### Power loss (fable review 261230 net-1, decision 261230-164500-153)

FAT writes a file's size and first cluster to its directory entry only when the file is synced
or closed, while the allocation table is written as the file grows. The installer used to sync
only at the end of an attempt, so a power loss or a power-off mid-download left a 0-byte
partial file and every cluster it had allocated to nothing: up to 673 MB for the UK pack,
which no delete gets back.

Now `RegionDownload.write()` syncs the partial file after its first chunk (the directory
entry then names the first cluster, so every later cluster hangs off a file) and then every
1 MB. On MicroPython's FAT `file.flush()` is FatFs's `f_sync`: the cached sector, the
directory entry and, on FAT32, the free count. `App.power_off()` stops the job before the
storage is unmounted (`Installer.power_off()` -> `Job.stop_now()`): synced, closed, nothing
lost.

Measured on the firmware's FatFs (the unix port's oofatfs, same source and `ffconf.h`) over a
RAM block device that logs every sector write, the medium mounted again as it was after the
write where the power went, and judged from the raw FAT (`tests/fat_power_cut.py`,
`tests/test_install_fat.py`; 99 cuts of a 6.3 MB transfer: 48 spread over it and every sector
write around three syncs). FAT16 with 4 KB clusters, and FAT32 with 32 KB clusters, a
partition table and an FSInfo sector:

| after a power cut | before | now |
|---|---|---|
| the partial file | 0 bytes | the size of its last sync: at most 1.04 MB behind what was received |
| where a new session resumes | 0 | exactly the file's size; the part is hashed again first |
| space that belongs to no file | everything received (6.6 MB of 6.6 MB) | none, or one cluster at a few writes: see below |
| the pack after the resume completes | - | exactly its own clusters; deleting it leaves the volume as before the download |
| cancelling the partial instead | - | every cluster free again |

What a cut can still leave, and what the device can do about it:

- **Clusters beyond the file's size, still in its chain** (up to 1 MB: allocated since the
  last sync). Not lost: the resumed download writes into them, and deleting the partial file
  frees them. Nothing to do.
- **One cluster, at a few sector writes.** Cut after every sector write of a 5.2 MB transfer
  on FAT32 (10,423 cuts), 4 of them left one 32 KB cluster allocated to nothing and the other
  10,419 none: the write inside the first sync between the FAT sector and the directory entry
  (the first 8 KB of the file: one 32 KB cluster, or two of 4 KB), and three writes where the
  file's chain crosses from one FAT sector to the next (FatFs marks the new cluster in the
  next sector before it links it from the last; every 128 clusters on FAT32). Not avoidable
  through FatFs.
- **FAT32's free count.** FatFs trusts the FSInfo sector's count, which is written at a sync.
  After a cut it can say up to 1 MB (one sync interval) more free space than the allocation
  table has, and it stays off by that much: 0.94 MB after the measured resume. The storage
  figures and the "does it fit" sum are then that much too generous; a write to a full volume
  still fails as "Storage full". FAT16 has no such count.
- **A cut inside the swap.** The rename that puts a finished file in its place is two
  sector writes when the new directory entry and the old one lie in different sectors of the
  folder; between them `gb.c7m` and `gb.c7m.part` are two names on one chain of clusters.
  Removing either, or renaming one onto the other (what the recovery did), frees the clusters
  under the name that stays: the pack reads well until the next file written takes them.
  Measured: 3 of 137 cuts (FAT16) and 3 of 177 (FAT32) over ten folder layouts; recovered
  the old way all three ended in a damaged pack. FatFs has no call that removes one name of
  two, and a pack is too large to copy apart, so `catalog.finish_swap` removes both names,
  one right after the other, and the pack shows as not installed: it is fetched again. A
  verified part is never removed alone ("Partial downloads" finishes its swap first). A
  second cut between those two removals leaves a partial file on freed clusters, which is
  only ever removed, never installed; removing it is harmless unless the storage was
  written to in between.
- **A cut while a large file is being deleted** (a cancel, "Partial downloads", deleting a
  pack, replacing an installed pack by its update, a download that starts again from byte 0).
  FAT removes the directory entry first and then frees the chain sector by sector, well under
  a second for a pack; a cut inside that leaves the rest of the chain allocated to nothing.
  This is every FAT delete, not the installer's; the rider's power-off cannot land in it (it
  waits for the delete), a power loss can.

**The device cannot reclaim lost clusters or recount the free space.** FatFs has no check,
MicroPython's `os` offers none, and this firmware has no USB mass storage for a computer's
file-system check. Space that is already lost comes back with a format of the storage
(everything on it goes), or by a check from a computer under the vendor's firmware, which
does offer mass storage. A check on the device would have to read and write the allocation
table through the block device before the volume is mounted; it is not built ("Not done"),
because a mistake there costs rides and it could not be tried on the unit. What the installer
does reclaim is space still held by files: partial downloads that can never be resumed are
deleted when the catalogue arrives ("What is on the device").

**Cost.** A sync is 2 sector writes and 1 sector read on FAT16, 3 and 1 on FAT32, per 1 MB
(2,048 sectors of data): 7 syncs and 21 sector writes in 13,123 for the measured transfer.
In time (an estimate from the sector counts, untested on the C706): a few single-sector
writes of some milliseconds each per megabyte, against 2.5 to 4.5 s for the network to
deliver that megabyte (395 to 227 KB/s, "Speed" below), so well under 1 % of a download; if
the eMMC's own 5.8 MB/s were ever the limit it would be about 170 ms per megabyte and the
syncs under a tenth of that.

Storage (`install.Plan`): `download` is what is still to fetch (sizes less partial files),
`replaces` the installed files that go when their new versions are swapped in. The download
must fit beside them with `RESERVE` (32 MB) to spare: `free - download >= 32 MB`. The bar shows
used now (less what will be replaced), this download, and the rest; "Free after" is `free -
download + replaces`.

The map view's packs and the elevation set are closed for the whole session, from the
moment the pack list opens (FAT does not protect an open file from being replaced, and each
open pack holds 8 KB of internal RAM), and opened again when the list is left:
`ui.pages.map.release_packs` / `reload_packs` and `Nav.dem_changed`. The map then shows new,
updated and removed packs without a restart. If a pack does not open (out of memory, a damaged
file) the installer offers "Restart to load the maps?". Deleting a pack under Installed maps
closes and reopens them around the delete.

## Transport (decision 261230-132600-134)

Everything goes over HTTPS, and only over HTTPS (the owner's rule; fable review 261230 net-2;
decision 261230-164500-153). Nothing is requested from an address that is not `https://`:

| what | when it is not HTTPS |
|---|---|
| the catalogue's address (`map_catalog_url`) | "The map list's address is not HTTPS"; no request |
| a file's `url`, absolute or through the catalogue's `base` | "The map list names an address that is not HTTPS": the catalogue is refused whole |
| a redirect of the catalogue or of a file | "The map server redirected to an address that is not HTTPS"; the plain address is not asked, the batch stops without a retry |

`client.get(..., secure_only=True)` checks the address before every request, the first one and
each redirect's (`HttpError` kind `insecure`); `catalog.parse(..., secure=True)` checks every
address the catalogue resolves to. The SHA-256 from the catalogue is still checked, but it is
no longer a reason to accept a plain transfer.

**The one plain-HTTP request** (`Installer._net_time`): a device with no time at all (no RTC
time, no GNSS time) cannot check a certificate's dates, so after a first handshake has failed
for that reason it sends one `GET /` to port 80 of the catalogue's host and takes the `Date`
header of whatever answers. That date goes to the TLS stack's clock (`hal.net.set_clock`) and
nowhere else. Checked in the code and by tests: the response is closed at once; its status,
its other headers, its `Location` and its body are not used, no redirect is followed, and an
answer without a usable date changes nothing. Since the review the device's own clock is no
longer set from it either: a device without time takes the `Date` of the catalogue's HTTPS
answer (`Installer._clock_from`), so only an authenticated server sets `hal.clock`'s network
time. What the exception costs: whoever can answer port 80 can choose the date certificates
are checked against, and so make an expired certificate of the right name pass; a wrong name
or an unknown authority still fails.

One connection at a time, streamed to the eMMC through one 8 KB buffer (written when it is
full), only while the installer's screens are up.

**What is checked.** For the catalogue and for every file: the server's certificate chain
up to a root of Mozilla's store, the host name, the certificate's dates. For every file: its
size and SHA-256 from the catalogue. **What is not:** the catalogue has no signature of its
own (whoever controls the host controls the catalogue); revocation is not checked; the clock
the dates are checked against is the device's (RTC, GNSS, or as a last resort the
unauthenticated `Date` header of the one plain request above). No certificate and no
authority is pinned.

**The root store.** `c706.wifi.certs` holds Mozilla's roots for TLS servers as DER: 118
certificates, 127 KB of flash, written by `tools/mkcerts.py` from the distribution's CA
bundle. mbedtls copies every trusted certificate into internal RAM (about twice its size), so
the device cannot hold the store parsed. `certs.GROUPS` cuts it into 78 groups of at most
2.2 KB of DER (1 to 4 roots) and the client holds one group at a time: a handshake that fails
only because the chain's root is not in the group ("not correctly signed by the trusted CA"
with no name or date fault) is repeated with the next group, until one fits or all were
tried. The first groups are the roots of the authorities Cloudflare issues from (GTS Root R4
and ISRG Root X2; GTS Root R1; ISRG Root X1; then SSL.com), which is only the order of
trying: any other root of the store is accepted a few handshakes later. The group that
fitted is kept with the saved networks (NVS, `SavedNetworks.root`), so the walk happens once.
Today the first group fits. On CPython (simulator, tests) the system's store is used.

**Clock.** mbedtls checks certificate dates against the system clock
(`CONFIG_MBEDTLS_HAVE_TIME_DATE`), which nothing else sets: found on the device, where a clean
boot failed every handshake with "validity starts in the future". The installer sets it from
`hal.clock` before the first request (`hal.net.set_clock`). With no time source at all it
reads the `Date` header of one plain HTTP request to the catalogue's host (the answer is the
host's redirect), gives it to the TLS stack and tries again; `hal.clock.set_net` then gets the
`Date` of the catalogue's HTTPS answer ("The one plain-HTTP request" above).

**Memory** (verified on hardware 2026-12-30). In the running app with the map page used and
two packs open (`tools/map_install_check.py`):

| step | internal RAM free |
|---|---|
| first page / map page open | 88.3 KB / 65.4 KB |
| the pack list opens: the map's packs closed (their two 8 KB staging buffers given back) | 81.7 KB |
| station on | 47.0 KB (the driver: 34.7 KB), largest block 31.7 KB |
| one group of roots parsed: 2 ECDSA roots / 1 RSA-4096 root / 3 roots | 2.6 / 2.5 / 4.2 KB |
| HTTPS download running (8 KB buffer, TLS contexts and sessions of a client **and** a server) | 36.5 KB before, 26.0 KB lowest, largest block 23.6 KB |
| the list left: packs open again, station off | 29.7 KB (the driver stays until a reset; decision 261229-083225-47) |

mbedtls's 16 KB record buffer goes to PSRAM (allocations over 8 KB do), which is why TLS
costs internal RAM so little; a real download has no server session on the device, about 6 KB
less than the row above. The 8 KB transfer buffer is internal DMA-capable RAM on purpose (next
table) and is freed when the batch ends.

**Speed** (`tools/net_bench.py` from a clean REPL, station on, not joined; 6 MB from a server
on the device's loopback interface to a file, hashed):

| | figure |
|---|---|
| eMMC write from the internal DMA buffer / from a GC-heap (PSRAM) buffer | 5.8 to 6.1 MB/s / 0.74 MB/s |
| SHA-256 from that buffer / from a GC-heap buffer | 77 MB/s / 29 MB/s |
| plain HTTP | 692 KB/s |
| HTTPS, time to the first byte | 395 KB/s, 1.1 to 1.2 s |
| HTTPS inside the running app (the UI drawing 7 frames a second meanwhile) | 227 to 236 KB/s |
| scan | 2.5 s; 5 to 10 networks in range |

The server ran on the same core and encrypted on it, so these are floors: 28 minutes for a
673 MB pack from the REPL figure, 49 from the in-app one. A real server does not share the
device's core, but a real network has a radio in it: the next section.

### Speed on a real network (verified on hardware 2026-12-30)

The owner's first download over their home Wi-Fi (firmware d64a085) ran at 9 KB/s, "25 KB/s
at first, then back to about 10": 20 hours for the UK map. Measured on that unit and
network with `tools/download_bench.py`, one variable at a time, 20 to 40 s each, from the
pack host over HTTPS (it answered from London); KB/s is 1,024 bytes a second. Bluetooth in
the app was the same in every run: advertising every 417.5 ms, no scan (no Bluetooth sensor
is paired), the phone not connected.

**The cause: the access point.** The owner's network has two access points under one name:
one beside the unit (-38 to -54 dBm, channel 11) and one further away (-72 to -77 dBm,
channel 6). The driver joins the first it hears with the name, which is the lower channel:
the far one. There a download crawls whatever else is done to it; reads come 1 to 10 s
apart (TCP retransmission timeouts):

| the unit joined to | where | firmware | KB/s (per 5 s) |
|---|---|---|---|
| the far access point, -74 dBm | the app, the installer's job as the owner ran it | d64a085 | 14 (10 12 16 14 16 12 12 19) |
| | a clean REPL, Bluetooth off | d64a085 | 14 (16 17 9 20); without modem sleep 6 |
| | the app, the job, **with every change below except the join** | this branch | 18 (26 13 8 12 21 25 22 24) |
| the near one, -50 dBm (by its address) | a clean REPL, Bluetooth off | d64a085 | 239, 258 |
| | the app, the job | d64a085 | 83 (49 78 89 91 96 96) |

`sta_connect()` now names the strongest access point of the scan (decision
261230-204700-167; "Wi-Fi station" above). The speed that starts higher and settles lower
is that link too: its 5 s samples wander between 5 and 26 KB/s, and the screen shows an
average over 8 s.

**The second limit: the TCP window.** On the near access point the firmware's defaults gave
240 KB/s from the REPL: a receive window of 5,760 bytes (four segments) moves one window per
round trip, and a round trip is 12 to 16 ms to the host plus up to one 10 ms scheduler tick
(`CONFIG_FREERTOS_HZ=100`) before the loop looks at the socket again. Half of the reads came
50 to 110 ms after the last one: a 16 KB TLS record took three windows. In that regime
whatever delays a round trip costs in proportion, which is why Bluetooth mattered there:

| clean REPL, near access point, d64a085 (window 5,760), no file | KB/s |
|---|---|
| Bluetooth off | 239, 258, 251 |
| Bluetooth on, idle | 253 |
| advertising every 100 ms | 94 |
| passive scan 10 % / 50 % / 100 % | 137 / 129 / 141 |
| no modem sleep (Bluetooth off) | 137 (231 and 222 around a stall of 10 s) |

| the app, near access point, d64a085 | KB/s |
|---|---|
| the job, Bluetooth as the app has it | 83 (92 to 96 once going) |
| the bench loop (file and hash), Bluetooth as the app has it | 92 |
| advertising stopped | 186 |
| Bluetooth off | 150 |

With a window of 32 segments (46,080 bytes; decision 261230-204800-168, the table of
settings is there) and nothing else changed: 505 KB/s from the REPL, 236 KB/s for the app's
job. Keeping the segments that arrive after a lost one and telling the sender (SACK) took
the REPL to 661 and 663 KB/s.

**The third limit: file writes that did not start on a sector.** The body of an HTTPS
answer starts wherever the head ended, so the file's offset was odd from the first chunk,
and the eMMC driver copies sectors one by one when the address FatFs hands it is not
aligned (`MODE="emmc"`, 8 KB writes from the internal DMA buffer):

| the file offset before each 8 KB write | MB/s | ms per write |
|---|---|---|
| a multiple of 512 | 5.6 | 1.4 |
| a multiple of 512, a sync every 1 MB | 5.9 | 1.4 |
| a multiple of 4, not of 512 | 2.2 | 3.6 |
| odd | 0.64 | 12.4 |
| 32 KB writes, a multiple of 512 | 5.9 | 5.4 |

A download spent 3.6 of every 5 s in writes (342 KB/s in the REPL with the larger window).
The job now writes whole sectors on sector boundaries (decision 261230-204900-169): 506 and
533 KB/s in the REPL with file and hash.

**With all of it** (this branch: the join, the window, SACK, whole sectors):

| near access point, this branch | KB/s (per 5 s) |
|---|---|
| clean REPL, no file | 661, 663 (815 665 518; 577 556 789 731) |
| clean REPL, file and hash | 506, 533 |
| clean REPL, no modem sleep, no file | 506 (247 640 316) |
| **the app, the installer's job, 2 minutes** | **311**: the first minute 277 (321 388 63 153 321 319 366 334 340 123 325 370), the second 338 (372 271 313 376 339 351 349 342 348 323 318 360) |
| the same on the image the unit was left with (commit aaa3c5f), 1 minute | 326 (365 327 331 243 218 191 337 384 351 396 383 389) |
| the app, the bench loop, Bluetooth as the app has it | 298 (391 405 345 59: one stall of 1.3 s) |
| beside a passive Bluetooth scan at 10 % / 100 % | 331 / 382 |
| advertising stopped | 444 (442 445 451) |
| Bluetooth off | 405 (438 375 420) |

At 338 KB/s the UK map (673 MB) takes 33 minutes and the three UK files (1,119 MB) 55.
**Bluetooth stays on** during a download: with the larger window its cost is within the
spread between runs, so nothing is paused and nothing has to be restored. The phone link
and the sensors are untouched; a phone that connects during a download was not measured.
**The power save stays at the driver's default** (no modem sleep was not faster, and the IDF
does not allow it with Bluetooth on).

**Where the time goes now** (the job's own record, the second minute above; 2,957 reads,
2,555 of them full 8 KB buffers, 74 that found a TLS record incomplete):

| | share of the minute |
|---|---|
| waiting for the socket to have data (the network, and every other task of the app) | 58 % |
| inside the socket's read: lwIP and TLS, the 16 KB record buffer in PSRAM | 23 % (0.66 ms per KB) |
| the file write, in whole sectors | 12 % |
| the hash | 1.7 % |
| the sync, every 1 MB | 0.15 % (5 ms each) |
| the loop's own Python | 6 % |

The UI is not the limit: `App.frame()` took 4 to 9 % of the time and the touch poll 4 to
5 % (8 frames a second). The loop does not wait for a frame: it reads whenever the socket is
readable and fills the 8 KB buffer in one read (MicroPython's `readinto` goes on over TLS
records until the buffer is full or the socket is empty; the host's records are 1,369 and
4,229 bytes at the start of a connection and 16 KB after). In the REPL with nothing else
running the socket's read alone took 0.87 ms per KB, so TLS on this chip ends near 1.1 MB/s.

**Internal RAM.** The larger window costs none that could be measured: its data and lwIP's
memory are PSRAM first. The lowest internal RAM during the app's job, with the packs closed
as the installer has them, was 22.5 to 24.9 KB (largest block 21.5 to 23.5 KB) at about
300 KB/s after the change and 23.9 to 25.7 KB at 14 to 90 KB/s before; PSRAM's lowest went from
7.09 MB to 7.04 MB free.

**Cancel on the unit.** Each run of the job was cancelled through the download screen: it
ended within 2.5 s and left no `.part`, `.state` or `queue.json` (checked from the storage
after every run). The partial file of the owner's own cancelled download was gone as
well.

**"Finish later" and "Resume download" on the unit** (commit aaa3c5f): stopped after 15 s,
the partial file held every byte received (2,818,039, an odd number: the buffer's rest was
written), with its state file and the queue. The resume hashed the part again, had its
first byte 4.1 s after Start, went on from byte 2,818,039 (the file was brought to a sector
boundary by the first write) at 228 KB/s over its first 21 s (58 185 318 321 400), and its
cancel left nothing.

### The flow record

The job counts, per read, bytes, read sizes and where the time went, and closes a sample
every 5 s with the signal, the channel and the internal RAM free (`install.Flow`; decision
261230-204900-169). The event log gets two lines a minute for the first ten minutes of a
job, two per ten minutes after that, and two when a transfer ends, at most 400 per job
(one line per 5 s would be cut by the log's own rule of three lines of a shape a minute):

```
maps: flow 60.0 s: 20440 KB, 338 KB/s (per 5 s: 372 271 313 376 339 351 349 342 348 323 318 360), signal -41 dBm channel 11, RAM 22 KB
maps: flow reads 2957 (42 to 1500 bytes, 360 to 4500, 2555 larger), 74 incomplete, longest wait 354 ms; ms: wait 34637 socket 13567 write 7254 hash 999 sync 93 other 3747
```

"wait" is the time until the socket had data (the network and the app's other tasks),
"socket" the time inside its read, "other" the loop's own Python. A slow download shows
which it is: a weak signal as long waits and few reads, a slow storage as "write". The
download screen shows the signal while bytes arrive, "Wi-Fi signal -52 dBm, channel 11",
with ": weak" from -70 dBm down (`maps_download_signal`, `maps_download_signal_weak`). No
network name and no address is in either.

**Client** (`c706.wifi.client`): asyncio streams on both runtimes; `get(url, headers)` follows
301 / 302 / 303 / 307 / 308 (at most four, the Range kept); `Response.readinto(buf)` reads by
Content-Length, chunked, or until the connection closes; the head is limited to 8 KB and 64
lines; one request per connection ("Connection: close"). Nothing times out by itself: a
transfer runs under `supervised(coro, progress, stall_ms, stop)`, which cancels it when no
progress was noted for `stall_ms` or `stop()` turns true, so there is one timer per transfer
instead of two tasks per read (`asyncio.wait_for` on MicroPython). `Response.timing = [0, 0,
0]` makes `readinto()` add, per call, the microseconds waited for the socket to have data,
the microseconds inside the socket's own read (TLS included) and the reads that found a TLS
record incomplete (on MicroPython the stream's read is taken apart into its wait in the
loop's I/O queue and its socket call; on CPython the two count as waiting). Errors are
`HttpError(text, kind)` with kind `dns`, `connect`, `tls`, `timeout`, `closed`, `proto`,
`redirect` or `insecure`; the installer turns them into "The map server was not found", "... could not be
reached", "The map server's certificate was not accepted", "... stopped answering", "The
connection dropped".

Checked against the real host from the development machine (2026-12-30), with the client
under the MicroPython unix port (its mbedtls and the firmware's root store) and under
CPython: `README.txt` 200; a Range of `LICENCE.txt` 206 with `Content-Range` and a strong
ETag; `catalog.json` 404 (not uploaded yet; its HTML body not read); plain HTTP 301 with a
`Date` header; the chain accepted with the first group of roots. With the catalogue there:
"The first packs on the host" below.

## Hosting (for the upload job)

```
.venv/bin/python tools/mappack/mkcatalog.py scan packs/ --out upload/ \
    --groups groups.json --extra .c7n=routing:c706/maps \
    --extra .c7p=postcodes:c706/maps     # routing packs and postcode files sit beside the maps
# then: every file of upload/ to the bucket, catalog.json last

# one extra file for an entry of the catalogue that is on the host (nothing else changes):
.venv/bin/python tools/mappack/mkcatalog.py add live-catalog.json packs/gb.c7p \
    --extra .c7p=postcodes:c706/maps --out upload/
```

Routing packs go to `c706/maps`, beside the map packs: it is the folder the router reads
(`c706.routing.pack.MAPS_DIR`; review net-7). The router lists that folder at every search, so
a routing pack the installer has just put there is used by the next search without a restart
(`ui.pages.map.reload_packs` reopens only the map packs; routing packs are never held open
between searches).

`packs/` holds `<id>.c7m`, optionally `<id>.c7d` and extra files by the same stem. `upload/`
gets `catalog.json` and the files as `<id>-<version><ext>`. The whole procedure, from the
OSM extract to the checks after the upload, is [packs.md](packs.md). The bucket is
`https://c706-packs.aquarat.co.uk/` (with `LICENCE.txt` and `README.txt` at its root). What
the device relies on, true of it on 2026-12-30 except where it says otherwise:

- HTTPS with a certificate that chains to a root of Mozilla's store (any authority);
- **every address `https://`:** the catalogue's own, each `url` (relative ones are, by the
  catalogue's address), `base` when there is one, and every redirect. One plain address and
  the device refuses the whole catalogue;
- every `size` a whole number of bytes, zero or more; at most 512 regions;
- `Range` answered with 206 and `Content-Range`, bodies not transformed;
- **`If-Range` is not honoured** (found 2026-12-30 with the packs on the host): a `Range`
  with an `If-Range` that names another ETag, or a date, is answered 206 with the range all
  the same, over HTTP/1.1 and HTTP/2, where a 200 with the whole file was expected. So the
  device's `If-Range` protects nothing here: a part resumed against a replaced object would
  be spliced, and the SHA-256 check at the end is what catches it (the part is discarded and
  fetched once more). Versioned file names keep an object from being replaced at all.
  Comparing the 206 answer's ETag with the stored one would catch it before the download;
  not built;
- the edge may cache by file extension and serve a replaced file stale: the catalogue
  therefore names **versioned files** (the date in the name; `mkcatalog.py` refuses to put
  other content under a name that exists) and **`catalog.json` is uploaded last**; the device
  asks for it past the cache;
- a missing object is a 404 with a large HTML body, a bot challenge a 403 or 503 with
  `cf-mitigated`: the device goes by the status and headers and never reads those bodies.

Packs are rebuilt about every six months (owner, decision 261230-133000-138).

### The first packs on the host (2026-12-30)

Twelve objects: `LICENCE.txt`, `README.txt`, `catalog.json` (3,757 bytes, generated
2026-12-30T16:00:16Z) and nine pack files, 1,680 MB:

| entry | group | version | map | elevation | routing (to `c706/maps`) |
|---|---|---|---|---|---|
| `gb` United Kingdom | United Kingdom and Ireland | 2026-12-28 | `gb-2026-12-28.c7m` 672,674,819 | `.c7d` 27,446,483 | `.c7n` 418,750,312 |
| `es-canarias` Canary Islands | Europe | 2026-12-28 | `es-canarias-2026-12-28.c7m` 16,324,954 | `.c7d` 996,162 | `.c7n` 13,241,468 |
| `za` South Africa | Africa | 2026-12-29 | `za-2026-12-29.c7m` 190,037,078 | `.c7d` 129,834,972 | `.c7n` 210,809,576 |

The Canary Islands map and elevation files are the objects uploaded earlier that day (the
same bytes under the same names); the other seven and the catalogue went up in one job,
1.58 GB in 43 s, the catalogue last. Checked from the public address afterwards, without
credentials:

- `catalog.json?t=<time>` with `Cache-Control: no-cache`: 200, `application/json`, the
  bytes of the local file; `c706.maps.catalog.parse` gives three entries of three files
  each under the three groups.
- All nine files downloaded whole: size and SHA-256 equal to the catalogue's and to the
  local builds (up to 57 MB/s from the development machine).
- `Range` on the largest (`gb-2026-12-28.c7m`): the first MiB, a MiB in the middle, the
  last 1,000 bytes and an open-ended resume of the last 50 MB, each 206 with the right
  `Content-Range` and the right bytes. `If-Range`: see above.
- `cf-cache-status: DYNAMIC` on `.c7m`, `.c7d`, `.c7n` and `.json`, on first and repeated
  requests, with no `Cache-Control` or `Age`: the edge does not cache them, every request
  goes to the bucket. (So a replaced file would not be served stale today; the versioned
  names stay, the edge's rules are not the project's.)

**The device's installer on the host**, pointed at the firmware's default address
(`c706.maps.install`, `c706.wifi.station` over a stand-in `hal.net`, `c706.wifi.client`),
once on CPython and once under the MicroPython unix port (its mbedtls, the firmware's root
store, the first group of roots accepted):

| step | CPython | MicroPython unix port |
|---|---|---|
| open: join, catalogue | "ready" in 0.8 s, three entries in group order | "ready" in 1 s |
| smallest entry chosen | `es-canarias`, 30,562,584 bytes in three files | the same |
| first process killed (SIGKILL) mid-transfer | at 9.5 MB: `es-canarias.c7m.part`, its `.state`, `queue.json` left | at 6.1 MB |
| new process: `queued()`, the part hashed again, `Range` for the rest | resumed from 9,477,504 | from 6,111,223 |
| "Finish later" during the routing pack, then a new installer | stopped at 25.9 MB, resumed (8.6 MB hashed again), "done" | stopped at 23.5 MB, resumed (6.2 MB), "done" |
| result | entry "installed"; the three files in `c706/maps` equal the catalogue's SHA-256 and the local builds; no `.part`, `.state` or `queue.json`; `installed.json` lists the three | the same |

The installed files were then opened by the readers under both runtimes and passed
`tools/packs/check.py` (tiles drawn, eight trips found, the ferry to La Graciosa only with
the switch).

**A file added later (2026-12-30, 20:31 UTC):** the United Kingdom's postcode file
(`gb-2026-10-19.c7p`, 10,652,982 bytes) went up as a thirteenth object with a catalogue
that differs from the one above only by that file in the `gb` entry. The installer, run
the same two ways on a storage folder that held the United Kingdom entry as installed,
showed it as "Update" with "10.2 MB to download", fetched that one file and left the entry
"installed" ([packs.md](packs.md), "The postcode file").

## Simulator

`SimNet` has the station calls: `networks` is what a scan finds (`{"Simulated Wi-Fi": (-52,
"psk", "simulator"), "Open network": ...}`), a join with the right password "connects", and
from then on the installer uses the host's own network. Set `map_catalog_url` in the
simulator's `c706/config/settings.json` to a local server (for instance `python -m http.server`
in an `upload/` folder) to try the whole flow in the browser, and start the simulator with
`C706_SIM_PLAIN_HTTP=1`: a plain-HTTP address is otherwise refused there as on the device
(`SimNet.plain_http`; the C706's `hal.net` has no such attribute).

## Tests

- `tests/test_wifi_client.py`: the client against `tests/netfault.py` (a small HTTP server
  with scripted faults): bodies by length, chunked, until close; Range; redirects; dropped
  and stalled connections; heads too large or not HTTP; HTTPS with a throw-away CA (made with
  the openssl command at test time): the chain and the name are checked, with `secure_only`
  a plain first address or redirect refused before any request to it; an error page is not
  read; the root store (every root in exactly one
  small group, the first groups, the fingerprints, well-known other authorities present).
- `tests/test_install_engine.py`: the job: every file of an entry in place and recorded;
  dropouts resumed with Range; truncated and stalled bodies; a server restart; a Wi-Fi drop
  (joined again by itself); the retry limit; 200 for a Range, 206 at a wrong offset, 416;
  `If-Range` with the ETag (a file replaced on the server is not spliced); a challenge or
  error page (`cf-mitigated`, 403, HTML) refused without a retry and without reading it; a
  plain 503 retried; a missing file; a size that differs; a wrong hash once and twice; a full
  disk (and the
  resume once there is room); **cancel at six stages** (connecting, downloading, in the retry
  wait, in the entry's second file, while hashing a part, in the batch's second entry) with
  every file checked afterwards; "Finish later" and its resume; **power loss** (the process
  killed mid-download, a new one resumes; a torn last cluster is caught by the hash; a swap
  the power interrupted is finished); a ride starting; the battery; speed and time left; the
  catalogue's errors, its fetch past the cache, the clock from a `Date` header; the whole
  thing over HTTPS.
- `tests/test_download_speed.py`: the client's read timing; the flow record's samples, its
  two lines, their schedule (a minute, then ten) and their limit, samples while nothing
  arrives; **whole sectors on sector boundaries** with reads of odd sizes, after a dropout
  at an odd offset and with less than a sector to go; what the buffer holds is in the file
  after a dropout, "Finish later" and a power-off, and gone with a cancel; a full disk
  inside a buffer write; and under the MicroPython unix port (its streams and mbedtls) the
  timing split, the named access point and the sector rule again.
- `tests/test_install_fat.py` with `tests/fat_power_cut.py`: under the unix port's FatFs
  (FAT16, and FAT32 with a partition table): a power cut after any of 99 chosen sector writes
  of a download; the resume to the finished pack and the cancel from three of them, with the
  allocation table read back raw; the power-off; the same download without the syncs (the
  defect); and a cut after every sector write of the swap, in ten folder layouts, with a ride
  written afterwards and every pack read back. On CPython: when the syncs happen, a resume from what the file holds after a sync
  that failed.
- `tests/test_fable_review_net.py`: the review's own tests of net-1 to net-7.
- `tests/test_install_catalog.py`: the catalogue's additions and their refusals; HTTPS-only
  parsing; sizes; the routing pack in `c706/maps` found by the router after an install and
  counted with its map pack when copied over USB; partial files that cannot be resumed swept;
  entry order;
  states (installed, update of some files, a pack copied over USB, files removed by hand);
  delete; the stepped re-hash, a write error, discard; `mkcatalog.py scan` over real packs.
- `tests/test_install_postcodes.py`: the postcode file as an extra file: the parser and the
  name rule; installed with its entry, counted, used at once, deleted with it; an installed
  entry that gains the file fetches only that file (one request); new postcode data
  replaces only it; a file copied over USB; `mkcatalog.py scan --extra .c7p` and `add`.
- `tests/test_wifi_station.py`: `hal.net` over a stand-in `network` module (scan rows, the
  status mapping, station and access point never together); saved networks; join outcomes
  and their reasons; `auto_connect`; a drop; nothing logged.
- `tests/test_wifi_strongest_ap.py`: the HAL joins the strongest access point of a name by
  its address (a stand-in `network` module), forgets it, joins any on a port without the
  argument; the station falls back when the named one does not answer, reports the channel,
  and logs neither name nor address.
- `tests/test_ui_keyboard.py`: every printable ASCII character typed; pages; delete and its
  repeat; a sliding finger; limits and the validator; masked input; hardware keys; cancel
  paths; redraws; goldens.
- `tests/test_ui_map_install.py`: goldens of every screen; the menu entry and refusals; the
  list with keys and touch; the storage sums; the stop choices; `dim_hold`; delete; the
  network list; and flows against a local server: the password typed on the keyboard (a wrong
  one first), a real pack installed and shown by the map page without a restart, cancel,
  "Finish later" then "Resume download", the menus closing mid-download.
- `tests/test_install_mpy.py`: under the MicroPython unix port: the installer end to end
  against a local HTTPS server (its mbedtls; the root store walked group by group until the
  server's root is found, the group kept for the next session, a server whose root is in no
  group refused; dropouts, "Finish later", a resume by new objects, cancel), and the keyboard
  and the installer's screens drawn by the real App with the same pixels as CPython.

## On the device (verified on hardware 2026-12-30)

`tools/net_bench.py` (clean REPL) and `tools/map_install_check.py` (the real app with a driver
task) gave the tables under "Transport". The second one also found, on the owner's C706 with
its two packs (684 MB) and 6.4 GB free of 7.1 GB:

- Menu > Maps, the pack list in its "no saved network" state, the keyboard (typed on with
  taps and with the hardware keys: "rideC7#2"), the pack list over a made-up catalogue (the
  installed UK pack shows as "Update" against it), the confirm screen with the device's real
  storage figures, the download screen, its stop choice and its stopped state all draw, with
  no traceback and no failed task; screenshots were read back over USB.
- The station starts inside the running app in 0.8 s; a scan takes about 2.5 s and found 5 to
  7 networks (their names were not recorded).
- An HTTPS download over the loopback interface ran for 18 s while the UI kept drawing at 7
  frames a second (the watchdog is fed by frames).
- The map's packs closed when the pack list opened and opened again when it was left,
  without a restart (`reload_failed` false, both packs back).
- Leaving the menus turns the station off; BLE stayed up throughout.

It joins no network and leaves nothing on the eMMC.

### The owner's checks (they need the Wi-Fi password)

1. Menu > Maps > Install or update maps > Choose a Wi-Fi network: the list, the keyboard (are
   30 px keys comfortable?), a wrong password ("Wrong password"), the right one.
2. The list, a small pack first. The download screen shows the speed and the signal: about
   300 KB/s at "Wi-Fi signal -50 dBm, channel 11" on the owner's network since 2026-12-30
   ("Speed on a real network"); a line ending in ": weak" means the unit joined a far access
   point.
3. Pull the plug of the access point mid-download: "The connection dropped: again in N s",
   then it resumes. Power the C706 off mid-download: Menu > Maps > Resume download
   continues from where it was (after a reset or a power loss: at most 1 MB back).
4. Cancel mid-download: Menu > Maps shows no "Partial downloads".
5. The map page shows the new pack without a restart; delete it under Installed maps.

## Not done

- A check of the storage on the device: finding clusters that belong to no file and freeing
  them, and recounting FAT32's free count ("Power loss" says what can leave either). It would
  run before the volume is mounted, reading the allocation table and the directories through
  the block device; it needs the unit to measure (the cluster size and how long the table
  takes to read) and to be tried on a copy of a real volume before it may write.
- Faster than about 300 KB/s in the app: the time goes into the socket's read (TLS with its
  16 KB record buffer in PSRAM: 0.65 to 0.87 ms per KB) and the app's other tasks ("Speed on
  a real network"). A record buffer in internal RAM would need 16 KB of the 24 KB that are
  free during a download.
- A scan before every re-join after a drop (the join names the access point of the last
  scan), and the PHY mode and negotiated rate in the log (MicroPython's `network` module
  does not give them).
- A download measured with a phone connected over Bluetooth, and with Bluetooth sensors
  connected.
- A menu for the catalogue address, and an install of a pack by position ("the pack that
  covers where I am"; `catalog.choose` is there for it).
- Joining hidden networks and 802.1X networks.
- A notice at start-up that a download did not finish (Menu > Maps shows "Resume download").
- Deleting the old version before an update when the new one does not fit beside it.
- Downloads in the background while another screen is up, and several files at once.
- A-GNSS data and ride upload over the same station (roadmap).
