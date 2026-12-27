"""Give the roads and railways in the running game their real names from OpenStreetMap.

    python scripts/names.py            name what is in the game now, from a fresh dump
    python scripts/names.py --files    name what the Move It files in "true scale" would build
    python scripts/names.py --dry      work the names out and write shots/names.txt, but
                                       send nothing to the game
    python scripts/names.py --clear    take every custom name off again
    python scripts/names.py --map 1.5x the same on the 1.5x (or 1.75x) map: its files, and the ways
                                       set out in its frame. It stops unless the game holds that
                                       map (shots/other_map.json, other_map.py); names.txt goes to
                                       shots/1.5x/

Run it after each rebuild of the network, since names go with the old segments when they are
removed. Taking the segments from the game names exactly what is there, even when the files
have been rebuilt since. Segment ids change with every build, so each name goes to the segment between the
nodes at that segment's two ends (the mod's "names" command), since node positions come
through a build exactly.

How a segment finds its OpenStreetMap way: the build moves lines up to about 25 m sideways to
make room for the game's pieces, so the nearest way is not always the right one, especially at
junctions. Each segment is sampled at five points, and each way nearby is scored by how far
those points are from it, how well its direction lines up with the segment's, and whether its
road class suits the game piece (a motorway piece should come from a motorway or trunk road, a
ramp from a link road). The lowest score wins, if its points are close enough.

Names follow these rules:
- Motorway and highway-ramp pieces built from a motorway or trunk road: the state highway
  number and the name, such as "SH1 Wellington Urban Motorway". City pieces built from a
  state highway, such as Vivian Street, keep just the street name.
- Ramps: their own name if they have one, such as "Hutt Road", or else "SH1 off-ramp",
  "SH1 on-ramp" or "SH2 to SH1", from the motorways they leave and join.
- Tunnel pieces: matched to a tunnel way where there is one, rather than a street on the hill
  above. A road tunnel takes the tunnel's own name (tunnel:name) when it has one, such as
  "Hataitai Tunnel" for the bus tunnel under Mount Victoria.
- City roads: the street name, or the highway number if the way has no name. An unnamed
  roundabout takes the name of the most important named road that meets it. Other unnamed
  ways, mostly short slip lanes, stay unnamed and keep the game's own name.
- Railways: the commuter line's name. OpenStreetMap names the tracks after the railway lines
  (North Island Main Trunk, Wairarapa Line), which here carry the Kapiti and Hutt Valley Lines.
  Unnamed bits of track, such as station throats, take the name of the nearest named track.
"""
import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict, deque

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game
import maps
import netbuild as nb

ROOT = game.ROOT
FILES = [os.path.join("true scale", "Wellington roads.xml"), os.path.join("true scale", "Wellington railways.xml")]
LAT, LON, SCALE = -41.27, 174.82, 1.0      # the true-scale map; --map picks another (maps.py)
BATCH = 3000
SAMPLES = np.array([0.1, 0.3, 0.5, 0.7, 0.9])
STEP = 3.0          # spacing of the points along each OpenStreetMap way
LOOK = 45.0         # ways with a point this close to a segment's midpoint are candidates
MAX_OFF = 35.0      # a way whose points average further than this from the segment is no match
TURN_COST = 30.0    # metres added to the score for a way at right angles to the segment
CLASS_COST = 20.0   # metres added for a way whose class doesn't suit the game piece
TUNNEL_COST = 20.0  # metres added when one of the segment and the way is a tunnel and the other isn't

# game piece families and the OpenStreetMap classes that suit them
MOTORWAY = {"Highway", "Two Lane Highway", "Four Lane Highway", "Asymmetric Highway"}
RAMP = {"HighwayRamp"}
RAIL = {"Train Track"}
SUITS = {
    "motorway": {"motorway", "trunk"},
    "ramp": {"motorway_link", "trunk_link", "primary_link", "secondary_link"},
    "city": {"trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street",
             "trunk_link", "primary_link", "secondary_link", "tertiary_link"},
}
ROADS = set().union(*SUITS.values()) | {"motorway", "motorway_link"}
# what Wellingtonians call the commuter lines that run on each railway line in the map
RAIL_NAMES = {"North Island Main Trunk": "Kapiti Line", "Wairarapa Line": "Hutt Valley Line"}


def family(prefab):
    base = prefab
    for tail in (" Elevated", " Bridge", " Slope", " Tunnel", " Road Tunnel", " Road Slope", "Elevated"):
        if base.endswith(tail):
            base = base[: -len(tail)]
            break
    if base in MOTORWAY:
        return "motorway"
    if base in RAMP:
        return "ramp"
    if base in RAIL:
        return "rail"
    return "city"


