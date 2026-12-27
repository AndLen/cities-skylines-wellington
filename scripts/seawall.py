"""Raise the strip of reclaimed land under roads and railways along the coast.

The heightmap's cells are 16 m across, so the narrow reclaimed strip that carries SH1, SH2 and
the railway round the harbour gets averaged with the sea beside it, and the land under them ends
up at or below sea level. The game then floods those roads. This script finds every cell of the
heightmap under or beside a road or track on the ground (not on a bridge or in a tunnel) that is
lower than LAND, raises it to LAND, fills the small lagoons left between lines running side by
side, and ramps the seaward edge down into the water by the distance from the pieces, so the
waterline runs smooth and parallel to them rather than along the cells' staircase (see LINE).

    python scripts/seawall.py            work out the strip from the built Move It files, save it to
                                         "true scale/Wellington seawall.json" and write
                                         "true scale/Wellington with roads.png": the natural land of
                                         Wellington.png, which is never changed, with the strip raised
    python scripts/seawall.py --apply    only write "Wellington with roads.png" from the saved strip
                                         (build_all.py runs this after make_map.py)
    python scripts/seawall.py --game     also raise the same cells in the running game, through the
                                         mod, as the editor's terrain brushes would
    python scripts/seawall.py --preview  draw the strip over the shaded map, to shots/seawall.png
    --map 1.5x                           the same for another map ("1.5x/Wellington 1.5x.png", its
                                         roads and railways, "... seawall.json" and "... with roads.png")

Every map gets the shore and the embankments. Their real data (structure.json, WATERFRONT below,
embankment.py's places) is in the true-scale map's game coordinates and moves onto the chosen map
with its frame (maps.py, netbuild.Frame.from_true); real distances grow with the map's scale and
heights never change. The files saved for another map record its centre and scale. --apply stops
with an error when the map's strip, shore or embankment file was saved for a different frame (the
map was made again somewhere else), unless --allow-empty is given, when it is left out with a
warning.

It also sets the shore (see SHORE_SAVED below): the platform under the south coast roads comes
down to the real road, and the CBD waterfront from Aotea Quay to Clyde Quay gets a hard edge at
the real quay line. Those cells are saved to the map's own shore file ("true scale/Wellington
shore.json", "1.5x/Wellington 1.5x shore.json" and so on) and written before the strip; --game does
not send them (push the whole heightmap with push_terrain.py instead).

The strip's cells only ever go up, so running it again changes nothing. The cells are in the game's grid:
i runs east and j north from the south-west corner; the heightmap's row is 1080 - j.
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image
from scipy import ndimage as nd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_net as cn
import maps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The natural land, as make_map.py makes it, is never changed: the land shaped for the roads is
# a copy of it, which the road and rail builds use and which can be imported instead.
NATURAL = os.path.join(ROOT, "true scale", "Wellington.png")
HEIGHTMAP = os.path.join(ROOT, "true scale", "Wellington with roads.png")
SAVED = os.path.join(ROOT, "true scale", "Wellington seawall.json")
FILES = [os.path.join(ROOT, "true scale", "Wellington roads.xml"),
         os.path.join(ROOT, "true scale", "Wellington railways.xml")]
# the maps (maps.py); the paths above are the true-scale map's
MAPS = maps.MAPS
MAP = maps.get(maps.TRUE)
SEA = 40.0
LAND = 43.5          # the strip's height: 3.5 m above the sea, like the real reclaimed land
BANK = 42.0          # the old strip's one-cell bank; the land under a piece's edge stays at least this high
MARGIN = 8.0         # metres of land each side of a piece, beyond its own half width
CLOSE = 2            # lagoons up to this many cells across between two lines are filled
RES, CELL, HALF = 1081, 16.0, 8640.0
RAW = 64.0           # raw height units per metre

# The shore: cells set to a height (not only raised), saved apart from the strip in SHORE_SAVED
# and written before it. Two parts, both worked out from real data rather than the network:
#  - the shore platform (shore_platform): where a road runs at the foot of a cliff by the sea, the
#    16 m cells average the platform with the cliff, so the cells under the road stand above the
#    real road and the game's band cuts a trench, with a shelf at road height on the sea side.
#    Cells near such a road come down to the real road (structure.json) and rise from it at
#    1 in PLATFORM_CUT inland and fall at 1 in PLATFORM_DROP towards the sea, only ever down,
#    and never below the lowest real ground (LiDAR) in the cell.
#  - the hard waterfront (waterfront): from Aotea Quay to Clyde Quay the real edge is wharves and
#    seawalls, but the LiDAR at 16 m gives a sloping sandy shore and reads the wharves as
#    sandbars. Inside WATERFRONT the land side of the OpenStreetMap coastline, and the wharves
#    mapped as piers, are land at least LAND high, and the water side is at least HARD_DEPTH deep,
#    so the shore drops straight from the quay into the sea. Near the line the cells follow a
#    plane through SEA at the real quay line (QUAY_RISE), so the waterline runs straight along it.
#  - the sea beside the strip (strip): sea cells just beyond the strip's waterline are set to its
#    ramp, so the line lands where the ramp puts it; they are saved with the shore, since they
#    are set (lowered or raised, always staying under SEA) rather than only raised.
SHORE_SAVED = os.path.join(ROOT, "true scale", "Wellington shore.json")
STRUCTURE = os.path.join(ROOT, "true scale", "Wellington structure.json")
# (SHORE_NEAR and the PLATFORM_ distances and slopes are in real metres, multiplied by the map's
# scale on another map; PLATFORM_KEEP is about the game's pieces and stays in game metres)
SHORE_NEAR = 96.0    # a road this close to the sea (16 m cells under SEA) is a shore road
PLATFORM_FLAT = 12.0 # cells this close to the real road come down to its real height
PLATFORM_REACH = 48.0
PLATFORM_CUT = 1.0   # inland the land may rise 1 m for every PLATFORM_CUT m beyond the flat
PLATFORM_DROP = 1.0  # towards the sea it falls 1 m for every PLATFORM_DROP m
BEACH = 41.0         # seaward cells are not lowered below this, so no new sea is made
PLATFORM_KEEP = 40.0 # cells this close to a tunnel or slope piece are left to portals.py
SHORE_CLASSES = ("grade", "embankment")
LAT, LON = -41.27, 174.82      # the true-scale map's centre, which WATERFRONT and structure.json use
WATERFRONT = (-3700.0, -2530.0, -2450.0, 800.0)   # x0, x1, z0, z1 on the true-scale map: Aotea Quay to Clyde Quay
HARD_DEPTH = 3.0     # water beside the quays is at least this deep (from QUAY_RISE metres out)
QUAY_RISE = 12.0     # metres from the quay line to LAND inland (see waterfront)
WATERFRONT_KEEP = 32.0  # land this close to a portal's slope piece is not raised
# The keep-outs above (and "other pieces keep their land") read the built network, which is in
# turn built on this land, so a full run is not a fixed point: rerunning it after a network
# rebuild moves a cell or two of the Frank Kitts lagoon by the Jervois Quay slope. --apply, which
# build_all.py runs, only replays the saved cells and is unaffected.


# Road embankments the 16 m cells average away (embankment.py works them out from the real road
# and the LiDAR and saves them here, one file per map): cells raised, like the strip.
BANKS_SAVED = os.path.join(ROOT, "true scale", "Wellington embankments.json")


def use_map(name):
    """Point the paths above at one of MAPS. The cells are the same 16 m grid on every map, and
    each map has its own strip, shore and embankment files. structure.json stays the true-scale
    one: it is moved onto the map through the map's frame."""
    global MAP, NATURAL, HEIGHTMAP, SAVED, FILES, SHORE_SAVED, BANKS_SAVED, _FRAME
    MAP = maps.get(name)
    base = MAP.base
    NATURAL, HEIGHTMAP, SAVED = MAP.natural, MAP.land, base + " seawall.json"
    FILES = MAP.files
    SHORE_SAVED, BANKS_SAVED = base + " shore.json", base + " embankments.json"
    _FRAME = None


