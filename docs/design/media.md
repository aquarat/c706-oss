# Media: Apple Media Service, the track popup and music keys

Code: `src/c706/phone/media.py` (interface, `NoMedia`, `FakeMedia`), `src/c706/phone/ams.py`
(AMS client, `AmsMedia`), `src/c706/phone/link.py` (the phone link that attaches it),
`src/c706/phone/menu.py` (Menu > Phone, pairing screen), `src/c706/ui/nowplaying.py` (track
popup, key feedback), `src/c706/ui/pages/music.py` (music page), `sim/phone_emu.py` (emulated
iPhone). Decisions: 261227-224543-05 (AMS, no audio relay), 261228-133017-31 (pairing),
261228-133022-31 (popup and key feedback). The BLE side (peripheral role, bonding,
advertising) is in [ble.md](ble.md), "Phone link".

The rider skips music on the iPhone with the SRAM AXS buttons (or the C706's music page) and
sees a small popup when the track changes. The music keeps playing from the phone to the
headphones; the C706 only shows and controls it. Nothing here has run against a real iPhone.

## Media interface (`c706.phone.media`)

`app.media` is the backend; the UI reads `media.state` and calls `media.command(name)`:

```
state.connected  title  artist  album  playing  position_s  duration_s  volume (0..1)
state.status     the line shown when there is nothing to play ("No phone connected", ...)
state.version    +1 on every change           state.track_seq  +1 when title or artist changes
state.commands   AMS RemoteCommandIDs the phone offers now (None: not told yet)
state.player     the player app ("Music", "Spotify")
media.command('play_pause' | 'next' | 'prev' | 'vol_up' | 'vol_down') -> True when sent
media.available(name)    media.position(now_utc)
```

`NoMedia` (no BLE) and `FakeMedia` (tests, `set_track()`) implement it; `AmsMedia` replaces
`app.media` in `link.setup()` whenever `hal.ble` exists.

## AMS client (`c706.phone.ams`)

The C706 is the Media Remote, the iPhone the Media Source (Apple Media Service
Specification). On the encrypted phone link `AmsMedia.attach(conn)`:

1. discovers the AMS service `89D3502B-0F36-433A-8EF4-C502AD55F8DC` and its Remote Command
   (`9B3C81D8-...`), Entity Update (`2F7CABCE-...`) and Entity Attribute (`C6B2F38C-...`)
   characteristics;
2. subscribes to Remote Command and Entity Update notifications (the phone requires
   encryption; before it, ATT 0x05 / 0x0F and the status "Media service not available");
3. writes Entity Update `02 00 01 02 03` (Track: Artist, Album, Title, Duration) and
   `00 00 01 02` (Player: Name, PlaybackInfo, Volume), one entity per write as the
   specification requires. "Invalid State" (0xA0, no player) is not an error.

Notifications: Entity Update is `EntityID, AttributeID, Flags, value` (UTF-8). Track values go
to title / artist / album / `duration_s`; PlaybackInfo `"state,rate,elapsed"` sets `playing`
(state 1 playing or 3 fast-forward), the rate and `position_s` (extrapolated with the HAL's
ticks between updates, capped at the duration); Volume is clamped to 0..1. A value with the
Truncated flag (it did not fit MTU - 6 bytes) is fetched whole: write `EntityID, AttributeID`
to Entity Attribute, read it back (up to MTU - 1 bytes: MicroPython 1.29 has no long read, so
at iOS's 185 a title longer than 184 bytes stays cut). A value cut inside a UTF-8 character
loses the partial character; bytes that do not decode show as "?". Texts are kept to 200
characters. Remote Command notifications list the commands the current player offers;
`command()` refuses ones not offered ("next" on the last track of a queue, everything with no
player), and play / pause uses TogglePlayPause, or Play / Pause by the state when the player
offers only those. Commands are written with response in a task; an ATT error is counted.

Not done: Queue entity (index, shuffle, repeat), like / dislike, skip forward / back; ANCS
(notifications) has a seam: `app.phone.clients.append(obj)` with `async attach(conn)` and
`detach()`; the link attaches it after the media client on every encrypted connection and
detaches it on a lost link. The bond and the ANCS solicitation in advertising already exist.

## Track popup (`c706.ui.nowplaying`)

| | | | |
|---|---|---|---|
| ![](../../tests/golden/ui/media_track_popup.png) | ![](../../tests/golden/ui/media_track_popup_long.png) | ![](../../tests/golden/ui/media_track_popup_wrap.png) | ![](../../tests/golden/ui/media_key_no_phone.png) |
| track change | long title and artist | no artist: the title wraps | key feedback |

`NowPlaying.poll()` runs every 100 ms in the phone link's task. When `state.track_seq`
changes while the phone is connected it waits 400 ms for the rest of the track's attributes
(AMS sends artist, album, title and duration one by one), then shows a `TrackBanner` for 3.5 s:
a drawn eighth-note icon (the bitmap fonts have no U+266A), the title on the first line and
the artist on the second, each fitted by the text rules (`Fonts.fit`: smaller sizes down to the
16-18 px floor, then an ellipsis); with no artist a long title wraps onto two lines. It sits
where banners sit (`App.banner_y`: top or bottom, whichever covers no power / HR field).

Priority: the banner is `low`. It waits while any other banner or a modal popup is up, gives
up after 10 s (a newer track replaces the pending one), and is replaced at once by any alert,
lap or ride-state banner (`App._queue` treats a low banner as an empty slot; `show_banner`
drops it). It is skipped while the music page is on screen, for the first track after the
phone connects, and when Menu > Phone > Track change popup is off (`settings.json`
`track_popup`, default on).

## Music keys

`media_key(app, name)` is what a music action does: `controls.py` calls it for the remote
actions `music_play_pause`, `music_next`, `music_prev`. It sends the command and shows a 1.5 s
low banner: "Next track", "Previous track", "Play" / "Pause" (from the state before the press),
"No phone connected", or "Next track not available" when the player does not offer it. No
banner on the music page (it shows the change) or over an alert. The music page's own touch
buttons and its B menu send commands without the banner.

AXS buttons: the defaults (controls.py) are Function 1 single = previous page, Function 2
single = next page, double press of either = page 1, long press nothing. To skip music, set
Menu > AXS & power > Remote buttons > Function 2 > Double press > "Music next track", and the
same for Function 1 > "Music previous track" and a Long press > "Music play / pause" (or
Menu > Phone > Music on remote buttons, which opens the same list). Any button the AXS decoder
reports can take any of the three. The defaults are unchanged: paging is the owner's stated
default use.

## Pairing and the Phone menu

| | | |
|---|---|---|
| ![](../../tests/golden/ui/media_phone_menu.png) | ![](../../tests/golden/ui/media_pair_waiting.png) | ![](../../tests/golden/ui/media_pair_passkey.png) |
| Menu > Phone | Pair phone | the passkey |

Menu > Phone: state (Not paired / Not connected / Connecting / Connected), the paired phone's
name, Pair phone, Forget phone (when paired), Track change popup, Music on remote buttons.
Pair phone opens the pairing screen and a 2-minute window; the passkey appears when the iPhone
asks for it, and "Phone paired" closes the screen after 2.5 s (ble.md, "Pairing").

## Simulator

`sim/phone_emu.py` `FakePhone` serves AMS from a playlist (five tracks, one with a 70-character
title), plays (elapsed time, auto-advance after the track or `--phone-track-s`), answers
remote commands, offers "next" except on the last track, cuts Entity Update values to MTU - 6
with the Truncated flag and serves Entity Attribute reads. `python -m sim.run` (browser) starts
with it bonded, changing tracks every 60 s, so the popup shows in the browser; the page's
"iPhone (AMS)" buttons skip, pause, take the phone away, pair or forget.

## Tests

`.venv/bin/python -m pytest tests/test_phone_*.py -q`: parsers against the specification's
layouts (Entity Update with and without Truncated and a cut UTF-8 character, PlaybackInfo,
Remote Command lists, the registration and command bytes); `AmsMedia` state rules
(extrapolation, clamping, same title is not a new track); command choice from the offered
list; AMS over the emulated phone on the real Central (refusal before encryption, values,
commands, phone-side changes, "next" withdrawn on the last track, truncated values read back
at MTU 40 and 185); the popup (settling, first track quiet, waits behind an alert and gives
way to a new one, stale track dropped, music page and setting, golden images
`tests/golden/ui/media_*`); key feedback (sent, no phone, not offered, never over an alert);
assigning music actions to an AXS button; the Phone menu, the pairing screen and cancel; the
phone link end to end in the simulator (ble.md). `tests/test_phone_mpy.py` runs the parsers
and an AMS link under the MicroPython unix port.

## Not verified

Everything against a real iPhone: that AMS sends the current values right after registration
(the emulator does; if iOS does not, the music page stays empty until the next change), the
real Truncated cut points, PlaybackInfo formats from other players (Spotify, podcasts), command
latency, and that iOS keeps the link (and AMS) while the phone is locked in a pocket. Single
precision floats on the device: positions are fine to about 0.01 s over hours.
