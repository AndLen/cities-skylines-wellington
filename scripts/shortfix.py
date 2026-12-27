"""Pieces the game's junctions eat, dealt with in the build's node graph.

The game cuts every piece back from a junction to where its edge meets its neighbour's
(corners.py). Where the next node along a line sits inside that cut, the piece between them is
shorter than its junction: the game draws a black triangle and its lanes can run backwards,
which breaks the lane connections through the junction. The build's clear_of_junctions() places
nodes past the cut it expects from OpenStreetMap's lines, but separate.py, the knots and the
merges move junctions afterwards, so check_net still found 289 such pieces, 183 of them with a
plain node (two pieces, one line carrying on) at the far end.

dissolve() takes such plain nodes out: the short piece and the next one along the same line
become one piece from the junction to the node beyond. Only where both pieces are the same way,
the same kind, on the same level (bridge, tunnel, layer), both on a roundabout's ring or both
off it, not a portal, and the piece that results is not too long and doesn't turn too far
(a ring's pieces may turn further: the game draws them as arcs). Where it can't, _slide()
moves the node along the next piece until the short one clears its cuts, if the next one still
clears its own. It runs in netbuild.build() after the knots and merges, before the curves and
heights are worked out; NET_SHORTFIX=0 turns it off (with NET_DEBUG set, so the build cache
isn't used).

Every change of piece is a junction to the game too, cut back about 10 m, even with only two
pieces at it. So where the node beyond a short piece only changes the kind of road (a motorway
gaining a lane), _rekind() gives the short piece the kind beyond, and once the heights have
chosen each piece's version, unify_versions() does the same for a short piece between a
junction and a change from ground to elevated: either way the change moves into the junction.
"""
import math
import os

import numpy as np

import corners

MAX_LEN = 100.0       # the longest piece a merge may make, in metres
MAX_TURN = 60.0       # nor may the merged piece turn more than this along its length (check_net's kink) ...
MAX_TURN_LAST = 72.0  # ... or this, on a street with local streets' bends (tightbend.py), where the piece would
                      # otherwise be left eaten: nothing else could save it, and the kerb test still holds
MAX_TURN_RAIL = 20.0  # ... or this for track ...
MERGE_OFF = 20.0      # ... nor leave an end further than this off the line to the other where its ends' directions
                      # meet too near one end to set its curve by
MAX_TURN_RING = 95.0  # ... or this on a roundabout's ring, which the game draws as an arc
SPAN = corners.SPAN   # a piece whose own mesh is shorter than this once both ends are cut is eaten
ROUNDS = 6
SLIDE_SLACK = 4.0     # a node moved clear of a junction's cut goes this far past it ...
SLIDE_MAX = 40.0      # ... and moves no further than this, ...
SLIDE_TURN = 45.0     # ... nor so far that the piece from the junction turns more than this ...
SLIDE_CLEAR = 10.0    # ... or lands this close to another node
WHY = __import__('collections').Counter()   # why nodes were left, printed with NET_DEBUG


def _xz(n):
    return np.array([n["x"], n["z"]], float)


def _bez(nodes, sg):
    """The segment's curve as a flat cubic (y = 0) from its two ends and its control point."""
    A, B = _xz(nodes[sg["a"]]), _xz(nodes[sg["b"]])
    C = np.asarray(sg["ctrl"], float)
    c1, c2 = A + 2 / 3 * (C - A), B + 2 / 3 * (C - B)
    return [[A[0], 0.0, A[1]], [c1[0], 0.0, c1[1]], [c2[0], 0.0, c2[1]], [B[0], 0.0, B[1]]]


def _game_bez(nodes, sg, ctrl=None):
    """The segment's curve as the game draws it (flat, y = 0): the Move It file gives the game
    only the directions from each end towards the control point, and the game makes its own
    middle points from them (NetSegment.CalculateMiddlePoints, corners._middle), which share
    the turn out differently from the quadratic _bez draws (checks_extra.game_curve)."""
    A, B = _xz(nodes[sg["a"]]), _xz(nodes[sg["b"]])
    C = np.asarray(sg["ctrl"] if ctrl is None else ctrl, float)
    sd, ed = C - A, C - B
    na, nb = float(np.hypot(*sd)), float(np.hypot(*ed))
    if min(na, nb) < 1e-9:
        return _bez(nodes, sg if ctrl is None else dict(sg, ctrl=ctrl))
    m1, m2 = corners._middle(A, sd / na, B, ed / nb)
    return [[A[0], 0.0, A[1]], [m1[0], 0.0, m1[1]], [m2[0], 0.0, m2[1]], [B[0], 0.0, B[1]]]


def _analyse(nodes, segments, kinds):
    use = []
    for j, sg in enumerate(segments):
        if sg is None:
            continue
        use.append({"id": j, "a": sg["a"], "b": sg["b"], "prefab": kinds[sg["kind"]]["ground"],
                    "bez": _bez(nodes, sg), "invert": True})
    res, _ = corners.analyse({}, use, None)
    return res


def _angle(u, v):
    u = np.asarray(u, float); v = np.asarray(v, float)
    nu, nv = np.linalg.norm(u), np.linalg.norm(v)
    if nu < 1e-9 or nv < 1e-9:
        return 0.0
    return math.degrees(math.acos(max(-1.0, min(1.0, float(u @ v) / (nu * nv)))))


_LEAST = None         # dissolve()'s least: the half width to judge a merged piece's kerbs by, by segment
_GROUND = None        # the build's ground(x, z), for _hang(); None not to look
HANG = 1.2            # a piece laid again, turned or moved may hang this far over the ground ...
HANG_MORE = 0.3       # ... or this much further than the pieces it replaces did


def _hang(pts, h0, h1):
    """How far a piece along pts, climbing evenly from h0 to h1, stands over the ground at most
    (the hillsides here fall away fast enough that a line moved 3 m sideways, or a node taken
    out of a dip, leaves a ground piece in the air: check_net's floating)."""
    pts = np.asarray(pts, float)
    d = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))])
    t = np.linspace(0.0, d[-1], max(3, int(d[-1] // 4) + 2))
    g = np.asarray(_GROUND(np.interp(t, d, pts[:, 0]), np.interp(t, d, pts[:, 1])), float)
    return float(np.max(h0 + (h1 - h0) * t / max(d[-1], 1e-6) - g))


def _mergeable(nodes, segments, kinds, j, n, last=False):
    """Whether node n, at one end of short segment j, can be taken out, and if so the merged
    segment's fields. last: as the last resort for a piece nothing else has saved, which may
    turn as far as MAX_TURN_LAST."""
    nd = nodes[n]
    if len(nd["segs"]) != 2 or nd.get("hold"):
        return WHY.update(['not plain']) or None
    k = nd["segs"][0] if nd["segs"][1] == j else nd["segs"][1]
    if k == j:
        return WHY.update(['loop']) or None
    s, t = segments[j], segments[k]
    if t is None:
        return WHY.update(['gone']) or None
    for f in ("kind", "bridge", "tunnel", "layer", "drawn_level"):
        if s.get(f) != t.get(f):
            return WHY.update([f]) or None
    if s.get("role") or t.get("role") or s.get("rbt") != t.get("rbt"):
        return WHY.update(['role']) or None
    ring = bool(s.get("rbt"))
    # one line carrying on, the same way round
    if s["b"] == n and t["a"] == n:
        first, second = s, t
    elif s["a"] == n and t["b"] == n:
        first, second = t, s
    else:
        return WHY.update(['way round']) or None
    a, b = first["a"], second["b"]
    if a == b:
        return WHY.update(['loop']) or None
    # no piece already between the two ends
    if set(nodes[a]["segs"]) & set(nodes[b]["segs"]):
        return WHY.update(['doubled']) or None
    A, B, N = _xz(nodes[a]), _xz(nodes[b]), _xz(nd)
    L = float(np.linalg.norm(N - A) + np.linalg.norm(B - N))
    if L > MAX_LEN:
        return WHY.update(['long']) or None
    rail = kinds[s["kind"]].get("grade", 1.0) < 0.05
    most = MAX_TURN_RING if ring else MAX_TURN_RAIL if rail else MAX_TURN_LAST if last else MAX_TURN
    # how far it turns, from the directions it leaves its ends in and from the line through the
    # old node (the directions can be stale where a junction has moved since), and neither end
    # may leave far off the line to the other end, or the curve would loop
    if (_angle(first["ta"], -np.asarray(second["tb"], float)) > most or _angle(N - A, B - N) > most
            or _angle(first["ta"], B - A) > most or _angle(second["tb"], A - B) > most):
        return WHY.update(['turn']) or None
    # the merged piece's control point: where the directions it leaves its ends in meet, as the
    # build sets it later, or failing that the middle of the chord (a quadratic through the old
    # node would bulge behind an end where the node was close to it)
    ctrl = (A + B) / 2
    ta, tb = np.asarray(first["ta"], float), np.asarray(second["tb"], float)
    den = ta[0] * (-tb[1]) - ta[1] * (-tb[0])
    chord = float(np.linalg.norm(B - A))
    if abs(den) > 1e-3:
        r = B - A
        sa = (r[0] * (-tb[1]) - r[1] * (-tb[0])) / den
        sb = (ta[0] * r[1] - ta[1] * r[0]) / den
        if 0.05 * chord < sa < 1.2 * chord and 0.05 * chord < sb < 1.2 * chord:
            ctrl = A + sa * ta
    if _LEAST is not None and os.environ.get("NET_MERGE_SHAPE", "1") != "0":
        # The build sets the merged piece's curve later, from the directions at its ends once
        # each is made one with the direction of the piece that carries on there. Where those
        # meet too near one end for one curve to take both (a long straight piece and a few
        # metres of bend at its end), it lays the piece straight, with a corner at that end for
        # the game to cut the next piece back by (the hairpin at 1428,-126 on the 1.5x map: 24
        # degrees, and the 8 m piece after it eaten). Only on the versions with local streets
        def as_built(e, d):
            d = np.asarray(d, float)
            others = [x for x in nodes[e]["segs"] if x not in (j, k) and segments[x] is not None]
            if len(nodes[e]["segs"]) != 2 or len(others) != 1:
                return d
            o = segments[others[0]]
            do = np.asarray(o["ta"] if o["a"] == e else o["tb"], float)
            if float(np.dot(d, -do)) < 0.5:
                return d
            t_ = d - do
            return t_ / (np.linalg.norm(t_) or 1.0)
        ta_, tb_ = as_built(a, ta), as_built(b, tb)
        if _ctrl_set(A, ta_, B, tb_) is None and (_angle(ta_, B - A) > MERGE_OFF or _angle(tb_, A - B) > MERGE_OFF):
            return WHY.update(["shape"]) or None
    if _LEAST is not None:
        # a street whose bends were laid with a node before and after each (netbuild's
        # bends_fair): the merged piece mustn't be one the game draws with a pinched kerb, its
        # corner near one end. Judged as check_net judges a kink: the kerb, half a width from
        # the centre line, mustn't run backwards outside what a junction covers, and the short
        # piece lies inside its junction's cut, so the junction covers its length.
        hw = max(_LEAST(first) or 0.0, _LEAST(second) or 0.0)
        if hw:
            import checks_extra
            je = s["a"] if s["b"] == n else s["b"]
            cover = lambda e: (0.0 if len(nodes[e]["segs"]) < 3 else
                               max(hw + checks_extra.KERB_JUNCTION,
                                   float(np.linalg.norm(N - _xz(nodes[e]))) if e == je else 0.0))
            C = np.asarray(ctrl, float)
            c1, c2 = A + 2 / 3 * (C - A), B + 2 / 3 * (C - B)
            bez = [[A[0], 0.0, A[1]], [c1[0], 0.0, c1[1]], [c2[0], 0.0, c2[1]], [B[0], 0.0, B[1]]]
            if checks_extra.kerb_back({"bez": bez}, hw, (cover(a), cover(b))) > checks_extra.KINK_BACK:
                return WHY.update(['pinch']) or None
    merged = dict(first)
    merged.update({"a": a, "b": b, "ta": first["ta"], "tb": second["tb"], "ctrl": ctrl, "mid": N})
    if first.get("wi") == second.get("wi"):
        merged.update({"sa": min(first["sa"], second["sa"]), "sb": max(first["sb"], second["sb"])})
    else:
        # two OpenStreetMap ways: the merged piece keeps the longer one's way and stretch, which
        # is only used to look up its real surface
        longer = first if abs(first["sb"] - first["sa"]) >= abs(second["sb"] - second["sa"]) else second
        merged.update({"wi": longer["wi"], "sa": longer["sa"], "sb": longer["sb"]})
    return k, merged


def _quad(P0, C, P2, t):
    t = np.asarray(t, float)[:, None]
    return (1 - t) ** 2 * P0 + 2 * (1 - t) * t * C + t * t * P2


def _ctrl_between(A, ta, B, tb):
    """A control point for a piece leaving A in direction ta and B in direction tb, as the build
    sets it: where the two lines meet, or the middle of the chord."""
    ta, tb = np.asarray(ta, float), np.asarray(tb, float)
    den = ta[0] * (-tb[1]) - ta[1] * (-tb[0])
    chord = float(np.linalg.norm(B - A))
    if abs(den) > 1e-3:
        r = B - A
        sa = (r[0] * (-tb[1]) - r[1] * (-tb[0])) / den
        sb = (ta[0] * r[1] - ta[1] * r[0]) / den
        if 0.05 * chord < sa < 1.2 * chord and 0.05 * chord < sb < 1.2 * chord:
            return A + sa * ta
    return (A + B) / 2


def _slide(nodes, segments, res, j, n):
    """Where node n can't be taken out (the merged piece would be too long or turn too far, or
    the two pieces are of different kinds, as where a motorway drops a lane), move it along the
    next piece k, away from the junction at the far end of j, until j clears its cuts with
    SLIDE_SLACK to spare, if k still clears its own. Returns True if it moved."""
    nd = nodes[n]
    if len(nd["segs"]) != 2 or nd.get("hold"):
        return WHY.update(["slide: not plain"]) or False
    k = nd["segs"][0] if nd["segs"][1] == j else nd["segs"][1]
    s, t = segments[j], segments[k]
    if t is None or k == j or k not in res or j not in res:
        return False
    for f in ("bridge", "tunnel", "layer", "drawn_level", "rbt"):
        if s.get(f) != t.get(f):
            return WHY.update(["slide: " + f]) or False
    if s.get("role") or t.get("role"):
        return WHY.update(["slide: role"]) or False
    rs, rt = res[j], res[k]
    s_at_n = "cut_a" if s["a"] == n else "cut_b"
    t_at_n = "cut_a" if t["a"] == n else "cut_b"
    need_s = max(rs["cut_a" if s_at_n == "cut_b" else "cut_b"]) + max(rs[s_at_n]) + SPAN + SLIDE_SLACK
    need_t = max(rt["cut_a" if t_at_n == "cut_b" else "cut_b"]) + max(rt[t_at_n]) + SPAN + SLIDE_SLACK
    Ls, Lt = rs["len"], rt["len"]
    d = need_s - Ls
    if d <= 0 or Lt - d < need_t or d > SLIDE_MAX:
        return WHY.update(["slide: no room"]) or False
    P0, P2 = _xz(nodes[t["a"]]), _xz(nodes[t["b"]])
    C = np.asarray(t["ctrl"], float)
    T = np.linspace(0, 1, 201)
    pts = _quad(P0, C, P2, T)
    cum = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))])
    from_a = t["a"] == n
    at = d if from_a else cum[-1] - d
    if not 0 < at < cum[-1]:
        return WHY.update(["slide: no room"]) or False
    u = float(np.interp(at, cum, T))
    Q = _quad(P0, C, P2, [u])[0]
    # the direction along k at the new place, pointing away from n's old side
    dq = 2 * (1 - u) * (C - P0) + 2 * u * (P2 - C)
    dq = dq / (np.linalg.norm(dq) or 1.0)
    far = t["b"] if from_a else t["a"]
    other = s["b"] if s["a"] == n else s["a"]
    O = _xz(nodes[other])
    # j, run on to the new place, mustn't turn more than a merged piece may (MAX_TURN), and the
    # new place mustn't land on another node
    t_other = np.asarray(s["ta"] if s["a"] == other else s["tb"], float)
    into_j_at_new = -dq if from_a else dq
    if _angle(t_other, -into_j_at_new) > SLIDE_TURN or _angle(t_other, Q - O) > SLIDE_TURN:
        return WHY.update(["slide: turn"]) or False
    for m, nm in enumerate(nodes):
        if m != n and nm["segs"] and math.hypot(nm["x"] - Q[0], nm["z"] - Q[1]) < SLIDE_CLEAR:
            return WHY.update(["slide: crowded"]) or False
    frac = d / max(cum[-1], 1e-6)
    nf = nodes[far]
    for f in ("target", "g"):
        if f in nd and f in nf:
            nd[f] = (1 - frac) * nd[f] + frac * nf[f]
    if "real" in nd:
        nd["real"] = math.nan if math.isnan(nd["real"]) or math.isnan(nf.get("real", math.nan)) \
            else (1 - frac) * nd["real"] + frac * nf["real"]
    nd["x"], nd["z"] = float(Q[0]), float(Q[1])
    # k is the rest of its curve from the new place
    if from_a:
        t["ctrl"] = (1 - u) * C + u * P2
        t["ta"] = dq
    else:
        t["ctrl"] = (1 - u) * P0 + u * C
        t["tb"] = -dq
    # j now runs on to the new place, arriving along k's direction there
    if s["a"] == n:
        s["ta"] = -dq if from_a else dq
        s["ctrl"] = _ctrl_between(Q, s["ta"], _xz(nodes[other]), s["tb"])
    else:
        s["tb"] = -dq if from_a else dq
        s["ctrl"] = _ctrl_between(_xz(nodes[other]), s["ta"], Q, s["tb"])
    return True


