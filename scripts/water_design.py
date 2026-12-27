"""The Hutt River's water surface, designed instead of left to the simulation, and the sea
cells the heightmap cuts off from the open sea. Runs offline; scripts/water.py uses it to set
the water in the game.

    python scripts/water_design.py           print the design and the cut-off sea
    python scripts/water_design.py --write   also save the pins to
                                             "true scale/Wellington water sources.json"

The design, from review/game_rules/opp_water.md:
  - Along the river's centreline (river.py), every 16 m: the bed (the lowest cell within
    16 m) and the lower of the two bank crests (the highest ground 40 to 100 m out each side).
  - The water surface is the bed plus DEPTH, no higher than FREEBOARD under the lower bank,
    never rising downstream, and never under the sea level. Where it reaches the sea level the
    sea holds it and nothing more is needed.
  - Pins hold it: a natural water source with rate PIN_RATE has a radius of
    sqrt(rate) * 0.4 + 10 = 15.9 m, and placed exactly on a water-grid vertex it acts on that
    one cell only (its neighbours are 16 m away and the game's test is strictly less than).
    It fills that cell to its target and drains anything above it, so it cannot flood a bank.
    One every PIN_EVERY samples, on the lowest vertex near the centreline, none within
    EDGE_GAP of the map edge (the game holds every edge cell at the sea level).
  - The channel cells (within half the river area's width, at least 32 m, of the centreline)
    get the surface of their nearest centreline sample: waterfill fills them to it at the
    start, and waterhold uses it plus HOLD_ROOM as the ceiling there.

The ground is the true-scale heightmap the game was given ("Wellington with roads.png"),
or, from water.py, the ground the water sees in the game (BlockHeights) where it differs.
"""
import argparse
import json
import os
import sys

import numpy as np
from scipy import ndimage as nd
from scipy.spatial import cKDTree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import river  # noqa: E402
from netbuild import Frame  # noqa: E402

ROOT = river.ROOT
GAME_MAP = os.path.join("true scale", "Wellington with roads.png")
SAVED = os.path.join(ROOT, "true scale", "Wellington water sources.json")
HALF, N, CELL, SEA = river.HALF, river.N, river.CELL, river.SEA

DEPTH = 1.5          # m of water over the bed
FREEBOARD = 0.5      # m the surface stays under the lower bank
PIN_RATE = 220       # radius 15.93 m: one vertex only
PIN_EVERY = 5        # centreline samples (16 m each) between pins: 80 m
EDGE_GAP = 3         # cells kept clear of the map edge
HOLD_ROOM = 0.3      # m above the designed surface before the hold takes water away


def ground_grid(path=GAME_MAP):
    """Heights in metres as G[j, i]: i east, j north (row 0 the south edge), as the game's
    water grid. The PNG's top row is north. The true-scale map's heightmaps only."""
    import maps
    other = maps.for_path(path if os.path.isabs(path) else os.path.join(ROOT, path), default=None)
    if other is not None and not other.is_true_scale:
        sys.exit(f"{path} is the {other.name} map's; the river design is for the true-scale map only "
                 "(the Hutt River isn't on the other maps)")
    frame = Frame(path, river.LAT, river.LON, 1.0)
    return frame, frame.g[::-1].copy()


def cell_of(x, z):
    return (np.clip(np.rint((np.asarray(x) + HALF) / CELL), 0, N - 1).astype(int),
            np.clip(np.rint((np.asarray(z) + HALF) / CELL), 0, N - 1).astype(int))


def design(G, prof):
    """The designed surface, the pins and the channel cells, from the ground grid G and
    river.profile()'s centreline and widths."""
    x, z, s = prof["x"], prof["z"], prof["s"]
    nx, nz = prof["nx"], prof["nz"]
    ci, cj = cell_of(x, z)
    bed = np.full(len(s), np.inf)
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            bed = np.minimum(bed, G[np.clip(cj + dj, 0, N - 1), np.clip(ci + di, 0, N - 1)])
    def crest(sign):
        hs = []
        for off in range(40, 101, 8):
            i, j = cell_of(x + sign * nx * off, z + sign * nz * off)
            hs.append(G[j, i])
        return np.max(hs, axis=0)
    bank = np.minimum(crest(1), crest(-1))
    w = np.minimum(bed + DEPTH, bank - FREEBOARD)
    w = np.minimum.accumulate(w)                 # never rising downstream
    w = np.maximum(w, SEA)
    river_part = w > SEA + 0.02

    pins, used = [], set()
    for k in range(0, len(s), PIN_EVERY):
        if not river_part[k]:
            continue
        best = None
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                i, j = ci[k] + di, cj[k] + dj
                if min(i, j) < EDGE_GAP or max(i, j) > N - 1 - EDGE_GAP:
                    continue
                if best is None or G[j, i] < G[best[1], best[0]]:
                    best = (i, j)
        if best is None or best in used or G[best[1], best[0]] > w[k] - 0.1:
            continue
        used.add(best)
        pins.append(dict(i=int(best[0]), j=int(best[1]), x=best[0] * CELL - HALF, z=best[1] * CELL - HALF,
                         s=round(float(s[k])), target=round(float(w[k]), 2),
                         ground=round(float(G[best[1], best[0]]), 2)))

    # channel cells and their designed surface
    half = np.maximum(prof["width"], 64) / 2
    i0, i1 = max(0, ci.min() - 12), min(N - 1, ci.max() + 12)
    j0, j1 = max(0, cj.min() - 12), min(N - 1, cj.max() + 12)
    JJ, II = np.mgrid[j0:j1 + 1, i0:i1 + 1]
    d, k = cKDTree(np.c_[x, z]).query(np.c_[(II * CELL - HALF).ravel(), (JJ * CELL - HALF).ravel()])
    d, k = d.reshape(II.shape), k.reshape(II.shape)
    inside = (d <= half[k]) & (II >= 1) & (II <= N - 2) & (JJ >= 1) & (JJ <= N - 2)
    near = d <= half[k] + CELL
    surf = w[k]
    g = G[j0:j1 + 1, i0:i1 + 1]
    fill = inside & (surf > SEA + 0.02) & (g < surf - 0.02)
    ceil = near & (surf > SEA + 0.02)
    cells = lambda m, v: [(int(a), int(b), round(float(c), 2)) for a, b, c in zip(II[m], JJ[m], v[m])]
    return dict(s=s, x=x, z=z, bed=bed, bank=bank, w=w, pins=pins,
                fill=cells(fill, surf), ceilings=cells(ceil, surf + HOLD_ROOM),
                channel=[(int(a), int(b)) for a, b in zip(II[near], JJ[near])],
                dry=int((river_part & (bed >= w)).sum()))


