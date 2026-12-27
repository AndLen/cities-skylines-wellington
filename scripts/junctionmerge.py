"""Merge or move street junctions that are really closer together than the game's pieces allow.

The game cuts every piece back from a junction to where its edges clear its neighbours' (the
corner rule, corners.py). A piece between two junctions survives only when it is longer than the
cut at each end and a little over: about 21 m between two square street junctions, 30 to 45 m
where a neighbour leaves at a shallow angle. Real streets often meet closer than that (a
staggered crossroads, a side street 15 m from a corner, two arms of a roundabout), and the piece
between is then drawn with its lanes backwards or its pavement torn. netbuild's knots and
shortfix's contract join some of these once the nodes are placed, but each can only swing whole
pieces about their far ends, and gives up where that would bend a road.

merge() works on the lines before any node is placed, after the last stage that moves them
(splay), where a leg can be bent gently over a taper. It changes a place only where the build
doesn't already draw it well: make_networks.merge_junctions builds the roads once as a trial
that writes nothing, eaten() finds the pieces the corner rule leaves nothing of, and only the
links within AT_NEAR of one of those are looked at. (Without that, changing every link the
lines alone show as too short made as many short pieces as it cured: netbuild joins most such
junctions cleanly itself, and a street moved a few metres takes them out of its reach. 1.5x
residential went from 5 short pieces to 10; 8 December 2026.) A link is the line from one junction (a
point three or more legs leave) to the next. For each link up to ACT_MAX long and shorter than
the cuts at its two ends plus SPAN (corners.junction_needs gives the cuts, so the threshold follows the pieces and the
angles, not the map), it tries, in game metres at every scale:

- the two junctions made one, at either of them or midway. Where the link is part of a road
  that carries on through a junction, that road is left as it lies and only the side streets
  slide along it; otherwise every leg of a moved junction is bent to the new point over a
  taper;
- a side street's junction moved along the through road away from the other junction, by as
  much as the link is short and MARGIN over (SPREAD_MAX at most). A roundabout's ring is a
  through road, so two arms too close along it are slid apart round it.

Each is tried on a copy of the lines around and judged by the same corner rule: the metres by
which the links there are too short (with MARGIN to spare: the cuts worked out from the lines
are a few metres out), and the metres of cut over LONG. A change must take GAIN off the first
and add nothing to the second, nor leave two legs of a junction within FORK degrees of each
other that weren't (it must make no shallow fork). Of those that pass, the one that leaves
least wrong and moves the lines least is kept (a metre still short counts as SHORT_COST
metres moved); nothing is changed where none passes. A change is also turned down where it
would move a line further than MOVE_MAX from where it lay, put a junction on ground more
than DY_MOVE higher or lower than it stood on, bring a moved line within OTHER_NEAR of a
line it doesn't meet, leave any junction or end around it unable to reach one it reached
before, one-way streets counted (_keeps_routes), or leave a link steeper than 50% across
what remains of it after the corner cuts. (A guard against bending a line more sharply within a piece's length was
tried on 8 December 2026: it saved one kink at true scale and cost three short pieces, so it
was taken out.)

No street is dropped except a short one that the merge leaves running from the new junction
back to itself, or doubling another beside it between the same two junctions, and then only
where traffic keeps every way it had: the one that stays is two-way or runs the same way, or
the two were the entry and exit of one two-way road, which the one that stays becomes (as
roundabout.py joins a pair that can't divide far enough out). So every route that existed
still does.

Never moved: roundabout rings (a street may slide along one), bridges, tunnels, track and
anything but streets. A junction that a motorway carriageway or ramp leaves is left alone
altogether: an interchange's ramp ends want their own layout. Two junctions whose ground
stands more than DY apart are not made one. A moved leg runs straight for its first CLEAR
metres (the game cuts the piece back about that far) and is back on its old line within
TAPER_K times the move.

Each change is printed as a line starting "  junction-merge:" with where, what and how far.
"""
import math
import os

import numpy as np

import corners
import pointkey

key = pointkey.key

ON = os.environ.get("NET_JMERGE", "1") != "0"
MOVES = ("Basic Road", "Oneway Road", "Small 4 Lane Road", "Small 3 Lane 1 Way Road", "Small 4 Lane 1 Way Road",
         "Medium Road")
HIGHWAYS = ("Highway", "Two Lane Highway", "Four Lane Highway", "Asymmetric Highway", "HighwayRamp")
SPAN = corners.SPAN      # a link must be this much longer than the cuts at its ends
MARGIN = 6.0             # ... and after a change, this much longer again (the estimate of a cut from the lines is
                         # a few metres out, and a link left just long enough is still eaten)