RELAY_REACH = 140.0   # _relay(): how far along the line beyond the short piece it may look ...
RELAY_TURN = 45.0     # ... neither new piece turns more than this (SLIDE_TURN; RELAY_TURN_RAIL for track) ...
RELAY_TURN_RAIL = 20.0
RELAY_DEV = 2.5       # ... nor leaves the line as it was laid by more than this ...
RELAY_REST = 12.0     # ... and the piece after the new node is at least this long
RELAY_STEP = 3.0      # the new node's places are tried this far apart
LATE_DY = 0.5         # relay_late(): a node taken out stood no further than this off the straight grade
EARLY_DY = 1.0        # dissolve(): ... or, before the heights settle, its ground and its target height did
CORNER_CLIMB = 0.38   # a new piece climbs no more than this between the corners its junctions leave it (the
                      # game gives each corner its node's height: check_net's toosteep, corner to corner)
RELAY_SWING = (0.25, 0.5, 0.75, 1.0)   # how far the piece's direction at the junction is swung towards the straight
                      # line to the new node where the line as laid won't do (a street curving into
                      # a junction beside another leg, which the game cuts back the whole curve) ...
RELAY_SQUARE_DEV = 6.0     # ... the line may then leave the one laid by this much ...
RELAY_SQUARE_FROM = 24.0   # ... and its first piece may be as short as this
RELAY_KINK = 4.0      # a new piece's curve leaves each end within this many degrees of the line's direction there
SQUARE_KINDS = ("Basic Road", "Oneway Road", "Small 4 Lane Road", "Small 3 Lane 1 Way Road",
                "Small 4 Lane 1 Way Road", "Large Road", "Medium Road", "Large Oneway")   # city streets only


def _local(nodes, segments, kinds, at, trial=(), late=False):
    """corners.analyse on the pieces at nodes `at` alone, with `trial` (j, segment) put in place of
    the segments of those numbers (None: left out). late: by the pieces as chosen, not their
    kinds' ground pieces."""
    swap = dict(trial)
    ids = set()
    for n in at:
        ids.update(x for x in nodes[n]["segs"] if segments[x] is not None)
    ids |= {j for j, sg in swap.items() if sg is not None}
    use = []
    for j in sorted(ids):
        sg = swap.get(j, segments[j])
        if sg is None:
            continue
        use.append({"id": j, "a": sg["a"], "b": sg["b"],
                    "prefab": sg["prefab"] if late else kinds[sg["kind"]]["ground"],
                    "bez": _bez(nodes, sg), "invert": True})
    res, _ = corners.analyse({}, use, None)
    return res


def _corner_span(r):
    """What the cuts leave of a piece as check_net's toosteep measures it (checks_extra.SPAN_EDGE):
    the shorter of its two edges' lengths between their corners, each mixed 60:40 with the other."""
    mix = 0.6
    e1 = r["edge"][0] - r["cut_a"][0] - r["cut_b"][1]
    e2 = r["edge"][1] - r["cut_a"][1] - r["cut_b"][0]
    return min(mix * e1 + (1 - mix) * e2, mix * e2 + (1 - mix) * e1, r["len"])


def _true_dirs(sg, A, B):
    """The directions a segment's curve really leaves its a and b ends in (towards its control point)."""
    C = np.asarray(sg["ctrl"], float)
    u, v = C - A, C - B
    return u / max(float(np.linalg.norm(u)), 1e-9), v / max(float(np.linalg.norm(v)), 1e-9)


def _beside(pts, hw, cut, legs):
    """How far a piece running along pts (from a junction, half width hw, cut back `cut` there)
    reaches into the other pieces leaving the junction, legs as (points from the junction, half
    width, cut), outside the cuts, where the game clips neither: the most of hw + their half
    width less the distance between the two lines, in metres (0 or less: clear)."""
    def beyond(P_, c):
        d_ = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(P_, axis=0), axis=1))])
        return P_[d_ > c]
    A_ = beyond(np.asarray(pts, float), cut)
    worst = -math.inf
    for q, hw2, c2 in legs:
        B_ = beyond(np.asarray(q, float), c2)
        if len(A_) and len(B_):
            dist = np.linalg.norm(A_[:, None, :] - B_[None, :, :], axis=2).min()
            worst = max(worst, hw + hw2 - float(dist))
    return worst


def _relay(nodes, segments, kinds, res, j, n, late=False, touched=()):
    """Where plain node n can neither be taken out (the merged piece would turn too far) nor slid
    along the one piece beyond it (too short), lay the line again from the junction at the far
    end of short piece j: one piece from the junction to a new node far enough along the line
    to clear the junction's cut, the plain nodes it passes taken out, and one piece from there
    to the next node kept. The line is followed through plain nodes of one kind and level only,
    and each place for the new node is tried against the game's corner rule on the pieces
    around it: the first one is taken where both new pieces clear their cuts and turn no more
    than RELAY_TURN, neither leaves the line as laid by more than RELAY_DEV nor pinches a kerb,
    and no piece beside them that cleared its cuts before is eaten after. Returns the segments
    it changed, or False.

    late: once the heights are settled and each piece's version chosen (relay_late). The line is
    then followed through pieces of one kind and version, never slopes or tunnels, and no node
    it takes out may stand more than LATE_DY off the straight grade of the piece that replaces
    its two."""
    s = segments[j]
    if s is None or s.get("role") or s.get("rbt") or j not in res:
        return False
    o = s["b"] if s["a"] == n else s["a"]
    fwd = s["b"] == n                 # the line runs o -> n in the pieces' own direction
    same = ("kind", "prefab", "tunnel", "rbt") if late else ("kind", "bridge", "tunnel", "layer", "drawn_level", "rbt")
    if not late and (s["bridge"] or s["tunnel"]):
        # a bridge's or a tunnel's nodes carry the heights its crossings need: left to the late pass,
        # which takes out only nodes on the straight grade
        return WHY.update(["relay: bridge or tunnel"]) or False
    if late and s["prefab"] in (kinds[s["kind"]].get("slope"), kinds[s["kind"]].get("tunnel")):
        return False
    # the line beyond n, through plain nodes
    chain, cur, k_prev = [j], n, j
    L_tot = float(np.linalg.norm(_xz(nodes[n]) - _xz(nodes[o])))
    while L_tot < RELAY_REACH:
        nd = nodes[cur]
        live = [x for x in nd["segs"] if segments[x] is not None]
        if len(live) != 2 or nd.get("hold"):
            break
        k = live[0] if live[1] == k_prev else live[1]
        t = segments[k]
        if k in chain or t.get("role") or any(s.get(f) != t.get(f) for f in same):
            break
        if (t["a"] == cur) != fwd:
            break
        chain.append(k)
        nxt = t["b"] if fwd else t["a"]
        L_tot += float(np.linalg.norm(_xz(nodes[nxt]) - _xz(nodes[cur])))
        k_prev, cur = k, nxt
        if cur == o:
            return False
    if len(chain) < 2:
        return WHY.update(["relay: no line beyond"]) or False
    # the line as laid, from o, as a polyline with each sample's direction and its piece
    T = np.linspace(0, 1, 33)
    P, D, own, stops = [], [], [], [0.0]     # stops: arc length at each node along the line
    for i, k in enumerate(chain):
        t = segments[k]
        P0, P2, C = _xz(nodes[t["a"]]), _xz(nodes[t["b"]]), np.asarray(t["ctrl"], float)
        tt = T if fwd else T[::-1]
        pts = _quad(P0, C, P2, tt)
        dd = 2 * (1 - tt[:, None]) * (C - P0) + 2 * tt[:, None] * (P2 - C)
        if not fwd:
            dd = -dd
        if i:
            pts, dd = pts[1:], dd[1:]
        P.append(pts); D.append(dd); own += [i] * len(pts)
    P, D = np.concatenate(P), np.concatenate(D)
    D = D / np.maximum(np.linalg.norm(D, axis=1), 1e-9)[:, None]
    cum = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))])
    for i in range(len(chain)):
        stops.append(float(cum[32 * (i + 1)]))
    ends = [o]                                # the nodes along the line, o first
    for k in chain:
        t = segments[k]
        ends.append(t["b"] if fwd else t["a"])
    around = set()
    for e in ends:
        around.update(x for x in nodes[e]["segs"] if segments[x] is not None)
    if around & set(touched):
        return False                  # something here changed this round: res is stale, next round
    rs = res[j]
    cut_o = max(rs["cut_a" if s["a"] == o else "cut_b"])
    # the other pieces leaving the junction, and how far the line as laid reaches into them
    # outside the cuts (the game clips nothing there)
    def others_at_o(an):
        out = []
        for k in nodes[o]["segs"]:
            t = segments[k]
            if t is None or k == j or k not in an:
                continue
            P0, P2, C = _xz(nodes[t["a"]]), _xz(nodes[t["b"]]), np.asarray(t["ctrl"], float)
            q = _quad(P0, C, P2, np.linspace(0, 1, 25))
            if t["b"] == o:
                q = q[::-1]
            out.append((q, corners.half_width(t["prefab"] if late else kinds[t["kind"]]["ground"]),
                        max(an[k]["cut_a" if t["a"] == o else "cut_b"])))
        return out
    rail = kinds[s["kind"]].get("grade", 1.0) < 0.05
    most = RELAY_TURN_RAIL if rail else RELAY_TURN
    hw = corners.half_width(s["prefab"] if late else kinds[s["kind"]]["ground"])
    ys = [nodes[e].get("y", 0.0) for e in ends]

    def grade_ok(y0, d0_, y1, d1_):
        """Late: the nodes of the line strictly between arc lengths d0_ and d1_ lie within LATE_DY
        of the straight grade from y0 to y1."""
        for i in range(len(ends)):
            if d0_ + 1e-6 < stops[i] < d1_ - 1e-6:
                y_line = y0 + (y1 - y0) * (stops[i] - d0_) / max(d1_ - d0_, 1e-6)
                if abs(ys[i] - y_line) > LATE_DY:
                    return False
        return True
    def ground_ok(d_q, m_i):
        """Early: the ground and the height targets of the nodes strictly inside each new piece lie
        within EARLY_DY of the straight line between its ends (the new node's are read off the
        line as laid): a node in a dip or on a hump is left, or the longer piece floats or digs."""
        for key in ("target", "g"):
            vals = [nodes[e].get(key) for e in ends[:m_i + 1]]
            if any(v is None for v in vals):
                continue
            v_q = float(np.interp(d_q, stops[:m_i + 1], vals))
            for i in range(1, m_i):
                if stops[i] < d_q - 1e-6:
                    line = vals[0] + (v_q - vals[0]) * stops[i] / max(d_q, 1e-6)
                elif stops[i] > d_q + 1e-6:
                    line = v_q + (vals[m_i] - v_q) * (stops[i] - d_q) / max(stops[m_i] - d_q, 1e-6)
                else:
                    continue
                if abs(vals[i] - line) > EARLY_DY:
                    return False
        return True
    t_o0 = np.asarray(s["ta"] if s["a"] == o else s["tb"], float)

    def arriving(sg, e):
        """The line's direction where it reaches node e at the end of piece sg."""
        if late:        # the curves are final: the direction is the curve's own
            v = _xz(nodes[e]) - np.asarray(sg["ctrl"], float)
            if float(np.linalg.norm(v)) > 1e-6:
                return v / float(np.linalg.norm(v))
        return -np.asarray(sg["tb"] if fwd else sg["ta"], float)
    if late:
        v = np.asarray(s["ctrl"], float) - _xz(nodes[o])
        if float(np.linalg.norm(v)) > 1e-6:
            t_o0 = v / float(np.linalg.norm(v))

    def piece(base, na, nb, A, B, t_from, t_to):
        """A segment like base from node na at A to nb at B along the line (t_from, t_to: the
        line's direction at each), stored the way round the line's pieces are."""
        sg = dict(base)
        if fwd:
            sg.update({"a": na, "b": nb, "ta": t_from, "tb": -t_to, "ctrl": _ctrl_between(A, t_from, B, -t_to)})
        else:
            sg.update({"a": nb, "b": na, "ta": -t_to, "tb": t_from, "ctrl": _ctrl_between(B, -t_to, A, t_from)})
        return sg

    def curve(sg, A, B, m=25):
        P0, P2 = (A, B) if fwd else (B, A)
        return _quad(P0, np.asarray(sg["ctrl"], float), P2, np.linspace(0, 1, m))

    def off_line(pts, lo, hi):
        """How far the points lie from the stretch of the line as laid between arc lengths lo, hi."""
        sel = (cum >= lo - 1.0) & (cum <= hi + 1.0)
        Q_ = P[sel]
        if len(Q_) < 2:
            return math.inf
        a_, b_ = Q_[:-1], Q_[1:]
        ab = b_ - a_
        den = np.maximum((ab * ab).sum(1), 1e-9)
        worst = 0.0
        for p in pts:
            u = np.clip(((p - a_) * ab).sum(1) / den, 0, 1)
            worst = max(worst, float(np.min(np.linalg.norm(a_ + u[:, None] * ab - p, axis=1))))
        return worst

    import checks_extra
    O = _xz(nodes[o])
    at = set(ends)
    before = _local(nodes, segments, kinds, at, late=late)
    d0 = cut_o + SPAN + SLIDE_SLACK + 2.0
    # first along the line as laid; then with the piece leaving the junction swung towards the
    # straight line to the new node, part of the way and all of it (the junction squared up),
    # and a shorter first piece allowed, since a squarer junction cuts less
    tries = []
    # (not where the street itself carries on through the junction: swinging it would kink it there)
    square = (s["kind"] in SQUARE_KINDS and not s["bridge"] and not s["tunnel"]
              and len([x for x in nodes[o]["segs"] if segments[x] is not None]) >= 3
              and not any(segments[x] is not None and x != j and segments[x].get("wi") == s.get("wi")
                          for x in nodes[o]["segs"]))
    for swing in (0.0,) + (RELAY_SWING if square else ()):
        d = max(d0 if not swing else min(d0, RELAY_SQUARE_FROM), stops[1] + 1.0)
        while d <= min(stops[-1], d0 + SLIDE_MAX + 20.0):
            tries.append((swing, d))
            d += RELAY_STEP
    node_xz = None
    for swing, d in tries:
        # the new node's place: d along the line, or the node there if one is within a step
        near = [i for i in range(2, len(stops)) if abs(stops[i] - d) < RELAY_STEP / 2]
        if near:
            d_q = stops[near[0]]
        else:
            d_q = d
        if d_q >= stops[-1] - 1e-6:
            q_end = True                     # the whole line as one piece, to its last node
            d_q = stops[-1]
        else:
            q_end = False
        Q = np.array([np.interp(d_q, cum, P[:, 0]), np.interp(d_q, cum, P[:, 1])])
        iq = int(np.searchsorted(cum, d_q))
        dq = D[min(iq, len(D) - 1)]
        t_o = t_o0
        if swing:
            ch = (Q - O) / max(float(np.linalg.norm(Q - O)), 1e-9)
            t_o = (1 - swing) * t_o0 + swing * ch
            t_o = t_o / max(float(np.linalg.norm(t_o)), 1e-9)
            if _angle(t_o0, ch) < 5.0:
                continue                      # nothing to square
        if _angle(t_o, dq) > most or _angle(t_o, Q - O) > most or _angle(dq, Q - O) > most:
            WHY.update(["relay: turn"]); continue
        if q_end:
            # like a merge of every piece of the line: the last node keeps its own direction
            last = segments[chain[-1]]
            t_end = arriving(last, ends[-1])
            p1 = piece(s, o, ends[-1], O, _xz(nodes[ends[-1]]), t_o, t_end)
            if _angle(t_o, t_end) > most or float(np.linalg.norm(Q - O)) > MAX_LEN:
                WHY.update(["relay: turn"]); continue
            trial = [(k, None) for k in chain[1:]] + [(j, p1)]
            new = [(j, p1, O, _xz(nodes[ends[-1]]), 0.0, stops[-1])]
            m_i = len(ends) - 1
        else:
            # the node the second piece runs to: the first one along at least RELAY_REST on
            m_i = next((i for i in range(1, len(stops)) if stops[i] >= d_q + RELAY_REST), None)
            if m_i is None:
                WHY.update(["relay: no room"]); continue
            M = _xz(nodes[ends[m_i]])
            last = segments[chain[m_i - 1]]
            t_end = arriving(last, ends[m_i])
            if float(np.linalg.norm(Q - O)) > MAX_LEN or float(np.linalg.norm(M - Q)) > MAX_LEN:
                WHY.update(["relay: long"]); continue
            if _angle(dq, t_end) > most or _angle(dq, M - Q) > most or _angle(t_end, M - Q) > most:
                WHY.update(["relay: turn"]); continue
            clear = True
            # the nodes near Q, found with numpy (their places are gathered once a call: nothing
            # moves them between tries), then tested exactly as before, in the same order
            if node_xz is None:
                node_xz = np.array([(nm_["x"], nm_["z"]) for nm_ in nodes], float)
            reach_ = SLIDE_CLEAR + 1e-6
            near_ = np.nonzero((node_xz[:, 0] - Q[0]) ** 2 + (node_xz[:, 1] - Q[1]) ** 2 < reach_ * reach_)[0]
            for m_, nm in ((int(i_), nodes[int(i_)]) for i_ in near_):
                if m_ not in ends[1:m_i] and nm["segs"] and math.hypot(nm["x"] - Q[0], nm["z"] - Q[1]) < SLIDE_CLEAR \
                        and any(segments[x] is not None for x in nm["segs"]):
                    clear = False
                    break
            if not clear:
                WHY.update(["relay: crowded"]); continue
            p1 = piece(s, o, n, O, Q, t_o, dq)
            p2 = piece(last, n, ends[m_i], Q, M, dq, t_end)
            trial = [(k, None) for k in chain[1:m_i - 1]] + [(j, p1), (chain[m_i - 1], p2)]
            new = [(j, p1, O, Q, 0.0, d_q), (chain[m_i - 1], p2, Q, M, d_q, stops[m_i])]
        y_q = float(np.interp(d_q, stops, ys))
        if late and not (grade_ok(ys[0], 0.0, y_q, d_q) and
                         (q_end or grade_ok(y_q, d_q, ys[m_i], stops[m_i]))):
            WHY.update(["relay: off the grade"]); continue
        if not late and not ground_ok(d_q, m_i):
            WHY.update(["relay: off the ground"]); continue
        # no piece already between the ends of a new one (the two would lie stacked)
        if any(set(x for x in nodes[sg["a"]]["segs"] if segments[x] is not None and x not in chain)
               & set(x for x in nodes[sg["b"]]["segs"] if segments[x] is not None and x not in chain)
               for k, sg, *_ in new):
            WHY.update(["relay: doubled"]); continue
        # neither piece off the line, nor with a pinched kerb, nor a kink where the curve can't
        # leave an end the way the line runs there
        bad = False
        want = [(t_o, t_end)] if q_end else [(t_o, dq), (dq, t_end)]
        for (k, sg, A, B, lo, hi), (w0, w1) in zip(new, want):
            da_, db_ = _true_dirs(sg, *((A, B) if fwd else (B, A)))
            d0_, d1_ = (da_, -db_) if fwd else (db_, -da_)
            if _angle(d0_, w0) > (RELAY_KINK if not (swing and k == j) else 1e9) or _angle(d1_, w1) > RELAY_KINK:
                bad = True; WHY.update(["relay: kink"]); break
            pts = curve(sg, A, B)
            if off_line(pts, lo, hi) > (RELAY_SQUARE_DEV if swing else RELAY_DEV):
                bad = True; WHY.update(["relay: off the line"]); break
            C = np.asarray(sg["ctrl"], float)
            P0, P2 = (A, B) if fwd else (B, A)
            c1, c2 = P0 + 2 / 3 * (C - P0), P2 + 2 / 3 * (C - P2)
            bez = [[P0[0], 0.0, P0[1]], [c1[0], 0.0, c1[1]], [c2[0], 0.0, c2[1]], [P2[0], 0.0, P2[1]]]
            if checks_extra.kerb_back({"bez": bez}, hw) > checks_extra.KINK_BACK:
                bad = True; WHY.update(["relay: pinch"]); break
        if bad:
            continue
        # the corner rule on the pieces around, with the node at its new place
        old = (nodes[n]["x"], nodes[n]["z"])
        if not q_end:
            nodes[n]["x"], nodes[n]["z"] = float(Q[0]), float(Q[1])
        try:
            after = _local(nodes, segments, kinds, at, trial, late=late)
        finally:
            nodes[n]["x"], nodes[n]["z"] = old
        ok = all(corners.span(after[k]) >= SPAN + (1.0 if k == j else 0.0) for k, *_ in new)
        if ok:
            # each new piece's climb, over what its corners leave of it
            hk = "y" if late else "target"
            y_at = [nodes[e].get(hk, 0.0) for e in ends]
            y_n = float(np.interp(d_q, stops, y_at))
            climbs = [abs(y_at[-1] - y_at[0])] if q_end else [abs(y_n - y_at[0]), abs(y_at[m_i] - y_n)]
            for (k, *_), dy in zip(new, climbs):
                if dy > CORNER_CLIMB * max(_corner_span(after[k]), SPAN) and dy > 0.5:
                    ok = False
            if not ok:
                WHY.update(["relay: climbs between its corners"]); continue
            # nor may one be cut back so far that it is check_net's longcut (judge_longcuts: a
            # step at the inner corner of a long cut on a grade, or next to nothing left)
            for (k, *_), dy in zip(new, climbs):
                r_ = after[k]
                for x_ in ("a", "b"):
                    c_ = max(max(r_["cut_" + x_]), r_.get("whole_" + x_, 0.0))
                    if c_ > corners.LONG_CUT:
                        f_ = min(1.0, min(max(r_["cut_" + x_]), r_["len"]) / max(r_["len"], 1e-6))
                        if dy * (3 * f_ * f_ - 2 * f_ ** 3) > 0.9 * checks_extra.WEDGE_MAX \
                                or corners.span(r_) < checks_extra.LC_NEAR_SPAN:
                            ok = False
            if not ok:
                WHY.update(["relay: long cut"]); continue
        if ok:
            gone = {k for k, sg in trial if sg is None} | {k for k, *_ in new}
            for k, r in after.items():
                if k in gone or k not in before or k not in res:
                    continue
                was = corners.span(res[k])
                now = was + corners.span(r) - corners.span(before[k])
                if now < SPAN and now < was - 0.25:
                    ok = False
                    break
        if not ok:
            WHY.update(["relay: still eaten"]); continue
        r1 = after[j]
        in_now = _beside(curve(p1, O, _xz(nodes[ends[-1]]) if q_end else Q) if fwd else
                         curve(p1, O, _xz(nodes[ends[-1]]) if q_end else Q)[::-1], hw,
                         max(r1["cut_a" if p1["a"] == o else "cut_b"]), others_at_o(after))
        if in_now > 2.0:
            in_was = _beside(P[cum <= d_q + 1e-6], hw, cut_o, others_at_o(before))
            if in_now > in_was + 0.5:
                WHY.update(["relay: beside another piece"]); continue
        on_ground = (s["prefab"] == kinds[s["kind"]]["ground"]) if late else not (s["bridge"] or s["tunnel"])
        if _GROUND is not None and on_ground:
            # neither new piece further over the ground than the line as laid was (before the
            # heights settle, each node is taken to stand on the ground)
            h_at = [nodes[e].get("y" if late else "g", 0.0) for e in ends]
            h_q = y_q if late else float(np.asarray(_GROUND(Q[0], Q[1]), float).ravel()[0])
            was = max(_hang(P[32 * i:32 * (i + 1) + 1], h_at[i], h_at[i + 1]) for i in range(m_i))
            hs = [(h_at[0], h_at[m_i])] if q_end else [(h_at[0], h_q), (h_q, h_at[m_i])]
            now = max(_hang(curve(sg, A, B) if fwd else curve(sg, A, B)[::-1], h0, h1)
                      for (k, sg, A, B, lo, hi), (h0, h1) in zip(new, hs))
            if now > max(HANG, was + HANG_MORE):
                WHY.update(["relay: over the ground"]); continue
        # done: the nodes passed go, n moves to the new place (or goes too), the pieces are replaced
        taken = ends[1:m_i] if q_end else [e for e in ends[1:m_i] if e != n]
        for k in chain[:m_i]:
            for e in (segments[k]["a"], segments[k]["b"]):
                nodes[e]["segs"] = [x for x in nodes[e]["segs"] if x != k]
            segments[k] = None
        if not q_end:
            # the new node's height targets, from the two nodes of the line it now lies between
            i0 = max(i for i in range(len(stops)) if stops[i] <= d_q + 1e-6)
            i1 = min(i0 + 1, len(stops) - 1)
            f = 0.0 if i1 == i0 else (d_q - stops[i0]) / max(stops[i1] - stops[i0], 1e-6)
            n0, n1 = nodes[ends[i0]], nodes[ends[i1]]
            nd = nodes[n]
            vals = {}
            for key in ("target", "g"):
                if key in n0 and key in n1 and key in nd:
                    vals[key] = (1 - f) * n0[key] + f * n1[key]
            if "real" in nd:
                r0, r1 = n0.get("real", math.nan), n1.get("real", math.nan)
                vals["real"] = math.nan if math.isnan(r0) or math.isnan(r1) else (1 - f) * r0 + f * r1
            nd.update(vals)
            if late:
                nd["y"] = y_q
            nd["x"], nd["z"] = float(Q[0]), float(Q[1])
        for e in taken:
            nodes[e]["segs"] = []
        for k, sg, *_ in new:
            segments[k] = sg
            nodes[sg["a"]]["segs"].append(k); nodes[sg["b"]]["segs"].append(k)
        return sorted(around | {j})
    return False


