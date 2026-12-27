"""An offline copy of how the game shapes the ground under road and rail pieces.

    python -I scripts/terrain_sim.py --xml "true scale/Wellington roads.xml" \\
        --xml "true scale/Wellington railways.xml" [--heightmap PNG] [--out shots/sim.npz]
        works out the ground the game would show for the built Move It files on the heightmap
        (by default "true scale/Wellington with roads.png") and reports spikes, cells raised or
        dug by more than 5 m, the highest rise, the ground and slope pieces running more than
        2 m above the ground (floating), and the spike risks: places where a piece's
        shaping is so lopsided that the game throws up a spike if a grid point lands there
    python -I scripts/terrain_sim.py --measured NAME
        runs it on a build measured in the game, from shots/measured/ (good, laneD or tunnels),
        and compares the simulated change of the ground with the game's own
    python -I scripts/terrain_sim.py --measured NAME --plot DIR
        also draws measured against simulated ground for a few places into DIR
    python -I scripts/terrain_sim.py --fit
        tries the unknown constants on half the map in all three measured builds and tests the
        best on the other half

A whole-map run takes a few seconds. compare_builds.py --sim uses it to judge a build.

What the game does, read from its code (Assembly-CSharp: NetSegment.TerrainUpdated,
NetSegment.CalculateCorner, NetNode.TerrainUpdated with UpdateBendTerrain and
UpdateJunctionTerrain, TerrainModify.ApplyQuad and TerrainModify.UpdateAreaImplementation):

- Each piece and each node hands the terrain a set of quads, each with a height at its four
  corners. A segment's quads run between its two side curves, from the corners at its start
  node to the corners at its end node; a bend node fills the gap between its two segments'
  corners; a junction node fills a wedge between each segment and its neighbour, out to the
  node's centre. Every corner sits at its node's height (the side curves ease between them).
- The game tests each 16 m cell against each quad. Inside the quad, or within w of a side the
  quad blends across, it takes the height of the plane through three of the corners. w is 22.6 m
  where the map has no detail heights and 5.7 m where it has, plus a 12 m fringe that only
  pulls the average a little.
- A ground or slope piece asks for its height there exactly ("level"); a tunnel piece asks for
  at least its height plus about 7.5 m ("raise"). Where pieces overlap the game keeps the
  highest "raise" and, between levels, the LOWEST level wins: final = min(max(average, highest
  level), lowest level), after max(average, highest raise).
- A slope levels from its start node's height plus an offset (12 m) to its end node,
  but only over the last three quarters of the piece; the first quarter is raised to 0.75 of
  the offset over the road. The corners at a junction are pushed back along each piece by the
  piece's least corner offset (12 m for rail and the small roads) or about 2 to 10 m.
- Spikes: when a slope is so short that the corners pushed back at both of its ends leave only
  a metre or two of it, its quad is a sliver whose height changes by the whole offset across
  it. The plane through three of its corners is then nearly vertical, and the cells the game
  extrapolates it to, up to w beside the piece, get heights of hundreds of metres. This made
  the spikes in the measured "laneD" (up to 948 m) and "tunnels" (180 m) builds, all at the
  start of a 25 m slope behind a tunnel. The simulation reproduces the mechanism, and it found
  every one of those spikes. Which cells a sliver hits depends on where the game's 16 m grid
  points fall, so a small change elsewhere can move a spike or hide it; the simulation therefore
  also tests every sloped quad on a 2 m grid and lists, as a spike risk, each place where the
  plane runs more than 8 m outside its corners' heights within the reach the game uses. The
  good build had risks of up to 81 m that the game happened to miss; the spiky builds had risks
  of 120 to 1024 m.

Constants the game keeps in its asset files, not its code (halfWidth, least corner offsets,
slope offsets, tunnel heights, whether a tile has detail heights) are in PIECES and PARAMS
below, fitted against the measured builds.
"""
import argparse
import math
import os
import sys
import time
import xml.etree.ElementTree as ET
from collections import defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import shrink_shots
ROOT = os.path.dirname(HERE)
MEASURED = os.path.join(ROOT, "shots", "measured")
if not os.path.isdir(MEASURED) and os.path.basename(os.path.dirname(ROOT)) == "worktrees":
    # a git worktree under .claude/worktrees: the measurements live in the main checkout
    MEASURED = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(ROOT))), "shots", "measured")
HEIGHTMAP = os.path.join(ROOT, "true scale", "Wellington with roads.png")
FILES = ["true scale/Wellington roads.xml", "true scale/Wellington railways.xml"]
XSI = "{http://www.w3.org/2001/XMLSchema-instance}type"
R = 1081
HALF = 8640.0

# the fitted constants (see --fit). On 5 December 2026 the fit chose no detail heights (by far:
# summed rms 2.55 m against 8.3 for the middle tiles and 12.5 for all), a slope offset of 12.5 m
# and a lowering of 1.5 m. It could not tell tunnel heights of 5 to 7.5 m apart (2.550 against
# 2.559), so the 7.5 m found in the game's code stays. Tested on the other half of the map:
# correlation 0.989, 0.975 and 0.985, rms 0.68, 1.01 and 0.77 m for good, laneD and tunnels.
# Later that evening the same builds were measured on a city's fine ground on all 81 tiles
# (shots/measured/NAME_city.npy). With detail "all" and no refit the simulation matches them with
# correlation 0.995, 0.990 and 0.992 and rms 0.25, 0.35 and 0.30 m. The user cares most about the
# map in a city, so "all" is the default; use --detail none for the Map Editor. The game's own
# setting (m_maxHeight in the netinfo dump) puts the tunnel height at 5 m. The same dump gives
# every slope piece m_terrainStartOffset 12, and on the city readings 12 m fits a little better
# than the fitted 12.5 (rms 0.27, 0.37 and 0.33 m against 0.28, 0.38 and 0.33; cells off by over
# 1 m 164, 156 and 141 against 183, 165 and 147: review/game_rules/checks/models.py), so it is 12.
PARAMS = {
    "slope_start": 12.0,     # a slope levels to this far over the road at its start node...
    "slope_end": 0.0,        # ...and this far at its end node
    "tunnel_top": 5.0,       # a tunnel (and an underground node) raises the land to this far over the road
    "detail": "all",         # which tiles have detail heights: none, all or centre (the middle 5 x 5)
    "lower_off": -1.5,       # an elevated or bridge piece pulls the ground down to this far from its deck
}
RAISED, SPIKE, HEAP, NEAR, FLOAT = 5.0, 8.0, 10.0, 32.0, 2.0

# halfWidth (the game's dump) and least corner offset (from where the game starts the lanes at
# bends and junctions in the dump) for each piece without its Elevated, Bridge, Slope or
# Tunnel suffix; and halfWidths that differ for a version
PIECES = {
    "Basic Road": (8.0, 0.0), "Oneway Road": (8.0, 0.0), "Two Lane Highway": (8.0, 0.0),
    "Highway": (11.0, 0.0), "Four Lane Highway": (13.0, 0.0), "Asymmetric Highway": (10.4, 0.0),
    "HighwayRamp": (6.0, 0.0), "Train Track": (5.0, 12.0), "Small 4 Lane Road": (8.0, 12.0),
    "Small 3 Lane 1 Way Road": (8.0, 12.0), "Small 4 Lane 1 Way Road": (8.0, 12.0),
    "Large Road": (16.0, 0.0), "Large Road with Tree Median": (16.0, 0.0), "Medium Road": (16.0, 0.0),
    "Large Oneway": (16.0, 0.0), "Twoway Bus Only Expressway": (8.0, 0.0),
}
# The UK Road Project motorway pack (make_networks.py --uk-motorways, ukmotorway.py): pieces named
# "1718180429.UKR-MW 4L2W-24 L_Data" and so on, the ground piece ending in "_Data" and its
# elevated, bridge, slope and tunnel versions in " E", " B", " S" and " T". Half widths from the
# game's prefabs dump and the pack's asset files (Workshop 1718180429, read on 6 December 2026);
# the least corner offsets are 0. The asset files give every piece of the pack the game's own
# slope and tunnel values (slope m_maxHeight 12 with m_terrainStartOffset 12, tunnel
# m_maxHeight 5), so they shape the land like Mass Transit's. The one- and two-lane slip roads'
# slope and tunnel versions are a metre wider than the ground piece (UK_WIDTH_OF).
UK_PACK = "1718180429.UKR-MW "
UK_VERSION = {"_Data": "ground", " E": "elevated", " B": "bridge", " S": "slope", " T": "tunnel"}
PIECES.update({UK_PACK + k: (v, 0.0) for k, v in {
    "4L2W-24 L": 12.0, "4L2W-24 NL": 12.0, "4L2W-24 L SB": 12.0, "4L2W-24 NL SB": 12.0,
    "6L2W-30": 15.0, "6L2W-30 SB": 15.0, "8L2W-36": 18.0, "8L2W-36 SB": 18.0,
    "1L1W-9 Slip Road": 6.0, "2L1W-12 Slip Road": 7.0, "3L1W-15 Slip Road": 8.5}.items()})