REACH = 80.0             # netbuild.JUNCTION_REACH: how far along a leg the corner rule looks
LONG = 30.0              # netbuild.JUNCTION_MOVE: a cut longer than this is a shallow fork
LINK_MAX = 70.0          # links longer than this are never too short for their cuts
ACT_MAX = 45.0           # ... and only those up to this long are changed
AT_NEAR = 20.0           # merge(at=...): a link is changed only if a piece the trial build left eaten is this near its line
MOVE_MAX = 14.0          # no junction moves further than this
SPREAD_MAX = 12.0        # ... nor slides further than this away from its neighbour
TAPER_MIN = 30.0         # a moved leg comes back to its old line over at least this far,
TAPER_K = 6.0            # or this many times the move,
TAPER_MAX = 84.0
SWING_K = 2.6            # ... and where its next junction is nearer, at least this many times the sideways move away
KEEP = 8.0               # ... with this much of it left beyond a move along it
CLEAR = 10.0             # a moved leg runs straight this far from its junction (the game cuts the piece back about as far)
DENSE = 6.0              # points this far apart along a taper
THROUGH = 30.0           # a leg carries on through a junction where another leaves within this of straight on
DY = 3.0                 # two junctions whose ground differs by more than this stay two
LOOP = 70.0              # a street left running from a junction back to itself, shorter than this, goes
DOUBLE = 70.0            # ... and one left doubling another between the same two junctions, both shorter than this
DOUBLE_NEAR = 18.0       # ... and nowhere further than this from it
NEAR = 90.0              # a change is judged on the links and legs within this of it
AROUND = 260.0           # ... with every way that comes within this
GAIN = 1.5               # a change must take this many metres off the links' shortfalls around,
LONG_SLACK = 0.5         # ... and add no more than this to the cuts over LONG (it must make no shallow fork)
SHORT_COST = 2.0         # choosing among changes, a metre of shortfall left counts as this many metres of line moved
ROUNDS = 3
FORK = 30.0              # two legs of a junction within this many degrees of each other, FORK_OUT along them,
FORK_OUT = 20.0          # are a shallow fork too,
FORK_COST = 2.0          # each degree under FORK counting as this many metres of cut over LONG
DY_MOVE = 1.5            # a junction is not moved to ground this much higher or lower than it stood on
STEEP = 0.5              # twice m_maxSlope (checks_extra.MAX_SLOPE): corner-to-corner grade limit
STEEP_DY = 0.5           # height steps up to this between a link's ends aren't judged steep
OTHER_NEAR = 17.0        # a moved line comes no closer than this to a line it doesn't meet (two streets' half
OTHER_LOSS = 1.0         # widths and a metre), or than it was less this
KNOT_NEAR = 18.0         # netbuild.JUNCTION_MERGE: two junctions closer than this, moved apart, may still stand too
KNOT_COST = 3.0          # close for their cuts, where netbuild would have made them one; so making them one is preferred by this much
LEGS_MAX = 6             # a junction of more legs than this is not made
DEBUG = None             # (x, z, radius): print every trial at the links near there


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _unit(v):
    n = math.hypot(v[0], v[1])
    return (v[0] / n, v[1] / n) if n > 1e-9 else (0.0, 0.0)


def _angle(u, v):
    return math.degrees(math.acos(max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1]))))


def _length(P):
    return sum(_dist(P[k], P[k + 1]) for k in range(len(P) - 1))


class _Net:
    """The ways (None where one has gone) with, for each point key, the (way, index) pairs there."""

    def __init__(self, ways):
        self.ways = ways
        self.occ = {}
        for i, w in enumerate(ways):
            if w is not None:
                for n, p in enumerate(w["pts"]):
                    self.occ.setdefault(key(p), []).append((i, n))
        self._legs = {}

    def legs(self, k):
        got = self._legs.get(k)
        if got is None:
            got = []
            for i, n in self.occ.get(k, ()):
                m = len(self.ways[i]["pts"])
                if n < m - 1:
                    got.append((i, n, 1))
                if n > 0:
                    got.append((i, n, -1))
            self._legs[k] = got
        return got

    def junctions(self):
        return [k for k, oc in self.occ.items() if len(oc) >= 2 and len(self.legs(k)) >= 3]

    def direction(self, leg, along=8.0):
        i, n, step = leg
        P = self.ways[i]["pts"]
        d, j = 0.0, n
        while 0 <= j + step < len(P) and d < along:
            d += _dist(P[j], P[j + step])
            j += step
        return _unit((P[j][0] - P[n][0], P[j][1] - P[n][1]))

    def link(self, leg, most=LINK_MAX):
        """From a junction along leg to the next junction: (its key, the length, the (way, index)
        pairs passed with both ends, the leg back from there), or None at a dead end or beyond most."""
        i, n, step = leg
        L, path, hops = 0.0, [(i, n)], 0
        while True:
            P = self.ways[i]["pts"]
            j = n + step
            if not 0 <= j < len(P):
                lg = self.legs(key(P[n]))
                rest = [l for l in lg if l != (i, n, -step)]
                hops += 1
                if len(lg) != 2 or len(rest) != 1 or hops > 50:
                    return None
                i, n, step = rest[0]
                path.append((i, n))
                continue
            L += _dist(P[n], P[j])
            n = j
            path.append((i, n))
            if L > most:
                return None
            k = key(P[n])
            if len(self.occ[k]) >= 2 and len(self.legs(k)) >= 3:
                return k, L, path, (i, n, -step)

    def through(self, k, leg):
        """The leg that carries leg's road on through junction k, or None."""
        lg = self.legs(k)
        if self.ways[leg[0]].get("rbt"):
            # a roundabout's ring carries on round, however tightly it turns
            ring = [l for l in lg if l != leg and self.ways[l[0]].get("rbt")]
            return ring[0] if len(ring) == 1 else None
        dirs = {l: self.direction(l) for l in lg}
        best = {l: min((m for m in lg if m != l), key=lambda m: _angle(dirs[l], (-dirs[m][0], -dirs[m][1]))) for l in lg}
        m = best[leg]
        if best[m] == leg and _angle(dirs[leg], (-dirs[m][0], -dirs[m][1])) < THROUGH:
            return m
        return None


def _needs(ways, piece_of):
    idx = [i for i, w in enumerate(ways) if w is not None]
    ws = [ways[i] for i in idx]
    net = _Net(ws)
    juncs = set(net.junctions())
    saved = (corners.NPTS, corners._T)
    corners.NPTS, corners._T = 41, np.linspace(0, 1, 41)
    out = {}
    try:
        for k in juncs:
            legs = []
            for e in net.legs(k):
                wi, i, step = e
                p = np.array(ws[wi]["pts"][i], float)
                far, prev, d, near, hops = p, p, 0.0, None, 0
                cwi, ci, cstep = wi, i, step
                while d < REACH:
                    pts = ws[cwi]["pts"]
                    if not 0 <= ci + cstep < len(pts):
                        ck = key(pts[ci])
                        if ck in juncs:
                            break
                        lg = net.legs(ck)
                        rest = [l for l in lg if l != (cwi, ci, -cstep)]
                        hops += 1
                        if len(lg) != 2 or len(rest) != 1 or hops > 50:
                            break
                        cwi, ci, cstep = rest[0]
                        continue
                    q = np.array(pts[ci + cstep], float)
                    prev = far
                    d += float(np.hypot(*(q - far)))
                    far = q
                    ci += cstep
                    if near is None and d >= 6.0:
                        near = q
                    if ws[cwi].get("rbt") and key(pts[ci]) in juncs:
                        break
                if d >= 1e-3:
                    near = far if near is None else near
                    legs.append((e, (p, far, corners._unit(near - p), corners._unit(prev - far)), piece_of(ws[wi])))
            if len(legs) < 3:
                continue
            for e, (p, far, dn, df), pc in legs:
                hw, mco = corners.half_width(pc), corners.min_offset(pc)
                others = [(corners.half_width(pc2), g2[2], g2[3], g2[1]) for e2, g2, pc2 in legs if e2 != e]
                c1 = corners.cut((p, far, dn, df, hw), True, others, False, mco)[0]
                c2 = corners.cut((p, far, dn, df, hw), False, others, False, mco)[0]
                out[(idx[e[0]], e[1], e[2])] = max(c1, c2)
    finally:
        corners.NPTS, corners._T = saved
    return out


