"""Open out bends that are too tight for the game's street pieces.

A street piece is drawn half its width either side of its centre line, so where the centre line
turns on a radius smaller than that half width the inner kerb runs backwards: the corner
pinches to a point or folds over itself, and the game shows gravel or a stretched texture
there (check_net's kink, "kerb pinches"). Hill streets are full of such bends: a hairpin whose
real centre line turns on 5 or 6 m, a cul-de-sac's turning loop, a lane doubling back at the
top of a zigzag. fillet.py only rounds a corner at a single point, and leaves one of over 120
degrees alone; a real hairpin is drawn as several points a few metres apart.

ease() finds each stretch of a street where the line turns faster than a circle of the least
radius would (the piece's half width plus MARGIN), and lays that circle there instead. The
circle's far side is put on the bend's apex, or up to SHIFT_MAX back from it, and each leg
runs straight onto the circle from a point a little way back, so a gentle bend is simply
rounded and a hairpin whose legs are closer together than the circle is wide becomes a
teardrop, the way a real hairpin is widened on the outside. Of the circles that fit, the one
that keeps the new line nearest the old is used, and a bend that would have to move more than
DEV_MAX is left as it is. A junction on the bend moves onto the new line with it, and the
roads that meet there follow.

Every street it looks at is marked "eased", and netbuild.py puts their nodes at the ends of
each bend, in pieces as short as netbuild.TIGHT_SEG round it (netbuild's bends_fair: a 10 m
piece on a 10 m radius turns 57 degrees and its curve is tighter than the circle in the
middle; a 7 m one turns 40).

The default build does not use it (its files are kept as they are): make_networks.py turns it
on for the versions with tertiary roads and local streets.
"""
import math
import os
from collections import defaultdict

import numpy as np

import corners
import pointkey

KINDS = ("Basic Road", "Oneway Road", "Medium Road", "Small 4 Lane Road", "Small 3 Lane 1 Way Road",
         "Small 4 Lane 1 Way Road")
MARGIN = 2.0       # the least radius of a centre line is its piece's half width plus this (metres)
STEP = 1.0         # the line is sampled this often
SPAN = 3           # a bend is judged over this many samples either side of a point (6 m, about a piece)
OVER = 1.1         # tight: turning over 2 x SPAN more than this many times what the least circle would
MIN_TURN = 50.0    # a tight stretch turning less than this in all is a corner the pieces round off themselves
LEAD_MAX = 40.0    # a leg leaves the old line for the circle at most this far before the bend
FLARE_OK = 4.0     # ... at the first place it can do so turning less than this, in degrees,
FLARE_EASY = 12.0  # or else the first where it turns less than this,
FLARE_MAX = 30.0   # or else where it turns least, if that is no more than this
FLARE_COST = 0.4   # choosing a circle, a degree of turn where a leg leaves counts as this many metres off the old line
APART = 1.5        # the legs leave the old line where they are a piece's width and this apart, if the old
                   # line's legs get that far apart within LEAD_MAX: nearer the bend they would lie
                   # over each other, as a hairpin's legs drawn 8 m apart do
SHIFT_MAX = 12.0   # the circle's far side is at most this far back from the bend's apex,
SIDE_MAX = 6.0     # and its centre at most this far to either side of the bend's axis (legs that
                   # curve differently want the circle off to one side)
DEV_MAX = 9.0      # the new line is nowhere further than this from the old one, nor the old from the new
PIN_MOVE = 8.0     # a junction on the bend moves at most this far onto the new line
ARC_DEG = 8.0      # one point on the circle per this many degrees
SWEEP_MAX = 300.0  # a circle the line would run further round than this is no bend

key = pointkey.key


def radius(kind):
    return corners.half_width(kind) + MARGIN


def _wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def _tangent(Q, C, R, sense):
    """The point where a straight line from Q meets the circle (C, R) so as to run on round it
    turning the way sense says (+1 to the left), or None if Q is inside the circle."""
    dx, dz = C[0] - Q[0], C[1] - Q[1]
    d = math.hypot(dx, dz)
    if d <= R + 0.05:
        return None
    ang = math.atan2(dz, dx) - sense * math.asin(R / d)
    L = math.sqrt(d * d - R * R)
    return (Q[0] + L * math.cos(ang), Q[1] + L * math.sin(ang)), ang