def _rekind(nodes, segments, kinds, j, n):
    """Where plain node n only changes the kind of road (a motorway dropping or gaining a lane, a
    street widening), the game makes it a junction all the same and cuts both pieces back about
    10 m from it (corners.py: every change of piece is a junction). Short piece j between such a
    node and a junction is eaten whatever is done to its curve. It takes the kind of the piece k
    beyond n, so the change happens at the junction, which cuts the pieces back anyway, and n
    becomes a plain node again, which the next round can take out. Only between kinds that run
    the same way (both one-way or both two-way), on one line the same way round, on one level.
    Returns True if j changed."""
    nd = nodes[n]
    if len(nd["segs"]) != 2 or nd.get("hold"):
        return False
    k = nd["segs"][0] if nd["segs"][1] == j else nd["segs"][1]
    s, t = segments[j], segments[k]
    if t is None or k == j or s["kind"] == t["kind"]:
        return False
    for f in ("bridge", "tunnel", "layer", "drawn_level", "rbt"):
        if s.get(f) != t.get(f):
            return False
    if s.get("role") or t.get("role"):
        return False
    if not ((s["b"] == n and t["a"] == n) or (s["a"] == n and t["b"] == n)):
        return False
    if corners.one_way(kinds[s["kind"]]["ground"]) != corners.one_way(kinds[t["kind"]]["ground"]):
        return False
    s["kind"] = t["kind"]
    WHY.update(["rekind"])
    return True


def _prefab_analyse(nodes, segments):
    """corners.analyse on the pieces as chosen (sg["prefab"]), not their kinds' ground pieces."""
    use = []
    for j, sg in enumerate(segments):
        if sg is None:
            continue
        use.append({"id": j, "a": sg["a"], "b": sg["b"], "prefab": sg["prefab"],
                    "bez": _bez(nodes, sg), "invert": True})
    res, _ = corners.analyse({}, use, None)
    return res


def unify_versions(nodes, segments, kinds, hanging=4.0, log=print, ground=None):
    """Once each piece's version is chosen (ground, elevated, bridge), a plain node where the
    version changes is a junction to the game, which cuts both pieces back about 10 m from it.
    A piece shorter than that cut and the one at its other end (a junction's) is eaten: the
    ground piece between Hutt Road's elevated link and its junction, or an elevated piece 8 m
    long between two ground ones. Such a piece takes the version of the piece beyond the
    change, so the change happens at the junction, which cuts the pieces back anyway. Only
    where that doesn't move the change onto another plain node (the piece's other end is a
    junction or an end, or the piece there already has the new version), never for slopes and
    tunnels (the portals' recipe), and only between versions of one kind. Where the piece was
    raised because its junction's end hangs in the air, the change moves the other way, along
    the ground piece beyond (_slide_change). ground(x, z), if given, keeps the raised piece from
    running under the land. Returns the places."""
    done, slid = [], []
    for _ in range(ROUNDS):
        res = _prefab_analyse(nodes, segments)
        changed = 0
        for j, r in sorted(res.items(), key=lambda t: corners.span(t[1])):
            if corners.span(r) >= SPAN or (max(r["cut_a"]) == 0 and max(r["cut_b"]) == 0):
                continue
            s = segments[j]
            if s.get("role"):
                continue
            k_ = kinds[s["kind"]]
            fixed = {k_.get("slope"), k_.get("tunnel")}
            if s["prefab"] in fixed:
                continue
            for n in (s["a"], s["b"]):
                segs_n = [x for x in nodes[n]["segs"] if segments[x] is not None]
                if len(segs_n) != 2 or nodes[n].get("hold"):
                    continue
                k = segs_n[0] if segs_n[1] == j else segs_n[1]
                t = segments[k]
                if k == j or t["kind"] != s["kind"] or t["prefab"] == s["prefab"] or t.get("role") \
                        or t["prefab"] in fixed:
                    continue
                o = s["b"] if s["a"] == n else s["a"]
                at_o = [x for x in nodes[o]["segs"] if segments[x] is not None and x != j]
                if len(at_o) == 1 and segments[at_o[0]]["prefab"] != t["prefab"]:
                    continue
                # a piece raised because an end hangs in the air stays raised: on the ground it
                # would pull an embankment up under it, or climb too steeply corner to corner
                if t["prefab"] == k_["ground"] and max(nodes[e]["y"] - nodes[e]["g"] for e in (s["a"], s["b"])) > hanging:
                    # so the change moves the other way instead: along the ground piece beyond, away
                    # from the junction, until the raised piece clears its cuts (_slide_change)
                    x0, z0 = nodes[n]["x"], nodes[n]["z"]
                    if os.environ.get("NET_SLIDE_CHANGE", "1") != "0" and _slide_change(nodes, segments, kinds, res, j, n, ground):
                        slid.append((x0, z0, s["prefab"], math.hypot(nodes[n]["x"] - x0, nodes[n]["z"] - z0)))
                        changed += 1
                        break
                    continue
                done.append((nodes[n]["x"], nodes[n]["z"], s["prefab"], t["prefab"]))
                s["prefab"] = t["prefab"]
                changed += 1
                break
        if not changed:
            break
    if done:
        log(f"  {len(done)} short piece(s) between a junction and a change of version given the version "
            f"beyond, so the change is at the junction: "
            + "; ".join(f"({x:.0f},{z:.0f}) {a} to {b}" for x, z, a, b in done[:40]))
    if slid:
        log(f"  {len(slid)} change(s) of version inside a raised piece's junction cut moved along the ground "
            f"piece beyond, away from the junction: "
            + "; ".join(f"({x:.0f},{z:.0f}) {a} by {m:.0f} m" for x, z, a, m in slid[:40]))
    return done + slid


SLIDE_CHANGE_STEP = 2.0    # _slide_change(): the places tried for the change, this far apart ...
SLIDE_CHANGE_UNDER = -0.5  # ... the raised piece nowhere further than this under the land (netbuild.LEVEL_ON_LAND)


def _slide_change(nodes, segments, kinds, res, j, n, ground=None):
    """Late: raised piece j (elevated or bridge) runs from a junction, where it hangs in the air,
    to plain node n, where the line changes to its ground piece k. The change is a junction to
    the game, cut back about 10 m, and j is shorter than its two cuts (a bridge's stub between a
    street junction on the deck and the landing). n moves along k, away from the junction, to
    the first place that leaves j its cuts and SPAN: j runs on to it, arriving along k's
    direction there, and k is the rest of its own curve. The node's height is k's, read along
    its straight grade. Only where k clears its own cuts after, no piece around that cleared
    its cuts before is eaten after, j turns no more than MAX_TURN without a pinched kerb, climbs
    no faster than its kind allows (or than it did), and stays out of the land. True if moved."""
    import checks_extra
    nd = nodes[n]
    live = [x for x in nd["segs"] if segments[x] is not None]
    if len(live) != 2 or nd.get("hold") or j not in res:
        return WHY.update(["change: not plain"]) or False
    k = live[0] if live[1] == j else live[1]
    s, t = segments[j], segments[k]
    if k == j or k not in res or s.get("role") or t.get("role") or s.get("rbt") or t.get("rbt"):
        return WHY.update(["change: role"]) or False
    o = s["b"] if s["a"] == n else s["a"]
    f = t["b"] if t["a"] == n else t["a"]
    if f in (o, n) or o == n:
        return WHY.update(["change: loop"]) or False
    from_a = t["a"] == n
    P0, P2 = _xz(nodes[t["a"]]), _xz(nodes[t["b"]])
    C = np.asarray(t["ctrl"], float)
    T = np.linspace(0, 1, 201)
    pts = _quad(P0, C, P2, T)
    cum = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))])
    Lt = float(cum[-1])
    O = _xz(nodes[o])
    yo, yn, yf = nodes[o]["y"], nd["y"], nodes[f]["y"]
    grade = kinds[s["kind"]]["grade"]
    Ls0 = float(np.linalg.norm(_xz(nd) - O))
    was_grade = abs(yo - yn) / max(Ls0, 1e-6)
    t_o = np.asarray(s["ta"] if s["a"] == o else s["tb"], float)
    hw = corners.half_width(s["prefab"])
    at = {o, n, f}
    before = _local(nodes, segments, kinds, at, late=True)
    d = max(SLIDE_CHANGE_STEP, SPAN + 1.0 - corners.span(res[j]))
    while d <= SLIDE_MAX and d < Lt - SPAN:
        dist = d if from_a else Lt - d
        u = float(np.interp(dist, cum, T))
        Q = _quad(P0, C, P2, [u])[0]
        dq = 2 * (1 - u) * (C - P0) + 2 * u * (P2 - C)
        dq = dq / (np.linalg.norm(dq) or 1.0)
        d_cur = d
        d += SLIDE_CHANGE_STEP
        if any(m not in (n, o, f) and nm["segs"] and math.hypot(nm["x"] - Q[0], nm["z"] - Q[1]) < SLIDE_CLEAR
               for m, nm in enumerate(nodes)):
            WHY.update(["change: crowded"]); continue
        yq = yn + (yf - yn) * d_cur / max(Lt, 1e-6)
        t2, s2 = dict(t), dict(s)
        if from_a:
            t2["ctrl"] = (1 - u) * C + u * P2
            t2["ta"] = dq
        else:
            t2["ctrl"] = (1 - u) * P0 + u * C
            t2["tb"] = -dq
        into = -dq if from_a else dq        # j's direction leaving the new place, back towards o
        if s["a"] == n:
            s2["ta"] = into
            s2["ctrl"] = _ctrl_between(Q, into, O, s["tb"])
        else:
            s2["tb"] = into
            s2["ctrl"] = _ctrl_between(O, s["ta"], Q, into)
        if _angle(t_o, -into) > MAX_TURN or _angle(t_o, Q - O) > MAX_TURN:
            WHY.update(["change: turn"]); continue
        Ls = float(np.linalg.norm(Q - O))
        if abs(yo - yq) / max(Ls, 1e-6) > max(grade + CONTRACT_GRADE, was_grade + 0.002):
            WHY.update(["change: grade"]); continue
        A_, B_ = (Q, O) if s["a"] == n else (O, Q)
        Cs = np.asarray(s2["ctrl"], float)
        c1, c2 = A_ + 2 / 3 * (Cs - A_), B_ + 2 / 3 * (Cs - B_)
        bez = [[A_[0], 0.0, A_[1]], [c1[0], 0.0, c1[1]], [c2[0], 0.0, c2[1]], [B_[0], 0.0, B_[1]]]
        if checks_extra.kerb_back({"bez": bez}, hw) > checks_extra.KINK_BACK:
            WHY.update(["change: pinch"]); continue
        if ground is not None:
            tt = np.linspace(0, 1, 17)
            q = _quad(O, Cs, Q, tt)
            yy = yo + (yq - yo) * tt
            g = np.asarray(ground(q[:, 0], q[:, 1]), float)
            if float(np.min(yy - g)) < SLIDE_CHANGE_UNDER:
                WHY.update(["change: under the land"]); continue
        old = (nd["x"], nd["z"])
        nd["x"], nd["z"] = float(Q[0]), float(Q[1])
        try:
            after = _local(nodes, segments, kinds, at, [(j, s2), (k, t2)], late=True)
        finally:
            nd["x"], nd["z"] = old
        if corners.span(after[j]) < SPAN or corners.span(after[k]) < SPAN:
            WHY.update(["change: still eaten"]); continue
        bad = False
        for x, r in after.items():
            if x in (j, k) or x not in before or x not in res:
                continue
            was = corners.span(res[x])
            now = was + corners.span(r) - corners.span(before[x])
            if now < SPAN and now < was - 0.25:
                bad = True
                break
        if bad:
            WHY.update(["change: eats another"]); continue
        frac = d_cur / max(Lt, 1e-6)
        nf = nodes[f]
        for key in ("target", "g"):
            if key in nd and key in nf:
                nd[key] = (1 - frac) * nd[key] + frac * nf[key]
        if "real" in nd:
            nd["real"] = math.nan if math.isnan(nd["real"]) or math.isnan(nf.get("real", math.nan)) \
                else (1 - frac) * nd["real"] + frac * nf["real"]
        nd["x"], nd["z"], nd["y"] = float(Q[0]), float(Q[1]), float(yq)
        segments[j], segments[k] = s2, t2
        return True
    WHY.update(["change: no room"])
    return False


