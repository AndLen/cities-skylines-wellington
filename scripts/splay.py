"""Open out the shallow forks of streets.

Where a street leaves a junction beside another, a few degrees off it, the game cuts both back
to where their edges part (corners.py): 40 to 100 m of the two drawn as one stretched junction,
the pieces inside it eaten (check_net's short and swallowed, the torn zebra crossings and
pavement wedges), and where the first piece ends before the edges part, the rest of the street
lies in the other's carriageway (check_net's overlap). The real streets fork like that because
they are 6 to 10 m wide and stand at different heights on a hillside; the game's are 16 m wide.

separate.py eases two lines that meet apart over 90 m from their junction (TAPER), which suits a
motorway ramp, and hardly moves a line near any junction at all, so it leaves a street fork as
it found it. splay() runs after it, on the versions with local streets only. At each junction
it looks at every pair of legs that leave within FORK degrees of each other and whose edges
part only after LONG_CUT, or come back into each other further on, and moves one of them
sideways, away from the other: out to their full widths and GAP apart by REACH_FULL from the
junction, leaving it squarely enough that the game's cut is about 25 m, and held there for as
long as the two run side by side. Where the land under the two stands more than WALL_DY apart
they are put WALL_GAP further apart, so the lower one's levelled band doesn't take the ground
from under the higher one's edge (check_net's wall). The leg that moves is the one that doesn't
carry on through the junction; where neither does, each moves half. The move is eased back to
nothing before the leg's next junction, which stays where it is, unless that is on the other
leg too (two streets that part and meet again). A leg is not moved where that would bring it
closer to a third line than it was, nor further than MOST.
"""
import math

import numpy as np
from scipy import ndimage as nd
from scipy.spatial import cKDTree
import pointkey

HALF_WIDTH = {"Four Lane Highway": 13.0, "Highway": 11.0, "Asymmetric Highway": 10.4,
              "Two Lane Highway": 8.0, "HighwayRamp": 6.0, "Train Track": 5.0, "Basic Road": 8.0,
              "Medium Road": 16.0, "Large Road": 16.0, "Oneway Road": 8.0, "Large Oneway": 16.0,
              "Small 4 Lane Road": 8.0, "Small 3 Lane 1 Way Road": 8.0, "Small 4 Lane 1 Way Road": 8.0}
MOVES = ("Basic Road", "Oneway Road", "Small 4 Lane Road", "Small 3 Lane 1 Way Road", "Small 4 Lane 1 Way Road")
STEP = 2.0          # the legs are sampled this often, in metres
LOOK = 160.0        # how far along each leg from the junction
FORK = 80.0         # two legs leaving within this many degrees of each other may be a shallow fork (at 75 the fork
                    # at 2162,653 on the 1.5x map was left: 76 degrees over its first 8 m, then 12 m apart for 60 m)
LONG_CUT = float(__import__("os").environ.get("NET_SPLAY_CUT", "32"))     # ... if their edges part only this far along, or come back over SLACK into each other after,
SLACK = 1.0         # for RUN or more
RUN = 8.0
LOOP_LONG = 2 * LOOK + 80.0   # a way both of whose ends are at the junction is two legs to open if it is this long
SHORT_LEG = 45.0    # a leg shorter than this to its dead end or its next junction is left (a stub can't ease out and back)
PARTED = 4.0        # the two have parted for good once they are this much further apart than they need be
GAP = 1.0           # the clear space wanted between the edges of the two
REACH_FULL = 28.0   # the legs are their full widths apart this far from the junction
END_EASE = 24.0     # a move is eased to nothing over this stretch before the leg's next junction
WALL_DY = 1.5       # where the land under the two legs differs by more than this (to WALL_DY_FULL: in part) ...
WALL_DY_FULL = 2.5
WALL_GAP = 7.0      # ... they stand this much further apart (checks_extra.WALL_BAND + WALL_GRID, less GAP)
FAIR_RADIUS = 16.0  # a moved leg turns no tighter than this, or than it did before
FAIR_SPREAD = 4     # samples each side of a tight place that are smoothed with it
SELF_FAR = 40.0     # a leg's own stretch this much further along it is another line to keep clear of
MOST = 16.0         # no leg moves further sideways than this
THROUGH = 30.0      # a leg carries on through the junction if another leaves within this of straight on
DOUBLE_FAR = 110.0  # netbuild.DOUBLE_FAR
MOST_LEGS = 4       # a junction of more legs than this is left as it is: moving one leg there crowds another
OTHER_NEAR = 15.0   # a third line this close to the moved leg's old place, beyond REACH_FULL from the junction, ...
OTHER_LOSS = 0.75   # ... may not come closer by more than this

