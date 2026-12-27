"""Make roundabouts round, or turn tiny ones into plain intersections.

OpenStreetMap draws a roundabout as a ring of short one-way ways, often only roughly round,
and many in Wellington and the Hutt are only 10 to 15 m across. The game's roads are 16 m
wide, so a ring that small comes out as a knot of overlapping pieces. Each ring is found from
the ways tagged junction=roundabout:

- a painted mini-roundabout, under DOT_RADIUS, becomes a single node at its centre, where the
  roads that met it now meet each other. So does a ring that serves only one road, like the
  Bracken Road roundabout at the top of Newlands Road was before ring_arms in make_networks.py
  built its side streets;
- a ring that is roughly round is redrawn as a true circle through its centre, at its average
  radius but at least MIN_RADIUS so the game's pieces fit, with a point every STEP metres and a
  node wherever a road joins it, and at least three nodes. That includes a ring with only two
  of its roads built, like Calabar Road's or Burma Road's: it stays a roundabout, true to
  form, rather than becoming a bend (make_networks.ring_arms has already given most such
  rings stubs of their real side streets, so few are left with two). Where those two roads
  come from the same side, at the bottom of a hairpin like Kelburn Parade's at Glasgow Street, the ring grows away from them
  instead of round its own centre, so they meet it across its edge rather than along it.
  Each road that joins it is moved onto the circle, losing any
  of its points that fall inside. A single road joins at the point where it crosses the circle
  (CROSS_JOIN; _cross_angle), not at the angle of its end on OpenStreetMap's smaller ring, so it
  meets the circle across its edge: bent round to meet it along the edge, one of its turns was
  a hairpin that Traffic Manager refused, as at The Parade's ring at Reef Street. It stays on the ground unless it is mostly on bridges in
  OpenStreetMap, like Dowse Drive's over SH2;
- a ring that isn't round, or is bigger than MAX_RADIUS, like the one-way loop round the Basin
  Reserve, keeps its shape.

The ring runs the way OpenStreetMap draws it, which in New Zealand is clockwise. The direction
comes from the signed area of the ring's points, so a ring drawn as one closed way gets it
right too. (Netbuild later sets each one-way piece to drive from its first point to its last.)

A road that divides into an entry and an exit just before the ring (merge_pairs leaves such a
pair where the carriageways part) is laid out again: the point where it divides moves out to
SPLIT metres from the ring's edge if the road allows, and the entry and exit run straight from
there to the ring, either side of the road's line, so they meet the ring cleanly instead of
running along its edge or across it. Where the road can't divide far enough out, it meets the
ring as one two-way road, as most roundabouts in the game are built. So does one whose entry
and exit would leave the split at so narrow an angle that the game's junction there eats them
(_legs_eaten), as Newlands Road's would at Bracken Road; with JOIN_EATEN off, only on a ring
that ring_arms built.

A short one-way slip lane that runs past a redrawn ring from one of its roads to another, like
the eastbound lane at High Street and Kings Crescent, is dropped: once the ring is enlarged it
runs over the ring's edge, and the ring carries its traffic.

Each way is a dict with kind, pts, and "rbt" True for roundabout ways.
"""
import math
import pointkey

MIN_RADIUS = 18.0
DOT_RADIUS = 6.0    # real metres, as is MAX_RADIUS: on a bigger map (the 1.5x one) they are times its
                    # scale, so the same real rings are dots or loops; the rest are game metres
ROUND = 0.2         # a ring is round when its points' distances from the centre vary less than this share
MAX_RADIUS = 60.0   # a ring bigger than this, like the one-way loop round the Basin Reserve, keeps its shape
STEP = 6.0
RAISED_SHARE = 0.4  # a ring with at least this share of its length on bridges is raised whole
SPLIT = 30.0        # an entry and exit pair divides this far out from the ring's edge
MIN_SPLIT = 14.0    # and if it can't divide at least this far out, it meets the ring as one road
PAIR_REACH = 70.0   # carriageways longer than this are a divided road, left as drawn
ENTRY_GAP = 18.0    # an entry and an exit of one road meet the ring this far apart, along it
NEAR_SPLIT = 12.0   # a carriageway dead-ending this close to its partner's split joins it there
RING_CUT = 5.0      # about how far the game cuts an entry or exit back where it meets the ring
MERGE_GAP = 5.0    # roads that would meet the ring closer than this share one node
NEAR_JOIN = 20.0   # a road joining where it crosses the ring (CROSS_JOIN) keeps this far from the next
JOIN_EATEN = True   # every ring's entry and exit pair the game would eat meets it as one road, not only ring_arms' rings
BRIDGE_PAIRS = False  # ... except, with this on, a pair whose road runs onto a bridge just beyond
CROSS_CUT = True    # a road ending inside a redrawn ring is cut where it crosses the circle, where
CROSS_SHALLOW = 75.0  # joining at its end's own angle would meet the ring this far off its radius or more
THROUGH = 25.0      # two roads left meeting at a ring's centre bend into each other over this distance
MAX_THROUGH_TURN = 100.0  # unless they meet sharper than this, in degrees, as a hairpin
BYPASS_LEN = 150.0  # a one-way slip lane this short running past a ring from one of its roads
BYPASS_GAP = 14.0   # to another, and closer than this to the ring's edge, is dropped
LEG_LOOK = 10.0     # a road's direction from a ring is taken this far beyond the ring's edge
CROSS_JOIN = True   # a road joins a redrawn ring where its own line crosses the circle (_cross_angle)
HAIRPIN = 0.8      # a two-road ring whose roads' mean direction is at least this long, so they
                    # come from within about 75 degrees of each other, grows away from them
