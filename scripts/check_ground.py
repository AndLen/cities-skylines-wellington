"""Ground pieces that float over the ground or sink into it, along their whole length, offline.

    python -I scripts/check_ground.py [--xml FILE --xml FILE] [--heightmap PNG] [--base COMMIT]
                                       [--json OUT] [--map 1.5x]

The files and heightmap default to the map's own (--map, true scale by default).

Works out with terrain_sim.py the ground a city would show for the built Move It files (detail
heights on every tile, as a city with 81 Tiles 2 has them) and walks every ground piece (not
bridge, elevated, tunnel or slope) along its own mesh every STEP metres. The road's height is
the game's: the mesh runs between the piece's corners, which sit at their nodes' heights where a
junction or bend cuts them back, and its middle points sit level with its ends (the files give
flat directions), so the height eases out of each end and into the other on a smoothstep.

It reports, for each kind of fault, the pieces and the places (pieces within PLACE m of each
other count as one place), with the worst first:

  floating   the road runs more than FLOAT m above the ground the game would show; for each,
             what set the ground there: almost always another ground piece whose band reaches
             it and is lower (the game keeps the lowest level where bands overlap)
  buried     the ground the game would show is more than FLOAT m above the road
  off land   the road runs more than OFF_LAND m above or below the heightmap between its
             nodes, beyond what its two nodes already are: a piece laid straight over a gully,
             through a spur or round a hairpin with its nodes on the land. Each is checked
             against the real road's surface from LiDAR ("true scale/Wellington structure.json"):
             most are real cuttings and banks that the 16 m heightmap smooths away, so these
             are listed but don't count against a build
  low deck   an elevated piece (not a bridge) whose deck is less than LOW_DECK m above the
             ground the game would show: the game digs the land to 1.5 m under an elevated
             deck, so a deck built at ground level sits in a trench, and a street made
             elevated there can't be zoned. Taking a floating ground piece off the ground by
             making it elevated drops it from "floating", so this catches it if the deck then
             isn't really up in the air

The first SKIP metres at each end are left out of floating, buried and low deck, since the node's own
shaping (junction wedges, the corner cut) decides the ground there.

With --base COMMIT it also checks the files committed at COMMIT (on that commit's heightmap)
and says whether this build is worse: more floating, buried or low-deck pieces than the base,
beyond SLACK. Exit code 1 if it is. compare_builds.py --sim runs the same comparison.

On 5 December 2026 (build bb6b403, city ground): 167 pieces floating at 99 places (worst
7.3 m), 144 of them over a lower piece beside them; 23 buried; 85 off the land, 54 of which
follow the real road's surface. With --detail none (the Map Editor) 556 pieces float at 269
places, worst 14.9 m, which matches the 597 at 288 places measured in the game that day.
"""
import argparse
import json
import math
import os
import subprocess
import sys
import tempfile

import numpy as np
from scipy.ndimage import map_coordinates

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import terrain_sim as ts  # noqa: E402
import maps  # noqa: E402

STEP = 2.0        # metres between samples along a piece
SKIP = 8.0        # metres at each end left to the node's shaping
FLOAT = 1.0       # metres above or below the shown ground that count
LOW_DECK = 1.5    # an elevated deck less than this above the shown ground is too low
OFF_LAND = 2.0    # metres off the heightmap between nodes, beyond the nodes' own, that count
PLACE = 60.0      # pieces closer than this make one place
SLACK = 0.02      # this much more (as a share of the base) still passes


def bilinear(grid, x, z):
    return map_coordinates(grid, [np.asarray(z) / 16 + 540, np.asarray(x) / 16 + 540], order=1, mode="nearest")


