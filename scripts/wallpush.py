"""Move streets apart where one is left standing on a wall above another.

In a city the game levels a band of land beside every ground piece to the piece's own height
(5.7 m beyond its edge, and up to 2 m more for where the ground's points fall), and where two
bands meet the lower level wins. A street that runs within that band of a lower piece it isn't
joined to has the ground taken from under its edge, and once the drop is more than its own side
hides the sky shows under it (check_net's wall, checks_extra.walls). netbuild's wall ties draw
two such streets towards one level where they are up to 4.5 m apart in height. What is left
can't be closed by heights: the two legs of a zig-zag 5 to 9 m above each other, a street on
the lip of a motorway cutting, a pair the ties couldn't bring together within their limits.
The real places have a retaining wall or a steep planted bank a few metres wide between the
two; the game can draw neither, but it can draw the bank if there is room for it.

move() makes that room. It takes a trial build of the roads (netbuild.build's lines, at their
settled heights), finds every wall in it with the checker's own test, and moves the two
streets sideways, away from each other, until the land between their edges is as wide as the
band (WANT). Each street takes half the move; beside a motorway, a ramp, a bridge or any other
piece that isn't a free street, the street takes all of it. Neither of two streets moves more
than MOST, and a street moving alone no more than furthest(): a pair that needs more is moved
that far and reported.

How far is still the real street. A move takes a street off its real line, and the maps are
scaled: 6.5 m on the 1.5x map is 4.3 m of the real place, more than half the carriageway of a
hillside street, which puts the middle of the built street on the real one's kerb and its far
edge in the front yards (seen against LINZ's aerial photos, shots/wallpush_review). So no
street ends further from its own line than REAL real metres, half a 7 m carriageway, however
many rounds ask: 5.25 m on the 1.5x map and 6.1 m on the 1.75x one (never less than MOST or
more than ALONE). And a street that would have to go further than that on its own to clear
the band (Oak Park Avenue on the lip of the motorway cutting on the 1.5x map, 1.4 m from the
motorway's edge and 9 m above it) is not moved at all for that wall: moved to its limit it
would still stand on the wall, and off its line as well. The real place has a retaining wall
there; the street stays on its real line, and make_networks.py marks its way "walled", which
has netbuild build the pieces that stand on the wall as decks (netbuild's wall decks).

A move holds along the wall and eases out
over TAPER beyond its ends. A junction on a moved stretch moves with it, and the streets that
meet there follow, easing back to their own lines. A junction with a motorway, ramp, bridge or
tunnel stays where it is, and so does the junction of a fork whose two arms are being moved
apart from each other; the move comes in over FORK from there.

Only the versions with local streets use it (make_networks.py); the default build's files are
as they were. NET_WALL_PUSH=0 turns it off.
"""
import contextlib
import io
import math
import os
from collections import defaultdict

import numpy as np

import tightbend
import pointkey

ON = os.environ.get("NET_WALL_PUSH", "1") != "0"
FROM = float(os.environ.get("NET_WALL_PUSH_FROM", "2.3"))   # walls over this at their worst place in the trial build are
                    # moved apart (the check counts them over 2.5 m; the game's heights differ from the
                    # build's by a few tenths)
MARGIN = float(os.environ.get("NET_WALL_PUSH_MARGIN", "1.0"))  # the land between the edges is made the band and this
MOST = float(os.environ.get("NET_WALL_PUSH_MOST", "4.5"))   # neither of two streets moves further sideways than this
ALONE = float(os.environ.get("NET_WALL_PUSH_ALONE", "6.5"))  # ... and a street that takes the whole move, no further than this
REAL = float(os.environ.get("NET_WALL_PUSH_REAL", "3.5"))   # ... nor further than this many real metres (half a carriageway), on
                    # a scaled map; see furthest()
ROUNDS = int(os.environ.get("NET_WALL_PUSH_ROUNDS", "3"))   # trial builds, each followed by its moves
HOLD = 4.0          # a move holds this far along the line past the place that asks for it
TAPER = float(os.environ.get("NET_WALL_PUSH_TAPER", "32"))  # ... and eases out over this
FOLLOW = 30.0       # a street meeting a moved junction eases back to its own line over this
FORK = float(os.environ.get("NET_WALL_PUSH_FORK", "16"))   # a moved street reaches its move this far from a junction that
                    # stays put (the check doesn't judge two arms of a fork within 20 m of it)

