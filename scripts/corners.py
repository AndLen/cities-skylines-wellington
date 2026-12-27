"""The game's corner rule: how far back it cuts each piece at a junction or bend.

At a Junction or Bend node the game starts each piece's own mesh at a "corner" on each of its
two edges: where that edge meets the nearest neighbour's edge, plus 2 m, and never less than the
piece's m_minCornerOffset; 10 m (or the minimum offset) where the edges don't meet at all. The
space between the corners is drawn as the junction, level at the node's height. Where the cuts
at a piece's two ends add up to more than its length, its lanes run backwards and the game shows
a black triangle; where a merge is shallow, the cut runs back 70 to 300 m and the whole stretch
is one stretched junction mesh.

This is a port of NetNode.CalculateNode (the node type) and the Junction/Bend branch of
NetSegment.CalculateCorner, from review/game_rules/junctions.md (section 1, section 2 and the
appendix), which matched the game's own lane ends to within 1 m for 94% of motorway junction
ends. Bezier2.Intersect is approximated by the first crossing of two polylines, and Travel by
arc length.

The piece settings come from the game (the mod's netinfo command, shots/netinfo.json on the
Windows machine, 5 December 2026), copied here so the build doesn't need that file:
(half width, m_minCornerOffset, m_enableBendingNodes, m_enableMiddleNodes, m_maxTurnAngle,
forward lanes, backward lanes).
"""
import math

import numpy as np

PIECES = {
    "Asymmetric Highway": (10.4, 12, True, True, 180, 1, 2),
    "Asymmetric Highway Slope": (10.4, 0, False, False, 180, 1, 2),
    "Asymmetric Highway Tunnel": (10.4, 0, True, True, 180, 1, 2),
    "Asymmetric Highway Elevated": (11, 12, True, True, 180, 1, 2),
    "Asymmetric Highway Bridge": (11, 12, False, True, 180, 1, 2),
    "Basic Road": (8, 0, True, True, 180, 1, 1),
    "Basic Road Elevated": (6, 0, True, True, 180, 1, 1),
    "Basic Road Bridge": (6, 0, True, True, 180, 1, 1),
    "Basic Road Slope": (8, 0, False, False, 180, 1, 1),
    "Basic Road Tunnel": (8, 0, True, True, 180, 1, 1),
    "Four Lane Highway": (13, 0, True, True, 180, 0, 4),
    "Four Lane Highway Elevated": (13, 0, True, True, 180, 0, 4),
    "Four Lane Highway Bridge": (13, 0, False, True, 180, 0, 4),
    "Four Lane Highway Slope": (13, 0, False, False, 180, 0, 4),
    "Four Lane Highway Tunnel": (13, 0, True, True, 180, 0, 4),
    "Highway": (11, 0, True, True, 180, 0, 3),
    "Highway Elevated": (11, 0, True, True, 180, 0, 3),
    "Highway Bridge": (11, 0, False, True, 180, 0, 3),
    "Highway Slope": (11, 0, False, False, 180, 0, 3),
    "Highway Tunnel": (11, 0, True, True, 180, 0, 3),
    "HighwayRamp": (6, 0, True, True, 180, 0, 1),
    "HighwayRamp Slope": (6, 0, False, False, 180, 0, 1),
    "HighwayRamp Tunnel": (6, 0, True, True, 180, 0, 1),
    "HighwayRampElevated": (6, 0, True, True, 180, 0, 1),
    "Large Road": (16, 0, True, True, 180, 3, 3),
    "Large Road Elevated": (14, 0, True, True, 180, 3, 3),
    "Large Road Bridge": (14, 0, False, True, 180, 3, 3),
    "Large Road Slope": (16, 0, False, False, 180, 3, 3),
    "Large Road Tunnel": (16, 0, True, True, 180, 3, 3),
    "Large Road with Tree Median": (16, 14, True, True, 180, 3, 3),
    # the tree median's other versions aren't in the dump; these are the bus-lane version's
    "Large Road with Tree Median Elevated": (16, 14, False, True, 180, 3, 3),
    "Large Road with Tree Median Bridge": (16, 14, False, True, 180, 3, 3),
    "Large Road with Tree Median Slope": (18, 14, False, False, 180, 3, 3),
    "Large Road with Tree Median Tunnel": (18, 14, True, True, 180, 3, 3),
    "Medium Road": (16, 0, True, True, 180, 2, 2),
    "Large Oneway": (16, 0, True, True, 180, 0, 6),
    "Oneway Road": (8, 0, True, True, 180, 0, 2),
    "Oneway Road Elevated": (6, 0, True, True, 180, 0, 2),
    "Oneway Road Bridge": (6, 0, True, True, 180, 0, 2),
    "Oneway Road Slope": (8, 0, False, False, 180, 0, 2),
    "Oneway Road Tunnel": (8, 0, True, True, 180, 0, 2),
    "Small 3 Lane 1 Way Road": (8, 12, True, True, 180, 0, 3),
    "Small 3 Lane 1 Way Road Elevated": (8, 12, True, True, 180, 0, 3),
    "Small 3 Lane 1 Way Road Slope": (10, 12, False, False, 180, 0, 3),
    "Small 3 Lane 1 Way Road Tunnel": (10, 0, True, True, 180, 0, 3),
    "Small 4 Lane 1 Way Road": (8, 12, True, True, 180, 0, 4),
    "Small 4 Lane 1 Way Road Elevated": (8, 12, True, True, 180, 0, 4),
    "Small 4 Lane 1 Way Road Slope": (10, 12, False, False, 180, 0, 4),
    "Small 4 Lane 1 Way Road Tunnel": (10, 0, True, True, 180, 0, 4),
    "Small 4 Lane Road": (8, 12, True, True, 180, 2, 2),
    "Small 4 Lane Road Elevated": (8, 12, True, True, 180, 2, 2),
    "Small 4 Lane Road Slope": (10, 12, False, False, 180, 2, 2),
    "Small 4 Lane Road Tunnel": (10, 0, True, True, 180, 2, 2),
    "Train Track": (5, 12, True, True, 45, 1, 1),
    "Train Track Elevated": (5, 12, True, True, 45, 1, 1),
    "Train Track Bridge": (5, 12, False, True, 45, 1, 1),
    "Train Track Slope": (5, 12, False, False, 45, 1, 1),
    "Train Track Tunnel": (5, 12, True, True, 45, 1, 1),
    "Two Lane Highway": (8, 0, True, True, 180, 0, 2),
    "Two Lane Highway Elevated": (8, 0, True, True, 180, 0, 2),
    "Two Lane Highway Bridge": (8, 0, False, True, 180, 0, 2),
    "Two Lane Highway Slope": (8, 0, False, False, 180, 0, 2),
    "Two Lane Highway Tunnel": (8, 0, True, True, 180, 0, 2),
}
DEFAULT = (8, 0, True, True, 180, 1, 1)
LONG_CUT = 70.0   # a cut this long is a shallow merge drawn as one long stretched junction


