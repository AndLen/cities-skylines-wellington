"""The real structure of the roads and railways, for the network build.

structure.py works out from LINZ's LiDAR where each road and railway really runs on the ground,
on an embankment, in a cutting, on a bridge or in a tunnel, and how high its surface is, and saves
it in "true scale/Wellington structure.json". OpenStreetMap marks the places where a road crosses a
railway on the level (railway=level_crossing nodes, kept in cache/osm/level_crossings.json). This
module reads both and answers what the build asks of them:

  Real.along(pts, ...)     the real class and surface every few metres along one of the build's
                           lines, matched to the nearest real line of the same mode (road or rail)
                           that runs the same way, preferring the same OpenStreetMap way
  Real.level_crossing(p)   whether OpenStreetMap has a level crossing near a point
  Real.ground(x, z)        the heightmap's ground, which is what netbuild builds against

separate.fix_crossings uses it to size the bridge it adds where two lines cross (only with
make_networks.py --size-bridges, which doesn't pass the checks yet), and annotate() gives each way
its real classes and surface ("real"), from which netbuild stands bridges on their real decks.

The structure is a measurement and can be wrong. Tunnel surfaces are interpolated between the
portals, so only the bridge, grade, cutting, embankment and covered classes are used. A sample
counts only when it lies within MATCH metres of the built line and runs the same way, so a line
separate.py moved off its real one, or a road over a railway, doesn't pick up the other's class.
"""
import json
import math
import os

import numpy as np
from scipy.spatial import cKDTree

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STRUCTURE = os.path.join(ROOT, "true scale", "Wellington structure.json")
LEVEL = "level_crossings"            # the Overpass cache name, in cache/osm
LEVEL_QUERY = '[out:json][timeout:180];(node["railway"="level_crossing"]({b}););out;'
CLASSES = ["grade", "embankment", "cutting", "bridge", "tunnel", "covered"]
GROUND = {CLASSES.index(c) for c in ("grade", "embankment", "cutting", "covered")}
BRIDGE = CLASSES.index("bridge")
TUNNEL = CLASSES.index("tunnel")
NONE = -1
MATCH = 14.0        # a real sample this close to a built point, running the same way, is its line
                    # (real metres: Real scales it by the map's scale)
ALIGN = 0.8         # cosine of the widest angle between the two that still counts as the same way
STEP = 4.0          # metres between the points along a built line that are matched


def level_crossings(frame):
    """OpenStreetMap's level crossings as game (x, z), from the cache when its box covers the
    frame's, or asked of the Overpass server (which grows the cache to cover both)."""
    import make_map as mm
    data = mm.overpass(LEVEL, LEVEL_QUERY, mm.frame(frame.lat, frame.lon, frame.scale))
    pts = [frame.xz(e) for e in data["elements"] if e.get("type") == "node"]
    return np.array(pts, float).reshape(-1, 2)


def input_hashes():
    """What the build's cached stage must be keyed by when it uses the real structure."""
    import buildcache
    out = []
    for p in (STRUCTURE, os.path.join(ROOT, "cache", "osm", LEVEL + ".json")):
        out.append(buildcache.file_hash(p) if os.path.exists(p) else "missing " + os.path.basename(p))
    return out