def _uk_split(p):
    """A UK pack piece's name as (base name, version), or None for any other piece."""
    if p.startswith(UK_PACK):
        for end, version in UK_VERSION.items():
            if p.endswith(end):
                return p[:-len(end)], version
    return None


WIDTH_OF = {"Basic Road Elevated": 6.0, "Basic Road Bridge": 6.0, "Oneway Road Elevated": 6.0,
            "Oneway Road Bridge": 6.0, "HighwayRampElevated": 6.0, "Small 3 Lane 1 Way Road Slope": 10.0}
UK_WIDTH_OF = {"1L1W-9 Slip Road S": 7.0, "1L1W-9 Slip Road T": 7.0,
               "2L1W-12 Slip Road S": 8.0, "2L1W-12 Slip Road T": 8.0}
WIDTH_OF.update({UK_PACK + k: v for k, v in UK_WIDTH_OF.items()})


def kind_of(prefab):
    p = prefab or ""
    uk = _uk_split(p)
    if uk:
        return uk[1]
    for k in ("Tunnel", "Slope", "Elevated", "Bridge"):
        if p.endswith(k):
            return k.lower()
    return "ground"


def base_of(prefab):
    p = prefab or ""
    uk = _uk_split(p)
    if uk:
        return uk[0]
    for k in ("Elevated", "Bridge", "Slope", "Tunnel"):
        if p.endswith(k):
            return p[:-len(k)].rstrip()
    return p


class Info:
    """What the game's NetInfo says about a piece, as far as the ground is concerned."""
    def __init__(self, prefab, P):
        self.prefab = prefab
        self.kind = kind_of(prefab)
        hw, mco = PIECES.get(base_of(prefab), (8.0, 0.0))
        self.half = WIDTH_OF.get(prefab, hw)
        self.mco = mco
        self.flatten = self.kind in ("ground", "slope")
        # elevated and bridge pieces keep the ground at least 1.5 m under the deck
        # (m_lowerTerrain with NetAI.GetTerrainLowerOffset, -1.5)
        self.lower = self.kind in ("elevated", "bridge")
        self.lower_off = P.get("lower_off", -1.5)
        self.tunnel_ai = self.kind in ("tunnel", "slope")       # RoadTunnelAI / TrainTrackTunnelAI
        self.raise_seg = self.kind == "tunnel"                   # !flatten && !lower && RaiseTerrain()
        self.range = (0.25, 1.0) if self.kind == "slope" else (0.0, 1.0)
        self.start_off = P["slope_start"] if self.kind == "slope" else 0.0
        self.end_off = P["slope_end"] if self.kind == "slope" else 0.0
        self.max_height = P["tunnel_top"] if self.tunnel_ai else 0.0
        self.service = "rail" if base_of(prefab) == "Train Track" else "road"


# ---------------------------------------------------------------- reading the build

def load(paths):
    """Nodes and segments from Move It files, as scripts/game.py builds them in the game:
    directions flat, towards the curve's control point; Underground and OnGround from the file."""
    nodes, segs = {}, []
    for f, path in enumerate(paths):
        base = (f + 1) * 1_000_000
        states = ET.parse(path).getroot().findall("state")
        vec = lambda e: np.array([float(e.find(k).text) for k in ("x", "y", "z")])
        for s in states:
            if s.get(XSI) != "NodeState":
                continue
            idx = int(s.find("id").text) & 0xFFFFFF
            flags = (s.find("flags").text or "").split()
            nodes[base + idx] = {"id": base + idx, "pos": vec(s.find("position")), "prefab": s.find("prefabName").text,
                                 "under": "Underground" in flags, "onground": "OnGround" in flags, "segs": []}
        for s in states:
            if s.get(XSI) != "SegmentState":
                continue
            a = base + int(s.find("startNodeId").text)
            b = base + int(s.find("endNodeId").text)
            m = vec(s.find("position"))
            A, B = nodes[a]["pos"], nodes[b]["pos"]

            def direction(P):
                v = np.array([m[0] - P[0], 0.0, m[2] - P[2]])
                n = math.hypot(v[0], v[2]) or 1.0
                return v / n
            segs.append({"id": len(segs), "prefab": s.find("prefabName").text, "a": a, "b": b,
                         "sd": direction(A), "ed": direction(B)})
    for s in segs:
        nodes[s["a"]]["segs"].append(s["id"])
        nodes[s["b"]]["segs"].append(s["id"])
    return nodes, segs


# ---------------------------------------------------------------- curve helpers

def bez_pos(B, t):
    t = np.asarray(t, float)[..., None]
    u = 1 - t
    return u ** 3 * B[0] + 3 * u * u * t * B[1] + 3 * u * t * t * B[2] + t ** 3 * B[3]


def bez_tan(B, t):
    u = 1 - t
    return 3 * u * u * (B[1] - B[0]) + 6 * u * t * (B[2] - B[1]) + 3 * t * t * (B[3] - B[2])


def norm_xz(v):
    n = math.hypot(v[0], v[2])
    return v / n if n > 0 else v


def left_of(d):
    """Vector3.Cross(d, up).normalized: the left of d, looking down with x east and z north."""
    v = np.array([-d[2], 0.0, d[0]])
    n = math.hypot(v[0], v[2])
    return v / n if n > 0 else v


def middle_points(sp, sd, ep, ed, ss=False, se=False):
    """NetSegment.CalculateMiddlePoints."""
    dv = ep - sp
    dist = math.hypot(dv[0], dv[2])
    dn = dv / dist if dist > 0 else dv
    straight = (sd[0] * dn[0] + sd[2] * dn[2] > 0.999) and (ed[0] * dn[0] + ed[2] * dn[2] < -0.999)
    if straight:
        return sp + sd * dist * (0.15 if ss else 0.3), ep + ed * dist * (0.15 if se else 0.3)
    dot = sd[0] * ed[0] + sd[2] * ed[2]
    if dot >= -0.999:
        den = sd[0] * ed[2] - sd[2] * ed[0]
        if abs(den) > 1e-9:
            rx, rz = ep[0] - sp[0], ep[2] - sp[2]
            u = (rx * ed[2] - rz * ed[0]) / den
            v = (rx * sd[2] - rz * sd[0]) / den
            u = min(max(u, dist * 0.1), dist)
            v = min(max(v, dist * 0.1), dist)
            s = u + v
            return sp + sd * min(u, s * 0.3), ep + ed * min(v, s * 0.3)
    return sp + sd * dist * 0.3, ep + ed * dist * 0.3


def make_bez(sp, sd, ep, ed, ss=False, se=False):
    b, c = middle_points(sp, sd, ep, ed, ss, se)
    return np.array([sp, b, c, ep], float)


def poly(B, n=48):
    t = np.linspace(0, 1, n + 1)
    return t, bez_pos(B, t)


