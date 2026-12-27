"""Check that traffic can actually get around the road network, from a dump of the running game.

    python scripts/check_routes.py [dump.json] [--lanes lanes.json] [--no-names]
    python scripts/check_routes.py --xml FILE [--xml FILE]   the Move It files, before a build

Without a dump it asks the game for a fresh one. With --lanes it reads the lane links the
game's path finder would use (written by `game.py lanes`, from the mod's lanes command); without
it, it works the links out from the dump by the same rules, which is nearly as good (see below).
It reports, in the same numbered format as check_net.py:
  stacked   pieces built more than once in the same place, each copy with its own nodes (a
            clear that missed a kind of piece leaves the old copy under the new one)
  wrongway  a one-way piece whose traffic runs against the OpenStreetMap way it was built from
            (the map drives on the left, and a one-way piece runs from its start node to its
            end node only when it has the Invert flag). The ways are laid out on the map the
            network is on (--map, or the --xml files' folder, or the map the game holds)
  reversal  a one-way carriageway that turns round: two one-way pieces meet at a plain
            joint with both pointing into it, or both pointing out of it, so the road
            runs one way and then the other
  ramp      a ramp (HighwayRamp piece or chain of them) with no way in from the rest of
            the road network, or no way out of it
  pocket    a group of road that can be left but not entered, entered but not left, or
            neither (an island); counted in pieces, with the places it meets the rest
  oneside   the same for one direction of a two-way street, whose other direction is fine:
            usually a two-way street that meets a one-way one end on, so traffic can drive
            out along it but nothing can drive in (or the reverse)
  ring      (lanes file only) a node whose ring of neighbouring segments is broken, so the
            path finder skips some turns there
Each finding names the streets it is on, from OpenStreetMap, the way names.py does.

How the search works. It copies the game's path finder (PathFind.ProcessItemMain and
ProcessItemCosts, see review/game_rules/opp_lanes.md). A vehicle's state is the segment it is
on and the node it is driving towards. At a node it may go on to any other segment with a car
lane leaving the node. It may turn back onto the same segment only at a dead end (End) or a
OneWayOut node, and only if that segment has lanes both ways. Lane arrows only add cost, so they
are ignored. The lanes file gives exactly the links the game would use, including the ring
order and the rule about kinds of traffic; without it the links are made from the dump with the
rules above, and lane directions come from the Invert flag (one-way pieces) or the lanes'
geometry (two-way pieces).

Railways and bus-only roads are ignored, and so is anything joined to the map edge: a
junction within 150 m of the edge, or an Outside node, counts as joined to the outside world,
so it is both a place traffic can come from and a place it can go to. The main network is the
largest group of states that can all reach each other, with the map edge joined in; a ramp or
pocket is judged against that.

Without the lanes file, one-way pieces (by their name) take their direction from the Invert
flag, and every other road piece is taken as running both ways. Their lanes' geometry is only
read to count the pieces whose lanes are too short to show both directions (lanes shorter
than the junction they sit in can start or end well short of its centre); reading direction
from it made short two-way pieces look one-way and gave false pockets.

With --xml it reads the Move It files instead of the game, so a build can be checked before
it goes into the game. The game works out a node's End and OneWayOut flags itself; here a node
with one piece is End, and one where exactly one piece has lanes leaving is OneWayOut, as
RoadBaseAI.UpdateNode does.

Results are also written to shots/check_routes.json (shots/check_routes_offline.json with
--xml, so an offline run doesn't overwrite the game's own check). --self-test runs a small made-up
network through the checks (no game needed).
"""
import json
import math
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

EDGE = 8640.0
EDGE_BAND = 150.0
AMBIGUOUS = 1.0      # metres of difference below which a lane's direction is not trusted
VIRT = ("edge", 0)   # the outside world, as a state


def is_rail(prefab):
    p = prefab or ""
    return "Train" in p or "Rail" in p


def is_bus_only(prefab):
    return "Bus Only" in (prefab or "")


def is_oneway_piece(prefab):
    """Pieces whose lanes should all run the same way. The asymmetric highway is two lanes
    one way and one the other, so it is not one of them."""
    p = prefab or ""
    if "Asymmetric" in p or "Twoway" in p:
        return False
    return ("Oneway" in p or "1 Way" in p or "Ramp" in p
            or p.startswith("Highway") or "Two Lane Highway" in p or "Four Lane Highway" in p)


