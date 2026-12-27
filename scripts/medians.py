"""Where SH1 and SH2's concrete median wall goes, for the Wellington Bridge mod to draw.

    python scripts/medians.py                      from the built true-scale Move It roads file
    python scripts/medians.py --dump shots/dump.json   from a dump of the running game instead

The default build makes SH1 and SH2 out of pairs of one-way pieces (Two Lane Highway, Highway,
Four Lane Highway and their Elevated, Bridge and Slope versions). Real Wellington has a slim
concrete wall in a sealed median between them. Changing the one-way pieces would put a wall on
every lone carriageway too, so instead the mod draws the wall itself along the paths this script
works out (mod/Handlers_Medians.cs, "game.py medians set").

A path runs midway between the inner lane edges of two opposite carriageway pieces, wherever
  - the two run the opposite way, side by side (the opposite carriageway on the driver's right,
    since the map drives on the left), within 15 degrees of parallel,
  - their inner lane edges are no more than MAX_GAP apart (two Highways whose edges just meet
    are 10 m apart; where the build has pulled the carriageways further apart, as in the lower
    Ngauranga Gorge, there is ground between them and no wall is drawn),
  - their heights differ by no more than MAX_DY (where the real motorway splits into two levels
    there is a retaining wall instead; the strip is drawn sloping from one height to the other),
  - neither is a tunnel piece (the Terrace Tunnel has only a painted line), and
  - both lie along one of the real wall's stretches (STRETCHES), worked out from OpenStreetMap's
    SH1 and SH2 ways in cache/osm/roads.json: the urban motorway from Bowen Street to Ngauranga,
    the Ngauranga Gorge up to Johnsonville, and SH2 from Ngauranga past Petone to Melling, less
    Ngauranga's grass islands (NO_WALL).
OpenStreetMap does not map the wall itself here (checked 6 December 2026: around SH1 and SH2 it
has only fences, kerbs and four short jersey barriers at the Terrace Tunnel's south portal), so
the stretches come from what is known of the real road. If cache/osm/median_barriers.json is
there (fetched with --osm-barriers), the script reports how much of each path lies on a mapped
barrier, so a future OpenStreetMap edit shows.

Each path is a chain of cubic beziers in game coordinates (x east, y up, z north), the height the
mean of the two carriageways' heights, each piece at most 64 m long, with the base strip's width
from inner lane edge to inner lane edge, capped at MAX_STRIP. The output, "true scale/Wellington
medians.json", and its preview, "true scale/Wellington medians preview.png", depend only on the
inputs, so a rebuild gives the same files.
"""
import argparse
import hashlib
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial import cKDTree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_net as cn
import maps

ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "true scale", "Wellington medians.json")
PREVIEW = os.path.join(ROOT, "true scale", "Wellington medians preview.png")
OSM = os.path.join(ROOT, "cache", "osm")

# the paired pieces, and how far each one's outer lane edge sits from its centre line, from the
# game's own lanes in shots/dump.json (lane centres at +-2.3, -4/0/4 and +-2/+-5.7 m; lanes 4.6,
# 4 and 3.7 m wide)
LANE_EDGE = {"Two Lane Highway": 4.6, "Highway": 6.0, "Four Lane Highway": 7.55}
MAX_GAP = 10.0     # inner lane edge to inner lane edge (m); two Highways whose edges just meet are 10 m
MIN_GAP = 0.5      # less than this and the lanes themselves overlap: not a median
MAX_DY = 1.0       # the two carriageways' heights may differ by this much (m); the strip slopes 1 in 3 at most
MAX_ANGLE = 15.0   # degrees from antiparallel
MAX_STRIP = 10.0    # the base strip covers the whole gap between the inner lane edges, hiding the overlapping gravel shoulders (m)
STEP = 2.0         # sample spacing along each carriageway (m)
PIECE = 64.0       # longest bezier piece (m)
FIT_TOL = 0.2      # a piece is split until its bezier is this close to the path (m)
MIN_RUN = 30.0     # shorter runs are dropped (m)
JOIN_GAP = 12.0    # runs on one chain this close are joined (m)
NEAR_OSM = 40.0    # a carriageway sample this close to a stretch's OpenStreetMap way is on it (m)