_FRAME = None


def frame():
    """The chosen map's netbuild.Frame (on its natural land), for moving true-scale places onto it."""
    global _FRAME
    if _FRAME is None:
        _FRAME = MAP.frame(NATURAL)
    return _FRAME


def _same_frame(a, b):
    return max(abs(u - v) for u, v in zip(a, b)) < 1e-6


def save_cells(path, cells):
    """Save {(i, j): metres} as [[i, j, m], ...]. On a map other than true scale the list goes
    with the map's centre and scale, so a file saved for another frame can be told apart."""
    rows = [[i, j, m] for (i, j), m in sorted(cells.items())]
    data = rows if MAP.is_true_scale else {"lat": MAP.lat, "lon": MAP.lon, "scale": MAP.scale, "cells": rows}
    with open(path, "w") as f:
        json.dump(data, f)


def _saved_frame(data):
    """The (lat, lon, scale) a save_cells file was saved for, and its rows."""
    if isinstance(data, list):
        return (LAT, LON, 1.0), data
    return (data["lat"], data["lon"], data["scale"]), data["cells"]


def other_frame(path):
    """Whether the file at path exists but was saved for another frame than the chosen map's."""
    if not os.path.exists(path):
        return False
    saved, _ = _saved_frame(json.load(open(path)))
    return not _same_frame(saved, (MAP.lat, MAP.lon, MAP.scale))


def load_cells(path):
    """The cells saved by save_cells, {(i, j): metres}, or {} if there are none or they were
    saved for another frame. A bare list is the true-scale map's."""
    if not os.path.exists(path):
        return {}
    saved, rows = _saved_frame(json.load(open(path)))
    if not _same_frame(saved, (MAP.lat, MAP.lon, MAP.scale)):
        print(f"  warning: {os.path.relpath(path, ROOT)} was saved for another frame "
              f"(lat {saved[0]}, lon {saved[1]}, scale {saved[2]}); ignored")
        return {}
    return {(c[0], c[1]): c[2] for c in rows}


def load_heights():
    return np.asarray(Image.open(NATURAL)).astype(float) / RAW        # [row, col], row 0 north


def to_grid(H):
    """Heightmap rows (north first) as the game's grid [j, i] (south first)."""
    return H[::-1, :]