ONEWAY = {"Oneway Road", "Large Oneway", "Small 3 Lane 1 Way Road", "Small 4 Lane 1 Way Road"}
key = pointkey.key


def _length(pts):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts[:-1], pts[1:]))


def _rings(ways):
    idx = [i for i, w in enumerate(ways) if w.get("rbt")]
    at = {}
    for i in idx:
        for p in (ways[i]["pts"][0], ways[i]["pts"][-1]):
            at.setdefault(key(p), []).append(i)
    seen, rings = set(), []
    for i in idx:
        if i in seen:
            continue
        group, todo = set(), [i]
        while todo:
            j = todo.pop()
            if j in group:
                continue
            group.add(j)
            for p in (ways[j]["pts"][0], ways[j]["pts"][-1]):
                todo.extend(at.get(key(p), []))
        seen |= group
        rings.append(sorted(group))
    return rings


def _split_at_joins(ways):
    """Split ring ways where another road ends on one of their middle points. OpenStreetMap
    often has a road meet a roundabout partway along one of its ways (at Melling, four of the
    eight roads do), so each such point has to be a node of the ring."""
    ends = set()
    for w in ways:
        if not w.get("rbt"):
            ends.add(key(w["pts"][0])); ends.add(key(w["pts"][-1]))
    out, n = [], 0
    for w in ways:
        P = w["pts"]
        cuts = [k for k in range(1, len(P) - 1) if key(P[k]) in ends] if w.get("rbt") else []
        if not cuts:
            out.append(w)
            continue
        for a, b in zip([0] + cuts, cuts + [len(P) - 1]):
            out.append({**w, "pts": P[a:b + 1]})
        n += len(cuts)
    return out, n


def _touch(ways):
    """Which ways use each point, for ways not yet dropped."""
    t = {}
    for i, w in enumerate(ways):
        if w.get("_drop"):
            continue
        for p in w["pts"]:
            t.setdefault(key(p), set()).add(i)
    return t


def _sweep(pts, cx, cz):
    """How far round the centre a line turns, in radians, anticlockwise positive."""
    s = 0.0
    for a, b in zip(pts[:-1], pts[1:]):
        d = math.atan2(b[1] - cz, b[0] - cx) - math.atan2(a[1] - cz, a[0] - cx)
        s += (d + math.pi) % (2 * math.pi) - math.pi
    return s


def _chain(ways, touch, i, e, ring_keys):
    """Follow a road out from the ring, from way i whose end e (0 or -1) is on the ring, through
    points where only it and one more one-way piece meet. Returns the ways in order out from
    the ring, the far point, and the length."""
    chain, L, cur, at_ring = [i], _length(ways[i]["pts"]), i, e
    while True:
        far = ways[cur]["pts"][-1 - at_ring]          # the end away from the ring
        k = key(far)
        if k in ring_keys or L > PAIR_REACH:
            return chain, far, L
        nxt = touch.get(k, set()) - {cur}
        if len(nxt) != 1:
            return chain, far, L
        j = next(iter(nxt))
        w = ways[j]
        # carry on only along the same carriageway: a one-way piece running the same way
        if (w["kind"] not in ONEWAY or w.get("rbt") or w["bridge"] or w["tunnel"]
                or key(w["pts"][at_ring]) != k or j in chain):
            return chain, far, L
        chain.append(j); L += _length(w["pts"]); cur = j


def _legs(ways, touch, ring_keys, ring):
    """The roads that join a ring: each is a list of (way, end at the ring). An entry and an
    exit of one road that divide close to the ring are one road, with the details of the pair."""
    ring = set(ring)
    ends = []
    for k in ring_keys:
        for i in touch.get(k, ()):
            if i in ring:
                continue
            P = ways[i]["pts"]
            for e in (0, -1):
                if key(P[e]) == k and (i, e) not in ends:
                    ends.append((i, e))
    singles, pairs, used = [], [], set()
    info = {}
    for i, e in ends:
        w = ways[i]
        if w["kind"] in ONEWAY and not w["bridge"] and not w["tunnel"] and key(w["pts"][0]) != key(w["pts"][-1]):
            info[(i, e)] = _chain(ways, touch, i, e, ring_keys)
    for a in ends:
        if a in used or a not in info or a[1] != -1:
            continue
        ca, fa, La = info[a]
        if key(fa) in ring_keys or La > PAIR_REACH:
            continue
        for b in ends:
            if b in used or b not in info or b[1] != 0:
                continue
            cb, fb, Lb = info[b]
            if Lb > PAIR_REACH or set(ca) & set(cb):
                continue
            Y = fa if key(fb) == key(fa) else None
            # a carriageway that stops just short of where the other divides from the road, at
            # a dead end, belongs with it too (merge_pairs sometimes leaves one like that)
            if Y is None and math.hypot(fa[0] - fb[0], fa[1] - fb[1]) < NEAR_SPLIT:
                dead_a, dead_b = len(touch.get(key(fa), ())) == 1, len(touch.get(key(fb), ())) == 1
                Y = fb if dead_a and not dead_b else fa if dead_b and not dead_a else None
            if Y is not None:
                pairs.append({"entry": a, "exit": b, "entry_chain": ca, "exit_chain": cb, "Y": Y})
                used |= {a, b}
                break
    singles = [x for x in ends if x not in used]
    return singles, pairs