# OpenStreetMap ways of each stretch, clipped to the stretch (game coordinates of the true-scale map)
STRETCHES = [
    # SH1, Wellington Urban Motorway: from Bowen Street, where the two carriageways come back
    # together north of the separate roads to the Terrace Tunnel, to Ngauranga
    {"name": "SH1 Bowen Street to Ngauranga", "ref": "SH 1", "highway": ("motorway",),
     "names": ("Wellington Urban Motorway",), "clip": lambda x, z: z > -1500},
    # SH1 up the Ngauranga Gorge (unnamed motorway ways, then Centennial Highway) to the
    # Johnsonville ramps
    {"name": "SH1 Ngauranga Gorge", "ref": "SH 1", "highway": ("motorway", "trunk"),
     "names": (None, "Centennial Highway"), "clip": lambda x, z: z < 3480},
    # SH2 from Ngauranga along the harbour to Petone (Hutt Road) and on to Melling (Western Hutt
    # Road); north of Melling the median is grass with a steel barrier
    {"name": "SH2 Ngauranga to Melling", "ref": "SH 2", "highway": ("motorway", "trunk"),
     "names": ("Wellington Urban Motorway", "Hutt Road", "Western Hutt Road"), "clip": lambda x, z: x < 6180},
]
# places without a wall although on a stretch: Ngauranga's grass islands, where SH1 and SH2 part
NO_WALL = [
    {"name": "Ngauranga interchange", "box": (-960, 2140, -380, 2700)},
]


# ---------------------------------------------------------------- inputs
M_PER_DEG = 111320.0   # netbuild.Frame's conversion


def frame_xz(g):
    """A latitude/longitude point in the true-scale map's game coordinates (netbuild.Frame.xz)."""
    m = maps.get(maps.TRUE)
    k = math.cos(math.radians(m.lat))
    return ((g["lon"] - m.lon) * M_PER_DEG * k, (g["lat"] - m.lat) * M_PER_DEG)


def stretch_points(roads_json):
    """Points every 5 m along each stretch's OpenStreetMap ways: a KD-tree per stretch."""
    data = json.load(open(roads_json, encoding="utf-8"))
    trees = []
    for st in STRETCHES:
        pts = []
        for e in data["elements"]:
            t = e.get("tags", {})
            if t.get("ref") != st["ref"] or t.get("highway") not in st["highway"] or t.get("name") not in st["names"]:
                continue
            if t.get("tunnel") == "yes" or "geometry" not in e:
                continue
            P = [frame_xz(g) for g in e["geometry"]]
            for a, b in zip(P, P[1:]):
                n = max(1, int(math.dist(a, b) / 5))
                for i in range(n + 1):
                    x, z = a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n
                    if st["clip"](x, z):
                        pts.append((x, z))
        trees.append(cKDTree(np.array(pts)) if pts else None)
    return trees


def carriageways(net):
    """The paired one-way motorway pieces (not tunnels), each sampled every STEP metres along its
    direction of travel: points (n, 3), unit travel directions in plan (n, 2) and the piece."""
    out = []
    for s in net["segments"]:
        base = cn.base_name(s["prefab"])
        if base not in LANE_EDGE or cn.kind_of(s["prefab"]) == "tunnel":
            continue
        P = cn.bezier(s["bez"], 400)
        L = float(np.linalg.norm(np.diff(P[:, [0, 2]], axis=0), axis=1).sum())
        n = max(2, int(math.ceil(L / STEP)) + 1)
        P = cn.bezier(s["bez"], n)
        # a one-way piece drives from its start node to its end node when it has Invert (CLAUDE.md)
        invert = "Invert" in (s.get("flags") or "")
        if not invert:
            P = P[::-1]
        D = np.gradient(P[:, [0, 2]], axis=0)
        D /= np.maximum(1e-9, np.linalg.norm(D, axis=1))[:, None]
        start, end = (s["a"], s["b"]) if invert else (s["b"], s["a"])
        out.append({"id": s["id"], "prefab": s["prefab"], "base": base, "edge": LANE_EDGE[base], "hw": float(s["halfWidth"]),
                    "P": P, "D": D, "start": start, "end": end})
    return out