# The strip's seaward edge. Whole cells raised to LAND with a one-cell BANK left the waterline
# (where the game's ground crosses SEA) on the cells' staircase. Instead each cell near a piece
# gets a height from its distance D beyond the strip's edge (the piece's half width plus MARGIN
# from its curve): SEA + SLOPE * (LINE - D), capped at LAND. A plane sampled at the cell centres
# comes back as the same plane from the game's ground (bilinear in the editor, a monotone cubic on
# a city's 4 m grid), so the waterline runs at D = LINE, parallel to the piece, wherever the cells
# around it follow the ramp: on the land side they are raised to it, and on the water side (RING
# metres beyond the line) sea cells are set to it. LINE keeps the land under a piece at least as
# high as the old strip did: LAND up to D = 0, as the old core, and BANK or more as far as any
# corner of a square under the piece's edge can be (MARGIN beyond the strip's edge, a cell's
# diagonal from the edge).
SLOPE = 4.0 / CELL   # 4 m of height for every 16 m cell across the line
UNDER = CELL * 2 ** 0.5 - MARGIN   # the farthest beyond the strip's edge a cell can hold up a piece's edge
LINE = UNDER + (BANK - SEA) / SLOPE   # the waterline beyond the strip's edge: 22.6 m
RING = 24.0          # sea cells this far beyond the line follow the ramp (a cell's diagonal and more)


def _ramp(D):
    """The strip's height at distance D beyond its edge (negative inside)."""
    return np.minimum(LAND, SEA + SLOPE * (LINE - D))


def strip_distance(G):
    """For every cell, the distance in metres beyond the strip's edge (negative inside it,
    infinite far from any piece), from the ground pieces near low land, for heights G[j, i]."""
    net = cn.load_xml(FILES, curve="saved")
    D = np.full(G.shape, np.inf)
    jj, ii = np.mgrid[0:RES, 0:RES]
    reach = LINE + RING + CELL
    for s in net["segments"]:
        if cn.kind_of(s["prefab"]) != "ground":
            continue
        P = cn.bezier(s["bez"], max(3, int(np.hypot(s["bez"][3][0] - s["bez"][0][0],
                                                      s["bez"][3][2] - s["bez"][0][2]) / 2) + 2))
        r = s["halfWidth"] + MARGIN
        ci = (P[:, 0] + HALF) / CELL
        cj = (P[:, 2] + HALF) / CELL
        # (the old strip's test: a piece whose cells within r all stand at LAND needs nothing)
        lo_i, hi_i = int(max(0, ci.min() - r / CELL - 1)), int(min(RES - 1, ci.max() + r / CELL + 1))
        lo_j, hi_j = int(max(0, cj.min() - r / CELL - 1)), int(min(RES - 1, cj.max() + r / CELL + 1))
        if G[lo_j:hi_j + 1, lo_i:hi_i + 1].min() >= LAND:
            continue
        e = (r + reach) / CELL + 1
        lo_i, hi_i = int(max(0, ci.min() - e)), int(min(RES - 1, ci.max() + e))
        lo_j, hi_j = int(max(0, cj.min() - e)), int(min(RES - 1, cj.max() + e))
        I = ii[lo_j:hi_j + 1, lo_i:hi_i + 1].ravel()
        J = jj[lo_j:hi_j + 1, lo_i:hi_i + 1].ravel()
        X, Z = I * CELL - HALF, J * CELL - HALF
        d = np.min(np.hypot(X[:, None] - P[None, :, 0], Z[:, None] - P[None, :, 2]), axis=1) - r
        near = d <= reach
        D[J[near], I[near]] = np.minimum(D[J[near], I[near]], d[near])
    # fill lagoons between lines running side by side, as the old strip closed its cells
    # (CLOSE cells each way): where the strip closed over a cell, the cell is inside it
    inside = D <= 0
    closed = nd.binary_closing(inside, structure=np.ones((3, 3), bool), iterations=CLOSE) & ~inside
    D[closed] = 0.0
    return D


def strip(G, hard_water=None, quay=None):
    """Cells to raise, as {(i, j): metres}, and sea cells to set on the water side of the line,
    as {(i, j): metres}, for ground heights G[j, i]. Cells in hard_water (the hard waterfront's
    water) are never touched, and the quay's cells (the waterfront's land near its edge) are left
    to the waterfront except under a piece."""
    D = strip_distance(G)
    T = _ramp(D)
    keep = np.zeros(G.shape, bool)
    if hard_water is not None:
        keep |= hard_water
    if quay is not None:
        # except under a piece: a cell within UNDER of the strip's edge holds up the ground under
        # the piece's edge, and a road along the quay keeps its land (Jervois Quay by the lagoon)
        keep |= quay & (D > UNDER)
    raise_ = np.isfinite(D) & (D <= LINE) & (G < T - 0.01) & ~keep
    # the sea side: sea cells joined to the open sea (not a pond or the river inland)
    wet = G < SEA
    lab, _n = nd.label(wet)
    edge = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
    open_sea = np.isin(lab, list(edge))
    # and only beside the strip's own ramp: where the natural shore stands above the ramp at the
    # line (a beach in front of a road), the waterline is the natural one and its sea is left alone
    ramp_side = nd.binary_dilation(raise_ & (D > 0), structure=np.ones((3, 3), bool), iterations=2)
    ring = np.isfinite(D) & (D > LINE) & (D <= LINE + RING) & open_sea & ~keep & ramp_side
    T = np.round(T, 2)
    cells = {(int(i), int(j)): float(T[j, i]) for j, i in zip(*np.nonzero(raise_))}
    sea = {}
    for j, i in zip(*np.nonzero(ring)):
        m = float(min(T[j, i], SEA - 0.05))
        if abs(m - G[j, i]) >= 0.02:
            sea[(int(i), int(j))] = m
    return cells, sea


