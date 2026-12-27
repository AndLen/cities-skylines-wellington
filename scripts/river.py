"""The Hutt River's channel in the true-scale heightmap.

    python scripts/river.py                 print the channel's profile: bed, banks, width
    python scripts/river.py --write         also write "true scale/Wellington river.png", a copy
                                            of the heightmap with the channel recut, and a
                                            picture of what changed

The river's course comes from OpenStreetMap (cache/osm/water.json): the centreline way
"Te Awa Kairangi / Hutt River" and the river-area polygon around it. make_map.py already
cuts a channel 64 m wide and 4 m below the valley floor that never rises downstream. The
recut channel follows the same centreline but:
  - takes its width from the OpenStreetMap river area (at least 48 m),
  - keeps the bed a set depth below the lower of its two banks, and
  - falls steadily all the way to the sea, instead of running flat for the first 2.6 km,
    so water put in where the river enters the map runs downhill the whole way.
It never raises the ground, and leaves everything more than 100 m from the channel alone.
"""
import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as nd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netbuild import Frame  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HEIGHTMAP = os.path.join("true scale", "Wellington.png")
OUT = os.path.join("true scale", "Wellington river.png")
LAT, LON = -41.27, 174.82
HALF = 8640.0
N = 1081
CELL = 2 * HALF / (N - 1)
SEA = 40.0
RIVER_WAY = 213661648          # Te Awa Kairangi / Hutt River, the centreline
RIVER_AREA = 2797170           # the river-area multipolygon around it

# the recut channel
MIN_WIDTH = 48.0               # metres
DEPTH = 3.0                    # bed this far below the lower bank
MIN_FALL = 0.0015              # bed falls at least 1.5 m per km
MOUTH_BED = SEA - 2.0          # bed where the river reaches the sea
BANK_SLOPE = 0.5               # banks rise 1 m for every 2 m outwards


def _frame():
    # the true-scale map only: the Hutt River isn't on the 1.5x or 1.75x maps, and everything
    # here, and in water_design.py and water.py, is in the true-scale map's coordinates
    return Frame(HEIGHTMAP, LAT, LON, 1.0)


def _osm():
    with open(os.path.join(ROOT, "cache", "osm", "water.json"), encoding="utf-8") as fh:
        els = json.load(fh)["elements"]
    way = next(e for e in els if e["type"] == "way" and e["id"] == RIVER_WAY)
    area = next((e for e in els if e["type"] == "relation" and e["id"] == RIVER_AREA), None)
    return way, area


def _ring(area, frame):
    """The river area's outline as one closed ring of game x, z. Its two outer ways are
    the two banks, joined end to end."""
    parts = [[frame.xz(p) for p in m["geometry"]] for m in area["members"] if m.get("geometry")]
    ring = parts.pop(0)
    while parts:
        end = np.array(ring[-1])
        best = min(range(len(parts)), key=lambda i: min(np.hypot(*(np.array(parts[i][0]) - end)),
                                                       np.hypot(*(np.array(parts[i][-1]) - end))))
        p = parts.pop(best)
        if np.hypot(*(np.array(p[-1]) - end)) < np.hypot(*(np.array(p[0]) - end)):
            p = p[::-1]
        ring += p
    return np.array(ring)


def area_mask(frame, res=4.0, box=None):
    """The river area rasterised at res metres. Returns (mask, x0, z0) with row 0 at the
    south edge."""
    _, area = _osm()
    ring = _ring(area, frame)
    x0, z0, x1, z1 = box or (ring[:, 0].min() - 50, ring[:, 1].min() - 50, ring[:, 0].max() + 50, ring[:, 1].max() + 50)
    w, h = int((x1 - x0) / res) + 1, int((z1 - z0) / res) + 1
    img = Image.new("L", (w, h), 0)
    ImageDraw.Draw(img).polygon([((x - x0) / res, (z - z0) / res) for x, z in ring], fill=255)
    return np.asarray(img) > 0, x0, z0, res


def centreline(frame, step=16.0):
    """The centreline inside the map, every step metres, running downstream."""
    way, _ = _osm()
    pts = np.array([frame.xz(p) for p in way["geometry"]])
    inside = (np.abs(pts[:, 0]) <= HALF) & (np.abs(pts[:, 1]) <= HALF)
    first, last = np.argmax(inside), len(inside) - np.argmax(inside[::-1])
    # include the point just outside the map so the line reaches the edge
    pts = pts[max(0, first - 1):last]
    seg = np.hypot(*np.diff(pts, axis=0).T)
    s = np.r_[0, np.cumsum(seg)]
    ss = np.arange(0, s[-1], step)
    x, z = np.interp(ss, s, pts[:, 0]), np.interp(ss, s, pts[:, 1])
    keep = (np.abs(x) <= HALF) & (np.abs(z) <= HALF)
    x, z = x[keep], z[keep]
    s = np.r_[0, np.cumsum(np.hypot(np.diff(x), np.diff(z)))]
    return s, x, z