def _stem(ways, touch, pair):
    """The road a pair divides from: the one other way at the point where it divides, with that
    point as one of its ends. None if there isn't exactly one such way."""
    k = key(pair["Y"])
    others = touch.get(k, set()) - set(pair["entry_chain"]) - set(pair["exit_chain"])
    if len(others) != 1:
        return None
    s = next(iter(others))
    w = ways[s]
    if w.get("rbt") or w["kind"] in ONEWAY or w["bridge"] or w["tunnel"] or len(w["pts"]) < 2:
        return None
    if key(w["pts"][0]) == k:
        return s, 0
    if key(w["pts"][-1]) == k:
        return s, -1
    return None


def _trim_stem(ways, touch, s, e, cx, cz, reach):
    """Move the end e of stem way s back along it until it is reach from the centre, without
    passing a point another road uses, and keeping at least 2 m of the stem. Returns the new end."""
    P = list(ways[s]["pts"]) if e == 0 else list(ways[s]["pts"])[::-1]
    d = lambda p: math.hypot(p[0] - cx, p[1] - cz)
    if d(P[0]) >= reach:
        return P[0]
    # the stem can be cut back as far as the first point another road uses, or its far end
    stop = next((k for k in range(1, len(P)) if len(touch.get(key(P[k]), ())) > 1), len(P) - 1)
    new = None
    for k in range(stop):
        a, b = P[k], P[k + 1]
        if d(b) >= reach:
            lo, hi = 0.0, 1.0                          # where along a-b it is reach out, by bisection
            for _ in range(30):
                m = (lo + hi) / 2
                q = (a[0] + m * (b[0] - a[0]), a[1] + m * (b[1] - a[1]))
                lo, hi = (lo, m) if d(q) >= reach else (m, hi)
            q = (a[0] + hi * (b[0] - a[0]), a[1] + hi * (b[1] - a[1]))
            new = [q] + P[k + 1:]
            break
    if new is None or _length(new[:new.index(P[stop]) + 1]) < 4.0:
        # it can't reach that far: cut back to its point furthest from the ring, short of
        # the stop
        j = max(range(stop), key=lambda k: d(P[k]))
        new = P[j:]
    ways[s]["pts"] = new if e == 0 else new[::-1]
    return new[0]


def _legs_eaten(ways, pair, Y, aY, delta, on_angle):
    """Whether the game would eat an entry and exit laid out from Y to the ring at aY +- delta.
    The game cuts each piece back at a junction to where its edge clears its neighbour's (the
    corner rule, corners.py). Two one-way pieces leaving Y at a narrow angle are cut back a long
    way: the Newlands Road pair at Bracken Road, 33 m long and 30 degrees apart, would be cut
    32 m at Y and about RING_CUT at the ring, leaving its lanes running backwards."""
    import corners
    hw = max(corners.half_width(ways[pair[k][0]]["kind"]) for k in ("entry", "exit"))
    legs = []
    for side in (1, -1):
        Q = on_angle(aY + side * delta)
        legs.append((Q[0] - Y[0], Q[1] - Y[1]))
    L = min(math.hypot(*v) for v in legs)
    if L < 1e-6:
        return True
    cos = sum(a * b for a, b in zip(*legs)) / (math.hypot(*legs[0]) * math.hypot(*legs[1]))
    theta = math.degrees(math.acos(max(-1.0, min(1.0, cos))))
    return L - corners.straight_cut(hw, hw, theta) - RING_CUT < corners.SPAN


def _pick(ring_ways, sweeps, cx, cz, a):
    """The original ring way that covers the angle a, to copy its kind and lanes from."""
    for w, sw in zip(ring_ways, sweeps):
        a0 = math.atan2(w["pts"][0][1] - cz, w["pts"][0][0] - cx)
        off = (a - a0) % (2 * math.pi) if sw >= 0 else (a0 - a) % (2 * math.pi)
        if off <= abs(sw) + 1e-6:
            return w
    return ring_ways[0]


def _inner_drop(P, at_end, cx, cz, r):
    """Drop a road's points that fall inside the ring next to its end on the circle."""
    inside = lambda q: math.hypot(q[0] - cx, q[1] - cz) < r + 1.0
    if at_end == 0:
        while len(P) > 2 and inside(P[1]):
            P.pop(1)
    else:
        while len(P) > 2 and inside(P[-2]):
            P.pop(-2)
    return P