# ---------------------------------------------------------------- the shore (set, not raised)

def _game_xz(p):
    return frame().xz(p)


def _waterfront_box():
    """WATERFRONT moved onto the chosen map (x0, x1, z0, z1); it stays a box, since the move only
    stretches and shifts x and z."""
    x0, x1, z0, z1 = WATERFRONT
    (a0, a1), (b0, b1) = frame().from_true(np.array([x0, x1]), np.array([z0, z1]))
    return float(a0), float(a1), float(b0), float(b1)


def _cell_lidar_low(I, J):
    """The lowest real ground (LINZ's 2 m DEM, game heights) in each cell's 16 m square, or
    -inf where there is none."""
    try:
        import surface
        dem = surface.load("dem")
    except Exception as e:  # noqa: BLE001
        print(f"  no LiDAR ground to hold the shore to ({e})")
        return np.full(len(I), -np.inf)
    X, Z = frame().to_true(np.asarray(I) * CELL - HALF, np.asarray(J) * CELL - HALF)   # the LiDAR is in true-scale coordinates
    s = MAP.scale       # a cell's 16 m square is 16 / scale real metres across
    lo = np.full(len(X), np.inf)
    for a in np.arange(-7.0, 7.01, 2.0):
        for b in np.arange(-7.0, 7.01, 2.0):
            lo = np.fmin(lo, surface.game_height(dem.at_xz(X + a / s, Z + b / s)))
    del dem
    return np.where(np.isfinite(lo), lo, -np.inf)


def _shore_road_points(dsea):
    """Samples of the real roads (structure.json, moved onto the chosen map) at grade or on a bank
    within SHORE_NEAR of the sea, as arrays x, z, real surface height, distance to the sea.
    Samples off the map are left out."""
    if not os.path.exists(STRUCTURE):
        print("  no structure.json: no shore platform")
        return [np.zeros(0)] * 4
    xs, zs, hs = [], [], []
    for w in json.load(open(STRUCTURE, encoding="utf-8"))["ways"]:
        if w.get("mode") != "road":
            continue
        n = w["n"]
        cls = np.empty(n, dtype=object)
        for (k, c), nxt in zip(w["classes"], [c[0] for c in w["classes"][1:]] + [n]):
            cls[k:nxt] = c
        h = np.array([np.nan if v is None else v for v in w["surface"]], float)
        ok = np.isin(cls, SHORE_CLASSES) & np.isfinite(h)
        xs.append(np.asarray(w["x"], float)[ok]); zs.append(np.asarray(w["z"], float)[ok]); hs.append(h[ok])
    x, z, h = np.concatenate(xs), np.concatenate(zs), np.concatenate(hs)
    if not MAP.is_true_scale:
        x, z = frame().from_true(x, z)
        x, z = np.asarray(x, float), np.asarray(z, float)
        on = (np.abs(x) <= HALF) & (np.abs(z) <= HALF)
        x, z, h = x[on], z[on], h[on]
    d = nd.map_coordinates(dsea, [(z + HALF) / CELL, (x + HALF) / CELL], order=1, mode="nearest")
    near = d <= SHORE_NEAR * MAP.scale
    return x[near], z[near], h[near], d[near]