# A round's moves are kept only where they make the map better (NET_WALL_VERIFY=1; off: the moves
# kept as asked). Every trial is then of the whole map, written to Move It files and checked as
# check_net checks the finished files, and the next round's trial judges the last round's moves
# against the trial before them, by place (judge()). The moves are judged in clusters (the places
# whose asks lie within VERIFY_NEAR of each other), each on the faults within VERIFY_IN of the
# points it moved. A cluster that fails is laid again with a taper of VERIFY_TAPER, and if it still
# fails its asks are dropped, which leaves the wall, and no later round asks there again
VERIFY = os.environ.get("NET_WALL_VERIFY", "0") != "0"   # off: tried 11 and 12 December
VERIFY_IN = 80.0        # the faults a cluster of moves is judged on: this near a point it moved
VERIFY_NEAR = HOLD + TAPER + 40.0   # asks this near each other are judged together
VERIFY_SAME = 40.0      # a fault of the same kind this near is the same fault
VERIFY_WALL_SAME = 80.0     # ... and a wall this near (a move shifts where a wall is reported)
VERIFY_TAPER = float(os.environ.get("NET_WALL_VERIFY_TAPER", "16"))   # the shorter taper tried before a move is dropped
# how bad each kind is: a move may trade faults only for fewer of no worse a kind
VERIFY_WORSE = ("wall", "kink", "crossing", "gap", "toosteep", "overlap+")   # (overlap+: lanes on lanes)
VERIFY_LESSER = ("short", "scar")


def fault_kind(p):
    """A problem's kind for the check of the moves: an overlap over check_net.OVERLAP_REAL_MAX
    (lanes on lanes) is "overlap+"."""
    import check_net as cn
    if p["type"] == "overlap" and p.get("intrude", 0.0) > cn.OVERLAP_REAL_MAX:
        return "overlap+"
    return p["type"]


def fault_tier(k):
    return 2 if k in VERIFY_WORSE else 0 if k in VERIFY_LESSER else 1


def clusters(asks):
    """The places of a round's asks in groups judged together: {place: cluster number}."""
    from scipy.spatial import cKDTree
    pl = [a[3] for a in asks]
    if not pl:
        return {}
    parent = {p: p for p in pl}
    def root(p):
        while parent[p] != p:
            parent[p] = parent[parent[p]]
            p = parent[p]
        return p
    P = np.asarray([a[1] for a in asks], float)
    for i, j in cKDTree(P).query_pairs(VERIFY_NEAR):
        parent[root(pl[i])] = root(pl[j])
    out, num = {}, {}
    for p in pl:
        out[p] = num.setdefault(root(p), len(num))
    return out


def zones(before, after, moved, asks, cl):
    """The points each cluster moved: {cluster: (n, 2) array}. A moved point (one that changed by
    over 5 cm) belongs to the cluster of the ask nearest it."""
    from scipy.spatial import cKDTree
    if not asks:
        return {}
    tree = cKDTree(np.asarray([a[1] for a in asks], float))
    got = defaultdict(list)
    for i in moved:
        P0, P1 = np.asarray(before[i]["pts"], float), np.asarray(after[i]["pts"], float)
        pts = P1[np.hypot(*(P1 - P0).T) > 0.05] if len(P0) == len(P1) else P1
        if not len(pts):
            continue
        _, k = tree.query(pts)
        for p, kk in zip(pts, k):
            got[cl[asks[int(kk)][3]]].append(p)
    return {c: np.asarray(v, float) for c, v in got.items()}