def _faults(net, needs, near=None, span=SPAN):
    """The links too short for their cuts: (how short, length, key a, leg a, key b, leg b, path)."""
    out = []
    for k in net.junctions():
        if near is not None and min(_dist(k, c) for c in near) > NEAR:
            continue
        for leg in net.legs(k):
            got = net.link(leg)
            if got is None:
                continue
            k2, L, path, back = got
            if k2 == k:
                out.append((1000.0, L, k, leg, k2, back, path))     # a street back to its own junction
                continue
            if (k2, back) < (k, leg) and (near is None or min(_dist(k2, c) for c in near) <= NEAR):
                continue         # counted from its other end
            short = needs.get(leg, 0.0) + needs.get(back, 0.0) + span - L
            if short > 0:
                out.append((short, L, k, leg, k2, back, path))
    return out


def _wrong(net, needs, near, ground=None):
    """What is wrong near a place, in metres: (the links' shortfalls, the cuts over LONG)."""
    short = sum(f[0] for f in _faults(net, needs, near, SPAN + MARGIN))
    total = 0.0
    for (i, n, s), v in needs.items():
        if v > LONG and net.ways[i] is not None:
            p = net.ways[i]["pts"][n]
            if min(_dist(p, c) for c in near) <= NEAR:
                total += min(v, 120.0) - LONG
    js = [k for k in net.junctions() if min(_dist(k, c) for c in near) <= NEAR]
    for k in js:
        lg = net.legs(k)
        if len(lg) > LEGS_MAX:
            total += 1000.0
        # two legs leaving side by side lie in each other, whatever the corner rule cuts them to
        dirs = [net.direction(l, FORK_OUT) for l in lg]
        for x in range(len(lg)):
            for y in range(x + 1, len(lg)):
                a = _angle(dirs[x], dirs[y])
                if a < FORK:
                    total += FORK_COST * (FORK - a)
    if ground is not None and js:
        seen, pts, links = set(), set(js), []
        for k in js:
            for leg in net.legs(k):
                got = net.link(leg)
                if got is None or got[0] == k:
                    continue
                k2, L, path, back = got
                if (k2, back) in seen:
                    continue
                seen.add((k, leg))
                if any(net.ways[i].get("bridge") or net.ways[i].get("tunnel") for i, _ in path):
                    continue
                pts.add(k2)
                links.append((k, leg, k2, back, L))
        if links:
            plist = list(pts)
            gv = ground(np.array([p[0] for p in plist]), np.array([p[1] for p in plist]))
            gh = {p: float(v) for p, v in zip(plist, gv)}
            for k, leg, k2, back, L in links:
                left = L - needs.get(leg, 0.0) - needs.get(back, 0.0)
                dy = abs(gh[k2] - gh[k])
                if left >= SPAN and dy > STEEP_DY and dy / left > STEEP:
                    total += dy / STEEP - left
    return short, total


def _movable(w):
    # a line with no OpenStreetMap way behind it is one the build made itself (a link or a
    # connector), laid where it is for a reason: moving those cost an overlap each time at 1.75x
    return (w["kind"] in MOVES and w.get("osm") is not None and not w.get("bridge") and not w.get("tunnel")
            and not w.get("rbt") and not w.get("role") and not w.get("layer"))


def _taper(leg, d, stop):
    """leg: points from a junction outwards. The junction moved by d and the leg eased back onto
    its old line; stop is how far along it the next shared point is (inf where none). Returns the
    new points, or None where there is no room."""
    dn = math.hypot(d[0], d[1])
    if dn < 1e-6:
        return [tuple(p) for p in leg]
    total = _length(leg)
    T = min(max(TAPER_MIN, TAPER_K * dn), TAPER_MAX)
    T = min(T, stop, total)
    # the move's parts along and across the leg
    far, acc = leg[-1], 0.0
    for a, b in zip(leg, leg[1:]):
        acc += _dist(a, b)
        if acc >= min(T, 12.0):
            far = b
            break
    u = _unit((far[0] - leg[0][0], far[1] - leg[0][1]))
    par = d[0] * u[0] + d[1] * u[1]
    perp = abs(-d[0] * u[1] + d[1] * u[0])
    if T < SWING_K * perp or T < max(par, 0.0) + KEEP:
        return None
    # the leg up to T with points DENSE apart at most, and one at T
    out, s = [(leg[0], 0.0)], 0.0
    done = False
    rest = []
    for a, b in zip(leg, leg[1:]):
        if done:
            rest.append(b)
            continue
        L = _dist(a, b)
        end = s + L
        cutat = min(end, T)
        n = max(1, int(math.ceil((cutat - s) / DENSE))) if cutat > s + 1e-6 else 0
        for q in range(1, n + 1):
            t = s + (cutat - s) * q / n
            f = (t - s) / L if L > 1e-9 else 1.0
            out.append(((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f), t))
        if end > T + 1e-6:
            rest.append(b)
            done = True
        elif end >= T - 1e-6:
            done = True
        s = end
    new = []
    for p, t in out:
        if 0 < t < CLEAR and T >= 2 * CLEAR:
            continue                        # inside the junction's own cut the old line's small turns are left out
        x = min(t / T, 1.0) if T > 1e-9 else 1.0
        w = 1.0 - x * x * (3 - 2 * x)
        if t >= T - 1e-6:
            new.append((p[0], p[1]))        # back on the old line: the old point itself where there was one
        else:
            new.append((p[0] + d[0] * w, p[1] + d[1] * w))
    return new + [tuple(p) for p in rest]