def samples(net, kind="ground"):
    """Every piece of this kind's own mesh every STEP metres: (piece ids, x, y, z, distance from the
    nearer node, fraction along the mesh, the mesh's length).

    The game draws a piece between its corners, not between its nodes (NetSegment.CalculateCorner,
    review/game_rules/junctions.md): at a junction or bend each corner is cut back along the piece
    and sits at the node's height, the junction between the corners is drawn level at that height,
    and the piece's mesh eases from its corners at one end to those at the other. Its centre line
    is taken midway between the two side curves terrain_sim.segment_quads shapes the ground from,
    which are the same curves. (Until 8 December 2026 the height eased from node to node: a piece
    falling 10 m to a junction that cuts it back 20 m read as hanging 2.6 m over the ground it
    levels itself, at -5121,-2699 on the true-scale residential map.)"""
    ids, P, dend, tt, lens = [], [], [], [], []
    for s in net.segs:
        if s["info"].kind != kind:
            continue
        a, b = s["a"], s["b"]
        A, B = net.nodes[a]["pos"], net.nodes[b]["pos"]
        c18, c21 = net.corner(s["id"], a, True), net.corner(s["id"], b, True)
        c19, c20 = net.corner(s["id"], a, False), net.corner(s["id"], b, False)
        sm_a, sm_b = net.nodes[a]["kind"] == "middle", net.nodes[b]["kind"] == "middle"
        b16 = ts.make_bez(c18[0], c18[1], c20[0], c20[1], sm_a, sm_b)
        b17 = ts.make_bez(c19[0], c19[1], c21[0], c21[1], sm_a, sm_b)
        # arc length along the mesh's centre in plan, from a fine polyline
        tf = np.linspace(0, 1, 65)
        pf = (ts.bez_pos(b16, tf) + ts.bez_pos(b17, tf)) / 2
        sf = np.concatenate([[0], np.cumsum(np.hypot(np.diff(pf[:, 0]), np.diff(pf[:, 2])))])
        L = float(sf[-1])
        if L < 0.5:
            continue
        sv = np.linspace(0, L, max(2, int(math.ceil(L / STEP)) + 1))
        t = np.interp(sv, sf, tf)
        P.append(np.stack([np.interp(t, tf, pf[:, k]) for k in range(3)], 1))
        ids += [s["id"]] * len(t)
        # from the nodes, as before: what the corners cut off counts towards SKIP
        da = math.hypot(pf[0, 0] - A[0], pf[0, 2] - A[2])
        db = math.hypot(pf[-1, 0] - B[0], pf[-1, 2] - B[2])
        dend.append(np.minimum(sv + da, L - sv + db))
        tt.append(t)
        lens.append(np.full(len(t), L))
    return (np.array(ids), np.concatenate(P), np.concatenate(dend), np.concatenate(tt), np.concatenate(lens))


FINE = 4.0        # a city's ground has a point every 4 m (the detail patches), where the heightmap's are 16 m
KERB = 0.9        # the kerb is read this share of the half width from the centre line


def fine_ground(sim, x0, x1, z0, z1, detail="all"):
    """The ground a city shows over a small box, worked out at the city's own 4 m points:
    (the points' x, their z, the heights [z, x]). terrain_sim.rasterise applies each piece's
    quads only at the heightmap's 16 m points, which is all the simulation was ever compared
    with; the game applies the same quads at every 4 m point of a bought tile
    (review/game_rules/structures.md). Between two 16 m points the land is then whatever a
    straight line between them gives, and beside a step that is wrong: a lower road 25 m away
    levels the land out to 13.7 m from its own centre line, which is 11 m short of the upper
    road's, but a 16 m point 11 to 16 m to the side of the upper road falls inside that band
    and drags the reading under the upper road's centre line down by up to a third of the
    height between the two (4.5 m read at -1562,-1962 on true scale, where the 4 m ground is at
    the road). The same quads, widths, level, cap and fade rules as rasterise, at 4 m points."""
    f = sim.get("_fine")
    if f is None:
        q, edges, heights, _ = sim["quads"]
        w, W = ts.inner_width(q, heights, dict(ts.PARAMS, detail=detail))
        f = sim["_fine"] = {"q": q, "neg": ~edges, "heights": heights, "w": w, "W": W,
                            "x0": q[:, :, 0].min(1) - W - 1, "x1": q[:, :, 0].max(1) + W + 1,
                            "z0": q[:, :, 2].min(1) - W - 1, "z1": q[:, :, 2].max(1) + W + 1}
    q, neg, heights, w, W = f["q"], f["neg"], f["heights"], f["w"], f["W"]
    half = 8640.0
    gx = np.arange(math.floor((x0 + half) / FINE) * FINE - half, x1 + FINE, FINE)
    gz = np.arange(math.floor((z0 + half) / FINE) * FINE - half, z1 + FINE, FINE)
    GX, GZ = np.meshgrid(gx, gz)
    px, pz = GX.ravel(), GZ.ravel()
    n = len(px)
    pmin, pmax, smin = np.zeros(n), np.full(n, 1024.0), np.zeros(n)
    target, divider = bilinear(sim["raw"], px, pz).astype(float), np.ones(n)
    for k in np.nonzero((f["x1"] >= x0) & (f["x0"] <= x1) & (f["z1"] >= z0) & (f["z0"] <= z1))[0]:
        m = np.nonzero((px >= f["x0"][k]) & (px <= f["x1"][k]) & (pz >= f["z0"][k]) & (pz <= f["z1"][k]))[0]
        if not len(m):
            continue
        kk = np.full(len(m), k)
        keep, d2, h = ts.plane_at(q[kk, 0], q[kk, 1], q[kk, 2], q[kk, 3], neg[kk], W[kk], px[m], pz[m])
        if not keep.any():
            continue
        m, d2, h = m[keep], d2[keep], h[keep]
        hk = int(heights[k])
        inner = d2 <= w[k] ** 2
        mi, hi = m[inner], h[inner]
        if hk & 1:
            pmin[mi] = np.maximum(pmin[mi], hi); pmax[mi] = np.minimum(pmax[mi], hi)
            target[mi] += 4 * hi; divider[mi] += 4.0
        if hk & 4:
            pmax[mi] = np.minimum(pmax[mi], hi)
        if hk & 16:
            smin[mi] = np.maximum(smin[mi], hi)
        if hk & 3:
            mr = m[~inner]
            dd = np.sqrt(d2[~inner]) - 5.656854
            wt = np.maximum(0.0, (np.sqrt(12.0 / np.maximum(0.187878788, dd)) * 0.5 - 0.5) * 4)
            target[mr] += h[~inner] * wt; divider[mr] += wt
    fin = np.minimum(np.maximum(np.maximum(target / divider, smin), pmin), pmax)
    return gx, gz, fin.reshape(len(gz), len(gx))


