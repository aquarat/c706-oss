# SPDX-License-Identifier: GPL-3.0-or-later
"""Media control interface used by the music page and the `music` source.

A backend (c706.phone.ams.AmsMedia: Apple Media Service over BLE) subclasses
Media and keeps `state` up to date; the UI only reads `state` and calls
`command()`.

    media.state            MediaState (always the same object; fields change)
    media.state.connected  True when a phone is connected
    media.state.title / .artist / .album     str ('' when unknown)
    media.state.playing    True / False
    media.state.position_s / .duration_s     float seconds or None
    media.state.volume     0.0..1.0 or None
    media.state.version    incremented on every change (cheap change check)
    media.state.status     short line for the UI when there is nothing to show
    media.state.track_seq  incremented when title or artist changes (track popup)
    media.state.commands   commands the phone offers now as AMS RemoteCommandIDs,
                           None when not known (then every command is tried)
    media.state.player     the player app's name, '' when unknown
    media.command(name)    'play_pause' | 'next' | 'prev' | 'vol_up' | 'vol_down';
                           returns True when sent
    media.available(name)  True when command(name) would be sent
    media.position(now_utc) position_s extrapolated while playing

The stub (NoMedia) reports "No phone connected" and ignores commands.
"""

COMMANDS = ("play_pause", "next", "prev", "vol_up", "vol_down")


class MediaState:
    def __init__(self):
        self.connected = False
        self.title = ""
        self.artist = ""
        self.album = ""
        self.playing = False
        self.position_s = None
        self.duration_s = None
        self.volume = None
        self.status = "No phone connected"
        self.version = 0
        self.updated_utc = None      # when position_s was last set
        self.track_seq = 0
        self.commands = None
        self.player = ""

    def changed(self):
        self.version += 1


class Media:
    """Base class: holds the state; backends override command()."""

    def __init__(self):
        self.state = MediaState()

    def command(self, name):
        return False

    def available(self, name):
        return self.state.connected and name in COMMANDS

    def position(self, now_utc=None):
        s = self.state
        if s.position_s is None:
            return None
        if not s.playing or now_utc is None or s.updated_utc is None:
            return s.position_s
        p = s.position_s + (now_utc - s.updated_utc)
        if s.duration_s is not None and p > s.duration_s:
            p = s.duration_s
        return p


class NoMedia(Media):
    """No backend: nothing connected, commands do nothing."""
    pass


class FakeMedia(Media):
    """In-memory player for the simulator and tests."""

    def __init__(self, title="", artist="", album="", duration_s=None):
        Media.__init__(self)
        s = self.state
        s.connected = True
        s.status = ""
        s.title = title
        s.artist = artist
        s.album = album
        s.duration_s = duration_s
        s.position_s = 0.0 if duration_s else None
        s.volume = 0.5
        self.log = []

    def command(self, name):
        if name not in COMMANDS:
            return False
        self.log.append(name)
        s = self.state
        if name == "play_pause":
            s.playing = not s.playing
        elif name == "vol_up":
            s.volume = min(1.0, (s.volume or 0.0) + 0.1)
        elif name == "vol_down":
            s.volume = max(0.0, (s.volume or 0.0) - 0.1)
        elif name in ("next", "prev"):
            s.position_s = 0.0 if s.duration_s else None
        s.changed()
        return True

    def set_track(self, title, artist="", album="", duration_s=None):
        """A new track (tests and the simulator's demo app)."""
        s = self.state
        s.title = title
        s.artist = artist
        s.album = album
        s.duration_s = duration_s
        s.position_s = 0.0 if duration_s else None
        s.track_seq += 1
        s.changed()