CONTRACT_LEN = 32.0    # _contract(): the longest eaten piece whose two ends may become one node ...
CONTRACT_DY = 1.0      # ... standing within this height of each other ...
CONTRACT_SWING = float(os.environ.get("NET_CONTRACT_SWING", "30"))  # ... no piece that moves with an end leaves it more than this off its old direction ...
CONTRACT_GRADE = 0.01  # ... or climbs more than this over its kind's limit, unless it did already
CONTRACT_TURN = 58.0   # ... or turns more than this along its length (check_net's TURN is 60), or
CONTRACT_TURN_MORE = 12.0  # this much more than it did (a tight ramp bend is real, and check_net judges it so)
CONTRACT_CLIMB = 0.45  # ... and no piece around climbs more than this between its corners, unless it did


def _contract(nodes, segments, kinds, res, j):
    """Late (heights settled, versions chosen): the two ends of eaten piece j become one node and
    the piece goes, where nothing else will do: a piece between two junctions a few metres
    apart, or between a junction and a change of kind or version (a motorway losing a lane 13 m
    before its ramp terminal, 8 m of open road between a junction and a tunnel's slope). The
    node goes at one end, the other or midway, whichever the game's corner rule likes best on
    the pieces around: no piece that cleared its cuts before may be eaten after, each piece
    that moves with an end keeps its curve's control point (so its far end keeps its direction)
    and swings no more than CONTRACT_SWING at the moved end, without a pinched kerb or a grade
    over its limit. Portal slopes, tunnels and ring pieces never move: the node goes to their
    end. Not where the two ends share a neighbour (the pieces would double). Returns the node
    kept, or None."""
    s = segments[j]
    if s is None or s.get("role") or s.get("rbt") or j not in res:
        return None
    k_ = kinds[s["kind"]]
    if s["prefab"] in (k_.get("slope"), k_.get("tunnel")):
        return None
    a, b = s["a"], s["b"]

    def fixed(k):
        t = segments[k]
        kk = kinds[t["kind"]]
        return bool(t.get("role") or t.get("rbt") or t["prefab"] in (kk.get("slope"), kk.get("tunnel")))
    pinned = lambda e: bool(nodes[e].get("hold")) or any(fixed(x) for x in nodes[e]["segs"]
                                                         if segments[x] is not None and x != j)
    fix_a, fix_b = pinned(a), pinned(b)
    # an eaten piece of a bridge with open road at one end only: the node stays at that end, so
    # the bridge reaches back to it, and the road isn't drawn out over where the bridge was
    raised = lambda x: segments[x]["prefab"] != kinds[segments[x]["kind"]]["ground"]
    if raised(j):
        low = [any(not raised(x) for x in nodes[e]["segs"] if segments[x] is not None and x != j) for e in (a, b)]
        if low[0] != low[1]:
            fix_a, fix_b = fix_a or low[0], fix_b or low[1]
    if fix_a and fix_b:
        return WHY.update(["contract: fixed both ends"]) and None
    if fix_b:
        a, b, fix_a, fix_b = b, a, True, False       # the node that can't move is the one kept
    na, nb = nodes[a], nodes[b]
    A, B = _xz(na), _xz(nb)
    if float(np.linalg.norm(B - A)) > CONTRACT_LEN:
        return WHY.update(["contract: long"]) and None
    if abs(na["y"] - nb["y"]) > CONTRACT_DY:
        return WHY.update(["contract: heights"]) and None
    legs = {e: [x for x in nodes[e]["segs"] if segments[x] is not None and x != j] for e in (a, b)}
    if not legs[a] or not legs[b] or len(legs[a]) + len(legs[b]) > 8:
        return WHY.update(["contract: an end"]) and None
    far = lambda k, e: segments[k]["b"] if segments[k]["a"] == e else segments[k]["a"]
    fa, fb = {far(k, a) for k in legs[a]}, {far(k, b) for k in legs[b]}
    if fa & fb or a in fb or b in fa:
        return WHY.update(["contract: doubled"]) and None
    places = [0.0] if fix_a else [0.0, 1.0, 0.5]
    import checks_extra
    fars = fa | fb
    before = _local(nodes, segments, kinds, {a, b} | fars, late=True)
    best = None
    # the node's height: between the two ends' as its place is, or failing that at either end's
    # (an offset crossroads with a bridge's steep approach on one side: Tinakori Road and Hobson
    # Street, where the height between the two put the approach over its grade)
    tries = [(f, y_) for f in places
             for y_ in dict.fromkeys([(1 - f) * na["y"] + f * nb["y"]] + ([] if fix_a else [na["y"], nb["y"]]))]
    for f, y_p in tries:
        P = (1 - f) * A + f * B
        trial, ok, worst, moved = [(j, None)], True, 0.0, {}
        for e, E in ((a, A), (b, B)):
            for k in legs[e]:
                t = dict(segments[k])
                at_a = t["a"] == e
                F = _xz(nodes[far(k, e)])
                C = np.asarray(t["ctrl"], float)
                if float(np.linalg.norm(P - E)) > 1e-6:
                    swing = _angle(C - E, C - P)
                    if (swing > CONTRACT_SWING or float(np.linalg.norm(C - P)) < 0.2 * float(np.linalg.norm(F - P))
                            or float(np.linalg.norm(F - P)) > MAX_LEN):
                        ok = False
                        WHY.update([f"contract: swings {swing:.0f}" if swing > CONTRACT_SWING else "contract: shape"])
                        break
                    worst = max(worst, swing)
                    # nor turns further along its length than a piece should (check_net's TURN)
                    if _angle(C - P, F - C) > max(_angle(C - E, F - C) + CONTRACT_TURN_MORE, CONTRACT_TURN):
                        ok = False
                        WHY.update(["contract: a piece would turn too far"])
                        break
                    P0, P2 = (P, F) if at_a else (F, P)
                    c1, c2 = P0 + 2 / 3 * (C - P0), P2 + 2 / 3 * (C - P2)
                    bez = [[P0[0], 0.0, P0[1]], [c1[0], 0.0, c1[1]], [c2[0], 0.0, c2[1]], [P2[0], 0.0, P2[1]]]
                    if checks_extra.kerb_back({"bez": bez}, corners.half_width(t["prefab"])) > checks_extra.KINK_BACK:
                        ok = False
                        WHY.update(["contract: pinch"])
                        break
                    if _GROUND is not None and t["prefab"] == kinds[t["kind"]]["ground"]:
                        tt = np.linspace(0, 1, 17)
                        yf_ = nodes[far(k, e)]["y"]
                        if _hang(_quad(P, C, F, tt), y_p, yf_) > max(HANG, _hang(_quad(E, C, F, tt), nodes[e]["y"], yf_) + HANG_MORE):
                            ok = False
                            WHY.update(["contract: over the ground"])
                            break
                    v = (C - P) / max(float(np.linalg.norm(C - P)), 1e-9)
                    t["ta" if at_a else "tb"] = v
                y_f = nodes[far(k, e)]["y"]
                run = max(float(np.linalg.norm(F - P)), 1e-6)
                was = abs(nodes[e]["y"] - y_f) / max(float(np.linalg.norm(F - E)), 1e-6)
                g_max = kinds[t["kind"]]["grade"] + CONTRACT_GRADE
                if abs(y_p - y_f) / run > max(g_max, was + 0.002) and not fixed(k):
                    ok = False
                    WHY.update(["contract: grade"])
                    break
                t["a" if at_a else "b"] = a
                trial.append((k, t))
                moved[k] = (abs(nodes[e]["y"] - y_f), abs(y_p - y_f))
            if not ok:
                break
        if not ok:
            WHY.update(["contract: swing"]); continue
        old = (na["x"], na["z"])
        na["x"], na["z"] = float(P[0]), float(P[1])
        try:
            after = _local(nodes, segments, kinds, {a} | fars, trial, late=True)
        finally:
            na["x"], na["z"] = old
        eaten = 0
        for k, r in after.items():
            if k not in before or k not in res:
                continue
            was = corners.span(res[k])
            now = was + corners.span(r) - corners.span(before[k])
            if now < SPAN and now < was - 0.25:
                eaten = None
                break
            eaten += now < SPAN
            # no piece may climb too fast between the corners now left to it, unless it did already
            if k in moved:
                dy_was, dy_now = moved[k]
            else:
                dy_was = dy_now = abs(nodes[segments[k]["a"]]["y"] - nodes[segments[k]["b"]]["y"])
            cs_now, cs_was = max(_corner_span(r), SPAN), max(_corner_span(before[k]), SPAN)
            if dy_now > 0.5 and dy_now > CONTRACT_CLIMB * cs_now and dy_now / cs_now > dy_was / cs_was + 1e-3:
                eaten = None
                WHY.update(["contract: a piece would climb too fast between its corners"])
                break
        if eaten is None:
            WHY.update(["contract: still eaten"]); continue
        score = (eaten, worst)
        if best is None or score < best[0]:
            best = (score, f, P, y_p, trial)
    if best is None:
        return None
    _, f, P, y_p, trial = best
    keep_flags = nb if f > 0.5 else na
    for key in ("elevated", "underground"):
        if key in keep_flags:
            na[key] = keep_flags[key]
    for key in ("bridge", "tunnel"):
        if key in na and key in nb:
            na[key] = na[key] or nb[key]
    if "kinds" in na and "kinds" in nb:
        na["kinds"] |= nb["kinds"]
    if "g" in na and "g" in nb:
        na["g"] = (1 - f) * na["g"] + f * nb["g"]
    na["x"], na["z"], na["y"] = float(P[0]), float(P[1]), float(y_p)
    segments[j] = None
    for k, t in trial:
        if t is not None:
            segments[k] = t
    na["segs"] = [k for k, t in trial if t is not None]
    nb["segs"] = []
    return a


TURN_STEPS = (10.0, 20.0, 30.0, 40.0)   # _turn(): how far a piece's direction at the junction is turned, in degrees
TURN_SHALLOW = 60.0   # ... away from a piece leaving the junction within this of it ...
TURN_MOST = 55.0      # ... the turned piece bending no more than this along its length (check_net's TURN is 60) ...
TURN_DEV = 5.0        # ... and lying no further than this from where it lay


def _fixed(segments, kinds, k):
    t = segments[k]
    kk = kinds[t["kind"]]
    return bool(t.get("role") or t.get("rbt") or t["prefab"] in (kk.get("slope"), kk.get("tunnel")))


def _turn(nodes, segments, kinds, res, j):
    """Late: eaten piece j leaves a junction beside another piece, at so shallow an angle that
    the game cuts both back along the whole wedge between them (an on-ramp leaving a street
    alongside it). One of the two is turned at the junction, away from the other, by the least
    of TURN_STEPS that leaves j clear of its cuts by the game's corner rule: it keeps its far
    end and the direction it has there, so only its curve changes, leaving the junction more
    squarely and bending onto its old line. Nothing else moves. Returns the piece turned and
    the angle, or None."""
    import checks_extra
    s = segments[j]
    if s is None or j not in res:
        return None
    rs = res[j]
    for o in sorted((s["a"], s["b"]), key=lambda e: -max(rs["cut_a" if s["a"] == e else "cut_b"])):
        legs = [x for x in nodes[o]["segs"] if segments[x] is not None]
        if len(legs) < 3:
            continue
        O = _xz(nodes[o])
        dirs = {}
        for k in legs:
            v = np.asarray(segments[k]["ctrl"], float) - O
            dirs[k] = v / max(float(np.linalg.norm(v)), 1e-9)
        partner = min((k for k in legs if k != j), key=lambda k: _angle(dirs[j], dirs[k]))
        if _angle(dirs[j], dirs[partner]) > TURN_SHALLOW:
            WHY.update(["turn: not shallow"]); continue
        for X, other in ((partner, j), (j, partner)):
            if _fixed(segments, kinds, X):
                continue
            t = segments[X]
            at_a = t["a"] == o
            f = t["b"] if at_a else t["a"]
            if f == o:
                continue
            F, C = _xz(nodes[f]), np.asarray(t["ctrl"], float)
            far_dir = (C - F) / max(float(np.linalg.norm(C - F)), 1e-9)
            chord = float(np.linalg.norm(F - O))
            dX, dO = dirs[X], dirs[other]
            sign = 1.0 if dO[0] * dX[1] - dO[1] * dX[0] > 0 else -1.0
            P0, P2 = (O, F) if at_a else (F, O)
            old_pts = _quad(P0, C, P2, np.linspace(0, 1, 33))
            at = {o, f}
            before = _local(nodes, segments, kinds, at, late=True)
            for step in TURN_STEPS:
                a_ = math.radians(sign * step)
                tn = np.array([dX[0] * math.cos(a_) - dX[1] * math.sin(a_), dX[0] * math.sin(a_) + dX[1] * math.cos(a_)])
                den = tn[0] * (-far_dir[1]) - tn[1] * (-far_dir[0])
                if abs(den) < 1e-3:
                    continue
                r = F - O
                sa = (r[0] * (-far_dir[1]) - r[1] * (-far_dir[0])) / den
                sb = (tn[0] * r[1] - tn[1] * r[0]) / den
                if not (0.08 * chord < sa < 1.2 * chord and 0.08 * chord < sb < 1.2 * chord):
                    WHY.update(["turn: no curve"]); continue
                if _angle(tn, -far_dir) > TURN_MOST:
                    WHY.update(["turn: bends too far"]); continue
                Cn = O + sa * tn
                new_pts = _quad(P0, Cn, P2, np.linspace(0, 1, 33))
                dev = max(float(np.min(np.linalg.norm(old_pts - q, axis=1))) for q in new_pts)
                if dev > TURN_DEV:
                    WHY.update(["turn: off the line"]); continue
                c1, c2 = P0 + 2 / 3 * (Cn - P0), P2 + 2 / 3 * (Cn - P2)
                bez = [[P0[0], 0.0, P0[1]], [c1[0], 0.0, c1[1]], [c2[0], 0.0, c2[1]], [P2[0], 0.0, P2[1]]]
                if checks_extra.kerb_back({"bez": bez}, corners.half_width(t["prefab"])) > checks_extra.KINK_BACK:
                    WHY.update(["turn: pinch"]); continue
                if _GROUND is not None and t["prefab"] == kinds[t["kind"]]["ground"]:
                    ya_, yb_ = nodes[t["a"]]["y"], nodes[t["b"]]["y"]
                    if _hang(new_pts, ya_, yb_) > max(HANG, _hang(old_pts, ya_, yb_) + HANG_MORE):
                        WHY.update(["turn: over the ground"]); continue
                t2 = dict(t)
                t2["ctrl"] = Cn
                t2["ta" if at_a else "tb"] = tn
                after = _local(nodes, segments, kinds, at, [(X, t2)], late=True)
                good = True
                for k, r_ in after.items():
                    if k not in before or k not in res:
                        continue
                    was = corners.span(res[k])
                    now = was + corners.span(r_) - corners.span(before[k])
                    if (k == j and now < SPAN) or (now < SPAN and now < was - 0.25):
                        good = False
                        break
                    dy_ = abs(nodes[segments[k]["a"]]["y"] - nodes[segments[k]["b"]]["y"])
                    cs_now, cs_was = max(_corner_span(r_), SPAN), max(_corner_span(before[k]), SPAN)
                    if dy_ > 0.5 and dy_ > CORNER_CLIMB * cs_now and cs_now < cs_was - 1e-3:
                        good = False       # it would climb too fast between the corners left to it
                        break
                if not good:
                    WHY.update(["turn: still eaten"]); continue
                segments[X] = t2
                for e in (t2["a"], t2["b"]):
                    nodes[e]["segs"] = [X if x == X else x for x in nodes[e]["segs"]]
                return X, step
    return None


STRETCH = 20.0        # _stretch(): a stub's free end moves out no further than this ...
STRETCH_CLEAR = 14.0  # ... and no closer than this to another node