key = pointkey.key


def _topology(ways):
    occ = {}
    for i, w in enumerate(ways):
        for k, p in enumerate(w["pts"]):
            occ.setdefault(key(p), []).append((i, k))
    return occ


def _legs_at(ways, occ, k):
    out = []
    for i, n in occ[k]:
        if n < len(ways[i]["pts"]) - 1:
            out.append((i, n, 1))
        if n > 0:
            out.append((i, n, -1))
    return out


def _unit(v):
    v = np.asarray(v, float)
    return v / max(float(np.linalg.norm(v)), 1e-9)


def _angle(u, v):
    return math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(_unit(u), _unit(v)))))))


def _dir(ways, leg, along=8.0):
    """The direction a leg leaves its point in, over its first `along` metres."""
    i, n, step = leg
    pts = ways[i]["pts"]
    p0, d, m = pts[n], 0.0, n
    while 0 <= m + step < len(pts) and d < along:
        m += step
        d = math.dist(p0, pts[m])
    return _unit(np.subtract(pts[m], p0))


def _follow(ways, occ, leg, reach, through=False):
    """The leg as vertices [(x, z)], each with its (way, point index) places, running away from
    the junction: on through joins (points where just two legs meet), and with `through` straight
    on through junctions too. Stops at a junction, a dead end, or `reach`. Returns (points, refs,
    why it stopped, key where it stopped)."""
    i, n, step = leg
    pts, refs = [ways[i]["pts"][n]], [[(i, n)]]
    total, why, seen = 0.0, "reach", {i}
    while total < reach:
        m = n + step
        if not 0 <= m < len(ways[i]["pts"]):
            why = "end"
            break
        p = ways[i]["pts"][m]
        total += math.dist(pts[-1], p)
        pts.append(p); refs.append([(i, m)])
        n = m
        if len(occ[key(p)]) == 1 and 0 < m < len(ways[i]["pts"]) - 1:
            continue                                  # a plain point of the way
        legs = [l for l in _legs_at(ways, occ, key(p)) if not (l[0] == i and l[1] == n and l[2] == -step)]
        if len(legs) == 1 and legs[0][0] == i:
            continue                                  # a plain point of the way
        if len(legs) == 0:
            why = "end"
            break
        nxt = None
        if len(legs) == 1:
            nxt = legs[0]
        elif through:
            # straight on, if a leg leaves within THROUGH of it
            d0 = _unit(np.subtract(pts[-1], pts[-2]))
            best = min(legs, key=lambda l: _angle(d0, _dir(ways, l)))
            if _angle(d0, _dir(ways, best)) < THROUGH:
                nxt = best
        if nxt is None or (nxt[0] in seen and nxt[0] != i):
            why = "junction"
            break
        if nxt[0] != i:
            refs[-1].append((nxt[0], nxt[1]))
            seen.add(nxt[0])
        i, n, step = nxt
    return pts, refs, why, key(pts[-1])


def _resample(pts, step=STEP):
    P = np.asarray(pts, float)
    arc = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
    s = np.arange(0.0, arc[-1] + 1e-9, step)
    return np.stack([np.interp(s, arc, P[:, 0]), np.interp(s, arc, P[:, 1])], 1), s, arc


def _to_line(Q, P):
    """For each point of Q the distance to polyline P, the nearest point on it, and whether that
    is an end of P (the point lies past the line, not beside it)."""
    a, b = P[:-1], P[1:]
    ab = b - a
    den = np.maximum((ab * ab).sum(1), 1e-12)
    t = np.clip(((Q[:, None, :] - a[None]) * ab[None]).sum(2) / den[None], 0, 1)
    C = a[None] + t[:, :, None] * ab[None]
    d = np.linalg.norm(Q[:, None, :] - C, axis=2)
    j = d.argmin(1)
    r = np.arange(len(Q))
    past = ((j == 0) & (t[r, j] <= 0)) | ((j == len(a) - 1) & (t[r, j] >= 1))
    return d[r, j], C[r, j], past


def _movable(ways, refs, upto):
    """Whether every way of the leg's first `upto` vertices is a street on the ground."""
    for own in refs[:upto + 1]:
        for i, _ in own:
            w = ways[i]
            if (w["kind"] not in MOVES or w.get("bridge") or w.get("tunnel") or w.get("rbt") or w.get("role")
                    or w.get("layer")):
                return False
    return True


