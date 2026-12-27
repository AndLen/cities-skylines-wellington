"""Where each tunnel's slope pieces go, and how deep the tunnel runs, so the game leaves the land alone.

The recipe comes from review/portals/portal_rules.md (276 builds measured in the game on
5 December 2026) and section 3 of review/game_rules/README.md:

- A Slope piece levels the land over its width, plus a band beside it, to the road plus an
  offset that runs from 12 m at its START node to 0 at its END node, on the smoothstep
  s(t) = 3t^2 - 2t^3 that the road itself follows between the nodes. So the levelled surface is
  y_start + 12 + (y_end - y_start - 12) s(t). When the road rises exactly 12 m from the start
  node to the end node, that surface is flat at the end node's height along the whole piece,
  and on land at or above that height the slope only digs its own cutting. Short slopes whose
  road rises much less than 12 m tilt the surface and throw it far past their ends: those are
  the spikes (25 to 30 m slopes behind a tunnel).
- A Tunnel piece raises the land to the road plus 5 m where it is lower (m_maxHeight 5).

So each portal is ONE slope segment, start node at the tunnel mouth (the deep end) and end node
at the open end, where the line is on the land. The mouth is 12 m (or more) under the open end's
road; the slope is 48 m or longer, 64 m by preference (96 m for rail). The land along the slope
must nowhere be lower than the levelled surface, or the slope fills it. Between the two mouths
the tunnel keeps TUNNEL_COVER under the land, dropping no faster than the piece's grade. A rail
line can't fall 12 m in a slope's length within its grade, so a rail slope falls only as far as
the grade allows (about 4 m in 96 m) and its open end is put where the land rises fast enough to
stay over the tilted surface. A tunnel too short to hold two full slopes and a tunnel piece
between them is built on the ground, in the cutting the ground piece levels.

Nothing moves sideways: the new ways follow the old lines point for point. The approach road
as far as each slope's open end becomes part of the slope, and where the open end falls inside
the real tunnel, the stretch from the real portal to it is built on the ground.
"""
import json
import math
import os

import numpy as np
from scipy.spatial import cKDTree

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# the real railway's height from LINZ's LiDAR, sampled every 2 m along each OSM way by
# scripts/structure.py (game heights); rail open ends are put on it where it is known. Its x
# and z are the true-scale map's; on another map (the 1.5x one) they are moved onto that map
# with netbuild.Frame.from_true. Heights need nothing, since no map scales them.
STRUCTURE = os.path.join(ROOT, "true scale", "Wellington structure.json")
REAL_NEAR = 6.0       # a structure sample this close to the line gives its real height (true-scale
                      # metres: on a bigger map the line and the samples are that much further apart)
REAL_MISS = 20.0      # extra open cost (x OPEN_COST) of an open end off the real track where it is known
REAL_MISS_PER = 5.0   # ...and this much more (x OPEN_COST) a metre it stands off the real track's height
REAL_MISS_FREE = 1.0  # beyond this, where the real track is known at the open end itself. The flat
                      # REAL_MISS alone let an open end on the Johnsonville Line north of Kaiwharawhara
                      # (true (-2809, 1187)) sit 6 m under its real track, 74 m out from the portal on
                      # 1.5x, and the track climbing from it cut 8 m into the land
_real = {}


def real_rail(frame=None):
    """(tree, heights) of the real railway outside tunnels, in the game coordinates of frame (the
    true-scale map when None), or (None, None)."""
    tag = None if frame is None or frame.is_true_scale() else (frame.lat, frame.lon, frame.scale)
    if tag not in _real:
        pts, hs = [], []
        try:
            d = json.load(open(STRUCTURE, encoding="utf-8"))
        except OSError:
            d = {"ways": []}
        for w in d["ways"]:
            if w.get("mode") != "rail":
                continue
            cls = [""] * len(w["x"])
            spans = w.get("classes") or []
            for k, (i0, c) in enumerate(spans):
                i1 = spans[k + 1][0] if k + 1 < len(spans) else len(cls)
                for i in range(i0, min(i1, len(cls))):
                    cls[i] = c
            for x, z, h, c in zip(w["x"], w["z"], w["surface"], cls):
                if c != "tunnel" and h is not None:
                    pts.append((x, z)); hs.append(h)
        if pts and tag is not None:
            P = np.array(pts, float)
            px, pz = frame.from_true(P[:, 0], P[:, 1])
            pts = list(zip(px.tolist(), pz.tolist()))
        _real[tag] = (cKDTree(np.array(pts)), np.array(hs)) if pts else (None, None)
    return _real[tag]


_tun = {}


def real_tunnels(frame=None):
    """(tree, road surface, ground over it, mode) of every sample structure.py classes as tunnel,
    in the game coordinates of frame, or Nones. The surface inside a tunnel is interpolated
    between the portals and is the least certain thing in structure.json, but its ground over a
    short underpass (the DEM there is the land over the road) tells a shallow underpass from a
    tunnel through a hill."""
    tag = None if frame is None or frame.is_true_scale() else (frame.lat, frame.lon, frame.scale)
    if tag not in _tun:
        pts, ss, gs, ms = [], [], [], []
        try:
            d = json.load(open(STRUCTURE, encoding="utf-8"))
        except OSError:
            d = {"ways": []}
        for w in d["ways"]:
            spans = w.get("classes") or []
            gr = w.get("ground") or [None] * len(w["x"])
            for k, (i0, c) in enumerate(spans):
                if c != "tunnel":
                    continue
                i1 = spans[k + 1][0] if k + 1 < len(spans) else len(w["x"])
                for i in range(i0, min(i1, len(w["x"]))):
                    if w["surface"][i] is None or gr[i] is None:
                        continue
                    pts.append((w["x"][i], w["z"][i])); ss.append(w["surface"][i]); gs.append(gr[i])
                    ms.append(w.get("mode") == "rail")
        if pts and tag is not None:
            P = np.array(pts, float)
            px, pz = frame.from_true(P[:, 0], P[:, 1])
            pts = list(zip(px.tolist(), pz.tolist()))
        _tun[tag] = ((cKDTree(np.array(pts)), np.array(ss), np.array(gs), np.array(ms, bool)) if pts
                     else (None, None, None, None))
    return _tun[tag]


_cuttings = {}


def real_cuttings(rail, frame=None):
    """A tree of the samples structure.py classes as cutting, on roads or on railways, in the
    game coordinates of frame, or None."""
    tag = (rail, None if frame is None or frame.is_true_scale() else (frame.lat, frame.lon, frame.scale))
    if tag not in _cuttings:
        pts = []
        try:
            d = json.load(open(STRUCTURE, encoding="utf-8"))
        except OSError:
            d = {"ways": []}
        for w in d["ways"]:
            if (w.get("mode") == "rail") != rail:
                continue
            spans = w.get("classes") or []
            for k, (i0, c) in enumerate(spans):
                if c != "cutting":
                    continue
                i1 = spans[k + 1][0] if k + 1 < len(spans) else len(w["x"])
                pts += [(w["x"][i], w["z"][i]) for i in range(i0, min(i1, len(w["x"])))]
        if pts and tag[1] is not None:
            P = np.array(pts, float)
            px, pz = frame.from_true(P[:, 0], P[:, 1])
            pts = list(zip(px.tolist(), pz.tolist()))
        _cuttings[tag] = cKDTree(np.array(pts)) if pts else None
    return _cuttings[tag]

# PORTAL_DEBUG="x,z" prints the best candidates for the portal there
DEBUG = tuple(float(v) for v in os.environ["PORTAL_DEBUG"].split(",")) if os.environ.get("PORTAL_DEBUG") else None

SLOPE_TOP = 12.0      # metres a slope levels the land over the road at its start node
SLOPE_RAISE = 0.75    # ...over its first quarter it only raises the land, to this much of that
                      # over the road (terrain_sim: NetSegment.TerrainUpdated)
BAND = 5.7            # the levelled plane reaches this far past a quad's blend edge on a city's
                      # detail-mapped ground (22.6 m in the Map Editor; the user plays in a city)