def _stretch(nodes, segments, kinds, res, j, edge=8560.0):
    """Late: eaten piece j is a stub, one end free: the free end moves straight out until the
    junction's cut leaves SPAN and a metre of it. Returns the metres added, or None."""
    s = segments[j]
    if s is None or j not in res or _fixed(segments, kinds, j):
        return None
    for e in (s["a"], s["b"]):
        if len([x for x in nodes[e]["segs"] if segments[x] is not None]) != 1 or nodes[e].get("hold"):
            continue
        o = s["b"] if s["a"] == e else s["a"]
        E, O, C = _xz(nodes[e]), _xz(nodes[o]), np.asarray(s["ctrl"], float)
        more = SPAN + 1.0 - corners.span(res[j])
        if more <= 0 or more > STRETCH:
            return WHY.update(["stretch: too far"]) and None
        v = (E - C) / max(float(np.linalg.norm(E - C)), 1e-9)
        if _angle(v, E - O) > 10.0:
            return WHY.update(["stretch: curved"]) and None
        En = E + more * v
        if max(abs(En[0]), abs(En[1])) > edge:
            return WHY.update(["stretch: map edge"]) and None
        for m, nm in enumerate(nodes):
            if m not in (e, o) and nm["segs"] and math.hypot(nm["x"] - En[0], nm["z"] - En[1]) < STRETCH_CLEAR:
                return WHY.update(["stretch: crowded"]) and None
        nodes[e]["x"], nodes[e]["z"] = float(En[0]), float(En[1])
        s["ctrl"] = O + (C - O) * float(np.linalg.norm(En - O)) / max(float(np.linalg.norm(E - O)), 1e-9)
        return more
    return None


def relay_late(nodes, segments, kinds, log=print, ground=None):
    """dissolve()'s last resort again (_relay), once the heights are settled and each piece has
    its version: the pieces the junctions eat as they are built (an elevated piece is narrower
    than its ground piece, a change of version is a junction, and the curves were set after
    dissolve() looked). Then, for what is left, _turn, _contract and _stretch. ground(x, z), if
    given, keeps each of them from leaving a ground piece in the air (_hang). Returns the places."""
    global _GROUND
    _GROUND = ground
    relaid, joined, turned, stretched, left = [], [], [], [], {}
    for _ in range(ROUNDS):
        res = _prefab_analyse(nodes, segments)
        short = sorted((corners.span(r), sid) for sid, r in res.items()
                       if (max(r["cut_a"]) > 0 or max(r["cut_b"]) > 0) and corners.span(r) < SPAN)
        touched, changed = set(), 0
        for sp, j in short:
            sg = segments[j]
            if sg is None or j in touched:
                continue
            before = WHY.copy()
            for n in sorted((sg["a"], sg["b"]), key=lambda n: len(nodes[n]["segs"])):
                x0, z0 = nodes[n]["x"], nodes[n]["z"]
                got = _relay(nodes, segments, kinds, res, j, n, late=True, touched=touched)
                if got:
                    touched |= set(got)
                    relaid.append((x0, z0, sp, 0))
                    changed += 1
                    left.pop(j, None)
                    break
            else:
                # nothing along the line will do: the piece's two ends made one node
                x0, z0, L0, p0 = (nodes[sg["a"]]["x"] + nodes[sg["b"]]["x"]) / 2, (nodes[sg["a"]]["z"] + nodes[sg["b"]]["z"]) / 2, \
                    float(np.linalg.norm(_xz(nodes[sg["a"]]) - _xz(nodes[sg["b"]]))), sg["prefab"]
                near = set(nodes[sg["a"]]["segs"]) | set(nodes[sg["b"]]["segs"])
                if near & touched:
                    left[j] = (WHY - before, sp)
                    continue
                got = _turn(nodes, segments, kinds, res, j) if os.environ.get("NET_TURN", "1") != "0" else None
                if got:
                    turned.append((x0, z0, segments[got[0]]["prefab"], got[1]))
                elif os.environ.get("NET_CONTRACT", "1") != "0" and _contract(nodes, segments, kinds, res, j) is not None:
                    joined.append((x0, z0, L0, p0))
                else:
                    more = _stretch(nodes, segments, kinds, res, j)
                    if more:
                        stretched.append((x0, z0, more))
                    else:
                        left[j] = (WHY - before, sp)
                        continue
                touched |= near
                changed += 1
                left.pop(j, None)
        if not changed:
            break
    if turned:
        log(f"  {len(turned)} piece(s) turned at a junction, away from the piece beside them, to leave it more "
            f"squarely: " + "; ".join(f"({x:.0f},{z:.0f}) {p_} by {d_:.0f} deg" for x, z, p_, d_ in turned[:40]))
    if stretched:
        log(f"  {len(stretched)} stub(s) shorter than their junction's cut made longer: "
            + "; ".join(f"({x:.0f},{z:.0f}) {m_:.0f} m more" for x, z, m_ in stretched[:40]))
    if joined:
        log(f"  {len(joined)} eaten piece(s) taken out as built, their two ends made one node: "
            + "; ".join(f"({x:.0f},{z:.0f}) {L_:.0f} m of {p_}" for x, z, L_, p_ in joined[:40])
            + (" ..." if len(joined) > 40 else ""))
    if os.environ.get("NET_DEBUG") or os.environ.get("SHORT_DEBUG"):
        for j, (why, sp) in left.items():
            if segments[j] is not None:
                a_, b_ = nodes[segments[j]["a"]], nodes[segments[j]["b"]]
                log(f"    shortfix late left ({(a_['x'] + b_['x']) / 2:.0f},{(a_['z'] + b_['z']) / 2:.0f}) "
                    f"{segments[j]['prefab']} span {sp:.1f} m, ends with {len(a_['segs'])} and {len(b_['segs'])} pieces: {dict(why)}")
    if relaid:
        log(f"  {len(relaid)} line(s) laid again from a junction that ate their first piece as built: "
            + "; ".join(f"({x:.0f},{z:.0f}) {sp:.1f} m" for x, z, sp, m in relaid[:40])
            + (" ..." if len(relaid) > 40 else ""))
    return relaid + joined + turned + stretched


FORK_IN = 3.5        # _unfork(): a piece whose full width reaches this far into a leg beside it has its
                      # carriageway in the other's (a street's footpath is 3 m; check_net's overlap) ...
FORK_RUN = 3.5        # ... for this far along it, outside the junction's cut and FORK_PAD
FORK_PAD = 2.0        # (check_net.CUT_PAD)
FORK_LEN = 45.0       # the first piece of the leg is no longer than this


def _sampled(nodes, sg, start):
    """A segment's curve as points about 2 m apart, running from its node `start`."""
    P0, P2, C = _xz(nodes[sg["a"]]), _xz(nodes[sg["b"]]), np.asarray(sg["ctrl"], float)
    L = float(np.linalg.norm(C - P0) + np.linalg.norm(P2 - C))
    q = _quad(P0, C, P2, np.linspace(0, 1, max(3, int(L / 2) + 1)))
    return q[::-1] if sg["b"] == start else q


def _fork_in(nodes, segments, kinds, res, jn, own, t, start):
    """How far along piece t (sampled from its node `start`) its carriageway lies in another leg
    of junction jn, outside the junction's cut: metres of t, counting the legs' first pieces and
    the pieces that carry on from them through a plain node. `own` are the leg's own pieces."""
    J = _xz(nodes[jn])
    r = FORK_PAD + max((max(res[x]["cut_a" if segments[x]["a"] == jn else "cut_b"])
                        for x in nodes[jn]["segs"] if segments[x] is not None and x in res), default=0.0)
    T = _sampled(nodes, t, start)
    T = T[np.linalg.norm(T - J, axis=1) > r]
    if len(T) < 2:
        return 0.0
    hw = corners.half_width(kinds[t["kind"]]["ground"])
    step = float(np.mean(np.linalg.norm(np.diff(T, axis=0), axis=1)))
    worst = 0.0
    for x in nodes[jn]["segs"]:
        u = segments[x]
        if u is None or x in own or u.get("bridge") or u.get("tunnel"):
            continue
        hw2 = corners.half_width(kinds[u["kind"]]["ground"])
        far = u["b"] if u["a"] == jn else u["a"]
        U = [_sampled(nodes, u, jn)]
        if len(nodes[far]["segs"]) == 2:
            y = next(k for k in nodes[far]["segs"] if k != x)
            if segments[y] is not None and y not in own:
                U.append(_sampled(nodes, segments[y], far))
        U = np.concatenate(U)
        U = U[np.linalg.norm(U - J, axis=1) > r]
        if len(U) < 2:
            continue
        d = np.linalg.norm(T[:, None, :] - U[None, :, :], axis=2).min(1)
        worst = max(worst, float(np.count_nonzero(hw + hw2 - d > FORK_IN)) * step)
    return worst


def _unfork(nodes, segments, kinds):
    """A street that leaves a junction squarely and then bends to run beside another leg, a few
    metres off it, has a node at the bend, and from there to where the two streets' edges part
    one lies in the other's carriageway: the game cuts both back at the junction only as far as
    the angle they leave at asks, and clips nothing beyond (check_net's overlap; Highbury Road,
    -3362,1088 on the 1.5x map, left at 59 degrees with its node 11 m out and its edge clear
    28 m out). The node at the bend is taken out, by dissolve's rules, where the one piece from
    the junction to the node beyond then lies clear of the other legs and no piece at either
    end is newly eaten. Returns the places done."""
    done = []
    res = _analyse(nodes, segments, kinds)
    for jn, nd in enumerate(nodes):
        if len(nd["segs"]) < 3:
            continue
        for j in list(nd["segs"]):
            s = segments[j]
            if s is None or j not in res or res[j]["len"] > FORK_LEN or s.get("bridge") or s.get("tunnel"):
                continue
            n = s["b"] if s["a"] == jn else s["a"]
            if len(nodes[n]["segs"]) != 2:
                continue
            k = next(x for x in nodes[n]["segs"] if x != j)
            t = segments[k]
            if t is None or k == j or k not in res:
                continue
            was = _fork_in(nodes, segments, kinds, res, jn, {j, k}, t, n)
            if was < FORK_RUN:
                continue
            got = _mergeable(nodes, segments, kinds, j, n)
            if not got:
                continue
            k, merged = got
            far = merged["b"] if merged["a"] == jn else merged["a"]
            after = _local(nodes, segments, kinds, [jn, far], trial=[(j, None), (k, merged)])
            if any(corners.span(r) < SPAN <= corners.span(res[x]) for x, r in after.items() if x in res and x not in (j, k)):
                continue
            if corners.span(after[k]) < SPAN:
                continue
            trial = list(segments)
            trial[j], trial[k] = None, merged
            hold = nodes[jn]["segs"]
            nodes[jn]["segs"] = [x for x in hold if x != j] + ([k] if k not in hold else [])
            try:
                now = _fork_in(nodes, trial, kinds, after, jn, {j, k}, merged, jn)
            finally:
                nodes[jn]["segs"] = hold
            if now >= FORK_RUN:
                continue
            for i in (j, k):
                for e in (segments[i]["a"], segments[i]["b"]):
                    nodes[e]["segs"] = [x for x in nodes[e]["segs"] if x != i]
            segments[j] = None
            segments[k] = merged
            nodes[merged["a"]]["segs"].append(k); nodes[merged["b"]]["segs"].append(k)
            nodes[n]["segs"] = []
            done.append((nodes[n]["x"], nodes[n]["z"], was))
            res = _analyse(nodes, segments, kinds)
    return done


PINCH_FROM = 0.8      # unpinch(): a street piece whose kerb runs backwards this far or more (check_net counts 1.0) ...
PINCH_GAIN = 0.3      # ... has the direction at one of its plain ends turned, if the worse kerb of the two pieces
                      # there then runs back this much less, ...
PINCH_TURNS = (3, 6, 9, 12, 15, 18, 21, 24)   # ... by one of these angles, either way (degrees)
KINK_TO = 56.0        # unpinch(): a street piece that turns more than MAX_TURN shares its turn the same way, where
                      # that brings it to this and leaves the piece beyond no sharper than this (or than it was) ...
KINK_KERB = 0.4       # ... and no kerb of the two running back further than this (or than it did)
PINCH_PASSES = 4      # unpinch() goes over the pieces again while a pass still eases one, at most this many times
PINCH_SLIDE = (2.0, 4.0, 6.0, 8.0, 10.0, 12.0, 15.0)   # unpinch(): where no turn of the direction will do, the
                      # node at the pinched end moves this far along the piece beyond, off the corner ...
PINCH_REST = 8.0      # ... leaving that piece at least this long


def _ctrl_set(A, ta, B, tb):
    """A piece's control point as netbuild sets it from the directions at its ends, or None
    where they give none (the build would leave the piece's old curve)."""
    ta, tb = np.asarray(ta, float), np.asarray(tb, float)
    chord = float(np.linalg.norm(B - A))
    den = ta[0] * (-tb[1]) - ta[1] * (-tb[0])
    if abs(den) < 1e-3:
        return (A + B) / 2 if float(np.dot(ta, B - A)) > 0.99 * chord else None
    r = B - A
    sa = (r[0] * (-tb[1]) - r[1] * (-tb[0])) / den
    sb = (ta[0] * r[1] - ta[1] * r[0]) / den
    if 0.05 * chord < sa < 1.2 * chord and 0.05 * chord < sb < 1.2 * chord:
        return A + sa * ta
    return None


def unpinch(nodes, segments, kinds, eased, log=print, share=None, fillet=True):
    """Ease the pinched kerbs of street pieces round tight bends, once each piece's curve is set.

    A piece's curve is set by the directions at its two ends, and where those meet close to one
    end the whole turn is taken in the first metres there: the kerb on the inside, half a width
    from the centre line, runs backwards, and the game draws a folded corner with the gravel
    showing (check_net's kink, "kerb pinches", and where the fold reaches the piece beyond the
    next, its overlap: the hairpins at -6151,3001 and 49,7354 on the 1.5x map, kerbs 2.4 and
    2.0 m back). The direction at such a piece's plain end is turned a few degrees, the same for
    the piece that carries on from it there, so the line gets no new corner at the node, to
    share the turn between the two: kept where the worse kerb of the two is then PINCH_GAIN
    better and neither piece turns further than MAX_TURN or than it did. Where no turn will
    do, the node moves along the piece beyond, off the corner (_slide_off). The kerbs are read
    on the curve the game draws (_game_bez), and the pieces are gone over again, up to
    PINCH_PASSES times, while a pass eases any. eased(segment) says which pieces to look at,
    and share(segment) which of those may share a turn over MAX_TURN with the piece beyond
    (default: the same). Returns the places."""
    import checks_extra
    done, shared = [], []

    def half(sg):
        return corners.half_width(kinds[sg["kind"]]["ground"])

    def trims(sg):
        out = []
        for e in (sg["a"], sg["b"]):
            at = [segments[x] for x in nodes[e]["segs"] if segments[x] is not None]
            out.append(max(half(t) for t in at) + checks_extra.KERB_JUNCTION if len(at) >= 3 else 0.0)
        return tuple(out)

    def back(sg, ctrl=None):
        # read on the curve the game draws, as check_net does (until 10 December 2026 on the
        # quadratic, which put some pinches a few tenths of a metre either side of the line)
        return checks_extra.kerb_back({"bez": _game_bez(nodes, sg, ctrl)}, half(sg), trims(sg))

    def plain(sg):
        return not (sg.get("role") or sg.get("rbt") or sg.get("bridge") or sg.get("tunnel"))

    def turnable(sg):
        # a piece whose direction at a plain node may turn with its neighbour's: a deck or a
        # roundabout's ring as well as a plain piece, since turning both directions together
        # leaves the line as smooth at the node as it was, and neither piece may end worse. Until
        # 11 December 2026 only plain pieces were, and a street pinched where it runs onto a
        # bridge (484,5948 on the 1.5x residential map, 2.0 m back) or into a loop taken as a
        # roundabout (-24,-311 on 1.5x, -490,954 on 1.75x, Oneway Road, 1.1 m) was left
        return not (sg.get("role") or sg.get("tunnel"))

    # a pass can leave a piece better but still pinched, or ease one end of a piece whose other
    # end would ease it further (on the 1.75x residential map -1556,4202 went from 2.1 to 1.2 m
    # back at one end, where turning the other end too clears it): so the pieces are gone over
    # again while a pass eases any, each easing bettering the worse kerb by PINCH_GAIN
    # fillet: whether corner nodes may move (_fillet). netbuild's trial builds (the wall trials)
    # leave them, so wallpush moves the streets it did before: with the fillet in the trials too,
    # the trials found other walls and moved the switchback at 6944,-1818 on true scale
    # residential, where the build then had a cutting 20 m long and a wall (12 December 2026)
    global _FILLET_NOW
    _FILLET_NOW = FILLET_ON and fillet
    for _pass in range(PINCH_PASSES):
        before = len(done) + len(shared)
        _unpinch_pass(nodes, segments, kinds, eased, back, plain, done, shared, share or eased, turnable)
        if len(done) + len(shared) == before:
            break
    moved = [nd for nd in nodes if "_fillet_home" in nd]
    if moved:
        log(f"  {len(moved)} corner node(s) moved a few metres so the pieces either side round the corner between them (a fillet): "
            + "; ".join(f"({nd['x']:.0f},{nd['z']:.0f}) {math.hypot(nd['x'] - nd['_fillet_home'][0], nd['z'] - nd['_fillet_home'][1]):.1f} m"
                        for nd in moved[:40]) + (" ..." if len(moved) > 40 else ""))
    for nd in moved:
        nd.pop("_fillet_home", None)
    if done:
        log(f"  {len(done)} street piece(s) with a pinched kerb eased by turning the line's direction at one end: "
            + "; ".join(f"({x:.0f},{z:.0f}) {b0:.1f} to {b1:.1f} m back" for x, z, b0, b1 in done[:40])
            + (" ..." if len(done) > 40 else ""))
    if shared:
        log(f"  {len(shared)} street piece(s) turning over {MAX_TURN:.0f} degrees share the turn with the piece beyond: "
            + "; ".join(f"({x:.0f},{z:.0f}) {a:.0f} degrees, the end turned {d}" for x, z, a, d in shared[:40])
            + (" ..." if len(shared) > 40 else ""))
    return done + shared