# ---------------------------------------------------------------- pairing
def pair_samples(cws, stretch_trees):
    """For every sample of every carriageway, its partner across the median (or none): the
    nearest sample of another carriageway on the driver's right, running the other way."""
    allP = np.concatenate([c["P"][:, [0, 2]] for c in cws])
    owner = np.concatenate([np.full(len(c["P"]), i) for i, c in enumerate(cws)])
    index = np.concatenate([np.arange(len(c["P"])) for c in cws])
    tree = cKDTree(allP)
    cos_max = math.cos(math.radians(MAX_ANGLE))
    reach = max(LANE_EDGE.values()) * 2 + MAX_GAP + 2
    for i, c in enumerate(cws):
        n = len(c["P"])
        c["mid"] = np.full((n, 3), np.nan)
        c["width"] = np.full(n, np.nan)
        c["partner"] = np.full(n, -1)
        c["why"] = [None] * n
        c["gap"] = np.full(n, np.nan)
        c["dy"] = np.full(n, np.nan)
        c["cross"] = np.full(n, np.nan)
        for k in range(n):
            p, d = c["P"][k], c["D"][k]
            right = np.array([d[1], -d[0]])       # x east, z north: the driver's right
            best = None
            for j in tree.query_ball_point(p[[0, 2]], reach):
                o = owner[j]
                if o == i:
                    continue
                q = cws[o]["P"][index[j]]
                dq = cws[o]["D"][index[j]]
                if float(np.dot(d, dq)) > -cos_max:
                    continue
                v = q[[0, 2]] - p[[0, 2]]
                lat, along = float(np.dot(v, right)), float(np.dot(v, d))
                if lat <= 0 or abs(along) > STEP:
                    continue
                if best is None or lat < best[0]:
                    best = (lat, o, index[j], q)
            if best is None:
                c["why"][k] = "alone"
                continue
            lat, o, kk, q = best
            gap = lat - c["edge"] - cws[o]["edge"]
            c["gap"][k], c["dy"][k] = gap, p[1] - q[1]
            if gap > MAX_GAP:
                c["why"][k] = "apart"
                continue
            if gap < MIN_GAP:
                c["why"][k] = "lanes overlap"
                continue
            if abs(p[1] - q[1]) > MAX_DY:
                c["why"][k] = "heights differ"
                continue
            m = p[[0, 2]] + right * (c["edge"] + gap / 2)
            if not on_stretch(p, q, stretch_trees):
                c["why"][k] = "no wall here"
                continue
            c["mid"][k] = (m[0], (p[1] + q[1]) / 2, m[1])
            c["width"][k] = min(gap, MAX_STRIP)
            c["cross"][k] = q[1] - p[1]     # right side (the partner) less left side (this one)
            c["partner"][k] = o
            c["why"][k] = "wall"


def on_stretch(p, q, stretch_trees):
    for box in NO_WALL:
        x0, z0, x1, z1 = box["box"]
        mx, mz = (p[0] + q[0]) / 2, (p[2] + q[2]) / 2
        if x0 <= mx <= x1 and z0 <= mz <= z1:
            return False
    for t in stretch_trees:
        if t is None:
            continue
        if t.query(p[[0, 2]])[0] <= NEAR_OSM and t.query(q[[0, 2]])[0] <= NEAR_OSM:
            return True
    return False


def one_side(cws):
    """Each pair of carriageways would give the median twice, once from each side. Colour the
    graph of pairs in two (the two directions of travel) and keep the side that takes colour 0
    in each group, the first piece by id."""
    links = {i: set() for i in range(len(cws))}
    for i, c in enumerate(cws):
        for o in set(int(v) for v in c["partner"] if v >= 0):
            links[i].add(o)
            links[o].add(i)
    colour = {}
    for s in sorted(range(len(cws)), key=lambda i: cws[i]["id"]):
        if s in colour or not links[s]:
            continue
        colour[s] = 0
        todo = [s]
        while todo:
            a = todo.pop()
            for b in sorted(links[a]):
                if b not in colour:
                    colour[b] = 1 - colour[a]
                    todo.append(b)
    return [i for i in range(len(cws)) if colour.get(i) == 0]


def chains(cws, keep):
    """The kept carriageways strung into chains along their direction of travel, piece to piece
    through shared nodes (at a fork, the straightest kept piece that has a median)."""
    keep = set(keep)
    by_start = {}
    for i in keep:
        by_start.setdefault(cws[i]["start"], []).append(i)
    nxt, has_prev = {}, set()
    for i in sorted(keep, key=lambda i: cws[i]["id"]):
        cands = [j for j in by_start.get(cws[i]["end"], []) if j != i]
        if not cands:
            continue
        d = cws[i]["D"][-1]
        j = max(cands, key=lambda j: (float(np.dot(d, cws[j]["D"][0])), -cws[j]["id"]))
        if j in has_prev:
            continue
        nxt[i] = j
        has_prev.add(j)
    out, seen = [], set()
    for i in sorted(keep, key=lambda i: cws[i]["id"]):
        if i in has_prev or i in seen:
            continue
        ch = []
        while i is not None and i not in seen:
            seen.add(i)
            ch.append(i)
            i = nxt.get(i)
        out.append(ch)
    for i in sorted(keep, key=lambda i: cws[i]["id"]):     # loops with no start
        if i not in seen:
            ch = []
            while i is not None and i not in seen:
                seen.add(i)
                ch.append(i)
                i = nxt.get(i)
            out.append(ch)
    return out