TUNNEL_TOP = 5.0      # a tunnel piece keeps the land at least this far over the road
TUNNEL_COVER = 8.0    # a tunnel stays this far under the land (5 m and the 16 m cells)
MID_MARGIN = 1.5     # and its nodes between the mouths this much more, since the piece between two
                     # nodes is checked on its curve and 16 m cells (compare_builds found 6.7 to 6.9 m
                     # of cover on pieces whose nodes were laid 8 m deep)
MID_FROM = 24.0     # ...from this far inside each mouth
GAP_COVER = TUNNEL_TOP + 0.5  # under an open gap between two real rail tunnels planned as one
SINK_MAX = 6.0        # a rail open end at most this far under the land on the line
OPEN_UNDER = 0.5      # the open end's road this far under the land
ROAD_SLOPES = (64.0, 80.0, 56.0, 48.0, 96.0)   # slope lengths tried, the first preferred
ROAD_DROPS = (12.0, 10.5, 9.0, 7.5, 6.0, 4.5, 3.0)  # how far a road slope may fall (more if the
                      # cover needs it); in 1.5 m steps, so a mouth goes only as deep as it must
ROAD_STEEP_COST = 8.0 # a metre a road slope falls beyond its kind's grade over its length: the
                      # Terrace Tunnel's southern mouth fell 9 m in 48 m (18.7% on a motorway held
                      # to 9%) where 6 m in 64 m leaves the land as alone (terrain_sim, 11 December)
SHALLOW_COVER = 6.0   # a road tunnel with less real ground than this over it all along
                      # (structure.json) is an underpass the game's pieces can't copy: built on
                      # the ground where nothing crosses it
RAIL_SLOPES = (96.0, 112.0, 80.0, 64.0, 48.0, 128.0)
RAIL_DROP_GRADE = None  # a rail slope falls at most this grade (None: the rail kind's grade)
RAIL_FALLS = (1.0, 0.75, 0.5, 0.25)  # ...all of that, or these shares of it, so a rail mouth goes
                      # only as deep as it needs (two Johnsonville Line and Main Trunk mouths on
                      # true scale now fall 1.0 and 1.4 m, not 1.9, and cut 0.4 to 0.9 m less)
MAX_SLOPE_TURN = 30.0 # degrees a slope (one segment) may turn, as netbuild's MAX_TURN
AVG_REACH = 50.0     # the land is averaged this far either way for an open end on a bank
APPROACH_LOOK = 120.0# how far along the approach beyond an open end its trench is checked
ENV_REACH = 300.0    # how far into the tunnel the cover is checked when placing a mouth
T_MIN = 24.0         # shortest tunnel piece between two mouths
T_MIN_RAIL = 28.0    # for rail: the game cuts 12 m back at each end of a rail piece (m_minCornerOffset),
                     # so a 25 m tunnel piece between two slopes kept 1 m of track (check_net's short)
APPROACH_MAX = 250.0  # how far back along the approach road the open end may go
STUB_SPARE = 4.0      # nor stop so close to the junction at the approach's far end that its cuts
                      # (far_cut, times FAR_MARGIN) leave less than this of the stub between them and
                      # the open end
FAR_MARGIN = 1.25     # far_cut is a straight-piece estimate, and a curving ramp is cut further: on
                      # 1.2x primary at Ngauranga (1243, 7935) it gave 42.4 m where check_net's
                      # corner rule cut 46.9 m and ate a 47.9 m HighwayRamp stub
FAR_LOOK = 10.0       # far_cut takes each road's direction this far from the node
FAR_STRAIGHT = 150.0  # a road leaving at this angle or more to the approach carries straight on
STUB_STEEP = 0.25     # the stub rule never leaves a road slope steeper than this (the game's own limit,
                      # check_net's toosteep) where a plan it ruled out stays within it: on true scale
                      # secondary to residential the Oneway Road tunnel at (8362, 4391), whose far
                      # junction 206 m out was reckoned to cut 92.5 m, was left 16.8 m in 48 m (35%)
INWARD_MAX = 0.0      # how far into the real tunnel the open end may go (the stretch to it would be
                      # built level on the ground, and drags the portal's junction or bridge up)
OUTWARD_MOUTH = 72.0  # how far outside the real portal the mouth may be: a tunnel a little longer
                      # than the real one puts its slopes on the approach, which digs far less
                      # than dropping 12 m inside a short tunnel
JOIN_GAP = 100.0      # two tunnels on one line closer than this (open, with no junction between)
JOIN_NOTCH = 6.0      # ...and the land between them no lower than this under the land at their
                      # facing portals are planned as one tunnel
STEP = 2.0            # metres between samples along a tunnel and its approaches
U_STEP = 4.0          # metres between the open ends tried
CLIP_DEPTH = 15.0     # a tunnel cut off by the map edge ends this far under the ground
SEA_MIN = 42.0        # no open end below this, so the sea can't run into a cutting
SIDE = 6.0            # the land is read this far beyond the piece's edges too
# costs, in "metres of moving the mouth from the real portal"
FILL_COST = 40.0      # a metre of land the slope would fill (heap) at its worst
FILL_FREE = 1.0       # fill up to this is left alone (the open end may sit 1 m under the land)
SIDE_FILL_COST = 4.0  # a metre of it beside the piece on the low side
STEEP_COST = 3.0     # a metre a rail mouth has to go lower than its grade allows, for cover
STEEP_MAX = 0.11      # ... and a rail slope that ends up steeper than this all told (the steepest
STEEP_OVER_COST = 1000.0  # the build already has) costs this much a metre over it, so a short
                      # slope pushed down for cover gives way to a longer one
CUT_COST = 6.0        # a metre of cutting deeper than CUT_FREE at the mouth (3 until 6 December
                      # 2026, which let mouths go deep into rising land: craters of 10 to 19 m)
CUT_FREE = 8.0
MOVE_OUT_COST = 1.0   # a metre the mouth moves out from the real portal (a longer tunnel, which
                      # leaves the land alone, not a cutting where the real tunnel is)
MOVE_COST = 2.0       # a metre the mouth moves from the real portal
CN_DEEP, CN_RAISE = 10.0, 2.0   # check_net's SLOPE_DEEP and SLOPE_RAISE
CN_COST = 40.0        # a metre past them
CN_SPARE = 3.0        # check_net's SLOPE_SPARE: a steep slope whose mouth could be this much higher
                      # and still pass its test dives deeper than the game needs
CN_MARGIN = 0.5      # kept this far inside them (the built curve is not exactly the planned one)
CN_SPARE_MARGIN = 1.0 # and this far inside the spare-dive test, which check_net reads on the built
                      # curve against the lowest land across the slope: a 10.5 m drop on 1.2x tertiary
                      # at (-3995, 193) planned 0.4 m inside it was counted (22%, where 9 m leaves 19%)
DIP_COST = 0.5      # a metre a road's slope falls (a 12 m dip where 6 m keeps the cover is a slot)
TROUGH_COST = 1.0   # a metre of a road slope's trough, at full depth, outside the real tunnel
                      # where the real road is not in a cutting
LEN_COST = 0.15       # a metre of slope length away from the preferred one
RISE_COST = 2.0       # a rail slope level (once) or rising into the hill (twice) rather than falling
OPEN_COST = 2.0       # an open end raised halfway (once) or all the way (twice) to the line's land


def smooth(t):
    return 3 * t * t - 2 * t * t * t


def _cut(P, s, a, b):
    """The part of polyline P (arc positions s) between arc positions a < b."""
    a, b = max(a, 0.0), min(b, s[-1])
    inside = (s > a + 1e-6) & (s < b - 1e-6)
    pa = (float(np.interp(a, s, P[:, 0])), float(np.interp(a, s, P[:, 1])))
    pb = (float(np.interp(b, s, P[:, 0])), float(np.interp(b, s, P[:, 1])))
    return [pa] + [tuple(map(float, p)) for p in P[inside]] + [pb]


def _len(pts):
    P = np.asarray(pts, float)
    return np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])