def profile(step=16.0, frame=None):
    """Along the centreline: bed height, each bank's crest (the highest ground 40 to 100 m
    out), the lowest ground beyond each bank (100 to 400 m out) and the river area's width."""
    frame = frame or _frame()
    s, x, z = centreline(frame, step)
    tx, tz = np.gradient(x), np.gradient(z)
    L = np.hypot(tx, tz)
    tx, tz = tx / L, tz / L
    nx, nz = -tz, tx                       # left when facing downstream
    g = lambda off: frame.ground(x + nx * off, z + nz * off)
    bed = np.min([g(o) for o in (-16, -8, 0, 8, 16)], axis=0)
    crest = lambda sign: np.max([g(sign * o) for o in range(40, 101, 8)], axis=0)
    beyond = lambda sign: np.min([g(sign * o) for o in range(100, 401, 16)], axis=0)
    mask, mx0, mz0, res = area_mask(frame)
    def inside(off):
        px, pz = x + nx * off, z + nz * off
        c = np.clip(((px - mx0) / res).astype(int), 0, mask.shape[1] - 1)
        r = np.clip(((pz - mz0) / res).astype(int), 0, mask.shape[0] - 1)
        return mask[r, c]
    # width: how far the river area reaches each side of the centreline
    reach_l = np.zeros(len(s)); reach_r = np.zeros(len(s))
    alive_l = np.ones(len(s), bool); alive_r = np.ones(len(s), bool)
    for o in np.arange(0, 300, 2.0):
        alive_l &= inside(o); alive_r &= inside(-o)
        reach_l[alive_l] = o; reach_r[alive_r] = o
    return dict(s=s, x=x, z=z, nx=nx, nz=nz, bed=bed, left=crest(1), right=crest(-1),
                beyond_left=beyond(1), beyond_right=beyond(-1), width=reach_l + reach_r)


def describe(p, every=320):
    print("Hutt River in the true-scale heightmap, from where it enters the map (s = 0) to the sea.")
    print("Heights in metres; the sea is at 40. Left and right as seen looking downstream.")
    print("     s      x      z    bed  left bank right bank  beyond L  beyond R  area width")
    for i in range(0, len(p["s"]), max(1, int(every / (p["s"][1] - p["s"][0])))):
        print(f"  {p['s'][i]:5.0f} {p['x'][i]:6.0f} {p['z'][i]:6.0f}  {p['bed'][i]:5.1f}  {p['left'][i]:8.1f}  "
              f"{p['right'][i]:9.1f}  {p['beyond_left'][i]:8.1f}  {p['beyond_right'][i]:8.1f}  {p['width'][i]:6.0f}")
    bed = p["bed"]
    rises = np.nonzero(np.diff(bed) > 0.05)[0]
    print(f"\nLength in the map {p['s'][-1]:.0f} m. Bed {bed[0]:.1f} m at the edge, {bed[-1]:.1f} m at the end.")
    below = np.nonzero(bed < SEA)[0]
    if len(below):
        print(f"Bed first below the sea level at s = {p['s'][below[0]]:.0f} m.")
    flat = np.nonzero(bed > bed[0] - 0.3)[0]
    print(f"Bed stays within 0.3 m of its height at the edge for the first {p['s'][flat[-1]]:.0f} m.")
    if len(rises):
        print(f"Bed rises downstream at {len(rises)} places, the largest by {np.diff(bed).max():.2f} m "
              f"at s = {p['s'][np.argmax(np.diff(bed))]:.0f} m.")
    else:
        print("Bed never rises downstream.")
    low = np.minimum(p["left"], p["right"]) - bed
    print(f"Lower bank above the bed: {low.min():.1f} to {low.max():.1f} m, median {np.median(low):.1f} m.")


def recut(frame, p):
    """New heights with the channel recut. Returns (new heights, channel mask)."""
    g = frame.g.copy()
    s, x, z = p["s"], p["x"], p["z"]
    width = np.clip(nd.median_filter(p["width"], 9), MIN_WIDTH, 160)
    width = nd.uniform_filter1d(width, 9)
    bank = nd.uniform_filter1d(np.minimum(p["left"], p["right"]), 15)
    # where the river is already at the sea, keep the existing bed (the estuary)
    at_sea = np.nonzero(p["bed"] <= SEA)[0]
    mouth = at_sea[0] if len(at_sea) else len(s) - 1
    # start no higher than the existing bed where the river enters, then fall at least
    # MIN_FALL per metre, and stay at least DEPTH below the lower bank
    bed = np.empty(len(s))
    bed[0] = min(p["bed"][0], bank[0] - DEPTH)
    for i in range(1, len(s)):
        bed[i] = min(bed[i - 1] - MIN_FALL * (s[i] - s[i - 1]), bank[i] - DEPTH)
    bed[mouth:] = np.minimum(bed[mouth:], MOUTH_BED)
    bed = np.maximum(bed, MOUTH_BED - 1.0)              # no deeper than a metre below the mouth
    # heightmap cells near the line: distance to the nearest centreline sample
    rows = np.arange(N)
    cz = HALF - rows * CELL                             # row 0 is north
    cx = -HALF + rows * CELL
    from scipy.spatial import cKDTree
    tree = cKDTree(np.c_[x, z])
    r0 = int(max(0, (HALF - z.max() - 150) / CELL)); r1 = int(min(N - 1, (HALF - z.min() + 150) / CELL))
    c0 = int(max(0, (x.min() + HALF - 150) / CELL)); c1 = int(min(N - 1, (x.max() + HALF + 150) / CELL))
    RR, CC = np.mgrid[r0:r1 + 1, c0:c1 + 1]
    px, pz = cx[CC], cz[RR]
    d, k = tree.query(np.c_[px.ravel(), pz.ravel()])
    d, k = d.reshape(RR.shape), k.reshape(RR.shape)
    half = width[k] / 2
    target = bed[k] + np.maximum(0, d - half) * BANK_SLOPE
    sub = g[r0:r1 + 1, c0:c1 + 1]
    new = np.where(d <= half + 100, np.minimum(sub, target), sub)
    g[r0:r1 + 1, c0:c1 + 1] = new
    channel = np.zeros_like(g, bool)
    channel[r0:r1 + 1, c0:c1 + 1] = d <= half
    return g, channel, bed