def cut_off_sea(G):
    """Cells under the sea level that no path of cells under the sea level joins to the map
    edge: the water flows only between a cell and its four neighbours."""
    low = G < SEA
    lab, n = nd.label(low)                       # four-neighbour by default
    edge = set(np.unique(np.r_[lab[0], lab[-1], lab[:, 0], lab[:, -1]])) - {0}
    out = []
    for p in range(1, n + 1):
        if p in edge:
            continue
        m = lab == p
        jj, ii = np.nonzero(m)
        rim = nd.binary_dilation(m) & ~m
        rj, ri = np.nonzero(rim)
        r = np.argmin(G[rim])
        out.append(dict(cells=int(m.sum()), x=round(float(ii.mean() * CELL - HALF)), z=round(float(jj.mean() * CELL - HALF)),
                        lowest=round(float(G[m].min()), 2), spill=round(float(G[rim][r]), 2),
                        spill_x=round(float(ri[r] * CELL - HALF)), spill_z=round(float(rj[r] * CELL - HALF))))
    out.sort(key=lambda p: -p["cells"])
    return out


def save_pins(des, path=SAVED):
    with open(path, encoding="utf-8") as fh:
        saved = json.load(fh)
    saved["river_pins"] = {
        "note": ("Pins for the Hutt River, from scripts/water_design.py: one natural source on one "
                 "water-grid vertex each, rate 220 (radius 15.9 m, so it acts on that cell alone), "
                 "holding the designed surface (bed + 1.5 m, at least 0.5 m under the lower bank, never "
                 "rising downstream). Place them instead of the four wide Hutt River sources with "
                 "python scripts/water.py place --pins, after python scripts/water.py fill. Designed "
                 "offline on 5 December 2026 and not yet tried in the game."),
        "rate": PIN_RATE, "depth": DEPTH, "freeboard": FREEBOARD,
        "pins": [dict(x=p["x"], z=p["z"], target=p["target"], s=p["s"]) for p in des["pins"]],
    }
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(saved, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    frame, G = ground_grid()
    prof = river.profile(16, frame)
    des = design(G, prof)
    s, w, bed, bank = des["s"], des["w"], des["bed"], des["bank"]
    print(f"Hutt River designed surface on '{GAME_MAP}': bed + {DEPTH} m, {FREEBOARD} m under the lower bank, "
          f"never rising downstream")
    print("     s      x      z    bed  surface  depth  lower bank")
    for k in range(0, len(s), 20):
        print(f"  {s[k]:5.0f} {des['x'][k]:6.0f} {des['z'][k]:6.0f}  {bed[k]:5.1f}  {w[k]:7.2f}  {w[k] - bed[k]:5.2f}  {bank[k]:7.1f}")
    above = np.nonzero(w > SEA + 0.02)[0]
    if len(above):
        print(f"The surface is above the sea level for the first {s[above[-1]]:.0f} m of {s[-1]:.0f} m; "
              f"the sea holds the rest.")
    print(f"{len(des['pins'])} pins, {len(des['fill'])} channel cells to fill, {len(des['ceilings'])} ceilings for the hold; "
          f"{des['dry']} samples where the bed is at or above the surface.")
    thin = [p for p in des["pins"] if p["target"] - p["ground"] < 0.5]
    if thin:
        print(f"{len(thin)} pins hold less than 0.5 m of water.")
    for name, path in (("Wellington.png", os.path.join("true scale", "Wellington.png")), ("Wellington with roads.png", GAME_MAP)):
        _, g = ground_grid(path)
        cut = cut_off_sea(g)
        print(f"\nSea cells in {name} cut off from the map edge: {sum(p['cells'] for p in cut)} in {len(cut)} patches")
        for p in cut[:15]:
            print(f"  {p['cells']:4d} cells at x {p['x']:6d}, z {p['z']:6d}: lowest {p['lowest']:5.2f} m, "
                  f"lowest way out {p['spill']:5.2f} m at x {p['spill_x']}, z {p['spill_z']}")
    if a.write:
        save_pins(des)
        print(f"\nSaved {len(des['pins'])} pins to {os.path.relpath(SAVED, ROOT)}")


if __name__ == "__main__":
    main()