def judge(zone, was, now, unmoved):
    """A cluster's moves judged on the faults near the points it moved (zone): was is the trial
    before the moves, now the trial after them, unmoved the first trial of all (problem dicts
    with type, x, z and, for walls, higher). Returns (keep, gone, new, lower): the faults that
    went, those that came, and the walls left lower by over half a metre.

    A fault is the same as one within VERIFY_SAME of the same kind (VERIFY_WALL_SAME for walls,
    which a move shifts). A wall that stands where the moves were counts as new only if the
    unmoved build has no wall there. The moves are kept if nothing came, or if fewer came than
    went and none of them of a worse kind than the worst that went (fault_tier): a trade of one
    fault for another isn't worth a street off its line."""
    from scipy.spatial import cKDTree
    tree = cKDTree(zone)
    def near(ps):
        return [p for p in ps if np.isfinite(tree.query((p["x"], p["z"]), distance_upper_bound=VERIFY_IN)[0])]
    def match(p, ps, r=None):
        k = fault_kind(p)
        r = r or (VERIFY_WALL_SAME if k == "wall" else VERIFY_SAME)
        return [q for q in ps if fault_kind(q) == k and math.hypot(q["x"] - p["x"], q["z"] - p["z"]) <= r]
    a, b = near(was), near(now)
    gone = [p for p in a if not match(p, now)]
    new = [p for p in b if not match(p, was) and not (p["type"] == "wall" and match(p, unmoved))]
    lower = [p for p in a if p["type"] == "wall" and match(p, now)
             and min(q.get("higher", 0.0) for q in match(p, now)) < p.get("higher", 0.0) - 0.5]
    if not new:
        keep = True
    else:
        keep = (len(new) < len(gone)
                and max(fault_tier(fault_kind(p)) for p in new) <= max(fault_tier(fault_kind(p)) for p in gone))
    return keep, gone, new, lower


def scale_asks(ways, asks, bad, factor):
    """asks with those near the places in bad (x, z) scaled by factor (0 takes them out), and so
    the other ask of each pair (find() puts a pair's two asks one after the other, opposite)."""
    if not bad:
        return asks
    B = np.asarray(bad, float)
    hit = set()
    for k, (wi, p, vec, *_) in enumerate(asks):
        if float(np.hypot(*(B - np.asarray(p, float)).T).min()) <= VERIFY_NEAR:
            hit.add(k)
    for k in list(hit):
        for o in (k - 1, k + 1):
            if 0 <= o < len(asks) and tuple(asks[o][2]) == (-asks[k][2][0], -asks[k][2][1]):
                hit.add(o)
    out = []
    for k, ask in enumerate(asks):
        wi, p, vec = ask[:3]
        if k in hit:
            if factor <= 0:
                continue
            vec = (vec[0] * factor, vec[1] * factor)
        out.append((wi, p, vec) + tuple(ask[3:]))
    return out


key = pointkey.key


def _smooth(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


def _arcs(P):
    return np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])


def _normals(P):
    """The left-hand unit normal at each point of polyline P."""
    T = np.gradient(P, axis=0) if len(P) > 2 else np.repeat(P[-1:] - P[:1], len(P), axis=0)
    T = T / np.maximum(np.hypot(*T.T), 1e-9)[:, None]
    return np.stack([-T[:, 1], T[:, 0]], 1)