def _slide_off(nodes, segments, j, back, plain, b0, turnable=None):
    """Move a node at a plain end of pinched piece j along one of its two pieces, by the least of
    PINCH_SLIDE that brings the worse kerb of the two PINCH_GAIN under what it was (and under
    PINCH_FROM if any does). A pinch whose turn the piece beyond can't share by a turn of the
    direction (it is straight, and turning one end of a straight piece would make it an S, which
    a Move It file's one control point can't give) is mostly a node a metre or three short of a
    corner of the line: the game draws the whole corner in those metres. Moved past the corner,
    the node leaves the corner inside piece j, which then rounds it over its length (2285,227
    and 4218,-1885 on the 1.75x residential map, 10 December 2026).

    The node moves along a plain piece (no deck, ring, tunnel or portal), and the other piece,
    which takes the corner, may be a deck or a roundabout's ring (turnable). So the node moves
    along the piece beyond, as before, or back along piece j itself, where the corner is at the
    node and the piece beyond is the one to round it: until 11 December 2026 only the first,
    and only between two plain pieces, which left a street pinched where it turns onto a bridge
    (484,5948 on the 1.5x residential map, 2.0 m back) or into a loop taken as a roundabout
    (-24,-311 on 1.5x, -490,954 on 1.75x, 1.1 m), its two pieces each turning about 27 degrees
    in their last metre at the node. The node's target height and ground move with it, as
    _slide's do, read along the piece it moves on. Returns the worse kerb after, or None if no
    move was made."""
    turnable = turnable or plain
    sg = segments[j]
    best = None
    for n in (sg["a"], sg["b"]):
        nd = nodes[n]
        if len(nd["segs"]) != 2 or nd.get("hold"):
            continue
        k = next(x for x in nd["segs"] if x != j)
        if segments[k] is None or k == j or segments[k]["kind"] != sg["kind"]:
            continue
        for mv, tk in ((k, j), (j, k)):
            mover, taker = segments[mv], segments[tk]
            if not plain(mover) or not turnable(taker) or mover.get("tunnel") or taker.get("tunnel"):
                continue
            # until 11 December 2026 the two had to agree in every flag; a plain mover and a
            # turnable taker differ only where the taker is a deck or a ring
            if mover.get("layer") != taker.get("layer") and not taker.get("bridge"):
                continue
            other = taker["b"] if taker["a"] == n else taker["a"]
            far = mover["b"] if mover["a"] == n else mover["a"]
            O = _xz(nodes[other])
            P0, P2 = _xz(nodes[mover["a"]]), _xz(nodes[mover["b"]])
            C = np.asarray(mover["ctrl"], float)
            T = np.linspace(0, 1, 201)
            pts = _quad(P0, C, P2, T)
            cum = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))])
            from_a = mover["a"] == n
            bm, bk = back(mover), back(taker)
            turn0 = max(_angle(sg["ta"], -np.asarray(sg["tb"], float)),
                        _angle(segments[k]["ta"], -np.asarray(segments[k]["tb"], float)), MAX_TURN)
            for d in PINCH_SLIDE:
                if cum[-1] - d < PINCH_REST:
                    break
                u = float(np.interp(d if from_a else cum[-1] - d, cum, T))
                Q = _quad(P0, C, P2, [u])[0]
                if any(m != n and nodes[m]["segs"] and math.hypot(nodes[m]["x"] - Q[0], nodes[m]["z"] - Q[1]) < PINCH_REST
                       for m in (other, far)):
                    continue
                dq = 2 * (1 - u) * (C - P0) + 2 * u * (P2 - C)
                dq = dq / (np.linalg.norm(dq) or 1.0)
                ms = dict(mover)
                if from_a:
                    ms["ctrl"], ms["ta"] = (1 - u) * C + u * P2, dq
                else:
                    ms["ctrl"], ms["tb"] = (1 - u) * P0 + u * C, -dq
                ks = dict(taker)
                if taker["a"] == n:
                    ks["ta"] = -dq if from_a else dq
                    c1 = _ctrl_set(Q, ks["ta"], O, taker["tb"])
                else:
                    ks["tb"] = -dq if from_a else dq
                    c1 = _ctrl_set(O, taker["ta"], Q, ks["tb"])
                if c1 is None or _angle(ks["ta"], -np.asarray(ks["tb"], float)) > turn0:
                    continue
                ks["ctrl"] = c1
                x0, z0 = nd["x"], nd["z"]
                nd["x"], nd["z"] = float(Q[0]), float(Q[1])
                try:
                    bs, bt = back(ks), back(ms)
                    worst = max(bs, bt)
                finally:
                    nd["x"], nd["z"] = x0, z0
                if worst > max(bm, bk) - PINCH_GAIN:
                    continue
                # neither piece left pinched where it wasn't, or worse than it was: on true scale
                # residential (-1670,-2569) went from 0.9 to 1.9 m back so the piece beyond could
                # ease, and stayed a pinch after the later passes (10 December 2026)
                if bs > max(bk, PINCH_FROM) or bt > max(bm, PINCH_FROM):
                    continue
                if best is None or worst < best[0] - 1e-9:
                    best = (worst, n, mv, tk, Q, d / max(cum[-1], 1e-6), ms, ks, far)
                if worst < PINCH_FROM:
                    break
    if best is None:
        return None
    worst, n, mv, tk, Q, frac, ms, ks, far = best
    nd, nf = nodes[n], nodes[far]
    for f in ("target", "g"):
        if f in nd and f in nf:
            nd[f] = (1 - frac) * nd[f] + frac * nf[f]
    if "real" in nd:
        nd["real"] = math.nan if math.isnan(nd["real"]) or math.isnan(nf.get("real", math.nan))             else (1 - frac) * nd["real"] + frac * nf["real"]
    nd["x"], nd["z"] = float(Q[0]), float(Q[1])
    segments[mv].update(ta=ms["ta"], tb=ms["tb"], ctrl=ms["ctrl"])
    segments[tk].update(ta=ks["ta"], tb=ks["tb"], ctrl=ks["ctrl"])
    return worst


def _pinch_watch():
    return [tuple(float(c) for c in q.split(",")) for q in os.environ.get("NET_PINCH_AT", "").split(";") if q]


def pinch_trace(nodes, segments, kinds, label, log=print):
    """NET_PINCH_AT="x,z;x,z" logs each road piece within 25 m of each point, with its kerb read
    on the game's curve (a diagnostic)."""
    watch = _pinch_watch()
    if not watch:
        return
    import checks_extra
    for x, z in watch:
        for j, sg in enumerate(segments):
            if sg is None or "Track" in kinds[sg["kind"]]["ground"]:
                continue
            A, B = _xz(nodes[sg["a"]]), _xz(nodes[sg["b"]])
            M = (A + B) / 2
            if math.hypot(M[0] - x, M[1] - z) > 25:
                continue
            try:
                b = checks_extra.kerb_back({"bez": _game_bez(nodes, sg)}, corners.half_width(kinds[sg["kind"]]["ground"]))
            except Exception:
                b = float("nan")
            log(f"    pinch@{label} ({x:.0f},{z:.0f}) seg {j} {sg.get('prefab', sg['kind'])} kind {sg['kind']} "
                f"A({A[0]:.1f},{A[1]:.1f}) n{len(nodes[sg['a']]['segs'])}{'H' if nodes[sg['a']].get('hold') else ''} "
                f"B({B[0]:.1f},{B[1]:.1f}) n{len(nodes[sg['b']]['segs'])}{'H' if nodes[sg['b']].get('hold') else ''} "
                f"back {b:.2f} wi {sg.get('wi')} flags {[f for f in ('role', 'rbt', 'bridge', 'tunnel') if sg.get(f)]}")


def _unpinch_pass(nodes, segments, kinds, eased, back, plain, done, shared, share, turnable=None):
    """One pass of unpinch() over the pieces: see there."""
    watch = _pinch_watch()
    for j, sg in enumerate(segments):
        if sg is None or sg.get("rbt") or not (turnable or plain)(sg) or not eased(sg):
            continue
        b0 = back(sg)
        if watch and b0 >= PINCH_FROM:
            M = (_xz(nodes[sg["a"]]) + _xz(nodes[sg["b"]])) / 2
            if any(math.hypot(M[0] - x, M[1] - z) < 25 for x, z in watch):
                for e in (sg["a"], sg["b"]):
                    o = [x for x in nodes[e]["segs"] if x != j]
                    t = segments[o[0]] if len(o) == 1 else None
                    print(f"    pinch-why seg {j} b0 {b0:.2f} end ({nodes[e]['x']:.1f},{nodes[e]['z']:.1f}) n{len(nodes[e]['segs'])} "
                          f"hold {nodes[e].get('hold')} beyond {o} "
                          + (f"kind {t['kind']} vs {sg['kind']} plain {plain(t)} back {back(t):.2f} "
                             f"diff {[f for f in ('bridge', 'tunnel', 'layer', 'drawn_level', 'rbt') if sg.get(f) != t.get(f)]}" if t else ""))
        # a piece with its kerb sound that turns further than one piece should (check_net's
        # kink: the first piece of a leg out of a junction, made one with the bend after it by
        # dissolve so that the junction's cut leaves some of it, -1027,6223 and 1117,-2972 on
        # the 1.75x map, 61 and 65 degrees in 19 and 24 m)
        kinked = b0 < PINCH_FROM and plain(sg) and share(sg) and _angle(sg["ta"], -np.asarray(sg["tb"], float)) > MAX_TURN
        if b0 < PINCH_FROM and not kinked:
            continue
        A, B = _xz(nodes[sg["a"]]), _xz(nodes[sg["b"]])
        best = None
        for e in (sg["a"], sg["b"]):
            if len(nodes[e]["segs"]) != 2 or nodes[e].get("hold"):
                continue
            k = next(x for x in nodes[e]["segs"] if x != j)
            t = segments[k]
            if t is None or k == j or not (turnable or plain)(t) or t["kind"] != sg["kind"]:
                continue
            mine, theirs = ("ta" if sg["a"] == e else "tb"), ("ta" if t["a"] == e else "tb")
            d0 = np.asarray(sg[mine], float)
            # the piece beyond's direction there turns with this one's, so a corner the node
            # already has (a filleted one, or two roads meeting end to end at an angle) is kept
            # as it is: until 10 December 2026 such a node was left alone (-490,954 on the 1.75x
            # residential map, Oneway Road at a 26 degree corner, 1.05 m back, 0.7 turned 5)
            f0 = np.asarray(t[theirs], float)
            P, Q = _xz(nodes[t["a"]]), _xz(nodes[t["b"]])
            b1 = back(t)
            turn0 = max(_angle(sg["ta"], -np.asarray(sg["tb"], float)), _angle(t["ta"], -np.asarray(t["tb"], float)), MAX_TURN)
            for deg in PINCH_TURNS:
                for sign in (1.0, -1.0):
                    c_, s_ = math.cos(math.radians(deg * sign)), math.sin(math.radians(deg * sign))
                    d1 = np.array([c_ * d0[0] - s_ * d0[1], s_ * d0[0] + c_ * d0[1]])
                    e1 = np.array([c_ * f0[0] - s_ * f0[1], s_ * f0[0] + c_ * f0[1]])
                    ends1 = (d1, sg["tb"]) if mine == "ta" else (sg["ta"], d1)
                    ends2 = (e1, t["tb"]) if theirs == "ta" else (t["ta"], e1)
                    c1, c2 = _ctrl_set(A, ends1[0], B, ends1[1]), _ctrl_set(P, ends2[0], Q, ends2[1])
                    if c1 is None or c2 is None:
                        continue
                    t1, t2 = _angle(ends1[0], -np.asarray(ends1[1], float)), _angle(ends2[0], -np.asarray(ends2[1], float))
                    if kinked:
                        if t1 > KINK_TO or t2 > max(KINK_TO, _angle(t["ta"], -np.asarray(t["tb"], float))):
                            continue
                        worst = max(back(sg, c1), back(t, c2))
                        if worst <= max(b0, b1, KINK_KERB) and (best is None or deg < best[0]):
                            best = (deg, worst, k, mine, theirs, d1, c1, c2, e1)
                        continue
                    if max(t1, t2) > turn0:
                        continue
                    k1, k2 = back(sg, c1), back(t, c2)
                    worst = max(k1, k2)
                    # neither piece left pinched where it wasn't, or worse than it was (as in
                    # _slide_off): turning the piece beyond's direction with this one's put
                    # -1670,-2569 on true scale residential from 0.9 to 1.9 m back (10 December 2026)
                    if k1 > max(b0, PINCH_FROM) or k2 > max(b1, PINCH_FROM):
                        continue
                    if worst <= max(b0, b1) - PINCH_GAIN and (best is None or worst < best[0] - 1e-9):
                        best = (worst, worst, k, mine, theirs, d1, c1, c2, e1)
        if best is None and kinked:
            # ... or, where the piece beyond can't take it (a straight one), the direction the
            # piece leaves its junction in is turned towards its far end, where the junction's
            # cuts then leave as much of every piece there as they did (1117,-2972 on the
            # 1.75x map: 65 degrees in 24 m, its junction end turned 9)
            before = None
            for e in (sg["a"], sg["b"]):
                if len([x for x in nodes[e]["segs"] if segments[x] is not None]) < 3 or nodes[e].get("hold"):
                    continue
                mine = "ta" if sg["a"] == e else "tb"
                d0 = np.asarray(sg[mine], float)
                if before is None:
                    before = _local(nodes, segments, kinds, [sg["a"], sg["b"]])
                for deg in PINCH_TURNS:
                    for sign in (1.0, -1.0):
                        c_, s_ = math.cos(math.radians(deg * sign)), math.sin(math.radians(deg * sign))
                        d1 = np.array([c_ * d0[0] - s_ * d0[1], s_ * d0[0] + c_ * d0[1]])
                        ends1 = (d1, sg["tb"]) if mine == "ta" else (sg["ta"], d1)
                        c1 = _ctrl_set(A, ends1[0], B, ends1[1])
                        if c1 is None or _angle(ends1[0], -np.asarray(ends1[1], float)) > KINK_TO:
                            continue
                        if back(sg, c1) > max(b0, KINK_KERB):
                            continue
                        trial = dict(sg, ctrl=c1)
                        trial[mine] = d1
                        after = _local(nodes, segments, kinds, [sg["a"], sg["b"]], trial=[(j, trial)])
                        if j not in after or j not in before or corners.span(after[j]) < corners.span(before[j]) - 1.0:
                            continue
                        if any(corners.span(r) < SPAN and corners.span(r) < corners.span(before[x]) - 0.01
                               for x, r in after.items() if x in before):
                            continue
                        best = (deg, mine, d1, c1)
                        break
                    if best is not None:
                        break
                if best is not None:
                    break
            if best is not None:
                deg, mine, d1, c1 = best
                shared.append(((A[0] + B[0]) / 2, (A[1] + B[1]) / 2, _angle(sg["ta"], -np.asarray(sg["tb"], float)), f"{deg} at its junction"))
                sg[mine], sg["ctrl"] = d1, c1
            continue
        if best is None:
            slid = _chain_ease(nodes, segments, j, back, turnable or plain, b0)
            if slid is None:
                slid = _slide_off(nodes, segments, j, back, plain, b0, turnable)
            if slid is None:
                slid = _dead_end_turn(nodes, segments, j, back, b0)
            if slid is None and _FILLET_NOW:
                slid = _fillet(nodes, segments, kinds, j, back, plain, b0)
            if slid is not None:
                done.append(((A[0] + B[0]) / 2, (A[1] + B[1]) / 2, b0, slid))
            continue
        _, worst, k, mine, theirs, d1, c1, c2, e1 = best
        if kinked:
            shared.append(((A[0] + B[0]) / 2, (A[1] + B[1]) / 2, _angle(sg["ta"], -np.asarray(sg["tb"], float)), best[0]))
        t = segments[k]
        sg[mine], t[theirs] = d1, e1
        sg["ctrl"], t["ctrl"] = c1, c2
        if not kinked:
            done.append(((A[0] + B[0]) / 2, (A[1] + B[1]) / 2, b0, worst))


PINCH_REACH = 2       # _chain_ease(): the nodes along the line from a pinched piece's ends, at most this many each way


def _circle_dir(P0, P1, P2):
    """The direction at P1 of the circle through P0, P1 and P2, going from P0 towards P2 (unit;
    the line's own where the three are in a line)."""
    u1, u2 = P1 - P0, P2 - P1
    l1, l2 = float(np.linalg.norm(u1)), float(np.linalg.norm(u2))
    if min(l1, l2) < 1e-6:
        return None
    u1, u2 = u1 / l1, u2 / l2
    th = math.atan2(u1[0] * u2[1] - u1[1] * u2[0], float(np.dot(u1, u2)))
    g = math.atan2(l1 * math.sin(th), l2 + l1 * math.cos(th))
    c_, s_ = math.cos(g), math.sin(g)
    return np.array([c_ * u1[0] - s_ * u1[1], s_ * u1[0] + c_ * u1[1]])