def _profile(ways, occ, leg_b, leg_a, ground, share):
    """How far leg b must move sideways, away from leg a, at each of its samples: (samples, their
    arc lengths, unit directions to move in, moves, the leg's points, refs and arcs), or None
    where the two are no shallow fork."""
    pb, rb, why_b, end_b = _follow(ways, occ, leg_b, LOOK)
    pa, ra, why_a, end_a = _follow(ways, occ, leg_a, LOOK + 40.0, through=True)
    if len(pb) < 2 or len(pa) < 2:
        return None
    if end_b == key(pb[0]) or {key(p) for p in pb[1:-1]} & {key(p) for p in pa[1:]}:
        return None          # the two ends of one loop (a cul-de-sac's turning loop): tightbend.py's business
    if leg_a[0] == leg_b[0]:
        # ... unless the loop is a long one: a street divided into two one-way lines on two levels, drawn
        # as one way that leaves the junction and comes back to it (1348,-3668 on the 1.5x map, its
        # lines 6 m apart in the real place)
        P = np.asarray(ways[leg_a[0]]["pts"], float)
        if float(np.hypot(*np.diff(P, axis=0).T).sum()) < LOOP_LONG:
            return None
    B, s, arc_b = _resample(pb)
    A, _, _ = _resample(pa)
    if len(B) < 4 or len(A) < 2:
        return None
    hw_b = HALF_WIDTH.get(ways[leg_b[0]]["kind"], 8.0)
    hw_a = HALF_WIDTH.get(ways[leg_a[0]]["kind"], 8.0)
    w0 = hw_a + hw_b
    dist, near, past = _to_line(B, A)
    beside = ~past
    beside[0] = True
    extra = np.zeros(len(B))
    if ground is not None:
        dy = np.abs(np.asarray(ground(B[:, 0], B[:, 1]), float) - np.asarray(ground(near[:, 0], near[:, 1]), float))
        extra = WALL_GAP * np.clip((dy - WALL_DY) / (WALL_DY_FULL - WALL_DY), 0, 1)
        extra = nd.gaussian_filter1d(nd.maximum_filter1d(extra, 15), 8.0, mode="nearest")
    # the stretch from the junction to where the two have parted for good
    gone = np.nonzero((s > REACH_FULL) & (~beside | (dist > w0 + GAP + extra + PARTED)))[0]
    end = int(gone[0]) if len(gone) else len(s)
    if end < 3:
        return None
    # a shallow fork: the edges part only after LONG_CUT (the game cuts both legs back that far),
    # or come back into each other after they have parted
    apart = np.nonzero(dist[:end] >= w0)[0]
    d1 = float(s[apart[0]]) if len(apart) else float(s[end - 1])
    after = (np.arange(end) > (apart[0] if len(apart) else end)) & (dist[:end] < w0 - SLACK)
    run = int(nd.maximum_filter1d(nd.minimum_filter1d(after.astype(int), int(RUN / STEP), mode="constant"), 1).max()) if len(after) else 0
    if d1 <= LONG_CUT and not run:
        return None
    L = float(s[-1])
    rejoin = why_b == "junction" and any(key(p) == end_b for p in pa)
    if L < SHORT_LEG and why_b != "reach" and not rejoin:
        return None
    if rejoin and L <= DOUBLE_FAR and float(dist.max()) < w0:
        return None          # two lines that lie in each other all the way: netbuild takes one out (DOUBLE_FAR)
    t = np.clip(s / REACH_FULL, 0, 1)
    ramp = 1 - (1 - t) ** 2
    if rejoin:
        t2 = np.clip((L - s) / REACH_FULL, 0, 1)
        ramp = np.minimum(ramp, 1 - (1 - t2) ** 2)
    want = (w0 + GAP + extra) * ramp
    move = np.maximum(0.0, want - dist) * share
    move[end:] = 0.0
    if not (move > 0.05).any():
        return None
    # a move held over the samples around it, then smoothed, and nothing at the junction itself
    move = nd.gaussian_filter1d(nd.maximum_filter1d(move, 5), 3.0, mode="nearest")
    move *= np.clip(s / 6.0, 0, 1)
    if rejoin:
        move *= np.clip((L - s) / 6.0, 0, 1)
    elif end < len(s) or why_b != "end":
        # eased to nothing before the leg's next junction, or where the look along it stops
        x = np.clip((float(s[end - 1]) - s) / END_EASE, 0, 1)
        move *= x * x * (3 - 2 * x)
    move = np.minimum(move, MOST)
    away = B - near
    away /= np.maximum(np.linalg.norm(away, axis=1), 1e-9)[:, None]
    # sideways only: along the leg's own normal, on the side away from the other leg
    tang = np.gradient(B, axis=0)
    tang /= np.maximum(np.linalg.norm(tang, axis=1), 1e-9)[:, None]
    normal = np.stack([-tang[:, 1], tang[:, 0]], 1)
    side = np.sign((away * normal).sum(1))
    pick = (np.arange(len(s)) < end) & (s >= 4.0)
    if not pick.any():
        return None
    sgn = np.sign(np.sum(side[pick] * np.maximum(move[pick], 1e-3)))
    if sgn == 0:
        return None
    return B, s, normal * sgn, move, pb, rb, arc_b