class Real:
    """The real structure, the level crossings and the heightmap's ground, ready to be asked."""

    def __init__(self, frame, path=STRUCTURE, level=True):
        """level=False leaves out the level crossings (only fix_crossings asks for them), so a
        build that doesn't size bridges never goes to the Overpass server for them."""
        self.frame = frame
        # structure.json is in the true-scale map's game coordinates: on another map each sample
        # moves there with frame.from_true, and the match reach grows with the map's scale.
        # Heights are never scaled. Samples that land off the map, and parts of the map past the
        # LiDAR (1.75x reaches a few hundred metres further south than structure.json), simply
        # match nothing.
        self.match = MATCH * frame.scale
        self.lc = level_crossings(frame) if level else np.zeros((0, 2))
        self.lc_tree = cKDTree(self.lc) if len(self.lc) else None
        if not path or not os.path.exists(path):
            self.tree = None
            return
        ways = json.load(open(path, encoding="utf-8"))["ways"]
        P, T, C, S, R, O = [], [], [], [], [], []
        for w in ways:
            x, z = np.array(w["x"], float), np.array(w["z"], float)
            if len(x) < 2:
                continue
            x, z = frame.from_true(x, z)
            x, z = np.asarray(x, float), np.asarray(z, float)
            tx, tz = np.gradient(x), np.gradient(z)
            n = np.maximum(np.hypot(tx, tz), 1e-9)
            cls = np.full(len(x), NONE, np.int8)
            for (i, c), nxt in zip(w["classes"], [c[0] for c in w["classes"][1:]] + [len(x)]):
                cls[i:nxt] = CLASSES.index(c) if c in CLASSES else NONE
            P.append(np.stack([x, z], 1)); T.append(np.stack([tx / n, tz / n], 1)); C.append(cls)
            S.append(np.array([np.nan if v is None else v for v in w["surface"]], float))
            R.append(np.full(len(x), w["mode"] == "rail")); O.append(np.full(len(x), int(w["id"]), np.int64))
        self.P, self.T, self.cls = np.concatenate(P), np.concatenate(T), np.concatenate(C)
        self.surf, self.rail, self.osm = np.concatenate(S), np.concatenate(R), np.concatenate(O)
        self.tree = {m: cKDTree(self.P[self.rail == m]) for m in (True, False)}
        self.idx = {m: np.nonzero(self.rail == m)[0] for m in (True, False)}

    def ground(self, x, z):
        return self.frame.ground(x, z)

    def level_crossing(self, p, within):
        return self.lc_tree is not None and bool(self.lc_tree.query_ball_point(p, within))

    def along(self, pts, osm=None, rail=False, step=STEP):
        """(arc, class, surface) every step metres along the polyline pts: the class index into
        CLASSES (NONE where no real line matches) and the real surface (NaN there)."""
        P = np.asarray(pts, float)
        seg = np.hypot(*np.diff(P, axis=0).T)
        s = np.concatenate([[0], np.cumsum(seg)])
        n = max(2, int(math.ceil(s[-1] / step)) + 1)
        sv = np.linspace(0, s[-1], n)
        Q = np.stack([np.interp(sv, s, P[:, 0]), np.interp(sv, s, P[:, 1])], 1)
        cls = np.full(n, NONE, np.int8)
        surf = np.full(n, np.nan)
        if self.tree is None or not len(self.idx[rail]):
            return sv, cls, surf
        T = np.gradient(Q, axis=0)
        T /= np.maximum(np.hypot(T[:, 0], T[:, 1]), 1e-9)[:, None]
        k = 12
        d, j = self.tree[rail].query(Q, k=k, distance_upper_bound=self.match)
        idx = self.idx[rail]
        best = np.full(n, -1)
        for prefer_same in ((True, False) if osm else (False,)):
            for r in range(k):
                ok = np.isfinite(d[:, r]) & (best < 0)
                if not ok.any():
                    continue
                g = idx[np.minimum(j[:, r], len(idx) - 1)]
                ok &= np.abs(np.sum(self.T[g] * T, 1)) >= ALIGN
                if prefer_same:
                    ok &= self.osm[g] == osm
                best[ok] = g[ok]
        hit = best >= 0
        cls[hit] = self.cls[best[hit]]
        surf[hit] = self.surf[best[hit]]
        return sv, cls, surf


def annotate(ways, real):
    """Give each way "real": (arc, class, surface) along it, as Real.along makes them, for
    netbuild. Tunnels get none: their real surface is the least certain part of the structure,
    and portals.py plans them from it already."""
    if real is None or real.tree is None:
        return ways
    for w in ways:
        if w["tunnel"] or len(w["pts"]) < 2:
            continue
        sv, cls, surf = real.along(w["pts"], w.get("osm"), w["kind"] == "Train Track")
        if (cls != NONE).any():
            w["real"] = (sv, cls, surf, float(sv[-1]))
    return ways


def _real(w, length=None):
    """Way w's real structure, if it still fits the way: portals.py trims the ways next to a
    portal, which moves every arc along them, so a way whose length has changed since it was
    annotated has none."""
    r = w.get("real")
    if r is None or (length is not None and abs(length - r[3]) > 0.5):
        return None
    return r


def class_between(w, s0, s1, length=None):
    """The real class that covers most of way w between arcs s0 and s1, or None if the way has
    no real structure there or no class covers at least half of it. length is the way's length
    now (see _real)."""
    r = _real(w, length)
    if r is None:
        return None
    sv, cls, _, _ = r
    m = (sv >= min(s0, s1) - 1e-6) & (sv <= max(s0, s1) + 1e-6)
    if not m.any():
        m = np.zeros(len(sv), bool); m[int(np.argmin(np.abs(sv - (s0 + s1) / 2)))] = True
    c = cls[m]
    c = c[c != NONE]
    if not len(c) or 2 * len(c) < m.sum():
        return None
    vals, counts = np.unique(c, return_counts=True)
    best = int(vals[int(np.argmax(counts))])
    return CLASSES[best] if 2 * counts.max() >= m.sum() else None


def surface_at(w, s, length=None):
    """The real surface of way w at arc s, or NaN."""
    r = _real(w, length)
    if r is None:
        return math.nan
    sv, _, surf, _ = r
    i = int(np.argmin(np.abs(sv - s)))
    return float(surf[i]) if abs(sv[i] - s) <= STEP else math.nan


def ground_surface_at(w, s, length=None):
    """The real surface of way w at arc s where it really runs on the ground (grade, embankment,
    cutting or covered), or NaN: on a real bridge or in a tunnel, or where nothing is known."""
    r = _real(w, length)
    if r is None:
        return math.nan
    sv, cls, surf, _ = r
    i = int(np.argmin(np.abs(sv - s)))
    if abs(sv[i] - s) > STEP or int(cls[i]) not in GROUND:
        return math.nan
    return float(surf[i])


def deck_along(w, length=None):
    """(arcs, heights) of the real deck along way w: its surface where the real class is bridge,
    or None if it has no real bridge."""
    r = _real(w, length)
    if r is None:
        return None
    sv, cls, surf, _ = r
    m = (cls == BRIDGE) & np.isfinite(surf)
    return (sv[m], surf[m]) if m.any() else None