def piece(prefab):
    """(half width, minimum corner offset, bending nodes, middle nodes, max turn, fwd, back)."""
    p = PIECES.get(prefab or "")
    if p is None:
        p = DEFAULT
        if "Slope" in (prefab or ""):
            p = p[:2] + (False, False) + p[4:]
    return p


def min_offset(prefab):
    return float(piece(prefab)[1])


def half_width(prefab):
    return float(piece(prefab)[0])


def one_way(prefab):
    p = piece(prefab)
    return p[5] == 0 or p[6] == 0


def _unit(v):
    n = math.hypot(v[0], v[1])
    return np.array([v[0] / n, v[1] / n]) if n > 1e-9 else np.zeros(2)


def node_type(ends):
    """The game's type for a node: End, Middle, Bend, Junction, or Asym (a Bend between pieces
    whose lane counts don't line up, cut at least 8 m). ends: one (prefab, direction leaving the
    node, traffic enters here) per piece; 'traffic enters here' is whether the piece's forward
    lanes run into the node (its end node with Invert set, its start node without)."""
    n = len(ends)
    if n == 0:
        return "End"
    turn_cos = min(math.cos(math.radians(piece(p)[4])) for p, _, _ in ends)
    for i in range(n):
        for j in range(i + 1, n):
            if float(np.dot(_unit(ends[i][1]), _unit(ends[j][1]))) >= 0.01 - turn_cos:
                return "Junction"
    if n == 1:
        return "End"
    if n >= 3:
        return "Junction"
    (pa, da, ia), (pb, db, ib) = ends
    if pa != pb:
        return "Junction"
    _, _, bend_ok, mid_ok, _, fwd, back = piece(pa)
    asym = False
    if fwd != back and ia == ib:
        # the lanes into the node on one piece don't meet lanes out of it on the other
        if fwd == 0 or back == 0:
            return "Junction"
        asym = True
    if asym:
        kind = "Asym"
    elif float(np.dot(_unit(da), _unit(db))) < -0.999:
        kind = "Middle"
    else:
        kind = "Bend"
    if kind == "Middle" and not mid_ok:
        kind = "Bend"
    if kind in ("Bend", "Asym") and not bend_ok:
        kind = "Junction"
    return kind