def shore_platform(G):
    """Cells to lower under and beside the roads along the shore, as {(i, j): metres}, for
    ground heights G[j, i] (south row first). See the note at SHORE_SAVED."""
    from scipy.spatial import cKDTree
    s = MAP.scale
    flat, reach, cut, drop = PLATFORM_FLAT * s, PLATFORM_REACH * s, PLATFORM_CUT * s, PLATFORM_DROP * s
    sea = G < SEA
    dsea = nd.distance_transform_edt(~sea) * CELL
    px, pz, ph, pd = _shore_road_points(dsea)
    if not len(px):
        return {}
    tree = cKDTree(np.c_[px, pz])
    jj, ii = np.mgrid[0:RES, 0:RES]
    X, Z = ii.ravel() * CELL - HALF, jj.ravel() * CELL - HALF
    d, k = tree.query(np.c_[X, Z], distance_upper_bound=reach)
    cand = np.isfinite(d) & ~sea.ravel()
    idx = np.nonzero(cand)[0]
    d, k = d[idx], k[idx]
    I, J = ii.ravel()[idx], jj.ravel()[idx]
    g = G[J, I]
    seaward = dsea[J, I] < pd[k]
    beyond = np.maximum(0.0, d - flat)
    target = np.where(seaward, ph[k] - beyond / drop, ph[k] + beyond / cut)
    # every other built piece keeps the land it stands on: a road climbing away from the shore,
    # a railway beside it, a bridge's ends. The shore road itself (its built pieces within 10 real
    # metres, 10 * s on the map, of a real shore point) is left out, since it is to come down to
    # the real height.
    net = cn.load_xml(FILES, curve="saved")
    ox, oz, oy, tx, tz = [], [], [], [], []
    for seg in net["segments"]:
        b = seg["bez"]
        L = np.hypot(b[3][0] - b[0][0], b[3][2] - b[0][2])
        P = cn.bezier(b, max(3, int(L / 4) + 2))
        kind = cn.kind_of(seg["prefab"])
        if kind in ("tunnel", "slope"):
            tx.append(P[:, 0]); tz.append(P[:, 2])
            continue
        if kind == "ground":
            dd, _ = tree.query(P[:, [0, 2]], distance_upper_bound=10.0 * s)
            P = P[~np.isfinite(dd)]
        ox.append(P[:, 0]); oz.append(P[:, 2]); oy.append(P[:, 1])
    keep = np.zeros(len(idx), bool)
    if tx:
        dd, _ = cKDTree(np.c_[np.concatenate(tx), np.concatenate(tz)]).query(
            np.c_[X[idx], Z[idx]], distance_upper_bound=PLATFORM_KEEP + 12.0)
        keep = np.isfinite(dd)
    if ox:
        ox, oz, oy = np.concatenate(ox), np.concatenate(oz), np.concatenate(oy)
        if len(ox):
            od, ok_ = cKDTree(np.c_[ox, oz]).query(np.c_[X[idx], Z[idx]], k=8, distance_upper_bound=reach)
            fin = np.isfinite(od)
            env = np.where(fin, oy[np.minimum(ok_, len(oy) - 1)] + np.maximum(0.0, od - flat) / cut, -np.inf)
            target = np.maximum(target, env.max(axis=1))
    want = (target < g - 0.25) & ~keep
    I, J, g, target, seaward = I[want], J[want], g[want], target[want], seaward[want]
    lo = _cell_lidar_low(I, J)
    floor = np.where(seaward, np.maximum(lo, BEACH), lo)
    new = np.minimum(g, np.maximum(target, floor))
    cells = {}
    for i, j, m, was in zip(I, J, new, g):
        if was - m >= 0.25:
            cells[(int(i), int(j))] = round(float(m), 2)
    return cells


