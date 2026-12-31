# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn cues of a computed route (docs/design/routing.md, "Turn cues").

make(route) reads the junction records the search's trace wrote for every
graph node the route passes (c7route.trace: the turn there, how many other
exits a bicycle could take, the other exit nearest to straight ahead and
the one nearest to the exit taken, roundabout exits) and returns the cues:

    Cue.pt     index of the cue's point in route.pts
    Cue.kind   LEFT, RIGHT, ... (FIT course_point values; our own from 128,
               as docs/design/companion-app.md 5.1)
    Cue.exit   roundabout exit number, else 0
    Cue.then   the kind of a second cue less than MERGE_M after this one, told
               with it ("Left, then right"; 0: none), Cue.then_exit its exit
    Cue.name   the way after the cue ("Mare St", "A10"; "" unknown)
    Cue.d      metres from the start (set by the caller from the point's
               distance along the line it follows)

Rules:
- A cue is written at a junction (a node with another exit a bicycle could
  take) where the route turns more than STRAIGHT_DEG, a T-junction
  included. None where a named road is followed as the straightest exit
  however it bends, none for a bend of less than SLIGHT_DEG whose side road
  lies more than NEAR_DEG off the line, and none at a node with no other
  exit. Going nearly straight on while another exit is straighter still
  gives "keep left" / "keep right".
- Two exits within FORK_DEG of each other and of straight ahead: "keep
  left" / "keep right".
- A roundabout gives one cue where the route enters it, with the number of
  the exit taken, and none on it.
- Where riding ends: "Walk" (a way the bicycle is pushed along), "Steps",
  "Ferry"; "Ride" where it starts again.
- A cue less than MERGE_M before the next is told together with it, at the
  first one's place: "Left, then right" with the name of the way after the
  second (place(); review finding nav-4: the first used to be dropped, so a
  staggered junction announced only its second turn). A route starts with
  DEPART and ends with ARRIVE.

