# SPDX-License-Identifier: GPL-3.0-or-later
"""Apple Media Service (AMS) client: the C706 is the Media Remote (MR), the
iPhone the Media Source. Decision 261227-224543-05; docs/design/media.md.

Byte layouts from Apple's "Apple Media Service Specification" (public):

  Service           89D3502B-0F36-433A-8EF4-C502AD55F8DC
  Remote Command    9B3C81D8-57B1-4A8A-B8DF-0E56F7CA51C2  write, notify
      write: one RemoteCommandID byte. notify: the RemoteCommandIDs the
      current player supports, one byte each (empty: none).
  Entity Update     2F7CABCE-808D-411F-9A0C-BB92BA96C102  write w/ resp, notify
      write: EntityID, AttributeID... (one entity per write) registers for
      updates. notify: EntityID, AttributeID, EntityUpdateFlags, value (UTF-8,
      no terminator); flag bit 0 (Truncated): the value was cut to fit
      the notification.
  Entity Attribute  C6B2F38C-23AB-46D8-A6AB-A3A870BBD5D7  write w/ resp, read
      write: EntityID, AttributeID; then a read returns the whole value
      (up to MTU - 1 bytes: MicroPython 1.29 has no long read).
  ATT errors: 0xA0 Invalid State, 0xA1 Invalid Command, 0xA2 Absent Attribute.
  Player: PlaybackInfo is "state,rate,elapsed" (state 0 paused, 1 playing,
  2 rewinding, 3 fast-forwarding; rate a float; elapsed seconds at the time
  of the update); Volume "0.0".."1.0". Track Duration in seconds ("212.5").
  The phone requires an encrypted link for all three characteristics.

AmsMedia(Media) keeps media.state as c706.phone.media documents and adds:
  state.commands     RemoteCommandIDs the phone offers now (None: not known yet)
  state.track_seq    incremented when title or artist changes (track popup)
  state.player       the player app's name ('Music', 'Spotify', ...)
"""

import asyncio

from c706 import compat
from c706.compat import const
from c706.phone.media import COMMANDS, Media

AMS_SERVICE = "89d3502b-0f36-433a-8ef4-c502ad55f8dc"
REMOTE_COMMAND = "9b3c81d8-57b1-4a8a-b8df-0e56f7ca51c2"
ENTITY_UPDATE = "2f7cabce-808d-411f-9a0c-bb92ba96c102"
ENTITY_ATTRIBUTE = "c6b2f38c-23ab-46d8-a6ab-a3a870bbd5d7"

# RemoteCommandID
CMD_PLAY = const(0)
CMD_PAUSE = const(1)
CMD_TOGGLE = const(2)
CMD_NEXT = const(3)
CMD_PREV = const(4)
CMD_VOL_UP = const(5)
CMD_VOL_DOWN = const(6)
CMD_REPEAT = const(7)
CMD_SHUFFLE = const(8)
CMD_SKIP_FWD = const(9)
CMD_SKIP_BACK = const(10)
CMD_LIKE = const(11)
CMD_DISLIKE = const(12)
CMD_BOOKMARK = const(13)

# EntityID
ENT_PLAYER = const(0)
ENT_QUEUE = const(1)
ENT_TRACK = const(2)

# AttributeIDs
PLAYER_NAME = const(0)
PLAYER_PLAYBACK = const(1)
PLAYER_VOLUME = const(2)
QUEUE_INDEX = const(0)
QUEUE_COUNT = const(1)
QUEUE_SHUFFLE = const(2)
QUEUE_REPEAT = const(3)
TRACK_ARTIST = const(0)
TRACK_ALBUM = const(1)
TRACK_TITLE = const(2)
TRACK_DURATION = const(3)

FLAG_TRUNCATED = const(0x01)

ERR_INVALID_STATE = const(0xA0)
ERR_INVALID_COMMAND = const(0xA1)
ERR_ABSENT_ATTRIBUTE = const(0xA2)

PLAYBACK_PAUSED = const(0)
PLAYBACK_PLAYING = const(1)
PLAYBACK_REWINDING = const(2)
PLAYBACK_FAST_FORWARD = const(3)

# media.command() names -> RemoteCommandID
COMMAND_IDS = {"play_pause": CMD_TOGGLE, "next": CMD_NEXT, "prev": CMD_PREV,
               "vol_up": CMD_VOL_UP, "vol_down": CMD_VOL_DOWN}

TRACK_ATTRS = (TRACK_ARTIST, TRACK_ALBUM, TRACK_TITLE, TRACK_DURATION)
PLAYER_ATTRS = (PLAYER_NAME, PLAYER_PLAYBACK, PLAYER_VOLUME)
TEXT_MAX = const(200)          # characters kept of a title / artist / album


# ---- pure parsers (unit-tested against the specification's layouts) -------