def waterfront_mask(G):
    """Inside WATERFRONT, the cells that are land and the cells that are water by the
    OpenStreetMap coastline and the wharves mapped as piers, as two masks [j, i], and each cell
    centre's signed distance in metres to that quay line (positive on land, nan outside the box).
    A cell goes with the side its centre is on (a few are then opened to join the sea)."""
    from PIL import ImageDraw
    x0, x1, z0, z1 = _waterfront_box()
    F = 4.0
    nx, nz = int((x1 - x0) / F), int((z1 - z0) / F)
    px = lambda p: ((_game_xz(p)[0] - x0) / F, (z1 - _game_xz(p)[1]) / F)
    osm = os.path.join(ROOT, "cache", "osm")
    wall_img = Image.new("L", (nx, nz), 0)
    dr = ImageDraw.Draw(wall_img)
    lines = []          # the real lines in game metres, for the distance to the quay line below
    for w in json.load(open(os.path.join(osm, "coastline.json"), encoding="utf-8"))["elements"]:
        if len(w.get("geometry", [])) > 1:
            dr.line([px(p) for p in w["geometry"]], fill=255, width=2)
            lines.append(np.array([_game_xz(p) for p in w["geometry"]]))
    wall = np.asarray(wall_img) > 0
    lab, n = nd.label(~wall)
    # which side is sea: the side mostly under the sea in the natural land
    fx, fz = np.meshgrid(x0 + (np.arange(nx) + 0.5) * F, z1 - (np.arange(nz) + 0.5) * F)
    wet = nd.map_coordinates(G, [(fz + HALF) / CELL, (fx + HALF) / CELL], order=1, mode="nearest") < SEA
    frac = nd.mean(wet, lab, range(1, n + 1))
    sea_ids = [k + 1 for k, f in enumerate(frac) if f > 0.5]
    sea_f = np.isin(lab, sea_ids)
    # the coastline's own pixels go with their nearest side
    _, (ri, ci) = nd.distance_transform_edt(wall, return_indices=True)
    sea_f = sea_f[ri, ci]
    pier_img = Image.new("L", (nx, nz), 0)
    dp = ImageDraw.Draw(pier_img)
    for e in json.load(open(os.path.join(osm, "harbour.json"), encoding="utf-8"))["elements"]:
        t = e.get("tags", {})
        g_ = e.get("geometry") or []
        if t.get("man_made") in ("pier", "quay", "breakwater") and len(g_) >= 4 and g_[0] == g_[-1]:
            dp.polygon([px(p) for p in g_], fill=255)
            lines.append(np.array([_game_xz(p) for p in g_]))
    # only wharves wide enough to stand as land: a marina's pontoons and narrow jetties, under
    # 16 m across, open out of the mask and stay water
    pier = nd.binary_opening(np.asarray(pier_img) > 0, structure=np.ones((4, 4), bool))
    land_f = ~sea_f | pier
    # the side of the quay line each point is on, from the raster's signed distance (positive on
    # land; pixel centres are half a pixel inside their side of the edge)
    sd_f = np.where(land_f, nd.distance_transform_edt(land_f) - 0.5, -(nd.distance_transform_edt(~land_f) - 0.5)) * F
    land = np.zeros((RES, RES), bool)
    water = np.zeros((RES, RES), bool)
    i_lo, i_hi = int(np.ceil((x0 + 8 + HALF) / CELL)), int(np.floor((x1 - 8 + HALF) / CELL))
    j_lo, j_hi = int(np.ceil((z0 + 8 + HALF) / CELL)), int(np.floor((z1 - 8 + HALF) / CELL))
    off = np.array([-6.0, -2.0, 2.0, 6.0])
    frac = np.zeros((RES, RES))
    for j in range(j_lo, j_hi + 1):
        for i in range(i_lo, i_hi + 1):
            X, Z = i * CELL - HALF, j * CELL - HALF
            # (kept inside the raster: on another map the box isn't a whole number of 4 m steps)
            c = np.minimum(((X + off - x0) / F).astype(int), nx - 1)
            r = np.minimum(((z1 - (Z + off)) / F).astype(int), nz - 1)
            f = land_f[np.ix_(r, c)].mean()
            frac[j, i] = f
            (land if f >= 0.5 else water)[j, i] = True
    # (raster row and column of each cell centre; the raster's pixel k has its centre at k + 0.5)
    J_, I_ = np.mgrid[0:RES, 0:RES]
    cr = (z1 - (J_ * CELL - HALF)) / F - 0.5
    cc = ((I_ * CELL - HALF) - x0) / F - 0.5
    side = nd.map_coordinates(sd_f, [cr, cc], order=1, mode="nearest")
    # the distance to the quay line itself, from the coastline and the wharves' outlines where
    # they are the edge between land and water in the raster (not where a wharf's outline runs
    # over land, or a narrow jetty that stays water), so the line is where OpenStreetMap has it
    # rather than on the raster's 4 m pixels
    from scipy.spatial import cKDTree
    pts = []
    for L in lines:
        for a, b in zip(L[:-1], L[1:]):
            k_ = max(1, int(np.hypot(*(b - a)) / 1.0))
            pts.append(a + np.linspace(0, 1, k_, endpoint=False)[:, None] * (b - a))
    pts = np.concatenate(pts) if pts else np.zeros((0, 2))
    pc = np.floor((pts[:, 0] - x0) / F).astype(int)
    pr = np.floor((z1 - pts[:, 1]) / F).astype(int)
    ok = (pc >= 1) & (pc < nx - 1) & (pr >= 1) & (pr < nz - 1)
    pts, pc, pr = pts[ok], pc[ok], pr[ok]
    some_land = nd.maximum_filter(land_f, size=3)[pr, pc]
    some_water = ~nd.minimum_filter(land_f, size=3)[pr, pc]
    pts = pts[some_land & some_water]
    sd = side
    if len(pts):
        d, _ = cKDTree(pts).query(np.c_[(I_ * CELL - HALF).ravel(), (J_ * CELL - HALF).ravel()],
                                  distance_upper_bound=3 * CELL)
        d = d.reshape(RES, RES)
        sd = np.where(np.isfinite(d), np.where(side >= 0, d, -d), side)
    # each cell goes with the side of the line its centre is on (rather than the side covering
    # most of its square, which can differ near a corner), so its height and its side agree
    inb = land | water
    land = inb & (sd >= 0)
    water = inb & ~land
    # a wharf end or a dolphin that makes only a cell or three of land standing alone in the sea
    # would be a spike: it stays water
    box = np.zeros((RES, RES), bool)
    box[j_lo:j_hi + 1, i_lo:i_hi + 1] = True
    lab, n = nd.label(land | (~box & (G >= SEA)))
    if n:
        size = nd.sum(np.ones_like(lab), lab, range(1, n + 1))
        small = np.isin(lab, [k + 1 for k, sz in enumerate(size) if sz < 4]) & land
        land &= ~small
        water |= small
    _join_to_sea(G, land, water, frac)
    box_ = np.zeros((RES, RES), bool)
    box_[j_lo:j_hi + 1, i_lo:i_hi + 1] = True
    sd = np.where(box_, sd, np.nan)
    return land, water, sd


def _join_to_sea(G, land, water, frac):
    """Water the waterfront closes off from the open sea, such as the Frank Kitts lagoon, whose
    real mouth under the bridge is narrower than a cell, would stay dry: the game's sea fills from
    the map edge. Each closed-off pool gets the cheapest line of cells to the open sea, by how much
    of each cell is land, turned to water."""
    import heapq
    for _ in range(20):
        wet = (np.where(land, np.maximum(G, LAND), np.where(water, np.minimum(G, SEA - HARD_DEPTH), G))) < SEA
        lab, _n = nd.label(wet)
        edge = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
        open_sea = np.isin(lab, list(edge))
        pools = water & wet & ~open_sea
        if not pools.any():
            return
        plab, _ = nd.label(pools)
        start = list(zip(*np.nonzero(plab == plab[tuple(np.argwhere(pools)[0])])))
        dist = {c: 0.0 for c in start}
        prev = {}
        heap = [(0.0, c) for c in start]
        goal = None
        while heap:
            d, (j, i) = heapq.heappop(heap)
            if d > dist.get((j, i), np.inf):
                continue
            if open_sea[j, i]:
                goal = (j, i)
                break
            for dj, di in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                n_ = (j + dj, i + di)
                if not (land[n_] or water[n_] or open_sea[n_]) or d > 40:
                    continue
                nd_ = d + (0.0 if (wet[n_] and not land[n_]) else frac[n_] + 0.05)
                if nd_ < dist.get(n_, np.inf):
                    dist[n_] = nd_; prev[n_] = (j, i)
                    heapq.heappush(heap, (nd_, n_))
        if goal is None:
            print("  a closed-off pool on the waterfront found no way to the sea; left as land")
            for j, i in start:
                water[j, i] = False; land[j, i] = True
            continue
        c = prev.get(goal)
        while c is not None and c in prev:
            land[c] = False; water[c] = True
            c = prev[c]
        if c is not None:
            land[c] = False; water[c] = True