def lane_dirs(seg, pa, pb):
    """For each lane, +1 if it runs from node a to node b, -1 if b to a, 0 if unclear."""
    out = []
    for l in seg.get("lanes") or []:
        d = (math.dist((l[0], l[1]), (pb[0], pb[2])) - math.dist((l[0], l[1]), (pa[0], pa[2]))
             + math.dist((l[2], l[3]), (pa[0], pa[2])) - math.dist((l[2], l[3]), (pb[0], pb[2])))
        out.append(0 if abs(d) < AMBIGUOUS else (1 if d > 0 else -1))
    return out


def directions_from_dump(dump):
    """For each road segment: whether traffic runs a to b (fwd) and b to a (back). Returns
    (nodes by id, {seg id: info}, count of pieces whose lanes could not be read)."""
    nodes = {n["id"]: n for n in dump["nodes"]}
    info, unclear = {}, 0
    for s in dump["segments"]:
        if is_rail(s["prefab"]) or is_bus_only(s["prefab"]) or s["a"] not in nodes or s["b"] not in nodes:
            continue
        if s.get("lanes") == []:
            continue           # no vehicle lanes: a path or a pipe
        if is_oneway_piece(s["prefab"]):
            # The map drives on the left, and a one-way piece then runs from a to b when it has
            # the Invert flag and from b to a without it (found in the game, 5 December 2026).
            # The flag is more trustworthy than the lanes: where a junction swallows most of a
            # piece its lanes are a few metres long and their direction can't be read.
            inv = "Invert" in (s.get("flags") or "")
            info[s["id"]] = {"seg": s, "fwd": int(inv), "back": int(not inv), "unclear": False}
            continue
        # Every other road piece has lanes both ways. Reading their direction from the lanes'
        # geometry went wrong on short pieces inside junctions, where one lane is too short to
        # read and the piece looked one-way. The lanes are still read, to count those pieces.
        dirs = [d for d in lane_dirs(s, nodes[s["a"]]["pos"], nodes[s["b"]]["pos"]) if d]
        if s.get("lanes") is not None and not (1 in dirs and -1 in dirs):
            unclear += 1
        info[s["id"]] = {"seg": s, "fwd": 1, "back": 1, "unclear": False}
    return nodes, info, unclear


def directions_from_lanes(dump, lanes):
    """The same from the lanes file, which has each car lane's real direction. Segments the
    lanes file leaves out have no car lanes (rail, bus-only roads)."""
    nodes = {n["id"]: n for n in dump["nodes"]}
    dseg = {s["id"]: s for s in dump["segments"]}
    info = {}
    for ls in lanes["segments"]:
        s = dict(dseg.get(ls["id"]) or {"id": ls["id"], "lanes": []})
        s.update(prefab=ls["prefab"], a=ls["a"], b=ls["b"], flags=ls.get("flagNames", s.get("flags", "")))
        fwd = sum(1 for l in ls["lanes"] if "f" in l["dir"])
        back = sum(1 for l in ls["lanes"] if "b" in l["dir"])
        info[ls["id"]] = {"seg": s, "fwd": fwd, "back": back, "unclear": False, "dead": ls.get("dead", 0)}
    for n in lanes["nodes"]:
        if n["id"] not in nodes:
            nodes[n["id"]] = {"id": n["id"], "pos": n["pos"], "flags": n.get("flagNames", "")}
    return nodes, info


def dump_from_xml(paths):
    """A dump-like record of the Move It files: nodes with positions, segments with ends,
    prefab, Invert and the curve the game would draw. Lanes are not known (None)."""
    import xml.etree.ElementTree as ET
    xsi = "{http://www.w3.org/2001/XMLSchema-instance}type"
    vec = lambda e: [float(e.find(k).text) for k in ("x", "y", "z")]
    nodes, segs = [], []
    for fi, path in enumerate(paths):
        base = (fi + 1) * 10_000_000
        for st in ET.parse(path).getroot().findall("state"):
            kind = st.get(xsi)
            if kind == "NodeState":
                nodes.append({"id": base + (int(st.find("id").text) & 0xFFFFFF), "pos": vec(st.find("position")),
                              "prefab": st.find("prefabName").text, "flags": ""})
            elif kind == "SegmentState":
                A, B = vec(st.find("startPosition")), vec(st.find("endPosition"))
                sd, ed = vec(st.find("startDirection")), vec(st.find("endDirection"))
                L = math.dist((A[0], A[2]), (B[0], B[2])) / 3
                bez = [A, [A[0] + sd[0] * L, A[1], A[2] + sd[2] * L], [B[0] + ed[0] * L, B[1], B[2] + ed[2] * L], B]
                inv = (st.find("invert").text or "").strip().lower() == "true"
                segs.append({"id": base + (int(st.find("id").text) & 0xFFFFFF), "prefab": st.find("prefabName").text,
                             "a": base + (int(st.find("startNodeId").text) & 0xFFFFFF),
                             "b": base + (int(st.find("endNodeId").text) & 0xFFFFFF),
                             "flags": "Invert" if inv else "", "bez": bez, "lanes": None})
    return {"nodes": nodes, "segments": segs, "source": "Move It files"}