def fine_hover(sim, P, half_width, detail="all"):
    """How far one piece's samples P (x, y, z rows, in order along it) stand over the city's 4 m
    ground (fine_ground): at the centre line, and at the worse of its two kerbs (KERB of the
    half width out)."""
    T = np.gradient(P[:, [0, 2]], axis=0) if len(P) > 1 else np.zeros((len(P), 2))
    T /= np.maximum(np.hypot(T[:, 0], T[:, 1]), 1e-9)[:, None]
    off = KERB * half_width * np.stack([-T[:, 1], T[:, 0]], 1)
    pad = KERB * half_width + 2 * FINE
    gx, gz, F = fine_ground(sim, P[:, 0].min() - pad, P[:, 0].max() + pad, P[:, 2].min() - pad, P[:, 2].max() + pad,
                            detail)
    at = lambda x, z: map_coordinates(F, [(z - gz[0]) / FINE, (x - gx[0]) / FINE], order=1, mode="nearest")
    centre = P[:, 1] - at(P[:, 0], P[:, 2])
    kerb = np.maximum(P[:, 1] - at(P[:, 0] + off[:, 0], P[:, 2] + off[:, 1]),
                      P[:, 1] - at(P[:, 0] - off[:, 0], P[:, 2] - off[:, 1]))
    return centre, kerb


def places(rows):
    """Group (x, z, value, ...) rows, worst first, into places PLACE m apart."""
    out = []
    for r in sorted(rows, key=lambda r: -abs(r[2])):
        if all(math.hypot(r[0] - q[0], r[1] - q[1]) >= PLACE for q in out):
            out.append(r)
    return out


_REAL = {}


def real_at(x, z, y, within=20.0, the_map=None):
    """What the real road or railway is at a place, from "true scale/Wellington structure.json"
    (LiDAR, scripts/structure.py): its class (grade, cutting, embankment, bridge, tunnel) and how
    far the built height y is from its real surface. None where nothing real is near. On another
    map than true scale (the_map, a maps.Map) the structure is moved onto that map first."""
    the_map = the_map or maps.get(maps.TRUE)
    if the_map.name not in _REAL:
        R = _REAL[the_map.name] = {"tree": None}
        path = os.path.join(ROOT, "true scale", "Wellington structure.json")
        if not os.path.exists(path):
            return None
        from scipy.spatial import cKDTree
        import structure
        ways = structure.load_json(path, None if the_map.is_true_scale else the_map.frame(the_map.natural))
        xs = np.concatenate([w["x"] for w in ways])
        zs = np.concatenate([w["z"] for w in ways])
        R["surface"] = np.concatenate([w["surface"] for w in ways])
        R["cls"] = np.concatenate([w["cls"] for w in ways])
        R["tree"] = cKDTree(np.stack([xs, zs], 1))
    R = _REAL[the_map.name]
    if R["tree"] is None:
        return None
    d, k = R["tree"].query([x, z])
    if d > within or not np.isfinite(R["surface"][k]):
        return None
    return str(R["cls"][k]), round(float(y - R["surface"][k]), 1)


