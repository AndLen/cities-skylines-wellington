"""The real structure of every road and railway the network build uses: where each one runs on the
ground, on an embankment, in a cutting, on a bridge or viaduct, or in a tunnel, and how high its
surface really is.

    python -I scripts/structure.py            writes "true scale/Wellington structure.json" and
                                              "true scale/Wellington structure.png"
    python -I scripts/structure.py --diff     also compares the current build (the two Move It files)
                                              with it and writes shots/structure_diff.txt
    python -I scripts/structure.py --diff-only   only that comparison, from the saved structure.json
    python -I scripts/structure.py --diff-only --map 1.5x
                                              the same for the 1.5x (or 1.75x) map's files, with the
                                              structure moved onto that map, into
                                              shots/1.5x/structure_diff.txt

The structure is always worked out for the true-scale map, in its coordinates; the other maps
move it onto their own with netbuild.Frame.from_true (load_json(frame=...)). Heights aren't scaled.

Which lines: the OpenStreetMap ways make_networks.py picks, found by calling its own selection
(motorways and their ramps, the trunk, primary and secondary roads, the named road tunnels, the
local roads that join ramp ends, and the main and branch railway tracks). Each way is cut at the
map edge as the build does and sampled every 2 m. Each sample gets, in game heights (real height
plus 42 m, see surface.py):

  ground    the bare earth (LINZ's DEM) under the centreline: the median across 4 m
  dsm       the top surface (LINZ's DSM) over the carriageway: the lower quartile across 8 m, so
            vehicles, signs and the odd tree branch are ignored
  surface   the real height of the road or rail surface, worked out as below
  gap       dsm minus ground, the open space under a deck, if any

How the surface is worked out, which depends on the class of each stretch:

  bridge       OpenStreetMap says bridge, or the DSM shows a deck: more than 2.5 m above the bare earth
               and smooth along the line (a deck changes slope gently; a tree canopy or a roof does
               not). The surface is the DSM, with the unreliable samples filled in by straight lines
               between the good ones, and where a bridge has no usable DSM (under trees) from the
               ground at its ends.
  tunnel       OpenStreetMap says tunnel. The DSM is the hill above, so the surface is unknown: it
               runs straight between the heights of the roads either side of the tunnel, or the
               ground at the portals if nothing joins there. The ground column is the hill above.
  embankment   on the ground (the DEM is the surface) with the ground at least 2 m lower than the
               road on both sides, 8 to 22 m away (1 m where OpenStreetMap maps a retaining wall or
               embankment within 15 m, or tags the way embankment=yes)
  cutting      the same the other way round
  grade        everything else: the bare earth is the surface
  covered      OpenStreetMap says covered or a building passage: the DSM is a roof, so the bare earth
               is the surface

Along each line the DEM and the deck are smoothed with a running median over 14 m to take out
the odd stray sample. The class of a stretch under 16 m is merged into its neighbours.

The picture colours the map's raised stretches (bridges red, embankments orange), cuttings (blue)
and tunnels (purple) over the shaded land; stretches at grade are thin grey lines.
"""
import argparse
import contextlib
import io
import json
import math
import os
import sys
import warnings

import numpy as np
from scipy import ndimage as nd
from scipy.spatial import cKDTree
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import lidar
import surface
import netbuild as nb
import make_networks as mn
import make_map as mm
import check_net as cn
import maps

ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "true scale", "Wellington structure")
HEIGHTMAP = "true scale/Wellington with roads.png"
STEP = 2.0              # metres between samples
HW_DECK = 4.0           # the DSM is read this far either side of the centreline
HW_GROUND = 2.0         # and the DEM this far
BAND = np.arange(8.0, 22.1, 2.0)    # the ground either side of the road, for embankments and cuttings
CUT_EMB = 2.0           # least height of a road over (or under) the ground either side
CUT_EMB_WALL = 1.0      # the same where a retaining wall or embankment is mapped close by
WALL_NEAR = 15.0
DECK_GAP = 2.5          # a deck is at least this far above the bare earth
TAGGED_GAP = 0.8        # where OpenStreetMap says bridge, this far will do
ROUGH_MAX = 0.6         # a deck's DSM follows a straight line to within this over 12 m
MIN_DECK = 20.0         # a bridge that OpenStreetMap doesn't know is at least this long
OVER_NEAR = 14.0        # a deck this close to a tagged bridge of another line is that bridge
MIN_CLASS = 16.0        # a shorter stretch of embankment or cutting is merged away
SMOOTH = 7              # samples in the running median
CLASSES = ["grade", "embankment", "cutting", "bridge", "tunnel", "covered"]
COLOUR = {"grade": (120, 120, 120), "embankment": (255, 140, 0), "cutting": (30, 120, 255),
          "bridge": (230, 20, 20), "tunnel": (160, 40, 200), "covered": (60, 170, 60)}
ROAD_DRIVE = mn.DRIVE_CLASSES | mn.STREET_CLASSES


# ---------------------------------------------------------------- choosing the lines
def _key(p):
    return (round(p[0], 2), round(p[1], 2))