class _Trial:
    """A change being made to a copy of some ways' points."""

    def __init__(self, net):
        self.net = net
        self.pts = {}        # way -> new points (None: gone)
        self.new = []        # ways added: (the way it was cut from, points)
        self.moved = 0.0     # the furthest a junction moved
        self.gone = []
        self.steps = []      # (from, to) of each point moved
        self.keepflags = {}  # way -> flags changed on the part of it that stays where it was cut

    def get(self, i):
        if i not in self.pts:
            self.pts[i] = [tuple(p) for p in self.net.ways[i]["pts"]]
        return self.pts[i]

    def stop(self, i, leg, k_from):
        """How far along leg (points outwards from a junction) the next shared point is."""
        s = 0.0
        for a, b in zip(leg, leg[1:]):
            s += _dist(a, b)
            kb = key(b)
            if kb != k_from and len(self.net.occ.get(kb, ())) >= 2:
                return s
        return math.inf

    def move(self, i, k, to, skip=()):
        """Way i's point at k moved to `to`, each side eased back but those in skip (+1, -1)."""
        w = self.net.ways[i]
        P = self.get(i)
        at = [n for n, p in enumerate(P) if key(p) == k]
        if len(at) != 1:
            return False
        n = at[0]
        d = (to[0] - P[n][0], to[1] - P[n][1])
        if math.hypot(*d) < 1e-6:
            return True
        if not _movable(w):
            return False
        self.moved = max(self.moved, math.hypot(*d))
        self.steps.append((tuple(P[n]), tuple(to)))
        fwd = P[n:]
        back = P[n::-1]
        if len(fwd) > 1 and 1 not in skip:
            fwd = _taper(fwd, d, self.stop(i, fwd, k))
            if fwd is None:
                return False
        else:
            fwd = [tuple(to)] + fwd[1:]
        if len(back) > 1 and -1 not in skip:
            back = _taper(back, d, self.stop(i, back, k))
            if back is None:
                return False
        else:
            back = [tuple(to)] + back[1:]
        self.pts[i] = back[::-1][:-1] + [tuple(to)] + fwd[1:]
        return True

    def tidy(self):
        for i, P in list(self.pts.items()):
            if P is None:
                continue
            out = []
            for p in P:
                if not out or key(out[-1]) != key(p):
                    out.append(p)
            if len(out) < 2:
                self.pts[i] = None
                self.gone.append(i)
            else:
                self.pts[i] = out

    def ways(self, idx):
        """The ways idx with the change made, and the added ones: (ways, the index in the net of each or None)."""
        out, ref = [], []
        for i in idx:
            w = self.net.ways[i]
            if w is None:
                continue
            if i in self.pts:
                if self.pts[i] is None:
                    continue
                w = dict(w, pts=self.pts[i], **self.keepflags.get(i, {}))
            out.append(w)
            ref.append(i)
        for src, P, flags in self.new:
            out.append(dict(self.net.ways[src], pts=P, **flags))
            ref.append(None)
        return out, ref


def _collapse(net, fault, where):
    """The link's two junctions made one at `where` ("a", "b" or "mid"): the link goes and every
    other leg of a moved junction is eased to the new point."""
    short, L, ka, lega, kb, legb, path = fault
    link_ways = {i for i, _ in path}
    if any(not _movable(net.ways[i]) for i in link_ways):
        return None
    for k in (ka, kb):
        if any(sum(1 for p in net.ways[i]["pts"] if key(p) == k) != 1 for i, _ in net.occ[k]):
            return None
    A = net.ways[lega[0]]["pts"][lega[1]]
    B = net.ways[legb[0]]["pts"][legb[1]]
    M = {"a": tuple(A), "b": tuple(B), "mid": ((A[0] + B[0]) / 2, (A[1] + B[1]) / 2)}[where]
    t = _Trial(net)
    # the link's own points go
    inner = {}
    for i, n in path[1:-1]:
        inner.setdefault(i, set()).add(n)
    for i, ns in inner.items():
        P = t.get(i)
        t.pts[i] = [p for n, p in enumerate(P) if n not in ns]
    # another short street between the same two junctions would run from the new one back to it
    for i, n in net.occ[ka]:
        w = net.ways[i]
        if (i not in link_ways and {key(w["pts"][0]), key(w["pts"][-1])} == {ka, kb} and _movable(w)
                and _length(w["pts"]) < LOOP and all(len(net.occ[key(p)]) < 2 for p in w["pts"][1:-1])):
            t.pts[i] = None
            t.gone.append(i)
    for k, leg, to in ((ka, lega, M), (kb, legb, M)):
        for i, n in net.occ[k]:
            if t.pts.get(i, 0) is None:
                continue
            skip = (leg[2],) if (i, n) == (leg[0], leg[1]) else ()
            if not t.move(i, k, to, skip):
                return None
    t.tidy()
    _unloop(t, key(M))
    return t


def _unloop(t, km):
    """A way the change leaves running from the junction at km back to it, with nothing joining
    it between, goes if it is shorter than LOOP."""
    for i, P in list(t.pts.items()):
        if P is None or key(P[0]) != km or key(P[-1]) != km:
            continue
        if _length(P) < LOOP and _movable(t.net.ways[i]) and all(
                len(t.net.occ.get(key(p), ())) < 2 for p in P[1:-1]):
            t.pts[i] = None
            t.gone.append(i)


def _split_side(t, k, keep_legs):
    """At junction k, the ways that hold both a leg to keep in place and one to move are cut in
    two there. Returns the (way or ("new", index), index of k in it) pairs of the legs to move."""
    net = t.net
    keep = {(i, n): s for i, n, s in keep_legs}
    moving = []
    for i, n in net.occ[k]:
        P = net.ways[i]["pts"]
        if (i, n) not in keep:
            moving.append((i, None))
            continue
        both = 0 < n < len(P) - 1
        through_both = both and sum(1 for i2, n2, s2 in keep_legs if (i2, n2) == (i, n)) == 2
        if not both or through_both:
            continue                    # only a leg to keep, or the through road itself
        s = keep[(i, n)]
        if not _movable(net.ways[i]):
            return None
        Q = t.get(i)
        at = [m for m, p in enumerate(Q) if key(p) == k]
        if len(at) != 1:
            return None
        m = at[0]
        if s == 1:      # the way's later part stays; its earlier part is the side street
            t.pts[i] = Q[m:]
            t.new.append((i, Q[:m + 1], {"clip_end": False}))
            t.keepflags[i] = {"clip_start": False}
        else:
            t.pts[i] = Q[:m + 1]
            t.new.append((i, Q[m:], {"clip_start": False}))
            t.keepflags[i] = {"clip_end": False}
        moving.append((("new", len(t.new) - 1), None))
    return moving