def _chain_ease(nodes, segments, j, back, turnable, b0):
    """Where no turn at one node eases pinched piece j, set the direction at the plain nodes of
    its line together, each to the circle's through it and its two neighbours, out to the
    nearest one, two or PINCH_REACH nodes from j's ends (the first of these that does): the
    pieces between then each take their share of the bend as one arc of a circle would. Kept
    where the worse kerb of the pieces it touches is PINCH_GAIN better, none is left worse than
    it was or pinched where it wasn't, and none turns further than it did or MAX_TURN. One node
    at a time can't do this where the whole bend is tight: easing one piece of a hairpin puts
    the turn into the next, which then refuses (the street at -1655,-2530 on true scale
    residential, its legs 17 m apart for a road 16 m wide, 11 December 2026). The nodes stay
    where they are. Returns the worse kerb after, or None."""
    sg = segments[j]

    def plain_node(n, came):
        # a node the line runs through (two pieces of one kind, no corner, not held), and the
        # piece beyond it from piece `came`
        nd = nodes[n]
        if len(nd["segs"]) != 2 or nd.get("hold"):
            return None
        k = next((x for x in nd["segs"] if x != came), None)
        if k is None or segments[k] is None or not turnable(segments[k]) or segments[k]["kind"] != sg["kind"]:
            return None
        c = segments[came]
        dc = np.asarray(c["ta"] if c["a"] == n else c["tb"], float)
        dk = np.asarray(segments[k]["ta"] if segments[k]["a"] == n else segments[k]["tb"], float)
        if float(np.dot(dc, -dk)) < 0.999:
            return None
        return k

    best = None
    for reach in range(1, PINCH_REACH + 1):
        # the line's nodes from j outwards: (node, piece before it, piece after it)
        chain = []
        for n0 in (sg["a"], sg["b"]):
            n, came = n0, j
            for _ in range(reach):
                k = plain_node(n, came)
                if k is None:
                    break
                chain.append((n, came, k))
                t = segments[k]
                n, came = (t["b"] if t["a"] == n else t["a"]), k
        if not chain:
            return None
        new = {}
        for n, c, k in chain:
            pc = segments[c]["b"] if segments[c]["a"] == n else segments[c]["a"]
            pk = segments[k]["b"] if segments[k]["a"] == n else segments[k]["a"]
            d = _circle_dir(_xz(nodes[pc]), _xz(nodes[n]), _xz(nodes[pk]))
            if d is None:
                break
            new[(c, n)], new[(k, n)] = -d, d
        else:
            touched = {x for (x, _n) in new}
            trial, ok = {}, True
            for x in touched:
                t = segments[x]
                ta = new.get((x, t["a"]), np.asarray(t["ta"], float))
                tb = new.get((x, t["b"]), np.asarray(t["tb"], float))
                c1 = _ctrl_set(_xz(nodes[t["a"]]), ta, _xz(nodes[t["b"]]), tb)
                turn = _angle(ta, -np.asarray(tb, float))
                if c1 is None or turn > max(_angle(t["ta"], -np.asarray(t["tb"], float)), MAX_TURN) + 1e-6:
                    ok = False
                    break
                trial[x] = (ta, tb, c1)
            if not ok:
                continue
            was = {x: (b0 if x == j else back(segments[x])) for x in touched}
            # back() reads a piece's ends from its nodes and its curve from the control point alone
            now = {x: back(segments[x], trial[x][2]) for x in touched}
            if any(now[x] > max(was[x], PINCH_FROM) for x in touched):
                continue
            worst = max(now.values())
            if worst > max(was.values()) - PINCH_GAIN:
                continue
            if best is None or worst < best[0] - 1e-9:
                best = (worst, trial)
            if worst < PINCH_FROM:
                break
    if best is None:
        return None
    worst, trial = best
    for x, (ta, tb, c1) in trial.items():
        segments[x].update(ta=ta, tb=tb, ctrl=c1)
    return worst


def _dead_end_turn(nodes, segments, j, back, b0):
    """Where neither a shared turn nor a slide eases pinched piece j, turn the direction at a
    dead end of it alone, by the least of PINCH_TURNS that brings its kerb under PINCH_FROM, or
    else the one that eases it most (by PINCH_GAIN at least): nothing carries on from a dead end, so the
    piece's turn can be shared out over its length from there (-1288,-2691 on the 1.5x
    residential map, a 10 m stub turning 56 degrees, 3.5 m back, 11 December 2026). The piece
    turns no further than it did, or than MAX_TURN. Returns the kerb after, or None."""
    sg = segments[j]
    A, B = _xz(nodes[sg["a"]]), _xz(nodes[sg["b"]])
    turn0 = max(_angle(sg["ta"], -np.asarray(sg["tb"], float)), MAX_TURN)
    best = None
    for e in (sg["a"], sg["b"]):
        if len(nodes[e]["segs"]) != 1 or nodes[e].get("hold"):
            continue
        mine = "ta" if sg["a"] == e else "tb"
        d0 = np.asarray(sg[mine], float)
        for deg in PINCH_TURNS:
            for sign in (1.0, -1.0):
                c_, s_ = math.cos(math.radians(deg * sign)), math.sin(math.radians(deg * sign))
                d1 = np.array([c_ * d0[0] - s_ * d0[1], s_ * d0[0] + c_ * d0[1]])
                ends1 = (d1, sg["tb"]) if mine == "ta" else (sg["ta"], d1)
                c1 = _ctrl_set(A, ends1[0], B, ends1[1])
                if c1 is None or _angle(ends1[0], -np.asarray(ends1[1], float)) > turn0:
                    continue
                worst = back(sg, c1)
                if worst <= b0 - PINCH_GAIN and (best is None or worst < best[0] - 1e-9):
                    best = (worst, mine, d1, c1)
            if best is not None and best[0] < PINCH_FROM:
                break
    if best is None:
        return None
    worst, mine, d1, c1 = best
    sg[mine], sg["ctrl"] = d1, c1
    return worst


FILLET_ON = os.environ.get("NET_FILLET", "1") != "0"
_FILLET_NOW = FILLET_ON   # (set by unpinch for each call)
FILLET_MOVE = (1.0, 2.0, 3.0, 4.0)   # _fillet(): how far a corner node may move, in metres (a quarter of
                      # a Basic Road's width: the street stays on its real line, its kerbs on its real kerbs) ...
FILLET_DIRS = 16      # ... in any of this many directions
FILLET_CLEAR = 1.0    # ... nor bring a piece it moves within this of another piece's edge (or closer than it was)
FILLET_INTO = 1.0      # ... nor reach further into one it overlaps already than this many square metres more
FILLET_DY = 1.0       # ... nor change the node's ground by more than this
FILLET_NEAR = 80.0    # (the other pieces looked at: their middles within this of the node)


def _fillet(nodes, segments, kinds, j, back, plain, b0):
    """Where nothing else eases pinched piece j, move the node at one plain end of it, or at
    both, a few metres (FILLET_MOVE), and lay the line through the moved node on the circle
    through it and the nodes either side (or keep the directions the pieces had there). This is
    the corner of 70 to 100 degrees taken by pieces of 6 to 23 m with a node on or next to the
    corner: turning the directions, or sliding the node along the line, eases one of the two
    pieces only by pinching the other, since the corner stays where it is. Moved inside the
    bend, the node lets each piece round its share of the corner over its whole length, as a
    fillet does (-4827,-3257, 559,-3927 and the hairpin at -1655,-2530 on true scale
    residential, 11 December 2026; the hairpin's bottom node stood 3 to 4 m outside the bend).

    Held to unpinch's rules: the worse kerb of the pieces moved is PINCH_GAIN better, none is
    left worse than it was or pinched where it wasn't, and none turns further than it did or
    MAX_TURN. And to the real place's: a piece moved comes no nearer another piece's edge than
    FILLET_CLEAR (or than it was), never crosses one, keeps PINCH_REST of length (or what it
    had), and the junctions at its far ends leave the pieces there as much as they did. A move
    must clear the pinch (under PINCH_FROM), not only ease it, and the shortest that does is
    kept; nor may it change the node's ground by more than FILLET_DY. The node's ground and
    target height follow the land. Returns the worse kerb after, or None."""
    sg = segments[j]
    if not plain(sg):
        return None
    hw = lambda s: corners.half_width(kinds[s["kind"]]["ground"])
    ends = []
    for n in (sg["a"], sg["b"]):
        nd = nodes[n]
        if len(nd["segs"]) != 2 or nd.get("hold") or nd.get("bridge") or nd.get("tunnel"):
            continue
        k = next(x for x in nd["segs"] if x != j)
        t = segments[k]
        if t is None or k == j or not plain(t) or t["kind"] != sg["kind"]:
            continue
        ends.append((n, k))
    if not ends:
        return None
    touched = {j} | {k for _n, k in ends}
    near_nodes = {segments[x]["a"] for x in touched} | {segments[x]["b"] for x in touched}
    # the other pieces near: their game curves, sampled, with half widths
    N0 = _xz(nodes[sg["a"]])
    # (a piece is measured against every piece but those it shares a node with: until the first
    # gate every piece at the moved pieces' far ends was left out, and a switchback's leg two
    # pieces on was pushed onto the moved one, an overlap 8 m long at 6944,-1818 on true scale
    # residential)
    others = []
    for x, o in enumerate(segments):
        if o is None or x in touched:
            continue
        M = (_xz(nodes[o["a"]]) + _xz(nodes[o["b"]])) / 2
        if math.hypot(*(M - N0)) > FILLET_NEAR:
            continue
        b = np.asarray(_game_bez(nodes, o), float)[:, [0, 2]]
        t_ = np.linspace(0, 1, 17)[:, None]
        others.append(((1 - t_) ** 3 * b[0] + 3 * (1 - t_) ** 2 * t_ * b[1] + 3 * (1 - t_) * t_ ** 2 * b[2] + t_ ** 3 * b[3],
                       hw(o), {o["a"], o["b"]}))

    def samples(s, ctrl):
        b = np.asarray(_game_bez(nodes, s, ctrl), float)[:, [0, 2]]
        t_ = np.linspace(0, 1, 33)[:, None]
        return (1 - t_) ** 3 * b[0] + 3 * (1 - t_) ** 2 * t_ * b[1] + 3 * (1 - t_) * t_ ** 2 * b[2] + t_ ** 3 * b[3]

    def clearance(s, ctrl):
        """(the least gap between piece s's edge and another's, and the area s's half of the road
        reaches into the others, in square metres)"""
        P = samples(s, ctrl)
        h = hw(s)
        out, into = math.inf, 0.0
        for Q, ho, ends_o in others:
            if s["a"] in ends_o or s["b"] in ends_o:
                continue
            d = np.hypot(P[:, None, 0] - Q[None, :, 0], P[:, None, 1] - Q[None, :, 1]).min(1) - h - ho
            if not (ends_o & near_nodes):
                # (a piece of the same line a piece on is as near as the bend makes it: only how
                # far the moved one reaches into it counts)
                out = min(out, float(d.min()))
            into += float(np.clip(-d, 0.0, None).sum())
        step = float(np.hypot(*np.diff(P, axis=0).T).sum()) / (len(P) - 1)
        return out, into * step

    was = {x: (b0 if x == j else back(segments[x])) for x in touched}
    turn_was = {x: _angle(segments[x]["ta"], -np.asarray(segments[x]["tb"], float)) for x in touched}
    len_was = {x: float(np.linalg.norm(_xz(nodes[segments[x]["a"]]) - _xz(nodes[segments[x]["b"]]))) for x in touched}
    clear_was = {x: clearance(segments[x], None) for x in touched}
    pos0 = {n: _xz(nodes[n]) for n, _k in ends}
    # where each node stood before any fillet moved it: a node moves no further than FILLET_MOVE
    # from there in all, over unpinch's passes (the first try let one move 7.9 m in two steps)
    home = {n: np.asarray(nodes[n].get("_fillet_home", pos0[n]), float) for n, _k in ends}
    far_ok = lambda n, p: float(np.linalg.norm(p - home[n])) <= max(FILLET_MOVE) + 1e-6

    def offsets():
        yield np.zeros(2)
        for r in FILLET_MOVE:
            for i in range(FILLET_DIRS):
                a_ = 2 * math.pi * i / FILLET_DIRS
                yield np.array([r * math.cos(a_), r * math.sin(a_)])

    def ground_at(p):
        return float(np.asarray(_GROUND(float(p[0]), float(p[1])), float).ravel()[0])

    g_home = {n: ground_at(home[n]) for n in home} if _GROUND is not None else {}

    def trial(move, smooth):
        """The touched pieces' new (ta, tb, ctrl) with the nodes moved (move: {node: point}), or None."""
        # on a hillside where the move changes the node's ground by more than FILLET_DY, the
        # street's heights are upset round it: the switchback at 6944,-1818 on true scale
        # residential (a 64% slope, 1.7 m) was dug into a cutting 8 m deep and 22 m long above it
        if g_home and any(abs(ground_at(p) - g_home[n]) > FILLET_DY for n, p in move.items()):
            return None
        saved = {n: (nodes[n]["x"], nodes[n]["z"]) for n in move}
        for n, p in move.items():
            nodes[n]["x"], nodes[n]["z"] = float(p[0]), float(p[1])
        try:
            dirs = {}
            for n, k in ends:
                if n not in move:
                    continue
                if smooth:
                    fj = sg["b"] if sg["a"] == n else sg["a"]
                    t = segments[k]
                    fk = t["b"] if t["a"] == n else t["a"]
                    d = _circle_dir(_xz(nodes[fj]), _xz(nodes[n]), _xz(nodes[fk]))
                    if d is None:
                        return None
                    dirs[(j, n)], dirs[(k, n)] = -d, d
            new = {}
            for x in touched:
                s = segments[x]
                ta = dirs.get((x, s["a"]), np.asarray(s["ta"], float))
                tb = dirs.get((x, s["b"]), np.asarray(s["tb"], float))
                A, B = _xz(nodes[s["a"]]), _xz(nodes[s["b"]])
                c1 = _ctrl_set(A, ta, B, tb)
                if c1 is None:
                    return None
                if _angle(ta, -np.asarray(tb, float)) > max(turn_was[x], MAX_TURN) + 1e-6:
                    return None
                L = float(np.linalg.norm(B - A))
                if L < min(len_was[x], PINCH_REST) - 1e-6:
                    return None
                new[x] = (ta, tb, c1)
            now = {x: back(segments[x], new[x][2]) for x in touched}
            if any(now[x] > max(was[x], PINCH_FROM) for x in touched):
                return None
            worst = max(now.values())
            if worst > max(was.values()) - PINCH_GAIN:
                return None
            return worst, new
        finally:
            for n, (x0, z0) in saved.items():
                nodes[n]["x"], nodes[n]["z"] = x0, z0

    def sound(move, new):
        """The real place's limits, for a move that eases the kerbs (see above)."""
        saved = {n: (nodes[n]["x"], nodes[n]["z"]) for n in move}
        junctions = [m for m in near_nodes if len([x for x in nodes[m]["segs"] if segments[x] is not None]) >= 3]
        before = _local(nodes, segments, kinds, junctions) if junctions else {}
        spans0 = _local(nodes, segments, kinds, sorted(near_nodes))
        for n, p in move.items():
            nodes[n]["x"], nodes[n]["z"] = float(p[0]), float(p[1])
        try:
            for x, (ta, tb, c1) in new.items():
                gap, into = clearance(segments[x], c1)
                # no nearer another piece than FILLET_CLEAR or than it was, and where it overlaps
                # one already (a switchback's legs), reaching no further into it
                # (a piece that crosses or overlaps another already, a deck over it or a street
                # into a junction, may come FILLET_INTO's worth nearer: 559,-3927 on true scale
                # residential crosses one 11 m deep, and moved 2 cm nearer)
                g0 = clear_was[x][0]
                if gap < (min(g0, FILLET_CLEAR) if g0 >= 0 else g0 - FILLET_INTO) - 1e-6 or into > clear_was[x][1] + FILLET_INTO:
                    return False
            swap = [(x, dict(segments[x], ta=ta, tb=tb, ctrl=c1)) for x, (ta, tb, c1) in new.items()]
            # a piece on a street tightbend has eased may climb only CORNER_GRADE of what its
            # corners leave of it (netbuild), so where its ends' target heights need more than
            # that already, a piece made shorter flattens the street round it, and on a steep
            # one digs it in. No piece moved may be left less room to climb than it needs, or
            # than it had
            import netbuild
            room = lambda r: netbuild.CORNER_GRADE * max(_corner_span(r), netbuild.CORNER_SPAN)
            spans1 = _local(nodes, segments, kinds, sorted(near_nodes), trial=swap)
            for x in new:
                if x not in spans0 or x not in spans1:
                    continue
                t = segments[x]
                need = abs(nodes[t["a"]].get("target", 0.0) - nodes[t["b"]].get("target", 0.0))
                if room(spans1[x]) < min(room(spans0[x]), need) - 1e-6:
                    return False
            if junctions:
                after = _local(nodes, segments, kinds, junctions, trial=swap)
                if any(corners.span(r) < SPAN and corners.span(r) < corners.span(before[x]) - 0.01
                       for x, r in after.items() if x in before):
                    return False
            return True
        finally:
            for n, (x0, z0) in saved.items():
                nodes[n]["x"], nodes[n]["z"] = x0, z0

    cands = []
    for n, _k in ends:
        for off in offsets():
            if not off.any() or not far_ok(n, pos0[n] + off):
                continue
            for smooth in (True, False):
                r = trial({n: pos0[n] + off}, smooth)
                if r is not None:
                    cands.append((r[0], float(np.linalg.norm(off)), {n: pos0[n] + off}, r[1]))
    if len(ends) == 2 and not any(c[0] < PINCH_FROM for c in cands):
        (n1, _), (n2, _) = ends
        for o1 in offsets():
            for o2 in offsets():
                if not o1.any() or not o2.any() or not far_ok(n1, pos0[n1] + o1) or not far_ok(n2, pos0[n2] + o2):
                    continue
                for smooth in (True, False):
                    mv = {n1: pos0[n1] + o1, n2: pos0[n2] + o2}
                    r = trial(mv, smooth)
                    if r is not None:
                        cands.append((r[0], float(np.linalg.norm(o1) + np.linalg.norm(o2)), mv, r[1]))
    # the shortest move that clears the pinch. One that only eases it is not made: on the
    # switchback at 6944,-1818 on true scale residential (pieces of 10 m turning 80 degrees each,
    # its legs 12 m apart for a 16 m road) four nodes moved over the passes, the kink stayed, and
    # the street above was dug into a cutting 8 m deep and 22 m long
    cands = [c for c in cands if c[0] < PINCH_FROM]
    cands.sort(key=lambda c: (c[1], c[0]))
    for worst, _d, move, new in cands:
        if not sound(move, new):
            continue
        for n, p in move.items():
            nd = nodes[n]
            if _GROUND is not None:
                g1 = float(np.asarray(_GROUND(float(p[0]), float(p[1])), float).ravel()[0])
                if "g" in nd and "target" in nd:
                    nd["target"] += g1 - nd["g"]
                nd["g"] = g1
            nd.setdefault("_fillet_home", (nd["x"], nd["z"]))
            nd["x"], nd["z"] = float(p[0]), float(p[1])
        for x, (ta, tb, c1) in new.items():
            segments[x].update(ta=ta, tb=tb, ctrl=c1)
        return worst
    return None