def cause_of(sim, sid, x, z):
    """What set the ground under a floating piece (sim["net"].segs[sid]) at x, z: the level at the
    lowest of the four grid points round it. 'land' where no piece levels that point."""
    net, fin = sim["net"], sim["final"]
    src, quad_src = sim["pmax_src"], sim["quads"][3]
    i, j = int(math.floor(x / 16 + 540)), int(math.floor(z / 16 + 540))
    cells = [(jj, ii) for jj in (j, j + 1) for ii in (i, i + 1) if 0 <= jj < ts.R and 0 <= ii < ts.R]
    jj, ii = min(cells, key=lambda c: fin[c])
    q = int(src[jj, ii])
    if q < 0:
        return "land"
    what, ref = quad_src[q]
    seg = net.segs[sid]
    if what == "seg":
        return "itself" if ref == sid else net.segs[ref]["prefab"]
    if ref in (seg["a"], seg["b"]):
        return f"its own {what} node"
    return f"{what} node of {net.nodes[ref]['prefab']}"


def measure(paths, heightmap, sim=None, detail=None, the_map=None):
    """The faults of one build: a dict of kind -> list of (x, z, metres, prefab, length), one per
    piece at its worst sample, worst first. the_map (a maps.Map, default true scale) is the map
    the build is on, for the real structure."""
    sim = sim or ts.simulate(paths, heightmap, {"detail": detail} if detail else None, with_risk=False)
    net, fin, raw = sim["net"], sim["final"], sim["raw"]
    ids, P, dend, t, lens = samples(net)
    road = P[:, 1]
    up = road - bilinear(fin, P[:, 0], P[:, 2])
    land = road - bilinear(raw, P[:, 0], P[:, 2])
    # what the land is under each piece's two ends, carried linearly between them: what is left
    # over is the land the piece passes over or through between its nodes
    first = np.r_[True, ids[1:] != ids[:-1]]
    last = np.r_[ids[1:] != ids[:-1], True]
    k0 = np.maximum.accumulate(np.where(first, np.arange(len(ids)), 0))
    k1 = np.minimum.accumulate(np.where(last, np.arange(len(ids)), len(ids))[::-1])[::-1]
    between = land - (land[k0] + (land[k1] - land[k0]) * t)
    inner = dend > SKIP
    cause = lambda sid, x, z: cause_of(sim, sid, x, z)
    res = {}
    for name, val, mask in (("floating", up, inner & (up > FLOAT)),
                            ("buried", -up, inner & (-up > FLOAT)),
                            ("off land", between, np.abs(between) > OFF_LAND)):
        rows = []
        for sid in np.unique(ids[mask]):
            k = np.nonzero((ids == sid) & mask)[0]
            k = k[np.argmax(np.abs(val[k]))]
            row = [float(P[k, 0]), float(P[k, 2]), round(float(val[k]), 2),
                   net.segs[sid]["prefab"], round(float(lens[k]), 1)]
            if name == "floating":
                row.append(cause(sid, P[k, 0], P[k, 2]))
            if name == "off land":
                row.append(real_at(P[k, 0], P[k, 2], road[k], the_map=the_map))
            rows.append(tuple(row))
        res[name] = sorted(rows, key=lambda r: -abs(r[2]))
    # elevated decks too close to the shown ground
    rows = []
    if any(s["info"].kind == "elevated" for s in net.segs):
        eids, EP, edend, _, elens = samples(net, "elevated")
        clear = EP[:, 1] - bilinear(fin, EP[:, 0], EP[:, 2])
        m = (edend > SKIP) & (clear < LOW_DECK)
        for sid in np.unique(eids[m]):
            k = np.nonzero((eids == sid) & m)[0]
            k = k[np.argmin(clear[k])]
            rows.append((float(EP[k, 0]), float(EP[k, 2]), round(float(clear[k]), 2),
                         net.segs[sid]["prefab"], round(float(elens[k]), 1)))
    res["low deck"] = sorted(rows, key=lambda r: r[2])
    res["_pieces"] = int(len(np.unique(ids)))
    return res