def _move_new(t, ref, k, to):
    """As _Trial.move, for a way the trial added."""
    src, P, flags = t.new[ref]
    at = [n for n, p in enumerate(P) if key(p) == k]
    if len(at) != 1 or at[0] not in (0, len(P) - 1):
        return False
    d = (to[0] - P[at[0]][0], to[1] - P[at[0]][1])
    if math.hypot(*d) < 1e-6:
        return True
    t.moved = max(t.moved, math.hypot(*d))
    t.steps.append((tuple(P[at[0]]), tuple(to)))
    leg = P if at[0] == 0 else P[::-1]
    leg = _taper(leg, d, t.stop(src, leg, k))
    if leg is None:
        return False
    t.new[ref] = (src, leg if at[0] == 0 else leg[::-1], flags)
    return True


def _insert(t, leg, s):
    """A point put on the line of leg (way, index, step), s metres along it from its junction;
    an existing point within a metre is used instead. Returns the point, or None beyond the
    way's end or the next shared point."""
    i, n, step = leg
    P0 = t.net.ways[i]["pts"]
    k0 = key(P0[n])
    P = t.get(i)
    at = [m for m, p in enumerate(P) if key(p) == k0]
    if len(at) != 1:
        return None
    m, acc = at[0], 0.0
    while 0 <= m + step < len(P):
        a, b = P[m], P[m + step]
        L = _dist(a, b)
        if acc + L >= s - 1e-6:
            if s - acc < 1.0 and acc > 0:
                return a
            if acc + L - s < 1.0:
                return None if len(t.net.occ.get(key(b), ())) >= 2 else b
            f = (s - acc) / L
            q = (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
            lo = min(m, m + step)
            t.pts[i] = P[:lo + 1] + [q] + P[lo + 1:]
            return q
        acc += L
        m += step
        if len(t.net.occ.get(key(P[m]), ())) >= 2:
            return None             # the next junction: no further
    return None


def _slide(net, k, road, to=None, along=None, t=None):
    """The side streets of junction k slid along the through road (road: its two legs at k) to
    the point `to`, or to `along` = (leg, metres) on the road. The road stays as it lies."""
    t = t or _Trial(net)
    merging = to is not None and len(net.occ.get(key(to), ())) >= 2
    moving = _split_side(t, k, road)
    if moving is None or not moving:
        return None
    if to is None:
        to = _insert(t, *along)
        if to is None:
            return None
    for ref, _ in moving:
        if isinstance(ref, tuple):
            if not _move_new(t, ref[1], k, to):
                return None
        elif not t.move(ref, k, to) and not (merging and _beside(t, ref, k, to)):
            return None
    t.tidy()
    return t


def _pair(net, i, j, far):
    """Way i is to go and way j beside it to stay, both whole ways to the junction at far.
    Returns the settings j takes on ({} for none), or None where traffic would lose a way: j is
    two-way already, or runs the same way as i; or the two are the entry and exit of one
    two-way road that divides at far, and j becomes that road (as roundabout.py joins a pair
    that can't divide far enough out)."""
    def sense(w):
        if not w.get("oneway"):
            return 0
        return 1 if key(w["pts"][0]) == far else -1
    wi, wj = net.ways[i], net.ways[j]
    si, sj = sense(wi), sense(wj)
    if sj == 0 or si == sj:
        return {}
    if not _movable(wj):
        return None
    if si == 0:
        return {"kind": wi["kind"], "oneway": False, "lanes": wi.get("lanes")}
    rest = [l for l in net.legs(far) if l[0] not in (i, j)]
    if len(rest) == 1 and not net.ways[rest[0][0]].get("oneway") and net.ways[rest[0][0]]["kind"] in MOVES:
        w = net.ways[rest[0][0]]
        return {"kind": w["kind"], "oneway": False, "lanes": w.get("lanes")}
    return None


def _whole(net, i, k):
    """Way i as a whole link from the junction at k: the junction at its other end, or None."""
    P = net.ways[i]["pts"]
    ends = (key(P[0]), key(P[-1]))
    if k not in ends or ends[0] == ends[1] or any(len(net.occ[key(p)]) >= 2 for p in P[1:-1]):
        return None
    far = ends[1] if ends[0] == k else ends[0]
    return far if len(net.legs(far)) >= 3 else None


def _beside(t, i, k, to):
    """Way i can't be eased from the junction at k to the one at `to`. Where it and a way from
    `to` both run whole to the same next junction, side by side and short, it goes instead."""
    net = t.net
    w = net.ways[i]
    if not _movable(w) or _dist(k, to) > DOUBLE_NEAR or _length(w["pts"]) > DOUBLE:
        return False
    far = _whole(net, i, k)
    if far is None:
        return False
    for leg in net.legs(key(to)):
        j = leg[0]
        if j == i or t.pts.get(j, 0) is None:
            continue
        got = net.link(leg, DOUBLE)
        if got is None or got[0] != far:
            continue
        if _whole(net, j, key(to)) == far:
            flags = _pair(net, i, j, far)
        else:
            # part of a longer way: it stays as it is, so it must carry i's traffic already
            wi, wj = net.ways[i], net.ways[j]
            si = 0 if not wi.get("oneway") else (1 if key(wi["pts"][0]) == far else -1)
            sj = 0 if not wj.get("oneway") else -leg[2]
            flags = {} if len({x for x, _ in got[2]}) == 1 and (sj == 0 or si == sj) else None
        if flags is None:
            continue
        t.pts[i] = None
        t.gone.append(i)
        if flags:
            t.get(j)
            t.keepflags[j] = dict(t.keepflags.get(j, {}), **flags)
        return True
    return False


def _undouble(t, net2, km, ref):
    """After a merge at km: where a moved street and another now both run from km to the same
    next junction, both shorter than DOUBLE and nothing joining either between, the moved one
    goes, if traffic keeps every way it had (the other is two-way, or runs the same way).
    net2 is the trial's local net and ref its ways' indices in the real net. Returns the local
    indices that go."""
    by = {}
    for leg in net2.legs(km):
        got = net2.link(leg, DOUBLE)
        if got is None or got[0] == km:
            continue
        ways_ = {i for i, _ in got[2]}
        if len(ways_) != 1:
            continue
        i = leg[0]
        P = net2.ways[i]["pts"]
        if not ({key(P[0]), key(P[-1])} == {km, got[0]} and len(got[2]) == len(P)):
            continue                 # only a whole way from one junction to the other
        by.setdefault(got[0], []).append((i, got[1]))
    drop = []
    for far, lst in by.items():
        if len(lst) < 2:
            continue
        moved = [x for x in lst if ref[x[0]] is None or ref[x[0]] in t.pts]
        kept = [x for x in lst if x not in moved] or lst[:1]
        for i, L in moved:
            if (i, L) in kept[:1] or not _movable(net2.ways[i]) or ref[i] is None:
                continue
            for j, _ in kept:
                if j == i or ref[j] is None or _drift(net2.ways[j]["pts"], net2.ways[i]["pts"]) > DOUBLE_NEAR:
                    continue
                flags = _pair(net2, i, j, far)
                if flags is not None:
                    drop.append((i, j, flags))
                    break
    return drop


def _candidates(net, fault, ground):
    """The changes worth trying at a link too short: (name, trial) pairs."""
    short, L, ka, lega, kb, legb, path = fault
    A = net.ways[lega[0]]["pts"][lega[1]]
    B = net.ways[legb[0]]["pts"][legb[1]]
    level = True
    if ground is not None:
        g = ground(np.array([A[0], B[0]]), np.array([A[1], B[1]]))
        level = abs(float(g[0]) - float(g[1])) <= DY
    ra, rb = net.through(ka, lega), net.through(kb, legb)
    out = []
    if level:
        # one junction: the side streets of one slid along the through road onto the other,
        # or (no through road there) everything eased to the one point
        if ra is not None:
            out.append(("a onto b", _slide(net, ka, (lega, ra), to=tuple(B))))
        else:
            out.append(("a onto b", _collapse(net, fault, "b")))
        if rb is not None:
            out.append(("b onto a", _slide(net, kb, (legb, rb), to=tuple(A))))
        else:
            out.append(("b onto a", _collapse(net, fault, "a")))
        if ra is not None and rb is not None and len({i for i, _ in path}) == 1:
            t = _Trial(net)
            mid = _insert(t, lega, L / 2)
            if mid is not None:
                t = _slide(net, ka, (lega, ra), to=mid, t=t)
                if t is not None:
                    t = _slide(net, kb, (legb, rb), to=mid, t=t)
                out.append(("midway", t))
        elif ra is None and rb is None:
            out.append(("midway", _collapse(net, fault, "mid")))
    # two junctions further apart
    d = min(short + MARGIN + 1.0, SPREAD_MAX)
    if ra is not None:
        out.append(("a away", _slide(net, ka, (lega, ra), along=(ra, d))))
    if rb is not None:
        out.append(("b away", _slide(net, kb, (legb, rb), along=(rb, d))))
    if ra is not None and rb is not None and d > 6:
        t = _slide(net, ka, (lega, ra), along=(ra, d / 2))
        if t is not None:
            t = _slide(net, kb, (legb, rb), along=(rb, d / 2), t=t)
        out.append(("both away", t))
    return [(nm, t) for nm, t in out if t is not None and t.moved <= MOVE_MAX]


def _around(net, boxes, pts, r=AROUND):
    lo = (min(p[0] for p in pts) - r, min(p[1] for p in pts) - r)
    hi = (max(p[0] for p in pts) + r, max(p[1] for p in pts) + r)
    hit = (boxes[:, 0] <= hi[0]) & (boxes[:, 2] >= lo[0]) & (boxes[:, 1] <= hi[1]) & (boxes[:, 3] >= lo[1])
    return [int(i) for i in np.nonzero(hit)[0] if net.ways[i] is not None]


def _box(w):
    P = np.asarray(w["pts"], float)
    return [P[:, 0].min(), P[:, 1].min(), P[:, 0].max(), P[:, 1].max()]


def _drift(old, new):
    """The furthest a new point lies from the old line."""
    O = np.asarray(old, float)
    worst = 0.0
    a, b = O[:-1], O[1:]
    ab = b - a
    den = np.maximum((ab ** 2).sum(1), 1e-12)
    for p in new:
        p = np.asarray(p, float)
        f = np.clip(((p - a) * ab).sum(1) / den, 0, 1)
        worst = max(worst, float(np.hypot(*(a + ab * f[:, None] - p).T).min()))
    return worst


def _dense(P, step=4.0):
    P = np.asarray(P, float)
    out = [P[:1]]
    for a, b in zip(P[:-1], P[1:]):
        n = max(1, int(math.ceil(float(np.hypot(*(b - a))) / step)))
        out.append(a + (b - a) * (np.arange(1, n + 1) / n)[:, None])
    return np.concatenate(out)


def _crowds(t, ways, idx):
    """Whether the trial brings a moved line closer than OTHER_NEAR to a line it doesn't meet,
    and closer than it was by more than OTHER_LOSS."""
    changed = [i for i, P in t.pts.items() if P is not None]
    if not changed:
        return False
    touched = set(t.pts) | {src for src, _, _ in t.new}
    lines = [(i, t.pts[i], ways[i]["pts"]) for i in changed] + [(src, P, ways[src]["pts"]) for src, P, _ in t.new]
    # the lines that meet none of the changed ones, before or after
    mine = {key(p) for _, P, old in lines for Q in (P, old) for p in Q}
    rest = [_dense(ways[j]["pts"]) for j in idx
            if j not in touched and ways[j] is not None and not any(key(p) in mine for p in ways[j]["pts"])]
    if not rest:
        return False
    R = np.concatenate(rest)
    for i, P, old in lines:
        if _drift(old, P) < 0.5:
            continue                # only a point put on it: it lies where it lay
        oldk = {key(p) for p in old}
        N = np.array([p for p in _dense(P) if key(p) not in oldk], float)
        if not len(N):
            continue
        near = lambda Q: np.hypot(Q[:, None, 0] - R[None, :, 0], Q[:, None, 1] - R[None, :, 1]).min(1)
        dn = near(N)
        k = int(np.argmin(dn))
        if dn[k] < OTHER_NEAR:
            # as close as that already, round the same place?
            O = _dense(old)
            O = O[np.hypot(*(O - N[k]).T) < 40.0]
            was = float(near(O).min()) if len(O) else math.inf
            if dn[k] < min(was, OTHER_NEAR) - OTHER_LOSS:
                return True
    return False


def _graph(ways):
    """The ways as a directed graph of point keys (a one-way way runs from its first point to its
    last), with the keys where a way ends or two ways meet."""
    adj, seen, ends = {}, {}, set()
    for w in ways:
        K = [key(p) for p in w["pts"]]
        ends.update((K[0], K[-1]))
        for k in K:
            seen[k] = seen.get(k, 0) + 1
        for a, b in zip(K, K[1:]):
            adj.setdefault(a, set()).add(b)
            if not w.get("oneway"):
                adj.setdefault(b, set()).add(a)
    return adj, ends | {k for k, n in seen.items() if n >= 2}


def _reach(adj, start):
    got, todo = {start}, [start]
    while todo:
        for b in adj.get(todo.pop(), ()):
            if b not in got:
                got.add(b)
                todo.append(b)
    return got


def _keeps_routes(before, after):
    """Whether every route between the junctions and ends that the change leaves in place (the
    ways around it, before and after) still exists, each way's one-way sense kept. (8 December
    2026: a merge on Pinelands Avenue's one-way loop at 1.5x left a pocket that could be left but
    not entered; check_routes found it in the built file.)"""
    adj0, keys0 = _graph(before)
    adj1, keys1 = _graph(after)
    anchors = keys0 & (set(adj1) | keys1)
    for a in anchors:
        lost = (_reach(adj0, a) & anchors) - _reach(adj1, a)
        if lost:
            return False
    return True


def eaten(lines):
    """The pieces of a trial build (netbuild.build's lines, one per piece) that the game's
    corner rule leaves less than corners.SPAN of: [(x, z)] of their middles. Each line is nine
    points along the piece's curve, so its ends can be read back, and its control point (the
    line's ctrl; before 11 December the lines were the quadratic's, and it was read from their
    middle point)."""
    segs, ids = [], {}

    def node(p):
        return ids.setdefault((round(p[0], 2), round(p[1], 2), round(p[2], 2)), len(ids))
    for n, ln in enumerate(lines):
        A, M, B = (np.array(ln[q], float) for q in (0, len(ln) // 2, len(ln) - 1))
        C = 2 * M - (A + B) / 2
        if getattr(ln, "ctrl", None) is not None:
            C = np.array([ln.ctrl[0], C[1], ln.ctrl[1]])
        c1 = A + 2 / 3 * (C - A)
        c2 = B + 2 / 3 * (C - B)
        c1[1] = A[1] + (B[1] - A[1]) / 3
        c2[1] = A[1] + 2 * (B[1] - A[1]) / 3
        segs.append({"id": n, "a": node(A), "b": node(B), "prefab": ln.prefab,
                     "bez": [A.tolist(), c1.tolist(), c2.tolist(), B.tolist()],
                     "halfWidth": corners.half_width(ln.prefab), "invert": True})
    res, _ = corners.analyse({}, segs, None)
    return [(float(lines[sid][len(lines[sid]) // 2][0]), float(lines[sid][len(lines[sid]) // 2][2]))
            for sid, left, ca, cb in corners.short_pieces(res)]


def _to_path(p, net, path):
    """How far point p is from a link's line."""
    P = [net.ways[i]["pts"][n] for i, n in path]
    return _drift(P, [p]) if len(P) > 1 else _dist(p, P[0])


def merge(ways, piece_of, ground=None, log=print, at=None):
    """ways (the roads) with the junctions too close for the game's pieces made one or moved
    apart (see the top of the file). piece_of(way) gives a way's ground piece; ground(x, z) the
    land's height (arrays), or None not to look. at: None, or the places (x, z) where a trial
    build left a piece eaten (eaten()): then only the links within AT_NEAR of one are changed,
    so a place the build already draws well stays as it is. Returns a new list; the ways given
    are not changed."""
    ways = list(ways)
    net = _Net(ways)
    boxes = np.array([_box(w) for w in ways], float)
    done, tried = [], set()
    for rnd in range(ROUNDS):
        needs = _needs(ways, piece_of)
        todo = sorted(_faults(net, needs), key=lambda f: -f[0])
        found = len(todo)
        if at is not None:
            todo = [f for f in todo if any(abs(q[0] - f[2][0]) < 120 and abs(q[1] - f[2][1]) < 120
                                           and _to_path(q, net, f[6]) <= AT_NEAR for q in at)]
        if rnd == 0:
            log(f"  junction-merge: {found} link(s) between junctions shorter than the cuts at their ends"
                + (f", {len(todo)} of them where the trial build left one of its {len(at)} eaten piece(s)"
                   if at is not None else ""))
        changed = 0
        for f0 in todo:
            ka, kb = f0[2], f0[4]
            if (ka, kb) in tried or f0[1] > ACT_MAX:
                continue
            tried.add((ka, kb))
            if ka not in net.occ or kb not in net.occ:
                continue
            idx = _around(net, boxes, [ka, kb])
            sub = [ways[i] for i in idx]
            net1 = _Net(sub)
            needs1 = _needs(sub, piece_of)
            near = [ka, kb]
            now = [f for f in _faults(net1, needs1, near) if {f[2], f[4]} == {ka, kb} and f[2] != f[4]]
            if not now:
                continue
            before = _wrong(net1, needs1, near, ground)
            # the link as the whole net numbers it
            f = None
            for leg in net.legs(ka):
                got = net.link(leg)
                if got is not None and got[0] == kb and abs(got[1] - now[0][1]) < 0.01:
                    f = (now[0][0], got[1], ka, leg, kb, got[3], got[2])
                    break
            if f is None:
                continue
            if any(ways[l[0]]["kind"] in HIGHWAYS for k in (ka, kb) for l in net.legs(k)):
                continue        # an interchange's ramp ends and links want their own layout
            best = None
            dbg = DEBUG is not None and _dist(ka, DEBUG[:2]) < DEBUG[2]
            if dbg:
                log(f"    link ({ka[0]:.0f}, {ka[1]:.0f})-({kb[0]:.0f}, {kb[1]:.0f}) {f[1]:.1f} m, {f[0]:.1f} short, wrong {before[0]:.1f} + {before[1]:.1f}; "
                    f"through {net.through(ka, f[3]) is not None} {net.through(kb, f[5]) is not None}; "
                    f"kinds {[ways[l[0]]['kind'] + ('*' if not _movable(ways[l[0]]) else '') for l in net.legs(ka)]} "
                    f"{[ways[l[0]]['kind'] + ('*' if not _movable(ways[l[0]]) else '') for l in net.legs(kb)]}")
            for name, t in _candidates(net, f, ground):
                if ground is not None and t.steps:
                    g = ground(np.array([x for st in t.steps for x in (st[0][0], st[1][0])]),
                               np.array([x for st in t.steps for x in (st[0][1], st[1][1])]))
                    if max(abs(float(g[q]) - float(g[q + 1])) for q in range(0, len(g), 2)) > DY_MOVE:
                        if dbg:
                            log(f"      {name}: the ground differs too much")
                        continue
                sub2, ref = t.ways(idx)
                net2 = _Net(sub2)
                near2 = near
                if name in ("a onto b", "b onto a", "midway"):
                    # the merged junction: the nearest junction to the link's middle
                    mid = ((ka[0] + kb[0]) / 2, (ka[1] + kb[1]) / 2)
                    js = [k for k in net2.junctions() if _dist(k, mid) <= f[1]]
                    for km in js:
                        for li, lj, flags in _undouble(t, net2, km, ref):
                            gi, gj = ref[li], ref[lj]
                            if t.pts.get(gi, 0) is None or t.pts.get(gj, 0) is None:
                                continue
                            t.pts[gi] = None
                            t.gone.append(gi)
                            if flags:
                                t.get(gj)
                                t.keepflags[gj] = dict(t.keepflags.get(gj, {}), **flags)
                    if t.gone:
                        sub2, ref = t.ways(idx)
                        net2 = _Net(sub2)
                after = _wrong(net2, _needs(sub2, piece_of), near2, ground)
                drift = max([_drift(ways[i]["pts"], P) for i, P in t.pts.items() if P is not None]
                            + [_drift(ways[src]["pts"], P) for src, P, _ in t.new] + [0.0])
                score = SHORT_COST * after[0] + after[1] + drift
                if name.endswith("away") and f[1] < KNOT_NEAR:
                    score += KNOT_COST
                if dbg:
                    log(f"      {name}: short {after[0]:.1f}, long {after[1]:.1f}, drift {drift:.1f}, moved {t.moved:.1f}, gone {t.gone}, "
                        f"crowds {_crowds(t, ways, idx)}")
                if (after[0] <= before[0] - GAIN and after[1] <= before[1] + LONG_SLACK and drift <= MOVE_MAX
                        and (best is None or score < best[0]) and not _crowds(t, ways, idx)
                        and _keeps_routes(sub, sub2)):
                    best = (score, name, t, after, drift)
            if best is None:
                continue
            score, name, t, after, drift = best
            # the change made
            names = sorted({str(ways[i].get("osm")) for i in t.pts if ways[i] is not None})
            gone = sorted({str(ways[i].get("osm")) for i in t.gone})
            added = [dict(ways[src], pts=[tuple(p) for p in P], **flags) for src, P, flags in t.new]
            for i, P in t.pts.items():
                for n, p in enumerate(ways[i]["pts"]):
                    oc = net.occ[key(p)]
                    oc.remove((i, n))
                    if not oc:
                        del net.occ[key(p)]
                if P is None:
                    ways[i] = None
                    boxes[i] = [1e9, 1e9, -1e9, -1e9]
                else:
                    ways[i] = dict(ways[i], pts=[tuple(p) for p in P], **t.keepflags.get(i, {}))
                    ways[i].pop("real", None)      # realstruct.annotate's, for the line as it lay
                    boxes[i] = _box(ways[i])
                    for n, p in enumerate(P):
                        net.occ.setdefault(key(p), []).append((i, n))
            for w in added:
                w.pop("real", None)
                ways.append(w)
                i = len(ways) - 1
                boxes = np.vstack([boxes, [_box(w)]])
                for n, p in enumerate(w["pts"]):
                    net.occ.setdefault(key(p), []).append((i, n))
            net._legs = {}
            changed += 1
            what = {"a onto b": "made one", "b onto a": "made one", "midway": "made one midway",
                    "a away": "moved apart", "b away": "moved apart", "both away": "moved apart"}[name]
            done.append(name)
            log(f"  junction-merge: at ({(ka[0] + kb[0]) / 2:.0f}, {(ka[1] + kb[1]) / 2:.0f}) junctions "
                f"({ka[0]:.0f}, {ka[1]:.0f}) and ({kb[0]:.0f}, {kb[1]:.0f}), {f[1]:.1f} m apart and {f[0]:.1f} m short, "
                f"{what} ({name}): junction moved {t.moved:.1f} m, lines up to {drift:.1f} m from where they lay, "
                f"short by {before[0]:.1f} -> {after[0]:.1f} m around; ways {', '.join(names)}"
                + (f"; dropped {', '.join(gone)}" if gone else "")
                + ("; " + ", ".join(f"{ways[i].get('osm')} now {fl['kind']} both ways" for i, fl in t.keepflags.items()
                                    if "kind" in fl) if any("kind" in fl for fl in t.keepflags.values()) else ""))
        if not changed:
            break
    left = len(_faults(net, _needs(ways, piece_of)))
    one = sum(1 for n in done if n in ("a onto b", "b onto a", "midway"))
    log(f"  junction-merge: {one} pair(s) of junctions made one, {len(done) - one} moved apart; "
        f"{left} link(s) still shorter than their cuts")
    return [w for w in ways if w is not None]