LAST_MERGES = 3       # _merge_on(): as many nodes at most
LAST_SPAN = 1.0       # ... for a piece with less than this left of it (check_net counts those; 1 to 2 m is still drawn)


def _ease_out(nodes, segments, kinds, k, before):
    """Turn the direction piece k leaves a junction in towards its far end, by the least of
    PINCH_TURNS that brings its whole turn to KINK_TO, where its curve can be set from the new
    directions and the cuts at its ends leave every piece there at least SPAN, or what they
    left it in `before` (corners.analyse's results by segment). True if done."""
    sg = segments[k]
    A, B = _xz(nodes[sg["a"]]), _xz(nodes[sg["b"]])
    for e, mine in ((sg["a"], "ta"), (sg["b"], "tb")):
        if len([x for x in nodes[e]["segs"] if segments[x] is not None]) < 3 or nodes[e].get("hold"):
            continue
        d0 = np.asarray(sg[mine], float)
        for deg in PINCH_TURNS:
            for sign in (1.0, -1.0):
                c_, s_ = math.cos(math.radians(deg * sign)), math.sin(math.radians(deg * sign))
                d1 = np.array([c_ * d0[0] - s_ * d0[1], s_ * d0[0] + c_ * d0[1]])
                ends = (d1, sg["tb"]) if mine == "ta" else (sg["ta"], d1)
                c1 = _ctrl_set(A, ends[0], B, ends[1])
                if c1 is None or _angle(ends[0], -np.asarray(ends[1], float)) > KINK_TO:
                    continue
                trial = dict(sg, ctrl=c1)
                trial[mine] = d1
                after = _local(nodes, segments, kinds, [sg["a"], sg["b"]], trial=[(k, trial)])
                if k not in after or corners.span(after[k]) < SPAN:
                    continue
                if any(corners.span(r) < SPAN and corners.span(r) < corners.span(before[x]) - 0.01
                       for x, r in after.items() if x in before):
                    continue
                sg[mine], sg["ctrl"] = d1, c1
                return True
    return False


def _merge_on(nodes, segments, kinds, res, j, ends, touched):
    """dissolve()'s last resort for eaten piece j: its plain end taken out by _mergeable's rules
    with `last`, and the next plain node along if the one piece is still eaten, up to
    LAST_MERGES; kept only where the piece that results is clear of the cuts at its ends and no
    other piece at them is newly eaten. Adds the pieces it changed to `touched`. True if kept."""
    for n in ends:
        back, cur, node = [], j, n
        ok = False
        for _ in range(LAST_MERGES):
            got = _mergeable(nodes, segments, kinds, cur, node, last=True)
            if not got or got[0] in touched:
                break
            k, merged = got
            held = {e: list(nodes[e]["segs"]) for e in {segments[cur]["a"], segments[cur]["b"], segments[k]["a"], segments[k]["b"]}}
            back.append((cur, segments[cur], k, segments[k], held))
            for i in (cur, k):
                for e in (segments[i]["a"], segments[i]["b"]):
                    nodes[e]["segs"] = [x for x in nodes[e]["segs"] if x != i]
            far = segments[k]["b"] if segments[k]["a"] == node else segments[k]["a"]
            segments[cur] = None
            segments[k] = merged
            nodes[merged["a"]]["segs"].append(k); nodes[merged["b"]]["segs"].append(k)
            nodes[node]["segs"] = []
            after = _local(nodes, segments, kinds, [merged["a"], merged["b"]])
            if corners.span(after[k]) >= SPAN:
                ok = not any(corners.span(r) < SPAN <= corners.span(res[x]) for x, r in after.items() if x in res and x != k)
                # one piece may not turn further than MAX_TURN (check_net's kink): past that it
                # must leave its junction turned towards its far end, or the merge is undone
                if ok and _angle(merged["ta"], -np.asarray(merged["tb"], float)) > MAX_TURN:
                    ok = _ease_out(nodes, segments, kinds, k, after)
                break
            cur, node = k, far
        if ok:
            for cur_, _, k_, _, _ in back:
                touched |= {cur_, k_}
            return True
        for cur_, s_cur, k_, s_k, held in reversed(back):
            segments[cur_], segments[k_] = s_cur, s_k
            for e, v in held.items():
                nodes[e]["segs"] = v
        if back:
            WHY.update(["last: still eaten"])
    return False


def take_out(nodes, segments, kinds, j, n, least=None):
    """Take plain node n out, segment j and the piece beyond n made one, by dissolve's rules
    (and least, as there). True if it was done."""
    global _LEAST
    old, _LEAST = _LEAST, least
    try:
        got = _mergeable(nodes, segments, kinds, j, n)
    finally:
        _LEAST = old
    if not got:
        return False
    k, merged = got
    for i in (j, k):
        for e in (segments[i]["a"], segments[i]["b"]):
            nodes[e]["segs"] = [x for x in nodes[e]["segs"] if x != i]
    segments[j] = None
    segments[k] = merged
    nodes[merged["a"]]["segs"].append(k); nodes[merged["b"]]["segs"].append(k)
    nodes[n]["segs"] = []
    return True


def dissolve(nodes, segments, kinds, log=print, least=None, ground=None):
    """Take out plain nodes that leave a piece shorter than its junction, or failing that move
    them clear (_slide). Works in place on the build's nodes and segments (segments may hold
    None); returns the places done. least(segment), if given, is the half width to
    judge a merged piece's kerbs by (no merge that pinches one), or None not to judge.
    ground(x, z), if given, keeps a line laid again (_relay) from hanging over the ground."""
    global _LEAST, _GROUND
    _LEAST = least
    _GROUND = ground
    done, slid, left, rekinded, relaid = [], [], {}, [], []
    for _ in range(ROUNDS):
        res = _analyse(nodes, segments, kinds)
        short = sorted((corners.span(r), sid) for sid, r in res.items()
                       if (max(r["cut_a"]) > 0 or max(r["cut_b"]) > 0) and corners.span(r) < SPAN)
        touched, changed = set(), 0
        for sp, j in short:
            sg = segments[j]
            if sg is None or j in touched:
                continue
            # try the end without a junction first; where both are plain, the one with less cut
            ends = sorted((sg["a"], sg["b"]), key=lambda n: len(nodes[n]["segs"]))
            before = WHY.copy()
            for n in ends:
                got = _mergeable(nodes, segments, kinds, j, n)
                if not got:
                    continue
                k, merged = got
                if k in touched:
                    continue
                first_end = merged["a"]; last_end = merged["b"]
                # j goes, k becomes the merged piece
                for e in (segments[j]["a"], segments[j]["b"]):
                    nodes[e]["segs"] = [x for x in nodes[e]["segs"] if x != j]
                for e in (segments[k]["a"], segments[k]["b"]):
                    nodes[e]["segs"] = [x for x in nodes[e]["segs"] if x != k]
                segments[j] = None
                segments[k] = merged
                nodes[first_end]["segs"].append(k); nodes[last_end]["segs"].append(k)
                nodes[n]["segs"] = []
                touched |= {j, k}
                done.append((nodes[n]["x"], nodes[n]["z"], sp))
                changed += 1
                break
            else:
                for n in ends:
                    k = next((x for x in nodes[n]["segs"] if x != j), None)
                    if k is None or k in touched:
                        continue
                    x0, z0 = nodes[n]["x"], nodes[n]["z"]
                    if _slide(nodes, segments, res, j, n):
                        touched |= {j, k}
                        slid.append((x0, z0, sp, math.hypot(nodes[n]["x"] - x0, nodes[n]["z"] - z0)))
                        changed += 1
                        break
                else:
                    for n in ends:
                        if os.environ.get("NET_RELAY", "1") == "0":
                            break
                        x0, z0 = nodes[n]["x"], nodes[n]["z"]
                        got = _relay(nodes, segments, kinds, res, j, n, touched=touched)
                        if got:
                            touched |= set(got)
                            relaid.append((x0, z0, sp, 0))
                            changed += 1
                            break
                    else:
                        got = False
                    if got:
                        continue
                    for n in ends:
                        if _rekind(nodes, segments, kinds, j, n):
                            touched.add(j)
                            rekinded.append((nodes[n]["x"], nodes[n]["z"], sp, segments[j]["kind"]))
                            changed += 1
                            break
                    else:
                        # the last resort, on the versions with local streets: the merge again,
                        # allowed to turn a little further, and on through the next node or two
                        # until the one piece is longer than its junction's cut (the loop street
                        # at 1348,-3668 on the 1.5x map: its leg turns 63 degrees in its first
                        # 21 m, and the fork it makes with its other leg is cut back 29 m)
                        if least is not None and sp < LAST_SPAN and os.environ.get("NET_MERGE_LAST", "1") != "0" and _merge_on(
                                nodes, segments, kinds, res, j, ends, touched):
                            done.append(((nodes[sg["a"]]["x"] + nodes[sg["b"]]["x"]) / 2,
                                         (nodes[sg["a"]]["z"] + nodes[sg["b"]]["z"]) / 2, sp))
                            changed += 1
                        else:
                            left[j] = (WHY - before, sp)
        if not changed:
            break
    # (only the versions with local streets, which give `least`: the default build stays as it was)
    unforked = _unfork(nodes, segments, kinds) if least is not None and os.environ.get("NET_UNFORK", "1") != "0" else []
    if unforked:
        log(f"  {len(unforked)} node(s) at a bend just out of a junction taken out, where the piece beyond lay in "
            f"another leg's carriageway: " + "; ".join(f"({x:.0f},{z:.0f}) for {m:.0f} m" for x, z, m in unforked[:40]))
    if os.environ.get("NET_DEBUG") or os.environ.get("SHORT_DEBUG"):
        log(f"  shortfix: nodes left: {dict(WHY)}")
        for j, (why, sp) in left.items():
            if segments[j] is not None:
                a_, b_ = nodes[segments[j]["a"]], nodes[segments[j]["b"]]
                log(f"    shortfix left ({(a_['x'] + b_['x']) / 2:.0f},{(a_['z'] + b_['z']) / 2:.0f}) "
                    f"{segments[j]['kind']} span {sp:.1f} m, ends with {len(a_['segs'])} and {len(b_['segs'])} pieces: {dict(why)}")
    if done:
        log(f"  {len(done)} plain node(s) inside a junction's cut taken out, their two pieces made one: "
            + "; ".join(f"({x:.0f},{z:.0f}) {sp:.1f} m" for x, z, sp in done[:40])
            + (" ..." if len(done) > 40 else ""))
    if slid:
        log(f"  {len(slid)} plain node(s) inside a junction's cut moved along the line to clear it: "
            + "; ".join(f"({x:.0f},{z:.0f}) {sp:.1f} m, moved {m:.0f} m" for x, z, sp, m in slid[:40])
            + (" ..." if len(slid) > 40 else ""))
    if relaid:
        log(f"  {len(relaid)} line(s) laid again from a junction whose cut ate their first piece, the first "
            f"node past the cut: "
            + "; ".join(f"({x:.0f},{z:.0f}) {sp:.1f} m" for x, z, sp, m in relaid[:40])
            + (" ..." if len(relaid) > 40 else ""))
    if rekinded:
        log(f"  {len(rekinded)} short piece(s) between a junction and a change of road kind given the kind "
            f"beyond, so the change is at the junction: "
            + "; ".join(f"({x:.0f},{z:.0f}) {sp:.1f} m to {k_}" for x, z, sp, k_ in rekinded[:40]))
    return done + slid + relaid + unforked


STUB = 40.0           # join_stubs(): a motorway piece shorter than this at a junction ...
STUB_TURN = 6.0       # ... and the joined piece leaves the junction within this many degrees of the stub
STUB_CHORD = 7.0      # ... and of the stub's own chord
STUB_DY = 1.0         # ... joins the next one where the node between is this close to the straight grade


def join_stubs(nodes, segments, kinds, log=print):
    """A motorway or ramp piece shorter than STUB between a junction and a plain node joins the
    piece beyond it, once the versions are chosen, where both are the same kind and the same
    game piece. A player's on-ramp is one long piece into the junction; at Petone OpenStreetMap
    tags both ramps as bridges from 6 and 9 m out of their junctions though the ramps are at
    grade, and the build kept nodes where the tag changed, leaving pieces of 6, 9, 21 and 28 m
    at the junctions, which the game drew as gaps and gravel (6 December 2026). The bridge tag
    is no reason for a node once both pieces are the same version. Only where the node between
    lies within STUB_DY of the straight grade between the merged piece's ends, the merged piece
    is no longer than MAX_LEN and turns no more than MAX_TURN, never slopes, tunnels or ring
    pieces. Returns the places."""
    done = []
    motorway = lambda k_: "Highway" in k_
    seglen = lambda sg: float(np.linalg.norm(_xz(nodes[sg["a"]]) - _xz(nodes[sg["b"]])))
    for _ in range(ROUNDS):
        changed = 0
        for j, s in enumerate(segments):
            if s is None or not motorway(s["kind"]) or s.get("role") or s.get("rbt") or s["tunnel"]:
                continue
            if seglen(s) >= STUB:
                continue
            for n in (s["a"], s["b"]):
                o = s["b"] if s["a"] == n else s["a"]
                if len([x for x in nodes[o]["segs"] if segments[x] is not None]) < 3:
                    continue                      # the other end must be a junction
                segs_n = [x for x in nodes[n]["segs"] if segments[x] is not None]
                if len(segs_n) != 2 or nodes[n].get("hold"):
                    continue
                k = segs_n[0] if segs_n[1] == j else segs_n[1]
                t = segments[k]
                if t["kind"] != s["kind"] or t.get("prefab") != s.get("prefab") or t.get("role") \
                        or t.get("rbt") or t["tunnel"]:
                    continue
                far = t["b"] if t["a"] == n else t["a"]
                la, lb = seglen(s), seglen(t)
                # the joined piece must leave the junction the way the stub did, or the junction
                # changes: a curving ramp's longer chord meets the motorway at another angle, and
                # the game then cuts the pieces back further (tried on 6 December 2026: 47 joins
                # made two sharper ramps and two pieces the junction ate)
                # (measured from the direction the stub leaves the junction in, which the joined
                # piece keeps: a short stub's own chord is too short to say much)
                t_o = np.asarray(s["ta"] if s["a"] == o else s["tb"], float)
                if _angle(t_o, _xz(nodes[far]) - _xz(nodes[o])) > STUB_TURN                         or _angle(_xz(nodes[n]) - _xz(nodes[o]), _xz(nodes[far]) - _xz(nodes[o])) > STUB_CHORD:
                    continue
                # only at junctions of ground pieces: at a knot of elevated and ground pieces (the
                # ramps at (-3862,-1584)) a join made the ramp meet at 47 degrees
                if any(segments[x]["prefab"] != kinds[segments[x]["kind"]]["ground"]
                       for x in nodes[o]["segs"] if segments[x] is not None):
                    continue
                y_line = nodes[o]["y"] + (nodes[far]["y"] - nodes[o]["y"]) * la / max(la + lb, 1e-6)
                if abs(nodes[n]["y"] - y_line) > STUB_DY:
                    continue
                # _mergeable checks the way round, the length and the turn; the levels may differ,
                # since the game piece is the same, and the longer piece's flags are kept
                keep = {f: (t if lb >= la else s).get(f) for f in ("bridge", "layer", "drawn_level")}
                saved = {f: (s.get(f), t.get(f)) for f in keep}
                for f, v in keep.items():
                    s[f] = v; t[f] = v
                got = _mergeable(nodes, segments, kinds, j, n)
                if not got:
                    for f, (vs, vt) in saved.items():
                        s[f] = vs; t[f] = vt
                    continue
                k, merged = got
                merged["prefab"] = s["prefab"]
                for f, (vs, vt) in saved.items():
                    s[f] = vs; t[f] = vt
                segs0 = {e: list(nodes[e]["segs"]) for e in {s["a"], s["b"], t["a"], t["b"]}}
                s0, t0 = s, t
                for e in (s["a"], s["b"]):
                    nodes[e]["segs"] = [x for x in nodes[e]["segs"] if x != j]
                for e in (t["a"], t["b"]):
                    nodes[e]["segs"] = [x for x in nodes[e]["segs"] if x != k]
                segments[j] = None
                segments[k] = merged
                nodes[merged["a"]]["segs"].append(k); nodes[merged["b"]]["segs"].append(k)
                done.append((nodes[n]["x"], nodes[n]["z"], la, la + lb, k, j, s0, t0, segs0))
                nodes[n]["segs"] = []
                changed += 1
                break
        if not changed:
            break
    # a joined piece the junctions now eat whole is worse than the stub: undo those joins, last first
    if done:
        res = _prefab_analyse(nodes, segments)
        bad = {k for k, r in res.items() if corners.span(r) < SPAN + 5.0} & {d[4] for d in done}
        for d in reversed([d for d in done if d[4] in bad]):
            x, z, la, lab, k, j, s0, t0, segs0 = d
            segments[j], segments[k] = s0, t0
            for e, segs in segs0.items():
                nodes[e]["segs"] = segs
        done = [d for d in done if d[4] not in bad]
        if bad:
            log(f"  {len(bad)} join(s) undone: the joined piece was eaten by its junctions")
    if done:
        log(f"  {len(done)} short motorway piece(s) at a junction joined to the next piece of the same "
            f"version: " + "; ".join(f"({d[0]:.0f},{d[1]:.0f}) {d[2]:.0f} m to {d[3]:.0f} m" for d in done[:40])
            + (" ..." if len(done) > 40 else ""))
    return done