def _turns(N):
    """The turn at each sample of a line, in radians (0 at its ends)."""
    d = np.diff(N, axis=0)
    h = np.arctan2(d[:, 1], d[:, 0])
    t = np.zeros(len(N))
    t[1:-1] = np.abs((np.diff(h) + np.pi) % (2 * np.pi) - np.pi)
    return t


def _fair(B, N, free=0):
    """The moved samples N of a leg B with their tight places smoothed out. A leg moved sideways
    towards the inside of one of its own bends (the bend where it turns away from the leg it
    forked from) has that bend's samples squeezed into a hook; those samples, and as many each
    side as it takes, are drawn out between their neighbours until the line turns no tighter than
    FAIR_RADIUS, or than the leg did there before it moved. Its first `free` samples, by the
    junction, are held to FAIR_RADIUS whatever they were: the hook a fillet gave the leg there, to
    leave the junction square, would be left as a piece of a few metres bent hard, and the moved
    leg leaves at a wide enough angle without it."""
    N = N.copy()
    if len(N) < 5:
        return N
    was = nd.maximum_filter1d(_turns(B), 9)
    limit = np.maximum(STEP / FAIR_RADIUS, 1.15 * was)
    limit[:free] = STEP / FAIR_RADIUS
    mask = np.zeros(len(N), bool)
    for _ in range(400):
        seg = np.linalg.norm(np.diff(N, axis=0), axis=1)
        t = _turns(N) * STEP / np.maximum(np.minimum(np.r_[seg, seg[-1]], np.r_[seg[0], seg]), 0.25)
        bad = t > limit
        bad[0] = bad[-1] = False
        if not (bad & ~mask).any() and mask.any() and not bad.any():
            break
        if not bad.any():
            break
        mask |= nd.maximum_filter1d(bad.astype(np.uint8), 2 * FAIR_SPREAD + 1).astype(bool)
        mask[0] = mask[-1] = False
        for _ in range(6):
            mid = 0.5 * (N[:-2] + N[2:])
            N[1:-1][mask[1:-1]] = 0.5 * N[1:-1][mask[1:-1]] + 0.5 * mid[mask[1:-1]]
    return N