def select(frame, data):
    """The ways the build uses, as dicts with id, name, mode ("road" or "rail"), kind, tags and
    pts (game x, z). Calls make_networks's own selection so the two never drift apart."""
    ways = [w for w in data["elements"] if "geometry" in w and w.get("tags")]
    chosen = {}                     # OSM id -> reason
    with contextlib.redirect_stdout(io.StringIO()):
        roads = mn.motorway_ways(frame, data)
        roads += mn.main_road_ways(frame, data, {w.get("osm") for w in roads})
        tun = mn.tunnel_roads(frame, data, roads)
        links = mn.link_roads(frame, data, roads + tun)
    for w in roads:
        if w.get("osm"):
            chosen[w["osm"]] = "road"
    for w in ways:                  # the Terrace Tunnel's two-way carriageway has no id in the build
        t = w["tags"]
        if mn.road_kind(t) == "TwoWay":
            chosen[w["id"]] = "two-way motorway"
        name = t.get("tunnel:name") or t.get("name")
        if t.get("highway") and mn.flagged(t, "tunnel") and name in mn.TUNNEL_ROADS:
            chosen[w["id"]] = "road tunnel"
    # local roads and tunnel approaches have no ids either: take the OSM edges whose two ends
    # are both points of a piece link_roads or tunnel_roads built
    keys = {_key(p) for w in links + [t for t in tun if not t["tunnel"]] for p in w["pts"]}
    pieces = []
    for w in ways:
        t = w["tags"]
        if t.get("railway") == "rail":
            if t.get("usage") in ("main", "branch") and t.get("service") not in ("yard", "siding", "spur", "crossover"):
                pieces.append((w, "rail", [frame.xz(g) for g in w["geometry"]]))
            continue
        if not t.get("highway"):
            continue
        P = [frame.xz(g) for g in w["geometry"]]
        if w["id"] in chosen:
            pieces.append((w, "road", P))
        elif t["highway"] in ROAD_DRIVE and not mn.flagged(t, "tunnel") and not t.get("area") == "yes":
            run = []
            for a, b in zip(P, P[1:]):
                if _key(a) in keys and _key(b) in keys:
                    run = run + [b] if run else [a, b]
                elif run:
                    pieces.append((w, "road", run)); run = []
            if run:
                pieces.append((w, "road", run))
    out, part = [], {}
    for w, mode, P in pieces:
        for pts, c0, c1 in frame.clip(P):
            if len(pts) < 2 or nb.polyline_len(pts)[-1] < 4:
                continue
            t = w["tags"]
            part[w["id"]] = part.get(w["id"], 0) + 1
            kind = "rail" if mode == "rail" else t["highway"]
            out.append(dict(id=w["id"], part=part[w["id"]], name=t.get("name") or t.get("tunnel:name") or t.get("bridge:name") or "",
                            mode=mode, kind=kind, tags={k: t[k] for k in (
                                "bridge", "tunnel", "layer", "covered", "embankment", "cutting", "bridge:structure",
                                "bridge:name", "tunnel:name", "ref", "lanes", "usage", "oneway") if k in t}, pts=pts))
    for o in out:
        if part[o["id"]] == 1:
            o["part"] = 0
    print(f"  {len(out)} lines from {len({o['id'] for o in out})} OpenStreetMap ways: "
          f"{sum(o['mode'] == 'road' for o in out)} road, {sum(o['mode'] == 'rail' for o in out)} rail "
          f"({sum(nb.polyline_len(o['pts'])[-1] for o in out) / 1000:.0f} km)")
    return out