# ---- the corner rule, ported from the appendix of review/game_rules/junctions.md ----

def _crossup(v):
    c = np.array([-v[1], v[0]]); n = np.linalg.norm(c)
    return c / n if n > 0 else c


def _middle(sp, sd, ep, ed):
    """NetSegment.CalculateMiddlePoints, not smooth."""
    dist = float(np.linalg.norm(ep - sp)); u_ = ep - sp
    nu = np.linalg.norm(u_); u_ = u_ / nu if nu > 0 else u_
    if sd @ ed < -0.999 and sd @ u_ > 0.999:
        return sp + sd * dist * 0.15, ep + ed * dist * 0.15
    if sd @ ed >= -0.999:
        M = np.array([sd, -ed]).T
        if abs(np.linalg.det(M)) > 1e-12:
            u, v = np.linalg.solve(M, ep - sp)
            u = min(max(u, dist * 0.1), dist); v = min(max(v, dist * 0.1), dist); D = u + v
            return sp + sd * min(u, D * 0.3), ep + ed * min(v, D * 0.3)
    return sp + sd * dist * 0.3, ep + ed * dist * 0.3


NPTS = 81
_T = np.linspace(0, 1, NPTS)


class _Bez:
    def __init__(self, a, b, c, d):
        self.P = np.array([a, b, c, d])
        t = _T[:, None]
        self.pts = (1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * d
        self.cum = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(self.pts, axis=0), axis=1))])

    def length_to(self, t):
        return float(np.interp(t, _T, self.cum))

    def travel(self, t0, dist):
        L0 = self.length_to(t0)
        if L0 + dist >= self.cum[-1]:
            return 1.0
        return float(np.interp(L0 + dist, self.cum, _T))


def _first_cross(P, Q):
    """Curve parameter along polyline P (sampled at _T) of its first crossing with polyline Q,
    or None."""
    p1, p2 = P[:-1, None, :], P[1:, None, :]
    q1, q2 = Q[None, :-1, :], Q[None, 1:, :]
    r = p2 - p1; s = q2 - q1; w = q1 - p1
    den = r[..., 0] * s[..., 1] - r[..., 1] * s[..., 0]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (w[..., 0] * s[..., 1] - w[..., 1] * s[..., 0]) / den
        u = (w[..., 0] * r[..., 1] - w[..., 1] * r[..., 0]) / den
    hit = (np.abs(den) >= 1e-12) & (t >= 0) & (t <= 1) & (u >= 0) & (u <= 1)
    if not hit.any():
        return None
    i, j = np.nonzero(hit)
    k = int(np.argmin(i + t[i, j]))
    tp = float(i[k] + t[i[k], j[k]])
    n = len(P) - 1
    return tp / n


def _edge(sp, ep, sd, ed, k):
    a = sp + _crossup(sd) * k; d = ep - _crossup(ed) * k
    return _Bez(a, *_middle(a, sd, d, ed), d)