def utf8_trim(b):
    """Bytes without an incomplete UTF-8 sequence at the end (a truncated
    value may stop inside a character)."""
    n = len(b)
    i = n - 1
    k = 0
    while i >= 0 and k < 4 and (b[i] & 0xC0) == 0x80:
        i -= 1
        k += 1
    if i < 0:
        return bytes(b)
    lead = b[i]
    need = 1
    if lead >= 0xF0:
        need = 4
    elif lead >= 0xE0:
        need = 3
    elif lead >= 0xC0:
        need = 2
    if lead >= 0xC0 and n - i < need:
        return bytes(b[:i])
    return bytes(b)


def decode_text(b):
    """UTF-8 text of a value; bytes that do not decode become '?'."""
    b = utf8_trim(b)
    try:
        return b.decode("utf-8")
    except (UnicodeError, ValueError):
        return "".join(chr(x) if 32 <= x < 127 else "?" for x in b)


def parse_entity_update(data):
    """(entity, attribute, flags, value text) or None when shorter than 3 bytes."""
    if data is None or len(data) < 3:
        return None
    return (data[0], data[1], data[2], decode_text(bytes(data[3:])))


def parse_float(s):
    """float of a decimal string, None for '' or rubbish."""
    if s is None:
        return None
    s = s.strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_playback_info(s):
    """(state, rate, elapsed) from "state,rate,elapsed"; missing parts None.
    An empty string (no player) gives (None, None, None)."""
    parts = s.split(",") if s else []
    st = None
    if parts:
        try:
            st = int(parts[0].strip())
        except ValueError:
            st = None
    rate = parse_float(parts[1]) if len(parts) > 1 else None
    el = parse_float(parts[2]) if len(parts) > 2 else None
    return (st, rate, el)


def parse_remote_commands(data):
    """List of RemoteCommandIDs from a Remote Command notification."""
    return [b for b in bytes(data) if b <= CMD_BOOKMARK]


def entity_update_cmd(entity, attrs):
    return bytes((entity,)) + bytes(attrs)


def entity_attribute_cmd(entity, attr):
    return bytes((entity, attr))


def remote_command(cmd):
    return bytes((cmd,))


# ---- the backend -------------------------------------------------------------