def waterfront(G):
    """Cells to set for the hard waterfront, as {(i, j): metres}, the water mask (which the
    strip must not raise) and the quay mask (which it raises only under a piece). See the note
    at SHORE_SAVED."""
    land, water, sd = waterfront_mask(G)
    # the land beside a portal's slope is portals.py's: raising it moves the slope's open end
    # (the Jervois Quay underpass, whose slope came out too steep)
    from scipy.spatial import cKDTree
    sx, sz = [], []
    for s in cn.load_xml(FILES, curve="saved")["segments"]:
        if cn.kind_of(s["prefab"]) == "slope":
            P = cn.bezier(s["bez"], 17)
            sx.append(P[:, 0]); sz.append(P[:, 2])
    if sx:
        jj, ii = np.nonzero(land | water)
        d, _ = cKDTree(np.c_[np.concatenate(sx), np.concatenate(sz)]).query(
            np.c_[ii * CELL - HALF, jj * CELL - HALF], distance_upper_bound=WATERFRONT_KEEP)
        near = np.isfinite(d)
        land[jj[near], ii[near]] = False
    # heights from the signed distance to the quay line: a plane through SEA at the line, rising
    # to LAND QUAY_RISE metres inland and falling as steeply into the sea, so the waterline of
    # the game's ground (bilinear in the editor, a monotone cubic on a city's 4 m grid, both of
    # which give back a plane) runs along the real line instead of the cells' staircase. A cell
    # keeps its side of the line (a pier's cell whose centre is just over the edge stays a hair
    # above or below SEA), and water opened through land (a lagoon's way out, a lone wharf end) is
    # HARD_DEPTH deep.
    deep = SEA - HARD_DEPTH
    k = (LAND - SEA) / QUAY_RISE
    s_ = np.nan_to_num(sd, nan=0.0)
    hl = np.clip(SEA + k * s_, SEA + 0.25, LAND)
    # the water side follows the plane in both directions within a cell's diagonal of the line
    # (the corners of any square the line crosses: deeper water there comes up to the plane and
    # shallower goes down to it, to as deep as LAND is high), and further out only comes down to
    # deep, as the old waterfront did. So HARD_DEPTH holds from QUAY_RISE metres out, about the
    # nearest cell centre; at the line itself the ground meets the sea, as the cells always made it
    near = np.nan_to_num(sd, nan=-np.inf) > -CELL * 1.5
    hw = np.where(s_ >= 0, deep, np.where(near, np.clip(SEA + k * s_, SEA - (LAND - SEA), SEA - 0.25), deep))
    cells = {}
    # land within QUAY_RISE of the line is set to the plane both ways (the 16 m cells average a
    # wharf's deck with the sea beside it, and a natural cell left higher than the plane bends the
    # line out); further in it is only raised, to LAND
    edge = np.nan_to_num(sd, nan=np.inf) < QUAY_RISE
    for j, i in zip(*np.nonzero(land & ((G < hl - 0.01) | (edge & (G > hl + 0.01))))):
        cells[(int(i), int(j))] = round(float(hl[j, i]), 2)
    up = near & (s_ < 0) & (G < hw - 0.01)
    for j, i in zip(*np.nonzero(water & ((G > hw + 0.01) | up))):
        cells[(int(i), int(j))] = round(float(hw[j, i]), 2)
    # the land near the quay line, whose height the waterfront sets below LAND: the strip leaves
    # it alone, or its ramp would put the cells' staircase back
    quay = land & (hl < LAND)
    return cells, water, quay


def shore_cells(G):
    """The shore platform and the hard waterfront, as {(i, j): metres} to set, the
    waterfront's water mask and its quay (the land near the line it sets below LAND)."""
    plat = shore_platform(G)
    G2 = G.copy()
    for (i, j), m in plat.items():
        G2[j, i] = m
    front, water, quay = waterfront(G2)
    cells = dict(plat)
    cells.update(front)
    print(f"shore: {len(plat)} cells lowered for the shore platform, "
          f"{sum(1 for m in front.values() if m > SEA)} waterfront cells raised (up to {LAND} m), "
          f"{sum(1 for m in front.values() if m < SEA)} waterfront water cells set (to {SEA - HARD_DEPTH} m "
          f"further out, on the quay's plane near it)")
    return cells, water, quay


def with_shore(H, shore):
    """Raw heights H [row, col] (north first) with the shore cells set."""
    H = H.copy()
    for (i, j), m in shore.items():
        H[RES - 1 - j, i] = int(round(m * RAW))
    return H


def load_shore():
    return load_cells(SHORE_SAVED)


def load_banks():
    """The saved embankment cells, {(i, j): metres}, to raise as the strip is."""
    return load_cells(BANKS_SAVED)