# ---------------------------------------------------------------- nearby walls and embankments
def barriers(frame):
    """Points every 5 m along OpenStreetMap's retaining walls and mapped embankments, as two
    KD-trees (walls, embankments), and the ids of roads tagged embankment=yes."""
    q = ('[out:json][timeout:180];(way["barrier"="retaining_wall"]({b});way["man_made"="embankment"]({b});'
         'way["embankment"="yes"]["highway"]({b});way["man_made"="bridge"]({b}););out geom;')
    d = mm.overpass("structures", q, mm.frame(surface.LAT, surface.LON, 1.0), margin=0.01)
    pts = {"wall": [], "emb": []}
    for w in d["elements"]:
        t = w.get("tags", {})
        which = "wall" if t.get("barrier") == "retaining_wall" else "emb" if t.get("man_made") == "embankment" else None
        if not which or "geometry" not in w:
            continue
        P = np.array([frame.xz(g) for g in w["geometry"]])
        for a, b in zip(P, P[1:]):
            n = max(1, int(np.hypot(*(b - a)) // 5))
            pts[which].extend(a + (b - a) * (np.arange(n) / n)[:, None])
        pts[which].append(P[-1])
    return {k: (cKDTree(np.array(v)) if v else None) for k, v in pts.items()}


# ---------------------------------------------------------------- sampling
def resample(P, step=STEP):
    P = np.asarray(P, float)
    seg = np.hypot(*np.diff(P, axis=0).T)
    s = np.concatenate([[0], np.cumsum(seg)])
    n = max(2, int(round(s[-1] / step)) + 1)
    t = np.linspace(0, s[-1], n)
    return np.stack([np.interp(t, s, P[:, 0]), np.interp(t, s, P[:, 1])], 1), t


def interp_nan(a, edge=True):
    """Fill NaNs by straight lines between the known values (flat beyond the ends)."""
    a = np.asarray(a, float)
    ok = np.isfinite(a)
    if ok.all():
        return a
    if not ok.any():
        return a
    i = np.arange(len(a))
    return np.interp(i, i[ok], a[ok])


def run_median(a, k=SMOOTH):
    f = interp_nan(a)
    if not np.isfinite(f).any():
        return f
    return nd.median_filter(f, size=k, mode="nearest")


def nanpercentile(a, q, axis):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanpercentile(a, q, axis=axis)


def nanmedian(a, axis):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(a, axis=axis)


def runs_of(mask):
    """(first, last) index of each run of True."""
    out, start = [], None
    for k, m in enumerate(list(mask) + [False]):
        if m and start is None:
            start = k
        elif not m and start is not None:
            out.append((start, k - 1)); start = None
    return out


def clean(mask, min_len, close_len, step=STEP):
    """Close gaps up to close_len metres, then drop runs shorter than min_len metres."""
    m = np.asarray(mask, bool)
    if close_len > 0:
        c = max(1, int(round(close_len / step)))
        m = nd.binary_closing(np.pad(m, c, mode="edge"), structure=np.ones(c + 1, bool))[c:-c] | m
    out = np.zeros_like(m)
    for a, b in runs_of(m):
        if (b - a) * step >= min_len:
            out[a:b + 1] = True
    return out


class Sampler:
    def __init__(self):
        self.dem, self.dsm = surface.load("dem"), surface.load("dsm")
        self.tree = None

    def cross(self, grid, E, N, nE, nN, offsets):
        """Grid values at the offsets (metres, along the normal) from each centre point: (n, k)."""
        o = np.asarray(offsets, float)
        return grid.at(E[:, None] + o[None, :] * nE[:, None], N[:, None] + o[None, :] * nN[:, None])

    def one(self, line):
        P, s = resample(line["pts"])
        n = len(P)
        x, z = P[:, 0], P[:, 1]
        la, lo = surface.frame_to_latlon(x, z)
        E, N = lidar.to_nztm(la, lo)
        # direction of travel and its left normal, in NZTM
        k = np.clip(np.arange(n)[:, None] + np.array([-2, 2])[None, :], 0, n - 1)
        dE, dN = E[k[:, 1]] - E[k[:, 0]], N[k[:, 1]] - N[k[:, 0]]
        norm = np.maximum(np.hypot(dE, dN), 1e-9)
        nE, nN = -dN / norm, dE / norm
        dsm_p = self.cross(self.dsm, E, N, nE, nN, np.arange(-HW_DECK, HW_DECK + 0.1, 1.0))
        dem_p = self.cross(self.dem, E, N, nE, nN, np.arange(-HW_GROUND, HW_GROUND + 0.1, 1.0))
        left = nanmedian(self.cross(self.dem, E, N, nE, nN, BAND), 1)
        right = nanmedian(self.cross(self.dem, E, N, nE, nN, -BAND), 1)
        return dict(x=x, z=z, s=s, E=E, N=N,
                    dem=nanmedian(dem_p, 1), dsm=nanpercentile(dsm_p, 25, 1), dsm_med=nanmedian(dsm_p, 1),
                    left=left, right=right)


def near(tree, x, z, r):
    if tree is None:
        return np.zeros(len(x), bool)
    d, _ = tree.query(np.stack([x, z], 1), distance_upper_bound=r)
    return np.isfinite(d)


def analyse(line, raw, walls, over=None, me=-1):
    """Classes and surface for one sampled line (see the module's docstring)."""
    t = line["tags"]
    n = len(raw["x"])
    h = lambda a: surface.game_height(a)
    dem = raw["dem"].copy(); dsm = raw["dsm"].copy()
    tunnel = mn.flagged(t, "tunnel") and t.get("tunnel") != "building_passage"
    covered = (t.get("covered") not in (None, "no")) or t.get("tunnel") == "building_passage"
    bridge_tag = mn.flagged(t, "bridge")
    wall = near(walls["wall"], raw["x"], raw["z"], WALL_NEAR)
    emb_m = near(walls["emb"], raw["x"], raw["z"], WALL_NEAR)
    dem_f = run_median(dem)                  # the ground under the line, smoothed
    dsm_f = interp_nan(dsm)
    gap = dsm - dem
    # roughness of the DSM along the line: a deck changes slope gently, a canopy or roof doesn't
    rough = np.zeros(n)
    if n > 7:
        d = dsm_f
        r = np.abs(d[:-6] - 2 * d[3:-3] + d[6:])
        rough[3:-3] = r
        rough = nd.maximum_filter1d(rough, 7)
    cls = np.array(["grade"] * n, dtype=object)
    surf = dem_f.copy()
    source = "dem"
    if tunnel:
        cls[:] = "tunnel"; surf = np.full(n, np.nan); source = "interp"
    elif bridge_tag:
        cls[:] = "bridge"
        # where OpenStreetMap says bridge the deck may be a noisy truss or have trees over it, so no
        # smoothness test: the lower end of the DSM over a 30 m window is the deck
        ok = np.isfinite(dsm) & np.isfinite(gap) & (gap > TAGGED_GAP)
        ok = clean(ok, 6.0, 8.0) if ok.any() else ok
        if ok.sum() >= max(3, 0.2 * n) and np.isfinite(dsm).sum() >= 3:
            surf = nd.percentile_filter(interp_nan(np.where(ok, dsm, np.nan)), 30, size=15, mode="nearest")
            source = "dsm" if ok.mean() > 0.6 else "dsm+interp"
        else:
            source = "dem"          # a low bridge, or under trees: the ground will have to do
    else:
        if covered:
            cls[:] = "covered"
        else:
            ok = np.isfinite(gap) & (gap > DECK_GAP) & (rough < ROUGH_MAX)
            okc = clean(ok, MIN_DECK, 6.0)
            # a deck over this line that belongs to another line (a road crossing above the railway
            # at Kaiwharawhara) is not this line's own deck: OpenStreetMap tags those decks
            if over is not None and okc.any():
                tree, owner = over
                d, j = tree.query(np.stack([raw["x"], raw["z"]], 1), distance_upper_bound=OVER_NEAR)
                other = np.isfinite(d) & (owner[np.minimum(j, len(owner) - 1)] != me)
                for a, b in runs_of(okc):
                    if other[a:b + 1].mean() > 0.3:
                        okc[a:b + 1] = False
            # the stretch must also be well clear of the ground on average
            for a, b in runs_of(okc):
                if np.nanmean(gap[a:b + 1]) < 3.0:
                    okc[a:b + 1] = False
            if okc.any():
                cls[okc] = "bridge"
                deck = run_median(np.where(ok, dsm, np.nan), 5)
                surf = np.where(okc, deck, dem_f)
                source = "dsm+dem"
        # embankments and cuttings, on what is left at grade
        L, R = raw["left"], raw["right"]
        thr = np.where(wall | emb_m, CUT_EMB_WALL, CUT_EMB)
        known = np.isfinite(L) & np.isfinite(R)
        either = np.isfinite(L) | np.isfinite(R)
        hi = np.fmax(L, R); lo = np.fmin(L, R)         # fmax ignores a NaN side
        emb = either & (dem_f - hi >= thr)
        cut = known & (lo - dem_f >= thr)
        if t.get("embankment") not in (None, "no"):
            emb |= either & (dem_f - hi >= 0.5)
        if t.get("cutting") not in (None, "no"):
            cut |= known & (lo - dem_f >= 0.5)
        free = cls == "grade"
        emb = clean(emb & free, MIN_CLASS, 8.0) & free
        cut = clean(cut & free, MIN_CLASS, 8.0) & free & ~emb
        cls[emb] = "embankment"; cls[cut] = "cutting"
    return dict(cls=cls, surf=surf, source=source, dem=dem, dsm=dsm, gap=gap, wall=wall, emb_m=emb_m, dem_f=dem_f)


def resolve(lines, res):
    """Fill the surface of tunnels (and bridges with no deck) by straight lines between the
    surfaces of the roads either side, or the bare earth at the portal if nothing joins there."""
    at = {}
    for i, l in enumerate(lines):
        for end in (0, 1):
            p = l["pts"][0] if end == 0 else l["pts"][-1]
            at.setdefault(_key(p) + (l["mode"],), []).append((i, end))
    def end_value(i, end):
        p = lines[i]["pts"][0] if end == 0 else lines[i]["pts"][-1]
        vals = [res[j]["surf"][0 if e == 0 else -1] for j, e in at[_key(p) + (lines[i]["mode"],)]
                if j != i and np.isfinite(res[j]["surf"][0 if e == 0 else -1])
                and res[j]["cls"][0 if e == 0 else -1] != "tunnel"]
        if vals:
            return float(np.mean(vals)), "neighbour"
        r = res[i]
        k = slice(0, 3) if end == 0 else slice(-3, None)
        v = np.nanmedian(r["dem"][k]) if np.isfinite(r["dem"][k]).any() else r["dem_f"][0 if end == 0 else -1]
        return float(v), "portal"
    stats = {"neighbour": 0, "portal": 0, "tunnel_chain": 0}
    for i, l in enumerate(lines):
        r = res[i]
        if not np.isnan(r["surf"]).any():
            continue
        a, ka = end_value(i, 0); b, kb = end_value(i, 1)
        for k in (ka, kb):
            stats[k] += 1
        s = raw_s(l)
        r["surf"] = a + (b - a) * (s / s[-1])
    return stats


def raw_s(l):
    return resample(l["pts"])[1]


# ---------------------------------------------------------------- the whole thing
def build_structure():
    frame = nb.Frame(HEIGHTMAP, surface.LAT, surface.LON, 1.0)
    data = json.load(open(os.path.join(nb.ROOT, "cache", "osm", "roads.json"), encoding="utf-8"))
    data["elements"] += mn.construction_gaps(frame, data) + mn.closed_rail(data)   # as pick_lines adds them
    print("choosing the lines", flush=True)
    lines = select(frame, data)
    walls = barriers(frame)
    smp = Sampler()
    res, raws = [], []
    print("sampling the DEM and DSM along each line", flush=True)
    for i, l in enumerate(lines):
        raws.append(smp.one(l))
        if (i + 1) % 200 == 0:
            print(f"\r  {i + 1}/{len(lines)} lines", end="", flush=True)
    print(f"\r  {len(lines)}/{len(lines)} lines sampled")
    # the samples of every line OpenStreetMap tags as a bridge, to tell a line's own deck from one above it
    tagged = [i for i, l in enumerate(lines) if mn.flagged(l["tags"], "bridge")]
    over = (cKDTree(np.concatenate([np.stack([raws[i]["x"], raws[i]["z"]], 1) for i in tagged])),
            np.concatenate([np.full(len(raws[i]["x"]), i) for i in tagged]))
    for i, l in enumerate(lines):
        res.append(analyse(l, raws[i], walls, over, i))
    stats = resolve(lines, res)
    print(f"  tunnel ends: {stats['neighbour']} from the road beyond, {stats['portal']} from the ground at the portal")
    # tunnels whose class run is interior to a mixed way don't exist (OSM splits ways at portals)
    return lines, raws, res


def rle(cls):
    out, prev = [], None
    for i, c in enumerate(cls):
        if c != prev:
            out.append([i, c]); prev = c
    return out


def write_json(lines, raws, res, path):
    r1 = lambda a: [None if not np.isfinite(v) else round(float(v), 1) for v in a]
    out = []
    for l, raw, r in zip(lines, raws, res):
        near_runs = [[a, b, "wall"] for a, b in runs_of(r["wall"])] + [[a, b, "embankment"] for a, b in runs_of(r["emb_m"])]
        out.append(dict(id=l["id"], part=l["part"], name=l["name"], kind=l["kind"], mode=l["mode"], tags=l["tags"],
                        n=len(raw["x"]), step=round(float(raw["s"][-1] / (len(raw["s"]) - 1)), 3), source=r["source"],
                        x=[round(float(v), 1) for v in raw["x"]], z=[round(float(v), 1) for v in raw["z"]],
                        ground=r1(surface.game_height(r["dem"])), dsm=r1(surface.game_height(r["dsm"])),
                        surface=r1(surface.game_height(r["surf"])), gap=r1(r["gap"]),
                        classes=rle(r["cls"]), near=near_runs))
    json.dump({"note": "game heights (real + 42 m); samples every ~2 m along each OpenStreetMap way; see scripts/structure.py",
               "ways": out}, open(path, "w", encoding="utf-8"), separators=(",", ":"))
    print(f"  wrote {path} ({os.path.getsize(path) / 1e6:.1f} MB)")


def load_json(path=OUT + ".json", frame=None):
    """The saved structure with each way's arrays as numpy arrays (None becomes NaN). With a
    netbuild.Frame of another map, each way's x and z are moved onto that map (heights stay)."""
    d = json.load(open(path, encoding="utf-8"))["ways"]
    for w in d:
        for k in ("x", "z", "ground", "dsm", "surface", "gap"):
            w[k] = np.array([np.nan if v is None else v for v in w[k]], float)
        if frame is not None and not frame.is_true_scale():
            w["x"], w["z"] = (np.asarray(v, float) for v in frame.from_true(w["x"], w["z"]))
        cls = np.empty(w["n"], dtype=object)
        for (i, c), nxt in zip(w["classes"], [c[0] for c in w["classes"][1:]] + [w["n"]]):
            cls[i:nxt] = c
        w["cls"] = cls
    return d


def shade_base(size=2160):
    h = np.asarray(Image.open(os.path.join(ROOT, "true scale", "Wellington.png"))).astype(float) / 64.0
    h = np.asarray(Image.fromarray(h.astype(np.float32)).resize((size, size), Image.BILINEAR), float)
    gy, gx = np.gradient(h, 8640.0 * 2 / size)
    sh = np.clip(0.5 + 0.9 * (gx * 0.7 + gy * 0.7) / np.sqrt(1 + gx ** 2 + gy ** 2) * 1.4, 0, 1)   # light from the north-west
    sea = h <= 41
    rgb = np.where(sea[..., None], np.array([185, 210, 235]), (200 + 40 * (sh[..., None] - 0.5)).clip(0, 255) *
                   np.array([0.97, 1.0, 0.92]))
    return Image.fromarray(rgb.astype(np.uint8))


def draw_picture(ways, path, size=2160):
    img = shade_base(size)
    sc = size / 17280.0
    dr = ImageDraw.Draw(img)
    px = lambda x, z: ((x + 8640) * sc, (8640 - z) * sc)
    order = ["grade", "covered", "cutting", "embankment", "tunnel", "bridge"]
    for cname in order:
        for w in ways:
            for (a, b) in runs_of(w["cls"] == cname):
                pts = [px(w["x"][k], w["z"][k]) for k in range(max(0, a - 1), min(w["n"], b + 2))]
                if len(pts) >= 2:
                    dr.line(pts, fill=COLOUR[cname], width=1 if cname == "grade" else 3)
    # a legend
    y = 20
    dr.rectangle([10, 10, 330, 20 + 22 * 6 + 24], fill=(255, 255, 255))
    for cname in ("bridge", "embankment", "cutting", "tunnel", "covered", "grade"):
        dr.line([(20, y + 8), (60, y + 8)], fill=COLOUR[cname], width=3)
        dr.text((70, y), cname if cname != "grade" else "at grade", fill=(0, 0, 0)); y += 22
    dr.text((20, y), "(real surface, from LiDAR and OpenStreetMap)", fill=(60, 60, 60))
    img.save(path)
    print(f"  wrote {path}")


def summary(ways):
    tot = {}
    for w in ways:
        step = w["step"]
        for c in CLASSES:
            tot[(w["mode"], c)] = tot.get((w["mode"], c), 0.0) + float((w["cls"] == c).sum()) * step
    for mode in ("road", "rail"):
        total = sum(v for (m, c), v in tot.items() if m == mode)
        print(f"  {mode}s, {total / 1000:.0f} km: " + ", ".join(
            f"{c} {tot.get((mode, c), 0) / 1000:.1f} km" for c in CLASSES))


def reliability(ways):
    """Numbers that say how far each class can be trusted, printed (and returned as text)."""
    out = []
    P = lambda s: (out.append(s), print("  " + s))
    km = lambda w, m: float(m.sum()) * w["step"] / 1000
    # tagged bridges: how much of each has a deck in the DSM
    src = {}
    for w in ways:
        if w["tags"].get("bridge") not in (None, "no"):
            src[w["source"]] = src.get(w["source"], 0) + w["n"] * w["step"] / 1000
    P("bridges OpenStreetMap tags, by where the surface came from (km): " + ", ".join(f"{k} {v:.1f}" for k, v in sorted(src.items())))
    un = [(w, w["cls"] == "bridge") for w in ways if w["tags"].get("bridge") in (None, "no")]
    P(f"decks found in the DSM that OpenStreetMap doesn't tag as bridges: {sum(km(w, m) for w, m in un):.1f} km in "
      f"{sum(1 for w, m in un if m.any())} ways (these are real decks or overpasses that slipped past the tag rule)")
    # a road or rail on the ground: how far DSM and DEM agree, as a check on both and on vehicles
    d = np.concatenate([np.abs(w["dsm"] - w["ground"])[(w["cls"] == "grade")] for w in ways])
    d = d[np.isfinite(d)]
    P(f"at grade, DSM and bare earth agree within 0.5 m for {np.mean(d < 0.5) * 100:.0f}% of samples, within 1 m for {np.mean(d < 1) * 100:.0f}% (median {np.median(d):.2f} m)")
    # joins: the surface at the ends of two ways that meet, where neither is a tunnel
    ends = {}
    for w in ways:
        for e in (0, -1):
            ends.setdefault((round(w["x"][e], 0), round(w["z"][e], 0), w["mode"]), []).append(w["surface"][e] if w["cls"][e] != "tunnel" else np.nan)
    gaps = []
    for v in ends.values():
        v = [a for a in v if np.isfinite(a)]
        if len(v) >= 2:
            gaps.append(max(v) - min(v))
    gaps = np.array(gaps)
    P(f"where two ways meet (not in a tunnel) their surfaces differ by more than 1 m at {np.mean(gaps > 1) * 100:.0f}% of {len(gaps)} joins, "
      f"by more than 3 m at {np.mean(gaps > 3) * 100:.1f}% (decks vs the ground beside them at an abutment, or a deck under another)")
    # embankments and cuttings supported by a mapped wall or embankment
    for c in ("embankment", "cutting"):
        n = sum(int((w["cls"] == c).sum()) for w in ways)
        sup = 0
        for w in ways:
            m = w["cls"] == c
            if not m.any():
                continue
            near = np.zeros(w["n"], bool)
            for a, b, _ in w["near"]:
                near[a:b + 1] = True
            sup += int((m & near).sum())
        P(f"{c}: {n * 2 / 1000:.1f} km, {sup / max(n, 1) * 100:.0f}% of it within 15 m of a mapped retaining wall or embankment")
    t = [w for w in ways if (w["cls"] == "tunnel").all()]
    P(f"tunnels: {len(t)} ways, {sum(w['n'] * w['step'] for w in t) / 1000:.1f} km, surface interpolated between the portals (straight line)")
    return out


# ---------------------------------------------------------------- comparing with the build
ALIGN = 0.8        # lines this close to parallel (cosine of the angle between them) are the same road


def tangents(x, z):
    """Unit directions along a polyline of points (the sign doesn't matter to what uses them)."""
    dx = np.gradient(x); dz = np.gradient(z)
    n = np.maximum(np.hypot(dx, dz), 1e-9)
    return dx / n, dz / n


def unit(v):
    """Rows of v (n, 2) made unit length (zero rows stay zero)."""
    v = np.atleast_2d(np.asarray(v, float))
    return v / np.maximum(np.hypot(v[:, 0], v[:, 1]), 1e-9)[:, None]


def nearest_aligned(tree, pts, tang, cand_tang, maxd, k=10):
    """For each of pts (n, 2) with directions tang (n, 2), the index of the nearest point of tree
    (whose directions are cand_tang) within maxd that runs the same way, or -1. A road under a
    viaduct, or crossing it, is near in plan but not parallel. The |cosine| >= ALIGN test needs
    unit directions: cand_tang comes from tangents(), which are, and tang is made unit here,
    since callers pass raw chords and gradients (a 4 m gradient let lines 78 degrees apart
    through, a long chord nearly any)."""
    tang = unit(tang)
    d, j = tree.query(pts, k=k, distance_upper_bound=maxd)
    out = np.full(len(pts), -1)
    for r in range(k):
        jj = np.minimum(j[:, r], len(cand_tang) - 1)
        ok = np.isfinite(d[:, r]) & (out < 0) & (np.abs(np.sum(cand_tang[jj] * tang, 1)) >= ALIGN)
        out[ok] = jj[ok]
    return out


class Built:
    """The built lines (the Move It files) as points every ~2 m with their directions, to find the
    built height under a point of the real structure."""
    def __init__(self, paths):
        d = cn.load_xml(paths)
        P, rail, T = [], [], []
        for s in d["segments"]:
            n = max(3, int(np.hypot(s["bez"][3][0] - s["bez"][0][0], s["bez"][3][2] - s["bez"][0][2]) / 2) + 2)
            Q = cn.bezier(s["bez"], n)
            tx, tz = tangents(Q[:, 0], Q[:, 2])
            P.append(Q); T.append(np.stack([tx, tz], 1)); rail += [cn.base_name(s["prefab"]) == "Train Track"] * len(Q)
        self.P, self.T, self.rail = np.concatenate(P), np.concatenate(T), np.array(rail)
        self.tree, self.idx = {}, {}
        for m in (True, False):
            self.idx[m] = np.nonzero(self.rail == m)[0]
            self.tree[m] = cKDTree(self.P[self.idx[m]][:, [0, 2]])

    def height(self, x, z, rail, within=15.0):
        """Built height of the line of this kind (rail or not) under each point that runs the same way, else NaN."""
        tx, tz = tangents(x, z)
        j = nearest_aligned(self.tree[rail], np.stack([x, z], 1), np.stack([tx, tz], 1),
                            self.T[self.idx[rail]], within)
        return np.where(j >= 0, self.P[self.idx[rail]][np.maximum(j, 0), 1], np.nan)

DIFF_MIN = 3.0     # a built line this far from the real surface...
DIFF_LEN = 30.0    # ...for this long is listed
MATCH = 20.0       # nearest real sample within this far in plan is the real surface under a built point
PORTAL_SPARE = 1.5 # a run below the real surface beside a real tunnel, mostly on slope or tunnel pieces,
                   # no deeper than portals.SLOPE_TOP plus this, is the game's mouth recipe (the slope
                   # 12 m under its open end, the mouth up to portals.OUTWARD_MOUTH outside the real
                   # portal): a real cutting into a real tunnel, flagged "portal" and not counted


def built_chains(paths):
    """The built segments as chains of 3D points every ~4 m: dicts with the pieces' names, their
    kinds and per-point (x, y, z), joined end to end through nodes with exactly two segments."""
    d = cn.load_xml(paths)
    segs = d["segments"]
    by = {}
    for s in segs:
        by.setdefault(s["a"], []).append(s); by.setdefault(s["b"], []).append(s)
    used, chains = set(), []
    for s0 in segs:
        if s0["id"] in used:
            continue
        # walk back to the start of the chain, then forward
        def other(s, node):
            return s["b"] if s["a"] == node else s["a"]
        first, node = s0, s0["a"]
        seen = {s0["id"]}
        while len(by[node]) == 2:
            nxt = [t for t in by[node] if t["id"] != first["id"]][0]
            if nxt["id"] in seen:
                break
            seen.add(nxt["id"]); first = nxt; node = other(nxt, node)
        chain, cur, node = [], first, node
        # orient: start from `node`
        used_here = set()
        while True:
            used_here.add(cur["id"])
            fwd = cur["a"] == node
            P = cn.bezier(cur["bez"], max(3, int(np.hypot(cur["bez"][3][0] - cur["bez"][0][0], cur["bez"][3][2] - cur["bez"][0][2]) / 4) + 2))
            chain.append((cur, P if fwd else P[::-1]))
            node = cur["b"] if fwd else cur["a"]
            if len(by[node]) != 2:
                break
            nxt = [t for t in by[node] if t["id"] != cur["id"]][0]
            if nxt["id"] in used_here:
                break
            cur = nxt
        used |= used_here
        chains.append(chain)
    return chains


def diff(ways, paths, out_path, scale=1.0):
    """Where the built lines are more than DIFF_MIN from the real surface for over DIFF_LEN.
    Each run is flagged "portal" (a tunnel mouth's approach: the mouth within OUTWARD_MOUTH of a real
    tunnel, the run beyond it slope, and no more than OUTWARD_MOUTH of tunnel over open real
    ground, no deeper than SLOPE_TOP + PORTAL_SPARE) or "covered" (a
    railway, or a road, under a roof or building the DSM read as a deck: real class bridge with no bridge
    tag in OpenStreetMap, the built line within DIFF_MIN of the real bare earth); both are
    faithful and compare_builds leaves them out. scale is the map's (OUTWARD_MOUTH is in real
    metres)."""
    import portals
    allx = np.concatenate([w["x"] for w in ways]); allz = np.concatenate([w["z"] for w in ways])
    ally = np.concatenate([w["surface"] for w in ways]); allg = np.concatenate([w["ground"] for w in ways])
    allc = np.concatenate([w["cls"] for w in ways])
    wid = np.concatenate([np.full(w["n"], i) for i, w in enumerate(ways)])
    mode = np.concatenate([np.full(w["n"], w["mode"] == "rail") for w in ways])
    trees = {m: cKDTree(np.stack([allx[mode == m], allz[mode == m]], 1)) for m in (True, False)}
    idx = {m: np.nonzero(mode == m)[0] for m in (True, False)}
    tang = np.concatenate([np.stack(tangents(w["x"], w["z"]), 1) for w in ways])
    # the real tunnels of each mode, for the portal flag
    tun = {m: (mode == m) & (allc == "tunnel") for m in (True, False)}
    tun_tree = {m: cKDTree(np.stack([allx[t], allz[t]], 1)) if t.any() else None for m, t in tun.items()}
    problems = []
    nlines = 0
    for chain in built_chains(paths):
        P = np.concatenate([p[:-1] for _, p in chain[:-1]] + [chain[-1][1]])
        piece = np.concatenate([[cn.kind_of(s["prefab"])] * (len(p) - 1) for s, p in chain[:-1]] + [[cn.kind_of(chain[-1][0]["prefab"])] * len(chain[-1][1])])
        pname = np.concatenate([[cn.base_name(s["prefab"])] * (len(p) - 1) for s, p in chain[:-1]] + [[cn.base_name(chain[-1][0]["prefab"])] * len(chain[-1][1])])
        rail = cn.base_name(chain[0][0]["prefab"]) == "Train Track"
        nlines += 1
        j = nearest_aligned(trees[rail], P[:, [0, 2]], np.stack(tangents(P[:, 0], P[:, 2]), 1), tang[idx[rail]], MATCH)
        ok = j >= 0
        k = np.where(ok, idx[rail][np.maximum(j, 0)], 0)
        real = np.where(ok, ally[k], np.nan)
        real_g = np.where(ok, allg[k], np.nan)
        cls = np.where(ok, allc[k], "")
        who = np.where(ok, wid[k], -1)
        diffy = P[:, 1] - real
        seglen = np.concatenate([[0], np.hypot(np.diff(P[:, 0]), np.diff(P[:, 2]))])
        for sign, label in ((1, "above"), (-1, "below")):
            mask = np.isfinite(diffy) & (sign * diffy > DIFF_MIN)
            for a, b in runs_of(mask):
                length = float(seglen[a + 1:b + 1].sum())
                if length < DIFF_LEN:
                    continue
                sl = slice(a, b + 1)
                m = (a + b) // 2
                names = []
                for i in dict.fromkeys(who[sl][who[sl] >= 0].tolist()):
                    nm = ways[i]["name"] or ways[i]["kind"]
                    if nm not in names:
                        names.append(nm)
                realcls = max(set(cls[sl]), key=list(cls[sl]).count)
                builtk = str(max(set(piece[sl]), key=list(piece[sl]).count))
                worst = float(diffy[sl][np.nanargmax(np.abs(diffy[sl]))])
                portal = False
                if label == "below" and builtk in ("tunnel", "slope") and tun_tree[rail] is not None:
                    reach = portals.OUTWARD_MOUTH * scale
                    dt = tun_tree[rail].query(P[sl][:, [0, 2]])[0]
                    ps, cs, ls = piece[sl], cls[sl], seglen[sl]
                    # the mouth within OUTWARD_MOUTH of a real tunnel, everything further out the
                    # slope after it, and no more tunnel over open real ground than OUTWARD_MOUTH
                    # (until 6 December 2026 one point near a real tunnel made the whole run a
                    # portal approach, however long)
                    portal = (float(dt.min()) <= reach
                              and bool(np.all(ps[dt > reach] == "slope"))
                              and float(ls[(ps == "tunnel") & (cs != "tunnel")].sum()) <= reach
                              and abs(worst) <= portals.SLOPE_TOP + PORTAL_SPARE)
                tagged = any(ways[i]["tags"].get("bridge") for i in set(who[sl].tolist()) if i >= 0)
                covered = (realcls == "bridge" and not tagged
                           and bool(np.nanmax(np.abs(P[sl, 1] - real_g[sl])) <= DIFF_MIN))
                problems.append(dict(portal=bool(portal), covered=covered,
                    type=label, x=float(P[m, 0]), z=float(P[m, 2]), length=round(length), diff=round(float(np.nanmean(diffy[sl])), 1),
                    worst=round(float(diffy[sl][np.nanargmax(np.abs(diffy[sl]))]), 1), real=str(realcls),
                    built=str(max(set(piece[sl]), key=list(piece[sl]).count)),
                    height=f"built {np.mean(P[sl, 1]):.0f} m, real {np.nanmean(real[sl]):.0f} m, ground {np.nanmean(real_g[sl]):.0f} m",
                    pieces=sorted(set(pname[sl].tolist())), names=names[:3], score=length * abs(float(np.nanmean(diffy[sl])))))
    problems.sort(key=lambda p: -p["score"])
    lines = ["Built lines more than 3 m from the real road or rail surface for over 30 m.",
             "above: the built line is higher than the real surface; below: lower. 'real' is what the surface really is there",
             "(LiDAR and OpenStreetMap, scripts/structure.py), 'built' the game piece used. Heights are game heights.", ""]
    for n, p in enumerate(problems, 1):
        extra = {k: p[k] for k in ("length", "diff", "worst", "real", "built", "height")}
        extra.update({k: True for k in ("portal", "covered") if p.get(k)})
        lines.append(f"{n:3d}. {p['type']:6s} at x {p['x']:7.0f}, z {p['z']:7.0f}  {extra}  {' / '.join(p['pieces'])}  [{', '.join(p['names'])}]")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    open(out_path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    tot = sum(p["length"] for p in problems)
    print(f"  {len(problems)} stretches ({tot / 1000:.1f} km) of {nlines} built lines are over {DIFF_MIN:.0f} m from the real surface; written to {out_path}")
    return problems


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--diff", action="store_true", help="also compare the build with the real structure")
    ap.add_argument("--diff-only", action="store_true", help="only the comparison, from the saved structure.json")
    ap.add_argument("--xml", action="append", help="Move It files to compare (default: the map's roads and railways)")
    ap.add_argument("--map", choices=maps.NAMES, help="the map the built files are on (default: the "
                    "map whose folder the --xml files are in, or true scale); another map than true "
                    "scale needs --diff-only, since the structure itself is the true-scale one")
    a = ap.parse_args()
    found = {m.name for m in (maps.for_path(p, default=None) for p in a.xml or []) if m}
    if len(found) > 1 or (a.map and found and found != {a.map}):
        ap.error("the --xml files and --map name different maps: " + ", ".join(sorted(found | {a.map} - {None})))
    the_map = maps.get(a.map or (found.pop() if found else maps.TRUE))
    if not the_map.is_true_scale and not a.diff_only:
        ap.error(f"the structure is made for the true-scale map only; use --diff-only --map {the_map.name} "
                 "to compare that map's build with it")
    paths = a.xml or the_map.files
    frame = None if the_map.is_true_scale else the_map.frame(the_map.natural)
    out = os.path.join(ROOT, "shots", *([] if the_map.is_true_scale else [the_map.name]), "structure_diff.txt")
    if not a.diff_only:
        lines, raws, res = build_structure()
        write_json(lines, raws, res, OUT + ".json")
    ways = load_json(frame=frame)
    summary(ways)
    reliability(ways)
    if not a.diff_only:
        draw_picture(ways, OUT + ".png")
    if a.diff or a.diff_only:
        diff(ways, paths, out, the_map.scale)


if __name__ == "__main__":
    main()
