"""Compare the lane counts of the city's road pieces with OpenStreetMap's.

    python scripts/check_lanes.py --map 1.5x [--dump shots/dump_now.json]

Written on 13 December 2026, when the user asked to check lane counts. Each road piece in the dump
(not motorways, ramps, paths or rail) is matched to the OpenStreetMap way in cache/osm/roads.json
that runs alongside it: the nearest within MATCH metres of the piece's middle whose direction is
within 25 degrees. Its lanes in each direction are counted from the dump's car lanes (a lane runs
with the piece if its line runs from the piece's start node towards its end). OpenStreetMap's
lanes are lanes:forward and lanes:backward where given; otherwise all of lanes one way for a
one-way road, or half each way. Only ways with a lanes tag are compared. Writes
shots/lanes/lanes.json: every mismatch, with the street name, the OSM way, both counts and length,
and prints a summary by street.
"""
import argparse
import collections
import json
import math
import os
import sys

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import maps

ROOT = maps.ROOT

MATCH = 14.0
PAIR = 40.0           # metres to look for the other carriageway of an OSM dual carriageway
SKIP = ("Highway", "Ramp", "Pedestrian", "Path", "Train", "Track", "Pipe", "Power", "Line", "Metro", "Tram", "Ship",
        "Ferry", "Airplane", "Dock", "Connection", "Quay", "Harbor", "Bus Only", "Cable", "Monorail", "Fence")