def land_raw(banks=True):
    """The roads heightmap's land as seawall.py writes it, raw values [row, col] north row first:
    the natural land with the saved shore set and the saved strip raised. Anything that rebuilds
    "Wellington with roads.png" from Wellington.png (earthworks.py's base, netbuild's land before
    the earthworks) should start from this, or the shore is lost."""
    H = with_shore(np.asarray(Image.open(NATURAL)).astype(np.int64), load_shore())
    for (i, j), m in load_cells(SAVED).items():
        r = RES - 1 - j
        H[r, i] = max(H[r, i], int(round(m * RAW)))
    for (i, j), m in (load_banks() if banks else {}).items():
        r = RES - 1 - j
        H[r, i] = max(H[r, i], int(round(m * RAW)))
    return H


def work_out(G):
    """The shore cells to set and the strip's cells to raise, both {(i, j): metres}, for the
    natural heights G[j, i]. The sea cells on the water side of the strip's line are set, so
    they go with the shore."""
    shore, hard_water, quay = shore_cells(G)
    G = G.copy()
    for (i, j), m in shore.items():
        G[j, i] = m
    cells, sea = strip(G, hard_water, quay)
    shore = dict(shore)
    shore.update(sea)
    print(f"strip: {sum(1 for m in cells.values() if m >= LAND)} cells raised to {LAND} m and "
          f"{sum(1 for m in cells.values() if m < LAND)} on the ramp down to the waterline; "
          f"{len(sea)} sea cells set to the ramp beyond it")
    return shore, cells


def heights(cells, shore=None):
    """The roads heightmap's raw values [row, col], north row first, as apply_to_heightmap
    writes it (the natural land, the shore set, the strip and the embankments raised), and the
    number of cells raised."""
    H = np.asarray(Image.open(NATURAL)).astype(np.int64)
    if shore:
        H = with_shore(H, shore)
    n = 0
    for (i, j), m in list(cells.items()) + list(load_banks().items()):
        r, v = RES - 1 - j, int(round(m * RAW))
        if v > H[r, i]:
            H[r, i] = v
            n += 1
    return H, n


def apply_to_heightmap(cells, shore=None):
    H, n = heights(cells, shore)
    Image.fromarray(H.astype(np.uint16)).save(HEIGHTMAP)
    return n


def send_to_game(cells):
    import game
    items = sorted(cells.items())
    changed = 0
    for k in range(0, len(items), 4000):
        batch = items[k:k + 4000]
        ans = game.send(["terrainset raise"] + [f"{i} {j} {int(round(m * RAW))}" for (i, j), m in batch], timeout=120)
        if not ans.get("ok"):
            raise SystemExit(f"the game said: {ans}")
        changed += ans["changed"]
        print(f"  sent {min(k + 4000, len(items))} of {len(items)} cells, {ans['changed']} raised", flush=True)
    return changed


def preview(G, cells, path):
    shade = np.clip((G - SEA) / 60.0, 0, 1)
    rgb = np.stack([shade * 200 + 40] * 3, -1)
    rgb[G <= SEA] = (90, 140, 200)
    for (i, j), m in cells.items():
        rgb[j, i] = (255, 60, 0) if m == LAND else (255, 200, 0)
    img = Image.fromarray(rgb[::-1].astype(np.uint8))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="only raise the heightmap from the saved strip")
    ap.add_argument("--game", action="store_true", help="also raise the cells in the running game")
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--allow-empty", action="store_true",
                    help="with --apply, write the land even when the saved strip, shore or embankments "
                         "were saved for another frame (they are left out)")
    maps.add_argument(ap)
    a = ap.parse_args(argv)
    use_map(a.map)
    if a.apply:
        # with no saved strip (a new map) the roads heightmap is still written, from the natural
        # land with the shore and the embankments, so the network build has land to stand on; a
        # full run works the strip out once there is a network. A file saved for another frame (the
        # map was moved) stops it instead, since the land would quietly lose its strip or shore,
        # unless --allow-empty says that is meant
        stale = [p for p in (SAVED, SHORE_SAVED, BANKS_SAVED) if other_frame(p)]
        if stale and not a.allow_empty:
            sys.exit("these were saved for another frame than the " + MAP.name + " map's: "
                     + ", ".join(os.path.relpath(p, ROOT) for p in stale)
                     + "; run seawall.py (and embankment.py) without --apply to work them out again, "
                       "or give --allow-empty to write the land without them")
        cells = load_cells(SAVED)
        if not cells:
            print("no saved strip for this map: writing the natural land with the shore only")
        shore = load_shore()
    else:
        G = to_grid(load_heights())
        shore, cells = work_out(G)
        save_cells(SHORE_SAVED, shore)
        save_cells(SAVED, cells)
        print(f"  saved to {os.path.relpath(SHORE_SAVED, ROOT)} and {os.path.relpath(SAVED, ROOT)}")
        if a.preview:
            G = G.copy()
            for (i, j), m in shore.items():
                G[j, i] = m
            preview(G, cells, os.path.join(ROOT, "shots", "seawall.png" if a.map == "true scale" else f"seawall {a.map}.png"))
    print(f"heightmap: {len(shore)} shore cells set, {apply_to_heightmap(cells, shore)} cells raised")
    if a.game:
        print(f"game: {send_to_game(cells)} cells raised (the shore cells are not sent: push the whole heightmap for those)")


if __name__ == "__main__":
    main(sys.argv[1:])