def _crossing(P, e, cx, cz, r):
    """A road ending inside the circle, cut where it first crosses it coming in from its far end,
    or None if it doesn't cross it or its end is already on it. Joined at its end's own angle
    instead, a road whose last points lay inside a ring drawn bigger than OpenStreetMap's was bent
    round to reach it, and could meet it along its edge: the exit at (6948, 6844) left the ring
    1.3 degrees off its tangent, which the game draws as one stretched junction 700 m long."""
    Q = list(P) if e != 0 else list(P)[::-1]       # the end on the ring last
    d = lambda p: math.hypot(p[0] - cx, p[1] - cz)
    if len(Q) < 2 or d(Q[-1]) >= r - 0.5:
        return None
    # only where joining at the end's own angle would meet the ring at a shallow angle: elsewhere
    # that bend is small and the road keeps the place it reached the ring
    prev = next((p for p in Q[-2::-1] if d(p) >= r + 1.0), None)
    if prev is None:
        return None
    a_end = math.atan2(Q[-1][1] - cz, Q[-1][0] - cx)
    E = (cx + r * math.cos(a_end), cz + r * math.sin(a_end))
    v, w = (E[0] - prev[0], E[1] - prev[1]), (cx - E[0], cz - E[1])
    nv, nw = math.hypot(*v), math.hypot(*w)
    if nv < 1e-6 or nw < 1e-6:
        return None
    if math.degrees(math.acos(max(-1.0, min(1.0, (v[0] * w[0] + v[1] * w[1]) / (nv * nw))))) < CROSS_SHALLOW:
        return None
    for k in range(len(Q) - 1):
        a, b = Q[k], Q[k + 1]
        da, db = d(a), d(b)
        if da >= r > db:
            t = (da - r) / (da - db)
            X = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
            if math.hypot(X[0] - a[0], X[1] - a[1]) < 1.0 and k > 0:
                out = Q[:k] + [X]
            else:
                out = Q[:k + 1] + [X]
            if len(out) < 2:
                return None
            return out if e != 0 else out[::-1]
    return None


def _bridge_beyond(ways, touch, st):
    """Whether the road a pair divides from (its stem, st = (way, end at the split)) runs onto a
    bridge at its other end. Joined into one road there, it reached the ring as an elevated
    piece only a metre or so over the ground (at Melling and the Hutt Road interchanges)."""
    if st is None:
        return False
    s, e = st
    P = ways[s]["pts"]
    far = P[-1] if e == 0 else P[0]
    return any(ways[j]["bridge"] for j in touch.get(key(far), ()) if j != s)


def _ray_angle(P, e, cx, cz, r, most=math.radians(40)):
    """Where road P, carried straight on from its end e, meets the circle: its angle about the
    centre, or None if it misses or meets the circle more than `most` round from the end's own
    angle. A road joined to the ring there runs on without a bend (the angle from the end itself
    bent each joined road 20 to 30 degrees to reach the ring, compare_builds' winding)."""
    if len(P) < 2:
        return None
    Y, prev = P[e], P[1] if e == 0 else P[-2]
    dx, dz = Y[0] - prev[0], Y[1] - prev[1]
    n = math.hypot(dx, dz)
    if n < 1e-6:
        return None
    dx, dz = dx / n, dz / n
    fx, fz = Y[0] - cx, Y[1] - cz
    b = fx * dx + fz * dz
    c = fx * fx + fz * fz - r * r
    disc = b * b - c
    if disc < 0:
        return None
    t = -b - math.sqrt(disc)
    if t < 0:
        return None
    a = math.atan2(Y[1] + t * dz - cz, Y[0] + t * dx - cx)
    a0 = math.atan2(Y[1] - cz, Y[0] - cx)
    if abs((a - a0 + math.pi) % (2 * math.pi) - math.pi) > most:
        return None
    return a


def _cross_angle(P, e, cx, cz, r, most=math.radians(40)):
    """Where road P, followed in from its far end towards its end e on the drawn ring, last
    crosses the circle of radius r: that point's angle about the centre. None if the road never
    crosses it, or crosses it more than `most` round from the end's own angle.

    A road meets a small drawn ring wherever its line happens to touch it, often well off the
    ring's centre line. Joined to the redrawn, larger circle at its end's own angle, the road bent
    in its last few metres to run along the circle's edge rather than across it, so one of the
    two turns there became a hairpin of 150 degrees or more: at The Parade and Reef Street in
    Island Bay, Lyall Parade and Glasgow Street. Traffic Manager (installed with the game) reads
    a turn within 30 degrees of the way it came as a sharp left or right, while the game's own
    lane arrows call it straight on, so its path finder refuses the turn (check_lanes.py found
    those three turns refused, and The Parade northbound could not be reached at all). Joined
    where it really crosses the circle, the road keeps its own line to the ring and meets it
    nearly square."""
    Q = list(P) if e in (-1, len(P) - 1) else list(P)[::-1]     # far end first, ring end last
    dist = lambda q: math.hypot(q[0] - cx, q[1] - cz)
    for k in range(len(Q) - 1, 0, -1):
        a, b = Q[k - 1], Q[k]                  # a further out along the road, b nearer the ring
        if dist(a) >= r > dist(b):
            dx, dz = b[0] - a[0], b[1] - a[1]
            fx, fz = a[0] - cx, a[1] - cz
            A = dx * dx + dz * dz
            if A < 1e-9:
                return None
            B = fx * dx + fz * dz
            C = fx * fx + fz * fz - r * r
            disc = max(B * B - A * C, 0.0)
            t = (-B - math.sqrt(disc)) / A
            t = min(max(t, 0.0), 1.0)
            ang_ = math.atan2(a[1] + t * dz - cz, a[0] + t * dx - cx)
            a0 = math.atan2(Q[-1][1] - cz, Q[-1][0] - cx)
            if abs((ang_ - a0 + math.pi) % (2 * math.pi) - math.pi) > most:
                return None
            return ang_
        if dist(b) >= r:
            return None                        # the end itself is on or outside the circle
    return None