def cut(seg, left, others, asym=False, mco=0.0):
    """Cut along one edge of a piece at a Junction or Bend node, in metres.
    seg = (node pos, far node pos, direction at the node, direction at the far node, half width),
    plan 2-vectors with the directions pointing into the piece. others = one (half width,
    direction at this node, direction at its far node, far node position) per other piece.
    Returns (cut, edge length, whether the neighbour's edge reached the far end, so the piece
    is swallowed whole and the cut is only as long as the piece)."""
    sp, ep, sd, ed, hw = seg
    cd = sd
    k = hw if left else -hw
    bz = _edge(sp, ep, cd, ed, k)
    bz2 = _edge(sp, ep, cd, ed, -k)
    if not others:
        return 0.0, float(bz.cum[-1]), False
    a = max([hw * 0.5] + [o[0] * 0.5 for o in others])
    n7 = n8 = -1.0
    sharp = False
    for hw2, v9, v10, v12 in others:
        if (v9[1] * cd[0] - v9[0] * cd[1] > 0) == left:
            m = max(a, hw2) * (1 if left else -1)
            pa, pd = sp - _crossup(v9) * m, v12 + _crossup(v10) * m
            B = _Bez(pa, *_middle(pa, v9, pd, v10), pd)
            t = _first_cross(bz.pts, B.pts)
            if t is None:
                t = _first_cross(bz.pts, np.array([pa, pa - v9 * 16]))
            if t is None and _first_cross(B.pts, np.array([bz.P[3] + (bz.P[3] - bz2.P[3]) * 0.01, bz2.P[3]])) is not None:
                t = 1.0
            if t is not None:
                n7 = max(n7, t)
            if cd @ v9 >= -0.75:
                sharp = True
        else:
            dd = cd @ v9
            if dd >= 0:
                v9 = v9 - cd * dd * 2
            m = max(a, hw2) * (1 if left else -1)
            pa, pd = sp + _crossup(v9) * m, v12 - _crossup(v10) * m
            B = _Bez(pa, *_middle(pa, v9, pd, v10), pd)
            t = _first_cross(bz2.pts, B.pts)
            if t is None:
                t = _first_cross(bz2.pts, np.array([pa, pa - v9 * 16]))
            if t is None and _first_cross(B.pts, np.array([bz.P[3], bz2.P[3] + (bz2.P[3] - bz.P[3]) * 0.01])) is not None:
                t = 1.0
            if t is not None:
                n8 = max(n8, t)
    if not sharp:
        n7 = max(n7, n8)
    if n7 < 0:
        n7 = bz.travel(0, 8) if hw >= 4 else 0.0
    m = max(mco, 8.0) if asym else mco
    n7 = min(max(n7, 0.0), 1.0)
    whole = n7 >= 0.999
    n7 = bz.travel(n7, max(m - bz.length_to(n7), 2))
    return bz.length_to(n7), float(bz.cum[-1]), whole


def straight_cut(h1, h2, theta_deg, mco=0.0):
    """The straight-piece estimate of a branch's inner cut at a merge of angle theta:
    (max(a, h2) + h1 cos theta) / sin theta + 2, at least mco; 10 m when the edges don't meet."""
    th = math.radians(theta_deg)
    if th < 1e-3:
        return math.inf
    a = max(h1, h2) / 2
    L = (max(a, h2) + h1 * math.cos(th)) / math.sin(th)
    return max(mco, L + 2)


_JUNCTIONS = {}     # analyse's answers for a junction, by its pieces' exact numbers
_CURVES = {}        # ... a piece's ends and directions, by its curve's numbers
_TYPES = {}         # ... a node's type, by its pieces and their directions


def _junction_cuts(kind, legs):
    """The cuts at one junction: legs are (half width, minimum corner offset, position, direction
    here, direction at the far end, far end position) for each piece leaving it. Gives (left cut,
    left edge length, right cut, right edge length, estimate where swallowed whole) per leg."""
    got = []
    for i, (hw, mco, sp, d_here, d_far, p_far) in enumerate(legs):
        others = [(o[0], o[3], o[4], o[5]) for j, o in enumerate(legs) if j != i]
        cl, Ll, wl = cut((sp, p_far, d_here, d_far, hw), True, others, kind == "Asym", mco)
        cr, Lr, wr = cut((sp, p_far, d_here, d_far, hw), False, others, kind == "Asym", mco)
        est = None
        if wl or wr:
            # the piece is too short to show how far the cut would really run: estimate it
            # from the angle to the nearest neighbour, as for straight pieces
            est = 0.0
            for hw2, v9, _, _ in others:
                th = math.degrees(math.acos(max(-1.0, min(1.0, float(d_here @ v9)))))
                if th < 60:
                    est = max(est, straight_cut(hw, hw2, th, mco))
        got.append((cl, Ll, cr, Lr, est))
    return got


def _cuts_batch(npts, jobs):
    """_junction_cuts for each (kind, legs), in a worker process, with the curves sampled at npts."""
    global NPTS, _T
    if NPTS != npts:
        NPTS, _T = npts, np.linspace(0, 1, npts)
    return [_junction_cuts(k, legs) for k, legs in jobs]


CORNER_WORKERS = 3     # worker processes for analyse's new junctions (CORNER_WORKERS=0 in the
CORNER_SHARE = 400     # environment for none), used when at least this many are new at once
_POOL = []