def runs(cws, chain):
    """The stretches of a chain where the median has a wall: lists of (point, strip width,
    height across, partner prefab, own prefab)."""
    pts = []
    for i in chain:
        c = cws[i]
        for k in range(len(c["P"])):
            pts.append((c["mid"][k], c["width"][k], c["cross"][k],
                        cws[c["partner"][k]]["prefab"] if c["partner"][k] >= 0 else None, c["prefab"], c["P"][k]))
    out, cur, gap_len = [], [], 0.0
    last = None
    for m, w, x, pp, own, p in pts:
        if last is not None and np.linalg.norm(p[[0, 2]] - last[[0, 2]]) < 1e-3:
            continue         # the same node at the end of one piece and the start of the next
        step = 0.0 if last is None else float(np.linalg.norm(p[[0, 2]] - last[[0, 2]]))
        last = p
        if np.isnan(m[0]):
            if cur:
                gap_len += step
                if gap_len > JOIN_GAP:
                    out.append(cur)
                    cur, gap_len = [], 0.0
            continue
        gap_len = 0.0
        cur.append((m, w, x, pp, own))
    if cur:
        out.append(cur)
    res = []
    for r in out:
        P = np.array([e[0] for e in r])
        if len(P) < 2 or np.linalg.norm(np.diff(P[:, [0, 2]], axis=0), axis=1).sum() < MIN_RUN:
            continue
        res.append(r)
    return res


# ---------------------------------------------------------------- beziers
def smooth(P, passes=2):
    """A light smoothing of the sampled path (ends fixed), so the steps where a carriageway
    changes piece don't show as kinks."""
    Q = P.copy()
    for _ in range(passes):
        Q[1:-1] = (Q[:-2] + 2 * Q[1:-1] + Q[2:]) / 4
    return Q


def bez_eval(b, t):
    a, b1, c, d = b
    t = np.asarray(t)[:, None]
    return ((1 - t) ** 3) * a + 3 * ((1 - t) ** 2) * t * b1 + 3 * (1 - t) * t * t * c + (t ** 3) * d


def fit(P):
    """One cubic through the points P (first and last fixed), with end tangents from the points
    and the handles a third of the chord along them; returns the bezier and its worst miss."""
    a, d = P[0], P[-1]
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))])
    L = s[-1]
    k = min(3, len(P) - 1)
    ta = P[k] - P[0]
    td = P[-1] - P[-1 - k]
    ta /= max(1e-9, np.linalg.norm(ta))
    td /= max(1e-9, np.linalg.norm(td))
    b = (a, a + ta * L / 3, d - td * L / 3, d)
    C = bez_eval(b, np.linspace(0, 1, 200))
    err = float(cKDTree(C).query(P)[0].max())
    return b, err


def pieces(P):
    """Cut a path into bezier pieces of at most PIECE metres, split until each fits."""
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(P[:, [0, 2]], axis=0), axis=1))])
    n = max(1, int(math.ceil(s[-1] / PIECE)))
    cuts = [int(np.argmin(np.abs(s - s[-1] * i / n))) for i in range(n + 1)]
    out = []
    todo = [(cuts[i], cuts[i + 1]) for i in range(n) if cuts[i + 1] > cuts[i]]
    while todo:
        i0, i1 = todo.pop(0)
        b, err = fit(P[i0:i1 + 1])
        if err > FIT_TOL and i1 - i0 >= 4:
            m = (i0 + i1) // 2
            todo[0:0] = [(i0, m), (m, i1)]
            continue
        out.append((i0, i1, b, err))
    return out


def r3(v):
    return [round(float(x), 3) for x in v]


