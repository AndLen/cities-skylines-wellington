"""Every tunnel in the built Move It files, how it sits in the ground, and where the real one is.

    python -I scripts/tunnels.py                 list every tunnel in the build
    python -I scripts/tunnels.py --base COMMIT   the same for the files committed at COMMIT
    python -I scripts/tunnels.py --plot          also draw a long section of each tunnel, with the
                                                 aerial photo of each portal, into shots/tunnels/
    python -I scripts/tunnels.py --plot --before COMMIT
                                                 the long sections also show the ground and the line
                                                 of the build at COMMIT

A tunnel here is a run of Tunnel and Slope pieces joined end to end. For each one it gives its
length, the ground over it, how deep each node is under the roads heightmap, whether each slope
runs the way the game expects (see below), and the real portals and approach cuttings from
"true scale/Wellington structure.json" (made by structure.py from LINZ's LiDAR).

What the game does to the ground, read from its code (Assembly-CSharp: NetSegment.TerrainUpdated,
RoadTunnelAI, TerrainModify) and measured in the game on 5 December 2026:

- A Tunnel piece asks for the ground over it to be at least its own height plus the tunnel's
  height (TerrainModify's "secondary minimum"); in the game that is about 7.5 m over the road.
  Where the ground is lower it is heaped up to that. The game's own road tool only uses the
  tunnel piece where both ends are more than 8 m under the ground.
- A Slope piece levels the ground over it (its "primary level", which both digs and fills) to
  the road's height plus an offset that runs from about 12.5 m at the segment's start node to
  0 at its end node, and hides the ground over the road so it shows as an open ramp between
  walls. So the start node must be the deep end, in the hill, and the end node the open end;
  the game's tool uses the slope where one end is more than 8 m under the ground. A slope laid
  the other way heaps a mound 12 m high at the open end and digs a trench along the rest.
  The segment's direction is only how it is stored: swapping its two nodes and flipping its
  Invert flag gives the same road with the same traffic.
"""
import argparse
import json
import math
import os
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import map_coordinates

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import check_net as cn  # noqa: E402

FILES = ["true scale/Wellington roads.xml", "true scale/Wellington railways.xml"]
HEIGHTMAP = os.path.join(ROOT, "true scale", "Wellington with roads.png")
NATURAL = os.path.join(ROOT, "true scale", "Wellington.png")
STRUCTURE = os.path.join(ROOT, "true scale", "Wellington structure.json")
OUTDIR = os.path.join(ROOT, "shots", "tunnels")
TUNNEL_TOP = 5.0      # the game keeps the ground at least this far over a tunnel piece (5 m measured in the game; 7.5 was wrong)
SLOPE_TOP = 12.5      # a slope levels the ground to this far over the road at its start node


def heights(path):
    """A heightmap as metres on the game's grid [j, i], south row first."""
    return (np.asarray(Image.open(path)).astype(float) / 64.0)[::-1]


def sample(G, x, z):
    return map_coordinates(G, [(np.atleast_1d(np.asarray(z, float)) + 8640) / 16,
                               (np.atleast_1d(np.asarray(x, float)) + 8640) / 16],
                           order=1, mode="nearest")


def bez(b, t):
    b = np.asarray(b)
    u = 1 - t
    return ((u ** 3)[:, None] * b[0] + (3 * u * u * t)[:, None] * b[1]
            + (3 * u * t * t)[:, None] * b[2] + (t ** 3)[:, None] * b[3])


def committed(commit, tmp):
    out = []
    for f in FILES:
        dst = os.path.join(tmp, os.path.basename(f))
        with open(dst, "wb") as fh:
            fh.write(subprocess.run(["git", "show", f"{commit}:{f}"], cwd=ROOT, check=True,
                                    capture_output=True).stdout)
        out.append(dst)
    return out


