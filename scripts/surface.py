"""The real surface of Wellington, from LINZ's 1 m digital surface model, beside the bare ground.

LINZ publishes two LiDAR models of the same 1 m grid in its open nz-elevation bucket, in the same
Topo50 sheets and the same Cloud Optimised GeoTIFFs (see lidar.py):

  dem_1m   the bare earth. Buildings, trees, vehicles and bridges are taken out and the gaps filled
           in from the ground around them.
  dsm_1m   the top of whatever is there: bridge decks and viaducts, embankments, buildings, trees.

The difference between them (DSM minus DEM) is what stands on the ground: a bridge deck over a
gully, a viaduct over a road, a building, a tree. Where a road or railway lies on the ground the
two agree. structure.py uses the pair to work out the real height of each road and railway.

This reads the 2 m copy of each model (level 1 of the file) over the whole map, with HTTP range
requests through lidar.py's reader, and keeps the DSM under cache/lidar_dsm/ (the DEM tiles go in
cache/lidar as before). The two mosaics are saved there as dsm_L1.npy and dem_L1.npy so they load
in a few seconds. A 2 m pixel is the average of the 1 m pixels under it, which keeps a 10 m rail
deck and a 20 m motorway deck clear; the 4 m copy that lidar.py uses for the heightmap would not.

Heights are real metres above NZVD2016. The game's land is the real ground raised by 42 m (the sea
at 40 m is real 0 m less 2; see make_map.py), so game_height() adds that.

  python -I scripts/surface.py      fetches both models for the map and saves the mosaics
"""
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lidar

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "cache", "lidar_dsm")
DSM_BASE = "https://nz-elevation.s3.ap-southeast-2.amazonaws.com/new-zealand/new-zealand/dsm_1m/2193/"
DEM_BASE = lidar.BASE
LEVEL = 1                 # 2 m pixels
LAT, LON, HALF = -41.27, 174.82, 8640.0     # the true-scale map
RAISE = 42.0              # how far the game's land is above the real ground (make_map.py: SEA + FREEBOARD)
M_PER_DEG = 111320.0      # the build's own conversion (netbuild.py)


def game_height(h):
    """Game height of a real height above sea level (the game raises land by 42 m and has no
    land below its coast)."""
    return RAISE + np.clip(h, 0.0, None)


def frame_to_latlon(x, z):
    """Latitude and longitude of game x, z for the true-scale map, the inverse of netbuild.Frame.xz."""
    k = math.cos(math.radians(LAT))
    return LAT + np.asarray(z, float) / M_PER_DEG, LON + np.asarray(x, float) / (M_PER_DEG * k)


def map_box(margin=300.0):
    """The map's NZTM box: west, south, east, north."""
    pts = [(x, z) for x in (-HALF, HALF) for z in (-HALF, HALF)]
    la, lo = frame_to_latlon([p[0] for p in pts], [p[1] for p in pts])
    return lidar.box_for(la, lo, margin)


class Grid:
    """A raster in NZTM with NaN for no data. at() reads it with bilinear interpolation."""
    def __init__(self, a, e0, n1, res):
        self.a, self.e0, self.n1, self.res = a, e0, n1, res

    def at(self, E, N, order=1):
        from scipy import ndimage as nd
        N, E = np.asarray(N, float), np.asarray(E, float)
        shape = N.shape
        row = (self.n1 - N.ravel()) / self.res - 0.5
        col = (E.ravel() - self.e0) / self.res - 0.5
        return nd.map_coordinates(self.a, [row, col], order=order, mode="constant", cval=np.nan).reshape(shape)

    def at_xz(self, x, z, order=1):
        la, lo = frame_to_latlon(x, z)
        E, N = lidar.to_nztm(la, lo)
        return self.at(E, N, order)


def _path(kind):
    return os.path.join(CACHE, f"{kind}_L{LEVEL}.npy"), os.path.join(CACHE, f"{kind}_L{LEVEL}.json")


def load(kind):
    """The mosaic of "dsm" or "dem" for the map as a Grid, fetching it the first time."""
    import json
    npy, meta = _path(kind)
    os.makedirs(CACHE, exist_ok=True)
    if not os.path.exists(npy):
        e0, n0, e1, n1 = map_box()
        base, cache = (DSM_BASE, CACHE) if kind == "dsm" else (DEM_BASE, lidar.CACHE)
        print(f"fetching the 2 m {kind.upper()} for the map", flush=True)
        a, ge0, gn1, res = lidar.mosaic(e0, n0, e1, n1, LEVEL, f"{kind}: ", base, cache)
        np.save(npy, a.astype(np.float32))
        json.dump(dict(e0=ge0, n1=gn1, res=res), open(meta, "w"))
        print(f"  {kind}: {a.shape[1]} x {a.shape[0]} pixels, {np.isfinite(a).mean() * 100:.1f}% with data")
    m = json.load(open(meta))
    return Grid(np.load(npy), m["e0"], m["n1"], m["res"])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    dem, dsm = load("dem"), load("dsm")
    for kind, g in (("dem", dem), ("dsm", dsm)):
        print(f"{kind}: {g.a.shape}, {np.nanmin(g.a):.1f} to {np.nanmax(g.a):.1f} m")
    # how much of the map has data in each, and how the two differ over the whole map
    both = np.isfinite(dem.a) & np.isfinite(dsm.a)
    d = (dsm.a - dem.a)[both]
    print(f"both models have data over {both.mean() * 100:.1f}% of the pixels; DSM minus DEM: "
          f"median {np.median(d):.2f} m, within 0.3 m for {np.mean(np.abs(d) < 0.3) * 100:.0f}%, "
          f"over 3 m for {np.mean(d > 3) * 100:.1f}% (buildings, trees, decks)")