def _cut_back(P, L):
    """P cut back by L metres from its end, with the point where it was cut."""
    P = list(P)
    while len(P) >= 2:
        a, b = P[-2], P[-1]
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        if seg >= L:
            t = (seg - L) / seg if seg else 0.0
            P[-1] = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
            return P
        L -= seg
        P.pop()
    return P


def _through(ways, a, b, C):
    """Two roads that now meet at the centre C of a mini-roundabout that served only them become
    one road bending smoothly through, rather than turning at a point: each is cut back THROUGH
    metres (or half its length) and the two are joined by a curve that passes near C."""
    (i, ei), (j, ej) = a, b
    Pi = list(ways[i]["pts"]) if ei == -1 else list(ways[i]["pts"])[::-1]   # both run into C
    Pj = list(ways[j]["pts"]) if ej == -1 else list(ways[j]["pts"])[::-1]
    ui = (C[0] - Pi[-2][0], C[1] - Pi[-2][1])          # along road i into C
    uj = (Pj[-2][0] - C[0], Pj[-2][1] - C[1])          # and on along road j
    turn = math.degrees(math.acos(max(-1.0, min(1.0, (ui[0] * uj[0] + ui[1] * uj[1])
                                                 / ((math.hypot(*ui) * math.hypot(*uj)) or 1.0)))))
    if turn > MAX_THROUGH_TURN:
        return            # a hairpin: leave them meeting at a point, as a plain junction
    touch = _touch(ways)

    def room(P):
        # how far back from C the road can be cut: not past a point another road uses
        s = 0.0
        for k in range(len(P) - 1, 0, -1):
            s += math.hypot(P[k][0] - P[k - 1][0], P[k][1] - P[k - 1][1])
            if len(touch.get(key(P[k - 1]), ())) > 1:
                return min(THROUGH, s - 2.0)
        return min(THROUGH, s / 2)
    Li, Lj = room(Pi), room(Pj)
    if Li < 3 or Lj < 3:
        return
    # cut both back, and join the cut ends with a curve that leaves each in its own direction;
    # the two roads meet halfway along it
    Pi, Pj = _cut_back(Pi, Li), _cut_back(Pj, Lj)
    A, B = Pi[-1], Pj[-1]
    unit = lambda a, b: ((b[0] - a[0]) / (math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0),
                         (b[1] - a[1]) / (math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0))
    da, db = unit(Pi[-2], A), unit(Pj[-2], B)          # each heading into the gap
    k = math.hypot(B[0] - A[0], B[1] - A[1])
    n = 8

    def hermite(t):
        h00, h10, h01, h11 = 2 * t ** 3 - 3 * t ** 2 + 1, t ** 3 - 2 * t ** 2 + t, -2 * t ** 3 + 3 * t ** 2, t ** 3 - t ** 2
        return (h00 * A[0] + h10 * k * da[0] + h01 * B[0] - h11 * k * db[0],
                h00 * A[1] + h10 * k * da[1] + h01 * B[1] - h11 * k * db[1])
    curve = [hermite(m / n) for m in range(n + 1)]
    Pi = Pi[:-1] + curve[:n // 2 + 1]
    Pj = Pj[:-1] + curve[n // 2:][::-1]
    ways[i]["pts"] = Pi if ei == -1 else Pi[::-1]
    ways[j]["pts"] = Pj if ej == -1 else Pj[::-1]


def _seg_dist(p, q, x, z):
    """Distance from (x, z) to the straight piece p-q."""
    dx, dz = q[0] - p[0], q[1] - p[1]
    t = max(0.0, min(1.0, ((x - p[0]) * dx + (z - p[1]) * dz) / ((dx * dx + dz * dz) or 1.0)))
    return math.hypot(p[0] + t * dx - x, p[1] + t * dz - z)


def _drop_bypasses(ways, touch, ring, singles, pairs, cx, cz, r):
    """Drop one-way slip lanes that run from one of a ring's roads to another past the ring
    without touching it, like the eastbound lane beside the High Street roundabout at Kings
    Crescent. Once the ring is enlarged to r they run over its edge, and the ring carries
    their traffic anyway. Returns how many were dropped."""
    legs = {i for i, _ in singles}
    for p in pairs:
        st = _stem(ways, touch, p)
        if st is not None:
            legs.add(st[0])
    on_leg = {}
    for i in legs:
        for q in ways[i]["pts"]:
            on_leg.setdefault(key(q), set()).add(i)
    ring_keys = {key(q) for i in ring for q in ways[i]["pts"]}
    n = 0
    for j, w in enumerate(ways):
        if (w.get("_drop") or w.get("rbt") or j in legs or w["kind"] not in ONEWAY or w["bridge"]
                or w["tunnel"] or _length(w["pts"]) > BYPASS_LEN):
            continue
        a, b = on_leg.get(key(w["pts"][0]), set()), on_leg.get(key(w["pts"][-1]), set())
        if not a or not b or a == b or any(key(q) in ring_keys for q in w["pts"]):
            continue
        if min(_seg_dist(p, q, cx, cz) for p, q in zip(w["pts"][:-1], w["pts"][1:])) < r + BYPASS_GAP:
            w["_drop"] = True
            n += 1
    return n


def _away(ways, singles, pairs, cx, cz, r):
    """The mean of the unit directions from the centre to each of a ring's roads, taken at a
    point on each road at least LEG_LOOK metres beyond the ring's edge (or its far end), or at
    the point where an entry and exit pair divides."""
    us = []
    for i, e in singles:
        P = list(ways[i]["pts"]) if e == 0 else list(ways[i]["pts"])[::-1]   # out from the ring
        q = next((p for p in P if math.hypot(p[0] - cx, p[1] - cz) >= r + LEG_LOOK), P[-1])
        us.append(q)
    us += [p["Y"] for p in pairs]
    vx = vz = 0.0
    for q in us:
        L = math.hypot(q[0] - cx, q[1] - cz)
        if L > 1e-6:
            vx += (q[0] - cx) / L; vz += (q[1] - cz) / L
    return vx / max(1, len(us)), vz / max(1, len(us))


def roundabouts(ways, scale=1.0):
    """scale: game metres per real metre on this map (1.5 on the 1.5x map), for DOT_RADIUS and
    MAX_RADIUS."""
    dot, biggest = DOT_RADIUS * scale, MAX_RADIUS * scale
    ways, split = _split_at_joins(ways)
    rings = _rings(ways)
    small = big = odd = few = relaid = joined = backwards = two = spare = bypass = moved = crossed = cut = 0
    lifted, new_rings = [], []
    for ring in rings:
        pts = [p for i in ring for p in ways[i]["pts"]]
        cx = sum(p[0] for p in pts) / len(pts); cz = sum(p[1] for p in pts) / len(pts)
        rr = [math.hypot(p[0] - cx, p[1] - cz) for p in pts]
        r = sum(rr) / len(rr)
        ring_keys = {key(p) for p in pts}
        if r > biggest or (r >= dot and (sum((v - r) ** 2 for v in rr) / len(rr)) ** 0.5 > ROUND * r):
            odd += 1
            continue                                   # not round: leave it as drawn
        touch = _touch(ways)
        singles, pairs = _legs(ways, touch, ring_keys, ring)
        roads = len(singles) + len(pairs)
        if r < dot or roads < 2:
            # a plain junction at the centre. A road that divides just before the ring stays
            # one road to the centre, instead of a pair of one-way stubs side by side. A ring
            # with two roads on it is kept: it is a real roundabout whose other roads aren't
            # built, and the user wants it built true to form.
            if r < dot:
                small += 1
            else:
                few += 1
            C = (cx, cz)
            for i in ring:
                ways[i]["_drop"] = True
            at_c = []
            for p in pairs:
                st = _stem(ways, touch, p)
                if st is None:
                    singles += [p["entry"], p["exit"]]
                    continue
                s, e = st
                for j in p["entry_chain"] + p["exit_chain"]:
                    ways[j]["_drop"] = True
                ways[s]["pts"] = [C] + list(ways[s]["pts"]) if e == 0 else list(ways[s]["pts"]) + [C]
                at_c.append((s, e))
            for i, e in singles:
                P = list(ways[i]["pts"]); P[e] = C
                if len(P) == 2 and key(P[0]) == key(P[1]):
                    ways[i]["_drop"] = True   # nothing left of it
                else:
                    at_c.append((i, e))
                ways[i]["pts"] = P
            if len(at_c) == 2 and at_c[0][0] != at_c[1][0]:
                _through(ways, at_c[0], at_c[1], C)
            continue
        big += 1
        two += roads == 2
        r0, r = r, max(r, MIN_RADIUS)
        ring_ways = [ways[i] for i in ring]
        # the drawn ring's own centre, which says how far round it each of its ways runs
        ox, oz = cx, cz
        sweeps = [_sweep(w["pts"], ox, oz) for w in ring_ways]
        # the signed area of the ring, from a fan of triangles round the centre: below zero
        # it runs clockwise
        area = sum(((a[0] - ox) * (b[1] - oz) - (b[0] - ox) * (a[1] - oz)) / 2
                   for w in ring_ways for a, b in zip(w["pts"][:-1], w["pts"][1:]))
        d = 1 if area > 0 else -1                      # +1 anticlockwise, -1 clockwise
        if d > 0:
            backwards += 1
        # A ring mostly on a bridge is an interchange roundabout over a motorway, like Dowse
        # Drive's over SH2: the whole ring goes up, at the highest layer of its parts, so it
        # passes over the road under it. Any other ring stays on the ground: a short bridge over
        # a stream inside one isn't worth a raised roundabout, which the game draws as a tangle.
        lens = [_length(w["pts"]) for w in ring_ways]
        on_bridge = sum(L for w, L in zip(ring_ways, lens) if w["bridge"])
        raised = on_bridge >= RAISED_SHARE * sum(lens)
        layer = max(w.get("layer", 1 if w["bridge"] else 0) for w in ring_ways) if raised else 0
        if raised:
            lifted.append((round(cx), round(cz), layer))
        elif roads == 2 and r > r0:
            # A ring at the bottom of a hairpin, like Kelburn Parade's at Glasgow Street, has
            # its two roads coming from the same side. Enlarged round its own centre it would
            # fill the gap between them, and they would run in along its edge instead of
            # across it. So it grows away from them instead, keeping its edge about where they
            # meet it. Other rings stay put: moving one whose roads are further apart only
            # turns them further off its radius.
            vx, vz = _away(ways, singles, pairs, cx, cz, r0)
            if math.hypot(vx, vz) >= HAIRPIN:
                cx, cz = cx - (r - r0) * vx, cz - (r - r0) * vz
                moved += 1
        bypass += _drop_bypasses(ways, touch, ring, singles, pairs, cx, cz, r)
        on_angle = lambda a: (cx + r * math.cos(a), cz + r * math.sin(a))
        ang = lambda p: math.atan2(p[1] - cz, p[0] - cx)
        # where each road joins: (angle, way, end)
        joins = []
        arc = lambda a, b: r * abs((a - b + math.pi) % (2 * math.pi) - math.pi)
        mean = lambda angs: math.atan2(sum(math.sin(a) for a in angs), sum(math.cos(a) for a in angs))
        legs = []                                      # [angle at its end, angle where it crosses, way, end]
        for i, e in singles:
            cr = _crossing(ways[i]["pts"], e, cx, cz, r) if CROSS_CUT else None
            if cr is not None:
                ways[i]["pts"] = cr
                cut += 1
            a_ = _cross_angle(ways[i]["pts"], e, cx, cz, r) if CROSS_JOIN else None
            a0 = ang(ways[i]["pts"][e])
            legs.append([a0, a0 if a_ is None else a_, i, e])
        # roads that would have shared a node on the circle (one end point on the drawn ring, or
        # within MERGE_GAP of each other) still share one, halfway between where each crosses it:
        # at Johnsonville the SH1 off-ramp and Johnsonville Road crossed it 10 m apart, and the
        # ring piece between them was shorter than its junctions
        groups = []
        for leg in sorted(legs, key=lambda l: l[0] % (2 * math.pi)):
            g = next((g for g in groups if any(key(ways[l[2]]["pts"][l[3]]) == key(ways[leg[2]]["pts"][leg[3]])
                                               or arc(l[0], leg[0]) < MERGE_GAP for l in g)), None)
            if g is None:
                groups.append([leg])
            else:
                g.append(leg)
        at = [[mean([l[0] for l in g]), mean([l[1] for l in g])] for g in groups]
        # and a crossing that brings a road nearer a neighbour than NEAR_JOIN, and nearer than its
        # end was, joins at its end as before: at Lyall Bay's ring, Lyall Parade and Queens Drive,
        # the ring piece between two crossings came out shorter than its junctions' cut
        back = set()
        for p in range(len(at)):
            for q in range(p + 1, len(at)):
                if arc(at[p][1], at[q][1]) < NEAR_JOIN and arc(at[p][1], at[q][1]) < arc(at[p][0], at[q][0]):
                    back |= {p, q}
        for p, g in enumerate(groups):
            use = at[p][0] if p in back else at[p][1]
            crossed += sum(1 for l in g if l[1] != l[0]) if p not in back else 0
            joins += [(use, i, e) for _, _, i, e in g]
        delta = ENTRY_GAP / 2 / r
        # An entry and exit pair the game would eat meets the ring as one road. Almost every
        # pair laid out at SPLIT is eaten (check_net counted each as short, and the lanes ran
        # backwards between the split and the ring), so with JOIN_EATEN this goes for every
        # ring, not only those make_networks.ring_arms built (Bracken Road's): a two-way road
        # into a roundabout works in the game, a pair of eaten flares doesn't.
        # (6 December 2026: on the true-scale map 42 such pairs, short 104 to 93, overlap 29 to
        # 26, the rings checked on the aerials.) A ring with a bridge just beyond (Melling, Ewen
        # Bridge, the Hutt Road interchanges) kept its pair at first, because the joined road
        # brought the bridge's elevated piece down to the ring; but its pair was eaten all the
        # same (short at five rings, 6 December), and an elevated piece landing on the ground at
        # the ring is how every bridge here lands. With BRIDGE_PAIRS off those join too.
        built = any(w.get("ring_built") for w in ring_ways)
        for p in pairs:
            st = _stem(ways, touch, p)
            Y = p["Y"]
            if st is not None and math.hypot(Y[0] - cx, Y[1] - cz) < r + SPLIT:
                Y = _trim_stem(ways, touch, st[0], st[1], cx, cz, r + SPLIT)
            far = math.hypot(Y[0] - cx, Y[1] - cz)
            if ((built or (JOIN_EATEN and not (BRIDGE_PAIRS and _bridge_beyond(ways, touch, st))))
                    and st is not None and far >= r + MIN_SPLIT
                    and _legs_eaten(ways, p, Y, ang(Y), delta, on_angle)):
                far = 0.0                              # too sharp to divide: join as one road
            if far < r + MIN_SPLIT and st is not None:
                # too close to divide: the stem, which now ends at Y, runs on to the ring as
                # one road
                s, e = st
                for j in p["entry_chain"] + p["exit_chain"]:
                    ways[j]["_drop"] = True
                a_ = _ray_angle(ways[s]["pts"], e, cx, cz, r) if JOIN_EATEN else None
                joins.append((ang(Y) if a_ is None else a_, s, e))
                joined += 1
                continue
            if far < r + MIN_SPLIT:
                joins += [(ang(ways[i]["pts"][e]), i, e) for i, e in (p["entry"], p["exit"])]
                continue
            # entry and exit run straight from the split to the ring, either side of the road's
            # line. Left-hand traffic keeps left, so on a clockwise ring the entry is the one
            # further round in the direction of travel, and the exit the one before it.
            aY = ang(Y)
            for (i, e), chain, side in ((p["entry"], p["entry_chain"], d), (p["exit"], p["exit_chain"], -d)):
                for j in chain[1:]:
                    ways[j]["_drop"] = True
                ways[i]["pts"] = [Y, Y]                # the end on the ring is set below
                joins.append((aY + side * delta, i, e))
            relaid += 1
        # roads that would meet the ring at almost the same place share one node
        joins.sort(key=lambda j: j[0] % (2 * math.pi))
        nodes = []                                     # [angle, [(way, end), ...]]
        for a, i, e in joins:
            a %= 2 * math.pi
            if nodes and r * abs(a - nodes[-1][0]) < MERGE_GAP:
                nodes[-1][1].append((i, e))
                continue
            nodes.append([a, [(i, e)]])
        if len(nodes) > 1 and r * (nodes[0][0] + 2 * math.pi - nodes[-1][0]) < MERGE_GAP:
            nodes[0][1] += nodes.pop()[1]
        # a ring needs at least three nodes, or it would be one piece from a node back to
        # itself, or two pieces between the same two nodes: a ring with only two roads on it
        # gets a node with no road halfway round its longest gap until it has three
        while len(nodes) < 3:
            gaps = [((nodes[(k + 1) % len(nodes)][0] - nodes[k][0]) % (2 * math.pi) or 2 * math.pi, k)
                    for k in range(len(nodes))]
            g, k = max(gaps)
            nodes.insert(k + 1, [(nodes[k][0] + g / 2) % (2 * math.pi), []])
            nodes.sort(key=lambda n: n[0])
            spare += 1
        for a, legs in nodes:
            Q = on_angle(a)
            for i, e in legs:
                P = list(ways[i]["pts"])
                P[e] = Q
                ways[i]["pts"] = _inner_drop(P, e, cx, cz, r)
        # the ring itself, an arc from each node to the next in the direction of travel
        for i in ring:
            ways[i]["_drop"] = True
        order = [n[0] for n in nodes] if d > 0 else [n[0] for n in nodes][::-1]
        for k, a0 in enumerate(order):
            a1 = order[(k + 1) % len(order)]
            sweep = (a1 - a0) % (2 * math.pi) if d > 0 else -((a0 - a1) % (2 * math.pi))
            if abs(sweep) < 1e-6:
                sweep = d * 2 * math.pi
            n = max(1, int(math.ceil(abs(sweep) * r / STEP)))
            mid = on_angle(a0 + sweep / 2)
            src = _pick(ring_ways, sweeps, ox, oz, math.atan2(mid[1] - oz, mid[0] - ox))
            arc = [on_angle(a0 + sweep * m / n) for m in range(n + 1)]
            arc[0], arc[-1] = on_angle(a0), on_angle(a1)
            nw = {k2: v for k2, v in src.items() if k2 not in ("pts", "_drop")}
            nw.update(pts=arc, bridge=raised, tunnel=False, layer=max(layer, 1) if raised else 0)
            new_rings.append(nw)
    out = [w for w in ways if not w.get("_drop")] + new_rings
    for w in out:
        w.pop("_drop", None)
    print(f"  roundabouts: {big} redrawn as circles ({two} with only two roads built, {moved} of "
          f"them moved back from their roads, {spare} spare node(s) added so each ring has three), "
          f"{odd} not round and left as drawn, "
          f"{small} mini-roundabouts and {few} rings serving one road or none made plain "
          f"intersections; {split} roads that met a ring partway along one of its ways now meet it there")
    print(f"  roundabout entries: {relaid} entry and exit pairs laid out again to meet the ring "
          f"cleanly, {joined} too close or too sharp to divide joined as one road, {crossed} road(s) "
          f"joined where they cross the circle, {bypass} slip lane(s) "
          f"running over a ring's edge dropped, {cut} road(s) ending inside a ring cut where they cross it"
          + (f"; {backwards} ring(s) drawn anticlockwise" if backwards else ""))
    if lifted:
        print(f"  {len(lifted)} roundabout(s) mostly on a bridge raised whole: "
              + ", ".join(f"at {x}, {z}" for x, z, _ in lifted))
    return out