def _trim_real(w, keep):
    """Carry way w's real structure (realstruct.annotate's "real") over to the part of it that
    is left, the old arcs keep[0] to keep[1]. Left as it was, the trimmed way's arcs no longer
    fitted and realstruct dropped all of it, so the rest of the line (up to a kilometre of the
    Johnsonville line beyond a portal) was built from the lowest ground within 12 m instead of
    its real track. Only for track: a road approach is often a ramp separate.py has moved off its
    real line, whose real surface (matched from the carriageway beside it) sank the Johnsonville
    off-ramp 5 m into the hill at (-785, 5623) once it was kept."""
    r = w.get("real")
    if r is None:
        return
    if w.get("kind") != "Train Track":
        w.pop("real", None)
        return
    sv, cls, surf, _ = r
    m = (sv >= keep[0] - 1e-6) & (sv <= keep[1] + 1e-6)
    if m.sum() < 2:
        w.pop("real", None)
        return
    w["real"] = (sv[m] - keep[0], cls[m], surf[m], float(_len(w["pts"])[-1]))


def plan(ways, key, runs, ground, kinds, half_width, also_cross=(), log=print, frame=None):
    """ways: the build's ways (changed in place: replaced ones become None, new ones are added).
    runs: the tunnel runs, as netbuild's groups("tunnel") gives them. ground(x, z): the land.
    half_width(kind): the piece's half width. also_cross: the other file's lines. frame: the
    map's netbuild.Frame, to find the real railway on it (the true-scale map when None).
    Returns what was done at each portal."""
    report = []
    real_near = REAL_NEAR * (frame.scale if frame is not None else 1.0)

    def uses_now():
        u = {}
        for w in ways:
            if w is None:
                continue
            for p in set(key(p) for p in w["pts"]):
                u[p] = u.get(p, 0) + 1
        return u

    def approach(p, run_ids, uses):
        """The line leading away from portal point p, as far as the next junction or
        APPROACH_MAX: its points from p outward, and the ways it uses as (index, way runs away
        from p, arc length of the way taken)."""
        pts, used = [p], []
        here, came = p, set(run_ids)
        while True:
            if uses.get(key(here), 0) != 2:
                break
            nxt = [j for j, w in enumerate(ways) if w is not None and j not in came
                   and key(here) in (key(w["pts"][0]), key(w["pts"][-1]))]
            if len(nxt) != 1:
                break
            j = nxt[0]
            w = ways[j]
            if w["tunnel"] or w["bridge"] or w.get("rbt") or w.get("role"):
                break
            away = key(w["pts"][0]) == key(here)
            wp = list(w["pts"]) if away else list(w["pts"])[::-1]
            took = [wp[0]]
            stop = False
            for i in range(1, len(wp)):
                took.append(wp[i])
                if i < len(wp) - 1 and uses.get(key(wp[i]), 0) > 1:
                    stop = True          # a junction partway along the way
                    break
            pts += took[1:]
            used.append((j, away, _len(took)[-1]))
            came.add(j)
            here = wp[-1]
            if stop or len(took) < len(wp) or _len(pts)[-1] > APPROACH_MAX:
                break
        P = np.array(pts, float)
        s = _len(P)
        if s[-1] > APPROACH_MAX:
            P = np.array(_cut(P, s, 0.0, APPROACH_MAX))
        return P, used

    def far_cut(A, used, skip, hw_mine):
        """How far back the junction at the far end of approach A (points from the portal out;
        used, approach()'s ways) cuts the approach, by the game's corner rule for straight pieces
        (corners.straight_cut): from the angle between the approach and each other road leaving
        the node, and the two half widths. 0 where nothing else meets it or the other roads
        carry straight on (FAR_STRAIGHT degrees or more from the approach)."""
        import corners
        if len(A) < 2:
            return 0.0
        node = tuple(A[-1])
        k = key(node)
        def leaving(P):
            # the direction a polyline leaves its first point, taken FAR_LOOK metres along
            s_ = _len(P)
            if s_[-1] < 1e-6:
                return None
            u = min(FAR_LOOK, float(s_[-1]))
            q_ = np.array([np.interp(u, s_, P[:, 0]), np.interp(u, s_, P[:, 1])])
            d = q_ - P[0]
            n = float(np.hypot(*d))
            return d / n if n > 1e-9 else None
        mine = leaving(np.asarray(A, float)[::-1])
        if mine is None:
            return 0.0
        own = {j for j, _, _ in used} | set(skip)
        legs = []
        for j, w in enumerate(ways):
            if w is None:
                continue
            P = np.asarray(w["pts"], float)
            for i, p in enumerate(w["pts"]):
                if key(p) != k:
                    continue
                if j in own:
                    # the approach's own way carrying on past a junction partway along it
                    if used and j == used[-1][0] and 0 < i < len(P) - 1:
                        away = used[-1][1]
                        legs.append((leaving(P[i:] if away else P[:i + 1][::-1]), w["kind"]))
                    continue
                if i < len(P) - 1:
                    legs.append((leaving(P[i:]), w["kind"]))
                if i > 0:
                    legs.append((leaving(P[:i + 1][::-1]), w["kind"]))
        cut = 0.0
        for d, kd in legs:
            if d is None:
                continue
            th = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(mine, d))))))
            if th >= FAR_STRAIGHT:
                continue
            cut = max(cut, corners.straight_cut(hw_mine, half_width(kd), min(th, 90.0)))
        return cut

    def crossed(T, skip):
        """Whether any other line (of this file or the other one) crosses polyline T in plan."""
        lines = [w["pts"] for j, w in enumerate(ways) if w is not None and j not in skip] + list(also_cross)
        lo, hi = T.min(axis=0) - 1, T.max(axis=0) + 1
        p0_, p1_ = T[:-1][:, None, :], T[1:][:, None, :]
        for o in lines:
            O = np.asarray(o, float)
            if len(O) < 2 or (O.max(axis=0) < lo).any() or (O.min(axis=0) > hi).any():
                continue
            q0_, q1_ = O[:-1][None, :, :], O[1:][None, :, :]
            r, s = p1_ - p0_, q1_ - q0_
            den = r[..., 0] * s[..., 1] - r[..., 1] * s[..., 0]
            qp = q0_ - p0_
            with np.errstate(divide="ignore", invalid="ignore"):
                t = (qp[..., 0] * s[..., 1] - qp[..., 1] * s[..., 0]) / den
                u = (qp[..., 0] * r[..., 1] - qp[..., 1] * r[..., 0]) / den
            if ((np.abs(den) > 1e-9) & (t > 0.02) & (t < 0.98) & (u > 0.0) & (u < 1.0)).any():
                return True
        return False

    # Two tunnels on one line with only a short open stretch between them (the Johnsonville line
    # at x -2975, a 60 m notch between two hills) can't each have a full slope at the facing
    # portals: the slopes meet in the notch and dig a sunken box with a portal at each end. The
    # pair is planned as one tunnel through the notch instead, which keeps its cover by running
    # deeper there, so the notch is left as it is and the two facing portals go.
    def run_end(run, last):
        wi, rev = run[-1] if last else run[0]
        P_ = ways[wi]["pts"]
        return tuple(P_[0] if rev == last else P_[-1])

    def flip(run):
        return [(wi, not rev) for wi, rev in reversed(run)]

    runs = [list(r) for r in runs]
    uses0 = uses_now()
    joined_note = {}
    for ia in range(len(runs)):
        for last in (True, False):
            ra = runs[ia]
            if ra is None or any(ways[wi] is None for wi, _ in ra):
                continue
            kind_a = ways[ra[0][0]]["kind"]
            if any(ways[wi]["kind"] != kind_a for wi, _ in ra):
                continue
            ids_a = [wi for wi, _ in ra]
            p = run_end(ra, last)
            P_, used = approach(p, ids_a, uses0)
            gap = _len(P_)[-1]
            if not used or gap > JOIN_GAP or gap < 1.0:
                continue
            here = tuple(P_[-1])
            ib = next((k for k, rb in enumerate(runs) if k != ia and rb is not None
                       and key(here) in (key(run_end(rb, True)), key(run_end(rb, False)))), None)
            if ib is None:
                continue
            rb = runs[ib]
            if any(ways[wi]["kind"] != kind_a for wi, _ in rb) or any(ways[j]["kind"] != kind_a for j, _, _ in used):
                continue
            # every gap way taken whole, and the gap a notch in the land, not a valley
            whole = sum(wl for _, _, wl in used)
            if abs(whole - gap) > 1.0:
                continue
            gg = ground(P_[:, 0], P_[:, 1])
            ends_land = min(float(ground(*np.array([p]).T)[0]), float(ground(*np.array([here]).T)[0]))
            if float(gg.min()) < ends_land - JOIN_NOTCH:
                continue
            a_part = ra if last else flip(ra)
            gap_part = [(j, not away) for j, away, _ in used]
            b_part = rb if key(run_end(rb, False)) == key(here) else flip(rb)
            runs[ia] = a_part + gap_part + b_part
            runs[ib] = None
            joined_note[id(runs[ia])] = gap
    runs = [r for r in runs if r is not None]

    for run in runs:
        if any(ways[wi] is None for wi, _ in run):
            continue
        first = ways[run[0][0]]
        if id(run) in joined_note:
            log(f"  two tunnels at ({first['pts'][0][0]:.0f}, {first['pts'][0][1]:.0f}) "
                f"{joined_note[id(run)]:.0f} m apart planned as one")
        kind = first["kind"]
        if any(ways[wi]["kind"] != kind for wi, _ in run):
            log(f"  tunnel at ({first['pts'][0][0]:.0f}, {first['pts'][0][1]:.0f}) changes piece inside; left as before")
            continue
        grade = kinds[kind]["grade"]
        rail = kind == "Train Track"
        hw = half_width(kind)
        pts = []
        for wi, rev in run:
            wp = ways[wi]["pts"][::-1] if rev else ways[wi]["pts"]
            pts.extend(wp if not pts else wp[1:])
        T = np.array(pts, float)
        L = _len(T)[-1]
        c0 = ways[run[0][0]]["clip_end" if run[0][1] else "clip_start"]
        c1 = ways[run[-1][0]]["clip_start" if run[-1][1] else "clip_end"]
        uses = uses_now()
        ids = [wi for wi, _ in run]
        A0, used0 = (np.zeros((1, 2)) + T[0], []) if c0 else approach(tuple(T[0]), ids, uses)
        A1, used1 = (np.zeros((1, 2)) + T[-1], []) if c1 else approach(tuple(T[-1]), ids, uses)
        a0, a1 = _len(A0)[-1], _len(A1)[-1]
        on_bridge = lambda p: any(w is not None and w["bridge"] and key(p) in (key(w["pts"][0]), key(w["pts"][-1]))
                                  for w in ways)
        bridged = {0: (not c0) and on_bridge(tuple(T[0])), 1: (not c1) and on_bridge(tuple(T[-1]))}
        # the whole line, from the far end of approach 0 through the tunnel to the far end of approach 1
        full = np.vstack([A0[::-1][:-1], T, A1[1:]])
        sf = _len(full)
        keep = np.concatenate([[True], np.diff(sf) > 1e-6])
        full, sf = full[keep], sf[keep]
        q = np.arange(0.0, sf[-1] + 1e-6, STEP)
        if q[-1] < sf[-1]:
            q = np.append(q, sf[-1])
        X, Z = np.interp(q, sf, full[:, 0]), np.interp(q, sf, full[:, 1])
        dX, dZ = np.gradient(X), np.gradient(Z)
        n = np.hypot(dX, dZ) + 1e-9
        nx, nz = -dZ / n, dX / n
        # total turning along the line, degrees, as a function of q (from the line's own
        # corners, not the 2 m resampling)
        hd = np.unwrap(np.arctan2(np.diff(full[:, 1]), np.diff(full[:, 0])))
        tc = np.concatenate([[0.0], np.cumsum(np.abs(np.diff(hd)))]) * 180 / math.pi
        Turn = np.interp(q, sf[:-1], tc) if len(tc) > 1 else np.zeros(len(q))
        Gc = ground(X, Z)
        Gw = np.min([ground(X + k * hw * nx, Z + k * hw * nz) for k in (-1.0, -0.5, 0.5, 1.0)] + [Gc], axis=0)
        # the land a tunnel's cover is judged by: the lower of that and the 16 m cell the point is in,
        # as compare_builds.py reads it (a cell's corner value, not the slope between cells)
        Gv = np.minimum(Gw, ground(np.round(X / 16.0) * 16.0, np.round(Z / 16.0) * 16.0))
        Gs = np.min([ground(X + k * (hw + SIDE) * nx, Z + k * (hw + SIDE) * nz) for k in (-1.0, 1.0)] + [Gw], axis=0)
        # the highest land the slope's band reaches, which sets how deep its cutting is
        Gh = np.max([ground(X + k * (hw + SIDE) * nx, Z + k * (hw + SIDE) * nz) for k in (-1.0, 1.0)] + [Gc], axis=0)
        follow = grade >= 0.10
        # where the build would put a ground node: the land for streets, the lowest land within
        # 12 m for the rest (netbuild's node targets)
        low = Gc if follow else np.min([ground(X + dx, Z + dz) for dx, dz in ((0, 0), (12, 0), (-12, 0), (0, 12), (0, -12))], axis=0)
        Yopen = low - OPEN_UNDER
        nwin = max(1, int(AVG_REACH / STEP))
        pad = np.pad(low, nwin, mode="edge")
        Yreal = np.full(len(q), np.nan)
        if rail:
            tree, hs = real_rail(frame)
            if tree is not None:
                dist, idx = tree.query(np.c_[X, Z])
                Yreal = np.where(dist <= real_near, hs[np.minimum(idx, len(hs) - 1)], np.nan)
        # where the real line runs in a cutting (structure.json), a portal's trough is real
        ctree = real_cuttings(rail, frame)
        Cut = (ctree.query(np.c_[X, Z])[0] <= real_near).astype(float) if ctree is not None else np.zeros(len(q))
        Yavg = np.convolve(pad, np.ones(2 * nwin + 1) / (2 * nwin + 1), mode="same")[nwin:-nwin] - OPEN_UNDER
        G_at = lambda arr, u: float(np.interp(u, q, arr))

        def land_curve(qa, qb, tt):
            """The land along the one segment netbuild lays from arc position qa to qb (a
            quadratic through the line's midpoint between them), at curve parameters tt: in the
            middle, the lowest across the piece, the lowest and the highest SIDE beyond its edges."""
            A = np.array([G_at(X, qa), G_at(Z, qa)])
            B = np.array([G_at(X, qb), G_at(Z, qb)])
            qm = (qa + qb) / 2
            C = 2 * np.array([G_at(X, qm), G_at(Z, qm)]) - (A + B) / 2
            # netbuild then sets the control point where the line's directions at the two ends
            # meet, which puts the curve's middle (and the game's levelling, which goes by the
            # curve's parameter) towards the straighter end
            sg_ = 1.0 if qb > qa else -1.0
            ta_ = np.array([G_at(dX, qa), G_at(dZ, qa)]) * sg_
            tb_ = -np.array([G_at(dX, qb), G_at(dZ, qb)]) * sg_
            ta_ /= np.hypot(*ta_) or 1.0
            tb_ /= np.hypot(*tb_) or 1.0
            r_ = B - A
            chord = float(np.hypot(*r_))
            den = ta_[0] * (-tb_[1]) - ta_[1] * (-tb_[0])
            if abs(den) >= 1e-3:
                sa_ = (r_[0] * (-tb_[1]) - r_[1] * (-tb_[0])) / den
                sb_ = (ta_[0] * r_[1] - ta_[1] * r_[0]) / den
                if 0.05 * chord < sa_ < 1.2 * chord and 0.05 * chord < sb_ < 1.2 * chord:
                    C = A + sa_ * ta_
            elif float(np.dot(ta_, r_)) > 0.99 * chord:
                C = (A + B) / 2
            u_ = np.asarray(tt, float)[:, None]
            Pp = (1 - u_) ** 2 * A + 2 * (1 - u_) * u_ * C + u_ ** 2 * B
            d_ = 2 * (1 - u_) * (C - A) + 2 * u_ * (B - C)
            d_ = d_ / (np.hypot(d_[:, 0], d_[:, 1])[:, None] + 1e-9)
            nx_, nz_ = -d_[:, 1], d_[:, 0]
            px_, pz_ = Pp[:, 0], Pp[:, 1]
            gc = ground(px_, pz_)
            gw = np.min([ground(px_ + k * hw * nx_, pz_ + k * hw * nz_) for k in (-1.0, -0.5, 0.5, 1.0)] + [gc], axis=0)
            far = [ground(px_ + k * (hw + SIDE) * nx_, pz_ + k * (hw + SIDE) * nz_) for k in (-1.0, 1.0)]
            return gc, gw, np.min(far + [gw], axis=0), np.max(far + [gc], axis=0)
        p0, p1 = a0, a0 + L                      # the real portals along q
        # the cover the tunnel keeps under Gv. Where two real rail tunnels are planned as one
        # across an open gap, the real track runs in the open there, in a cutting the 16 m
        # heightmap keeps: the tunnel needs only the game's TUNNEL_TOP under it, not the full
        # TUNNEL_COVER, which sagged the Johnsonville line 11 m under its real track between
        # tunnels 1 and 2 at Kaiwharawhara and, the grade holding the rest to the sag, sank
        # both mouths deeper than needed (C193, C194 on true scale; the scars and long tunnel
        # at the same place on 1.2x and 1.5x)
        Dv = np.full(len(q), TUNNEL_COVER)
        if rail and id(run) in joined_note:
            Dv[(q > p0) & (q < p1) & np.isfinite(Yreal)] = GAP_COVER
        if rail:
            drop_grade = RAIL_DROP_GRADE if RAIL_DROP_GRADE is not None else grade
        else:
            drop_grade = None
        lengths = RAIL_SLOPES if rail else ROAD_SLOPES

        def end_plan(end, other=None, t_min=T_MIN, share_out=True):
            """The best (cost, mouth q, mouth y, open q, open y, slope length, fill, cut, thin)
            for one real portal."""
            sp, sgn, avail = (p0, 1.0, a0) if end == 0 else (p1, -1.0, a1)
            # (the approach ends at a node, not where APPROACH_MAX cut it)
            at_node = avail < APPROACH_MAX - 1e-6
            # how much of the approach the junction there takes back (far_cut)
            fcut = far_cut(A0 if end == 0 else A1, used0 if end == 0 else used1, ids, hw) if at_node else 0.0
            # the margin and spare only for a ramp, whose curve takes it further into the cut
            # than far_cut's straight-piece estimate: on a street they ruled out a 12 m stub the
            # build kept cleanly at the Northland tunnel's western mouth (true scale residential,
            # (-5424, -1929)), and the shallower mouth left a street 14.8 m over its slope's band
            ramp_ = "Ramp" in kind
            stub_need = (FAR_MARGIN * fcut + STUB_SPARE) if ramp_ else fcut
            if at_node and drop_grade is None and os.environ.get("PORTAL_FARCUT"):
                log(f"    portal at ({G_at(X, sp):.0f}, {G_at(Z, sp):.0f}): the junction {avail:.0f} m out "
                    f"cuts the approach back {fcut:.1f} m")
            # how far in the mouth may go: half the tunnel, less half the shortest tunnel piece,
            # or all of it less that piece when the other end is cut off by the map edge
            other_clipped = c1 if end == 0 else c0
            u_max = (L - t_min) if other_clipped else (L - t_min) / 2.0
            # how far out the mouth may go: OUTWARD_MOUTH for the two mouths together, since
            # what matters is how much longer the built tunnel is than the real one. The Gracefield
            # Road loop's mouths went 58 and 23 m out, 118 m of tunnel for a 38 m underpass
            out_max = OUTWARD_MOUTH
            if other is not None and share_out:
                other_out = (other[0] - p1) if end == 0 else (p0 - other[0])
                # (less one step of the open ends tried, for the curves measuring a little longer)
                out_max = max(0.0, OUTWARD_MOUTH - U_STEP - max(0.0, other_out))
            seen = []
            best = None
            best_any = None     # the best with the stub rule left out
            # a road falls the full 12 m, or less where the land rises fast enough to stay over
            # the tilted surface that leaves (a steep face, where the full 12 m digs a deep
            # crater behind the mouth), or where the tunnel needs less to keep its cover (a
            # shallow underpass); the mouth goes down further if the cover needs it. A rail
            # line falls as far as its grade allows, or runs level, or rises into the hill at
            # its grade, which leaves the least cutting on a steep face
            # A rail line also falls part of what its grade allows (RAIL_FALLS), so a mouth goes
            # only as deep as it needs: di is how far short of the full fall it stops, in falls
            options = [(Ls, d, di) for Ls in lengths for di, d in (
                enumerate(ROAD_DROPS) if drop_grade is None else
                [(1.0 - k, k * min(SLOPE_TOP, drop_grade * Ls)) for k in RAIL_FALLS]
                + [(1.0, 0.0), (2.0, -min(SLOPE_TOP, drop_grade * Ls))])]
            # the open end where the build would put a ground node there, or (where the land
            # falls across the line) up to the land on the line itself, which cuts less
            # or, for a line held to a gentle grade, where it runs anyway: across a gully on
            # a bank, about the average of the land along it
            opens = [(Yopen, 0.0)] if follow else [(Yopen, 0.0), ((Yopen + Gc - OPEN_UNDER) / 2, 1.0),
                                                   (Gc - OPEN_UNDER, 2.0), (Yavg, 1.0)]
            if rail and np.isfinite(Yreal).any():
                # the real track, where the LiDAR knows it; the other choices only where it doesn't
                opens = [(Yreal, 0.0)] + [(y_, oc + REAL_MISS) for y_, oc in opens]
            inward = INWARD_MAX
            if bridged[end]:
                # the line comes off a bridge or viaduct straight into the hill: the open end
                # stays at the real portal, at the height the bridge's end is planned at (the
                # land there), so the bridge keeps its heights
                opens, inward = [(Gc, 0.0)], 0.0
            if os.environ.get("PORTAL_FORCE") and DEBUG is not None \
                    and math.hypot(G_at(X, sp) - DEBUG[0], G_at(Z, sp) - DEBUG[1]) < 30:
                fd_, fu_, fl_ = (float(v) for v in os.environ["PORTAL_FORCE"].split(","))
                options = [o for o in options if abs(o[1] - fd_) < 0.01 and (fl_ <= 0 or o[0] == fl_)]
                force_u = fu_
            else:
                force_u = None
            # (only where the real track is one of the choices: not off a bridge)
            real_open = any(o_[0] is Yreal for o_ in opens)
            for (Ls, drop, di), (Yo, oc) in ((o, y_) for o in options for y_ in opens):
                uS = -avail
                while uS <= inward + 1e-6:
                    uT = uS + Ls                    # the mouth, metres in from the real portal
                    if uT > u_max + 1e-6:
                        break
                    if force_u is not None and abs(uS - force_u) > U_STEP / 2:
                        uS += U_STEP
                        continue
                    # an open end just short of the approach's far node leaves a stub there that
                    # the junction's cuts eat (a 96 m slope on the Johnsonville off-ramp, true
                    # scale, left 16 m of HighwayRamp at (-796, 5642), where the ramp merges at
                    # a shallow angle and the junction cuts it back 15.9 m). A stub the junction
                    # cuts little of is kept (the Terrace Tunnel's southern mouth on 1.2x, 8 m)
                    stubbed = bool(at_node and drop_grade is None and 0.5 < avail + uS < stub_need)
                    if uT < -out_max:
                        uS += U_STEP
                        continue
                    qS, qT = sp + sgn * uS, sp + sgn * uT
                    # one segment can't follow a sharp bend: the build keeps every segment's
                    # turn under netbuild's MAX_TURN, or the curve cuts the corner and winds
                    if abs(G_at(Turn, qT) - G_at(Turn, qS)) > MAX_SLOPE_TURN:
                        uS += U_STEP
                        continue
                    yS = G_at(Yo, qS)
                    # the open end goes on the land: not sunk below the land on the line (the
                    # lowest land within 12 m can be a gully beside a line on a hillside)
                    if not np.isfinite(yS) or yS < SEA_MIN or (
                            Yo is not Yreal and yS < G_at(Gc, qS) - OPEN_UNDER - SINK_MAX):
                        uS += U_STEP
                        continue
                    yT = yS - drop
                    # an open end off the real track, where the track is known there, pays by how far
                    miss = 0.0
                    if Yo is not Yreal and real_open:
                        yr_ = G_at(Yreal, qS)
                        if np.isfinite(yr_):
                            miss = REAL_MISS_PER * max(0.0, abs(yS - yr_) - REAL_MISS_FREE)
                    # the tunnel inside the mouth must stay TUNNEL_COVER under the land, and it
                    # can fall no faster than its grade: the mouth goes down as far as that
                    # needs (looking up to ENV_REACH in, short of the far portal's own approach)
                    far = (p1 - 32.0) if end == 0 else (p0 + 32.0)
                    span = min(ENV_REACH, max(0.0, sgn * (far - qT)))
                    dd = np.arange(0.0, span + 1e-6, STEP)
                    thin = 0.0
                    if len(dd):
                        env = np.interp(qT + sgn * dd, q, Gv - Dv) + grade * dd
                        thin = max(0.0, yT - float(env.min()))
                    if other is not None:
                        # nor rise faster than its grade from the other mouth
                        thin = max(thin, yT - (other[1] + grade * abs(qT - other[0])))
                    yT -= thin
                    # The ground the game makes of the slope, from the mouth (t = 0) to the open
                    # end (t = 1), as terrain_sim.py has it: over the last three quarters it is
                    # levelled to yT + 12 + (yS - yT - 12) s(t), and that plane runs on BAND
                    # metres back towards the mouth; over the first quarter the land is only
                    # raised, to the road plus 0.75 of 12 m. With a road that rises less than 12 m
                    # the levelled surface climbs towards the mouth and stands up to about
                    # 0.84 (12 - drop) over the open end a quarter of the way along; the land on
                    # both sides of the piece must be that high, or the game heaps it up there.
                    uu = np.linspace(uT, uS, max(3, int(Ls / STEP) + 1))
                    t = (uT - uu) / Ls
                    dy = yS - yT
                    lvl = yT + SLOPE_TOP + (dy - SLOPE_TOP) * smooth(t)
                    q4 = yT + SLOPE_TOP + (dy - SLOPE_TOP) * smooth(0.25)
                    ext = q4 + (SLOPE_TOP - dy) * 1.125 * (0.25 - t)       # the plane carried back
                    lv = np.where(t >= 0.25, lvl, np.where((0.25 - t) * Ls <= BAND, ext, np.nan))
                    rs = np.where(t < 0.25, yT + dy * smooth(t) + SLOPE_RAISE * SLOPE_TOP, -np.inf)
                    top = np.where(np.isnan(lv), rs, lv)                   # what the land is brought up to
                    qq = sp + sgn * uu
                    # the land along the piece as the game lays it: one curve from the mouth to
                    # the open end through the line's midpoint, which cuts across a bend
                    # (netbuild later turns the ends of the curve to join its neighbours smoothly,
                    # so the land is taken as the lower of that and the line's own)
                    bc, bw, bs, bh = land_curve(qT, qS, t)
                    bc = np.minimum(bc, np.interp(qq, q, Gc))
                    bw = np.minimum(bw, np.interp(qq, q, Gw))
                    bs = np.minimum(bs, np.interp(qq, q, Gs))
                    bh = np.maximum(bh, np.interp(qq, q, Gh))
                    # the fill under the piece itself (for the real track, under its line: the
                    # lowest land across its width on a hillside is the bench it sits on), and
                    # beside it on both sides, above the open end's level (on land falling across
                    # the line the approach track fills the low side to that level itself)
                    fill = max(0.0, float(np.max(top - (bc if Yo is Yreal else bw))))
                    fill_side = max(0.0, float(np.max(top - np.maximum(bs, yS))))
                    cut = float(np.nanmax(np.where(np.isnan(lv), -np.inf, bh - lv)))
                    # the approach beyond the open end climbs to the land no faster than its
                    # grade: an open end sunk below the land beyond it puts the approach in a
                    # trench too
                    da = np.arange(0.0, APPROACH_LOOK + 1e-6, STEP)
                    qa = qS - sgn * da
                    oka = (qa >= 0) & (qa <= q[-1])
                    if oka.any():
                        cut = max(cut, float(np.max(np.interp(qa[oka], q, Gc) - (yS + grade * da[oka]))))
                    # a mouth pushed down steepens a rail slope past its grade
                    steep = thin if drop_grade is not None else 0.0
                    over = max(0.0, (yS - yT) - STEEP_MAX * Ls) if drop_grade is not None else 0.0
                    # a road's slope outside the real tunnel is a trough cut into the approach
                    # (beside Lake Street at Karori and Northland), unless the real road runs in
                    # a cutting there: metres of it at full depth
                    trough = 0.0
                    if drop_grade is None:
                        outside = uu < 0.0
                        if outside.any():
                            road = yT + dy * smooth(t)
                            depth = np.clip(bc - road, 0.0, None)
                            fake = outside & (np.interp(qq, q, Cut) < 0.5)
                            trough = float(np.sum(depth[fake]) * (Ls / max(len(uu) - 1, 1)) / SLOPE_TOP)
                    # check_net.py's own test of a slope (the same surface, on the land along the
                    # middle only, at most CN_RAISE over it, and the mouth CN_DEEP under it): a
                    # slope it would flag costs as much as a heap
                    cn = max(0.0, float(np.max(top - bc)) - CN_RAISE + CN_MARGIN) \
                        + max(0.0, CN_DEEP + CN_MARGIN - (float(bc[0]) - yT))
                    # and its test of a slope steeper than its kind's grade: the mouth must not be
                    # deeper than the game needs, that is, with the mouth CN_SPARE higher the
                    # slope would still pass (mouth CN_DEEP under the land, the levelled line at
                    # most CN_RAISE over it). A road falling the full 12 m in 48 m into a steep
                    # face, or a rail mouth pushed down where the land rises fast, dived 3 m or
                    # more further than it needs (Gracefield, the Johnsonville ramps). Roads only:
                    # a rail mouth's depth is set by its grade and the tunnel's cover, and this
                    # cost sank a Johnsonville line open end 8 m under its real track instead
                    if drop_grade is None and (yS - yT) > (grade + 0.001) * Ls:
                        y3 = yT + CN_SPARE
                        sm3 = smooth(t)
                        road3 = y3 + (yS - y3) * sm3
                        line3 = np.where(t >= 0.25, road3 + SLOPE_TOP * (1 - sm3), road3 + 0.75 * SLOPE_TOP)
                        # (with the levelled plane carried back BAND over the first quarter, as
                        # check_net's SLOPE_CARRY)
                        dy3 = yS - y3
                        ext3 = y3 + SLOPE_TOP + (dy3 - SLOPE_TOP) * smooth(0.25) + (SLOPE_TOP - dy3) * 1.125 * (0.25 - t)
                        line3 = np.where((t < 0.25) & ((0.25 - t) * Ls <= BAND), ext3, line3)
                        cover3, raised3 = float(bc[0]) - y3, float(np.max(line3 - bc))
                        cn += max(0.0, min(cover3 - CN_DEEP, CN_RAISE - raised3) + CN_SPARE_MARGIN)
                    cost = (FILL_COST * max(0.0, fill - FILL_FREE) + SIDE_FILL_COST * max(0.0, fill_side - FILL_FREE)
                            + CN_COST * cn
                            + STEEP_COST * steep + STEEP_OVER_COST * over
                            + CUT_COST * max(0.0, cut - CUT_FREE)
                            + (MOVE_COST if uT > 0 else MOVE_OUT_COST) * abs(uT) + LEN_COST * abs(Ls - lengths[0])
                            + (RISE_COST * di if drop_grade is not None else DIP_COST * (yS - yT))
                            + TROUGH_COST * trough + OPEN_COST * (oc + miss)
                            + (ROAD_STEEP_COST * max(0.0, (yS - yT) - grade * Ls) if drop_grade is None else 0.0))
                    if DEBUG is not None and math.hypot(G_at(X, sp) - DEBUG[0], G_at(Z, sp) - DEBUG[1]) < 30:
                        seen.append((round(cost, 1), Ls, round(drop, 1), oc, round(uS), round(uT), round(yS, 1),
                                     round(fill, 1), round(fill_side, 1), round(cut, 1), round(thin, 1), round(cn, 1),
                                     round(trough, 1), round(float(bc[0]) - yT, 1), round(float(np.max(top - bc)), 1)))
                    cand = (cost, qT, yT, qS, yS, Ls, fill, cut, thin, uT, uS)
                    if best_any is None or cost < best_any[0]:
                        best_any = cand
                    if not stubbed and (best is None or cost < best[0]):
                        best = cand
                    uS += U_STEP
            if seen:
                log(f"    candidates at ({G_at(X, sp):.0f}, {G_at(Z, sp):.0f}), avail {avail:.0f}, "
                    "(cost, length, drop, open, open in, mouth in, open y, fill, side fill, cut, thin, check_net, trough):")
                for c in sorted(seen)[:12]:
                    log(f"      {c}")
                log("    with the mouth inside the real portal:")
                for c in sorted(c for c in seen if c[5] > 0)[:8]:
                    log(f"      {c}")
                log("    the best for each drop:")
                for d_ in sorted(set(c[2] for c in seen)):
                    log(f"      {min(c for c in seen if c[2] == d_)}")
                b_ = min(seen)
                log("    at the best one's open end and length, each drop:")
                for c in sorted((c for c in seen if c[4] == b_[4] and c[1] == b_[1] and c[3] == b_[3]), key=lambda c: c[2]):
                    log(f"      {c}")
            steep_ = lambda b: (b[4] - b[2]) / b[5] > STUB_STEEP + 1e-9
            if best_any is not None and (best is None or (steep_(best) and not steep_(best_any))):
                if best is not None:
                    log(f"    portal at ({G_at(X, sp):.0f}, {G_at(Z, sp):.0f}): the stub rule's plan falls "
                        f"{best[4] - best[2]:.1f} m in {best[5]:.0f} m; a stub kept instead")
                best = best_any
            return best

        def plan_ends(t_min):
            plans = {}
            for end, clipped in ((0, c0), (1, c1)):
                if clipped:
                    qe = p0 if end == 0 else p1
                    plans[end] = dict(qT=qe, yT=G_at(Gw, qe) - CLIP_DEPTH, qS=None, yS=None, clipped=True)
                    continue
                plans[end] = None
            # each end planned, then again with the other end's mouth fixed, since the tunnel
            # between them climbs no faster than its grade
            for rnd in range(3):
                for end, clipped in ((0, c0), (1, c1)):
                    if clipped:
                        continue
                    o = plans[1 - end]
                    oth = None if (rnd == 0 or o is None) else (o["qT"], o["yT"])
                    b = end_plan(end, oth, t_min)
                    if b is None and oth is not None:
                        # nothing fits inside what the other mouth leaves of OUTWARD_MOUTH
                        b = end_plan(end, oth, t_min, share_out=False)
                    if b is None:
                        plans[end] = None
                        continue
                    cost, qT, yT, qS, yS, Ls, fill, cut, thin, uT, uS = b
                    plans[end] = dict(qT=qT, yT=yT, qS=qS, yS=yS, Ls=Ls, fill=fill, cut=cut, thin=thin,
                                      uT=uT, uS=uS, cost=cost, clipped=False)
            return plans

        # A road "tunnel" with only a few metres of real ground over it (structure.json) is an
        # underpass: under a plaza (Jervois Quay) or a runway's end (Moa Point Road). The game's
        # tunnel needs 5 m of cover and a slope dips 12 m to reach it, a slot in flat ground
        # the real road hasn't got. Where no line of the network passes over it, it goes on the
        # ground, as the real road nearly is. One that a line crosses keeps its tunnel, with
        # slopes that fall only as far as its cover needs.
        real_cover = None
        if not rail:
            tt, ss_, gg_, mm_ = real_tunnels(frame)
            inn = (q >= p0) & (q <= p1)
            if tt is not None and inn.any():
                d_, i_ = tt.query(np.c_[X[inn], Z[inn]])
                i_ = np.minimum(i_, len(ss_) - 1)
                ok_ = (d_ <= 2 * real_near) & ~mm_[i_]
                if ok_.sum() >= 0.5 * inn.sum():
                    real_cover = float(np.max(gg_[i_[ok_]] - ss_[i_[ok_]]))
        underpass = (real_cover is not None and real_cover < SHALLOW_COVER and not (c0 or c1)
                     and not crossed(T, set(ids)))
        tmin = T_MIN_RAIL if rail else T_MIN
        plans = plan_ends(tmin) if not underpass else {0: None, 1: None}
        meet = False
        if (plans[0] is None or plans[1] is None) and not underpass:
            # A tunnel too short for two full slopes and a tunnel piece: two full slopes meeting
            # at one deep node, 12 m or more under the lower open end (the recipe's
            # w1_rail_jv_twoslopes, 90 m slopes, raised nothing of its own). Not two short ones.
            plans = plan_ends(0.0)
            if plans[0] is not None and plans[1] is not None and not (c0 or c1) \
                    and abs(plans[1]["qT"] - plans[0]["qT"]) < tmin:
                qm = (plans[0]["qT"] + plans[1]["qT"]) / 2
                ym = min(plans[0]["yT"], plans[1]["yT"])
                for e in (0, 1):
                    plans[e].update(qT=qm, yT=ym, uT=(qm - p0) if e == 0 else (p1 - qm),
                                    Ls=abs(qm - plans[e]["qS"]))
                meet = True
        name = first.get("name") or f'osm {first.get("osm")}'
        x0_, z0_ = float(T[0][0]), float(T[0][1])
        base = {k: v for k, v in first.items() if k not in ("pts", "clip_start", "clip_end", "tplan", "role")}
        new = []

        def snap(qq):
            # an open end within half a metre of a point of the line goes to that point, so it
            # joins a junction there exactly
            k = int(np.argmin(np.abs(sf - qq)))
            return float(sf[k]) if abs(sf[k] - qq) < 0.5 else float(qq)

        def mk(a, b, role, f, clip_a=False, clip_b=False, deep=None, tunnel=True):
            P = _cut(full, sf, a, b)
            w = dict(base, pts=P, tunnel=tunnel, bridge=False, role=role, clip_start=clip_a, clip_end=clip_b)
            if not tunnel:
                w["layer"] = 0
            w["tplan_q"] = (a, b)
            w["tplan_f"] = f
            if deep is not None:
                w["deep_end"] = deep
            return w

        def finish():
            flip = run[0][1]
            for w in new:
                a, b = w.pop("tplan_q")
                f = w.pop("tplan_f")
                if flip:
                    w["pts"] = w["pts"][::-1]
                    w["clip_start"], w["clip_end"] = w["clip_end"], w["clip_start"]
                    if "deep_end" in w:
                        w["deep_end"] = "start" if w["deep_end"] == "end" else "end"
                    w["tplan"] = (lambda sv, a=a, b=b, f=f: f(b - sv))
                else:
                    w["tplan"] = (lambda sv, a=a, f=f: f(a + sv))
            for wi, _ in run:
                ways[wi] = None

        lin = lambda a, b, ya, yb: (lambda qa: ya + (yb - ya) * (qa - a) / max(b - a, 1e-6))
        too_short = plans[0] is None or plans[1] is None or (plans[1]["qT"] - plans[0]["qT"] < tmin and not meet)
        if too_short and crossed(T, set(ids)):
            # something passes over it (a motorway over a ramp's underpass): on the ground it
            # would be lifted onto a bridge, so the tunnel stays as the build had it
            report.append(dict(name=name, kind=kind, ok=False, x=x0_, z=z0_, L=L))
            log(f"  tunnel {name} ({kind}) at ({x0_:.0f}, {z0_:.0f}), {L:.0f} m: too short for a slope at each "
                f"end and has a line over it; left as before")
            continue
        if too_short:
            # too short for two slopes and a tunnel piece: on the ground, in the cutting the
            # ground piece levels, on a straight line between the land at the two real portals
            new.append(mk(p0, p1, "cutting", lin(p0, p1, G_at(Yopen, p0), G_at(Yopen, p1)),
                          clip_a=c0, clip_b=c1, tunnel=False))
            finish()
            ways.extend(new)
            report.append(dict(name=name, kind=kind, ok=False, ground=True, x=x0_, z=z0_, L=L))
            if underpass:
                log(f"  tunnel {name} ({kind}) at ({x0_:.0f}, {z0_:.0f}), {L:.0f} m: an underpass with "
                    f"{real_cover:.1f} m of real ground over it at most and nothing crossing; built on the ground")
            else:
                log(f"  tunnel {name} ({kind}) at ({x0_:.0f}, {z0_:.0f}), {L:.0f} m: too short for a slope at each "
                    f"end and a tunnel piece between; built on the ground in a cutting")
            continue

        qT0, qT1 = plans[0]["qT"], plans[1]["qT"]
        # the tunnel between the mouths: under the land by TUNNEL_COVER, no higher than either
        # mouth's road plus the grade, and no steeper than the grade
        mid_ = (q > qT0) & (q < qT1)
        # (the margin only where the tunnel is MID_FROM clear of both mouths, so a short tunnel's
        # mouths aren't pushed down by it)
        far_ = np.minimum(q - qT0, qT1 - q) >= MID_FROM
        cap = np.where(mid_, Gv - Dv - np.where(far_ & (Dv == TUNNEL_COVER), MID_MARGIN, 0.0), np.inf)
        j0, j1 = int(np.argmin(np.abs(q - qT0))), int(np.argmin(np.abs(q - qT1)))
        cap[j0] = min(cap[j0], plans[0]["yT"])
        cap[j1] = min(cap[j1], plans[1]["yT"])
        y = cap.copy()
        rng = range(j0, j1 + 1)
        for _ in range(2):
            for i in range(j0 + 1, j1 + 1):
                y[i] = min(y[i], y[i - 1] + grade * (q[i] - q[i - 1]))
            for i in range(j1 - 1, j0 - 1, -1):
                y[i] = min(y[i], y[i + 1] + grade * (q[i + 1] - q[i]))
        if os.environ.get("PORTAL_LOWER"):
            for e_, j_ in ((0, j0), (1, j1)):
                if not plans[e_]["clipped"] and y[j_] < plans[e_]["yT"] - 0.05:
                    k_ = int(np.argmin(cap + grade * np.abs(q - q[j_])))
                    log(f"    the tunnel between the mouths lowers the mouth at ({G_at(X, qT0 if e_ == 0 else qT1):.0f}, "
                        f"{G_at(Z, qT0 if e_ == 0 else qT1):.0f}) {plans[e_]['yT'] - y[j_]:.1f} m, held by the cap at "
                        f"({X[k_]:.0f}, {Z[k_]:.0f}), {abs(q[k_] - q[j_]):.0f} m in, {Gv[k_] - cap[k_]:.1f} m under the land")
        # an end cut off by the map edge takes the laid height too: kept at CLIP_DEPTH under the
        # land while the tunnel next to it ran lower, it stood over the rest by more than the
        # grade, and netbuild's grade limit then hung the whole tunnel from it at 4% and lifted
        # the far mouth with it (the North Island Main Trunk's long tunnel to the north edge
        # on 1.5x: the mouth at (2873, 7788) went from 55.6 to 59.7 m and its slope fell 6 m in
        # 48 m, 12.6%, where the plan had it rise 1.9 m into the hill)
        plans[0]["yT"] = float(y[j0])
        plans[1]["yT"] = float(y[j1])
        tq = np.array([qT0] + [q[i] for i in rng if qT0 < q[i] < qT1] + [qT1])
        ty = np.array([plans[0]["yT"]] + [y[i] for i in rng if qT0 < q[i] < qT1] + [plans[1]["yT"]])

        qS0 = snap(plans[0]["qS"]) if not plans[0]["clipped"] else qT0
        qS1 = snap(plans[1]["qS"]) if not plans[1]["clipped"] else qT1
        if not plans[0]["clipped"]:
            pl = plans[0]
            if qS0 > p0 + 1e-6:
                # the open end is inside the real tunnel: the stretch from the real portal is
                # built on the ground, from the land at the portal to the open end
                new.append(mk(p0, qS0, "cutting", lin(p0, qS0, pl["yS"], pl["yS"]), tunnel=False))
            new.append(mk(qS0, qT0, "slope", lin(qS0, qT0, pl["yS"], pl["yT"]), deep="end"))
        if qT1 - qT0 > 1e-6:
            new.append(mk(qT0, qT1, "tunnel", (lambda qa, tq=tq, ty=ty: float(np.interp(qa, tq, ty))),
                          clip_a=plans[0]["clipped"], clip_b=plans[1]["clipped"]))
        if not plans[1]["clipped"]:
            pl = plans[1]
            new.append(mk(qT1, qS1, "slope", lin(qT1, qS1, pl["yT"], pl["yS"]), deep="start"))
            if qS1 < p1 - 1e-6:
                new.append(mk(qS1, p1, "cutting", lin(qS1, p1, pl["yS"], pl["yS"]), tunnel=False))
        finish()
        # take away the approach as far as each open end
        for used, qS, sgn_out in ((used0, qS0, -1.0), (used1, qS1, 1.0)):
            reach = (p0 - qS) if sgn_out < 0 else (qS - p1)
            done = 0.0
            for j, away, wl in used:
                w = ways[j]
                if reach <= done + 1e-6:
                    break
                P = np.array(w["pts"], float)
                s = _len(P)
                # (wl is what the approach took of the way: all of it, or as far as a junction
                # partway along it. The way's own length decides whether any of it is left: a
                # way taken as far as such a junction used to go whole, and the rest of it with
                # it. Ferry Street lost its 20 m from the T at the Seatoun Tunnel's mouth
                # (722, -5921) to (728, -5902), and stopped there as a dead end.)
                if reach >= done + s[-1] - 1e-6:
                    ways[j] = None              # all of it is now slope
                else:
                    cutl = min(reach - done, wl)  # metres of this way, from the portal end, now slope
                    pt = (float(np.interp(qS, sf, full[:, 0])), float(np.interp(qS, sf, full[:, 1])))
                    # a copy: the caller's ways are built more than once (the railways twice)
                    if away:
                        ways[j] = dict(w, pts=[pt] + _cut(P, s, cutl, s[-1])[1:])
                    else:
                        ways[j] = dict(w, pts=_cut(P, s, 0.0, s[-1] - cutl)[:-1] + [pt])
                    _trim_real(ways[j], (cutl, s[-1]) if away else (0.0, s[-1] - cutl))
                done += wl
        ways.extend(new)
        rec = dict(name=name, kind=kind, ok=True, L=L)
        for end in (0, 1):
            pl = plans[end]
            sp = p0 if end == 0 else p1
            e = dict(clipped=pl["clipped"], x=float(np.interp(sp, q, X)), z=float(np.interp(sp, q, Z)), yT=pl["yT"])
            if not pl["clipped"]:
                e.update(mouth_in=pl["uT"], open_in=pl["uS"], slope=pl["Ls"], drop=pl["yS"] - pl["yT"],
                         fill=pl["fill"], cut=pl["cut"], thin=pl["thin"],
                         real_off=(pl["yS"] - G_at(Yreal, pl["qS"])) if rail else float("nan"))
            rec[f"end{end}"] = e
        report.append(rec)
        log(f"  tunnel {name} ({kind}), {L:.0f} m: " + "; ".join(
            (f"portal ({e['x']:.0f}, {e['z']:.0f}) cut off by the map edge" if e["clipped"] else
             f"portal ({e['x']:.0f}, {e['z']:.0f}): {e['slope']:.0f} m slope falling {e['drop']:.1f} m, "
             f"mouth {e['mouth_in']:+.0f} m in, open end {e['open_in']:+.0f} m in, "
             f"fill {e['fill']:.1f}, cut {e['cut']:.1f}, thin {e['thin']:.1f}"
             + (f", open end {e['real_off']:+.1f} m off the real track" if np.isfinite(e["real_off"]) else ""))
            for e in (rec["end0"], rec["end1"])))
    return report
