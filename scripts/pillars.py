"""Keep the pillars of elevated pieces out of the lanes of the roads and railways under them.

The game stands a pillar under a node of an elevated or bridge piece when every piece at that
node is elevated (a ground road, slope or tunnel there wins and the node gets none), and it
does so without looking at anything built in the same step (NetNode.UpdateBuilding and
TestNodeBuilding; NetManager.OverlapQuad skips segments still in the update queue, so the
bridge mod's build, which makes everything in one simulation step, never has a pillar cancelled
by the road under it). Where the build put such a node over another road, the pillar stood in
its lanes: at the Dowse interchange the nodes of the ring over SH2 and of its ramps did, and so
did others at Ngauranga, Thorndon and Aotea Quay (review/game_rules/structures.md section 6).

The build places nodes along a line by distance and bend alone (netbuild.place), so where they
fall on a viaduct has nothing to do with what is under it. clear() runs once the heights and
pieces are settled: each pillar node that stands on a lower piece slides along its own line,
between its neighbours, to the nearest place clear of everything under it. The line keeps its
shape, since the node stays on the curve the two pieces drew, and the deck keeps its height
over whatever it crosses: the node is raised as far as needed for the deck nowhere to come
down more than DECK_SAG, within the piece's grade.

The deck can pass over a road between two nodes; only the nodes carry pillars. A slide is taken
only if it keeps each piece within its grade (and check_net's), the line within OFF_PATH of where
it was and no more winding, so it adds none of check_net's faults. Junction nodes stay put. Set
PILLAR_DEBUG=1 to print each node slid and each one left, with the reasons.
"""
import math
import os
from collections import Counter

import numpy as np

import check_net as cn

PILLAR_UP = 3.0      # a node this far above the ground stands on a pillar, and a piece this far
                     # below the node is under it (as check_net)
PILLAR_CLEAR = 2.0   # check_net's margin from the lower piece's edge ...
PILLAR_HALF = 3.0    # ... plus the pillar's own half width, wanted where there is room
REACH = 40.0         # the furthest a node slides
GAP_NODE = 10.0      # a slid node stays this far from its neighbour ...
GAP_JUNCTION = 14.0  # ... or this far from a junction, which the game cuts back at
MAX_LEN = 100.0      # neither piece left grows longer than this ...
MAX_TURN = 45.0      # ... or turns more than this many degrees
DECK_SAG = 0.0       # the deck may come down at most this much anywhere (lower, a ramp sinks towards
                     # the road it leaves and check_net sees them overlap for longer)
ELEVATED_ABOVE = 2.5 # the node must stay this far over the ground to keep its elevated piece
WIND_MORE = 3.0      # the two new pieces may turn this many degrees more than the old path
OFF_PATH = 1.0       # ... and stay this close to the old path
# a deck straightened over a crest (_merge) clears what is under it by netbuild.game_clearance for
# its piece (7.6 m under a city deck, 8.6 m under a highway's), or by as much as before
STEP = 1.0
JUNCTION_REACH = 25.0    # a junction of three decks slides this far at most along the two that run through it,
JUNCTION_THROUGH = 35.0  # which meet within this many degrees of straight on; its third piece
JUNCTION_BEND = 12.0     # may then turn this much more than it did (up to MAX_TURN)
OFF_PATH_SPAN = 2.5 # _merge, once a first span is made: the next pillar node along may go if the one piece stays this close
LIFT_MOST = 1.5      # _merge: a span's end may be raised this far at most to carry the deck over what a crest cleared
LIFT_STEP = 0.25


def _quad(a, c, b, n):
    t = np.linspace(0, 1, n)[:, None]
    return (1 - t) ** 2 * a + 2 * (1 - t) * t * c + t ** 2 * b