def far_end(seg, n):
    return seg["b"] if seg["a"] == n else seg["a"]


def arrives(f, n):
    """Does the piece have traffic arriving at node n?"""
    return bool(f["fwd"]) if f["seg"]["b"] == n else bool(f["back"])


def leaves(f, n):
    return bool(f["back"]) if f["seg"]["b"] == n else bool(f["fwd"])


def links_from_rules(nodes, info):
    """State links made with the path finder's rules: from (s1 arriving at n) to (s2 arriving
    at its far end) for every other s2 leaving n, and back onto s1 at an End or OneWayOut node
    if s1 runs both ways."""
    at = defaultdict(list)
    for f in info.values():
        at[f["seg"]["a"]].append(f)
        at[f["seg"]["b"]].append(f)
    out = defaultdict(set)
    for n, fs in at.items():
        flags = nodes[n].get("flags") or ""
        # OneWayOut is set by RoadBaseAI.UpdateNode when exactly one piece has lanes leaving
        out_pieces = sum(1 for f in fs if leaves(f, n))
        uturn = "End" in flags.split(", ") or "OneWayOut" in flags or len(fs) == 1 or out_pieces == 1
        for f1 in fs:
            if not arrives(f1, n):
                continue
            s1 = f1["seg"]["id"]
            for f2 in fs:
                if f2 is f1:
                    if uturn and leaves(f1, n):
                        out[(s1, n)].add((s1, far_end(f1["seg"], n)))
                elif leaves(f2, n):
                    out[(s1, n)].add((f2["seg"]["id"], far_end(f2["seg"], n)))
    return out


def links_from_lanes(info, lanes):
    """State links from the lanes file: each lane link [s1, l1, s2, l2, preferred] at node n
    takes a vehicle from s1 arriving at n to s2 arriving at its far end."""
    out = defaultdict(set)
    for n in lanes["nodes"]:
        for s1, _, s2, _, _ in n["links"]:
            if s1 in info and s2 in info:
                out[(s1, n["id"])].add((s2, far_end(info[s2]["seg"], n["id"])))
    return out