def _apply(ways, occ, got, d_end):
    """Write a leg's move back into its ways: its vertices moved, with new points every 2 * STEP
    between them as far as d_end along it. occ is brought up to date."""
    B, s, N, move, pb, rb, arc_b = got
    P_b = np.asarray(pb, float)

    def new_at(d):
        if d > s[-1]:          # past the last sample (a dead end's last metre or two): moved as it is
            return np.array([np.interp(d, arc_b, P_b[:, 0]), np.interp(d, arc_b, P_b[:, 1])]) + (N[-1] - B[-1])
        return np.array([np.interp(d, s, N[:, 0]), np.interp(d, s, N[:, 1])])
    moved_pt = {}
    for v in range(1, len(pb)):
        if arc_b[v] <= d_end + 1e-6:
            q = new_at(float(arc_b[v]))
            moved_pt[v] = (float(q[0]), float(q[1]))
    by_way = {}
    for v, own_v in enumerate(rb):
        for i, n in own_v:
            by_way.setdefault(i, []).append((n, v))
    for i, items in by_way.items():
        items.sort()
        pts = list(ways[i]["pts"])
        for k in {key(p) for p in pts}:
            occ[k] = [o for o in occ[k] if o[0] != i]
        new_pts = pts[:items[0][0]]
        for (n0, v0), (n1, v1) in zip(items[:-1], items[1:]):
            lo_v, hi_v = (v0, v1) if v0 < v1 else (v1, v0)
            new_pts.append(moved_pt.get(v0, pts[n0]))
            if arc_b[lo_v] < d_end:
                d0, d1 = float(arc_b[lo_v]), min(float(arc_b[hi_v]), d_end)
                m = int((d1 - d0) // (2 * STEP))
                mids = [d0 + (j + 1) * (d1 - d0) / (m + 1) for j in range(m)] if m else []
                if d1 < float(arc_b[hi_v]) - 1e-6:
                    mids.append(d1)
                qs = [tuple(float(c) for c in new_at(d)) for d in mids]
                new_pts.extend(qs if v0 < v1 else qs[::-1])
        n_last, v_last = items[-1]
        new_pts.append(moved_pt.get(v_last, pts[n_last]))
        new_pts.extend(pts[n_last + 1:])
        ways[i]["pts"] = new_pts
        for n, p in enumerate(new_pts):
            occ.setdefault(key(p), []).append((i, n))


def splay(ways, ground=None, log=print):
    """ways with the shallow forks of their streets opened out (see the top of the file).
    ground(x, z) gives the land's height (arrays), or None not to look. Changes the ways in
    place and returns them."""
    state = {"occ": _topology(ways)}
    junctions = [k for k in state["occ"] if len(_legs_at(ways, state["occ"], k)) >= 3]
    # every way's points about 2 * STEP apart, to see what a moved leg would come close to
    own, allp = [], []
    for i, w in enumerate(ways):
        Q, _, _ = _resample(w["pts"], 2 * STEP)
        own.append(np.full(len(Q), i)); allp.append(Q)
    own, allp = np.concatenate(own), np.concatenate(allp)
    tree = cKDTree(allp)
    done, left = [], {}

    def one(k0, tried, halved):
        """Open one fork at junction k0, if there is one not yet tried. Returns (most moved, how far along)."""
        occ = state["occ"]
        legs = _legs_at(ways, occ, k0)
        if len(legs) > MOST_LEGS:
            return None
        dirs = {l: _dir(ways, l) for l in legs}
        # the legs that carry on through the junction: each other's nearest to straight on
        best = {l: min((m for m in legs if m != l), key=lambda m: _angle(dirs[l], -dirs[m])) for l in legs}
        thru = {l: best[best[l]] == l and _angle(dirs[l], -dirs[best[l]]) < THROUGH for l in legs}
        for x in range(len(legs)):
            for y in range(x + 1, len(legs)):
                la, lb = legs[x], legs[y]
                pair = ((la[0], la[2]), (lb[0], lb[2]))
                if pair in tried or _angle(dirs[la], dirs[lb]) > FORK:
                    continue
                can = {}
                for l in (la, lb):
                    r_ = _follow(ways, occ, l, 12.0)[1]
                    can[l] = _movable(ways, r_, len(r_) - 1)
                # which leg moves: the one that doesn't carry on through the junction; each by half
                # where neither does; a leg that can't move (a ramp, a bridge) stays
                plans = []
                if pair in halved:
                    plans = [(la, lb, 1.0)]
                elif can[lb] and not thru[lb] and (thru[la] or not can[la]):
                    plans = [(lb, la, 1.0)]
                elif can[la] and not thru[la] and (thru[lb] or not can[lb]):
                    plans = [(la, lb, 1.0)]
                elif can[la] and can[lb] and not thru[la] and not thru[lb]:
                    plans = [(lb, la, 0.5)]
                for mover, other, share in plans:
                    got = _profile(ways, occ, mover, other, ground, share)
                    if got is None:
                        continue
                    B, s, normal, move, pb, rb, arc_b = got
                    if not (move > 0.05).any():
                        continue
                    hi = int(np.nonzero(move > 0.05)[0][-1])
                    d_end = float(s[min(hi + 2, len(s) - 1)])
                    # the leg's vertices within the moved stretch must all be a street on the ground
                    upto = min(int(np.searchsorted(arc_b, d_end)), len(pb) - 1)
                    if not _movable(ways, rb, upto):
                        left[k0] = "not a street on the ground all the way"
                        continue
                    mine = {i for o_ in rb for i, _ in o_} | {i for i, _ in occ[k0]}
                    # the other legs at the junction: the moved leg may come no closer to any of
                    # them than they need to part as these two will, or than it was
                    rest = []
                    for lc in legs:
                        if lc in (mover, other):
                            continue
                        pc = _follow(ways, occ, lc, LOOK, through=True)[0]
                        if len(pc) >= 2:
                            C = _resample(pc)[0]
                            if len(C) >= 2:
                                rest.append((C, HALF_WIDTH.get(ways[lc[0]]["kind"], 8.0)))
                    hw_m = HALF_WIDTH.get(ways[mover[0]]["kind"], 8.0)
                    ramp_ = 1 - (1 - np.clip(s / REACH_FULL, 0, 1)) ** 2
                    scale_ok = None
                    leg_ways = {i for o_ in rb for i, _ in o_}
                    tree_b = cKDTree(B)
                    for scale in (1.0, 0.75, 0.5):
                        N = _fair(B, B + (scale * move)[:, None] * normal,
                                  int(REACH_FULL / STEP) if float(move[:int(REACH_FULL / STEP)].max()) > 2.0 else 0)
                        ok = True
                        # the leg's own later stretch (a hairpin's other side): no closer than it was
                        far = np.abs(s[:, None] - s[None, :]) > SELF_FAR
                        if far.any():
                            was_ = np.where(far, np.linalg.norm(B[:, None] - B[None, :], axis=2), 1e9).min(1)
                            now_ = np.where(far, np.linalg.norm(N[:, None] - N[None, :], axis=2), 1e9).min(1)
                            if ((now_ < 2 * hw_m + GAP) & (now_ < was_ - OTHER_LOSS)).any():
                                continue
                        for C, hw_c in rest:
                            was = _to_line(B, C)[0]
                            now = _to_line(N, C)[0]
                            need = np.minimum(was, (hw_m + hw_c + GAP) * ramp_)
                            if (now[s >= 6.0] < need[s >= 6.0] - 0.5).any():
                                ok = False
                                break
                        if not ok:
                            continue
                        for q in np.nonzero((move > 0.05) & (s > REACH_FULL))[0]:
                            # (a way of the leg's own counts where it is somewhere else: the far side
                            # of a hairpin that the leg runs on into)
                            hits = [h for h in tree.query_ball_point(B[q], OTHER_NEAR + MOST)
                                    if own[h] not in mine or (own[h] in leg_ways and tree_b.query(allp[h])[0] > 6.0)]
                            if not hits:
                                continue
                            was = float(np.min(np.linalg.norm(allp[hits] - B[q], axis=1)))
                            now = float(np.min(np.linalg.norm(allp[hits] - N[q], axis=1)))
                            if now < OTHER_NEAR and now < was - OTHER_LOSS:
                                ok = False
                                break
                        if ok:
                            scale_ok = scale
                            break
                    if scale_ok is None:
                        left[k0] = "a third line in the way"
                        continue
                    move = move * scale_ok
                    shift = np.nonzero(np.linalg.norm(N - B, axis=1) > 0.05)[0]
                    d_end = max(d_end, float(s[min(int(shift[-1]) + 2, len(s) - 1)])) if len(shift) else d_end
                    if (d_end >= float(s[-1]) - 1e-6 and len(occ[key(pb[-1])]) == 1
                            and float(np.linalg.norm(N[-1] - B[-1])) > 0.05):
                        d_end = float(arc_b[-1])          # a dead end moves with its leg
                    upto = min(int(np.searchsorted(arc_b, d_end)), len(pb) - 1)
                    if not _movable(ways, rb, upto):
                        left[k0] = "not a street on the ground all the way"
                        continue
                    _apply(ways, occ, (B, s, N, move, pb, rb, arc_b), d_end)
                    if share < 1.0:
                        halved.add(pair)
                    else:
                        tried.add(pair)
                    return float(np.max(move)), d_end
                tried.add(pair)
        return None

    for k0 in sorted(junctions):
        tried, halved = set(), set()
        for _ in range(8):
            got = one(k0, tried, halved)
            if got is None:
                break
            done.append((k0, got[0], got[1]))
            left.pop(k0, None)
    if done:
        log(f"  {len(done)} leg(s) of shallow street forks moved sideways off the leg beside them: "
            + "; ".join(f"({k[0]:.0f},{k[1]:.0f}) {m:.0f} m over {d:.0f} m" for k, m, d in done[:80])
            + (" ..." if len(done) > 80 else ""))
    if left:
        log(f"  {len(left)} shallow fork(s) left: "
            + "; ".join(f"({k[0]:.0f},{k[1]:.0f}) {why}" for k, why in list(left.items())[:40]))
    return ways