def _project(p, P, s):
    """The arc along polyline P (arcs s) nearest to point p, and the distance."""
    A, B = P[:-1], P[1:]
    d = B - A
    f = np.clip(((p - A) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
    dist = np.hypot(*(A + f[:, None] * d - p).T)
    m = int(dist.argmin())
    return float(s[m] + f[m] * (s[m + 1] - s[m])), float(dist[m])


def furthest(scale=1.0):
    """How far a street may end from its own line, in game metres, on a map of this scale: REAL
    real metres, but never less than MOST (what each of two streets may move) nor more than
    ALONE."""
    return min(ALONE, max(MOST, REAL * scale))


def movable(w):
    """A street that may be moved: one tightbend.py has been over, on the ground."""
    return bool(w.get("eased")) and w["kind"] in tightbend.KINDS and not (w["bridge"] or w["tunnel"] or w.get("rbt"))


def find(lines, index, scale=1.0):
    """The walls in a trial build, as asks to move: a list of (way index, (x, z) on that way,
    (dx, dz) to move it by there) and a list of the places as dicts for the log. lines are
    netbuild.build's (each a segment's points with its prefab and way); index maps id(way) to
    the way's place in the list push() moves, for the ways that may move. scale is the map's,
    for furthest(). A place where the one street that can move would still be left on the wall
    at its limit asks for nothing (its dict has "left")."""
    alone = furthest(scale)
    import check_net as cn
    import checks_extra as ce

    class Net:
        pass
    net = Net()
    nk = lambda p: (round(p[0], 3), round(p[1], 3), round(p[2], 3))
    net.segs = [{"id": i, "a": nk(ln[0]), "b": nk(ln[-1]), "prefab": ln.prefab} for i, ln in enumerate(lines)]
    net.kind = {s["id"]: cn.kind_of(s["prefab"]) for s in net.segs}
    net.base = {s["id"]: cn.base_name(s["prefab"]) for s in net.segs}
    net.at = defaultdict(list)
    for s in net.segs:
        net.at[s["a"]].append(s); net.at[s["b"]].append(s)
    net.pos = lambda n, s=None: np.array(n, float)
    # each piece as the game draws it where the build gives that (netbuild's line.game): on the
    # quadratic through the control point with straight heights, the trial found walls the game
    # doesn't draw and missed some it does, the land between two streets read up to a metre off
    samples = {i: np.array(ln if getattr(ln, "game", None) is None else ln.game, float) for i, ln in enumerate(lines)}
    runs = []
    with contextlib.redirect_stdout(io.StringIO()):
        ce.walls(net, samples, runs)
    want = ce.WALL_BAND + ce.WALL_GRID + MARGIN
    asks, places = [], []
    dense = {}
    def pts_of(i):
        if i not in dense:
            P = samples[i]
            d = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(P[:, 0]), np.diff(P[:, 2])))])
            sv = np.linspace(0.0, d[-1], max(2, int(d[-1] / 1.0) + 1))
            dense[i] = np.stack([np.interp(sv, d, P[:, k]) for k in (0, 2)], 1)
        return dense[i]
    for u, v, P, rows in runs:
        k, g, dy = max(rows, key=lambda r: r[2] - r[1])    # the worst place, as the check has it
        if dy <= FROM:
            continue
        wu = index.get(id(getattr(lines[u["id"]], "way", None)))
        wv = index.get(id(getattr(lines[v["id"]], "way", None)))
        place = {"x": float(P[k, 0]), "z": float(P[k, 2]), "higher": float(dy), "between": float(min(r[1] for r in rows)),
                 "pieces": (u["prefab"], v["prefab"]), "ways": (wu, wv), "moved": 0.0, "short": 0.0}
        places.append(place)
        if wu is None and wv is None:
            continue
        share = 0.5 if wu is not None and wv is not None and wu != wv else 1.0
        if wu == wv and wu is not None:
            share = 0.5      # two legs of one street: each leg takes half
        Q = pts_of(v["id"])
        mine = []
        for k, g, dy in rows:
            need = want - max(g, 0.0)
            if need <= 0:
                continue
            p = P[k, [0, 2]]
            d = np.hypot(*(Q - p).T)
            q = Q[int(d.argmin())]
            n = (p - q) / max(float(d.min()), 1e-6)
            m = min(need * share, MOST if share == 0.5 else alone)
            place["moved"] = max(place["moved"], m * (2 if share == 0.5 else 1))
            place["short"] = max(place["short"], need - m / share)
            # (the fourth item is the place's index in places, which the check of the moves
            # judges them by)
            if wu is not None:
                mine.append((wu, (float(p[0]), float(p[1])), (float(n[0] * m), float(n[1] * m)), len(places) - 1))
            if wv is not None:
                mine.append((wv, (float(q[0]), float(q[1])), (float(-n[0] * m), float(-n[1] * m)), len(places) - 1))
        if share == 1.0 and place["short"] > MARGIN:
            # one street, and at its limit the land between would still be narrower than the
            # band the check allows: it stays on its real line
            place["left"] = True
            place["moved"] = 0.0
            continue
        asks += mine
    return asks, places