def osm_dirs(t):
    """(lanes along the way's drawing order, lanes against it), or None without a lanes tag."""
    def num(v):
        try:
            return int(str(v).split(";")[0])
        except ValueError:
            return None
    n = num(t.get("lanes"))
    if n is None:
        return None
    ow = t.get("oneway")
    if ow in ("yes", "1", "true") or t.get("junction") == "roundabout":
        return (n, 0)
    if ow == "-1":
        return (0, n)
    f, b = num(t.get("lanes:forward")), num(t.get("lanes:backward"))
    if f is not None and b is not None:
        return (f, b)
    if f is not None:
        return (f, n - f)
    if b is not None:
        return (n - b, b)
    return (n - n // 2, n // 2)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    maps.add_argument(ap, "1.5x")
    ap.add_argument("--dump", default=os.path.join(ROOT, "shots", "dump_now.json"))
    ap.add_argument("--fix", action="store_true", help="swap the pieces with too few lanes for same-width ones that match")
    ap.add_argument("--dry", action="store_true", help="with --fix, list the swaps only")
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")
    m = maps.get(a.map)
    fr = m.frame()
    data = json.load(open(os.path.join(ROOT, "cache", "osm", "roads.json"), encoding="utf-8"))
    pts, ref = [], []          # sample points along OSM ways: (way index, unit direction)
    ways = []
    for e in data["elements"]:
        if e.get("type") != "way" or "geometry" not in e:
            continue
        t = e.get("tags", {})
        dirs = osm_dirs(t)
        hw = t.get("highway", "")
        if hw in ("motorway", "motorway_link", "trunk_link", "footway", "path", "cycleway", "steps", "service", "track"):
            continue
        xy = [fr.xz(g) for g in e["geometry"]]
        wi = len(ways)
        wl = sum(math.hypot(x1 - x0, z1 - z0) for (x0, z0), (x1, z1) in zip(xy, xy[1:]))
        ways.append({"id": e["id"], "name": t.get("name", ""), "highway": hw, "dirs": dirs, "tags": t, "length": wl})
        for (x0, z0), (x1, z1) in zip(xy, xy[1:]):
            L = math.hypot(x1 - x0, z1 - z0)
            if L < 0.5:
                continue
            u = ((x1 - x0) / L, (z1 - z0) / L)
            n = max(1, int(L // 6))
            for k in range(n + 1):
                pts.append((x0 + (x1 - x0) * k / n, z0 + (z1 - z0) * k / n))
                ref.append((wi, u))
    tree = cKDTree(np.array(pts))
    d = json.load(open(a.dump, encoding="utf-8"))
    N = {n["id"]: n for n in d["nodes"]}
    out, compared, unmatched, untagged = [], 0, 0, 0
    for s in d["segments"]:
        p = s["prefab"]
        if any(w in p for w in SKIP) or not s.get("lanes"):
            continue
        A, B = N[s["a"]]["pos"], N[s["b"]]["pos"]
        bz = s.get("bez")
        mid = bz[len(bz) // 2] if bz else [(A[i] + B[i]) / 2 for i in range(3)]
        dx, dz = B[0] - A[0], B[2] - A[2]
        L = math.hypot(dx, dz)
        if L < 4:
            continue
        u = (dx / L, dz / L)
        fwd = sum(1 for ln in s["lanes"] if (ln[2] - ln[0]) * u[0] + (ln[3] - ln[1]) * u[1] > 0)
        back = len(s["lanes"]) - fwd
        best = None
        cand = {}
        for j in tree.query_ball_point([mid[0], mid[2]], PAIR):
            wi, wu = ref[j]
            c = wu[0] * u[0] + wu[1] * u[1]
            if abs(c) < math.cos(math.radians(25)):
                continue
            dist = math.hypot(pts[j][0] - mid[0], pts[j][1] - mid[2])
            if wi not in cand or dist < cand[wi][0]:
                cand[wi] = (dist, c)
        near = sorted((v[0], wi, v[1]) for wi, v in cand.items())
        if not near or near[0][0] > MATCH:
            unmatched += 1
            continue
        best = near[0]
        w = ways[best[1]]
        if w["dirs"] is None:
            untagged += 1
            continue
        of, ob = w["dirs"] if best[2] > 0 else w["dirs"][::-1]
        pair = None
        if (of == 0 or ob == 0) and fwd and back:
            # a dual carriageway in OSM, one two-way piece in the game: add the other carriageway
            for dist, wi, c in near[1:]:
                o = ways[wi]
                if o["dirs"] is None:
                    continue
                f2, b2 = o["dirs"] if c > 0 else o["dirs"][::-1]
                if (f2 == 0) != (of == 0) and (f2 == 0 or b2 == 0):
                    pair = o
                    of, ob = of + f2, ob + b2
                    break
        compared += 1
        if (of, ob) != (fwd, back):
            out.append({"segment": s["id"], "prefab": p, "game": [fwd, back], "osm": [of, ob], "way": w["id"],
                        "pair": pair["id"] if pair else None, "wayLength": round(w["length"], 1), "a": s["a"], "b": s["b"],
                        "name": w["name"], "highway": w["highway"], "length": round(L, 1), "halfWidth": s.get("halfWidth"),
                        "x": round(mid[0], 1), "z": round(mid[2], 1), "lanesTag": w["tags"].get("lanes"),
                        "busway": any(k.startswith("lanes:bus") or k.startswith("busway") for k in w["tags"])})
    os.makedirs(os.path.join(ROOT, "shots", "lanes"), exist_ok=True)
    json.dump(out, open(os.path.join(ROOT, "shots", "lanes", "lanes.json"), "w"), indent=1)
    print(f"{compared} road pieces compared, {len(out)} differ; {untagged} matched a way with no lanes tag, "
          f"{unmatched} matched no way")
    fewer = [o for o in out if sum(o["game"]) < sum(o["osm"])]
    more = [o for o in out if sum(o["game"]) > sum(o["osm"])]
    split = [o for o in out if sum(o["game"]) == sum(o["osm"])]
    for label, grp in (("fewer lanes than OSM", fewer), ("more lanes than OSM", more), ("same total, split differently", split)):
        by = collections.defaultdict(lambda: [0, 0.0, collections.Counter()])
        for o in grp:
            k = o["name"] or f"({o['highway']})"
            by[k][0] += 1
            by[k][1] += o["length"]
            by[k][2][f"{o['prefab']} {o['game'][0]}+{o['game'][1]} vs OSM {o['osm'][0]}+{o['osm'][1]}"] += 1
        print(f"\n{label}: {len(grp)} pieces, {sum(o['length'] for o in grp) / 1000:.1f} km")
        for k, (n, Ltot, c) in sorted(by.items(), key=lambda kv: -kv[1][1])[:25]:
            print(f"  {k}: {n} pieces, {Ltot:.0f} m; " + "; ".join(f"{v} x {x}" for x, v in c.most_common(2)))
    if a.fix:
        fix(out, N, a.dry)


MIN_WAY = 150.0       # game metres: shorter OSM ways are mostly a junction's turning lanes


def target(o):
    """(prefab, flip) for a piece with too few lanes, or None. Only pieces 16 m wide, all swapped for
    pieces of the same width, so nothing beside the road is touched."""
    (gf, gb), (of, ob) = o["game"], o["osm"]
    p = o["prefab"]
    if o["wayLength"] < MIN_WAY or of + ob <= gf + gb:
        return None
    if p == "Basic Road" and of >= 1 and ob >= 1:
        if of + ob == 3:
            # the piece's wide side runs start to end. No three-lane piece has a bus lane, so a
            # road whose third lane is a bus lane gets a general one.
            return ("Asymmetrical Three Lane Road", of < ob)
        if o["busway"]:
            return None
        if of >= 2 and ob >= 2:
            return ("Small 4 Lane Road", False)
    if o["busway"]:
        return None
    if p in ("Oneway Road", "Small 3 Lane 1 Way Road") and gb == 0 and ob == 0 and of > gf:
        return ("Small 3 Lane 1 Way Road", False) if of == 3 else ("Small 4 Lane 1 Way Road", False)
    return None


def fix(out, N, dry):
    import game
    todo = [(o, target(o)) for o in out]
    todo = [(o, t) for o, t in todo if t]
    print(f"\n{len(todo)} pieces to swap, {sum(o['length'] for o, t in todo) / 1000:.1f} km"
          + "".join(f"\n  {k}: {v}" for k, v in collections.Counter(f"{o['prefab']} to {t[0]}" for o, t in todo).items()))
    if dry:
        return
    done, names = 0, []
    for o, (prefab, flip) in todo:
        r = game.send([f"netinfoset {o['segment']} {prefab}" + (" flip" if flip else "")])
        if not r.get("ok"):
            print(f"  {o['name']} piece {o['segment']}: {r.get('error')}", flush=True)
            continue
        done += 1
        if o["name"]:
            A, B = N[o["a"]]["pos"], N[o["b"]]["pos"]
            names.append(f"E {A[0]:.2f} {A[2]:.2f} {B[0]:.2f} {B[2]:.2f} {o['name']}")
    if names:
        game.send(["names"] + names, timeout=120)
    print(f"{done} swapped, {len(names)} names put back", flush=True)


if __name__ == "__main__":
    main()