def _ctrls(P, s, sv, L, A, N, B):
    """Control points of the two pieces A..N and N..B, each from the middle of its stretch of
    the old path P (distances s) as netbuild makes them: 2M - (A + B) / 2."""
    out = []
    for (a_, b_), e0, e1 in (((0.0, sv), (A["x"], A["z"]), N), ((sv, L), N, (B["x"], B["z"]))):
        M = np.array([np.interp((a_ + b_) / 2, s, P[:, 0]), np.interp((a_ + b_) / 2, s, P[:, 1])])
        out.append(2 * M - (np.asarray(e0, float) + np.asarray(e1, float)) / 2)
    return out


def _turn(P):
    d = np.diff(P, axis=0)
    h = np.unwrap(np.arctan2(d[:, 1], d[:, 0]))
    return float(np.abs(np.diff(h)).sum()) * 180 / math.pi if len(h) > 1 else 0.0


def clear(nodes, segments, kinds, ground, others3d=()):
    """Slide pillar nodes off the pieces under them. nodes and segments are netbuild's, with
    heights ("y"), ground ("g") and pieces ("prefab") settled; others3d are the other file's
    built lines (netbuild.Line3D, with their prefab). Changes nodes and segments in place and
    returns (pillar nodes on a lower piece before, after)."""
    # every piece that could be under a pillar, as straight bits with heights and half widths
    Q0, Q1, Y0, Y1, HW, OWN = [], [], [], [], [], []
    def add(pts, prefab, owner):
        if cn.kind_of(prefab) == "tunnel":
            return
        P = np.asarray(pts, float)
        hw = cn.HALF_WIDTH.get(cn.base_name(prefab), 8.0)
        for a, b in zip(P[:-1], P[1:]):
            Q0.append((a[0], a[2])); Q1.append((b[0], b[2])); Y0.append(a[1]); Y1.append(b[1])
            HW.append(hw); OWN.append(owner)
    def seg_pts(sg, n=9):
        A, B = nodes[sg["a"]], nodes[sg["b"]]
        xz = _quad(np.array([A["x"], A["z"]]), np.asarray(sg["ctrl"], float), np.array([B["x"], B["z"]]), n)
        y = np.linspace(A["y"], B["y"], n)
        return np.stack([xz[:, 0], y, xz[:, 1]], 1)
    for k, sg in enumerate(segments):
        add(seg_pts(sg), sg["prefab"], k)
    for line in others3d:
        add(list(line), getattr(line, "prefab", "Basic Road"), -1)
    if not Q0:
        return 0, 0
    Q0, Q1, Y0, Y1 = (np.array(v, float) for v in (Q0, Q1, Y0, Y1))
    HW, OWN = np.array(HW), np.array(OWN)
    D = Q1 - Q0
    DD = np.maximum((D ** 2).sum(1), 1e-9)

    def room(x, z, y, own, near):
        """The least distance from (x, z) to the edge of a piece more than PILLAR_UP under y,
        leaving out the node's own pieces; inf if there is none."""
        idx = near[~np.isin(OWN[near], own)]
        if not len(idx):
            return math.inf
        t = np.clip(((x - Q0[idx, 0]) * D[idx, 0] + (z - Q0[idx, 1]) * D[idx, 1]) / DD[idx], 0, 1)
        dist = np.hypot(Q0[idx, 0] + t * D[idx, 0] - x, Q0[idx, 1] + t * D[idx, 1] - z)
        under = y - (Y0[idx] + t * (Y1[idx] - Y0[idx])) > PILLAR_UP
        if not under.any():
            return math.inf
        return float((dist - HW[idx])[under].min())

    def headroom(x, z, y, own):
        """The least height from a deck at y over (x, z) down to a piece more than PILLAR_UP
        under it whose width (x, z) lies in, leaving out own pieces; inf if there is none."""
        idx = np.nonzero(~np.isin(OWN, own) & (np.minimum(Q0[:, 0], Q1[:, 0]) < x + 30) & (np.maximum(Q0[:, 0], Q1[:, 0]) > x - 30)
                         & (np.minimum(Q0[:, 1], Q1[:, 1]) < z + 30) & (np.maximum(Q0[:, 1], Q1[:, 1]) > z - 30))[0]
        if not len(idx):
            return math.inf
        t = np.clip(((x - Q0[idx, 0]) * D[idx, 0] + (z - Q0[idx, 1]) * D[idx, 1]) / DD[idx], 0, 1)
        dist = np.hypot(Q0[idx, 0] + t * D[idx, 0] - x, Q0[idx, 1] + t * D[idx, 1] - z)
        dy = y - (Y0[idx] + t * (Y1[idx] - Y0[idx]))
        hit = (dist < HW[idx]) & (dy > PILLAR_UP)
        return float(dy[hit].min()) if hit.any() else math.inf

    def is_pillar(i):
        n = nodes[i]
        if len(n["segs"]) == 0 or n.get("hold"):
            return False
        if any(segments[k]["prefab"] != kinds[segments[k]["kind"]]["elevated"] for k in n["segs"]):
            return False
        return n["y"] - n["g"] >= PILLAR_UP

    before = after = 0
    moved = 0
    stuck = []
    for i, n in enumerate(nodes):
        if not is_pillar(i):
            continue
        near = np.nonzero((np.minimum(Q0[:, 0], Q1[:, 0]) < n["x"] + REACH + 40) & (np.maximum(Q0[:, 0], Q1[:, 0]) > n["x"] - REACH - 40)
                          & (np.minimum(Q0[:, 1], Q1[:, 1]) < n["z"] + REACH + 40) & (np.maximum(Q0[:, 1], Q1[:, 1]) > n["z"] - REACH - 40))[0]
        own = list(n["segs"])
        r0 = room(n["x"], n["z"], n["y"], own, near)
        if r0 >= PILLAR_CLEAR:
            continue
        before += 1
        extra, reach = [], REACH
        if len(own) == 3:
            # a junction of three decks (a street joining a bridge over the motorway, its pier on
            # the edge of a lane at (-508, 4494) on the 1.5x map): it slides along the two
            # pieces that run on through it, and the third follows with its end
            def away(k):
                d = np.asarray(segments[k]["ctrl"], float) - np.array([n["x"], n["z"]])
                return d / (np.linalg.norm(d) or 1.0)
            pair = min(((a_, b_) for a_ in own for b_ in own if a_ < b_), key=lambda t: float(np.dot(away(t[0]), away(t[1]))))
            if float(np.dot(away(pair[0]), away(pair[1]))) > -math.cos(math.radians(JUNCTION_THROUGH)):
                after += 1
                continue
            s1, s2 = segments[pair[0]], segments[pair[1]]
            extra, reach = [k for k in own if k not in pair], JUNCTION_REACH
        elif len(own) != 2:
            after += 1          # a larger junction stays where it is
            continue
        else:
            s1, s2 = segments[own[0]], segments[own[1]]
        # the path from one neighbour through this node to the other, along the two curves
        A = s1["b"] if s1["a"] == i else s1["a"]
        B = s2["b"] if s2["a"] == i else s2["a"]
        if A == B:
            after += 1
            continue
        def half(sg, start):
            # points from node `start` along segment sg to its other end
            P = _quad(np.array([nodes[sg["a"]]["x"], nodes[sg["a"]]["z"]]), np.asarray(sg["ctrl"], float),
                      np.array([nodes[sg["b"]]["x"], nodes[sg["b"]]["z"]]), 200)
            return P if sg["a"] == start else P[::-1]
        P1 = half(s1, A)                 # A .. i
        P2 = half(s2, i)                 # i .. B
        P = np.concatenate([P1, P2[1:]])
        s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
        sn, L = float(s[len(P1) - 1]), float(s[-1])
        yA, yi, yB = nodes[A]["y"], n["y"], nodes[B]["y"]
        old = lambda v: np.interp(v, [0.0, sn, L], [yA, yi, yB])
        # each new piece is no steeper than the piece's grade (or check_net's limit for it, if
        # lower), or than the old piece on its side
        kg = kinds[s1["kind"]]["grade"]
        kg1 = min(kg, cn.GRADE.get(cn.base_name(s1["prefab"]), kg))
        kg2 = min(kg, cn.GRADE.get(cn.base_name(s2["prefab"]), kg))
        g1, g2 = abs(yi - yA) / max(sn, 1e-6), abs(yB - yi) / max(L - sn, 1e-6)
        gapA = GAP_JUNCTION if len(nodes[A]["segs"]) > 2 else GAP_NODE
        gapB = GAP_JUNCTION if len(nodes[B]["segs"]) > 2 else GAP_NODE
        if extra:
            gapA = gapB = GAP_JUNCTION
        lo, hi = max(sn - reach, gapA), min(sn + reach, L - gapB)
        cands = np.arange(lo, hi + 1e-6, STEP)
        cands = cands[np.argsort(np.abs(cands - sn), kind="stable")]
        grid = np.linspace(0, L, 81)[1:-1]
        turn0 = _turn(P)
        best = None
        why = Counter()
        for want in (PILLAR_CLEAR + PILLAR_HALF, PILLAR_CLEAR + 0.5):
            for sv in cands:
                if sv > MAX_LEN or L - sv > MAX_LEN:
                    why["length"] += 1
                    continue
                x, z = float(np.interp(sv, s, P[:, 0])), float(np.interp(sv, s, P[:, 1]))
                # the lowest height here that keeps the deck everywhere within DECK_SAG of before
                h = old(grid) - DECK_SAG
                left, right = grid < sv, grid > sv
                need = [old(sv) - DECK_SAG]
                if left.any():
                    need.append(float(np.max(yA + (h[left] - yA) * sv / grid[left])))
                if right.any():
                    need.append(float(np.max(yB + (h[right] - yB) * (L - sv) / (L - grid[right]))))
                y = max(need)
                lim1, lim2 = max(kg1, g1) + 0.0005, max(kg2, g2) + 0.0005
                if abs(y - yA) / sv > lim1 or abs(yB - y) / (L - sv) > lim2:
                    why["grade"] += 1
                    continue
                g = float(ground(np.array([x]), np.array([z]))[0])
                if y - g < ELEVATED_ABOVE:
                    why["low"] += 1
                    continue
                k = int(np.searchsorted(s, sv))
                if _turn(P[:k + 1]) > MAX_TURN or _turn(P[k:]) > MAX_TURN:
                    why["turn"] += 1
                    continue
                if room(x, z, y, own, near) < want:
                    why["blocked"] += 1
                    continue
                # the two new curves together may turn no more than the old path did
                C1, C2 = _ctrls(P, s, sv, L, nodes[A], (x, z), nodes[B])
                Q = np.concatenate([_quad(np.array([nodes[A]["x"], nodes[A]["z"]]), C1, np.array([x, z]), 40),
                                    _quad(np.array([x, z]), C2, np.array([nodes[B]["x"], nodes[B]["z"]]), 40)[1:]])
                if _turn(Q) > turn0 + WIND_MORE:
                    why["wind"] += 1
                    continue
                if np.sqrt(((Q[:, None, :] - P[None, :, :]) ** 2).sum(2).min(1)).max() > OFF_PATH:
                    why["off path"] += 1
                    continue
                # a junction's third piece: from the new place to its far end, arriving there
                # as it did, no steeper than its grade (or than it was) and little more bent
                third = []
                for k in extra:
                    se = segments[k]
                    F = nodes[se["b"] if se["a"] == i else se["a"]]
                    pf, c0 = np.array([F["x"], F["z"]]), np.asarray(se["ctrl"], float)
                    Le = float(np.hypot(*(pf - np.array([x, z]))))
                    L0 = float(np.hypot(F["x"] - n["x"], F["z"] - n["z"]))
                    kge = kinds[se["kind"]]["grade"]
                    kge = max(min(kge, cn.GRADE.get(cn.base_name(se["prefab"]), kge)), abs(n["y"] - F["y"]) / max(L0, 1e-6))
                    u = c0 - pf
                    lu = float(np.linalg.norm(u))
                    if Le < GAP_JUNCTION or lu < 1e-6 or abs(y - F["y"]) / Le > kge + 0.0005:
                        third = None
                        break
                    u = u / lu
                    want_c = c0 + (np.array([x, z]) - np.array([n["x"], n["z"]])) / 2
                    c1 = pf + u * max(float(np.dot(want_c - pf, u)), 0.05 * Le)
                    t0 = _turn(_quad(np.array([n["x"], n["z"]]), c0, pf, 40))
                    if _turn(_quad(np.array([x, z]), c1, pf, 40)) > min(max(t0 + JUNCTION_BEND, 30.0), max(t0, MAX_TURN)):
                        third = None
                        break
                    third.append((k, c1))
                if third is None:
                    why["third piece"] += 1
                    continue
                best = (sv, x, z, y, g, third)
                break
            if best:
                break
        if best is None:
            after += 1
            stuck.append(i)
            if os.environ.get("PILLAR_DEBUG"):
                print(f"    left: ({n['x']:.0f}, {n['z']:.0f}) room {r0:.1f} m, path {lo:.0f} to {hi:.0f} of {L:.0f} m, {dict(why)}")
            continue
        sv, x, z, y, g, third = best
        for k, c1 in third:
            segments[k]["ctrl"] = c1
        if os.environ.get("PILLAR_DEBUG"):
            print(f"    slid: ({n['x']:.0f}, {n['z']:.0f}) {sv - sn:+.0f} m to ({x:.0f}, {z:.0f}), up {y - n['y']:.1f} m")
        # each piece follows its stretch of the old path
        s1["ctrl"], s2["ctrl"] = _ctrls(P, s, sv, L, nodes[A], (x, z), nodes[B])
        n["x"], n["z"], n["y"], n["g"] = x, z, y, g
        moved += 1
    merged = _merge(nodes, segments, stuck, is_pillar, headroom, kinds)
    after -= merged
    print(f"  pillars on a road or track below: {before} nodes, {moved} slid clear, {merged} taken out "
          f"(the deck spans from neighbour to neighbour), {after} left")
    return before, after