def flood_report(box_fn, frame=None, wet=0.05):
    """Ask the game for the water in the Hutt Valley and count the wet cells that are
    neither in the river channel nor in the sea."""
    frame = frame or _frame()
    p = profile(16, frame)
    x0, z0, x1, z1 = 5600, 3200, 8640, 8640
    depth, ground, (gx0, gz0, cell) = box_fn(x0, z0, x1, z1)
    nz, nx = depth.shape
    X = gx0 + np.arange(nx) * cell
    Z = gz0 + np.arange(nz) * cell
    XX, ZZ = np.meshgrid(X, Z)
    from scipy.spatial import cKDTree
    d, k = cKDTree(np.c_[p["x"], p["z"]]).query(np.c_[XX.ravel(), ZZ.ravel()])
    d, k = d.reshape(XX.shape), k.reshape(XX.shape)
    half = np.maximum(p["width"][k], 64) / 2
    in_channel = d <= half + 24
    sea = (ground < SEA) | (ground + depth <= SEA + 0.3)    # the harbour, and land it laps
    out = (depth > wet) & ~in_channel & ~sea
    lab, n = nd.label(out)
    lines = [f"Wet cells (over {wet * 100:.0f} cm) in the box x {x0}..{x1}, z {z0}..{z1}: "
             f"{int((depth > wet).sum())}, of which in the channel {int(((depth > wet) & in_channel).sum())}, "
             f"at sea level {int(((depth > wet) & sea & ~in_channel).sum())}, elsewhere {int(out.sum())}"]
    sizes = nd.sum(out, lab, range(1, n + 1)) if n else []
    for i in np.argsort(sizes)[::-1][:8]:
        m = lab == i + 1
        r, c = np.nonzero(m)
        lines.append(f"  patch of {int(sizes[i])} cells around x {X[c].mean():.0f}, z {Z[r].mean():.0f}, "
                     f"deepest {depth[m].max():.2f} m, {d[m].min():.0f} m from the centreline")
    ch = (depth > wet) & in_channel
    lines.append(f"Channel cells wet: {int(ch.sum())} of {int(in_channel.sum())} near the centreline")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    frame = _frame()
    p = profile(16, frame)
    describe(p)
    if not a.write:
        return
    g, channel, bed = recut(frame, p)
    diff = g - frame.g
    print(f"\nRecut channel: bed {bed[0]:.1f} m at the edge, falling to {bed[-1]:.1f} m; "
          f"{int((diff < -0.05).sum())} cells lowered, by up to {-diff.min():.1f} m "
          f"(median {-np.median(diff[diff < -0.05]):.1f} m); nothing raised.")
    for i in range(0, len(p["s"]), 40):
        print(f"  s {p['s'][i]:5.0f}  old bed {p['bed'][i]:5.1f}  new bed {bed[i]:5.1f}")
    out = os.path.join(ROOT, OUT)
    Image.fromarray(np.clip(np.round(g / 1024 * 65535), 0, 65535).astype(np.uint16)).save(out)
    # picture of the change around the river: red where lowered
    r0, r1, c0, c1 = 0, 700, 800, N
    sub = diff[r0:r1, c0:c1]
    shade = np.clip((frame.g[r0:r1, c0:c1] - SEA) / 80, 0, 1) * 200 + 40
    rgb = np.stack([shade, shade, shade], -1)
    low = sub < -0.05
    rgb[low] = np.stack([255 + 0 * sub, 200 + 20 * sub, 200 + 20 * sub], -1)[low].clip(0, 255)
    rgb[frame.g[r0:r1, c0:c1] < SEA] = (40, 80, 160)
    Image.fromarray(rgb.astype(np.uint8)).resize(((c1 - c0) * 2, (r1 - r0) * 2), Image.NEAREST).save(
        os.path.join(ROOT, "true scale", "Wellington river changes.png"))
    print(f"Written {OUT} and 'true scale/Wellington river changes.png'")


if __name__ == "__main__":
    main()