def _dist_to(P, Q):
    """The distance from each point of P to the polyline Q."""
    P, Q = np.asarray(P, float), np.asarray(Q, float)
    a, b = Q[:-1][None], Q[1:][None]
    ab = b - a
    t = np.clip(((P[:, None] - a) * ab).sum(2) / np.maximum((ab * ab).sum(2), 1e-12), 0, 1)
    return np.hypot(*np.moveaxis(P[:, None] - (a + t[..., None] * ab), 2, 0)).min(1)


def _project(p, Q):
    """Where the polyline Q comes nearest to p: (distance, index of the piece, the point)."""
    Q = np.asarray(Q, float)
    a, b = Q[:-1], Q[1:]
    ab = b - a
    t = np.clip(((np.asarray(p) - a) * ab).sum(1) / np.maximum((ab * ab).sum(1), 1e-12), 0, 1)
    X = a + t[:, None] * ab
    d = np.hypot(X[:, 0] - p[0], X[:, 1] - p[1])
    i = int(np.argmin(d))
    return float(d[i]), i, (float(X[i, 0]), float(X[i, 1]))


def _regions(h, R):
    """The tight stretches of a line with headings h (one per STEP, unwrapped): (first sample,
    last sample) of each, where the line turns over 2 x SPAN samples more than OVER times what
    the least circle would, all one way."""
    n = len(h)
    if n < 2 * SPAN + 2:
        return []
    k = np.arange(n)
    turn = h[np.minimum(k + SPAN, n - 1)] - h[np.maximum(k - SPAN, 0)]
    tight = np.abs(turn) > OVER * 2 * SPAN * STEP / R
    out, i = [], 0
    while i < n:
        if not tight[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and tight[j + 1] and turn[j + 1] * turn[i] > 0:
            j += 1
        out.append((i, j))
        i = j + 1
    # two stretches turning the same way with a few metres between them are one bend
    merged = []
    for a, b in out:
        if merged and a - merged[-1][1] <= 2 * SPAN and turn[a] * turn[merged[-1][0]] > 0:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return merged


def _ease_line(pts, R, pins, lo_free, hi_free):
    """pts with its tight bends opened out: (new points, {pinned key: new point}, bends eased,
    bends left). pins are the keys of points that other ways share (they move onto the new line).
    lo_free and hi_free say whether the line's first and last points may be left out of a new
    leg (never: they stay where they are; a leg may start at them)."""
    P = np.asarray(pts, float)
    seg = np.hypot(*np.diff(P, axis=0).T)
    if seg.sum() < 4 * SPAN * STEP:
        return pts, {}, 0, []
    s = np.concatenate([[0.0], np.cumsum(seg)])
    L = float(s[-1])
    n = max(2, int(round(L / STEP)))
    sv = np.linspace(0.0, L, n + 1)
    step = L / n
    X = np.stack([np.interp(sv, s, P[:, 0]), np.interp(sv, s, P[:, 1])], 1)
    h = np.unwrap(np.arctan2(np.diff(X[:, 1]), np.diff(X[:, 0])))
    regions = _regions(h, R)
    if not regions:
        return pts, {}, 0, []
    at = lambda x: (float(np.interp(x, s, P[:, 0])), float(np.interp(x, s, P[:, 1])))
    head = lambda x: float(h[int(min(max(x / step, 0), len(h) - 1))])
    pin_arc = [(float(s[i]), key(p)) for i, p in enumerate(pts) if key(p) in pins and 0 < i < len(pts) - 1]
    done, left, moved = 0, [], {}
    spans = []          # (arc from, arc to, new points between, pins inside as (key, new point))
    floor = 0.0
    for r, (ka, kb) in enumerate(regions):
        i0, i1 = max(ka - SPAN - 1, 0), min(kb + SPAN + 1, len(h) - 1)
        theta = float(h[i1] - h[i0])
        if abs(math.degrees(theta)) < MIN_TURN:
            continue
        sense = 1.0 if theta > 0 else -1.0
        a, b = i0 * step, (i1 + 1) * step
        ceil_ = (max(regions[r + 1][0] - SPAN - 1, 0)) * step if r + 1 < len(regions) else L
        if a < floor - 1e-6 or b > ceil_ + 1e-6:
            left.append((at((a + b) / 2), "it runs into the bend before or after it"))
            continue
        u, v = (math.cos(h[i0]), math.sin(h[i0])), (math.cos(h[i1]), math.sin(h[i1]))
        ox, oz = u[0] - v[0], u[1] - v[1]
        on = math.hypot(ox, oz)
        if on < 1e-6:
            left.append((at((a + b) / 2), "it turns right round"))
            continue
        ox, oz = ox / on, oz / on
        half = h[i0] + theta / 2
        ia = i0 + int(np.argmax((h[i0:i1 + 1] - half) * sense >= 0))
        apex = at((ia + 0.5) * step)
        old = X[max(int(a / step) - int(LEAD_MAX / step) - 1, 0):int(b / step) + int(LEAD_MAX / step) + 2]

        def leg(C, arriving, D0=0.0):
            """Where a leg leaves the old line for the circle: (arc, point, tangent point, flare)."""
            best = easy = None
            for D in np.arange(D0, LEAD_MAX + 1e-9, STEP):
                x = a - D if arriving else b + D
                if (arriving and x < floor - 1e-6) or (not arriving and x > ceil_ + 1e-6):
                    break
                Q = at(x)
                tn = _tangent(Q, C, R, sense if arriving else -sense)
                if tn is None:
                    continue
                T, ang = tn
                # the old line's heading at Q, towards the bend
                hq = head(x - step) if arriving else head(x) + math.pi
                flare = abs(math.degrees(_wrap(ang - hq)))
                if best is None or flare < best[3]:
                    best = (x, Q, T, flare)
                if flare <= FLARE_OK:
                    return best
                if easy is None and flare <= FLARE_EASY:
                    easy = best
            return easy or (best if best and best[3] <= FLARE_MAX else None)

        # how far back the old line's legs are far enough apart for two pieces side by side
        room = min(LEAD_MAX, a - floor, ceil_ - b)
        D_sep = next((D for D in np.arange(0.0, room + 1e-9, STEP)
                      if math.dist(at(a - D), at(b + D)) >= 2 * (R - MARGIN) + APART), None)
        pick = None
        for e, side in ((e_, s_) for e_ in np.arange(0.0, SHIFT_MAX + 1e-9, 1.0)
                        for s_ in np.arange(-SIDE_MAX, SIDE_MAX + 1e-9, 2.0)):
            C = (apex[0] - (R + e) * ox - side * oz, apex[1] - (R + e) * oz + side * ox)
            l1 = l2 = None
            if D_sep:
                l1, l2 = leg(C, True, D_sep), leg(C, False, D_sep)
            if l1 is None or l2 is None:
                l1, l2 = leg(C, True), leg(C, False)
            if l1 is None or l2 is None:
                continue
            a1 = math.atan2(l1[2][1] - C[1], l1[2][0] - C[0])
            a2 = math.atan2(l2[2][1] - C[1], l2[2][0] - C[0])
            sweep = ((a2 - a1) * sense) % (2 * math.pi)
            if math.degrees(sweep) > SWEEP_MAX:
                continue
            m = max(2, int(math.ceil(math.degrees(sweep) / ARC_DEG)))
            arc = [(C[0] + R * math.cos(a1 + sense * sweep * k / m), C[1] + R * math.sin(a1 + sense * sweep * k / m))
                   for k in range(m + 1)]
            new = [l1[1]] + arc + [l2[1]]
            was = X[int(round(l1[0] / step)):int(round(l2[0] / step)) + 1]
            if len(was) < 2:
                continue
            dense = np.concatenate([np.linspace(p, q, 4, endpoint=False) for p, q in zip(new, new[1:])] + [[new[-1]]])
            dev = max(float(_dist_to(dense, was).max()), float(_dist_to(was, new).max()))
            cost = dev + FLARE_COST * max(l1[3], l2[3]) + 0.25 * abs(side)
            if dev <= DEV_MAX and (pick is None or cost < pick[0] - 0.25):
                pick = (cost, l1[0], l2[0], new)
        if pick is None:
            left.append((apex, "no circle fits within DEV_MAX of the old line with legs it can reach"))
            continue
        cost, x1, x2, new = pick
        # junctions on the bend move onto the new line
        inside, ok = [], True
        for x, k in pin_arc:
            if x1 + 1e-6 < x < x2 - 1e-6:
                d, i, q = _project(at(x), new)
                if d > PIN_MOVE:
                    ok = False
                    break
                inside.append((i, k, q))
        if not ok or len(inside) > 3:
            left.append((apex, "a junction on it would move too far, or it has over three"))
            continue
        for i, k, q in sorted(inside, key=lambda t: (-t[0], -math.dist(t[2], new[t[0]]))):
            if min(math.dist(q, new[i]), math.dist(q, new[i + 1])) < 0.02:
                q = min((new[i], new[i + 1]), key=lambda p: math.dist(p, q))
            else:
                new.insert(i + 1, q)
            moved[k] = q
        spans.append((x1, x2, new))
        floor = x2
        done += 1
    if not spans:
        return pts, {}, 0, left
    out, pos = [], 0.0
    for x1, x2, new in spans:
        out += [tuple(p) for p, x in zip(pts, s) if pos - 1e-9 <= x < x1 - 1e-6 and (pos == 0.0 or x > pos + 1e-6)]
        out += [(float(p[0]), float(p[1])) for p in new]
        pos = x2
    out += [tuple(p) for p, x in zip(pts, s) if x > pos + 1e-6]
    # the line's own ends stay exactly where they were
    out[0], out[-1] = tuple(pts[0]), tuple(pts[-1])
    clean = [out[0]]
    for p in out[1:]:
        if math.dist(p, clean[-1]) > 0.02:
            clean.append(p)
    if key(clean[-1]) != key(pts[-1]):
        clean.append(tuple(pts[-1]))
    return clean, moved, done, left


HOOK = 4.0         # a street that turns more than HOOK_TURN degrees within this of its end has a
HOOK_TURN = 100.0  # hook there (it starts a metre or two past the road it joins and comes back, or
                   # the join was drawn as a corner too small to see): the points of the hook go


def _dehook(ways, street, touch):
    """Take out the hooks at street ends (HOOK). The end and the line beyond the hook stay, so
    the street leaves its junction along the line it then follows; a hook with a junction on it
    is left. Returns the number taken out."""
    n = 0
    for i in sorted(street):
        for rev in (False, True):
            pts = ways[i]["pts"][::-1] if rev else list(ways[i]["pts"])
            if len(pts) < 4:
                continue
            P = np.asarray(pts, float)[:, :2]
            V = np.diff(P, axis=0)
            d = np.hypot(V[:, 0], V[:, 1])
            s = np.concatenate([[0.0], np.cumsum(d)])
            h = np.arctan2(V[:, 1], V[:, 0])
            turn = np.abs(np.degrees((np.diff(h) + math.pi) % (2 * math.pi) - math.pi))    # at pts[1:-1]
            last = max((k for k in range(1, len(pts) - 2) if s[k] <= HOOK), default=0)
            if not last or float(turn[:last].sum()) < HOOK_TURN:
                continue
            if any(len(touch.get(key(q), ())) > 1 for q in pts[1:last + 1]):
                continue
            pts = pts[:1] + pts[last + 1:]
            ways[i]["pts"] = pts[::-1] if rev else pts
            n += 1
    return n


def ease(ways, log=print):
    """ways with the tight bends of their streets opened out (see the top of the file). Streets
    that meet end to end with nothing else at the join are taken as one line, so a bend that
    OpenStreetMap splits between two ways is eased whole. Changes the ways in place and
    returns them."""
    touch, ends = defaultdict(set), defaultdict(list)
    for i, w in enumerate(ways):
        for k, p in enumerate(w["pts"]):
            touch[key(p)].add(i)
        ends[key(w["pts"][0])].append((i, True)); ends[key(w["pts"][-1])].append((i, False))
    ok = lambda w: (w["kind"] in KINDS and not w.get("tunnel") and not w.get("rbt") and not w.get("role")
                    and len(w["pts"]) >= 2)
    street = {i for i, w in enumerate(ways) if ok(w)}
    hooks = _dehook(ways, street, touch)
    if hooks:
        log(f"  {hooks} hook(s) at the ends of streets taken out")
    # a point that a way which is not a street shares (track at a level crossing, a tunnel
    # mouth, a roundabout) is never moved
    fixed = {k for k, t in touch.items() if any(i not in street for i in t)}

    def joint(k):
        e = ends.get(k, ())
        return (len(e) == 2 and len(touch[k]) == 2 and e[0][0] != e[1][0] and e[0][0] in street and e[1][0] in street
                and bool(ways[e[0][0]].get("bridge")) == bool(ways[e[1][0]].get("bridge")))

    seen, chains = set(), []
    for i in sorted(street):
        if i in seen:
            continue
        # walk back to the chain's start, then forward
        cur, rev = i, False
        for _ in range(len(ways)):
            k = key(ways[cur]["pts"][-1] if rev else ways[cur]["pts"][0])
            if not joint(k):
                break
            o = next(e for e in ends[k] if e[0] != cur)
            if o[0] == i:
                break
            cur, rev = o[0], o[1]
        chain = []
        for _ in range(len(ways)):
            if cur in seen:
                break
            seen.add(cur); chain.append((cur, rev))
            k = key(ways[cur]["pts"][0] if rev else ways[cur]["pts"][-1])
            if not joint(k):
                break
            o = next(e for e in ends[k] if e[0] != cur)
            cur, rev = o[0], not o[1]
        chains.append(chain)

    eased, left = 0, []
    remap = {}
    for chain in chains:
        pts, joints = [], []
        for i, rev in chain:
            wp = [tuple(remap.get(key(p), p)) for p in (ways[i]["pts"][::-1] if rev else ways[i]["pts"])]
            if pts:
                joints.append(key(pts[-1]))
                wp = wp[1:]
            pts += wp
        for i, _ in chain:
            ways[i]["eased"] = True      # netbuild lays every street's bends with nodes at their ends
        if len(pts) < 3:
            continue
        R = max(radius(ways[i]["kind"]) for i, _ in chain)
        pins = {key(p) for p in pts if len(touch.get(key(p), ())) > 1 or key(p) in joints}
        hard = {key(p) for p in pts if key(p) in fixed}
        if hard:
            # a bend with a point that mustn't move on it is left: cut the line there
            cut = [0] + [k for k, p in enumerate(pts) if key(p) in hard and 0 < k < len(pts) - 1] + [len(pts) - 1]
        else:
            cut = [0, len(pts) - 1]
        new, moved, d_all, l_all = [], {}, 0, []
        for c0, c1 in zip(cut, cut[1:]):
            part, mv, d, l = _ease_line(pts[c0:c1 + 1], R, pins, True, True)
            new += part if not new else part[1:]
            moved.update(mv); d_all += d; l_all += l
        eased += d_all; left += l_all
        if not d_all:
            continue
        # back into the chain's ways, cut at the joints (which may have moved)
        at_joint = [moved.get(k, k) for k in joints]
        idx, start = [0], 0
        for q in at_joint:
            j = next((k for k in range(start, len(new)) if key(new[k]) == key(q)), None)
            if j is None:
                j = min(range(start, len(new)), key=lambda k: math.dist(new[k], q))
            idx.append(j); start = j
        idx.append(len(new) - 1)
        if any(b - a < 1 for a, b in zip(idx, idx[1:])):
            eased -= d_all     # a way would be left with nothing: leave the chain
            left.append((new[len(new) // 2], "a way of the chain would be left with nothing"))
            continue
        for (i, rev), a, b in zip(chain, idx, idx[1:]):
            part = [tuple(p) for p in new[a:b + 1]]
            ways[i]["pts"] = part[::-1] if rev else part
            ways[i]["eased"] = True
        for k, q in moved.items():
            remap[k] = q
            fixed.add(key(q))      # a junction moves once: a later bend through it is left
    # the other ways at a junction that moved follow it
    if remap:
        for w in ways:
            if any(key(p) in remap for p in w["pts"]):
                w["pts"] = [tuple(remap.get(key(p), p)) for p in w["pts"]]
    log(f"  tight bends opened out to the least radius the pieces can show: {eased}; {len(left)} left as they are; "
        f"{len(remap)} junction(s) on a bend moved with it")
    if os.environ.get("NET_DEBUG"):
        for q, why in left:
            log(f"    bend left at ({q[0]:.0f},{q[1]:.0f}): {why}")
    return ways