def tunnels(net):
    """Runs of Tunnel and Slope pieces joined end to end, each as an ordered list of segments
    from one open end to the other, with the run's nodes in order."""
    nodes = {n["id"]: n for n in net["nodes"]}
    segs = [s for s in net["segments"] if cn.kind_of(s["prefab"]) in ("tunnel", "slope")]
    at = {}
    for s in segs:
        at.setdefault(s["a"], []).append(s)
        at.setdefault(s["b"], []).append(s)
    seen, runs = set(), []
    for s0 in segs:
        if s0["id"] in seen:
            continue
        # the whole connected group, then walk it from an end
        group, todo = {}, [s0]
        while todo:
            s = todo.pop()
            if s["id"] in group:
                continue
            group[s["id"]] = s
            for e in ("a", "b"):
                todo += at[s[e]]
        seen |= set(group)
        deg = {}
        for s in group.values():
            for e in ("a", "b"):
                deg[s[e]] = deg.get(s[e], 0) + 1
        ends = [n for n, d in deg.items() if d == 1] or [s0["a"]]
        order, used, cur = [], set(), ends[0]
        while True:
            nxt = [s for s in at[cur] if s["id"] in group and s["id"] not in used]
            if not nxt:
                break
            s = nxt[0]
            used.add(s["id"])
            fwd = s["a"] == cur
            order.append((s, fwd))
            cur = s["b"] if fwd else s["a"]
        runs.append({"segs": order, "branches": len(group) - len(used), "nodes": nodes})
    return runs


def describe(run, G, ways):
    """Numbers for one tunnel: positions, lengths, depths, slopes the right way round or not."""
    nodes = run["nodes"]
    s_along, x, z, y, kind, depth_min = [], [], [], [], [], []
    S = 0.0
    slopes = []
    for s, fwd in run["segs"]:
        b = np.array(s["bez"])
        if not fwd:
            b = b[::-1]
        t = np.linspace(0, 1, 17)
        P = bez(b, t)
        L = float(np.sum(np.hypot(np.diff(P[:, 0]), np.diff(P[:, 2]))))
        # the least cover across the piece's width: ground either side as well as on the line
        d = np.diff(P[:, [0, 2]], axis=0)
        d = np.vstack([d, d[-1:]])
        nrm = np.stack([-d[:, 1], d[:, 0]], 1) / np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
        hw = s["halfWidth"]
        g = np.min([sample(G, P[:, 0] + k * hw * nrm[:, 0], P[:, 2] + k * hw * nrm[:, 1]) for k in (-1, 0, 1)], 0)
        s_along += list(S + t * L); x += list(P[:, 0]); z += list(P[:, 2]); y += list(P[:, 1])
        k = cn.kind_of(s["prefab"])
        kind += [k] * len(t); depth_min += list(g - P[:, 1])
        if k == "slope":
            a, bb = nodes[s["a"]]["pos"], nodes[s["b"]]["pos"]
            da = float(sample(G, a[0], a[2])[0] - a[1]); db = float(sample(G, bb[0], bb[2])[0] - bb[1])
            slopes.append({"x": round(a[0]), "z": round(a[2]), "len": round(L), "depth_start": round(da, 1),
                           "depth_end": round(db, 1), "right_way": da > db,
                           "grade": abs(a[1] - bb[1]) / max(L, 1e-6)})
        S += L
    r = {k: np.array(v) for k, v in (("s", s_along), ("x", x), ("z", z), ("y", y), ("cover", depth_min))}
    r["kind"] = np.array(kind)
    r["prefab"] = run["segs"][0][0]["prefab"].replace(" Slope", "").replace(" Tunnel", "")
    r["L"] = S
    r["slopes"] = slopes
    tun = r["kind"] == "tunnel"
    r["tunnel_len"] = float(np.sum(np.diff(r["s"])[tun[:-1] & tun[1:]])) if tun.any() else 0.0
    r["least_cover"] = float(r["cover"][tun].min()) if tun.any() else float("nan")
    r["ground_over"] = (float((r["y"] + r["cover"])[tun].min()), float((r["y"] + r["cover"])[tun].max())) if tun.any() else None
    r["name"], r["real"] = real_tunnel(r, ways)
    return r


def load_structure():
    if not os.path.exists(STRUCTURE):
        return []
    ways = json.load(open(STRUCTURE))["ways"]
    for w in ways:
        for k in ("x", "z", "ground", "surface", "dsm"):
            w[k] = np.array(w[k], float)
    return ways


def class_runs(w):
    """(class, first sample, last sample) for each stretch of a structure way."""
    out = []
    c = w["classes"]
    for k, (i0, cls) in enumerate(c):
        i1 = (c[k + 1][0] - 1) if k + 1 < len(c) else w["n"] - 1
        out.append((cls, i0, i1))
    return out