class AmsMedia(Media):
    """Media backend over AMS on the phone link.

    attach(conn) after the link is encrypted (c706.phone.link does it);
    detach() when it drops. ticks: a ticks_ms function (the HAL clock), for
    position extrapolation; spawn: asyncio.create_task by default."""

    def __init__(self, ticks=None, log=None, spawn=None):
        Media.__init__(self)
        self.ticks = ticks if ticks is not None else compat.ticks_ms
        self.log = log
        self.spawn = spawn if spawn is not None else asyncio.create_task
        self.conn = None
        self.rc = None
        self.eu = None
        self.ea = None
        s = self.state
        s.commands = None
        s.track_seq = 0
        s.player = ""
        s.status = "No phone connected"
        self._t_pos = None          # ticks when position_s was set
        self._rate = 1.0
        self._fetching = []          # attributes being read through Entity Attribute
        self.updates = 0
        self.sent = []               # RemoteCommandIDs written (newest last, 16 kept)
        self.errors = 0

    def _log(self, msg):
        if self.log is not None:
            self.log("ams: " + msg)

    # ---- link life cycle -----------------------------------------------------

    async def attach(self, conn, timeout_ms=4000):
        """Discover AMS on the encrypted phone link and register for the
        track and player attributes. True when AMS is there."""
        self.conn = conn
        st = self.state
        try:
            gatt = await conn.discover(timeout_ms=timeout_ms, services=[AMS_SERVICE])
        except OSError as e:
            self._log("discover: %r" % (e,))
            self._set_status("Media service not available")
            return False
        svc = gatt.service(AMS_SERVICE)
        if svc is None:
            self._set_status("Phone has no media service")
            return False
        self.rc = svc.char(REMOTE_COMMAND)
        self.eu = svc.char(ENTITY_UPDATE)
        self.ea = svc.char(ENTITY_ATTRIBUTE)
        if self.rc is None or self.eu is None:
            self._set_status("Media service incomplete")
            return False
        try:
            await conn.subscribe(self.rc, self._on_rc)
            await conn.subscribe(self.eu, self._on_eu)
            await conn.write(self.eu, entity_update_cmd(ENT_TRACK, TRACK_ATTRS), True)
            await conn.write(self.eu, entity_update_cmd(ENT_PLAYER, PLAYER_ATTRS), True)
        except OSError as e:
            # GattError 0x05 / 0x0F: not encrypted yet; 0xA0: no player
            self._log("register: %r" % (e,))
            if getattr(e, "status", None) != ERR_INVALID_STATE:
                self._set_status("Media service not available")
                return False
        if conn is not self.conn or not conn.connected:
            return False
        st.connected = True
        st.status = "" if st.title else "Nothing playing"
        st.changed()
        return True

    def detach(self):
        self.conn = None
        self.rc = self.eu = self.ea = None
        s = self.state
        s.connected = False
        s.playing = False
        s.commands = None
        s.status = "No phone connected"
        self._fetching = []
        s.changed()

    def _set_status(self, text):
        s = self.state
        s.connected = False
        s.status = text
        s.changed()

    # ---- notifications (pump task) ---------------------------------------------

    def _on_rc(self, data):
        self.state.commands = parse_remote_commands(data)
        self.state.changed()

    def _on_eu(self, data):
        r = parse_entity_update(data)
        if r is None:
            return
        self.updates += 1
        ent, attr, flags, val = r
        if flags & FLAG_TRUNCATED and ent == ENT_TRACK and attr in (TRACK_TITLE, TRACK_ARTIST, TRACK_ALBUM):
            self._fetch(ent, attr)
        self.apply(ent, attr, val)

    def apply(self, ent, attr, val):
        """One attribute value into the state (also used for fetched values)."""
        s = self.state
        if ent == ENT_TRACK:
            if attr == TRACK_TITLE:
                v = val[:TEXT_MAX]
                if v != s.title:
                    s.title = v
                    s.track_seq += 1
            elif attr == TRACK_ARTIST:
                v = val[:TEXT_MAX]
                if v != s.artist:
                    s.artist = v
                    s.track_seq += 1
            elif attr == TRACK_ALBUM:
                s.album = val[:TEXT_MAX]
            elif attr == TRACK_DURATION:
                d = parse_float(val)
                s.duration_s = d if d is not None and d > 0 else None
            if s.connected:
                s.status = "" if s.title else "Nothing playing"
        elif ent == ENT_PLAYER:
            if attr == PLAYER_PLAYBACK:
                state, rate, el = parse_playback_info(val)
                s.playing = state == PLAYBACK_PLAYING or state == PLAYBACK_FAST_FORWARD
                self._rate = rate if rate is not None else (1.0 if s.playing else 0.0)
                s.position_s = el
                self._t_pos = self.ticks()
                s.updated_utc = None
            elif attr == PLAYER_VOLUME:
                v = parse_float(val)
                s.volume = None if v is None else max(0.0, min(1.0, v))
            elif attr == PLAYER_NAME:
                s.player = val[:40]
        s.changed()

    def _fetch(self, ent, attr):
        """Read a whole truncated value through Entity Attribute."""
        if self.ea is None or attr in self._fetching:
            return
        self._fetching.append(attr)
        self.spawn(self._fetch_task(ent, attr))

    async def _fetch_task(self, ent, attr):
        conn = self.conn
        try:
            if conn is None:
                return
            await conn.write(self.ea, entity_attribute_cmd(ent, attr), True)
            data = await conn.read(self.ea)
            if conn is self.conn:
                self.apply(ent, attr, decode_text(data))
        except OSError as e:
            self._log("entity attribute %d/%d: %r" % (ent, attr, e))
        finally:
            if attr in self._fetching:
                self._fetching.remove(attr)

    # ---- Media API -------------------------------------------------------------

    def available(self, name):
        """True when the phone offers this command now (or has not said)."""
        if not self.state.connected or name not in COMMANDS:
            return False
        cmds = self.state.commands
        if cmds is None:
            return True
        if name == "play_pause":
            return CMD_TOGGLE in cmds or CMD_PLAY in cmds or CMD_PAUSE in cmds
        return COMMAND_IDS[name] in cmds

    def command_id(self, name):
        cid = COMMAND_IDS.get(name)
        cmds = self.state.commands
        if name == "play_pause" and cmds is not None and CMD_TOGGLE not in cmds:
            cid = CMD_PAUSE if self.state.playing else CMD_PLAY
        return cid

    def command(self, name):
        """Send a remote command; True when it was handed to the link."""
        if not self.available(name) or self.conn is None or self.rc is None:
            return False
        cid = self.command_id(name)
        self.sent.append(cid)
        if len(self.sent) > 16:
            self.sent.pop(0)
        self.spawn(self._send(self.conn, cid))
        return True

    async def _send(self, conn, cid):
        try:
            await conn.write(self.rc, remote_command(cid), True)
        except OSError as e:
            self.errors += 1
            self._log("command %d: %r" % (cid, e))

    def position(self, now_utc=None):
        s = self.state
        if s.position_s is None:
            return None
        if not s.playing or self._t_pos is None:
            return s.position_s
        p = s.position_s + compat.ticks_diff(self.ticks(), self._t_pos) * self._rate / 1000.0
        if s.duration_s is not None and p > s.duration_s:
            p = s.duration_s
        if p < 0:
            p = 0.0
        return p