Runs on MicroPython 1.29 and CPython 3.11+.
"""

from c706.routing import fmt as F

LEFT = 6
RIGHT = 7
STRAIGHT = 8
SLIGHT_LEFT = 19
SHARP_LEFT = 20
SLIGHT_RIGHT = 21
SHARP_RIGHT = 22
U_TURN = 23
DEPART = 128
ARRIVE = 129
ROUNDABOUT = 130
KEEP_LEFT = 131
KEEP_RIGHT = 132
REJOIN = 133
WALK = 134
RIDE = 135
FERRY = 136
STEPS = 137

TEXT = {LEFT: "Left", RIGHT: "Right", STRAIGHT: "Straight on", SLIGHT_LEFT: "Slight left",
        SHARP_LEFT: "Sharp left", SLIGHT_RIGHT: "Slight right", SHARP_RIGHT: "Sharp right",
        U_TURN: "Turn round", DEPART: "Start", ARRIVE: "Arrive", ROUNDABOUT: "Roundabout",
        KEEP_LEFT: "Keep left", KEEP_RIGHT: "Keep right", REJOIN: "Rejoin the route",
        WALK: "Walk", RIDE: "Ride", FERRY: "Ferry", STEPS: "Steps"}
# what a field shows in a narrow cell
SHORT = {LEFT: "Left", RIGHT: "Right", STRAIGHT: "Straight", SLIGHT_LEFT: "Slight L",
         SHARP_LEFT: "Sharp L", SLIGHT_RIGHT: "Slight R", SHARP_RIGHT: "Sharp R",
         U_TURN: "U-turn", DEPART: "Start", ARRIVE: "Arrive", ROUNDABOUT: "Rbt",
         KEEP_LEFT: "Keep L", KEEP_RIGHT: "Keep R", REJOIN: "Rejoin", WALK: "Walk",
         RIDE: "Ride", FERRY: "Ferry", STEPS: "Steps"}

STRAIGHT_DEG = 25
SLIGHT_DEG = 55
SHARP_DEG = 125
UTURN_DEG = 160
NEAR_DEG = 60
FORK_DEG = 35
FORK_CLEAR_DEG = 20           # a side road this far off straight is no fork of a named road
MERGE_M = 15.0
NO_ANGLE = 0x7FFF


class Cue:
    def __init__(self, pt, kind, name="", exit_=0):
        self.pt = pt
        self.kind = kind
        self.name = name
        self.exit = exit_
        self.then = 0
        self.then_exit = 0
        self.d = 0.0

    def text(self, short=False):
        """'Left', 'Left, then right'; short: 'Left', 'Left, Right'."""
        return text(self.kind, self.exit, short, self.then, self.then_exit)

    def __repr__(self):
        return "<Cue %s %r at %d m>" % (self.text(), self.name, int(self.d))


def text(kind, exit_=0, short=False, then=0, then_exit=0):
    """'Left', 'Roundabout, exit 2', ...; with a second cue `then` told with
    it: 'Left, then right' (short: 'Left, Right')."""
    t = (SHORT if short else TEXT).get(kind, "")
    if kind == ROUNDABOUT and exit_:
        t = ("%s %d" if short else "%s, exit %d") % (t, exit_)
    if then:
        t2 = text(then, then_exit, short)
        if short:
            return "%s, %s" % (t, t2)
        return "%s, then %s" % (t, t2[0].lower() + t2[1:])
    return t


def by_angle(turn):
    """The cue kind for a turn of `turn` degrees (right positive)."""
    a = turn if turn >= 0 else -turn
    if a < STRAIGHT_DEG:
        return STRAIGHT
    if a > UTURN_DEG:
        return U_TURN
    if turn > 0:
        return SLIGHT_RIGHT if a < SLIGHT_DEG else (SHARP_RIGHT if a > SHARP_DEG else RIGHT)
    return SLIGHT_LEFT if a < SLIGHT_DEG else (SHARP_LEFT if a > SHARP_DEG else LEFT)


def _mode(attr):
    """0 ridden, 1 walked, 2 steps, 3 ferry."""
    c = attr & F.CLS_MASK
    if c < F.CLS_PUSH:
        return 0
    return c - F.CLS_PUSH + 1


_MODE_CUE = (RIDE, WALK, STEPS, FERRY)


def _junction(turn, other, dev, side, same_name):
    """The cue kind at a junction, or None."""
    if other <= 0 or turn == NO_ANGLE:
        return None
    a = turn if turn >= 0 else -turn
    d = NO_ANGLE if dev == NO_ANGLE else (dev if dev >= 0 else -dev)
    s = NO_ANGLE if side == NO_ANGLE else (side if side >= 0 else -side)
    straightest = d == NO_ANGLE or a <= d
    # a fork: the exit taken and another one both near straight ahead
    if a <= FORK_DEG and s <= FORK_DEG and d <= FORK_DEG:
        if not (straightest and same_name and d >= FORK_CLEAR_DEG):
            return KEEP_LEFT if side > 0 else KEEP_RIGHT
    if a < STRAIGHT_DEG:
        if not straightest:
            # nearly straight on while another exit is straighter still
            return KEEP_LEFT if dev > turn else KEEP_RIGHT
        return None
    if straightest and same_name:
        return None                # the named road bends; side roads leave it
    if straightest and a < SLIGHT_DEG and d > NEAR_DEG:
        return None                # a bend; the side road is well off the line
    return by_angle(turn)


def make(route, trec=10):
    """-> [Cue] of a routing.router.Route, in route order (Cue.d not set)."""
    out = [Cue(0, DEPART, route.e_name[0] if route.e_name else "")]
    recs = route.recs
    n = route.nodes
    e_attr = route.e_attr
    e_name = route.e_name
    npts = len(route.pts) // 2
    i = 0
    while i < n and recs is not None:
        r = trec * i
        attr = recs[r + 1]
        if attr < 0:
            break
        a_in = e_attr[i]
        nm_in = e_name[i]
        nm = e_name[i + 1]
        pt = recs[r + 4]
        rb_in = a_in & F.A_ROUNDABOUT
        rb_out = attr & F.A_ROUNDABOUT
        m_in = _mode(a_in)
        m_out = _mode(attr)
        if rb_out and not rb_in:
            # onto a roundabout: count the exits passed up to the one taken
            ex = 0
            j = i + 1
            leave_nm = ""
            while j < n:
                rj = trec * j
                aj = recs[rj + 1]
                ex += recs[rj + 9]
                if aj < 0 or not aj & F.A_ROUNDABOUT:
                    leave_nm = e_name[j + 1] if j + 1 < len(e_name) else ""
                    break
                j += 1
            out.append(Cue(pt, ROUNDABOUT, leave_nm, ex if ex > 0 else 1))
            i = j + 1
            continue
        if m_in != m_out:
            out.append(Cue(pt, _MODE_CUE[m_out], nm))
        elif not rb_in and m_out == 0:
            k = _junction(recs[r + 5], recs[r + 6], recs[r + 7], recs[r + 8],
                          nm == nm_in and nm != "")
            if k is not None:
                out.append(Cue(pt, k, nm))
        i += 1
    # the turn onto the destination's edge (the trace ends at the last node)
    if route.end_turn is not None and route.end_exits > 2 and len(e_attr) >= 2:
        a_in = e_attr[-2]
        a_out = e_attr[-1]
        if _mode(a_in) != _mode(a_out):
            out.append(Cue(route.e_pt[-1], _MODE_CUE[_mode(a_out)], e_name[-1]))
        else:
            k = by_angle(route.end_turn)
            if k != STRAIGHT:
                out.append(Cue(route.e_pt[-1], k, e_name[-1]))
    elif len(e_attr) >= 2 and _mode(e_attr[-2]) != _mode(e_attr[-1]):
        out.append(Cue(route.e_pt[-1], _MODE_CUE[_mode(e_attr[-1])], e_name[-1]))
    out.append(Cue(npts - 1 if npts else 0, ARRIVE, ""))
    return out


def place(cues, dist_m):
    """Set Cue.d from dist_m (metres along the line at each point index).
    A cue less than MERGE_M before the next is told together with it: the
    first is kept, at its place, with the second as its `then` and the name
    of the way after the second; the second is left out (DEPART and ARRIVE
    are never joined). Of three in a row the third stands alone.
    -> the cues kept."""
    n = len(dist_m)
    for c in cues:
        c.d = dist_m[c.pt] if c.pt < n else (dist_m[n - 1] if n else 0.0)
    out = []
    i = 0
    nc = len(cues)
    while i < nc:
        c = cues[i]
        out.append(c)
        i += 1
        if c.kind != DEPART and c.kind != ARRIVE and i < nc:
            nx = cues[i]
            if nx.kind != ARRIVE and nx.d - c.d < MERGE_M:
                c.then = nx.kind
                c.then_exit = nx.exit
                if nx.name:
                    c.name = nx.name
                i += 1                # told with the first
    return out