def _work_out(jobs):
    """_junction_cuts for each (kind, legs): here when there are few, or shared out among worker
    processes kept for the rest of the run. The numbers are the same either way."""
    import os
    n = int(os.environ.get("CORNER_WORKERS", CORNER_WORKERS))
    if n <= 0 or len(jobs) < CORNER_SHARE:
        return [_junction_cuts(k, legs) for k, legs in jobs]
    if not _POOL:
        from concurrent.futures import ProcessPoolExecutor
        _POOL.append(ProcessPoolExecutor(max_workers=n))
    size = max(50, len(jobs) // (n * 4))
    parts = [jobs[i:i + size] for i in range(0, len(jobs), size)]
    out = []
    for got in _POOL[0].map(_cuts_batch, [NPTS] * len(parts), parts):
        out += got
    return out


def analyse(nodes, segs, node_kind=None):
    """Cuts at both ends of every piece.

    nodes: {id: (x, z)}. segs: list of dicts with id, a, b, prefab, bez (4 points, x y z),
    halfWidth, invert. node_kind: {id: type} from the game, or None to work it out.
    Returns ({seg id: dict(cut_a=(left, right), cut_b=(left, right), edge=(len1, len2),
    len=plan length, and whole_a / whole_b where a neighbour swallows the piece whole: the
    straight-piece estimate of the cut it would need)}, {node id: type})."""
    from collections import defaultdict
    if len(_JUNCTIONS) > 400000:
        _JUNCTIONS.clear()     # between calls, so a call's own answers stay while it uses them
    ends = defaultdict(list)
    info = {}
    for s in segs:
        # a piece's ends and directions, kept by its curve's exact numbers (shortfix asks for the
        # same pieces over and over)
        bkey = tuple(float(v) for p in s["bez"] for v in p)
        got = _CURVES.get(bkey)
        if got is None:
            b = [np.array(p, float)[[0, 2]] for p in s["bez"]]
            da = next((q - b[0] for q in b[1:] if np.hypot(*(q - b[0])) > 1e-3), b[3] - b[0])
            db = next((q - b[3] for q in b[2::-1] if np.hypot(*(q - b[3])) > 1e-3), b[0] - b[3])
            got = (b, _unit(da), _unit(db))
            if len(_CURVES) > 400000:
                _CURVES.clear()
            _CURVES[bkey] = got
        b, da, db = got
        inv = s.get("invert", True)
        info[s["id"]] = (b[0], b[3], da, db)
        ends[s["a"]].append((s, True, da, db, b[3], not inv))
        ends[s["b"]].append((s, False, db, da, b[0], inv))
    kinds = {}
    for n, es in ends.items():
        if node_kind and n in node_kind:
            kinds[n] = node_kind[n]
        else:
            tkey = tuple((e[0]["prefab"], e[2].tobytes(), e[5]) for e in es)
            kind_ = _TYPES.get(tkey)
            if kind_ is None:
                kind_ = _TYPES[tkey] = node_type([(e[0]["prefab"], e[2], e[5]) for e in es])
            kinds[n] = kind_
    out = {}
    for s in segs:
        out[s["id"]] = {"cut_a": (0.0, 0.0), "cut_b": (0.0, 0.0), "len": 0.0, "edge": (0.0, 0.0)}
    todo, jkeys = {}, {}
    for n, es in ends.items():
        kind = kinds[n]
        if kind not in ("Junction", "Bend", "Asym") or len(es) < 2:
            continue
        hws = [float(e[0].get("halfWidth") or half_width(e[0]["prefab"])) for e in es]
        sps = [info[e[0]["id"]][0] if e[1] else info[e[0]["id"]][1] for e in es]
        mcos = [min_offset(e[0]["prefab"]) for e in es]
        # a junction's cuts depend only on its own pieces' ends, directions and widths: the
        # answer is kept by those exact numbers and reused while they are unchanged (shortfix.py
        # asks again after every change it makes, and most junctions are untouched by it)
        jkey = (kind, tuple((hws[i], mcos[i], sps[i].tobytes(), e[2].tobytes(), e[3].tobytes(), e[4].tobytes())
                            for i, e in enumerate(es)))
        if jkey not in _JUNCTIONS and jkey not in todo:
            todo[jkey] = (kind, [(hws[i], mcos[i], sps[i], e[2], e[3], e[4]) for i, e in enumerate(es)])
        jkeys[n] = jkey
    # the junctions not met before, worked out here or, when there are many, by worker processes
    if todo:
        _JUNCTIONS.update(zip(todo, _work_out(list(todo.values()))))
    for n, es in ends.items():
        jkey = jkeys.get(n)
        if jkey is None:
            continue
        got = _JUNCTIONS[jkey]
        for e, (cl, Ll, cr, Lr, est) in zip(es, got):
            s, at_a = e[0], e[1]
            r = out[s["id"]]
            r["cut_a" if at_a else "cut_b"] = (cl, cr)
            if est is not None:
                r["whole_a" if at_a else "whole_b"] = est
            # the left edge leaving a is the right edge leaving b
            if at_a:
                r["edge"] = (Ll, Lr)
            elif r["edge"] == (0.0, 0.0):
                r["edge"] = (Lr, Ll)
    for s in segs:
        A, B, _, _ = info[s["id"]]
        r = out[s["id"]]
        r["len"] = float(np.hypot(*(B - A)))
        if r["edge"] == (0.0, 0.0):
            r["edge"] = (r["len"], r["len"])
    return out, kinds


def junction_needs(ways, key, piece_of, reach=40.0, npts=41):
    """For the build, before any nodes are placed: at every point where three or more lines leave
    (a junction), how far back the game will cut each line leaving it, by the corner rule with
    each line taken as it runs over its first `reach` metres. ways: dicts with pts (plan x, z);
    piece_of(way) gives the way's ground piece name. Returns {(way index, point index, +1 or -1):
    cut in metres} for each line leaving a junction, +1 for the way's own direction from that
    point and -1 for back along it."""
    global NPTS, _T
    from collections import defaultdict
    occ = defaultdict(list)
    for wi, w in enumerate(ways):
        for i, p in enumerate(w["pts"]):
            occ[key(p)].append((wi, i))

    def leg(wi, i, step):
        pts = ways[wi]["pts"]
        p = np.array(pts[i], float)
        far, d, j, near = p, 0.0, i, None
        while 0 <= j + step < len(pts) and d < reach:
            q = np.array(pts[j + step], float)
            d += float(np.hypot(*(q - far))); far = q; j += step
            if near is None and d >= 6.0:
                near = q
        if d < 1e-3:
            return None
        near = far if near is None else near
        back = np.array(pts[j - step], float) if j != i else p
        return p, far, _unit(near - p), _unit(back - far)

    saved = (NPTS, _T)
    NPTS, _T = npts, np.linspace(0, 1, npts)
    out = {}
    try:
        for k, oc in occ.items():
            if len(oc) < 2:
                continue        # a point one way passes once has two legs at most: no junction
            legs = []
            for wi, i in oc:
                for step in (1, -1):
                    if 0 <= i + step < len(ways[wi]["pts"]):
                        g = leg(wi, i, step)
                        if g is not None:
                            legs.append(((wi, i, step), g, piece_of(ways[wi])))
            if len(legs) < 3:
                continue
            for e, (p, far, dn, df), pc in legs:
                hw, mco = half_width(pc), min_offset(pc)
                others = [(half_width(pc2), g2[2], g2[3], g2[1]) for e2, g2, pc2 in legs if e2 != e]
                c1 = cut((p, far, dn, df, hw), True, others, False, mco)[0]
                c2 = cut((p, far, dn, df, hw), False, others, False, mco)[0]
                out[e] = max(c1, c2)
    finally:
        NPTS, _T = saved
    return out


SPAN = 2.0   # a piece whose own mesh (and lanes) would be shorter than this is eaten by its junctions


def span(r):
    """How long a piece's own mesh is once both ends are cut: its length less the mean cut at each
    end. The game's lanes run between the corners, so this is about the length of its lanes;
    negative where they run backwards."""
    return r["len"] - sum(r["cut_a"]) / 2 - sum(r["cut_b"]) / 2


def short_pieces(res, least=SPAN):
    """Pieces the cuts at their two ends leave shorter than least, as
    (seg id, span left in metres, longer cut at a, longer cut at b)."""
    out = []
    for sid, r in res.items():
        if max(r["cut_a"]) == 0 and max(r["cut_b"]) == 0:
            continue
        sp = span(r)
        if sp < least:
            out.append((sid, sp, max(r["cut_a"]), max(r["cut_b"])))
    return out