def _merge(nodes, segments, left, is_pillar, headroom, kinds):
    """Take out each pillar node in left that no slide could clear, joining its two pieces into
    one that spans from neighbour to neighbour, where one piece can: an overbridge drawn with a
    node over each carriageway it crosses (at (69, 7297) a 42 m bridge with two nodes, each in a
    carriageway's lanes) is one span with no pillar between its ends. Taken only where one piece
    of the same kind and prefab, the right way round, follows the old path within OFF_PATH both
    ways, is no longer than MAX_LEN, turns no more than MAX_TURN, and its deck, straight from end
    to end, comes nowhere lower than the old one (DECK_SAG) or, over a crest, still clears what
    it crosses by the game's clearance for its piece (or as much as before, where that was less).
    Removes the nodes and pieces in place and returns how many nodes were taken out."""
    gone_n, gone_s = set(), set()
    _d = lambda i, why: os.environ.get("PILLAR_DEBUG") and print(f"    kept: ({nodes[i]['x']:.0f}, {nodes[i]['z']:.0f}) {why}")

    def liftable(X, own):
        """How far node X, an end of the span, may be raised: (the most, its other piece's far
        end height and plan length, that piece's grade limit), or None where it must stay (a
        junction, an end, a node with a ground piece, or one held)."""
        n = nodes[X]
        if len(n["segs"]) != 2 or n.get("hold"):
            return None
        o = next((k for k in n["segs"] if k not in own), None)
        if o is None or any(segments[k]["prefab"] != kinds[segments[k]["kind"]]["elevated"] for k in n["segs"]):
            return None
        so = segments[o]
        far = nodes[so["b"] if so["a"] == X else so["a"]]
        Lo = math.hypot(far["x"] - n["x"], far["z"] - n["z"])
        kg = kinds[so["kind"]]["grade"]
        kg = min(kg, cn.GRADE.get(cn.base_name(so["prefab"]), kg))
        return far["y"], Lo, max(kg, abs(n["y"] - far["y"]) / max(Lo, 1e-6))

    # more than once: a node kept between two pillar nodes may go once its neighbour has (the
    # bridge at (-1171, 2213) on the 1.5x map, three nodes over the motorway's two carriageways)
    for sweep in range(3):
        count = len(gone_n)
        for i in left:
            if i in gone_n or not is_pillar(i) or len(nodes[i]["segs"]) != 2:
                continue
            k1, k2 = nodes[i]["segs"]
            if segments[k1]["b"] != i:
                k1, k2 = k2, k1
            s1, s2 = segments[k1], segments[k2]
            if s1["b"] != i or s2["a"] != i:
                _d(i, "not one line"); continue
            if s1["kind"] != s2["kind"] or s1["prefab"] != s2["prefab"] or s1.get("role") != s2.get("role"):
                _d(i, "pieces differ"); continue
            A, B = s1["a"], s2["b"]
            if A == B or A in gone_n or B in gone_n:
                continue
            pa = np.array([nodes[A]["x"], nodes[A]["z"]])
            pb = np.array([nodes[B]["x"], nodes[B]["z"]])
            pi = np.array([nodes[i]["x"], nodes[i]["z"]])
            P = np.concatenate([_quad(pa, np.asarray(s1["ctrl"], float), pi, 100),
                                _quad(pi, np.asarray(s2["ctrl"], float), pb, 100)[1:]])
            s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
            L, sn = float(s[-1]), float(s[99])
            if L > MAX_LEN or _turn(P) > MAX_TURN:
                _d(i, f"length {L:.0f} or turn {_turn(P):.0f}"); continue
            M = np.array([np.interp(L / 2, s, P[:, 0]), np.interp(L / 2, s, P[:, 1])])
            C = 2 * M - (pa + pb) / 2
            if sweep:
                # a longer span leaves each end the way the old pieces did, where one curve can,
                # so the nodes at its ends stay smooth (a corner there is cut back by the game)
                ta, tb = np.asarray(s1["ctrl"], float) - pa, np.asarray(s2["ctrl"], float) - pb
                den = ta[0] * tb[1] - ta[1] * tb[0]
                if abs(den) > 1e-6 * (np.linalg.norm(ta) * np.linalg.norm(tb) or 1.0):
                    r = pb - pa
                    u = (r[0] * tb[1] - r[1] * tb[0]) / den
                    w = (r[0] * ta[1] - r[1] * ta[0]) / den
                    if u > 0 and w > 0:
                        C = pa + u * ta
            Q = _quad(pa, C, pb, 80)
            off =max(np.sqrt(((Q[:, None, :] - P[None, :, :]) ** 2).sum(2).min(1)).max(),
                      np.sqrt(((P[:, None, :] - Q[None, :, :]) ** 2).sum(2).min(1)).max())
            if off > (OFF_PATH if sweep == 0 else OFF_PATH_SPAN):
                _d(i, f"off path {off:.1f} m"); continue
            yA, yi, yB = nodes[A]["y"], nodes[i]["y"], nodes[B]["y"]
            if yi - DECK_SAG > yA + (yB - yA) * sn / max(L, 1e-6) + 1e-6:
                # a crest: the straight deck comes lower than the old one, so it must still clear
                # whatever is under it by the game's clearance, or by as much as before where that was less
                import netbuild as nb
                # how far the straight deck falls short at each place it passes over something
                short = []
                for f in np.linspace(0.05, 0.95, 19):
                    x, z = Q[int(round(f * (len(Q) - 1)))]
                    y_new = yA + (yB - yA) * f
                    y_old = float(np.interp(f * L, [0.0, sn, L], [yA, yi, yB]))
                    h_new = headroom(x, z, y_new, [k1, k2])
                    if h_new < math.inf:
                        short.append((f, min(nb.game_clearance(s1["kind"], kinds), headroom(x, z, y_old, [k1, k2])) - h_new))
                lift = (0.0, 0.0)
                if any(d > 1e-6 for _, d in short):
                    # ... made up by raising the span's ends, as little as does it, where each is a
                    # plain deck node and its other piece and the span stay within their grades
                    la, lb = liftable(A, (k1, k2)), liftable(B, (k1, k2))
                    kg = kinds[s1["kind"]]["grade"]
                    kg = max(min(kg, cn.GRADE.get(cn.base_name(s1["prefab"]), kg)), abs(yi - yA) / max(sn, 1e-6), abs(yB - yi) / max(L - sn, 1e-6))
                    steps = np.arange(0.0, LIFT_MOST + 1e-6, LIFT_STEP)
                    lift = None
                    for a_, b_ in sorted(((a_, b_) for a_ in (steps if la else [0.0]) for b_ in (steps if lb else [0.0])),
                                         key=lambda t: (t[0] + t[1], abs(t[0] - t[1]))):
                        if any(d - (a_ + (b_ - a_) * f) > 1e-6 for f, d in short):
                            continue
                        if abs(yB + b_ - yA - a_) / max(L, 1e-6) > kg + 1e-6:
                            continue
                        if a_ and abs(yA + a_ - la[0]) / max(la[1], 1e-6) > la[2] + 1e-6:
                            continue
                        if b_ and abs(yB + b_ - lb[0]) / max(lb[1], 1e-6) > lb[2] + 1e-6:
                            continue
                        lift = (float(a_), float(b_))
                        break
                if lift is None:
                    _d(i, "crest"); continue        # the node holds the deck up over something: that crest stays
                nodes[A]["y"] += lift[0]
                nodes[B]["y"] += lift[1]
            if os.environ.get("PILLAR_DEBUG"):
                print(f"    taken out: ({nodes[i]['x']:.0f}, {nodes[i]['z']:.0f}), one {L:.0f} m piece from "
                      f"({nodes[A]['x']:.0f}, {nodes[A]['z']:.0f}) to ({nodes[B]['x']:.0f}, {nodes[B]['z']:.0f})")
            s1.update(b=B, ctrl=C, tb=s2["tb"], mid=M)
            if "sb" in s1:
                # its arcs along its way, for the other file's clearances (the second piece may be
                # on the next way, so the span is carried on along the first)
                s1["sb"] = s2["sb"] if s1.get("wi") == s2.get("wi") else s1["sa"] + (s1["sb"] - s1["sa"]) * L / max(sn, 1e-6)
            nodes[B]["segs"] = [k1 if o == k2 else o for o in nodes[B]["segs"]]
            nodes[i]["segs"] = []
            gone_n.add(i)
            gone_s.add(k2)
        if len(gone_n) == count:
            break
    if not gone_n:
        return 0
    keep_n = [k for k in range(len(nodes)) if k not in gone_n]
    keep_s = [k for k in range(len(segments)) if k not in gone_s]
    nmap = {old: new for new, old in enumerate(keep_n)}
    smap = {old: new for new, old in enumerate(keep_s)}
    segments[:] = [segments[k] for k in keep_s]
    for sg in segments:
        sg["a"], sg["b"] = nmap[sg["a"]], nmap[sg["b"]]
    nodes[:] = [nodes[k] for k in keep_n]
    for n in nodes:
        n["segs"] = [smap[k] for k in n["segs"]]
    return len(gone_n)