def push(ways, asks, fixed_keys=(), first=None, alone=ALONE, tapers=None):
    """ways with the asks carried out: a new list, the moved ways as copies with new pts. Each
    ask is (way index, a point on it, the move wanted there[, its place]). fixed_keys are points
    (key) that must stay where they are, besides the ends and joints of ways that may not move.
    first is the ways before any round's moves: no point ends further than alone (furthest() for
    the map) from where it was there. tapers maps a place to the taper its asks ease out over
    (TAPER for the rest). Returns the ways and the indices of those that changed."""
    tapers = tapers or {}
    geom = {}
    def g_(wi):
        if wi not in geom:
            P = np.array(ways[wi]["pts"], float)
            geom[wi] = (P, _arcs(P), _normals(P))
        return geom[wi]
    # each ask as [way, arc along it, nearest point's index, move wanted along the left normal there]
    laid = []
    for ask in asks:
        wi, p, vec = ask[:3]
        P, s, N = g_(wi)
        sa, _ = _project(np.array(p), P, s)
        i = int(np.abs(s - sa).argmin())
        laid.append([wi, sa, i, float(np.array(vec) @ N[i]), tapers.get(ask[3], TAPER) if len(ask) > 3 else TAPER])
    def lay():
        out = {}
        sides = {}
        for wi, sa, i, m, taper in laid:
            P, s, N = g_(wi)
            left, right = sides.setdefault(wi, (np.zeros(len(P)), np.zeros(len(P))))
            w = _smooth(1.0 - (np.abs(s - sa) - HOLD) / taper)
            if m > 0:
                np.maximum(left, m * w, out=left)
            else:
                np.maximum(right, -m * w, out=right)
        for wi, (left, right) in sides.items():
            out[wi] = (left - right)[:, None] * g_(wi)[2]
        return out
    disp = lay()       # way -> (points, 2) moves
    # A street asked to move both ways at once stays where it is: the middle leg of a zig-zag,
    # with a leg above it and a leg below. What it can't give, the street on the other side of
    # each ask gives instead, up to alone (find() puts the two asks of a pair one after the
    # other, with opposite moves)
    more = {}
    for k in range(len(asks) - 1):
        a, b = asks[k], asks[k + 1]
        if a[2] != (-b[2][0], -b[2][1]):
            continue
        for me, other in ((k, k + 1), (k + 1, k)):
            wi, sa, i, m = laid[me][:4]
            got = float(disp[wi][i] @ g_(wi)[2][i]) * (1 if m > 0 else -1)
            if abs(m) - got > 0.25:
                more[other] = max(more.get(other, 0.0), abs(m) - got)
    if more:
        for k, extra in more.items():
            m = laid[k][3]
            laid[k][3] = math.copysign(min(abs(m) + extra, max(alone, abs(m))), m)
        disp = lay()
    # every point more than one way uses, or one way uses twice, has to move as one
    uses = defaultdict(list)
    for wi, w in enumerate(ways):
        for i, p in enumerate(w["pts"]):
            uses[key(p)].append((wi, i))
    fixed_keys = set(fixed_keys)
    shared = {k_: u for k_, u in uses.items() if len(u) > 1 or k_ in fixed_keys}
    target = {}
    for k_, u in shared.items():
        if not any(wi in disp and np.hypot(*disp[wi][i]) > 1e-6 for wi, i in u):
            continue
        if k_ in fixed_keys or any(not movable(ways[wi]) for wi, i in u):
            target[k_] = np.zeros(2)
        else:
            # the junction goes where the streets that are moving there agree to: a street and
            # the two halves of the street it meets move together, and the two arms of a fork,
            # pushed apart from each other, leave their junction where it is
            own = [disp[wi][i] for wi, i in u if wi in disp and np.hypot(*disp[wi][i]) > 1e-6]
            target[k_] = np.mean(own, axis=0)
    # each way takes up the difference at its shared points, eased along itself as far as the
    # next shared point on each side
    joints = defaultdict(list)
    for k_, u in shared.items():
        for wi, i in u:
            joints[wi].append(i)
    for k_, t in target.items():
        for wi, i in shared[k_]:
            w = ways[wi]
            if not movable(w):
                continue
            P, s, N = g_(wi)
            if wi not in disp:
                disp[wi] = np.zeros((len(P), 2))
            c = t - disp[wi][i]
            if np.hypot(*c) < 1e-6:
                continue
            others = sorted(set(joints[wi]) - {i})
            lo = max([j for j in others if j < i], default=None)
            hi = min([j for j in others if j > i], default=None)
            # a street with no move of its own follows gently; one whose move the junction
            # doesn't share comes out to it quickly
            follow = FOLLOW if np.hypot(*disp[wi][i]) < 1e-6 else FORK
            f = np.zeros(len(P))
            f[i] = 1.0
            if i > 0:
                reach = min(follow, s[i] - s[lo]) if lo is not None else follow
                f[:i] = _smooth(1.0 - (s[i] - s[:i]) / max(reach, 1e-6))
            if i < len(P) - 1:
                reach = min(follow, s[hi] - s[i]) if hi is not None else follow
                f[i + 1:] = _smooth(1.0 - (s[i + 1:] - s[i]) / max(reach, 1e-6))
            disp[wi] = disp[wi] + f[:, None] * c
    out, changed = list(ways), []
    for wi, d in disp.items():
        if float(np.hypot(*d.T).max()) < 1e-9:
            continue
        P = g_(wi)[0] + d
        if first is not None:
            P0 = np.array(first[wi]["pts"], float)
            far = np.hypot(*(P - P0).T)
            P = P0 + (P - P0) * np.minimum(1.0, alone / np.maximum(far, 1e-9))[:, None]
        w = dict(ways[wi])
        w["pts"] = [(float(x), float(z)) for x, z in P]
        w.pop("real", None)
        out[wi] = w
        changed.append(wi)
    # shared points must still be shared, to the last digit
    place = {}
    for k_, u in shared.items():
        if any(wi in changed for wi, i in u):
            wi0, i0 = next((wi, i) for wi, i in u if wi in changed)
            p = out[wi0]["pts"][i0]
            for wi, i in u:
                if wi in changed:
                    out[wi]["pts"][i] = p
                elif key(out[wi]["pts"][i]) != key(p):
                    place[k_] = (wi, i)
    if place:
        raise RuntimeError(f"wallpush: {len(place)} shared point(s) came apart")
    return out, sorted(changed)