def ref_text(ref):
    """"SH 1" -> "SH1", "SH 1;SH 2" -> "SH1/SH2"."""
    return "/".join(r.strip().replace(" ", "") for r in ref.split(";") if r.strip()) if ref else ""


# ---------------------------------------------------------------- segments as built

def cubic(a, b, c, d, t):
    t = t[:, None]
    pts = (1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t ** 2 * c + t ** 3 * d
    tan = 3 * (1 - t) ** 2 * (b - a) + 6 * (1 - t) * t * (c - b) + 3 * t ** 2 * (d - c)
    return pts, tan


def segments_from_files(paths):
    """Each segment of the Move It files: prefab, end nodes, midpoint, sample points and
    directions, all in (x, z). The game draws its own curve from the end points and the
    directions there, so follow that rather than the control point in the file: a cubic with
    its inner points a third of the way along each end's direction."""
    xsi = "{http://www.w3.org/2001/XMLSchema-instance}type"
    xz = lambda e: np.array([float(e.find("x").text), float(e.find("z").text)])
    out = []
    for fi, path in enumerate(paths):
        for s in ET.parse(path).getroot().findall("state"):
            if s.get(xsi) != "SegmentState":
                continue
            A, B = xz(s.find("startPosition")), xz(s.find("endPosition"))
            sd, ed = xz(s.find("startDirection")), xz(s.find("endDirection"))
            L = np.hypot(*(B - A)) / 3
            bez = (A, A + sd * L, B + ed * L, B)
            pts, tan = cubic(*bez, SAMPLES)
            out.append({"prefab": s.find("prefabName").text, "a": (fi, int(s.find("startNodeId").text)),
                        "b": (fi, int(s.find("endNodeId").text)), "ends": (A, B),
                        "mid": cubic(*bez, np.array([0.5]))[0][0], "pts": pts, "tan": tan})
    return out


def segments_from_game():
    ans = game.ok(game.send(["dump"], timeout=180))
    out = []
    for s in ans["segments"]:
        bez = [np.array([p[0], p[2]]) for p in s["bez"]]
        pts, tan = cubic(*bez, SAMPLES)
        mid = cubic(*bez, np.array([0.5]))[0][0]
        out.append({"prefab": s["prefab"] or "", "a": s["a"], "b": s["b"], "ends": (bez[0], bez[3]),
                    "mid": mid, "pts": pts, "tan": tan})
    return out


# ---------------------------------------------------------------- OpenStreetMap ways

def load_ways(frame):
    data = json.load(open(os.path.join(ROOT, "cache", "osm", "roads.json"), encoding="utf-8"))
    ways = []
    for w in data["elements"]:
        t = w.get("tags", {})
        if "geometry" not in w:
            continue
        if t.get("highway") in ROADS:
            cls = t["highway"]
        elif t.get("railway") == "rail":
            cls = "rail"
        else:
            continue
        P = np.array([frame.xz(g) for g in w["geometry"]])
        s = nb.polyline_len(P)
        if s[-1] <= 0:
            continue
        ss = np.append(np.arange(0, s[-1], STEP), s[-1])
        pts = np.stack([np.interp(ss, s, P[:, 0]), np.interp(ss, s, P[:, 1])], 1)
        edge = np.clip(np.searchsorted(s, ss, side="right") - 1, 0, len(P) - 2)
        d = P[edge + 1] - P[edge]
        tan = d / np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
        ways.append({"id": w["id"], "cls": cls, "tags": t, "pts": pts, "tan": tan,
                     "geo": [(round(g["lat"], 7), round(g["lon"], 7)) for g in w["geometry"]]})
    # some motorway and trunk ways lack the ref their neighbours of the same name have, so
    # give them the ref most of those neighbours carry
    refs = defaultdict(lambda: defaultdict(int))
    for w in ways:
        t = w["tags"]
        if w["cls"] in ("motorway", "trunk") and t.get("name") and t.get("ref"):
            refs[t["name"]][t["ref"]] += 1
    for w in ways:
        t = w["tags"]
        if w["cls"] in ("motorway", "trunk") and t.get("name") in refs and not t.get("ref"):
            c = refs[t["name"]]
            w["tags"] = dict(t, ref=max(c, key=c.get))
    return ways


def ramp_names(ways):
    """Names for unnamed ramps, from the motorways they leave and join. Ramps are one-way and
    drawn in the direction of traffic, so a ramp whose first point is on a motorway leaves it."""
    main = {}
    for w in ways:
        t = w["tags"]
        if w["cls"] in ("motorway", "trunk") and (t.get("ref") or t.get("name")):
            for g in w["geo"]:
                main.setdefault(g, ref_text(t.get("ref")) or t["name"])
    # a named link is a road in its own right, such as Hutt Road, so a ramp chain stops there
    links = [w for w in ways if w["cls"] in ("motorway_link", "trunk_link") and not w["tags"].get("name")]
    # ramps split and merge part way along each other, so index every point of each link:
    # traffic can arrive at a point from any link that has it after its first point, and leave
    # along any link that has it before its last
    arrive, leave = defaultdict(list), defaultdict(list)
    for w in links:
        for g in w["geo"][1:]:
            arrive[g].append(w)
        for g in w["geo"][:-1]:
            leave[g].append(w)

    def reach(w, back):
        """The motorway this ramp chain comes from (back) or goes to, through up to ten links."""
        seen, todo = {w["id"]}, deque([(w, 0)])
        while todo:
            v, n = todo.popleft()
            g = v["geo"][0] if back else v["geo"][-1]
            if g in main:
                return main[g]
            if n < 10:
                for u in (arrive if back else leave)[g]:
                    if u["id"] not in seen:
                        seen.add(u["id"]); todo.append((u, n + 1))
        return None

    out = {}
    for w in links:
        if w["tags"].get("name"):
            continue
        frm, to = reach(w, True), reach(w, False)
        if frm and to:
            # a link between two motorways, or between the carriageways of one
            out[w["id"]] = f"{frm} to {to}" if frm != to else frm
        elif frm and not to:
            out[w["id"]] = f"{frm} off-ramp"
        elif to and not frm:
            out[w["id"]] = f"{to} on-ramp"
    return out


RANK = ["motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street"]


def roundabout_names(ways):
    """Unnamed roundabouts take the name of the most important named road that meets them."""
    at = defaultdict(list)
    for w in ways:
        if w["cls"] != "rail":
            for g in w["geo"]:
                at[g].append(w)
    out = {}
    for w in ways:
        t = w["tags"]
        if t.get("junction") not in ("roundabout", "circular") or t.get("name"):
            continue
        meet = {v["id"]: v for g in w["geo"] for v in at[g] if v["tags"].get("name") and v["id"] != w["id"]}
        if meet:
            v = min(meet.values(), key=lambda v: (RANK.index(v["cls"]) if v["cls"] in RANK else 99, v["id"]))
            out[w["id"]] = v["tags"]["name"]
    return out


def is_tunnel(prefab):
    return prefab.endswith(" Tunnel")


def way_name(w, fam, given, tunnel=False):
    """given: names worked out for unnamed ramps and roundabouts, by way id. A road tunnel
    piece built from a tunnel takes the tunnel's own name, such as "Hataitai Tunnel", when the
    way has one; railway tunnels keep the line's name."""
    t = w["tags"]
    name, ref = t.get("name", "").strip(), ref_text(t.get("ref"))
    if tunnel and fam != "rail" and t.get("tunnel") not in (None, "no") and t.get("tunnel:name", "").strip():
        return t["tunnel:name"].strip()
    if fam == "rail":
        return RAIL_NAMES.get(name, name) if name.endswith(("Line", "Trunk", "Branch")) else ""
    # one-lane stretches of motorway are built with the ramp piece, so go by the way's class
    if fam in ("motorway", "ramp") and w["cls"] in ("motorway", "trunk") and ref and name:
        return f"{ref} {name}"
    return name or given.get(w["id"]) or ref


# ---------------------------------------------------------------- matching

def match(segs, ways):
    pts = np.concatenate([w["pts"] for w in ways])
    owner = np.concatenate([np.full(len(w["pts"]), i) for i, w in enumerate(ways)])
    tree = cKDTree(pts)
    near = tree.query_ball_point(np.array([s["mid"] for s in segs]), LOOK)
    found = []
    for s, idx in zip(segs, near):
        fam = family(s["prefab"])
        cand = set(owner[idx].tolist())
        tan = s["tan"] / np.maximum(np.hypot(s["tan"][:, 0], s["tan"][:, 1]), 1e-9)[:, None]
        best = (np.inf, None, None)
        for wi in cand:
            w = ways[wi]
            if (fam == "rail") != (w["cls"] == "rail"):
                continue
            d = np.hypot(s["pts"][:, None, 0] - w["pts"][None, :, 0], s["pts"][:, None, 1] - w["pts"][None, :, 1])
            j = np.argmin(d, axis=1)
            dist = d[np.arange(len(j)), j]
            cos = np.abs(np.sum(tan * w["tan"][j], axis=1))
            score = dist.mean() + TURN_COST * (1 - cos).mean()
            if fam != "rail" and w["cls"] not in SUITS[fam]:
                score += CLASS_COST
            # a tunnel piece should come from the tunnel, not from a street on the hill above
            if is_tunnel(s["prefab"]) != (w["tags"].get("tunnel") not in (None, "no", "building_passage")):
                score += TUNNEL_COST
            if score < best[0] and dist.mean() <= MAX_OFF:
                best = (score, wi, dist.mean())
        found.append(best)
    return found


def spread_rail_names(segs, names):
    """Unnamed track takes the name of the nearest named track, counting segments."""
    by_node = defaultdict(list)
    for i, s in enumerate(segs):
        if family(s["prefab"]) == "rail":
            by_node[s["a"]].append(i); by_node[s["b"]].append(i)
    todo = deque(i for i, s in enumerate(segs) if family(s["prefab"]) == "rail" and names[i])
    n = 0
    while todo:
        i = todo.popleft()
        for k in (segs[i]["a"], segs[i]["b"]):
            for j in by_node[k]:
                if not names[j]:
                    names[j] = names[i]; todo.append(j); n += 1
    return n


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", action="store_true", help="take the segments from the Move It files")
    ap.add_argument("--dry", action="store_true", help="send nothing to the game")
    ap.add_argument("--clear", action="store_true", help="take every custom name off")
    maps.add_argument(ap)
    a = ap.parse_args(argv)
    the_map = maps.get(a.map)
    # the ways are set out in the chosen map's frame, so the game must hold that map (the
    # 1.5x and 1.75x maps are put in by other_map.py)
    if not (a.files and a.dry):
        game.require_map(the_map.name)
    if a.clear:
        print(f"Took the names off {game.ok(game.send(['clearnames'], timeout=120))['cleared']} segments")
        return
    print("Reading the segments" + (" from the Move It files" if a.files else " from the game"), flush=True)
    segs = segments_from_files(the_map.files) if a.files else segments_from_game()
    print(f"  {len(segs)} segments")
    print("Reading the OpenStreetMap ways", flush=True)
    frame = the_map.frame()
    ways = load_ways(frame)
    ramps, rounds = ramp_names(ways), roundabout_names(ways)
    print(f"  {len(ways)} ways; {len(ramps)} unnamed ramps named from their motorways and "
          f"{len(rounds)} unnamed roundabouts from a road that meets them")
    given = {**ramps, **rounds}
    print("Matching segments to ways", flush=True)
    found = match(segs, ways)
    names, why = [], defaultdict(int)
    for s, (score, wi, off) in zip(segs, found):
        if wi is None:
            names.append(""); why["no way close enough"] += 1
            continue
        nm = way_name(ways[wi], family(s["prefab"]), given, is_tunnel(s["prefab"]))
        names.append(nm)
        if not nm:
            why["way has no name"] += 1
    spread = spread_rail_names(segs, names)
    print(f"  {sum(1 for n in names if n)} of {len(segs)} segments have a name, {spread} of them track "
          "named from the track next to it")
    for k, v in why.items():
        print(f"  {v} without: {k}")
    out = os.path.join(game.SHOTS, *([] if the_map.is_true_scale else [the_map.name]), "names.txt")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        for s, n, (score, wi, off) in zip(segs, names, found):
            src = f"way {ways[wi]['id']} {ways[wi]['cls']} {off:.1f} m off" if wi is not None else "no way"
            fh.write(f"{s['mid'][0]:.1f} {s['mid'][1]:.1f}\t{s['prefab']}\t{n or '-'}\t{src}\n")
    if a.dry:
        print(f"Wrote {out}; sent nothing")
        return
    # each segment by its two ends, which come through a build exactly
    lines = [f"E {s['ends'][0][0]:.2f} {s['ends'][0][1]:.2f} {s['ends'][1][0]:.2f} {s['ends'][1][1]:.2f} {n}"
             for s, n in zip(segs, names) if n]
    named = missing = failed = 0
    batches = range(0, len(lines), BATCH)
    for k, i in enumerate(batches, 1):
        print(f"Sending names, batch {k} of {len(batches)}", flush=True)
        ans = game.ok(game.send(["names"] + lines[i:i + BATCH], timeout=180))
        named += ans["named"]; missing += ans["notFound"]; failed += ans["failed"]
    print(f"Named {named} segments in the game; {missing} names found no segment there, {failed} failed")


if __name__ == "__main__":
    main(sys.argv[1:])