def build(net, roads_json, barriers_json=None, source=""):
    stretch_trees = stretch_points(roads_json)
    cws = carriageways(net)
    pair_samples(cws, stretch_trees)
    keep = one_side(cws)
    paths = []
    why = {}
    for c in cws:
        for w in c["why"]:
            why[w] = why.get(w, 0) + 1
    for ch in chains(cws, keep):
        for r in runs(cws, ch):
            P = smooth(np.array([e[0] for e in r]))
            W = np.array([e[1] for e in r])
            X = smooth(np.array([e[2] for e in r]), passes=4)
            prefabs = sorted({x for e in r for x in (e[3], e[4]) if x})
            segs = []
            for i0, i1, b, err in pieces(P):
                w = float(np.median(W[i0:i1 + 1]))
                # cross: the right edge's height less the left edge's (left and right looking
                # from the first point to the last), at the piece's start and end
                # sides: the pieces left and right of the median at the piece's middle, so the
                # mod can sit the strip's edges on each one's own surface
                mid = r[(i0 + i1) // 2]
                segs.append({"bez": [r3(p) for p in b], "width": round(w, 2),
                             "cross": [round(float(X[i0]), 3), round(float(X[i1]), 3)],
                             "sides": [mid[4], mid[3]]})
            L = float(np.linalg.norm(np.diff(P[:, [0, 2]], axis=0), axis=1).sum())
            paths.append({"length": round(L, 1), "prefabs": prefabs, "pieces": segs})
    # name each path by the stretch it lies on, and order them so the file is stable
    for p in paths:
        a = np.array(p["pieces"][0]["bez"][0])
        best = None
        for st, t in zip(STRETCHES, stretch_trees):
            if t is None:
                continue
            dd = t.query(a[[0, 2]])[0]
            if best is None or dd < best[0]:
                best = (dd, st["name"])
        p["stretch"] = best[1] if best else None
    paths.sort(key=lambda p: (p["stretch"] or "", p["pieces"][0]["bez"][0][2], p["pieces"][0]["bez"][0][0]))
    report = osm_check(paths, barriers_json)
    return {"source": source, "rules": {"maxGap": MAX_GAP, "maxDy": MAX_DY, "maxStrip": MAX_STRIP,
                                        "stretches": [s["name"] for s in STRETCHES],
                                        "noWall": [b["name"] for b in NO_WALL]},
            "samples": dict(sorted((str(k), v) for k, v in why.items())),
            "osmBarriers": report, "paths": paths}


def osm_check(paths, barriers_json):
    """How much of the paths lies within 3 m of a barrier OpenStreetMap maps along the median
    (jersey_barrier, wall, guard_rail, concrete or cable barrier), if the file is there."""
    if not barriers_json or not os.path.exists(barriers_json):
        return None
    d = json.load(open(barriers_json, encoding="utf-8"))
    pts = []
    for e in d["elements"]:
        if e.get("tags", {}).get("barrier") not in ("jersey_barrier", "wall", "guard_rail", "concrete_barrier", "cable_barrier"):
            continue
        P = [frame_xz(g) for g in e.get("geometry", [])]
        for a, b in zip(P, P[1:]):
            n = max(1, int(math.dist(a, b) / 2))
            pts += [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)]
    if not pts:
        return {"mappedMetres": 0.0, "pathMetres": 0.0}
    t = cKDTree(np.array(pts))
    on = tot = 0.0
    for p in paths:
        for s in p["pieces"]:
            C = bez_eval(np.array(s["bez"]), np.linspace(0, 1, 33))
            for a, b in zip(C, C[1:]):
                L = float(np.linalg.norm((b - a)[[0, 2]]))
                tot += L
                if t.query(((a + b) / 2)[[0, 2]])[0] <= 3.0:
                    on += L
    return {"mappedMetres": round(on, 1), "pathMetres": round(tot, 1)}


def fetch_barriers():
    """OpenStreetMap barrier ways within 30 m of a motorway or trunk road on the true-scale map,
    into cache/osm/median_barriers.json (only when the cache doesn't cover the map)."""
    import make_map as mm
    m = maps.get(maps.TRUE)
    q = ('[out:json][timeout:180];way["highway"~"^(motorway|trunk)$"]({b})->.m;'
         'way(around.m:30)["barrier"];out tags geom;')
    mm.overpass("median_barriers", q, mm.frame(m.lat, m.lon, m.scale), allow_empty=True)