def cross2(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def seg_hits(P, Q, tol=1e-4):
    """Where polyline P (k+1 points, xz) first crosses polyline Q: (index along P, fraction)."""
    p0, p1 = P[:-1, None, :], P[1:, None, :]
    q0, q1 = Q[None, :-1, :], Q[None, 1:, :]
    r, s = p1 - p0, q1 - q0
    den = cross2(r, s)
    qp = q0 - p0
    with np.errstate(divide="ignore", invalid="ignore"):
        t = cross2(qp, s) / den
        u = cross2(qp, r) / den
    ok = (np.abs(den) > 1e-12) & (t >= -tol) & (t <= 1 + tol) & (u >= -tol) & (u <= 1 + tol)
    if not ok.any():
        # curves that touch end to end (two pieces of the same width meeting straight)
        d = np.hypot(*(P[0] - Q[0]))
        return (0, 0.0) if d < 1e-3 else None
    i, j = np.argwhere(ok)[0]
    return i, float(min(max(t[i, j], 0.0), 1.0))


def curve_hit(B, Q2, n=48):
    """t on bezier B (3D) where it first crosses polyline Q2 (xz points), or None."""
    t, P = poly(B, n)
    h = seg_hits(P[:, [0, 2]], Q2)
    if h is None:
        return None
    i, f = h
    return t[i] + f * (t[i + 1] - t[i])


def travel(B, t0, dist, n=96):
    """Bezier2.Travel: the t a distance along the curve (in plan) from t0, at most 1."""
    t, P = poly(B, n)
    seg = np.hypot(np.diff(P[:, 0]), np.diff(P[:, 2]))
    s = np.concatenate([[0.0], np.cumsum(seg)])
    s0 = np.interp(t0, t, s)
    if s0 + dist >= s[-1]:
        return 1.0
    return float(np.interp(s0 + dist, s, t))


# ---------------------------------------------------------------- the network as the game sees it

class Net:
    def __init__(self, paths, P):
        self.P = P
        self.nodes, self.segs = load(paths)
        self.info = {}
        for s in self.segs:
            s["info"] = self.info_of(s["prefab"])
        for n in self.nodes.values():
            n["info"] = self.info_of(n["prefab"])
            n["kind"] = self.node_kind(n)
        self.corner_cache = {}

    def info_of(self, prefab):
        if prefab not in self.info:
            self.info[prefab] = Info(prefab, self.P)
        return self.info[prefab]

    def dir_at(self, s, nid):
        return s["sd"] if s["a"] == nid else s["ed"]

    def other_end(self, s, nid):
        return (s["b"], s["ed"]) if s["a"] == nid else (s["a"], s["sd"])

    def node_kind(self, n):
        ss = [self.segs[i] for i in n["segs"]]
        if len(ss) == 1:
            return "end"
        if len(ss) == 2:
            # two different pieces meet at a junction, and so do two slopes (every such node in
            # the game's dump of 5 December 2026)
            if ss[0]["prefab"] != ss[1]["prefab"] or ss[0]["info"].kind == "slope":
                return "junction"
            d1, d2 = self.dir_at(ss[0], n["id"]), self.dir_at(ss[1], n["id"])
            return "middle" if d1[0] * d2[0] + d1[2] * d2[2] < -0.999 else "bend"
        return "junction" if len(ss) > 2 else "none"

    def corner(self, sid, nid, left):
        """NetSegment.CalculateCorner: (corner position, corner direction) of segment sid at node
        nid, on its left side looking from the node along the segment."""
        key = (sid, nid, left)
        if key in self.corner_cache:
            return self.corner_cache[key]
        s, n = self.segs[sid], self.nodes[nid]
        info = s["info"]
        start_pos = n["pos"]
        end_nid, end_dir = self.other_end(s, nid)
        end_pos = self.nodes[end_nid]["pos"]
        start_dir = self.dir_at(s, nid)
        corner_dir = start_dir.copy()
        w = info.half if left else -info.half
        kind = n["kind"]
        others = [self.segs[i] for i in n["segs"] if i != sid]
        if kind == "middle" and others:
            corner_dir = norm_xz(corner_dir - self.dir_at(others[0], nid))
        perp = left_of(corner_dir)
        corner = start_pos + perp * w
        if kind in ("junction", "bend") and others:
            pe = left_of(end_dir)
            b25 = make_bez(start_pos + perp * w, corner_dir, end_pos - pe * w, end_dir)
            b26 = make_bez(start_pos - perp * w, corner_dir, end_pos + pe * w, end_dir)
            t27, t28, sharp = -1.0, -1.0, False
            for o in others:
                oi = o["info"]
                odir = self.dir_at(o, nid).copy()
                oend, oend_dir = self.other_end(o, nid)
                oend_pos = self.nodes[oend]["pos"]
                on_left = (odir[2] * corner_dir[0] - odir[0] * corner_dir[2] > 0)
                ow = max(info.half * 0.5, oi.half)
                if on_left == left:
                    w2 = ow if left else -ow
                    b5 = make_bez(start_pos - left_of(odir) * w2, odir, oend_pos + left_of(oend_dir) * w2, oend_dir)
                    q = poly(b5)[1][:, [0, 2]]
                    t = curve_hit(b25, q)
                    if t is None:
                        a = b5[0][[0, 2]]
                        t = curve_hit(b25, np.array([a, a - odir[[0, 2]] * 16]))
                    if t is None:
                        d25, d26 = b25[3][[0, 2]], b26[3][[0, 2]]
                        hit = seg_hits(q, np.array([d25 + (d25 - d26) * 0.01, d26]))
                        t = 1.0 if hit is not None else None
                    if t is not None:
                        t27 = max(t27, t)
                    if corner_dir[0] * odir[0] + corner_dir[2] * odir[2] >= -0.75:
                        sharp = True
                else:
                    dd = corner_dir[0] * odir[0] + corner_dir[2] * odir[2]
                    if dd >= 0:
                        odir = odir - corner_dir * dd * 2
                    w2 = ow if left else -ow
                    b62 = make_bez(start_pos + left_of(odir) * w2, odir, oend_pos - left_of(oend_dir) * w2, oend_dir)
                    q = poly(b62)[1][:, [0, 2]]
                    t = curve_hit(b26, q)
                    if t is None:
                        a = b62[0][[0, 2]]
                        t = curve_hit(b26, np.array([a, a - odir[[0, 2]] * 16]))
                    if t is not None:
                        t28 = max(t28, t)
            if not sharp:
                t27 = max(t27, t28)
            if t27 < 0:
                t27 = 0.0 if info.half < 4 else travel(b25, 0.0, 8.0)
            t27 = min(max(t27, 0.0), 1.0)
            p = bez_pos(b25, t27)
            d = math.hypot(p[0] - b25[0][0], p[2] - b25[0][2])
            t27 = travel(b25, t27, max(info.mco - d, 2.0))
            corner = bez_pos(b25, t27)
            tan = bez_tan(b25, t27)
            tan[1] = 0.0
            corner_dir = norm_xz(tan)
        corner = np.array([corner[0], start_pos[1], corner[2]])
        self.corner_cache[key] = (corner, corner_dir)
        return corner, corner_dir


# ---------------------------------------------------------------- quads

PRIMARY_LEVEL, SECONDARY_LEVEL, PRIMARY_MAX, BLOCK, SECONDARY_MIN = 1, 2, 4, 8, 16
E_AB, E_BC, E_CD, E_DA = 1, 2, 4, 8


class Quads:
    def __init__(self):
        self.q, self.edges, self.heights, self.src = [], [], [], []

    def add(self, a, b, c, d, edges, heights, src):
        if heights:
            self.q.append((a, b, c, d))
            self.edges.append(edges)
            self.heights.append(heights)
            self.src.append(src)

    def arrays(self):
        return (np.array(self.q, float).reshape(-1, 4, 3), np.array(self.edges, int),
                np.array(self.heights, int), self.src)


GAME_PARTS = os.environ.get("SIM_GAME_PARTS", "1") == "1"


def curve_parts(B, length_scale, cap=100.0):
    L = [math.dist(B[0], B[1]), math.dist(B[1], B[2]), math.dist(B[2], B[3])]
    v = [(B[1] - B[0]) / max(0.1, L[0]), (B[2] - B[1]) / max(0.1, L[1]), (B[3] - B[2]) / max(0.1, L[2])]
    first = -v[0] if GAME_PARTS else v[0]
    dot = min(float(np.dot(first, v[1])), float(np.dot(v[1], v[2])))
    return sum(L), dot


def segment_quads(net, Q):
    """NetSegment.TerrainUpdated."""
    for s in net.segs:
        info = s["info"]
        if not (info.flatten or info.raise_seg or info.lower):
            continue
        a, b = s["a"], s["b"]
        # bez16 from the start-left corner to the end-right corner, bez17 from start-right to end-left
        c18 = net.corner(s["id"], a, True)
        c21 = net.corner(s["id"], b, True)
        c19 = net.corner(s["id"], a, False)
        c20 = net.corner(s["id"], b, False)
        sm_a = net.nodes[a]["kind"] == "middle"
        sm_b = net.nodes[b]["kind"] == "middle"
        B16 = make_bez(c18[0], c18[1], c20[0], c20[1], sm_a, sm_b)
        B17 = make_bez(c19[0], c19[1], c21[0], c21[1], sm_a, sm_b)
        heights = (PRIMARY_LEVEL if info.flatten else 0) | (PRIMARY_MAX if info.lower else 0)
        if info.raise_seg:
            heights = SECONDARY_MIN
        L16, dot = curve_parts(B16, 0.25)
        L17, _ = curve_parts(B17, 0.25)
        rs, re = info.range
        parts = int(min(max(math.ceil(min(max(L16, L17) * 0.25 * (re - rs), 100 - dot * 100)), 1), 16))

        def off(t):
            t = 3 * t * t - 2 * t * t * t
            o = info.start_off + (info.end_off - info.start_off) * t
            if info.lower:
                o += info.lower_off
            if info.raise_seg:
                o += info.max_height
            return o
        t0 = rs
        p56, p57 = bez_pos(B16, t0), bez_pos(B17, t0)
        o = off(t0)
        p56 = p56 + [0, o, 0]
        p57 = p57 + [0, o, 0]
        for i in range(1, parts + 1):
            t = rs + (re - rs) * i / parts
            p61, p62 = bez_pos(B16, t), bez_pos(B17, t)
            o = off(t)
            p61 = p61 + [0, o, 0]
            p62 = p62 + [0, o, 0]
            e = E_AB | E_CD
            if i == 1 and rs != 0:
                e |= E_DA
            Q.add(p56, p61, p62, p57, e, heights, ("seg", s["id"]))
            p56, p57 = p61, p62
        # a slope's first quarter: the land kept at least 0.75 of the offset over the road
        if rs != 0 and info.tunnel_ai and not info.raise_seg:
            parts2 = int(min(max(math.ceil(min(max(L16, L17) * 0.25 * rs, 100 - dot * 100)), 1), 16))
            o = info.start_off * 0.75
            p56, p57 = B16[0] + [0, o, 0], B17[0] + [0, o, 0]
            for i in range(1, parts2 + 1):
                t = rs * i / parts2
                p67, p68 = bez_pos(B16, t) + [0, o, 0], bez_pos(B17, t) + [0, o, 0]
                e = E_AB | E_CD | (E_DA if i == 1 else 0)
                Q.add(p56, p67, p68, p57, e, SECONDARY_MIN, ("slopetop", s["id"]))
                p56, p57 = p67, p68


def node_flags(net, n):
    info = n["info"]
    if n["under"]:
        return info.tunnel_ai, False          # raise, flatten
    return False, info.flatten


def bend_quads(net, n, raise_, flatten, Q):
    """NetNode.UpdateBendTerrain."""
    sids = n["segs"]
    if len(sids) != 2:
        return
    nid = n["id"]
    c4 = net.corner(sids[0], nid, False)
    c5 = net.corner(sids[0], nid, True)
    c6 = net.corner(sids[1], nid, True)
    c7 = net.corner(sids[1], nid, False)
    B2 = make_bez(c4[0], -c4[1], c6[0], -c6[1], True, True)
    B3 = make_bez(c5[0], -c5[1], c7[0], -c7[1], True, True)
    ninfo = net.nodes[nid]["info"]
    heights = SECONDARY_MIN if raise_ else ((PRIMARY_LEVEL if flatten else 0) | (PRIMARY_MAX if ninfo.lower else 0))
    if not heights:
        return
    off = ninfo.max_height if raise_ else (ninfo.lower_off if ninfo.lower else 0.0)
    L2, dot = curve_parts(B2, 0.25)
    L3, _ = curve_parts(B3, 0.25)
    parts = int(min(max(math.ceil(min(max(L2, L3) * 0.25, 100 - dot * 100)), 1), 16))
    p41, p42 = B2[0], B3[0]
    for k in range(1, parts + 1):
        p44, p45 = bez_pos(B2, k / parts), bez_pos(B3, k / parts)
        Q.add(p41 + [0, off, 0], p44 + [0, off, 0], p45 + [0, off, 0], p42 + [0, off, 0], E_AB | E_CD, heights, ("bend", nid))
        p41, p42 = p44, p45


def junction_quads(net, n, raise_, flatten, Q):
    """NetNode.UpdateJunctionTerrain: a wedge for each segment and its neighbour clockwise."""
    nid = n["id"]
    sids = n["segs"]
    pos = n["pos"]
    dirs = {i: net.dir_at(net.segs[i], nid) for i in sids}
    neighbour, delta = {}, {}
    for i in sids:
        di = dirs[i]
        best, mx = -4.0, -1.0
        neighbour[i] = None
        for j in sids:
            if j == i or net.segs[j]["info"].service != net.segs[i]["info"].service:
                continue
            dj = dirs[j]
            dot = di[0] * dj[0] + di[2] * dj[2]
            mx = max(mx, dot)
            score = dot if (dj[2] * di[0] - dj[0] * di[2]) < 0 else -2 - dot
            if score > best:
                best, neighbour[i] = score, j
        delta[i] = di * (2 + mx * 2)
    centre = {}
    for i in sids:
        c = pos + delta[i]
        same = [j for j in sids if j != i and net.segs[j]["info"].service == net.segs[i]["info"].service]
        for j in same:
            c = c + delta[j]
        if len(same) == 1:
            j = same[0]
            r_i, l_i = net.corner(i, nid, False), net.corner(i, nid, True)
            l_j, r_j = net.corner(j, nid, True), net.corner(j, nid, False)
            B36 = make_bez(r_i[0], -r_i[1], l_j[0], -l_j[1], True, True)
            B37 = make_bez(l_i[0], -l_i[1], r_j[0], -r_j[1], True, True)
            c = (bez_pos(B36, 0.5) + bez_pos(B37, 0.5)) * 0.5
        centre[i] = np.array([c[0], pos[1], c[2]])
    ninfo = n["info"]
    for i in sids:
        j = neighbour[i]
        if j is None:
            continue
        ri, li = net.corner(i, nid, False), net.corner(i, nid, True)
        lj, rj = net.corner(j, nid, True), net.corner(j, nid, False)
        B44 = make_bez(ri[0], -ri[1], lj[0], -lj[1], True, True)
        sa = (ri[0] + li[0]) * 0.5
        sb = (lj[0] + rj[0]) * 0.5
        L, dot = curve_parts(B44, 0.125)
        parts = int(min(max(math.ceil(min(L * 0.125, 50 - dot * 50)) * 2, 2), 16))
        p65, p66 = B44[0], sa
        for k in range(1, parts + 1):
            half_i = k <= parts >> 1
            hinfo = net.segs[i]["info"] if half_i else net.segs[j]["info"]
            p69 = bez_pos(B44, k / parts)
            if half_i:
                p70 = sa + (centre[i] - sa) * (k / parts * 2)
            else:
                p70 = centre[i] + (sb - centre[i]) * (k / parts * 2 - 1)
            o_prev = o_next = 0.0
            if raise_:
                heights = SECONDARY_MIN
                o_prev = o_next = ninfo.max_height
            else:
                heights = (PRIMARY_LEVEL if (flatten or hinfo.flatten) else 0) | \
                          (PRIMARY_MAX if (ninfo.lower or hinfo.lower) else 0)
                if hinfo.lower:
                    if ninfo.lower:
                        o_prev = o_next = hinfo.lower_off
                    else:
                        # a lowered piece meeting a level one: the lowering fades out towards the middle
                        o_prev = abs((k - 1) - (parts >> 1)) / parts * hinfo.lower_off
                        o_next = abs(k - (parts >> 1)) / parts * hinfo.lower_off
            if heights:
                # the game applies the wedges twice (once for each surface pass)
                for _ in range(2):
                    Q.add(p65 + [0, o_prev, 0], p69 + [0, o_next, 0], p70 + [0, o_next, 0], p66 + [0, o_prev, 0], E_AB, heights, ("junction", nid))
            p65, p66 = p69, p70


def end_quads(net, n, raise_, flatten, Q):
    """NetNode.UpdateEndTerrain: a rounded cap past the node, a fan of quads from the middle of
    the piece's end out to a curve that bulges by about the end radius."""
    nid = n["id"]
    sid = n["segs"][0]
    ninfo = n["info"]
    heights = SECONDARY_MIN if raise_ else ((PRIMARY_LEVEL if flatten else 0) | (PRIMARY_MAX if ninfo.lower else 0))
    if not heights:
        return
    off = ninfo.max_height if raise_ else (ninfo.lower_off if ninfo.lower else 0.0)
    c2, d6 = net.corner(sid, nid, False)
    c3, d7 = net.corner(sid, nid, True)
    # GetEndRadius: the half width, at most 8 m for roads and 13 m for anything else
    radius = min(8.0 if ninfo.service == "road" else 13.0, ninfo.half) * 1.3333334 * 1.1
    B = np.array([c2, c2 - d6 * radius, c3 - d7 * radius, c3])
    mid = (c2 + c3) * 0.5
    # the quads must run clockwise (seen from above, x east and z north) for the game to fill them
    probe = bez_pos(B, 0.5)
    if (probe[0] - c2[0]) * (mid[2] - c2[2]) - (probe[2] - c2[2]) * (mid[0] - c2[0]) > 0:
        B = B[::-1]
    parts = int(min(max(math.ceil(ninfo.half * 0.4), 2), 8))
    prev = B[0]
    up = np.array([0, off, 0])
    for k in range(1, parts + 1):
        p46, p47 = bez_pos(B, (k - 0.5) / parts), bez_pos(B, k / parts)
        Q.add(prev + up, p46 + up, p47 + up, mid + up, E_AB | E_BC, heights, ("end", nid))
        prev = p47


def all_quads(net):
    Q = Quads()
    segment_quads(net, Q)
    for n in net.nodes.values():
        if not n["segs"]:
            continue
        raise_, flatten = node_flags(net, n)
        # NetNode.TerrainUpdated goes on if the node's own piece flattens, lowers, raises or
        # paints the ground (pavement or gravel, which ground and slope pieces do)
        ninfo = n["info"]
        if not (flatten or raise_ or ninfo.lower or ninfo.kind in ("ground", "slope")):
            continue
        if n["kind"] == "junction":
            junction_quads(net, n, raise_, flatten, Q)
        elif n["kind"] == "bend":
            bend_quads(net, n, raise_, flatten, Q)
        elif n["kind"] == "end":
            end_quads(net, n, raise_, flatten, Q)
    return Q


# ---------------------------------------------------------------- TerrainModify.ApplyQuad on the 16 m grid

def has_detail(cx, cz, mode):
    if mode == "all":
        return np.ones_like(cx, bool)
    if mode == "centre":
        return (np.abs(cx) < 4800) & (np.abs(cz) < 4800)
    return np.zeros_like(cx, bool)


def plane_at(qa, qb, qc, qd, neg, W, px, pz):
    """For quads with corners qa..qd (arrays of 3-vectors, one per point to test) and points
    (px, pz): whether the game would use the point (not past a hard edge, within W of the blend
    edges), the squared distance past the blend edges, and the height of the quad's plane there
    (TerrainModify.ApplyQuad and SolveDown)."""
    skip = np.zeros(len(px), bool)
    d2 = np.zeros(len(px))
    for bit, p0, p1 in ((1, qa, qb), (2, qb, qc), (4, qc, qd), (8, qd, qa)):
        ex, ez = p1[:, 0] - p0[:, 0], p1[:, 2] - p0[:, 2]
        out = (px - p0[:, 0]) * ez - (pz - p0[:, 2]) * ex < 0
        skip |= out & ((neg & bit) != 0)
        # SqrOffset: squared distance from the point to the line along this edge
        pax, paz = p0[:, 0] - px, p0[:, 2] - pz
        ll = ex * ex + ez * ez
        t = np.divide(ex * pax + ez * paz, ll, out=np.zeros_like(ll), where=ll != 0)
        rx, rz = pax - ex * t, paz - ez * t
        d2 = np.where(out & ~skip, np.maximum(d2, rx * rx + rz * rz), d2)
    keep = ~skip & (d2 < W ** 2)
    # the height of the plane through three corners (TerrainModify.SolveDown)
    cax, caz = qc[:, 0] - qa[:, 0], qc[:, 2] - qa[:, 2]
    tri1 = (px - qa[:, 0]) * caz - (pz - qa[:, 2]) * cax < 0
    u = np.where(tri1[:, None], qb - qa, qa - qd)
    v = np.where(tri1[:, None], qc - qb, qd - qc)
    base = np.where(tri1[:, None], qb, qd)
    r = np.stack([px - base[:, 0], -base[:, 1], pz - base[:, 2]], 1)
    det2 = u[:, 0] * v[:, 2] - u[:, 2] * v[:, 0]
    det3 = (u[:, 0] * (v[:, 1] * r[:, 2] - v[:, 2] * r[:, 1]) - u[:, 1] * (v[:, 0] * r[:, 2] - v[:, 2] * r[:, 0])
            + u[:, 2] * (v[:, 0] * r[:, 1] - v[:, 1] * r[:, 0]))
    h = np.divide(det3, det2, out=np.zeros_like(det3), where=det2 != 0)
    return keep, d2, h


def inner_width(q, heights, P):
    """The width of the full-strength zone (w) and of the whole reach (W) of each quad."""
    centre = q.mean(1)
    detail = has_detail(centre[:, 0], centre[:, 2], P["detail"])
    w = np.where((heights & 32) | ((heights & 3) == 2), 0.0, np.where(detail, 5.656854, 22.6274166))
    return w, np.where(heights & 3, w + 12, w)


def rasterise(Q, raw, P, chunk=4_000_000):
    """Apply every quad to the grid as the game does and combine them. Returns the final ground,
    the cells touched, the source of the lowest level at each cell, and the spike risks."""
    q, edges, heights, src = Q.arrays()
    n = len(q)
    a, b, c, d = q[:, 0], q[:, 1], q[:, 2], q[:, 3]
    w, W = inner_width(q, heights, P)

    def nrm(v):
        L = np.linalg.norm(v, axis=1, keepdims=True)
        return np.divide(v, L, out=np.zeros_like(v), where=L > 0)
    A, B, C, D = a.copy(), b.copy(), c.copy(), d.copy()
    side = (edges & 5) != 0
    d9, d11 = nrm(c - b) * W[:, None], nrm(d - a) * W[:, None]
    m = side & ((edges & 1) != 0)
    A[m] -= d11[m]; B[m] -= d9[m]
    m = side & ((edges & 4) != 0)
    D[m] += d11[m]; C[m] += d9[m]
    endm = (edges & 10) != 0
    d13, d15 = nrm(b - a) * W[:, None], nrm(d - c) * W[:, None]
    m = endm & ((edges & 2) != 0)
    B[m] += d13[m]; C[m] -= d15[m]
    m = endm & ((edges & 8) != 0)
    A[m] -= d13[m]; D[m] += d15[m]
    xs = np.stack([A[:, 0], B[:, 0], C[:, 0], D[:, 0]], 1)
    zs = np.stack([A[:, 2], B[:, 2], C[:, 2], D[:, 2]], 1)
    i0 = np.clip(np.ceil((xs.min(1) + HALF) / 16), 0, R - 1).astype(int)
    i1 = np.clip(np.floor((xs.max(1) + HALF) / 16), 0, R - 1).astype(int)
    j0 = np.clip(np.ceil((zs.min(1) + HALF) / 16), 0, R - 1).astype(int)
    j1 = np.clip(np.floor((zs.max(1) + HALF) / 16), 0, R - 1).astype(int)
    ni, nj = np.maximum(i1 - i0 + 1, 0), np.maximum(j1 - j0 + 1, 0)
    cnt = ni * nj
    ok = (cnt > 0) & (cnt < 4000)
    pmin = np.zeros(R * R); pmax = np.full(R * R, 1024.0)
    smin = np.zeros(R * R); smax = np.full(R * R, 1024.0)
    target = raw.ravel().astype(float).copy(); divider = np.ones(R * R)
    touched = np.zeros(R * R, bool)
    pmax_src = np.full(R * R, -1)
    neg = ~edges
    idx_all = np.nonzero(ok)[0]
    # split the quads into batches of about `chunk` cell tests
    csum = np.cumsum(cnt[idx_all])
    starts = np.searchsorted(csum, np.arange(0, csum[-1] if len(csum) else 0, chunk))
    bounds = list(starts) + [len(idx_all)]
    for bi in range(len(bounds) - 1):
        sel = idx_all[bounds[bi]:bounds[bi + 1]]
        if not len(sel):
            continue
        k = np.repeat(sel, cnt[sel])
        first = np.repeat(np.cumsum(cnt[sel]) - cnt[sel], cnt[sel])
        local = np.arange(len(k)) - first
        gi = i0[k] + local % ni[k]
        gj = j0[k] + local // ni[k]
        px = gi * 16.0 - HALF
        pz = gj * 16.0 - HALF
        keep, d2, h = plane_at(a[k], b[k], c[k], d[k], neg[k], W[k], px, pz)
        if not keep.any():
            continue
        k, gi, gj, d2, h = k[keep], gi[keep], gj[keep], d2[keep], h[keep]
        cell = gj * R + gi
        hk = heights[k]
        inner = d2 <= w[k] ** 2
        lv = inner & ((hk & 1) != 0)
        if lv.any():
            np.maximum.at(pmin, cell[lv], h[lv])
            np.minimum.at(pmax, cell[lv], h[lv])
            np.add.at(target, cell[lv], 4 * h[lv])
            np.add.at(divider, cell[lv], 4.0)
            # remember which quad set the lowest level, for the report
            order = np.argsort(-h[lv])
            pmax_src[cell[lv][order]] = k[lv][order]
        m = inner & ((hk & 4) != 0)
        if m.any():
            np.minimum.at(pmax, cell[m], h[m])
        m = inner & ((hk & 16) != 0)
        if m.any():
            np.maximum.at(smin, cell[m], h[m])
        ring = ~inner & ((hk & 3) != 0)
        if ring.any():
            dd = np.sqrt(d2[ring]) - 5.656854
            wt = np.maximum(0.0, (np.sqrt(12.0 / np.maximum(0.187878788, dd)) * 0.5 - 0.5) * 4)
            np.add.at(target, cell[ring], h[ring] * wt)
            np.add.at(divider, cell[ring], wt)
        touched[cell[inner]] = True
    fin = target / divider
    fin = np.maximum(fin, smin)
    fin = np.minimum(fin, smax)
    fin = np.maximum(fin, pmin)
    fin = np.minimum(fin, pmax)
    fin = np.clip(np.floor(fin * 64) / 64, 0, 1023.984375)
    return {"final": fin.reshape(R, R), "touched": touched.reshape(R, R), "quads": (q, edges, heights, src),
            "pmax_src": pmax_src.reshape(R, R)}


def risk_places(net, sim, P, step=2.0):
    """Places where a piece's shaping plane runs far (over SPIKE m) outside the heights of its
    quad's corners somewhere the game would use it. The game only reads the plane at its 16 m
    grid points, so whether a spike shows is down to where the points fall; this tests every
    sloped quad on a fine grid, which finds the dangerous pieces whether or not a grid point
    happens to land in the bad part. Returns (x, z, how far out in metres, what), worst first."""
    q, edges, heights, src = sim["quads"]
    if not len(q):
        return []
    w, W = inner_width(q, heights, P)
    ys = q[:, :, 1]
    lo, hi = ys.min(1), ys.max(1)
    # only quads whose corners differ in height can have a plane that runs off; dig-only quads
    # (w = 0) are used only inside the quad, where the plane stays between its corners
    cand = np.nonzero((hi - lo > 1.0) & (w > 0))[0]
    out = {}
    neg = ~edges
    for k0 in range(0, len(cand), 2000):
        ks = cand[k0:k0 + 2000]
        x0 = q[ks, :, 0].min(1) - w[ks]; x1 = q[ks, :, 0].max(1) + w[ks]
        z0 = q[ks, :, 2].min(1) - w[ks]; z1 = q[ks, :, 2].max(1) + w[ks]
        ni = np.floor((x1 - x0) / step).astype(int) + 1
        nj = np.floor((z1 - z0) / step).astype(int) + 1
        cnt = ni * nj
        okk = cnt < 20000
        ks, x0, z0, ni, nj, cnt = ks[okk], x0[okk], z0[okk], ni[okk], nj[okk], cnt[okk]
        k = np.repeat(ks, cnt)
        rep = np.repeat(np.arange(len(ks)), cnt)
        local = np.arange(len(k)) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        px = x0[rep] + (local % ni[rep]) * step
        pz = z0[rep] + (local // ni[rep]) * step
        keep, d2, h = plane_at(q[k, 0], q[k, 1], q[k, 2], q[k, 3], neg[k], W[k], px, pz)
        keep &= d2 <= w[k] ** 2
        far = np.maximum(h - hi[k], lo[k] - h)
        bad = keep & (far > SPIKE)
        if not bad.any():
            continue
        for kk in np.unique(k[bad]):
            m = bad & (k == kk)
            j = np.argmax(np.where(m, far, -1))
            key = (round(px[j] / 32), round(pz[j] / 32))
            rise = float(min(far[j], 1024.0))
            if key not in out or out[key][2] < rise:
                out[key] = (float(px[j]), float(pz[j]), rise, f"{src[kk][0]} of {net_label(net, src[kk])}")
    return sorted(out.values(), key=lambda v: -v[2])


def net_label(net, src):
    kind, i = src
    if kind in ("seg", "slopetop"):
        s = net.segs[i]
        L = math.dist(net.nodes[s["a"]]["pos"][[0, 2]], net.nodes[s["b"]]["pos"][[0, 2]])
        return f"{s['prefab']} {L:.0f} m long"
    n = net.nodes[i]
    return f"node with " + ", ".join(net.segs[j]["prefab"] for j in n["segs"])


def heights_png(path):
    from PIL import Image
    return (np.asarray(Image.open(path)).astype(float) / 64.0)[::-1]


def simulate(paths, heightmap, P=None, with_risk=True):
    """The ground the game would show for these Move It files on this heightmap
    (a PNG path or an array in metres, south row first)."""
    P = dict(PARAMS, **(P or {}))
    raw = heights_png(heightmap) if isinstance(heightmap, str) else np.asarray(heightmap, float)
    t0 = time.time()
    net = Net(paths, P)
    Q = all_quads(net)
    sim = rasterise(Q, raw, P)
    sim["net"] = net
    sim["raw"] = raw
    sim["risk"] = risk_places(net, sim, P) if with_risk else []
    sim["floating"] = floating(net, sim["final"])
    sim["seconds"] = time.time() - t0
    return sim


# ---------------------------------------------------------------- judging a ground

def floating(net, fin, step=4.0, skip=16.0):
    """Ground and slope pieces that run more than FLOAT m above a ground `fin` (the game's
    ground between its 16 m points is taken as bilinear). The first and last 16 m of each piece
    are left out, since nodes shape the ground there, and so is the first quarter of a slope,
    which the game raises over the road. One place per piece, at its worst:
    (x, z, metres above the ground, piece)."""
    from scipy.ndimage import map_coordinates
    pts, owner = [], []
    for s in net.segs:
        if s["info"].kind not in ("ground", "slope"):
            continue
        A, B = net.nodes[s["a"]]["pos"], net.nodes[s["b"]]["pos"]
        L = math.dist(A[[0, 2]], B[[0, 2]])
        if L < 2 * skip + step:
            continue
        t = np.linspace(0, 1, int(L / step) + 1)
        d = t * L
        m = (d > skip) & (d < L - skip)
        if s["info"].kind == "slope":
            m &= t > 0.25
        if m.any():
            pts.append(bez_pos(make_bez(A, s["sd"], B, s["ed"]), t[m]))
            owner += [s["id"]] * int(m.sum())
    if not pts:
        return []
    P = np.concatenate(pts)
    owner = np.array(owner)
    f = P[:, 1] - map_coordinates(fin, [P[:, 2] / 16 + 540, P[:, 0] / 16 + 540], order=1, mode="nearest")
    out = []
    for sid in np.unique(owner[f > FLOAT]):
        k = np.nonzero(owner == sid)[0]
        k = k[np.argmax(f[k])]
        out.append((float(P[k, 0]), float(P[k, 2]), float(f[k]), net.segs[sid]["prefab"]))
    return sorted(out, key=lambda v: -v[2])


def feature_masks(fin, g):
    """Cells that are spikes (over SPIKE m above all eight neighbours), heaps (raised over HEAP m)
    and walls or trenches (raised or dug over RAISED m), with the size of each."""
    from scipy.ndimage import maximum_filter
    f = fin - g
    fp = np.ones((3, 3), bool)
    fp[1, 1] = False
    spike = fin - maximum_filter(fin, footprint=fp, mode="nearest")
    return {"spike": (spike > SPIKE, spike), "heap": (f > HEAP, f), "wall": (np.abs(f) > RAISED, np.abs(f))}


def features(fin, g):
    """The masks of feature_masks as lists of places (x, z, size), one at the worst cell of each
    connected group of cells."""
    from scipy.ndimage import label, maximum_position
    out = {}
    for name, (mask, val) in feature_masks(fin, g).items():
        lab, n = label(mask)
        places = []
        if n:
            for (j, i) in maximum_position(val, lab, range(1, n + 1)):
                places.append(((i - 540) * 16.0, (j - 540) * 16.0, float(val[j, i])))
        out[name] = places
    return out


def near_mask(mask, near=NEAR):
    """Cells within `near` metres of a cell of `mask`."""
    from scipy.ndimage import binary_dilation
    r = int(near // 16)
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    return binary_dilation(mask, structure=(xx * xx + yy * yy) * 256 <= near * near)


def match(places, mask_found, mask_wanted, extra=()):
    """For the places of one ground (`places`, wanted) and the cells of the same kind in the other
    (`mask_found`): how many places have such a cell within NEAR m. Also returns the function
    used to count false alarms the other way round."""
    nf = near_mask(mask_found)
    for x, z, _ in extra:
        i, j = int(round(x / 16 + 540)), int(round(z / 16 + 540))
        nf[max(j - 2, 0):j + 3, max(i - 2, 0):i + 3] = True
    hit = sum(1 for x, z, _ in places if nf[int(round(z / 16 + 540)), int(round(x / 16 + 540))])
    return hit


def measured(name):
    """NAME is good, laneD or tunnels as measured in the Map Editor, or NAME_city for the same
    build measured with a city's fine ground on all 81 tiles (use with --detail all)."""
    from PIL import Image  # noqa: F401
    city = name.endswith("_city")
    if city:
        name = name[:-5]
    g = heights_png(os.path.join(MEASURED, f"{name}_heightmap.png"))
    p = os.path.join(MEASURED, f"{name}_terrain.npz")
    if city:
        fin = np.load(os.path.join(MEASURED, f"{name}_city.npy"))
    else:
        fin = np.load(p)["final"] if os.path.exists(p) else np.load(os.path.join(MEASURED, f"{name}_final.npy"))
    files = [os.path.join(MEASURED, f"{name}_roads.xml"), os.path.join(MEASURED, f"{name}_railways.xml")]
    return files, g, fin


def compare(sim, g, fin, mask=None, label="", quiet=False):
    """Correlation and error between simulated and measured change, over the cells the network
    touches (in either), and whether each measured feature is found."""
    ds, dm = sim["final"] - g, fin - g
    net_cells = sim["touched"] | (np.abs(dm) > 0.5)
    if mask is not None:
        net_cells &= mask
    a, b = ds[net_cells], dm[net_cells]
    # spikes are judged on their own; keep them out of the fit of the ordinary shaping
    sane = (np.abs(a) < 100) & (np.abs(b) < 100)
    r = float(np.corrcoef(a[sane], b[sane])[0, 1]) if sane.sum() > 2 else float("nan")
    rmse = float(np.sqrt(np.mean((a[sane] - b[sane]) ** 2)))
    mae = float(np.median(np.abs(a[sane] - b[sane])))
    fs, fm = features(sim["final"], g), features(fin, g)
    ms, mm = feature_masks(sim["final"], g), feature_masks(fin, g)
    if mask is not None:
        inm = lambda L: [p for p in L if mask[int(round(p[1] / 16 + 540)), int(round(p[0] / 16 + 540))]]
        fs = {k: inm(v) for k, v in fs.items()}
        fm = {k: inm(v) for k, v in fm.items()}
    risk = [(x, z, r_) for x, z, r_, _ in sim.get("risk", [])]
    if mask is not None:
        risk = inm(risk)
    res = {"r": r, "rmse": rmse, "median_err": mae, "cells": int(sane.sum())}
    for k in ("spike", "heap", "wall"):
        # found: a measured place with a simulated cell of the same kind within NEAR m;
        # false alarm: a simulated place with no measured cell of that kind within NEAR m
        res[k] = (match(fm[k], ms[k][0], None), len(fm[k]), len(fs[k]) - match(fs[k], mm[k][0], None))
    # spikes again, counting the spike risks as well as the simulated spikes
    # (a risk that the game did not show as a spike is not wrong: the grid points missed it)
    res["spike_or_risk"] = (match(fm["spike"], ms["spike"][0], None, extra=risk), len(fm["spike"]),
                            len(risk) - match(risk, mm["spike"][0], None))
    fl_m = floating(sim["net"], fin)
    fl_s = sim["floating"]
    if mask is not None:
        fl_m, fl_s = inm(fl_m), inm(fl_s)

    def near(a, b):
        return sum(1 for p in a if any(math.dist(p[:2], q[:2]) < NEAR for q in b))
    res["floating"] = (near(fl_m, fl_s), len(fl_m), len(fl_s) - near(fl_s, fl_m))
    if not quiet:
        print(f"  {label}: {res['cells']} cells, correlation {r:.3f}, rms error {rmse:.2f} m, "
              f"median error {mae:.2f} m")
        for k, what in (("spike", "spikes"), ("heap", f"heaps over {HEAP:g} m"),
                        ("wall", f"walls or trenches over {RAISED:g} m"),
                        ("floating", f"pieces floating over {FLOAT:g} m")):
            hit, n, false = res[k]
            print(f"    measured {what}: {n}, found within {NEAR:g} m: {hit}, false alarms: {false}")
        hit, n, quiet_risks = res["spike_or_risk"]
        print(f"    measured spikes with a simulated spike or a spike risk within {NEAR:g} m: {hit} of {n}; "
              f"spike risks the game's grid happened to miss: {quiet_risks} of {len(risk)}")
    return res


def stats(fin, g):
    from scipy.ndimage import maximum_filter
    f = fin - g
    fp = np.ones((3, 3), bool)
    fp[1, 1] = False
    spike = fin - maximum_filter(fin, footprint=fp, mode="nearest")
    return {"spikes": int((spike > SPIKE).sum()), "raised": int((f > RAISED).sum()),
            "dug": int((f < -RAISED).sum()), "max_up": float(f.max())}


# ---------------------------------------------------------------- fitting

def fit(names=("good", "laneD", "tunnels")):
    """Coordinate descent over the unknown constants, scored by the summed rms error of the
    change of the ground on half the map (a 1 km checkerboard) in each measured build; then the
    best is tested on the other half."""
    data = [(n,) + measured(n) for n in names]
    ii, jj = np.meshgrid(np.arange(R), np.arange(R))
    half = (((ii * 16) // 1000 + (jj * 16) // 1000) % 2) == 0
    choices = {"detail": ("none", "centre", "all"), "tunnel_top": (5.0, 6.0, 7.5, 9.0, 10.5),
               "slope_start": (10.0, 11.5, 12.5, 13.5, 15.0), "lower_off": (-0.5, -1.5, -3.0)}
    seen = {}

    def score(P):
        key = tuple(sorted(P.items()))
        if key not in seen:
            s = 0.0
            for name, files, g, fin in data:
                sim = simulate(files, g, P, with_risk=False)
                s += compare(sim, g, fin, mask=half, quiet=True)["rmse"]
            seen[key] = s
            print(f"  {P}: summed rms error on the fitting half {s:.3f}", flush=True)
        return seen[key]
    best = {k: PARAMS.get(k, v[0]) for k, v in choices.items()}
    for _ in range(2):
        for k, vals in choices.items():
            best[k] = min(vals, key=lambda v: score(dict(best, **{k: v})))
    print(f"best: {best}")
    for name, files, g, fin in data:
        sim = simulate(files, g, best)
        compare(sim, g, fin, mask=~half, label=f"{name}, testing half")
    return best


# ---------------------------------------------------------------- plots

PLACES = {"portal_laneD_rail": (-2928, 1260), "stadium_rail_wall": (-2800, 850), "ngauranga": (-600, 3000),
          "terrace_tunnel": (-4040, -2135), "road_tunnel_short_slopes": (-2675, -3676),
          "portal_short_slope_south": (660, -5990)}


def plot(sim, g, fin, outdir, name, places=PLACES, size=40):
    from PIL import Image, ImageDraw
    os.makedirs(outdir, exist_ok=True)
    for pname, (x, z) in places.items():
        i, j = int(round(x / 16 + 540)), int(round(z / 16 + 540))
        sl = (slice(max(j - size, 0), j + size), slice(max(i - size, 0), i + size))
        dm, ds = (fin - g)[sl][::-1], (sim["final"] - g)[sl][::-1]
        sc = 6

        def colour(a):
            a = np.clip(a / 15.0, -1, 1)
            rgb = np.zeros(a.shape + (3,), np.uint8)
            rgb[..., 0] = (255 * np.clip(1 + np.minimum(a, 0), 0, 1)).astype(np.uint8)
            rgb[..., 1] = (255 * (1 - np.abs(a))).astype(np.uint8)
            rgb[..., 2] = (255 * np.clip(1 - np.maximum(a, 0), 0, 1)).astype(np.uint8)
            return Image.fromarray(rgb).resize((a.shape[1] * sc, a.shape[0] * sc), Image.NEAREST)
        im = Image.new("RGB", (dm.shape[1] * sc * 2 + 10, dm.shape[0] * sc + 40), "white")
        im.paste(colour(dm), (0, 40))
        im.paste(colour(ds), (dm.shape[1] * sc + 10, 40))
        dr = ImageDraw.Draw(im)
        dr.text((5, 5), f"{name} {pname} x {x} z {z}: measured (left) and simulated (right) change of the ground", fill="black")
        dr.text((5, 20), "red raised, blue dug, white 0, full colour 15 m; 16 m cells, north up", fill="black")
        shrink_shots.save_agent(im, os.path.join(outdir, f"{name}_{pname}.jpg"))
        # a cross-section through the place, west to east
        row = j
        xs = np.arange(sl[1].start, sl[1].stop)
        prof = Image.new("RGB", (len(xs) * sc, 300), "white")
        pd = ImageDraw.Draw(prof)
        seg = [g[row, xs], fin[row, xs], sim["final"][row, xs]]
        lo = min(s.min() for s in seg) - 2
        hi = max(min(s.max(), lo + 200) for s in seg) + 2
        for s, colr in zip(seg, ("grey", "black", "red")):
            pts = [(k * sc + sc // 2, 290 - (min(v, hi) - lo) / (hi - lo) * 270) for k, v in enumerate(s)]
            pd.line(pts, fill=colr, width=2)
        pd.text((5, 5), f"west-east section at z {z}: heightmap grey, game black, simulation red; {lo:.0f}-{hi:.0f} m", fill="black")
        shrink_shots.save_agent(prof, os.path.join(outdir, f"{name}_{pname}_section.jpg"))


# ---------------------------------------------------------------- command line

def report(sim, g):
    s = stats(sim["final"], g)
    print(f"  simulated in {sim['seconds']:.1f} s: spikes {s['spikes']}, cells raised over {RAISED:g} m {s['raised']}, "
          f"dug over {RAISED:g} m {s['dug']}, highest rise {s['max_up']:.1f} m")
    risk = sim["risk"]
    print(f"  spike risks (a piece's shaping plane runs far outside its corners): {len(risk)}")
    for x, z, rise, what in risk[:20]:
        print(f"    x {x:7.0f}, z {z:7.0f}  up to {rise:.0f} m  {what}")
    fl = sim["floating"]
    print(f"  ground pieces floating over {FLOAT:g} m above the ground: {len(fl)}")
    for x, z, up, what in fl[:10]:
        print(f"    x {x:7.0f}, z {z:7.0f}  {up:.1f} m up  {what}")
    return s


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xml", action="append", help="a Move It file (give both)")
    ap.add_argument("--heightmap", default=HEIGHTMAP)
    ap.add_argument("--measured", help="a build measured in the game, from shots/measured/")
    ap.add_argument("--out", help="save the simulated ground (metres, south row first) to this .npz")
    ap.add_argument("--plot", help="draw measured against simulated ground for a few places into this folder")
    ap.add_argument("--fit", action="store_true", help="fit the unknown constants on half the map")
    ap.add_argument("--detail", choices=("none", "centre", "all"), help="which tiles have detail heights")
    a = ap.parse_args(argv)
    P = {"detail": a.detail} if a.detail else {}
    if a.fit:
        fit()
        return 0
    if a.measured:
        files, g, fin = measured(a.measured)
        sim = simulate(files, g, P)
        print(f"=== {a.measured}: simulated against the game's ground ===")
        report(sim, g)
        m = stats(fin, g)
        print(f"  the game: spikes {m['spikes']}, cells raised over {RAISED:g} m {m['raised']}, "
              f"dug over {RAISED:g} m {m['dug']}, highest rise {m['max_up']:.1f} m")
        compare(sim, g, fin, label="whole map")
        if a.plot:
            plot(sim, g, fin, a.plot, a.measured)
    else:
        files = a.xml or [os.path.join(ROOT, f) for f in FILES]
        sim = simulate(files, a.heightmap, P)
        g = sim["raw"]
        print("=== the simulated ground ===")
        report(sim, g)
    if a.out:
        np.savez_compressed(a.out, final=sim["final"], heightmap=sim["raw"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