def summary(res, label, top=12):
    print(f"=== {label}: {res['_pieces']} ground pieces ===")
    for name, what in (("floating", f"over {FLOAT:g} m above the shown ground"),
                       ("buried", f"over {FLOAT:g} m under the shown ground"),
                       ("off land", f"over {OFF_LAND:g} m off the land between their nodes"),
                       ("low deck", f"elevated, under {LOW_DECK:g} m above the shown ground")):
        rows = res.get(name, [])
        pl = places([(r[0], r[1], LOW_DECK - r[2]) + tuple(r[3:]) for r in rows]) if name == "low deck" else places(rows)
        if name == "low deck":
            pl = [(r[0], r[1], LOW_DECK - r[2]) + tuple(r[3:]) for r in pl]
        worst = (min((r[2] for r in rows), default=0.0) if name == "low deck"
                 else max((abs(r[2]) for r in rows), default=0.0))
        print(f"  {name}: {len(rows)} pieces {what}, at {len(pl)} places, worst {worst:.1f} m")
        if name == "off land" and rows:
            real = sum(1 for r in rows if r[5] and abs(r[5][1]) <= OFF_LAND)
            print(f"    of which within {OFF_LAND:g} m of the real road's surface (a real cutting or bank): {real}")
        if name == "floating" and rows:
            from collections import Counter
            c = Counter(r[5] if r[5] in ("land", "itself") or "node" in r[5] else "a lower piece beside it"
                        for r in rows)
            print("    the ground there was set by: " + ", ".join(f"{k} {v}" for k, v in c.most_common()))
        for r in pl[:top]:
            x, z, v, prefab, L = r[:5]
            extra = ""
            if name == "floating":
                extra = f", ground set by {r[5]}"
            elif name == "off land":
                extra = (f", really {r[5][0]}, {r[5][1]:+.1f} m from the real surface" if r[5]
                         else ", nothing real near")
            print(f"    x {x:7.0f}, z {z:7.0f}  {v:+6.1f} m  {prefab} ({L:.0f} m){extra}")


def files_at(commit, tmp, the_map=None):
    """The map's built files and "with roads" heightmap as committed at commit, written into tmp."""
    the_map = the_map or maps.get(maps.TRUE)
    rel = the_map.rel
    out = []
    for f in [rel + " roads.xml", rel + " railways.xml", rel + " with roads.png"]:
        dst = os.path.join(tmp, os.path.basename(f))
        with open(dst, "wb") as fh:
            fh.write(subprocess.run(["git", "show", f"{commit}:{f}"], cwd=ROOT, capture_output=True,
                                    check=True).stdout)
        out.append(dst)
    return out[:-1], out[-1]


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xml", action="append", help="a Move It file (give both)")
    ap.add_argument("--heightmap", help="the ground (default: the map's own with roads.png)")
    maps.add_argument(ap)
    ap.add_argument("--base", help="a commit to compare with")
    ap.add_argument("--json", help="write the faults to this file")
    ap.add_argument("--detail", choices=("none", "centre", "all"),
                    help="which tiles have detail heights (default all, as in a city; none for the Map Editor)")
    ap.add_argument("--top", type=int, default=12, help="places to list for each kind")
    a = ap.parse_args(argv)
    the_map = maps.get(a.map)
    for p in a.xml or []:
        m = maps.for_path(p, default=None)
        if m and m.name != the_map.name:
            ap.error(f"{p} is a file of the {m.name} map; give --map {m.name}")
    paths = a.xml or the_map.files
    res = measure(paths, a.heightmap or the_map.land, detail=a.detail, the_map=the_map)
    summary(res, "this build", a.top)
    worse = False
    if a.base:
        with tempfile.TemporaryDirectory() as tmp:
            bp, bh = files_at(a.base, tmp, the_map)
            base = measure(bp, bh, detail=a.detail, the_map=the_map)
        summary(base, f"base {a.base}", a.top)
        print("=== against the base ===")
        for name in ("floating", "buried", "off land", "low deck"):
            n, nb = len(res[name]), len(base[name])
            bad = name != "off land" and n > nb * (1 + SLACK) + 1
            worse |= bad
            print(f"  {name}: {nb} -> {n} pieces, places {len(places(base[name]))} -> {len(places(res[name]))}"
                  f"{'  WORSE' if bad else ''}")
        print("  WORSE than the base" if worse else "  not worse than the base")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({k: v for k, v in res.items()}, fh, indent=1)
    return 1 if worse else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