# ---------------------------------------------------------------- preview
def preview(net, result, path, px=2160):
    """The whole map with the paired motorway pieces in grey and the wall paths in red, and a
    zoomed panel of each stretch below."""
    half = 8640.0
    img = Image.new("RGB", (px, px), (250, 250, 247))
    dr = ImageDraw.Draw(img)

    def to_px(x, z, x0=-half, z0=-half, size=2 * half, n=px):
        return ((x - x0) / size * n, (z0 + size - z) / size * n)

    def draw(dr, tf, width_road, width_wall):
        for s in net["segments"]:
            base = cn.base_name(s["prefab"])
            if base in LANE_EDGE or base in ("HighwayRamp", "Asymmetric Highway"):
                C = cn.bezier(s["bez"], 12)
                dr.line([tf(p[0], p[2]) for p in C], fill=(150, 150, 150) if base in LANE_EDGE else (200, 200, 200),
                        width=width_road)
        for p in result["paths"]:
            for s in p["pieces"]:
                C = bez_eval(np.array(s["bez"]), np.linspace(0, 1, 12))
                dr.line([tf(q[0], q[2]) for q in C], fill=(210, 30, 30), width=width_wall)

    draw(dr, to_px, 2, 3)
    dr.text((10, 10), f"Concrete median paths: {sum(p['length'] for p in result['paths']) / 1000:.1f} km "
                      f"in {len(result['paths'])} runs (red); paired motorway pieces grey", fill=(0, 0, 0))
    # zoomed panels: each 2.4 km box
    boxes = [("Bowen St to Ngauranga", -4300, -1700, 2600), ("Ngauranga and the Gorge", -1700, 1900, 1800),
             ("SH2 to Petone", -400, 2500, 4000), ("Petone to Melling", 3000, 4800, 3400)]
    panel = px // 2
    out = Image.new("RGB", (px, px + 2 * panel), (255, 255, 255))
    out.paste(img, (0, 0))
    for n, (name, x0, z0, size) in enumerate(boxes):
        im = Image.new("RGB", (panel, panel), (250, 250, 247))
        d2 = ImageDraw.Draw(im)
        draw(d2, lambda x, z: to_px(x, z, x0, z0, size, panel), 3, 2)
        d2.rectangle([0, 0, panel - 1, panel - 1], outline=(0, 0, 0))
        d2.text((8, 8), f"{name} ({size / 1000:.1f} km across)", fill=(0, 0, 0))
        out.paste(im, ((n % 2) * panel, px + (n // 2) * panel))
        dr.rectangle([to_px(x0, z0 + size), to_px(x0 + size, z0)], outline=(60, 60, 200))
    out.paste(img.crop((0, 0, px, px)), (0, 0))
    out.save(path)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dump", help="a game dump (game.py dump) to work from instead of the Move It file")
    ap.add_argument("--xml", default=maps.get(maps.TRUE).roads, help="the Move It roads file (default the true-scale one)")
    ap.add_argument("--roads-json", default=os.path.join(OSM, "roads.json"), help="OpenStreetMap roads (default cache/osm/roads.json)")
    ap.add_argument("--barriers-json", default=os.path.join(OSM, "median_barriers.json"))
    ap.add_argument("--osm-barriers", action="store_true", help="fetch OpenStreetMap's barrier ways near the motorways first")
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--preview", default=PREVIEW)
    a = ap.parse_args(argv)
    if a.osm_barriers:
        fetch_barriers()
    if a.dump:
        print(f"Reading the game dump {a.dump}")
        net = json.load(open(a.dump, encoding="utf-8"))
        source = "dump " + os.path.basename(a.dump)
    else:
        print(f"Reading {os.path.relpath(a.xml, ROOT)}")
        net = cn.load_xml([a.xml], curve="saved")
        source = os.path.relpath(a.xml, ROOT).replace("\\", "/")
    print(f"  input hash {hashlib.sha256(open(a.dump or a.xml, 'rb').read()).hexdigest()[:12]}")
    print("Working out the median paths")
    res = build(net, a.roads_json, a.barriers_json, source)
    text = json.dumps(res, indent=1)
    with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text + "\n")
    km = sum(p["length"] for p in res["paths"]) / 1000
    print(f"  {len(res['paths'])} paths, {sum(len(p['pieces']) for p in res['paths'])} bezier pieces, {km:.2f} km")
    by = {}
    for p in res["paths"]:
        by[p["stretch"]] = by.get(p["stretch"], 0) + p["length"]
    for k, v in sorted(by.items(), key=lambda kv: str(kv[0])):
        print(f"    {k}: {v / 1000:.2f} km")
    print(f"  samples: " + ", ".join(f"{k} {v}" for k, v in res["samples"].items()))
    if res["osmBarriers"] is not None:
        print(f"  OpenStreetMap barriers along the paths: {res['osmBarriers']['mappedMetres']:.0f} m of "
              f"{res['osmBarriers']['pathMetres']:.0f} m")
    print(f"  written to {os.path.relpath(a.out, ROOT)}")
    preview(net, res, a.preview)
    print(f"  preview {os.path.relpath(a.preview, ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1:])