def scc(nodes_list, adj):
    """Strongly connected components, iteratively (Tarjan). Returns a node -> component id map."""
    index, low, on, comp = {}, {}, set(), {}
    stack, counter, ncomp = [], 0, 0
    for root in nodes_list:
        if root in index:
            continue
        index[root] = low[root] = counter; counter += 1
        stack.append(root); on.add(root)
        work = [(root, iter(adj.get(root, ())))]
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter; counter += 1
                    stack.append(w); on.add(w)
                    work.append((w, iter(adj.get(w, ()))))
                    advanced = True
                    break
                elif w in on:
                    low[v] = min(low[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                while True:
                    w = stack.pop(); on.discard(w)
                    comp[w] = ncomp
                    if w == v:
                        break
                ncomp += 1
    return comp


def reach(starts, adj):
    seen = set(starts)
    todo = list(starts)
    while todo:
        v = todo.pop()
        for w in adj.get(v, ()):
            if w not in seen:
                seen.add(w); todo.append(w)
    return seen


def near_edge(node):
    pos = node["pos"]
    return max(abs(pos[0]), abs(pos[2])) > EDGE - EDGE_BAND or "Outside" in (node.get("flags") or "")


class Union:
    def __init__(self):
        self.p = {}

    def find(self, x):
        while self.p.setdefault(x, x) != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def join(self, a, b):
        self.p[self.find(a)] = self.find(b)


# ---------------------------------------------------------------- street names and OSM directions

def osm_context(dump, info, the_map=None):
    """Street names for each segment, and for one-way pieces whether they run with or against
    the one-way OpenStreetMap way they follow. Uses names.py's matching, with the ways laid out
    in the map's own frame (the_map, a maps.Map; the true-scale map when None). Until
    7 December 2026 they were always laid out at true scale, so on the 1.5x and 1.75x maps every
    piece was matched to whatever way the true-scale map has at that spot, and the wrongway
    places there were streets from another part of town. Returns
    ({seg id: name}, {seg id: (agree or None, way id, off)}) or None if the data is missing."""
    try:
        import numpy as np
        from scipy.spatial import cKDTree
        import names as nm
        import netbuild as nb
    except Exception as e:      # numpy or the cache missing: carry on without names
        print(f"  (no street names: {e})")
        return None
    if not os.path.exists(os.path.join(nm.ROOT, "cache", "osm", "roads.json")):
        print("  (no street names: cache/osm/roads.json is missing)")
        return None
    ids, segs = [], []
    for sid, f in info.items():
        s = f["seg"]
        if not s.get("bez"):
            continue
        bez = [np.array([p[0], p[2]]) for p in s["bez"]]
        pts, tan = nm.cubic(*bez, nm.SAMPLES)
        segs.append({"prefab": s["prefab"] or "", "a": s["a"], "b": s["b"], "ends": (bez[0], bez[3]),
                     "mid": nm.cubic(*bez, np.array([0.5]))[0][0], "pts": pts, "tan": tan})
        ids.append(sid)
    import maps
    frame = (the_map or maps.get(maps.TRUE)).frame()
    ways = nm.load_ways(frame)
    given = {**nm.ramp_names(ways), **nm.roundabout_names(ways)}
    found = nm.match(segs, ways)
    names = {}
    for sid, s, (score, wi, off) in zip(ids, segs, found):
        names[sid] = nm.way_name(ways[wi], nm.family(s["prefab"]), given, nm.is_tunnel(s["prefab"])) if wi is not None else ""

    # direction: for each one-way piece, the nearest one-way way going each way. A piece is
    # wrong-way when a way against it lies within 8 m and no way with it within 15 m. Where
    # carriageways run close together the build moves lines apart by up to about 10 m
    # (separate.py), and on a flyover a carriageway can lie right over the other one's line,
    # so a nearer way against it is not enough.
    # Two more things keep a piece from being matched to its neighbour (7 December 2026):
    #  - a way that runs along the piece (on average within ALONG m of it) is the piece's own
    #    way even where the mean angle is wide: a short curved link, or a piece that runs on past
    #    the end of its way, where each point's nearest way point is the way's last one (Fryatt
    #    Quay's one-way curve, 2 m off, mean cosine 0.6, was beaten by Fryatt Quay itself 7 m
    #    away running the other way);
    #  - a two-way way the piece lies on, nearer than the way against it, means the build made a
    #    one-way pair of a two-way street (Thorndon Quay at Featherston Street: the northbound
    #    piece lies 1 m from the two-way Thorndon Quay, and the southbound link 7 m east is the
    #    other half of the pair), which is not a wrong way.
    ALONG = 4.0

    def oneway_sign(w):
        t = w["tags"]
        ow = t.get("oneway")
        if ow == "-1":
            return -1
        if ow in ("yes", "true", "1"):
            return 1
        if ow == "no":
            return 0
        if w["cls"] in ("motorway",) or t.get("junction") in ("roundabout", "circular"):
            return 1
        return 0
    oneway = [i for i, w in enumerate(ways) if oneway_sign(w)]
    pts = np.concatenate([ways[i]["pts"] for i in oneway])
    owner = np.concatenate([np.full(len(ways[i]["pts"]), i) for i in oneway])
    tree = cKDTree(pts)
    twoway = [i for i, w in enumerate(ways) if not oneway_sign(w) and w["cls"] != "rail"]
    tpts = np.concatenate([ways[i]["pts"] for i in twoway])
    towner = np.concatenate([np.full(len(ways[i]["pts"]), i) for i in twoway])
    ttree = cKDTree(tpts)

    def fit(s, trav, w):
        d = np.hypot(s["pts"][:, None, 0] - w["pts"][None, :, 0], s["pts"][:, None, 1] - w["pts"][None, :, 1])
        j = np.argmin(d, axis=1)
        return d[np.arange(len(j)), j].mean(), np.sum(trav * w["tan"][j], axis=1).mean()

    direction = {}
    for sid, s in zip(ids, segs):
        f = info[sid]
        if not is_oneway_piece(s["prefab"]) or bool(f["fwd"]) == bool(f["back"]):
            continue
        trav = s["tan"] * (1 if f["fwd"] else -1)
        trav = trav / np.maximum(np.hypot(trav[:, 0], trav[:, 1]), 1e-9)[:, None]
        cand = set(owner[tree.query_ball_point(s["mid"], nm.LOOK)].tolist())
        best = {1: (np.inf, None), -1: (np.inf, None)}
        for wi in cand:
            w = ways[wi]
            dist, cos = fit(s, trav, w)
            cos *= oneway_sign(w)
            if dist > nm.MAX_OFF or abs(cos) < (0.3 if dist <= ALONG else 0.7):
                continue           # a cross street, or too far to be the one
            k = 1 if cos > 0 else -1
            if dist < best[k][0]:
                best[k] = (dist, wi)
        with_, against = best[1], best[-1]
        if against[1] is not None and against[0] < 8.0 and with_[0] > 15.0:
            on_two = min((fit(s, trav, ways[wi])[0] for wi in
                          set(towner[ttree.query_ball_point(s["mid"], nm.LOOK)].tolist())), default=np.inf)
            if on_two <= ALONG and on_two < against[0]:
                continue           # one half of a pair built on a two-way street
            direction[sid] = (False, ways[against[1]]["id"], round(float(against[0]), 1))
        elif with_[1] is not None:
            direction[sid] = (True, ways[with_[1]]["id"], round(float(with_[0]), 1))
    return names, direction


def street_list(names, sids, limit=4):
    count = defaultdict(int)
    for s in sids:
        n = names.get(s) if names else ""
        if n:
            count[n] += 1
    return [n for n, _ in sorted(count.items(), key=lambda kv: -kv[1])][:limit]


# ---------------------------------------------------------------- the checks

def check(dump, lanes=None, osm=None):
    if lanes is not None:
        nodes, info = directions_from_lanes(dump, lanes)
        unclear = 0
        links = links_from_lanes(info, lanes)
        dead = {sid for sid, f in info.items() if f.get("dead")}
    else:
        nodes, info, unclear = directions_from_dump(dump)
        links = links_from_rules(nodes, info)
        dead = set()
    names, direction = osm if osm else ({}, {})
    problems = []

    def add(what, x, z, count, sids, **extra):
        p = {"type": what, "x": round(x), "z": round(z), "count": count,
             "pieces": sorted({info[s]["seg"]["prefab"] for s in sids if s in info}),
             "streets": street_list(names, sids)}
        p.update(extra)
        problems.append(p)

    def mid(sids):
        pts = [nodes[n]["pos"] for s in sids for n in (info[s]["seg"]["a"], info[s]["seg"]["b"])]
        return sum(p[0] for p in pts) / len(pts), sum(p[2] for p in pts) / len(pts)

    # states: (segment, node it drives towards)
    states = set()
    for sid, f in info.items():
        if f["fwd"]:
            states.add((sid, f["seg"]["b"]))
        if f["back"]:
            states.add((sid, f["seg"]["a"]))
    adj = defaultdict(set)
    for u, vs in links.items():
        if u in states:
            adj[u] |= {v for v in vs if v in states}
    # the map edge feeds every state that leaves an edge node and drains every one arriving there
    edge_nodes = {n for n, nd in nodes.items() if near_edge(nd)}
    for sid, n in states:
        if n in edge_nodes:
            adj[(sid, n)].add(VIRT)
        if far_end(info[sid]["seg"], n) in edge_nodes:
            adj[VIRT].add((sid, n))
    radj = defaultdict(set)
    for u, vs in adj.items():
        for v in vs:
            radj[v].add(u)
    if not states:
        return problems, {"states": 0}

    # (0a) pieces stacked on top of each other: the same ends as another piece, but their own
    # nodes. Each copy but one is an island; report them once, and leave them out of the pockets.
    by_ends = defaultdict(list)
    for sid, f in info.items():
        pa, pb = nodes[f["seg"]["a"]]["pos"], nodes[f["seg"]["b"]]["pos"]
        key = tuple(sorted([(round(pa[0]), round(pa[2])), (round(pb[0]), round(pb[2]))]))
        by_ends[key].append(sid)
    stacked = set()
    places = defaultdict(list)
    for key, sids in by_ends.items():
        if len(sids) > 1:
            stacked |= set(sids)
            places[(round(key[0][0], -2), round(key[0][1], -2))].append(sids)
    if places:
        su = Union()
        keys = list(places)
        for k1 in keys:
            for k2 in keys:
                if abs(k1[0] - k2[0]) <= 200 and abs(k1[1] - k2[1]) <= 200:
                    su.join(k1, k2)
        merged = defaultdict(list)
        for k in keys:
            merged[su.find(k)] += places[k]
        for groups_ in merged.values():
            sids = [s_ for g_ in groups_ for s_ in g_]
            x, z = mid(sids)
            add("stacked", x, z, len(sids), sids, copies=max(len(g_) for g_ in groups_), places=len(groups_),
                segs=sorted(sids)[:12])

    # (0b) one-way pieces running against their OpenStreetMap way
    wrong = [sid for sid, d in direction.items() if d[0] is False]
    for sid in wrong:
        s = info[sid]["seg"]
        x, z = mid([sid])
        add("wrongway", x, z, 1, [sid], seg=sid, way=direction[sid][1], off=direction[sid][2],
            invert="Invert" in (s.get("flags") or ""))

    # (1) one-way pieces that turn round. Look at plain joints: nodes touched by exactly two
    # pieces, both one-way. Both pointing in, or both pointing out, is a reversal.
    at = defaultdict(list)
    for f in info.values():
        at[f["seg"]["a"]].append(f)
        at[f["seg"]["b"]].append(f)
    backward = sum(1 for f in info.values()
                   if is_oneway_piece(f["seg"]["prefab"]) and f["back"] and not f["fwd"] and not f["unclear"])
    for n, fs in at.items():
        if len(fs) != 2 or n in edge_nodes:
            continue
        if not all(is_oneway_piece(f["seg"]["prefab"]) and not f["unclear"]
                   and bool(f["fwd"]) != bool(f["back"]) for f in fs):
            continue
        into = sum(1 for f in fs if arrives(f, n))
        if into in (0, 2):
            p = nodes[n]["pos"]
            add("reversal", p[0], p[2], 2, [f["seg"]["id"] for f in fs], node=n,
                both="in" if into == 2 else "out")

    # the main network: the strongly connected group that holds the map edge (or the largest)
    allst = list(states) + [VIRT]
    comp = scc(allst, adj)
    size = defaultdict(int)
    for v in allst:
        size[comp[v]] += 1
    main = comp[VIRT] if size[comp[VIRT]] > 1 else max(size, key=size.get)
    core = {v for v, c in comp.items() if c == main}
    from_core = reach(core, adj)     # states traffic can get to from the main network
    to_core = reach(core, radj)      # states that can get back to it

    def kind(v):
        r, t = v in from_core, v in to_core
        return None if (r and t) else "leave only" if t else "enter only" if r else "island"

    bad = {v: kind(v) for v in states if v not in core and kind(v)}

    # (2) ramps: chains of ramp pieces joined end to end. A chain has no way in if some of its
    # traffic can't be reached from the main network, no way out if some can't get back.
    ramp_ids = [sid for sid, f in info.items() if "Ramp" in f["seg"]["prefab"]]
    u = Union()
    for sid in ramp_ids:
        u.join(("n", info[sid]["seg"]["a"]), ("n", info[sid]["seg"]["b"]))
    chains = defaultdict(list)
    for sid in ramp_ids:
        chains[u.find(("n", info[sid]["seg"]["a"]))].append(sid)
    ramp_reported = set()
    for sids in chains.values():
        st = [v for v in states if v[0] in set(sids)]
        no_in = any(v not in from_core for v in st)
        no_out = any(v not in to_core for v in st)
        if no_in or no_out:
            ramp_reported |= set(sids)
            x, z = mid(sids)
            add("ramp", x, z, len(sids), sids, segs=sorted(sids),
                problem=" and ".join(w for w, b in (("no way in", no_in), ("no way out", no_out)) if b))

    # (3) pockets: groups of road the main network cannot reach, or that cannot get back to it.
    # States of one kind that share a node are one group.
    g = Union()
    by_node = defaultdict(list)
    for v, k in bad.items():
        f = info[v[0]]["seg"]
        for n in (f["a"], f["b"]):
            by_node[(n, k)].append(v)
    for vs in by_node.values():
        for v in vs[1:]:
            g.join(vs[0], v)
    groups = defaultdict(list)
    for v, k in bad.items():
        groups[(g.find(v), k)].append(v)
    for (_, k), vs in groups.items():
        sids = sorted({v[0] for v in vs})
        if set(sids) <= ramp_reported or set(sids) <= stacked:
            continue
        gnodes = {n for s in sids for n in (info[s]["seg"]["a"], info[s]["seg"]["b"])}
        # where the group touches the main network: the junctions to look at
        meets = sorted({(round(nodes[n]["pos"][0]), round(nodes[n]["pos"][2])) for n in gnodes
                        if any(w in core for w in states_at(n, at, info))})
        # dead ends: states in the group with nowhere to go
        ends = [v for v in vs if not adj.get(v)]
        x, z = mid(sids)
        # a group whose pieces all carry the main network's traffic the other way is one
        # direction of a two-way street that nobody can use, not a cut-off pocket
        what = "oneside" if all(any(w in core for w in seg_states(s, info)) for s in sids) else "pocket"
        add(what, x, z, len(sids), sids, fault=k, segs=sids[:40], meets=[list(m) for m in meets[:4]],
            dead_ends=[[v[0], v[1]] for v in ends[:4]])

    # (4) nodes whose ring of segments is broken, and the game's own "road not connected" marks
    not_connected = []
    if lanes is not None:
        for n in lanes["nodes"]:
            # a dead end has no ring at all, which is right; only a node of two or more counts
            if not n.get("ringOk", True) and len(n.get("segs") or []) > 1:
                sids = [s for s in n["segs"] if s in info]
                if sids:
                    p = n["pos"]
                    add("ring", p[0], p[2], len(sids), sids, node=n["id"])
            if "RoadNotConnected" in (n.get("problems") or ""):
                not_connected.append(n["id"])

    stats = {"states": len(states), "links": sum(len(v) for v in adj.values()), "main_states": len(core) - 1,
             "edge_nodes": len(edge_nodes), "unclear_pieces": unclear, "pieces": len(info),
             "oneway_pieces_running_b_to_a": backward, "dead_pieces": len(dead),
             "oneway_checked_against_osm": len(direction), "road_not_connected_nodes": not_connected,
             "source": "lanes file" if lanes is not None else dump.get("source", "dump")}
    return problems, stats


def seg_states(sid, info):
    f = info[sid]
    return ([(sid, f["seg"]["b"])] if f["fwd"] else []) + ([(sid, f["seg"]["a"])] if f["back"] else [])


def states_at(n, at, info):
    out = []
    for f in at.get(n, ()):
        sid = f["seg"]["id"]
        if f["fwd"]:
            out.append((sid, f["seg"]["b"]))
        if f["back"]:
            out.append((sid, f["seg"]["a"]))
    return out


ORDER = ["stacked", "wrongway", "reversal", "ramp", "pocket", "oneside", "ring"]


def report(problems, stats):
    problems = sorted(problems, key=lambda p: (ORDER.index(p["type"]), -p["count"], p["x"], p["z"]))
    counts = defaultdict(int)
    for p in problems:
        counts[p["type"]] += 1
    print(f"road graph from the {stats.get('source')}: {stats.get('pieces', 0)} road pieces, "
          f"{stats.get('states', 0)} directions of travel, {stats.get('links', 0)} links, "
          f"{stats.get('main_states', 0)} in the main network, {stats.get('edge_nodes', 0)} junctions at the map edge, "
          f"{stats.get('unclear_pieces', 0)} pieces with unreadable lanes, "
          f"{stats.get('oneway_pieces_running_b_to_a', 0)} one-way pieces running b to a (fine unless they reverse), "
          f"{stats.get('oneway_checked_against_osm', 0)} one-way pieces checked against OpenStreetMap")
    if stats.get("road_not_connected_nodes"):
        print(f"the game marks {len(stats['road_not_connected_nodes'])} nodes RoadNotConnected: "
              f"{stats['road_not_connected_nodes'][:20]}")
    print("places with problems: " + ", ".join(f"{k} {v}" for k, v in counts.items()) if problems else "no problems found")
    for n, p in enumerate(problems, 1):
        extra = {k: p[k] for k in ("copies", "places", "both", "problem", "fault", "meets", "dead_ends", "seg", "way", "off",
                                   "invert", "node", "segs") if k in p}
        streets = ", ".join(p.get("streets") or []) or "unnamed"
        print(f"{n:3d}. {p['type']:9s} at x {p['x']:7.0f}, z {p['z']:7.0f}  {p['count']:3d} pieces  [{streets}]  "
              f"{' / '.join(p['pieces'])}\n       {extra}")
    return problems


def self_test():
    def seg(i, a, b, prefab, pa, pb, flags=""):
        return {"id": i, "prefab": prefab, "a": a, "b": b, "flags": flags,
                "lanes": [[pa[0], pa[1], pb[0], pb[1]]]}
    pos = {1: (0, 0), 2: (100, 0), 3: (100, 100), 4: (0, 100), 5: (200, 0), 6: (300, 0), 7: (400, 0), 8: (500, 0)}
    nodes = [{"id": i, "pos": [x, 0, z], "prefab": "x", "flags": "Created"} for i, (x, z) in pos.items()]
    segs, k = [], 10
    for a, b in ((1, 2), (2, 3), (3, 4), (4, 1)):          # a two-way loop
        segs.append(seg(k, a, b, "Basic Road", pos[a], pos[b])); k += 1
        segs.append(seg(k, a, b, "Basic Road", pos[b], pos[a])); k += 1
    segs.append(seg(k, 5, 2, "HighwayRamp", pos[5], pos[2], "Invert")); k += 1   # nothing leads to 5: no way in
    segs.append(seg(k, 7, 6, "Oneway Road", pos[7], pos[6], "Invert")); k += 1   # 7 -> 6 and 8 -> 7 are fine,
    segs.append(seg(k, 8, 7, "Oneway Road", pos[8], pos[7], "Invert")); k += 1
    segs.append(seg(k, 5, 6, "Oneway Road", pos[5], pos[6], "Invert")); k += 1   # but 5 -> 6 meets 7 -> 6 head on
    dump = {"nodes": nodes, "segments": segs}
    probs, _ = check(dump)
    kinds = {p["type"] for p in probs}
    assert {"ramp", "pocket", "reversal"} <= kinds, probs
    # the same network through a lanes file made by the same rules gives the same answer
    nd, info, _ = directions_from_dump(dump)
    links = links_from_rules(nd, info)
    lanes = {"segments": [{"id": sid, "prefab": f["seg"]["prefab"], "a": f["seg"]["a"], "b": f["seg"]["b"],
                           "flagNames": f["seg"]["flags"],
                           "lanes": [{"i": 0, "dir": ("f" if f["fwd"] else "") + ("b" if f["back"] else "")}]}
                          for sid, f in info.items()],
             "nodes": [{"id": n["id"], "pos": n["pos"], "segs": [], "ringOk": True, "problems": "None",
                        "links": [[u[0], 0, v[0], 0, 1] for u, vs in links.items() if u[1] == n["id"] for v in vs]}
                       for n in nodes]}
    probs2, _ = check(dump, lanes)
    assert sorted((p["type"], p["count"]) for p in probs) == sorted((p["type"], p["count"]) for p in probs2), (probs, probs2)
    print("self-test ok: " + ", ".join(sorted(kinds)))


def load_xml(paths):
    """Move It files as a dump, through check_net.load_xml, with each segment's Invert flag read
    from the file."""
    import xml.etree.ElementTree as ET
    import check_net
    dump = check_net.load_xml(paths)
    inverted = set()
    for f, path in enumerate(paths):
        base = (f + 1) * 1_000_000
        for st in ET.parse(path).getroot().findall("state"):
            if st.get(check_net.XSI) == "SegmentState" and (st.findtext("invert") or "").strip() == "true":
                inverted.add(base + (int(st.find("id").text) & 0xFFFFFF))
    for sg in dump["segments"]:
        sg["flags"] = "Invert" if sg["id"] in inverted else ""
    return dump


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dump", nargs="?", help="a dump written by game.py dump; without it the game is asked")
    ap.add_argument("--lanes", help="the lane links written by game.py lanes (shots/lanes.json)")
    ap.add_argument("--xml", action="append", help="check a Move It file instead of the game (give roads and railways)")
    ap.add_argument("--no-names", action="store_true", help="skip the street names and the OpenStreetMap direction check")
    ap.add_argument("--out", help="where to write the results (default shots/check_routes.json)")
    ap.add_argument("--map", help="the map the network is on, for the OpenStreetMap ways (default: the folder "
                                  "the --xml files are in, else the map the game holds, shots/other_map.json)")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    import game
    if a.xml:
        dump = dump_from_xml(a.xml)
    elif a.dump:
        dump = json.load(open(a.dump, encoding="utf-8"))
    else:
        dump = game.ok(game.send(["dump"], timeout=120))
    lanes = json.load(open(a.lanes, encoding="utf-8")) if a.lanes else None
    osm = None
    if not a.no_names:
        if lanes is not None:
            _, info = directions_from_lanes(dump, lanes)
        else:
            _, info, _ = directions_from_dump(dump)
        import maps
        if a.map:
            the_map = maps.get(a.map)
        elif a.xml:
            the_map = maps.for_path(a.xml[0])
        else:
            the_map = maps.get(game.map_in_game())
        print(f"OpenStreetMap ways laid out on the {the_map.name} map")
        osm = osm_context(dump, info, the_map)
    probs, stats = check(dump, lanes, osm)
    probs = report(probs, stats)
    out = a.out or os.path.join(game.SHOTS, "check_routes.json")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"stats": stats, "problems": probs}, fh, indent=1)


if __name__ == "__main__":
    main(sys.argv[1:])