def trial_ways(ways):
    """Copies of the ways for a trial build, and the index find() needs to get back from a
    built line's way to the way's place in the list."""
    copies = [dict(w, pts=list(w["pts"])) for w in ways]
    index = {id(c): i for i, (c, w) in enumerate(zip(copies, ways)) if movable(w)}
    return copies, index


def move(ways, asks, places, others=(), first=None, log=print, scale=1.0, tapers=None):
    """Carry out find()'s asks on the ways, and say what was done. others are other files' ways
    (the railways): a point shared with one stays put. scale is the map's, for furthest().
    tapers as push(). Returns the new ways and the indices of the changed ones."""
    if not places:
        return ways, []
    alone = furthest(scale)
    fixed = {key(p) for w in others for p in w["pts"]}
    out, changed = push(ways, asks, fixed, first, alone, tapers)
    was = first if first is not None else ways
    far = max((float(np.hypot(*(np.array(out[wi]["pts"]) - np.array(was[wi]["pts"])).T).max()) for wi in changed), default=0.0)
    stuck = [p for p in places if p["ways"] == (None, None)]
    left = [p for p in places if p.get("left")]
    short = [p for p in places if p["short"] > 0.05 and p["ways"] != (None, None) and not p.get("left")]
    log(f"  {len(places)} stretch(es) of street left on a wall over {FROM:g} m high with too little land beside it: "
        f"{len(changed)} street(s) moved apart, at most {far:.1f} m sideways")
    if short:
        log(f"  {len(short)} of them would need a street moved over {MOST:g} m ({alone:g} m for one that moves alone) and are left closer than the band: "
            + "; ".join(f"({p['x']:.0f}, {p['z']:.0f}) {p['short']:.1f} m short" for p in sorted(short, key=lambda p: -p["short"])[:12]))
    if left:
        log(f"  {len(left)} where the one street that can move would still stand on the wall {alone:g} m from its line, left on its real line: "
            + "; ".join(f"({p['x']:.0f}, {p['z']:.0f}) {p['higher']:.1f} m high, {p['short'] + alone:.1f} m needed" for p in sorted(left, key=lambda p: -p["short"])[:12]))
    if stuck:
        log(f"  {len(stuck)} between pieces that are not free streets (motorways, ramps, bridge ends) left as they are: "
            + "; ".join(f"({p['x']:.0f}, {p['z']:.0f}) {p['higher']:.1f} m" for p in sorted(stuck, key=lambda p: -p["higher"])[:12]))
    if places:
        for p in sorted(places, key=lambda p: -p["higher"]):
            log(f"    wall ({p['x']:.0f}, {p['z']:.0f}) {p['higher']:.1f} m high, {p['between']:.1f} m between, "
                f"{' / '.join(p['pieces'])}: " + ("left on its line" if p.get("left") else f"moved apart {p['moved']:.1f} m")
                + (f", {p['short']:.1f} m short" if p["short"] > 0.05 and not p.get("left") else ""))
    # where each moved street now stands furthest from its first line
    for wi in changed:
        d = np.hypot(*(np.array(out[wi]["pts"]) - np.array(was[wi]["pts"])).T)
        i = int(d.argmax())
        if d[i] >= 0.5:
            log(f"    street (osm {out[wi].get('osm')}) at ({was[wi]['pts'][i][0]:.0f}, {was[wi]['pts'][i][1]:.0f}) now {d[i]:.1f} m from its line")
    return out, changed