def real_tunnel(r, ways):
    """The real tunnel the built one follows, from structure.json: its name and, for each real
    portal, its position, the real road height there, and the approach cutting next to it."""
    if not ways:
        return "?", []
    mid = len(r["x"]) // 2
    best = None
    for w in ways:
        for cls, i0, i1 in class_runs(w):
            if cls != "tunnel":
                continue
            d = np.hypot(w["x"][i0:i1 + 1, None] - r["x"][None, ::4], w["z"][i0:i1 + 1, None] - r["z"][None, ::4]).min()
            if best is None or d < best[0]:
                best = (d, w, i0, i1)
    if best is None or best[0] > 40:
        return "?", []
    d, w, i0, i1 = best
    portals = []
    for i in (i0, i1):
        portals.append({"x": float(w["x"][i]), "z": float(w["z"][i]), "surface": float(w["surface"][i]),
                        "ground_above": float(np.nanmax(w["ground"][max(i0, i - 15):min(i1, i + 15) + 1])),
                        "cutting": approach_cutting(ways, w, i)})
    return f'{w["name"] or w["kind"]} (osm {w["id"]})', portals


def approach_cutting(ways, w, i):
    """How far the real road or railway runs in a cutting from the portal at sample i of way w
    outward: on the same way beyond the portal, or on the way that carries on from it."""
    x, z = w["x"][i], w["z"][i]
    best = 0.0
    for v in ways:
        if v["mode"] != w["mode"]:
            continue
        # samples of v within 3 m of the portal that are not in a tunnel, and the run they start
        d = np.hypot(v["x"] - x, v["z"] - z)
        for k in np.nonzero(d < 3.0)[0]:
            for cls, j0, j1 in class_runs(v):
                if cls == "cutting" and (abs(j0 - k) <= 2 or abs(j1 - k) <= 2):
                    best = max(best, (j1 - j0 + 1) * v["step"])
    return best


def report(runs, G, ways, title):
    print(f"=== {title}: {len(runs)} tunnels ===")
    rows = []
    for run in runs:
        r = describe(run, G, ways)
        rows.append(r)
        wrong = sum(not s["right_way"] for s in r["slopes"])
        print(f"{r['name'][:60]:60s} {r['prefab']}")
        print(f"   from ({r['x'][0]:.0f}, {r['z'][0]:.0f}) to ({r['x'][-1]:.0f}, {r['z'][-1]:.0f}), {r['L']:.0f} m:"
              f" {r['tunnel_len']:.0f} m of tunnel pieces, {len(r['slopes'])} slopes ({wrong} the wrong way round)")
        if r["ground_over"]:
            print(f"   ground over the tunnel pieces {r['ground_over'][0]:.0f} to {r['ground_over'][1]:.0f} m;"
                  f" least cover over a tunnel piece {r['least_cover']:.1f} m (game keeps {TUNNEL_TOP} m)")
        for s in r["slopes"]:
            print(f"   slope at ({s['x']}, {s['z']}) {s['len']} m, {100 * s['grade']:.1f}%: start node {s['depth_start']} m under"
                  f" the ground, end node {s['depth_end']} m{'' if s['right_way'] else '  <- deep end is the END node'}")
        for p in r["real"]:
            print(f"   real portal ({p['x']:.0f}, {p['z']:.0f}): road {p['surface']:.1f} m, hill over it up to"
                  f" {p['ground_above']:.1f} m, approach cutting {p['cutting']:.0f} m")
    return rows


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", help="list the files committed at this commit instead")
    ap.add_argument("--plot", action="store_true")
    ap.add_argument("--before", help="commit to show in the long sections for comparison")
    ap.add_argument("--game-ground", help="an .npz of the land the game showed with the --before build "
                                          "(compare_builds.py --terrain saves one), to draw too")
    ap.add_argument("--only", help="plot only tunnels whose name contains this")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    G = heights(HEIGHTMAP)
    ways = load_structure()
    with tempfile.TemporaryDirectory() as tmp:
        paths = committed(a.base, tmp) if a.base else [os.path.join(ROOT, f) for f in FILES]
        net = cn.load_xml(paths)
        runs = tunnels(net)
        rows = report(runs, G, ways, a.base or "this build")
        before = None
        if a.before:
            bnet = cn.load_xml(committed(a.before, tmp))
            before = (bnet, a.before)
    if a.plot:
        import tunnel_plots
        game = np.load(a.game_ground)["final"] if a.game_ground else None
        pick = [k for k, r in enumerate(rows) if not a.only or a.only in r["name"]]
        tunnel_plots.plot_all([rows[k] for k in pick], G, heights(NATURAL), ways, before, game,
                              net=net, runs=[runs[k] for k in pick])


if __name__ == "__main__":
    main(sys.argv[1:])
