"""Make Move It import files of Wellington's motorways and railway lines for Cities: Skylines (2015).

Usage:
  python3 -I scripts/make_networks.py --heightmap "true scale/Wellington with roads.png" \
      --lat -41.27 --lon 174.82 --scale 1 --out "true scale/Wellington"
writes "<out> roads.xml" (motorways, their ramps and the main roads, in one file so they join up)
and "<out> railways.xml", each with a preview picture.

The two slow stages that depend only on their inputs, pick_lines and make_room, keep their results
in cache/build (see buildcache.py for how a result is matched to its inputs and code). Options:
  --classes LIST   the OpenStreetMap road classes to build, from motorway,trunk,primary,secondary,
                   tertiary,residential (motorway is always one; residential means OpenStreetMap's
                   residential, unclassified and living_street ways, less those closed to cars). The default, motorway,trunk,primary,secondary,
                   is the build as it has always been; build_versions.py makes the other versions
  --end-stubs      give each main road's loose end the street it runs into (end_stubs), for the
                   versions that leave out a class of road; off by default
  --no-main-roads  leave out the skeleton of main roads (the same as --classes motorway)
  --no-cache       neither read nor write cache/build, so every stage runs
  --uk-motorways   build SH1 and SH2 with the UK Road Project motorway pieces (ukmotorway.py),
                   into "<out> roads uk.xml" and "<out> railways uk.xml"; off by default
Setting NET_DEBUG or RAIL_DEBUG in the environment also turns the cache off, and
WELLINGTON_BUILD_CACHE names another folder for it. The files written are the same byte for byte
with the cache cold, warm or off.
"""
import argparse, json, math, os, sys
from collections import defaultdict
import numpy as np
from scipy import ndimage as nd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves this out
import netbuild as nb
import separate as sep
import forks
import gores
import lanesplit
import realstruct
import tightbend
import splay
import wallpush
import fillet
import roundabout
import pairs
import junctionmerge
import buildcache
import ukmotorway
import check_routes
import pointkey

# ---------------------------------------------------------------- motorways
# All motorways and their ramps, plus the SH1 Ngauranga Gorge road and the SH2 expressway,
# which OpenStreetMap tags as trunk roads.
TRUNK_NAMES = {"Centennial Highway", "Hutt Road", "Western Hutt Road"}
def _family(name, grade, colour, elevated=None):
    return dict(ground=name, elevated=elevated or f"{name} Elevated", tunnel=f"{name} Tunnel",
                slope=f"{name} Slope", grade=grade, colour=colour)


# The game's highway pieces, by lanes. All but the ramp come from the Mass Transit DLC.
# "Asymmetric Highway" has two lanes one way and one the other, like the Terrace Tunnel.
# The motorways may climb at up to 9%. The real Ngauranga Gorge falls about 8.5% on the LiDAR
# ground, and at the old 7% SH1 southbound reached the bottom 10 to 18 m in the air, over the
# railway bridge it really passes under, with Glover Street's junction 15 m up. The limit is a
# cap, not a target: on gentler ground a motorway still follows the ground, so only the steep
# stretches change (the gorge, the Terrace and Kaiwharawhara, the Ruahine side, the Petone end).
# One number for all motorways keeps the check in check_net.py simple; a limit worked out per
# way from the ground would need netbuild to carry a grade for each way.
MOTORWAY_GRADE = 0.09
ROAD_KINDS = {
    "Four Lane Highway": _family("Four Lane Highway", MOTORWAY_GRADE, (150, 0, 0)),
    "Highway": _family("Highway", MOTORWAY_GRADE, (230, 30, 30)),
    "Two Lane Highway": _family("Two Lane Highway", MOTORWAY_GRADE, (255, 90, 60)),
    "Asymmetric Highway": _family("Asymmetric Highway", MOTORWAY_GRADE, (200, 0, 160)),
    "HighwayRamp": dict(ground="HighwayRamp", elevated="HighwayRampElevated", tunnel="HighwayRamp Tunnel",
                        slope="HighwayRamp Slope", grade=0.10, colour=(255, 140, 0)),
}
# Wellington's main roads climb steeply: Brooklyn Road and Ngaio Gorge Road reach about 12%,
# Wainuiomata Hill Road and the streets on the hills more. Letting city roads follow the ground
# up to this grade keeps them on the hillside instead of cutting into it.
CITY_GRADE = 0.20
# city roads: the main roads that make a skeleton for the city, and the short local roads at
# interchanges. Wellington's streets are steep, so they may climb faster than the motorways.
ROAD_KINDS["Basic Road"] = _family("Basic Road", CITY_GRADE, (60, 160, 255))   # two lanes, two-way
ROAD_KINDS["Medium Road"] = _family("Medium Road", CITY_GRADE, (40, 200, 200))  # four lanes, two-way
ROAD_KINDS["Large Road"] = _family("Large Road", CITY_GRADE, (0, 140, 140))    # six lanes, two-way
ROAD_KINDS["Oneway Road"] = _family("Oneway Road", CITY_GRADE, (120, 120, 255))  # two lanes, one way
# Narrow pieces from the game's content packs suit Wellington's city streets better than the
# 32 m wide Medium and Large Roads: they are 16 m wide, like Basic Road.
ROAD_KINDS["Small 4 Lane Road"] = _family("Small 4 Lane Road", CITY_GRADE, (40, 200, 200))  # four lanes, two-way
ROAD_KINDS["Small 3 Lane 1 Way Road"] = _family("Small 3 Lane 1 Way Road", CITY_GRADE, (100, 100, 240))
ROAD_KINDS["Small 4 Lane 1 Way Road"] = _family("Small 4 Lane 1 Way Road", CITY_GRADE, (80, 80, 220))
# the Sunset Harbour bus-only road, two lanes, for bus tunnels
BUS_ONLY = "Twoway Bus Only Expressway"
ROAD_KINDS[BUS_ONLY] = _family(BUS_ONLY, CITY_GRADE, (230, 0, 120))
ROAD_KINDS["Large Oneway"] = dict(ground="Large Oneway", elevated="Large Oneway Elevated",
                                  tunnel="Large Oneway Road Tunnel", slope="Large Oneway Road Slope",
                                  grade=CITY_GRADE, colour=(80, 80, 200))     # six lanes, one way
# Large Road with trees down the middle, for the Kent and Cambridge Terraces boulevard
# (pairs.BOULEVARDS). Its elevated, tunnel and slope versions aren't known, so those are Large
# Road's; the boulevard is all on the flat, so they shouldn't be needed. It is Large Road through
# the rest of the build and becomes this piece only at the end; see main.
ROAD_KINDS[pairs.BOULEVARD_PIECE] = {**ROAD_KINDS["Large Road"], "ground": pairs.BOULEVARD_PIECE, "colour": (0, 120, 60)}
# two-way roads by these names that are built as a Large Road get the tree median piece too
TREE_MEDIAN = {"Jervois Quay", "Customhouse Quay", "Waterloo Quay"}
# The UK Road Project motorway pieces, for --uk-motorways only (see ukmotorway.py): the two-way
# motorway, a carriageway on its own and a ramp, both on the pack's slip road piece
for _k in ukmotorway.TWO_WAY:
    ROAD_KINDS[_k] = ukmotorway.family(_k, MOTORWAY_GRADE, (170, 0, 60))
for _k in ukmotorway.CARRIAGEWAY.values():
    ROAD_KINDS[_k] = ukmotorway.family(_k, MOTORWAY_GRADE, (230, 30, 30))
for _k in ukmotorway.SLIP_ROAD.values():
    ROAD_KINDS[_k] = ukmotorway.family(_k, 0.10, (255, 140, 0))
ROAD_PRIORITY = [*ukmotorway.TWO_WAY, "Four Lane Highway", "Highway", "Asymmetric Highway", "Two Lane Highway",
                 *ukmotorway.CARRIAGEWAY.values(), "HighwayRamp", *ukmotorway.SLIP_ROAD.values(),
                 "Large Road", pairs.BOULEVARD_PIECE, "Large Oneway", "Medium Road", "Small 4 Lane Road", "Small 4 Lane 1 Way Road",
                 "Small 3 Lane 1 Way Road", "Oneway Road", "Basic Road", BUS_ONLY]
CITY = {"Basic Road", "Medium Road", "Large Road", "Oneway Road", "Large Oneway", "Small 4 Lane Road",
        "Small 3 Lane 1 Way Road", "Small 4 Lane 1 Way Road", BUS_ONLY}
ONE_WAY_PIECES = {"Four Lane Highway", "Highway", "Two Lane Highway", "HighwayRamp", "Oneway Road",
                  "Large Oneway", "Small 3 Lane 1 Way Road", "Small 4 Lane 1 Way Road"}

# Road tunnels outside the motorway network, each with the road beyond each portal as far as
# the network, so the tunnel joins up and its portals sit where they should. The game's
# two-way road keeps left with Invert.
TUNNEL_ROADS = {"Mount Victoria Tunnel": "Basic Road", "Hataitai Tunnel": "Basic Road",
                "Seatoun Tunnel": "Basic Road", "Moa Point Road": "Basic Road",
                "Northland Tunnel": "Basic Road", "Karori Tunnel": "Basic Road", "Arras Tunnel": "Highway"}
TUNNEL_REACH = 700.0    # longest approach road from a portal to the network (real metres, so
                        # times the map's scale in the game, as are APPROACH, LINK_REACH and SHORT_ROUTE)
APPROACH = 150.0        # road built beyond a portal that can't reach the network
DRIVE_CLASSES = {"trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street",
                 "trunk_link", "primary_link", "secondary_link", "tertiary_link"}


def tunnel_roads(frame, data, built=()):
    """Each named road tunnel, with the shortest way along the streets from each portal to the
    network (the roads in built), up to TUNNEL_REACH. A portal that can't reach the network gets
    APPROACH metres of the road that carries on from it. Tunnels already in the network are
    left alone."""
    import heapq
    k = lambda g: (round(g["lat"], 7), round(g["lon"], 7))
    taken = {w.get("osm") for w in built}
    roads = [w for w in data["elements"] if "geometry" in w and w.get("tags", {}).get("highway")]
    net = {k(g) for w in roads if w["id"] in taken for g in w["geometry"]}
    at, adj, pos, drive = {}, {}, {}, set()
    for w in roads:
        for g in (w["geometry"][0], w["geometry"][-1]):
            at.setdefault(k(g), []).append(w)
        t = w["tags"]
        # the streets up to the Hataitai bus tunnel are open only to buses
        if t["highway"] not in DRIVE_CLASSES or flagged(t, "tunnel") or w["id"] in taken \
                or closed_to_cars(t) and not open_to_buses(t):
            continue
        ow = t.get("oneway")
        sign = -1 if ow == "-1" else 1 if ow in ("yes", "true", "1") or t.get("junction") in ("roundabout", "circular") else 0
        for g, h in zip(w["geometry"], w["geometry"][1:]):
            pos[k(g)], pos[k(h)] = frame.xz(g), frame.xz(h)
            d = math.hypot(pos[k(h)][0] - pos[k(g)][0], pos[k(h)][1] - pos[k(g)][1])
            adj.setdefault(k(g), []).append((k(h), d)); adj.setdefault(k(h), []).append((k(g), d))
            # the ways cars may drive: g to h unless the street is one-way the other way, and back
            if sign >= 0:
                drive.add((k(g), k(h)))
            if sign <= 0:
                drive.add((k(h), k(g)))

    def to_network(s, entry=None):
        """The points of the shortest way along the streets from s to the network, or None.
        entry says which way a one-way tunnel's traffic goes at this portal: True if it enters
        here (so the road is walked against the way cars drive it, from the network to s), False
        if it leaves here, None for a two-way tunnel (any street, either way). Without that,
        the Arras Tunnel's approach ran east along Buckle Street the wrong way, because the
        starter has no primary roads and that was the nearest road in the network."""
        dist, prev, heap = {s: 0.0}, {}, [(0.0, s)]
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist[u] or d > TUNNEL_REACH * frame.scale:
                continue
            if u in net:
                path = [u]
                while path[-1] != s:
                    path.append(prev[path[-1]])
                return [pos[q] for q in path[::-1]] if len(path) > 1 else []
            for v, dd in adj.get(u, []):
                if entry is not None and ((v, u) if entry else (u, v)) not in drive:
                    continue
                if d + dd < dist.get(v, 1e18):
                    dist[v], prev[v] = d + dd, u
                    heapq.heappush(heap, (d + dd, v))
        return None

    out = []
    for w in roads:
        t = w["tags"]
        name = t.get("tunnel:name") or t.get("name")
        if t.get("tunnel") in (None, "no") or name not in TUNNEL_ROADS or w["id"] in taken:
            continue
        kind = TUNNEL_ROADS[name]
        tube = [frame.xz(g) for g in w["geometry"]]
        pieces, joined = [(tube, True)], 0
        ow = t.get("oneway")
        flow = 1 if ow in ("yes", "true", "1") else -1 if ow == "-1" else 0
        for end in (0, -1):
            entry = None if not flow else (end == 0) == (flow == 1)
            path = to_network(k(w["geometry"][end]), entry)
            if path is not None:
                joined += 1
            else:
                # walk outward along the road that carries on from this portal
                here, came, left, path = w["geometry"][end], w, APPROACH * frame.scale, [frame.xz(w["geometry"][end])]
                while left > 0:
                    nxt = [v for v in at.get(k(here), []) if v is not came and v.get("tags", {}).get("tunnel") in (None, "no")]
                    if entry is not None:
                        # past a one-way tunnel's portal, only a street cars can drive the right way
                        # (towards an entry portal, away from an exit one)
                        def drives(v):
                            g = v["geometry"] if k(v["geometry"][0]) == k(here) else v["geometry"][::-1]
                            return ((k(g[1]), k(g[0])) if entry else (k(g[0]), k(g[1]))) in drive
                        nxt = [v for v in nxt if drives(v)]
                    if not nxt:
                        break
                    same = [v for v in nxt if v["tags"].get("name") == t.get("name")] or nxt
                    v = same[0]
                    geo = v["geometry"] if k(v["geometry"][0]) == k(here) else v["geometry"][::-1]
                    for g in geo[1:]:
                        p = frame.xz(g); q = path[-1]
                        d = math.hypot(p[0] - q[0], p[1] - q[1])
                        if d >= left:
                            f = left / d
                            path.append((q[0] + f * (p[0] - q[0]), q[1] + f * (p[1] - q[1]))); left = 0
                            break
                        path.append(p); left -= d
                    here, came = geo[-1], v
            if len(path) > 1:
                pieces.append((path[::-1] if end == 0 else path, False))
        # a tunnel closed to traffic but open to buses, like the Hataitai bus tunnel under
        # Mount Victoria, is the game's bus-only road; the streets leading to it are not
        bus = (t.get("access") in ("no", "private") or t.get("motor_vehicle") == "no") and             (t.get("bus") in ("yes", "designated") or t.get("psv") in ("yes", "designated"))
        tube_kind = BUS_ONLY if bus else kind
        if not joined:
            # in a version of the map without the roads that lead to it (the starter has no
            # Karori Road or Ruahine Street), a tunnel would stand on its own, joined to nothing
            print(f"  {name}: {nb.polyline_len(tube)[-1]:.0f} m tunnel, neither portal reaches the network: left out")
            continue
        for pts, tun in pieces:
            for clipped, c0, c1 in frame.clip(pts):
                out.append({"kind": tube_kind if tun else kind, "pts": clipped, "bridge": False, "tunnel": tun,
                            "clip_start": c0, "clip_end": c1})
        L = sum(nb.polyline_len(pts)[-1] for pts, tun in pieces if not tun)
        print(f"  {name}: {nb.polyline_len(tube)[-1]:.0f} m tunnel as {tube_kind}, {joined} of 2 portals"
              f" joined to the network by {L:.0f} m of {kind}")
    return out
# Ramps often end at a local road: the bridge over the motorway at an interchange, or a short
# link like the Hutt Road one at Ngauranga. Without those roads a ramp stops dead in the game,
# so add the local roads that join such an end to the network or to another ramp end. A ramp
# whose street isn't otherwise built keeps a short stub of that street to build on from.
LINK_CLASSES = {"trunk", "primary", "secondary", "tertiary", "unclassified",
                "trunk_link", "primary_link", "secondary_link", "tertiary_link"}
# Minor streets are walked only to make a stub or a short route between two ramp ends, never
# as general network: Caledonia Street at Calabar Road, Horokiwi Road, Pomare Road.
STREET_CLASSES = {"residential", "living_street"}
LINK_REACH = 350.0   # longest local road between two ramp ends that gets added (real metres)
SHORT_ROUTE = 100.0  # longest way along minor streets between two ramp ends that gets added (real metres)
STUB = 60.0          # street built beyond a ramp end that reaches nothing else
STUB_TURN = 100.0    # a stub follows its street through a junction, turning at most this much
CLEAR_FROM = 20.0    # past this far from where it starts, a stub stops short of coming
CLEAR = 28.0         # closer than this to a road already built,
OWN_CLEAR = 20.0     # or closer than this to its own ramps: it would only overlap them
MIN_STUB = 10.0      # a shorter stub isn't worth building
STUB_BEND = 30.0     # a stub that joins nothing ends where its street has turned this far
PAIR_GAP = 20.0      # an off-ramp and an on-ramp ending closer than this end at one junction
FOLD_ANGLE = 40.0    # two pieces alone at a ramp's end leaving it within this of each other (degrees),
FOLD_LOOK = 10.0     # as seen this far along them (real metres), fold over each other: their
FOLD_ON = 60.0       # street gets a stub there, if it carries on within this of straight on (degrees)


def closed_to_cars(t):
    """A road cars may not use, such as the bus-only stretch of Lambton Quay."""
    return t.get("access") in ("no", "private") or t.get("motor_vehicle") in ("no", "private") \
        or t.get("motorcar") in ("no", "private")


def open_to_buses(t):
    return t.get("bus") in ("yes", "designated") or t.get("psv") in ("yes", "designated")


def _angle(u, v):
    """The angle in degrees between two directions in plan."""
    lu, lv = math.hypot(*u), math.hypot(*v)
    if lu == 0 or lv == 0:
        return 0.0
    c = (u[0] * v[0] + u[1] * v[1]) / (lu * lv)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


FORK_SHORT = 60.0   # a ramp fork shorter than this, leading only to a street, ...
FORK_ANGLE = 25.0   # ... that leaves its sibling ramp at less than this many degrees ...
FORK_REACH = 15.0   # ... and ends this close to the sibling is left out, and its street meets the sibling
FORK_KEEP = 15.0    # the street's new junction is kept at least this far from the sibling's ends


def _short_forks(ways, key):
    """Short ramp forks that the game can't build. Where a one-lane ramp splits into two that
    run on only a few degrees apart, and one of them is a short spur leading only to a street,
    the game's junction at the split cuts back further than the spur is long: at Ngauranga the
    33 m Glover Street spur, 15 degrees off the Hutt Road link, was eaten by the junction and
    drawn as a reversed sliver of a lane. In reality the spur only carries traffic a few metres
    across to the street, so the spur is left out and the street meets the sibling ramp
    instead, as a T at the sibling's nearest point.

    Returns a list of (index of the spur, index of the sibling, the spur's loose end, the T
    point on the sibling, the T's place in the sibling's points, "out" or "in", and the
    spur's direction out of its loose end). Nothing is changed here."""
    def ahead(P, span=12.0):
        """The direction from P[0] to the point about span metres along P."""
        L = 0.0
        for a, b in zip(P, P[1:]):
            L += math.dist(a, b)
            if L >= span:
                return (b[0] - P[0][0], b[1] - P[0][1])
        return (P[-1][0] - P[0][0], P[-1][1] - P[0][1])

    starts, finishes, used = {}, {}, {}
    for i, w in enumerate(ways):
        starts.setdefault(key(w["pts"][0]), []).append(i)
        finishes.setdefault(key(w["pts"][-1]), []).append(i)
        for p in w["pts"]:
            used[key(p)] = used.get(key(p), 0) + 1
    out, taken = [], set()
    for i, w in enumerate(ways):
        if not w.get("link") or w["kind"] not in ONE_WAY_PIECES or nb.polyline_len(w["pts"])[-1] >= FORK_SHORT:
            continue
        P = w["pts"]
        # a fork where two ramps leave one point (off the end of an off-ramp), with this one's
        # far end loose; or where two ramps come into one point, with this one's start loose
        for mode, shared, loose, clipped, group in (("out", P[0], P[-1], w.get("clip_end"), starts),
                                                    ("in", P[-1], P[0], w.get("clip_start"), finishes)):
            if clipped or used[key(loose)] != 1:
                continue
            others = [j for j in group.get(key(shared), []) if j != i]
            if len(others) != 1 or not ways[others[0]].get("link") or others[0] in taken:
                continue
            j = others[0]
            Q = ways[j]["pts"]
            mine, theirs = (ahead(P), ahead(Q)) if mode == "out" else (ahead(P[::-1]), ahead(Q[::-1]))
            if _angle(mine, theirs) >= FORK_ANGLE:
                continue
            # the sibling's nearest point to the spur's loose end, away from the sibling's ends
            best, arc = None, 0.0
            Lq = nb.polyline_len(Q)[-1]
            for k, (a, b) in enumerate(zip(Q, Q[1:])):
                d = math.dist(a, b)
                if d > 0:
                    t = ((loose[0] - a[0]) * (b[0] - a[0]) + (loose[1] - a[1]) * (b[1] - a[1])) / d ** 2
                    t = max(0.0, min(1.0, t))
                    c = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
                    if best is None or math.dist(c, loose) < best[0]:
                        best = (math.dist(c, loose), c, k, arc + t * d)
                arc += d
            if best is None or best[0] > FORK_REACH or not FORK_KEEP <= best[3] <= Lq - FORK_KEEP:
                continue
            _, c, k, _ = best
            if math.dist(c, Q[k + 1]) < 0.5:
                k += 1
            if math.dist(c, Q[k]) < 0.5:
                c, k = Q[k], k - 1      # on one of the sibling's points already: nothing to insert
            q = P[-2] if mode == "out" else P[1]
            out.append((i, j, loose, c, k, mode, (loose[0] - q[0], loose[1] - q[1])))
            taken |= {i, j}
            break
    return out


def link_roads(frame, data, ways):
    """Local roads that join each loose ramp end to the nearest point of the network, and to any
    other loose ramp end within reach. The search follows one-way streets only the way traffic
    may go: from the end of an off-ramp it goes with the traffic, and from the start of an
    on-ramp it goes back against it, so the road found carries traffic onto the ramp. It stops
    where it first meets the network, so it never runs on beside a road already built.
    One-way local roads are built one way, in their OpenStreetMap direction.

    A ramp end that reaches neither gets a short way along minor streets to another ramp end
    nearby, as at Calabar Road, or else a stub of about STUB metres of the street it meets, so
    the ramp is kept and the user can build on from it. A group of ramps that only leaves a road
    and comes back to it, with a street at its far end (Ngauranga, Horokiwi Road, Pomare Road),
    gets a stub of that street there. Stubs and minor-street routes are marked "street": they
    are real streets, not links, so the pruning after leaves their loose ends alone."""
    import heapq
    key = pointkey.key
    # how far the searches along the streets reach is a real distance: further on a bigger map
    link_reach, short_route = LINK_REACH * frame.scale, SHORT_ROUTE * frame.scale
    taken = {w.get("osm") for w in ways}
    # short ramp forks the game can't build (see _short_forks): the street at each spur's loose
    # end is moved onto the sibling ramp, so the local road network below meets the sibling there
    forks = _short_forks(ways, key)
    moved = {key(f[2]): f[3] for f in forks}
    # the local road network, as edges between OpenStreetMap points; each edge keeps its piece,
    # and for a one-way road the direction traffic takes along it
    adj, pos, info = {}, {}, {}
    for w in data["elements"]:
        t = w.get("tags", {})
        hw = t.get("highway")
        if hw not in LINK_CLASSES | STREET_CLASSES or "geometry" not in w or road_kind(t) or w["id"] in taken:
            continue
        if flagged(t, "tunnel") or closed_to_cars(t):
            continue
        P = [frame.xz(g) for g in w["geometry"]]
        P = [moved.get(key(p), p) for p in P]
        one = is_oneway(t) and t.get("oneway") not in ("no", "alternating", "reversible")
        # a one-way link road, such as the loop that feeds the Aotea Quay on-ramp, is a ramp
        # itself; other one-way streets are city roads
        kind = ("HighwayRamp" if hw.endswith("_link") else city_piece(t)) if one else "Basic Road"
        for a, b in zip(P, P[1:]):
            ka, kb = key(a), key(b)
            if ka == kb:
                continue
            pos[ka], pos[kb] = a, b
            d = math.hypot(b[0] - a[0], b[1] - a[1])
            e = (min(ka, kb), max(ka, kb))
            info[e] = dict(bridge=flagged(t, "bridge"), kind=kind, lanes=lanes_of(t),
                           rbt=t.get("junction") in ("roundabout", "circular"),
                           minor=hw in STREET_CLASSES, slip=hw.endswith("_link"), osm=w["id"],
                           name=t.get("name"),
                           dirn=None if not one else ((kb, ka) if t.get("oneway") == "-1" else (ka, kb)))
            adj.setdefault(ka, []).append((kb, d, e))
            adj.setdefault(kb, []).append((ka, d, e))
    # now each spur whose street did move is left out, and the sibling gets a point at the T
    tees, drop = {}, set()
    for i, j, loose, c, k, mode, heading in forks:
        if key(c) not in adj:
            continue          # no street there after all: keep the spur
        Q = ways[j]["pts"]
        if Q[k + 1] != c:
            ways[j]["pts"] = Q[:k + 1] + [c] + Q[k + 1:]
        drop.add(i)
        tees[key(c)] = (mode, heading)
        if os.environ.get("NET_DEBUG"):
            P = ways[i]["pts"]
            print(f"    short fork left out: {ways[i]['kind']} {nb.polyline_len(P)[-1]:.0f} m osm {ways[i].get('osm')}"
                  f" ({P[0][0]:.0f},{P[0][1]:.0f})->({P[-1][0]:.0f},{P[-1][1]:.0f}); its street meets"
                  f" osm {ways[j].get('osm')} at ({c[0]:.0f},{c[1]:.0f})")
    # the caller's list is changed in place, as the ramp ends joined below already are
    ways[:] = [w for i, w in enumerate(ways) if i not in drop]
    used = {}
    for w in ways:
        for p in w["pts"]:
            used[key(p)] = used.get(key(p), 0) + 1
    ends = {}      # loose end: "out" where traffic leaves the piece, "in" where it enters, or None
    ramp_end = {}  # the loose ends of ramps and links, each with the direction out of its piece
    for w in ways:
        if w["kind"] == "Basic Road":
            continue
        one = w["kind"] in ONE_WAY_PIECES
        P = w["pts"]
        for p, q, clipped, mode in ((P[0], P[1], w.get("clip_start"), "in"),
                                    (P[-1], P[-2], w.get("clip_end"), "out")):
            if not clipped and used[key(p)] == 1:
                ends[key(p)] = mode if one else None
                if w.get("link"):
                    ramp_end[key(p)] = (p[0] - q[0], p[1] - q[1])
    # the T where a left-out spur's street meets its sibling counts as the spur's loose end,
    # with the spur's own direction, so the street is found from there as it was from the spur
    for k, (mode, heading) in tees.items():
        ends[k], ramp_end[k] = mode, heading

    def with_traffic(e, u, v, mode):
        """Whether going from u to v along e suits a ramp end of this mode: with the traffic
        from the end of an off-ramp, against it from the start of an on-ramp."""
        dirn = info[e]["dirn"]
        return not dirn or not mode or dirn == ((u, v) if mode == "out" else (v, u))

    def search(s, mode, reach, minor):
        dist, prev, heap = {s: 0.0}, {}, [(0.0, s)]
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist.get(u, 1e18) or d > reach:
                continue
            if u != s and (u in used or u in ends):
                continue        # reached the network or another ramp end: go no further
            for v, dd, e in adj[u]:
                if info[e]["minor"] and not minor:
                    continue
                if not with_traffic(e, u, v, mode):
                    continue    # against the traffic on a one-way street
                if d + dd < dist.get(v, 1e18):
                    dist[v], prev[v] = d + dd, (u, e)
                    heapq.heappush(heap, (d + dd, v))
        return dist, prev

    def take(prev, s, v, into):
        while v != s:
            v, e = prev[v]
            into.add(e)

    chosen, street, joined, found = set(), set(), set(), {}
    for s, mode in ends.items():
        if s not in adj:
            continue
        dist, prev = search(s, mode, link_reach, False)
        # every other ramp end reachable along local roads, and the nearest point of the network
        others = [v for v in dist if v != s and dist[v] <= link_reach and v in ends]
        net = [v for v in dist if v != s and dist[v] <= link_reach and v in used and v not in ends]
        found[s] = (dist, prev, others, min(net, key=dist.get) if net else None)
    # an off-ramp ending close to where an on-ramp starts, the two joined only to each other,
    # end at one junction (see below)
    pairs_, paired = [], set()
    for s, (dist, prev, others, net) in found.items():
        if ends[s] != "out" or net or s in paired or s not in ramp_end:
            continue
        for v in sorted(others, key=dist.get):
            if (ends[v] == "in" and v in ramp_end and v not in paired and not found.get(v, (0, 0, 0, None))[3]
                    and math.dist(pos[s], pos[v]) < PAIR_GAP and dist[v] <= short_route):
                pairs_.append((s, v, prev)); paired |= {s, v}
                break
    joined |= paired
    for s, (dist, prev, others, net) in found.items():
        if s in paired:
            continue
        for v in others + ([net] if net else []):
            if v not in paired:
                take(prev, s, v, chosen)
                joined |= {s, v}
    # a ramp end still loose: a short way along minor streets to another ramp end
    routes, blocked = 0, set()
    for s in sorted(ramp_end):
        if s in joined or s not in adj:
            continue
        dist, prev = search(s, ends[s], short_route, True)
        others = [v for v in dist if v != s and v in ends and dist[v] <= short_route]
        if not others:
            continue
        v = min(others, key=dist.get)
        joined |= {s, v}
        routes += 1
        if {ends[s], ends.get(v)} == {"out", "in"} and math.dist(pos[s], pos[v]) < PAIR_GAP:
            pairs_.append((s, v, prev))
        else:
            take(prev, s, v, street)
    # the roads already built, to keep stubs clear of them, and each ramp's group of links
    from scipy.spatial import cKDTree
    near_pts, owner = [], []
    for i, w in enumerate(ways):
        P = np.asarray(w["pts"], float)
        for a, b in zip(P, P[1:]):
            n = max(1, int(math.ceil(np.hypot(*(b - a)) / 4.0)))
            near_pts.extend(a + (b - a) * t for t in np.arange(n) / n)
            owner.extend([i] * n)
        near_pts.append(P[-1]); owner.append(i)
    near_pts = np.asarray(near_pts)
    near = cKDTree(near_pts)
    at_pt = _point_use(ways, key)
    group = {}
    for i, w in enumerate(ways):
        if w.get("link") and i not in group:
            todo, g = [i], {i}
            while todo:
                for q in {key(p) for p in ways[todo.pop()]["pts"]}:
                    for j in at_pt[q]:
                        if ways[j].get("link") and j not in g:
                            g.add(j); todo.append(j)
            for j in g:
                group[j] = g

    def own_links(s):
        return set().union(*[group.get(i, set()) for i in at_pt.get(s, [])])

    def cut(u, v, e, at):
        """The edge from u along e towards v, cut at this distance from u, as a new edge."""
        dd = math.dist(pos[u], pos[v])
        c = (pos[u][0] + at / dd * (pos[v][0] - pos[u][0]), pos[u][1] + at / dd * (pos[v][1] - pos[u][1]))
        kc = key(c)
        pos[kc] = c
        dirn = info[e]["dirn"]
        e2 = (min(u, kc), max(u, kc))
        info[e2] = dict(info[e], dirn=None if not dirn else ((u, kc) if dirn == (u, v) else (kc, u)))
        return e2

    def walk(s, mode, v, e, length):
        """Up to this length of street from s, starting along edge e to v, as (u, v, edge)
        steps, and whether it joins the network or another road being added on the way. It
        follows its street, by its way or its name, through junctions, as traffic may go for a
        ramp end of this mode."""
        busy = chosen | street | blocked
        u, L, steps = s, 0.0, []
        while True:
            dd = math.dist(pos[u], pos[v])
            if L + dd >= length:
                rest = length - L
                if rest <= 1.0 and steps:
                    return steps, False
                if dd - rest <= 1.0:
                    return steps + [(u, v, e)], False
                e2 = cut(u, v, e, rest)
                return steps + [(u, e2[0] if e2[1] == u else e2[1], e2)], False
            steps.append((u, v, e)); L += dd
            if v in used or v in ends or any(x in busy for _, _, x in adj[v]):
                return steps, True
            here = (pos[v][0] - pos[u][0], pos[v][1] - pos[u][1])
            nxt = []
            for w_, _, e2 in adj[v]:
                if e2 == e or e2 in busy or any(e2 == x for _, _, x in steps) or not with_traffic(e2, v, w_, mode):
                    continue
                if info[e2]["bridge"] != info[steps[0][2]]["bridge"]:
                    continue
                turn = _angle(here, (pos[w_][0] - pos[v][0], pos[w_][1] - pos[v][1]))
                if turn > STUB_TURN:
                    continue
                same = info[e2]["osm"] == info[e]["osm"] or bool(info[e]["name"]) and info[e2]["name"] == info[e]["name"]
                nxt.append(((not same, turn, w_), e2))
            if not nxt:
                return steps, False
            (_, _, w_), e = min(nxt)
            u, v = v, w_

    def clear(steps, own):
        """A stub that doesn't join up, cut short where it comes closer than CLEAR to a road
        already built, or closer than OWN_CLEAR to its own ramps, past its first CLEAR_FROM
        metres: beyond that it would only overlap them. It also stops where its street has
        turned more than STUB_BEND from the way the stub set out, as a stub is only there to
        show where the road goes on: Harbour View Road at Melling curves back on itself up the
        hill, and its 60 m stub ended in a hook beside the junction. Also the least distance
        from the stub, past its first few metres, to other roads."""
        L, out, least = 0.0, [], CLEAR
        u0, v0, _ = steps[0] if steps else (None, None, None)
        for u, v, e in steps:
            dd = math.dist(pos[u], pos[v])
            if out and _angle((pos[v0][0] - pos[u0][0], pos[v0][1] - pos[u0][1]),
                              (pos[v][0] - pos[u][0], pos[v][1] - pos[u][1])) > STUB_BEND:
                return out, least
            for t in np.arange(0.0, dd + 1e-9, 2.0):
                if L + t > CLEAR_FROM / 2:
                    p = (pos[u][0] + t / dd * (pos[v][0] - pos[u][0]), pos[u][1] + t / dd * (pos[v][1] - pos[u][1]))
                    idx = near.query_ball_point(p, CLEAR)
                    gaps = np.hypot(*(near_pts[idx] - p).T) if idx else np.zeros(0)
                    mine = np.array([owner[i] in own for i in idx], bool)
                    gap = gaps[~mine].min() if (~mine).any() else CLEAR
                    if L + t > CLEAR_FROM and (gap < CLEAR or (gaps[mine] < OWN_CLEAR).any()):
                        if t > 1.0:
                            e2 = cut(u, v, e, t)
                            out.append((u, e2[0] if e2[1] == u else e2[1], e2))
                        return out, least
                    least = min(least, gap)
            out.append((u, v, e)); L += dd
        return out, least

    def grow(s, mode, heading, slips=True, length=STUB, one_way_ok=False):
        """About this length of street from s, as edges, going the way traffic may for a ramp
        end of this mode. Of the streets at s it takes one that joins up or runs clear of the
        roads already built, then a street rather than another link, then the one that carries
        on straightest from the ramp, then the longest, then the one furthest from other roads.
        Returns the edges and the stub's least distance from other roads."""
        busy = chosen | street | blocked
        best = None
        for v, _, e in adj.get(s, []):
            if e in busy or not with_traffic(e, s, v, mode) or info[e]["slip"] and not slips:
                continue
            steps, joins = walk(s, mode, v, e, length)
            if not joins and not one_way_ok:
                # a stub that joins nothing ends in a dead end, where traffic can turn on a
                # two-way street but not get back along a one-way one: at the Glover Street
                # off-ramp at Ngauranga the stub went in along Glover Street's one-way arm and on
                # to 20 m of two-way street, a pocket that could be entered but not left
                k1 = next((k for k, (_, _, x) in enumerate(steps) if info[x]["dirn"]), len(steps))
                steps = steps[:k1]
            steps, least = clear(steps, own_links(s)) if not joins else (steps, CLEAR)
            L = sum(math.dist(pos[a], pos[b]) for a, b, _ in steps)
            if L < MIN_STUB:
                continue
            d = (pos[v][0] - pos[s][0], pos[v][1] - pos[s][1])
            rank = (info[e]["slip"], not joins and L < length - CLEAR_FROM, round(_angle(heading, d)) if heading else 0,
                    -round(L), -round(least), v)
            if os.environ.get("NET_DEBUG") == "2":
                print(f"      try ({s[0]:.0f},{s[1]:.0f}) along {info[e]['osm']}: {L:.0f} m, joins {joins}, rank {rank[:5]}")
            if best is None or rank < best[0]:
                best = (rank, [x for _, _, x in steps], least, joins)
        return (best[1], best[2], best[3]) if best else ([], 0.0, False)

    def two_way(edges, joins):
        """A stub that ends loose is built as a two-way Basic Road, whatever its street is. Built
        one-way it was a trap or a source in the game: the one-way end of Glover Street at
        Ngauranga could be driven into but not out of, as a one-way piece can't turn round at
        a dead end. It is only there to build on from, so the real street's direction can wait."""
        if joins:
            return
        for e in edges:
            # stub_of keeps the piece the stub had, so lines() still breaks the line where the
            # piece used to change and nowhere else, and its nodes (and so its heights) stay
            # where they were. It holds the old piece alone: with the OSM
            # way too it would also break the stub where one way meets the next
            info[e] = dict(info[e], kind="Basic Road", dirn=None, lanes=None, rbt=False,
                           stub_of=info[e]["kind"])

    def describe(why, s, edges):
        """With NET_DEBUG=1 in the environment, list each stub and the ways it follows."""
        if os.environ.get("NET_DEBUG"):
            L = sum(math.dist(pos[a], pos[b]) for a, b in edges)
            ids = sorted({info[e]["osm"] for e in edges})
            print(f"    {why} at ({s[0]:.0f},{s[1]:.0f}): {L:.0f} m of {ids}")

    # An off-ramp ending within PAIR_GAP of where an on-ramp starts, the two joined only to
    # each other along a few metres of street (Pito-One Road at Korokoro) or round a little
    # one-way loop (Caledonia Street at Calabar Road): in the game that is a sharp kink or a
    # hairpin of two pieces on top of each other. Instead both ramps end at one junction
    # between their ends, and the street runs on from there as a two-way road, up the middle
    # of the loop as divided roads are merged, with a stub beyond.
    for s, v, prev in pairs_:
        route = set()
        take(prev, s, v, route)
        blocked |= route
        m = ((pos[s][0] + pos[v][0]) / 2, (pos[s][1] + pos[v][1]) / 2)
        km = key(m)
        apex = max({q for e in route for q in e}, key=lambda q: math.dist(pos[q], m))
        for w in ways:
            if w.get("link") and key(w["pts"][-1]) in (s, v):
                w["pts"] = w["pts"][:-1] + [m]
            if w.get("link") and key(w["pts"][0]) in (s, v):
                w["pts"] = [m] + w["pts"][1:]
        for q in (s, v):
            ends.pop(q, None); used.pop(q, None)
        used[km] = 2
        pos[km] = m
        e = (min(km, apex), max(km, apex))
        info[e] = dict(info[min(route)], kind="Basic Road", dirn=None, lanes=None, rbt=False, bridge=False)
        street.add(e)
        L0 = math.dist(m, pos[apex])
        steps, _, joins = grow(apex, None, (pos[apex][0] - m[0], pos[apex][1] - m[1]), length=max(MIN_STUB, STUB - L0))
        two_way(steps, joins)
        street |= set(steps)
        describe("off- and on-ramp ends joined at one junction, with a street", km, [e] + steps)

    # a ramp end that reaches nothing: a stub of its street
    stubs = 0
    for s in sorted(ramp_end):
        if s in joined:
            continue
        path, _, joins = grow(s, ends[s], ramp_end[s])
        if path:
            two_way(path, joins)
            street |= set(path)
            stubs += 1
            describe("street stub", s, path)

    line_edges = {}   # id of each line made below -> its edges

    def lines():
        """Join the chosen edges into lines, breaking at junctions, where a bridge starts or
        stops, where the piece changes, where one-way traffic would meet head on, and between
        a link and a street."""
        edges = chosen | street
        nbr = {}
        for e in edges:
            nbr.setdefault(e[0], []).append(e); nbr.setdefault(e[1], []).append(e)
        is_street = lambda e: e in street and e not in chosen
        seen, out = set(), []
        for e0 in sorted(edges):
            if e0 in seen:
                continue
            i0 = info[e0]
            st = is_street(e0)
            line, seen_here = list(i0["dirn"] or e0), {e0}
            for side in (0, 1):
                while True:
                    tip = line[-1] if side == 0 else line[0]
                    nxt = [e for e in nbr[tip] if e not in seen_here and e not in seen]
                    if len(nbr[tip]) != 2 or tip in used or not nxt:
                        break
                    e = nxt[0]; ie = info[e]
                    other = e[1] if e[0] == tip else e[0]
                    # a stub made two-way still breaks where its old piece (stub_of) changed,
                    # and only there
                    if (ie["bridge"], ie["kind"], ie["rbt"], is_street(e), ie.get("stub_of", ie["kind"])) != \
                            (i0["bridge"], i0["kind"], i0["rbt"], st, i0.get("stub_of", i0["kind"])):
                        break
                    if i0["dirn"] and ie["dirn"] != ((tip, other) if side == 0 else (other, tip)):
                        break
                    seen_here.add(e)
                    line.append(other) if side == 0 else line.insert(0, other)
            seen |= seen_here
            out.append({"kind": i0["kind"], "pts": [pos[k] for k in line], "bridge": i0["bridge"],
                        "tunnel": False, "clip_start": False, "clip_end": False, "link": not st,
                        "street": st, "oneway": bool(i0["dirn"]), "lanes": i0["lanes"], "rbt": i0["rbt"]})
            line_edges[id(out[-1])] = seen_here
        return out

    # a group of ramps that only leaves a road and comes back to it, with a street at its far
    # end: a stub of that street there, so prune_links doesn't take it out as a pointless loop.
    # Where the group's way back onto the road is a local road added above, rather than a ramp
    # of its own, that local road is left out, and the ramp just ends on its street. At Melling
    # the Harbour View Road slip would otherwise come back into the SH2 signals along Harbour
    # View Road's one-way arm, which merge_pairs then chains onto the Melling Link carriageways
    # and merges them into one road, pulling all four corners of the signals into one node.
    out = lines()
    trial, _ = _drop_loose(ways + out, key)
    apex = back = 0
    for g, meets in _loop_groups(trial, key, frame.scale):
        best = None
        for c in sorted({key(p) for i in g for p in trial[i]["pts"]} - meets):
            # at a loose ramp end, the street goes the way traffic may from that end; at a
            # junction of the group's ramps traffic comes and goes, so either way will do
            mode, heading = (ends[c], ramp_end[c]) if c in ramp_end and c in ends else (None, None)
            path, least, joins = grow(c, mode, heading, slips=False) if c in adj else ([], 0.0, False)
            L = sum(math.dist(pos[a], pos[b]) for a, b in path)
            if path and (best is None or (round(L), round(least)) > best[0]):
                best = ((round(L), round(least)), path, c, joins)
        if best:
            two_way(best[1], best[3])
            street |= set(best[1])
            apex += 1
            describe("street stub at the far end of a loop", best[2], best[1])
            if any(trial[i].get("osm") for i in g):
                for i in g:
                    w = trial[i]
                    if id(w) in line_edges and meets & {key(p) for p in w["pts"]}:
                        chosen -= line_edges[id(w)]
                        back += 1
                        describe("local road back onto the road the ramp left, left out", key(w["pts"][0]),
                                 line_edges[id(w)])
    # a point where only one-way ramps and links meet, all arriving (or all leaving), with no
    # street built to carry on from it or to feed it: traffic would drive into it and stop, or
    # come out of it from nowhere (a reversal, in check_routes). In the default build the main
    # road there is built; a version without that class of road gets a stub of the street, so
    # the point is a junction with a way on or a way in, as a loose ramp end gets one above.
    # Ngauranga's two off-ramps and two on-ramps, Willis Street at the Vivian Street off-ramp and
    # Hutt Road's Petone link are such points
    through, arrive, leave = set(), {}, {}
    for w in ways + out:
        P = w["pts"]
        for k, p in enumerate(P):
            q = key(p)
            if k in (0, len(P) - 1) and w.get("link") and w["kind"] in ONE_WAY_PIECES and not (
                    w.get("clip_start") if k == 0 else w.get("clip_end")):
                (leave if k == 0 else arrive).setdefault(q, []).append(
                    (p[0] - P[1 if k == 0 else -2][0], p[1] - P[1 if k == 0 else -2][1]))
            else:
                through.add(q)
    dead_ones = 0
    # all arrive and all leave: two ramp groups no further apart than PAIR_GAP, one only
    # arriving and the other only leaving (Ngauranga's off-ramps and on-ramps, ten metres apart),
    # meet at one junction, as an off-ramp and an on-ramp do above, so traffic can come off one
    # and on to the other; the street gets a stub from there
    sinks = [c for c in sorted(arrive) if c not in through and c not in leave and len(arrive[c]) >= 2 and c in adj]
    sources = [c for c in sorted(leave) if c not in through and c not in arrive and len(leave[c]) >= 2 and c in pos]
    from_out = {key(q) for w in out for q in w["pts"]}
    for c in sinks:
        close = [v for v in sources if math.dist(pos[c], pos[v]) < PAIR_GAP and v not in from_out]
        if c in from_out or not close:
            continue
        v = min(close, key=lambda v: math.dist(pos[c], pos[v]))
        sources.remove(v)
        for w in ways:
            if w.get("link") and key(w["pts"][0]) == v:
                w["pts"] = [pos[c]] + w["pts"][1:]
        leave[c], arrive[c] = leave.pop(v), arrive[c]
        heading = (sum(h[0] for h in arrive[c]), sum(h[1] for h in arrive[c]))
        path, _, joins = grow(c, None, heading, slips=False, one_way_ok=True)
        if path:
            two_way(path, joins)
            street |= set(path)
            dead_ones += 1
            describe("off- and on-ramps ending close together joined at one junction, with a street", c, path)
    for c in sorted(set(arrive) | set(leave)):
        if c in through or bool(arrive.get(c)) == bool(leave.get(c)) or c not in adj:
            continue
        hs = arrive.get(c) or leave.get(c)
        if len(hs) < 2:
            continue
        heading = (sum(h[0] for h in hs), sum(h[1] for h in hs))
        # (a stub along a one-way street is fine here: it is built two-way, from the point
        # itself, which has no street of its own)
        path, _, joins = grow(c, "out" if arrive.get(c) else "in", heading, slips=False, one_way_ok=True)
        if path:
            two_way(path, joins)
            street |= set(path)
            dead_ones += 1
            describe("street stub where ramps all arrive or all leave", c, path)
    # a ramp end where the only other road is one that turns straight back beside it: the
    # Grenada Drive off-ramp at Westchester Drive runs east to its end and the local road found
    # from there runs back west along Grenada Drive to the next ramps, and the Johnsonville Road
    # link at Ngauranga meets its other carriageway at their tip. Two pieces folding over each
    # other at a node is a hairpin the game can't draw. The real street carries on there, and
    # the versions that build it are clean there, so it gets a stub on the way the ramp was
    # going, and the node is a junction.
    folds = 0
    ends_at, inner = {}, set()
    for w in ways + lines():
        P = w["pts"]
        for k, p in enumerate(P):
            q = key(p)
            if k not in (0, len(P) - 1) or (w.get("clip_start") if k == 0 else w.get("clip_end")):
                inner.add(q)
                continue
            R = P if k == 0 else P[::-1]
            far = next((r for r in R[1:] if math.dist(r, p) >= FOLD_LOOK * frame.scale), R[-1])
            ends_at.setdefault(q, []).append(((far[0] - p[0], far[1] - p[1]), w))
    for c in sorted(ends_at):
        es = ends_at[c]
        if c in inner or len(es) != 2 or c not in adj or not any(w.get("link") for _, w in es):
            continue
        (d1, _), (d2, _) = es
        if _angle(d1, d2) > FOLD_ANGLE:
            continue
        n1, n2 = math.hypot(*d1) or 1.0, math.hypot(*d2) or 1.0
        heading = (-(d1[0] / n1 + d2[0] / n2), -(d1[1] / n1 + d2[1] / n2))
        path, _, joins = grow(c, None, heading, slips=False)
        if not path or not joins and sum(math.dist(pos[x], pos[y]) for x, y in path) < STUB - CLEAR_FROM:
            # none, or cut short by other roads close by: at Kaiwharawhara the 20 m left of
            # Aotea Quay's street ended under the motorway viaduct, a gap where the real roads join
            continue
        v = path[0][1] if path[0][0] == c else path[0][0]
        if _angle(heading, (pos[v][0] - pos[c][0], pos[v][1] - pos[c][1])) > FOLD_ON:
            continue          # its street turns off sideways: a stub would fold or kink as badly
        two_way(path, joins)
        street |= set(path)
        folds += 1
        describe("street stub where a ramp folds back on the only road it meets", c, path)
    if apex or dead_ones or folds:
        out = lines()
    L = sum(nb.polyline_len(w["pts"])[-1] for w in out)
    one = sum(1 for w in out if w["oneway"])
    print(f"  local roads at interchanges: {len(out)} pieces ({one} one-way), {L:.0f} m, for {len(ends)} ramp ends;"
          f" {routes} short way(s) along minor streets between ramp ends ({len(pairs_)} made one junction),"
          f" {stubs + apex + dead_ones + folds} street stub(s) ({apex} at the far end of a loop, {dead_ones} where ramps all arrive or all leave,"
          f" {folds} where a ramp folds back, {back} way(s) back left out)")
    return out


LOOP_REACH = 800.0   # how far along a road to look for the other end of a ramp that leaves it
                     # (real metres: a lay-by's length; times the map's scale in the game)
SHORT_STUB = 30.0    # a piece shorter than this that leads nowhere is left out


def _debug_dropped(why, ws):
    """With NET_DEBUG=1 in the environment, list the pieces prune_links and prune_stubs drop."""
    if os.environ.get("NET_DEBUG"):
        for w in ws:
            p, q = w["pts"][0], w["pts"][-1]
            print(f"    dropped ({why}): {w['kind']} {nb.polyline_len(w['pts'])[-1]:.0f} m "
                  f"({p[0]:.0f},{p[1]:.0f})->({q[0]:.0f},{q[1]:.0f}) osm {w.get('osm')}")


UNHOOK = 20.0   # how far from a ramp's join with its street stub to look for a hook


def _cross_at(p1, p2, q1, q2):
    """Where segments p1-p2 and q1-q2 cross, strictly inside both, or None."""
    d = (p2[0] - p1[0]) * (q2[1] - q1[1]) - (p2[1] - p1[1]) * (q2[0] - q1[0])
    if abs(d) < 1e-12:
        return None
    t = ((q1[0] - p1[0]) * (q2[1] - q1[1]) - (q1[1] - p1[1]) * (q2[0] - q1[0])) / d
    u = ((q1[0] - p1[0]) * (p2[1] - p1[1]) - (q1[1] - p1[1]) * (p2[0] - p1[0])) / d
    if 1e-6 < t < 1 - 1e-6 and 1e-6 < u < 1 - 1e-6:
        return (p1[0] + t * (p2[0] - p1[0]), p1[1] + t * (p2[1] - p1[1]))
    return None


def unhook(ways):
    """separate() moves a ramp and its street stub as one line where nothing else meets them,
    and where the street turns sharply off the ramp's end, pushing the line sideways can fold
    the corner into a little loop, a hairpin a few metres across: at Ngauranga the Glover
    Street link came out with a 173 degree zig-zag where it meets its stub. Where the two lines
    cross each other within UNHOOK metres of their join, both are cut at the crossing, so the
    ramp ends there and the street starts there. Where they cross more than once, a double
    hook, the cut is at the crossing furthest from the join, so every loop goes: cutting only
    the nearest once left the stub crossing its own ramp 1.2 m from the new join, and
    fix_crossings then lifted 170 m of the two onto a bridge over each other."""
    key = pointkey.key
    at = {}
    for i, w in enumerate(ways):
        at.setdefault(key(w["pts"][0]), []).append((i, False))
        at.setdefault(key(w["pts"][-1]), []).append((i, True))
    fixed = 0
    for es in at.values():
        if len(es) != 2 or es[0][0] == es[1][0] or not any(ways[i].get("street") for i, _ in es):
            continue
        # each line as points running away from the join
        (i, ri), (j, rj) = es
        A = ways[i]["pts"][::-1] if ri else list(ways[i]["pts"])
        B = ways[j]["pts"][::-1] if rj else list(ways[j]["pts"])
        hit, la = None, 0.0
        for a in range(len(A) - 1):
            lb = 0.0
            for b in range(len(B) - 1):
                x = _cross_at(A[a], A[a + 1], B[b], B[b + 1]) if a or b else None
                if x:
                    # how far the crossing is from the join, along both lines
                    far = la + math.dist(A[a], x) + lb + math.dist(B[b], x)
                    if hit is None or far > hit[3]:
                        hit = (a, b, x, far)
                lb += math.dist(B[b], B[b + 1])
                if lb > UNHOOK:
                    break
            la += math.dist(A[a], A[a + 1])
            if la > UNHOOK:
                break
        if hit:
            a, b, x, _ = hit
            A, B = [x] + A[a + 1:], [x] + B[b + 1:]
            ways[i]["pts"] = A[::-1] if ri else A
            ways[j]["pts"] = B[::-1] if rj else B
            fixed += 1
    if fixed:
        print(f"  {fixed} hook(s) where a ramp meets its street stub cut out")
    return ways


def _point_use(ways, key):
    used = {}
    for i, w in enumerate(ways):
        for p in {key(p) for p in w["pts"]}:
            used.setdefault(p, []).append(i)
    return used


def _drop_loose(ways, key, debug=False):
    """The ways without any ramp or link that has an end meeting nothing, repeated so a chain
    of them goes, and how many pieces went."""
    ways, dead = list(ways), 0
    while True:
        used = _point_use(ways, key)
        drop = set()
        for i, w in enumerate(ways):
            if not w.get("link"):
                continue
            for p, clipped in ((w["pts"][0], w.get("clip_start")), (w["pts"][-1], w.get("clip_end"))):
                if not clipped and len(used[key(p)]) == 1:
                    drop.add(i)
        if not drop:
            return ways, dead
        dead += len(drop)
        if debug:
            _debug_dropped("loose end", [ways[i] for i in drop])
        ways = [w for i, w in enumerate(ways) if i not in drop]


def _loop_groups(ways, key, scale=1.0):
    """Groups of links that touch one another and meet the rest of the network only along one
    stretch of one road, as a detour off it and back, or meet it only once. Each comes with the
    points where it meets other roads. scale is the map's, for LOOP_REACH."""
    used = _point_use(ways, key)
    links = [i for i, w in enumerate(ways) if w.get("link")]
    group = {i: i for i in links}
    def find(i):
        while group[i] != i:
            group[i] = group[group[i]]; i = group[i]
        return i
    for q, at in used.items():
        ls = [i for i in at if ways[i].get("link")]
        for j in ls[1:]:
            group[find(j)] = find(ls[0])
    members = {}
    for i in links:
        members.setdefault(find(i), set()).add(i)
    out = []
    for g in members.values():
        # a group cut at the map edge leads off the map, an outside connection, not a detour:
        # on the 1.5x map the SH2-to-SH1 link at Ngauranga runs off the north edge, met the
        # network only once and went, leaving SH2's carriageway a dead end (6 December 2026)
        if any(ways[i].get("clip_start") or ways[i].get("clip_end") for i in g):
            continue
        meets = {q for i in g for q in {key(p) for p in ways[i]["pts"]}
                 if any(not ways[j].get("link") for j in used[q])}
        if len(meets) >= 2:
            # all on one stretch of one road, and no shorter than that stretch: a detour off
            # the road and back, not a short cut between two parts of it
            span = _one_stretch(ways, used, g, meets, key, LOOP_REACH * scale)
            if span is None or sum(nb.polyline_len(ways[i]["pts"])[-1] for i in g) < span:
                continue
        out.append((g, meets))
    return out


END_REACH = 150.0    # a main road's loose end is joined to the network along one street this long or less
                     # (real metres, like RING_REACH; times the map's scale in the game),
END_STUB = 60.0      # or else gets a stub of the street it runs into, about this long
END_SNAP = 10.0      # an end that shares no point with a street is joined to one this close


def end_stubs(frame, data, ways):
    """Streets beyond the loose ends of the main roads, for a version of the map that leaves out
    the classes of road they run into (--end-stubs). OpenStreetMap often changes a road's class
    partway along: Marine Parade is tertiary as far as Inglis Street and residential beyond, so a
    version with the tertiary roads but not the residential ones stopped it dead there, and a
    version without the tertiary roads stops the secondary roads that carry on as tertiary ones.
    A main road (one-way or two-way) whose end meets nothing else built follows the
    street it runs into, by its way or its name, then straightest: where that street reaches the
    network within END_REACH metres the whole of it is built, so the road joins up; otherwise a
    stub of about END_STUB metres is, cut short where it would run beside a road already built,
    as link_roads does for ramps. Only two-way streets on the ground are followed, and an end that
    stops within END_SNAP metres of one without sharing a point is joined to it. The streets
    are marked "street", so the pruning after leaves their loose ends alone."""
    from scipy.spatial import cKDTree
    key = pointkey.key
    taken = {w.get("osm") for w in ways}
    names = {w["id"]: w.get("tags", {}).get("name") for w in data["elements"] if w["id"] in taken}
    adj, pos = {}, {}
    for w in data["elements"]:
        t = w.get("tags", {})
        if (t.get("highway") not in DRIVE_CLASSES or "geometry" not in w or road_kind(t) or w["id"] in taken
                or t.get("area") == "yes" or flagged(t, "tunnel") or flagged(t, "bridge") or closed_to_cars(t)
                or is_oneway(t) and t.get("oneway") not in ("no", "alternating", "reversible")):
            continue
        P = [frame.xz(g) for g in w["geometry"]]
        for a, b in zip(P, P[1:]):
            ka, kb = key(a), key(b)
            if ka != kb:
                pos[ka], pos[kb] = a, b
                adj.setdefault(ka, []).append((kb, w["id"], t.get("name")))
                adj.setdefault(kb, []).append((ka, w["id"], t.get("name")))
    used = _point_use(ways, key)
    near_pts, owner = [], []
    for i, w in enumerate(ways):
        P = np.asarray(w["pts"], float)
        for a, b in zip(P, P[1:]):
            n = max(1, int(math.ceil(np.hypot(*(b - a)) / 4.0)))
            near_pts.extend(a + (b - a) * t for t in np.arange(n) / n)
            owner.extend([i] * n)
        near_pts.append(P[-1]); owner.append(i)
    near_pts = np.asarray(near_pts)
    near = cKDTree(near_pts)
    made = set()

    def walk(s, v, osm, name):
        """The street from s, first to v, as points, until it reaches the network (joined) or
        runs END_REACH metres or out of street."""
        path, L, u = [s], 0.0, s
        while True:
            L += math.dist(pos[u], pos[v]); path.append(v)
            if v in used or v in made:
                return path, L, True
            if L >= END_REACH * frame.scale:
                return path, L, False
            here = (pos[v][0] - pos[u][0], pos[v][1] - pos[u][1])
            nxt = []
            for x, o, nm in adj[v]:
                if x in path:
                    continue
                turn = _angle(here, (pos[x][0] - pos[v][0], pos[x][1] - pos[v][1]))
                if turn <= STUB_TURN:
                    nxt.append((not (o == osm or name and nm == name), turn, x, o, nm))
            if not nxt:
                return path, L, False
            _, _, x, osm, name = min(nxt)
            u, v = v, x

    def cut(path, own):
        """The first END_STUB metres of a stub that doesn't join up, cut short where it comes
        closer than CLEAR to another road past its first CLEAR_FROM metres (or closer than
        OWN_CLEAR to its own), or turns more than STUB_BEND from the way it set out."""
        P = [pos[k] for k in path]
        out, L = [P[0]], 0.0
        # the way it sets out, over its first CLEAR_FROM metres, so a short first step of a few
        # metres into a corner doesn't count as the street's direction
        far = next((q for q in P[1:] if math.dist(q, P[0]) >= CLEAR_FROM), P[-1])
        d0 = (far[0] - P[0][0], far[1] - P[0][1])
        for a, b in zip(P, P[1:]):
            dd = math.dist(a, b)
            if len(out) > 1 and _angle(d0, (b[0] - a[0], b[1] - a[1])) > STUB_BEND:
                return out
            for t in np.arange(0.0, dd + 1e-9, 2.0):
                p = (a[0] + t / dd * (b[0] - a[0]), a[1] + t / dd * (b[1] - a[1]))
                if L + t > CLEAR_FROM:
                    idx = near.query_ball_point(p, CLEAR)
                    if any(owner[j] != own or math.dist(near_pts[j], p) < OWN_CLEAR for j in idx):
                        return out + [p] if t > 1.0 else out
                if L + t >= END_STUB:
                    return out + [p]
            out.append(b); L += dd
        return out

    order = {k: n for n, k in enumerate(adj)}
    first, added = list(adj), []
    tree = cKDTree(np.array([pos[k] for k in first], float)) if first else None

    def nearest_street_point(p):
        """The street point nearest p, as min(adj, key=distance) gives it (the first in adj's order
        on a tie), found with a tree over adj's points and a plain look at those added since."""
        if not adj:
            return None
        cands = []
        if tree is not None:
            d0, _ = tree.query(p)
            cands = [first[j] for j in tree.query_ball_point(p, d0 + 1e-6)]
        cands += added
        return min(cands, key=lambda k: (math.dist(pos[k], p), order.get(k, len(order))))

    out, joins, stubs = [], 0, 0
    for i, w in enumerate(ways):
        if (not w.get("osm") or w.get("link") or w["kind"] not in CITY
                or key(w["pts"][0]) == key(w["pts"][-1])):     # a closed ring meets itself
            continue
        P = w["pts"]
        for p, q, clipped in ((P[0], P[1], w.get("clip_start")), (P[-1], P[-2], w.get("clip_end"))):
            s = key(p)
            if clipped or len(used.get(s, ())) != 1 or s in made:
                continue
            if s not in adj:
                # OpenStreetMap sometimes leaves a road's end a few metres short of the street it
                # meets, without a shared point (McLintock Street in Johnsonville, Marine Parade at
                # Inglis Street): a short join to that street's nearest point
                snap = nearest_street_point(p)
                if snap is None or math.dist(pos[snap], p) > END_SNAP or snap in used:
                    continue
                pos[s] = p
                adj[s] = [(snap, None, None)]
                added.append(s)
            heading = (p[0] - q[0], p[1] - q[1])
            best = None
            for v, o, nm in adj[s]:
                path, L, joined = walk(s, v, o, nm)
                turn = _angle(heading, (pos[v][0] - pos[s][0], pos[v][1] - pos[s][1]))
                rank = (not joined, not (names.get(w["osm"]) and nm == names.get(w["osm"])), round(turn), -L)
                if best is None or rank < best[0]:
                    best = (rank, path, joined)
            if best is None:
                continue
            _, path, joined = best
            pts = [pos[k] for k in path] if joined else cut(path, i)
            if len(pts) < 2 or nb.polyline_len(pts)[-1] < MIN_STUB:
                if os.environ.get("NET_DEBUG"):
                    print(f"    main road end at ({p[0]:.0f},{p[1]:.0f}), osm {w['osm']}: its street is too "
                          f"close to other roads for a stub")
                continue
            made.update(key(x) for x in pts)
            joins += joined; stubs += not joined
            out.append({"kind": "Basic Road", "pts": pts, "bridge": False, "tunnel": False, "clip_start": False,
                        "clip_end": False, "link": False, "street": True, "oneway": False, "lanes": None,
                        "rbt": False})
            if os.environ.get("NET_DEBUG"):
                print(f"    main road end at ({p[0]:.0f},{p[1]:.0f}), osm {w['osm']}: "
                      f"{'joined up by' if joined else 'stub of'} {nb.polyline_len(pts)[-1]:.0f} m of street")
    L = sum(nb.polyline_len(w["pts"])[-1] for w in out)
    print(f"  loose ends of main roads: {joins} joined to the network along their street, {stubs} given a stub; "
          f"{L:.0f} m of street")
    return out


RING_ARMS = 3        # a roundabout with fewer roads than this built on it gets its other side streets
RING_REACH = 250.0   # a side street that reaches the network within this (real metres) is built whole,
RING_STUB = 60.0     # or else a stub of about this much of it, from the ring
RING_NEAR = 12.0     # close to the ring, a stub stops where it comes this close to another road
RING_EXIT = 60.0     # a side street running through another ring leaves it this close to straight on
RING_TURN = 60.0     # and follows its street through a junction turning at most this much, in degrees
TWIN_MEET = 150.0    # a side street that meets another's stubbed street within this of the ring,
TWIN_APART = 40.0    # never further than this from it on the way, is the other carriageway of
                     # that street, and gets no stub (real metres)
ARM_APART = 35.0     # roads leaving a ring closer together than this, in degrees, count as one arm,
ARM_LOOK = 40.0      # taken this far beyond the ring (real metres)


def _twins(path, along, other, pos, scale, C, edge):
    """Whether the street walked as path (point keys; along gives each one's distance from the
    ring) is the other carriageway of the one walked as other ({point key: distance}): the two
    meet within TWIN_MEET of the ring along both, and up to there path never strays more than
    TWIN_APART from other, once it is clear of the ring (centre C, radius edge): a divided street's
    carriageways can meet a big ring further apart than that."""
    shared = [q for q in path if q in other and max(along[q], other[q]) <= TWIN_MEET * scale]
    if not shared:
        return False
    meet = shared[0]
    mine = [pos[q] for q in path[:path.index(meet) + 1]]
    theirs = sorted((d, q) for q, d in other.items() if d <= other[meet])
    T = [pos[q] for _, q in theirs]
    pts = []
    for a, b in zip(T, T[1:]):
        n = max(1, int(math.dist(a, b) // 2.0))
        pts += [(a[0] + (b[0] - a[0]) * t / n, a[1] + (b[1] - a[1]) * t / n) for t in range(n)]
    pts.append(T[-1])
    return all(min(math.dist(p, q) for q in pts) <= TWIN_APART * scale for p in mine if math.dist(p, C) > edge)


def ring_arms(frame, data, ways):
    """Side streets for roundabouts with fewer than RING_ARMS roads built on them. A roundabout
    whose side streets aren't main roads, like the Knights Road ones in Lower Hutt or High
    Street's at Kings Crescent, was built with two roads on it and nothing else, so in the game
    it looked like a ring on a straight road. And a main road that ends at a roundabout of a
    smaller class, like Newlands Road at the Bracken Road roundabout in Johnsonville, stopped
    dead in grass short of it. Now such a ring is built, or the rest of it where only part is
    (roundabout.py redraws it), and each of its real side streets that isn't built gets built
    along its street, by its way or its name and then straightest: whole where it reaches the
    network within RING_REACH metres, as Bloomfield Terrace does from the Waterloo Road
    roundabout to the Knights Road one, and otherwise as a stub of about RING_STUB metres to
    build on from, cut short where it would run beside another road or bend more than STUB_BEND.
    A side street that comes back to the same ring (one carriageway of a divided street running
    into the other) is left out, so a divided side street gets one stub; so is one whose street
    meets a stubbed street close by, beside it all the way (_twins): the other carriageway of a
    divided street whose halves join a little way out. Each starts on the
    ring at the angle where it will cross the redrawn circle (attach). Rings that are counted
    as having RING_ARMS arms or more by the way their roads leave them are left alone. The
    streets are two-way Basic Roads marked "street", as link_roads' stubs are, so the pruning
    after leaves their loose ends alone."""
    from scipy.spatial import cKDTree
    key = pointkey.key
    reach, stub_len = RING_REACH * frame.scale, RING_STUB * frame.scale
    taken = {w.get("osm") for w in ways}
    # OpenStreetMap's rings, from the ways tagged as roundabouts, joined end to end
    rings_osm, end_at = [], {}
    by_id = {}
    for w in data["elements"]:
        t = w.get("tags", {})
        if (t.get("highway") in DRIVE_CLASSES and t.get("junction") in ("roundabout", "circular")
                and "geometry" in w and t.get("area") != "yes" and not closed_to_cars(t) and not road_kind(t)):
            by_id[w["id"]] = w
            P = [frame.xz(g) for g in w["geometry"]]
            for p in (P[0], P[-1]):
                end_at.setdefault(key(p), []).append(w["id"])
    seen = set()
    for i in by_id:
        if i in seen:
            continue
        g, todo = set(), [i]
        while todo:
            j = todo.pop()
            if j in g:
                continue
            g.add(j)
            P = [frame.xz(q) for q in by_id[j]["geometry"]]
            for p in (P[0], P[-1]):
                todo += end_at.get(key(p), [])
        seen |= g
        rings_osm.append(sorted(g))
    # each ring's points, and its centre
    ring_of, centre = {}, {}
    for n, g in enumerate(rings_osm):
        P = [frame.xz(q) for j in g for q in by_id[j]["geometry"]]
        centre[n] = (sum(p[0] for p in P) / len(P), sum(p[1] for p in P) / len(P))
        for p in P:
            ring_of[key(p)] = n
    # the local streets, as edges between OpenStreetMap points, each way both ways round. Other
    # rings are streets too, so a side street can run on through a mini-roundabout, as Bloomfield
    # Terrace does on its way from Knights Road to Waterloo Road
    adj, pos = {}, {}
    for w in data["elements"]:
        t = w.get("tags", {})
        if (t.get("highway") not in DRIVE_CLASSES or "geometry" not in w or w["id"] in taken
                or road_kind(t) or t.get("area") == "yes" or flagged(t, "tunnel") or flagged(t, "bridge")
                or closed_to_cars(t)):
            continue
        P = [frame.xz(g) for g in w["geometry"]]
        for a, b in zip(P, P[1:]):
            ka, kb = key(a), key(b)
            if ka != kb:
                pos[ka], pos[kb] = a, b
                adj.setdefault(ka, []).append((kb, w["id"], t.get("name")))
                adj.setdefault(kb, []).append((ka, w["id"], t.get("name")))
    used = _point_use(ways, key)
    near_pts, owner = [], []
    for i, w in enumerate(ways):
        P = np.asarray(w["pts"], float)
        for a, b in zip(P, P[1:]):
            n = max(1, int(math.ceil(np.hypot(*(b - a)) / 4.0)))
            near_pts.extend(a + (b - a) * t for t in np.arange(n) / n)
            owner.extend([i] * n)
        near_pts.append(P[-1]); owner.append(i)
    near_pts = np.asarray(near_pts)
    near = cKDTree(near_pts)
    made, stub_at = set(), {}

    def walk(s, v, osm, name, stop):
        """The street from s, first to v, as point keys, until it reaches the network, a street
        added here or a point of stop (joined, with the point reached), or runs reach metres or
        out of street. Through another ring it goes round to the first street that leaves within
        RING_EXIT degrees of the way it came in."""
        path, L, u = [s], 0.0, s
        heading = None
        while True:
            L += math.dist(pos[u], pos[v]); path.append(v)
            if v in used or v in made or v in stop:
                return path, L, v
            if L >= reach:
                return path, L, None
            here = (pos[v][0] - pos[u][0], pos[v][1] - pos[u][1])
            on_ring = osm in by_id
            if not on_ring:
                heading = here
            nxt = []
            for x, o, nm in adj[v]:
                if x in path:
                    continue
                d = (pos[x][0] - pos[v][0], pos[x][1] - pos[v][1])
                if on_ring and o in by_id:
                    nxt.append((1, _angle(here, d), x, o, nm))          # on round the ring
                elif on_ring:
                    if _angle(heading, d) <= RING_EXIT:
                        nxt.append((0, _angle(heading, d), x, o, nm))   # out of it
                elif _angle(here, d) <= RING_TURN:
                    nxt.append((not (o == osm or name and nm == name), _angle(here, d), x, o, nm))
            if not nxt:
                return path, L, None
            _, _, x, osm, name = min(nxt)
            u, v = v, x

    def points(path):
        """The path's points, with each run through another ring (one that isn't built) taken
        straight through that ring's centre, as roundabout.py would make a ring serving only
        the street."""
        loose = lambda q: q not in used and q not in made
        P, k = [], 0
        while k < len(path):
            g = ring_of.get(path[k])
            if g is None or k == 0 or not loose(path[k]):
                P.append(pos[path[k]]); k += 1
                continue
            while k < len(path) and ring_of.get(path[k]) == g and loose(path[k]):
                k += 1
            P.append(centre[g])
        return P

    def cut(P, ring, legs, C, r0):
        """The first stub_len metres of a stub that doesn't join up. The ring's edge is taken
        where roundabout.py will redraw it, at roundabout.MIN_RADIUS or more. Within CLEAR_FROM
        of that edge the stub stops where it comes within RING_NEAR of another road (other than
        the ring, or its own roads just at its edge); beyond, within CLEAR, as end_stubs' do. Past
        the edge it also stops where it turns more than STUB_BEND from the way it leaves the edge,
        so the part of it the game builds is straight, or nearly."""
        edge = max(r0, roundabout.MIN_RADIUS)
        out, L = [P[0]], 0.0
        start = next((q for q in P if math.dist(q, C) >= edge), P[-1])
        far = next((q for q in P if math.dist(q, C) >= edge and math.dist(q, start) >= CLEAR_FROM), P[-1])
        d0 = (far[0] - start[0], far[1] - start[1])
        for a, b in zip(P, P[1:]):
            dd = math.dist(a, b)
            if math.dist(a, C) >= edge and math.hypot(*d0) > 0 and _angle(d0, (b[0] - a[0], b[1] - a[1])) > STUB_BEND:
                return out
            for t in np.arange(0.0, dd + 1e-9, 2.0):
                p = (a[0] + t / dd * (b[0] - a[0]), a[1] + t / dd * (b[1] - a[1]))
                r = math.dist(p, C)
                gap = CLEAR if r > edge + CLEAR_FROM else RING_NEAR
                own = ring | legs if r <= edge + RING_NEAR else ring
                if r > edge:
                    if any(owner[j] not in own for j in near.query_ball_point(p, gap)):
                        return out + [p] if t > 1.0 else out
                if L + t >= stub_len:
                    return out + [p]
            out.append(b); L += dd
        return out

    def beside(P, own, C, r0):
        """Whether a street built whole to the network comes within RING_NEAR of another road
        on its way, away from its ring and from the far end where it joins."""
        edge = max(r0, roundabout.MIN_RADIUS) + RING_NEAR
        total = nb.polyline_len(P)[-1]
        L = 0.0
        for a, b in zip(P, P[1:]):
            dd = math.dist(a, b)
            for t in np.arange(0.0, dd + 1e-9, 2.0):
                p = (a[0] + t / dd * (b[0] - a[0]), a[1] + t / dd * (b[1] - a[1]))
                if math.dist(p, C) > edge and L + t < total - CLEAR_FROM:
                    if any(owner[j] not in own for j in near.query_ball_point(p, RING_NEAR)):
                        return True
            L += dd
        return False

    def attach(P, ring_pts, C, r0):
        """The street P re-hung on the ring as roundabout.py will redraw it. A street leaves a
        small real ring from wherever it touches it, and roundabout.py moves that end out onto
        the bigger circle at the same angle, which can leave the street running off along the
        circle's edge (Bunny Street at Knights Road). So it starts instead at the ring's point
        nearest in angle to where it is RING_NEAR beyond the redrawn circle, and runs straight
        out from the circle to there."""
        edge = max(r0, roundabout.MIN_RADIUS) + RING_NEAR
        i = next((i for i, q in enumerate(P) if math.dist(q, C) >= edge), None)
        if not i:
            return P
        a, b = P[i - 1], P[i]
        lo, hi = 0.0, 1.0
        for _ in range(30):
            m = (lo + hi) / 2
            q = (a[0] + m * (b[0] - a[0]), a[1] + m * (b[1] - a[1]))
            lo, hi = (lo, m) if math.dist(q, C) >= edge else (m, hi)
        X = (a[0] + hi * (b[0] - a[0]), a[1] + hi * (b[1] - a[1]))
        ax = math.atan2(X[1] - C[1], X[0] - C[0])
        R = min(ring_pts, key=lambda q: abs((math.atan2(q[1] - C[1], q[0] - C[0]) - ax + math.pi) % (2 * math.pi) - math.pi))
        rest = P[i:] if math.dist(X, P[i]) > 1.0 else P[i + 1:]
        return [R, X] + rest

    out, rings_added, arms_ring, joined_n, stub_n, L_all = [], 0, 0, 0, 0, 0.0
    for g in rings_osm:
        geo = {j: [frame.xz(q) for q in by_id[j]["geometry"]] for j in g}
        K = {key(p) for P in geo.values() for p in P}
        pts = [p for P in geo.values() for p in P]
        C = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
        rr = [math.dist(p, C) for p in pts]
        r0 = sum(rr) / len(rr)
        if r0 >= roundabout.DOT_RADIUS * frame.scale and (sum((v - r0) ** 2 for v in rr) / len(rr)) ** 0.5 > roundabout.ROUND * r0:
            continue                     # not round: roundabout.py keeps it as drawn, a loop of road
        own = {i for k in K for i in used.get(k, ()) if ways[i].get("rbt")}
        legs_at = {i for k in K for i in used.get(k, ()) if not ways[i].get("rbt")}
        if not legs_at or r0 > roundabout.MAX_RADIUS * frame.scale:
            continue                     # no road built meets it, or a big loop kept as drawn
        # a ring of a class that isn't built, met by one that is, is built, if it is wholly on the
        # map; so is the rest of a ring only partly built (link_roads built half the Bracken Road
        # one, from a ramp end, and roundabout.py couldn't make a circle of half a ring)
        if any(abs(c) > nb.EDGE for p in pts for c in p):
            continue
        added = []
        for j in g:
            if all(key(p) in used for p in geo[j]):
                continue
            t = by_id[j]["tags"]
            added.append({"kind": city_piece(t), "pts": geo[j], "bridge": False, "osm": j, "tunnel": False,
                          "layer": 0, "clip_start": False, "clip_end": False, "rbt": True,
                          "lanes": lanes_of(t), "oneway": True, "link": False, "ring_built": True})
        trial = ways + added
        ring_idx = sorted(own) + list(range(len(ways), len(trial)))
        singles, prs = roundabout._legs(trial, roundabout._touch(trial), K, ring_idx)
        # the roads on it, counted by the way they leave it: two roads leaving side by side, as
        # Dudley Street and Daly Street do at Andrews Avenue, are one arm to the eye
        angs = []
        for i, e in singles:
            P = trial[i]["pts"] if e == 0 else trial[i]["pts"][::-1]
            q = next((p for p in P if math.dist(p, C) >= r0 + ARM_LOOK * frame.scale), P[-1])
            angs.append(math.degrees(math.atan2(q[1] - C[1], q[0] - C[0])) % 360)
        angs += [math.degrees(math.atan2(p["Y"][1] - C[1], p["Y"][0] - C[0])) % 360 for p in prs]
        angs.sort()
        arms = sum(1 for k, a in enumerate(angs) if k == 0 or a - angs[k - 1] > ARM_APART)
        if len(angs) > 1 and angs[0] + 360 - angs[-1] <= ARM_APART:
            arms -= 1
        if os.environ.get("NET_DEBUG") == "2":
            print(f"    roundabout at ({C[0]:.0f},{C[1]:.0f}): {len(singles)} road(s) and {len(prs)} pair(s), "
                  f"{arms} arm(s) at {[round(a) for a in angs]}")
        if arms >= RING_ARMS:
            if added:
                out += added; made.update(K); rings_added += 1
            continue
        here, here_idx = [], []
        walked = []          # each stub's street as walked, before it was cut: {point: metres along}
        for s in sorted(K):
            if s not in adj or s in used and set(used[s]) - set(ring_idx):
                continue                 # no side street here, or one already built
            for v, o, nm in adj[s]:
                if v in K:
                    continue
                path, L, hit = walk(s, v, o, nm, K.union(*here))
                if hit is not None and (hit in K or any(hit in h for h in here)):
                    continue             # back to this ring: the other carriageway of a side street
                if hit is not None and beside(points(path), set(ring_idx), C, r0):
                    hit = None           # it would run over another road on its way: a stub instead
                along, run = {}, 0.0
                for k, q in enumerate(path):
                    run += math.dist(pos[path[k - 1]], pos[q]) if k else 0.0
                    along.setdefault(q, run)
                twin = hit is None and any(_twins(path, along, d0, pos, frame.scale, C, max(r0, roundabout.MIN_RADIUS) + RING_NEAR)
                                           for d0 in walked)
                if twin:
                    # the other carriageway of a divided side street, the two meeting a little way
                    # out (Cobham Drive at the Kilbirnie roundabout, Randwick Road at Seaview,
                    # Moorefield Road at Johnsonville): the first one's stub stands for the street.
                    # Two stubs side by side, both two-way, ended a few metres apart, a gap and an
                    # overlap in the check, and put a second junction on the ring; the versions
                    # that build the street have its carriageways merged into one road there
                    if os.environ.get("NET_DEBUG"):
                        print(f"    roundabout at ({C[0]:.0f},{C[1]:.0f}): side street osm {o} left out, "
                              f"the other carriageway of one with a stub")
                    continue
                P = points(path) if hit is not None else cut(points(path), set(ring_idx), legs_at, C, r0)
                P = attach(P, pts, C, r0)
                if len(P) < 2 or math.dist(P[-1], C) < max(r0, roundabout.MIN_RADIUS) + MIN_STUB:
                    if os.environ.get("NET_DEBUG"):
                        print(f"    roundabout at ({C[0]:.0f},{C[1]:.0f}): side street osm {o} left out, "
                              f"too close to other roads for a stub")
                    continue             # nothing left beyond the ring once it is redrawn
                if hit in stub_at and hit not in used:
                    # it ran into another ring's stub of the same street, partway along: that
                    # stub now ends where they meet, so the two don't lie one over the other
                    w = out[stub_at[hit]]
                    k = next(k for k, q in enumerate(w["pts"]) if key(q) == hit)
                    if k >= 1:
                        w["pts"] = w["pts"][:k + 1]
                here.append({key(p) for p in P}); here_idx.append(len(out))
                if hit is None:
                    walked.append(along)
                joined_n += hit is not None; stub_n += hit is None
                L_all += nb.polyline_len(P)[-1]
                out.append({"kind": "Basic Road", "pts": P, "bridge": False, "tunnel": False, "clip_start": False,
                            "clip_end": False, "link": False, "street": True, "oneway": False, "lanes": None,
                            "rbt": False})
                if os.environ.get("NET_DEBUG"):
                    print(f"    roundabout at ({C[0]:.0f},{C[1]:.0f}): side street osm {o} "
                          f"{'built whole' if hit is not None else 'as a stub'}, {nb.polyline_len(P)[-1]:.0f} m")
        if added and (here or len(singles) + len(prs) >= 2):
            out += added
            made.update(K)
            rings_added += 1
        elif added:
            continue                     # nothing more to hang on it: leave the road's end as it was
        if here:
            arms_ring += 1
        for h in here:
            made.update(h)
        for n in here_idx:
            for q in out[n]["pts"]:
                stub_at.setdefault(key(q), n)
    print(f"  roundabouts short of roads: {rings_added} ring(s) of a smaller class built where a main road "
          f"meets them; side streets for {arms_ring} ring(s), {joined_n} built whole to the network and "
          f"{stub_n} as stubs, {L_all:.0f} m")
    return out


def prune_links(ways, scale=1.0):
    """Take out ramps and links that go nowhere. First any with an end that meets nothing,
    repeated so a chain of them goes. Then any group of links that touch one another and meet
    the rest of the network only along one stretch of one road, as a detour off it and back:
    in the game that is a pointless off-and-on loop. OpenStreetMap has such loops where a ramp
    serves a lay-by, like the SH2 one between Melling and Belmont and the one on the
    Johnsonville ramp at Ngauranga. A group that meets the road only once goes too. Where a ramp leads to a street
    that isn't otherwise built, link_roads has already added a stub of that street, which counts
    as another road, so the ramp stays. scale is the map's, for LOOP_REACH."""
    key = pointkey.key
    ways, dead = _drop_loose(ways, key, debug=True)
    groups = _loop_groups(ways, key, scale)
    drop = set()
    for g, _ in groups:
        drop |= g
        _debug_dropped("loop", [ways[i] for i in g])
    ways = [w for i, w in enumerate(ways) if i not in drop]
    print(f"  ramps and links that go nowhere left out: {dead} piece(s) with a loose end, "
          f"{len(groups)} off-and-on loop(s)")
    return ways


FORK_END_GAP = 40.0    # prune_forked_ends(): the two legs of a ramp's forked end meet the road this close together
FORK_END_LEG = 140.0   # ... each this long at most (both times the map's scale)
FORK_END_SLIP = 40.0   # ... and a link that carries one leg on across the road, to its other carriageway, is this long at most


def prune_forked_ends(ways, scale=1.0):
    """Leave out one leg of a ramp that forks just before the road it ends on.

    An off-ramp often splits into a left-turn and a right-turn lane for its last metres, and
    OpenStreetMap draws each as its own link, meeting the road a few car lengths apart (the
    SH1 off-ramp at Hawkestone Street: two legs from one fork, 23 m apart on the street). A
    game junction makes every turn, so the second leg adds nothing but a second junction too
    close to the first: the piece of street between them was cut away whole by the two
    junctions (check_net's short, 28 m at -804,4000 on the 1.5x map), and the game drew its
    kerbs and, on a bridge's reach, its railing across the road. The same for an on-ramp
    whose two legs leave the road close together and meet at one point.

    The leg that a short link carries on from, across to the road's other carriageway (the
    turning lane), goes with that link; with none or both, the longer leg goes."""
    key = pointkey.key
    used = _point_use(ways, key)
    length = lambda w: sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(w["pts"][:-1], w["pts"][1:]))
    plain = lambda w: w.get("link") and not w["bridge"] and not w["tunnel"]

    def leg(i, out):
        """The chain of links from way i away from the fork (out: along its direction), joined
        end to end with nothing else at the joints, to the first point another road is at:
        (ways, that point, length), or None."""
        chain, L = [i], length(ways[i])
        tip = key(ways[i]["pts"][-1] if out else ways[i]["pts"][0])
        while True:
            others = [j for j in used[tip] if j not in chain]
            if any(not ways[j].get("link") for j in others):
                return chain, tip, L
            if len(others) != 1 or not plain(ways[others[0]]) or ways[others[0]]["kind"] != ways[i]["kind"]:
                return None
            j = others[0]
            a, b = key(ways[j]["pts"][0]), key(ways[j]["pts"][-1])
            if (a if out else b) != tip:
                return None
            chain.append(j); L += length(ways[j]); tip = b if out else a

    def slips(chain, tip, out):
        """The short links that carry a leg on from where it meets the road to another road."""
        got = []
        for j in used[tip]:
            w = ways[j]
            if j in chain or not plain(w) or length(w) > FORK_END_SLIP * scale:
                continue
            a, b = key(w["pts"][0]), key(w["pts"][-1])
            far = (b if a == tip else None) if out else (a if b == tip else None)
            if far is not None and any(not ways[k].get("link") for k in used[far] if k != j):
                got.append(j)
        return got

    forks = {}
    for i, w in enumerate(ways):
        if plain(w) and len(w["pts"]) >= 2 and not w.get("clip_start") and not w.get("clip_end"):
            forks.setdefault((key(w["pts"][0]), True), []).append(i)
            forks.setdefault((key(w["pts"][-1]), False), []).append(i)
    drop, places = set(), []
    for (F, out), idx in sorted(forks.items()):
        if len(idx) != 2 or any(not ways[j].get("link") for j in used[F]):
            continue
        legs = [leg(i, out) for i in idx]
        if None in legs or set(legs[0][0]) & set(legs[1][0]):
            continue
        (c1, e1, L1), (c2, e2, L2) = legs
        if e1 == e2 or max(L1, L2) > FORK_END_LEG * scale or math.dist(e1, e2) > FORK_END_GAP * scale:
            continue
        # both on one piece of road
        if not any(not ways[j].get("link") and j in used[e2] for j in used[e1]):
            continue
        s1, s2 = slips(c1, e1, out), slips(c2, e2, out)
        first = (bool(s1), L1) >= (bool(s2), L2) if bool(s1) != bool(s2) else L1 >= L2
        gone = set(c1) | set(s1) if first else set(c2) | set(s2)
        if gone & drop:
            continue
        drop |= gone
        e = e1 if first else e2
        places.append((e[0], e[1], math.dist(e1, e2)))
    if places:
        _debug_dropped("forked end", [ways[i] for i in sorted(drop)])
        print(f"  ramps forking just before the road they end on: one leg of {len(places)} left out ("
              + "; ".join(f"({x:.0f},{z:.0f}) {d:.0f} m from the other" for x, z, d in places) + ")")
    return [w for i, w in enumerate(ways) if i not in drop]


MOTORWAY_PIECES = {"Four Lane Highway", "Highway", "Two Lane Highway", "Asymmetric Highway"}


def _same_family(a, b):
    return a == b or (a in MOTORWAY_PIECES and b in MOTORWAY_PIECES)


def _one_stretch(ways, used, group, meets, key, reach=LOOP_REACH):
    """If all the points where a group of links meets other roads lie along one road, within
    reach (LOOP_REACH, scaled) of the first, the length of road they span; otherwise None. The
    road is followed through side junctions, and from one piece to the next where just one piece of the same
    kind carries on."""
    start = next(iter(meets))
    reached = {start: 0.0}
    for i in used[start]:
        if ways[i].get("link"):
            continue
        P = [key(p) for p in ways[i]["pts"]]
        for vi in [k for k, q in enumerate(P) if q == start]:
            for sign in (1, -1):
                wi, pts, k, run, step = i, P, vi, 0.0, sign
                while True:
                    k2 = k + step
                    if not 0 <= k2 < len(pts):
                        # carry on into the one piece of the same road that starts here
                        q = pts[k]
                        nxt = [j for j in used[q] if j != wi and j not in group and not ways[j].get("link")
                               and q in (key(ways[j]["pts"][0]), key(ways[j]["pts"][-1]))
                               and _same_family(ways[j]["kind"], ways[wi]["kind"])]
                        if len(nxt) != 1:
                            break
                        wi = nxt[0]; pts = [key(p) for p in ways[wi]["pts"]]
                        k = pts.index(q); step = 1 if k == 0 else -1
                        continue
                    p0, p1 = ways[wi]["pts"][k], ways[wi]["pts"][k2]
                    run += math.hypot(p1[0] - p0[0], p1[1] - p0[1]); k = k2
                    if pts[k] in meets and pts[k] not in reached:
                        reached[pts[k]] = sign * run
                    if run > reach:
                        break
    if set(reached) != meets:
        return None
    return max(reached.values()) - min(reached.values())


def prune_stubs(ways):
    """Take out short pieces that lead nowhere, such as bits of road left at a junction when
    divided roads are merged or a roundabout is redrawn. Two short pieces that both run to
    the same loose end, one on top of the other, go too."""
    key = pointkey.key
    gone = 0
    for _ in range(3):
        used = _point_use(ways, key)
        # a ramp's street stub is left alone: it is there to build on from
        short = {i for i, w in enumerate(ways) if w["kind"] in CITY and not w.get("street")
                 and nb.polyline_len(w["pts"])[-1] < SHORT_STUB}
        drop = set()
        for i in short:
            w = ways[i]
            for p, clipped in ((w["pts"][0], w.get("clip_start")), (w["pts"][-1], w.get("clip_end"))):
                at = used[key(p)]
                if not clipped and (len(at) == 1 or all(j in short for j in at) and _same_ends(ways, at, key)):
                    drop |= set(at)
        if not drop:
            break
        gone += len(drop)
        _debug_dropped("short stub", [ways[i] for i in drop])
        ways = [w for i, w in enumerate(ways) if i not in drop]
    print(f"  {gone} short piece(s) of road that led nowhere left out")
    return ways


def one_way_ends(ways):
    """Take out one-way city streets that stop at nothing or start from nothing, again and
    again until none is left. Cars can't turn round at the end of a one-way street, so one that
    stops dead is a trap and one that starts from nothing is never used (check_routes' pocket):
    the one-way arms of a turning loop whose other arm is too short to build (Mansfield
    Street), or the lanes round a weighbridge (Landfill Road). For the versions with the local
    streets, once divided roads are merged and the short stubs are gone."""
    key = pointkey.key
    gone = 0
    while True:
        used = _point_use(ways, key)
        drop = {i for i, w in enumerate(ways)
                if w["kind"] in CITY and w["kind"] in ONE_WAY_PIECES and not w.get("link") and not w.get("rbt")
                and any(not clipped and len(used[key(p)]) == 1
                        for p, clipped in ((w["pts"][0], w.get("clip_start")), (w["pts"][-1], w.get("clip_end"))))}
        if not drop:
            break
        gone += len(drop)
        _debug_dropped("one-way dead end", [ways[i] for i in drop])
        ways = [w for i, w in enumerate(ways) if i not in drop]
    print(f"  {gone} one-way street(s) that stopped at nothing or started from nothing left out")
    return ways


FLARE_LEG = 80.0   # a two-way road that parts into one-way legs at most this long ...
FLARE_GAP = 60.0   # ... meeting another road at points at most this far apart ...
FLARE_REACH = 400.0  # ... is joined to it as one road, if each leg's turn can still be made
                     # within this far (real metres, all three: times the map's scale in the game)
FORK_TURN = 25.0   # a one-way road forking into two legs: each turns off it by at least this, in degrees


def _drive_graph(ways, key, skip=()):
    """The roads as a directed graph of points: {point: [(next point, metres)]}."""
    adj = defaultdict(list)
    for i, w in enumerate(ways):
        if i in skip:
            continue
        one = w["kind"] in ONE_WAY_PIECES or w["kind"] in roundabout.ONEWAY
        for a, b in zip(w["pts"][:-1], w["pts"][1:]):
            d = math.dist(a, b)
            adj[key(a)].append((key(b), d))
            if not one:
                adj[key(b)].append((key(a), d))
    return adj


def _drive_dist(adj, s, t, limit):
    import heapq
    best, todo = {s: 0.0}, [(0.0, s)]
    while todo:
        d, u = heapq.heappop(todo)
        if u == t:
            return d
        if d > best.get(u, math.inf):
            continue
        for v, l in adj[u]:
            if d + l <= limit and d + l < best.get(v, math.inf):
                best[v] = d + l
                heapq.heappush(todo, (d + l, v))
    return math.inf


def join_flares(ways, scale=1.0):
    """Join a city road that parts into an entry and an exit just before it meets another road
    to that road as one two-way road. OpenStreetMap draws many T junctions with a small island
    this way (Aro Street at Willis Street, Oriental Parade at Wakefield Street): the road ends
    in a point where two short one-way legs leave it, each meeting the other road at its own
    point. In the game that is three junctions a few metres apart, a triangle of short pieces
    the junctions eat, and turns that run backwards. A one-way road that forks into a left and a
    right turn just before the other road is drawn the same way. Where both legs are at most
    FLARE_LEG long and meet the other road at most FLARE_GAP apart, the legs go and the road runs
    on straight to the nearer of their two points, where it meets the other road at one junction.
    It is kept as drawn if that would stop either leg's turn being made within FLARE_REACH.
    Roundabout rings and their flares are left to roundabout.py, bridges and tunnels as they
    are."""
    key = pointkey.key
    one = lambda w: w["kind"] in ONE_WAY_PIECES or w["kind"] in roundabout.ONEWAY
    city = lambda w: (w["kind"] in CITY and not w.get("rbt") and not w.get("bridge")
                      and not w.get("tunnel"))
    joined, kept, gone = 0, 0, set()
    for _ in range(3):
        used = _point_use(ways, key)
        ends = defaultdict(list)           # point: [(way, 0 for its start or -1 for its end)]
        for i, w in enumerate(ways):
            if i not in gone:
                ends[key(w["pts"][0])].append((i, 0))
                ends[key(w["pts"][-1])].append((i, -1))
        def leg(i, forward):
            """Follow a one-way leg from way i through plain points (two ways, nothing else);
            give its ways, its length and its far point."""
            chain, L = [i], nb.polyline_len(ways[i]["pts"])[-1]
            while True:
                p = ways[chain[-1]]["pts"][-1 if forward else 0]
                at = [j for j in used.get(key(p), []) if j not in gone and j not in chain]
                nxt = [j for j, e in ends.get(key(p), []) if j not in chain and j not in gone and e == (0 if forward else -1)]
                if len(at) != 1 or len(nxt) != 1 or not one(ways[nxt[0]]) or not city(ways[nxt[0]]):
                    return chain, L, p
                chain.append(nxt[0]); L += nb.polyline_len(ways[nxt[0]]["pts"])[-1]
                if L > FLARE_LEG * scale:
                    return chain, L, p
        def heading(i, at_start):
            """The way's direction of travel (its point order) at one end, over about 8 m."""
            pts = ways[i]["pts"] if at_start else ways[i]["pts"][::-1]
            q = next((p for p in pts[1:] if math.dist(p, pts[0]) >= 8.0), pts[-1])
            v = (q[0] - pts[0][0], q[1] - pts[0][1])
            return v if at_start else (-v[0], -v[1])
        changed = False
        # the two-way roads first: a triangle of one-way roads at a T can also be read from the
        # corners where the through road meets a leg
        order = sorted(ends.items(), key=lambda kv: all(one(ways[i]) for i, _ in kv[1]))
        for P, here in order:
            here = [(i, e) for i, e in here if i not in gone]
            if len(here) != 3 or len(used.get(P, [])) != 3:
                continue
            if not all(city(ways[i]) for i, _ in here):
                continue
            # the road that runs on (the stem) and the two legs: a two-way road with an exit
            # leg and an entry leg, or a one-way road arriving with two exits (a left and a
            # right turn, as Bunny Street's at Featherston Street) or leaving with two entries
            outs = [i for i, e in here if one(ways[i]) and e == 0]
            ins = [i for i, e in here if one(ways[i]) and e == -1]
            twos = [(i, e) for i, e in here if not one(ways[i])]
            if len(twos) == 1 and len(outs) == 1 and len(ins) == 1:
                (s, se), legs_at = twos[0], [(outs[0], True), (ins[0], False)]
            elif not twos and len(ins) == 1 and len(outs) == 2:
                (s, se), legs_at = (ins[0], -1), [(i, True) for i in outs]
            elif not twos and len(outs) == 1 and len(ins) == 2:
                (s, se), legs_at = (outs[0], 0), [(i, False) for i in ins]
            else:
                continue
            # a one-way road's legs must both turn off it (FORK_TURN): one that runs straight on
            # is the road itself, as Willis Street is where Aro Street's entry joins it
            if not twos and any(_angle(heading(s, se == 0), heading(i, f)) < FORK_TURN for i, f in legs_at):
                continue
            (a_chain, a_len, QA), (b_chain, b_len, QB) = [leg(i, f) for i, f in legs_at]
            legs = set(a_chain) | set(b_chain)
            if (a_len > FLARE_LEG * scale or b_len > FLARE_LEG * scale or key(QA) == key(QB) or s in legs
                    or math.dist(QA, QB) > FLARE_GAP * scale
                    or any(ways[j].get("rbt") for q in (QA, QB) for j in used.get(key(q), []))):
                continue
            # the turns to keep: (from, to) for each leg
            turns = [(None, q) if f else (q, None) for (_, f), q in zip(legs_at, (QA, QB))]
            Q1, Q2 = QA, QB
            # the two points must be on one road joined to the rest: something other than the
            # legs runs between them
            other = _drive_graph(ways, key, legs | gone)
            und = defaultdict(list)
            for u, vs in other.items():
                for v, d in vs:
                    und[u].append((v, d)); und[v].append((u, d))
            if _drive_dist(und, key(Q1), key(Q2), 2 * FLARE_GAP * scale) == math.inf:
                continue
            Pp = ways[s]["pts"][se]
            Q = Q1 if math.dist(Pp, Q1) <= math.dist(Pp, Q2) else Q2
            before = ways[s]["pts"]
            ways[s]["pts"] = ([tuple(Q)] + before if se == 0 else before + [tuple(Q)])
            adj = _drive_graph(ways, key, legs | gone)
            ok = all(_drive_dist(adj, key(a or Pp), key(b or Pp), FLARE_REACH * scale) < math.inf
                     for a, b in turns)
            if not ok:
                ways[s]["pts"] = before
                kept += 1
                if os.environ.get("NET_DEBUG"):
                    print(f"    flare at ({Pp[0]:.0f}, {Pp[1]:.0f}) kept as drawn: a turn would be lost")
                continue
            if os.environ.get("NET_DEBUG"):
                print(f"    flare at ({Pp[0]:.0f}, {Pp[1]:.0f}): legs of {a_len:.0f} and {b_len:.0f} m "
                      f"meeting {math.dist(Q1, Q2):.0f} m apart, joined at ({Q[0]:.0f}, {Q[1]:.0f})")
            _debug_dropped("flare leg", [ways[j] for j in legs])
            gone |= legs
            joined += 1
            changed = True
            used = _point_use([w if i not in gone else {"pts": []} for i, w in enumerate(ways)], key)
        if not changed:
            break
    print(f"  roads parting into two legs just before a junction: {joined} joined to it "
          f"as one road, {kept} kept as drawn where a turn would be lost")
    return [w for i, w in enumerate(ways) if i not in gone]


ISLAND = 300.0   # a group of roads joined to nothing else and shorter than this is left out (real
                 # metres, so times the map's scale in the game; also the length of a whole MAIN_NAMES group)


def drop_islands(ways, scale=1.0, whole=False):
    """Take out small groups of road joined to nothing else. Ways belong to one group when they
    share a point exactly, at an end or partway along. The largest group is the main network.
    Any other group shorter than ISLAND real metres in all (ISLAND * scale in the game) is a
    scrap left behind by an earlier step: at Melling the signals change dropped a slip lane but kept the street stub link_roads had
    hung from it, which left 60 m of Harbour View Road standing on its own. In the game such a
    scrap is a dead end at both ends that no traffic can reach. Longer groups stay, since they
    may be real roads that only meet the network beyond the map edge. With whole (the versions
    with the local streets), a longer group goes too unless it runs off the map edge: with
    every public street built, it is a road reached only through ones closed to cars
    (Southernthread Road beyond its gate, 826 m, 1.2x residential map), which no traffic in the
    game can reach."""
    key = pointkey.key
    group = list(range(len(ways)))
    def find(i):
        while group[i] != i:
            group[i] = group[group[i]]; i = group[i]
        return i
    for at in _point_use(ways, key).values():
        for j in at[1:]:
            group[find(j)] = find(at[0])
    members = {}
    for i in range(len(ways)):
        members.setdefault(find(i), []).append(i)
    length = {g: sum(nb.polyline_len(ways[i]["pts"])[-1] for i in m) for g, m in members.items()}
    main = max(members, key=lambda g: length[g])
    drop = []
    for g, m in members.items():
        if any(ways[i].get("edge_stub") for i in m):
            continue                     # the bare version's stubs at the map edge (edge_only)
        if g == main or (length[g] >= ISLAND * scale and not (
                whole and not any(ways[i].get("clip_start") or ways[i].get("clip_end") for i in m))):
            continue
        drop += m
        p = ways[m[0]]["pts"][0]
        print(f"  island left out: {len(m)} piece(s), {length[g]:.0f} m, at ({p[0]:.0f},{p[1]:.0f}), "
              f"{', '.join(sorted({ways[i]['kind'] for i in m}))}")
        _debug_dropped("island", [ways[i] for i in m])
    print(f"  {len(drop)} piece(s) of road joined to nothing else left out")
    gone = set(drop)
    return [w for i, w in enumerate(ways) if i not in gone]


RETURN_REACH = 250.0   # longest street added to give a one-sided road its way in or out (real metres)
RETURN_TRIES = 6       # candidate streets tried for each one-sided place, shortest first
LOOP_GAP = 40.0        # a one-way way in or out whose ends are closer than this is a little loop


def _route_faults(ways, key):
    """The one-sided places and pockets in ways, found by check_routes.py's path-finder rules on
    a stand-in for the built network: each pair of consecutive points is a piece, one-way where
    the way's piece is (its points run the way traffic does). Returns the problems, each with
    "pts", the set of point keys its pieces touch."""
    ids, nodes, segs, ends = {}, [], [], {}
    def node(p):
        k = key(p)
        if k not in ids:
            ids[k] = len(ids)
            nodes.append({"id": ids[k], "pos": [p[0], 0.0, p[1]], "flags": ""})
        return ids[k]
    for w in ways:
        if w["kind"] not in ROAD_KINDS:
            continue
        one = w["kind"] in ONE_WAY_PIECES
        prefab = "Oneway Road" if one else w["kind"]
        for a, b in zip(w["pts"], w["pts"][1:]):
            na, nb_ = node(a), node(b)
            if na == nb_:
                continue
            ends[len(segs)] = (key(a), key(b))
            segs.append({"id": len(segs), "prefab": prefab, "a": na, "b": nb_, "flags": "Invert", "lanes": None})
    with open(os.devnull, "w") as quiet:
        old, sys.stdout = sys.stdout, quiet
        try:
            problems, _ = check_routes.check({"nodes": nodes, "segments": segs, "source": "build"})
        finally:
            sys.stdout = old
    out = []
    for p in problems:
        if p["type"] in ("oneside", "pocket"):
            p["pts"] = {k for s in p["segs"] for k in ends[s]}
            out.append(p)
    return out


def one_sided_returns(frame, data, ways, streets=False):
    """Streets that give a one-sided road its way in or out. A two-way road that meets only
    one-way roads leading away from it at one end, and nothing that leads into it at the
    other, can be driven out of but never into in its other direction (or the reverse): the
    real way in is a street of a class the build leaves out. At the north end of Featherston
    Street that is Bunny Street from Waterloo Quay, at Customhouse Quay Panama Street, at the top
    of Clifton Terrace a little loop by the on-ramp from the residential end of Clifton Terrace,
    and on the Western Hutt Road off-ramp at Grounsell Crescent the crescent's other one-way arm.

    For each such place (check_routes.py's rules on the ways so far, _route_faults) the streets
    from OpenStreetMap that are not built are searched from each point of the one-sided road,
    against the traffic for a way in and with it for a way out, as far as the first point of
    another built road, at most RETURN_REACH metres. The shortest few are tried in turn, and the
    first that clears the place without making any other is built, one-way where its street is.
    A way in that is a little one-way loop round a traffic island (ends under LOOP_GAP apart) is
    not built as it is, since in the game it is a knot of short pieces: either a one-way road
    beside it is made two-way, or the one-sided road is made one-way (candidates() below).
    The streets are marked "street", so the pruning after leaves them alone. Returns the ways
    with the streets added and those changes made."""
    import heapq
    key = pointkey.key
    reach = RETURN_REACH * frame.scale
    faults = _route_faults(ways, key)
    if not faults:
        print("  one-sided roads given a way in or out: none needed")
        return ways
    taken = {w.get("osm") for w in ways}
    built_edges = {frozenset((key(a), key(b))) for w in ways for a, b in zip(w["pts"], w["pts"][1:])}
    built_pts = set(_point_use(ways, key))
    pos, fwd, back, info = {}, defaultdict(list), defaultdict(list), {}
    for w in data["elements"]:
        t = w.get("tags", {})
        if (t.get("highway") not in DRIVE_CLASSES or "geometry" not in w or road_kind(t) or w["id"] in taken
                or t.get("area") == "yes" or flagged(t, "tunnel") or closed_to_cars(t)):
            continue
        one = is_oneway(t) and t.get("oneway") not in ("no", "alternating", "reversible")
        P = [frame.xz(g) for g in w["geometry"]]
        if one and t.get("oneway") == "-1":
            P = P[::-1]
        for a, b in zip(P, P[1:]):
            ka, kb = key(a), key(b)
            if ka == kb or frozenset((ka, kb)) in built_edges:
                continue
            pos[ka], pos[kb] = a, b
            d = math.dist(a, b)
            e = (ka, kb)
            info[e] = dict(one=one, bridge=flagged(t, "bridge"), osm=w["id"], name=t.get("name"),
                           kind=city_piece(t) if one else "Basic Road")
            fwd[ka].append((kb, d, e)); back[kb].append((ka, d, e))
            if not one:
                fwd[kb].append((ka, d, e)); back[ka].append((kb, d, e))

    def search(start, inward):
        """The shortest unbuilt street from start to another built point: against the traffic
        when inward (so the street leads into start), with it otherwise. Returns the steps
        (from, to, edge) in the order traffic drives them, or None."""
        best, todo, prev = {start: 0.0}, [(0.0, start)], {}
        steps = back if inward else fwd
        while todo:
            d, u = heapq.heappop(todo)
            if d > best.get(u, math.inf):
                continue
            if u != start and u in built_pts:
                path = []
                while u != start:
                    v, e = prev[u]
                    path.append((u, v, e) if inward else (v, u, e)); u = v
                return path if inward else path[::-1]
            for v, dd, e in steps.get(u, ()):
                if d + dd <= reach and d + dd < best.get(v, math.inf):
                    best[v] = d + dd; prev[v] = (u, e); heapq.heappush(todo, (d + dd, v))
        return None

    def lines(path):
        """The path's steps as ways, broken where the piece, the bridge or the direction changes."""
        out = []
        for a, b, e in path:
            i = info[e]
            kind, one = i["kind"], i["one"]
            last = out[-1] if out else None
            if (last and last["kind"] == kind and last["bridge"] == i["bridge"]
                    and key(last["pts"][-1]) == a and last["oneway"] == one and a not in built_pts):
                last["pts"].append(pos[b])
            else:
                out.append({"kind": kind, "pts": [pos[a], pos[b]], "bridge": i["bridge"], "tunnel": False,
                            "clip_start": False, "clip_end": False, "link": False, "street": True,
                            "oneway": one, "lanes": None, "rbt": False})
        return out

    def one_way_chain(f):
        """The one-sided road of fault f made one-way, the way the traffic that can use it
        goes: {index: way}. Only for a chain of two-way city roads lying wholly in the place,
        with an end where every other road is one-way and leads away from it (for a way in that
        is missing) or into it (for a way out). None otherwise."""
        inside = [i for i, w in enumerate(ways) if {key(p) for p in w["pts"]} <= f["pts"]]
        if not inside or any(ways[i]["kind"] not in CITY or ways[i]["kind"] in ONE_WAY_PIECES for i in inside):
            return None
        leave = f["fault"] == "leave only"
        ends = {key(ways[i]["pts"][j]) for i in inside for j in (0, -1)}
        outer = lambda k: [w for i, w in enumerate(ways) if i not in inside and k in {key(p) for p in w["pts"]}]
        tips = [k for k in ends if outer(k) and all(
            w["kind"] in ONE_WAY_PIECES and key(w["pts"][0 if leave else -1]) == k for w in outer(k))]
        if len(tips) != 1:
            return None
        # walk the chain from the tip: each piece ends at the point nearer the tip (with a missing
        # way in, the traffic that can use the road drives towards the tip) or starts there
        out, todo, seen = {}, [tips[0]], set()
        while todo:
            k = todo.pop()
            for i in inside:
                w = ways[i]
                if i in seen or k not in (key(w["pts"][0]), key(w["pts"][-1])):
                    continue
                seen.add(i)
                P = list(w["pts"])
                if (key(P[-1]) == k) != leave:
                    P = P[::-1]
                out[i] = dict(w, kind="Oneway Road", pts=P, oneway=True, lanes=None)
                todo.append(key(P[0]) if leave else key(P[-1]))
        return out if len(out) == len(inside) else None

    def candidates(path, f):
        """What to build for a path found for fault f: (description, ways to add, {index of a
        built way: what it becomes})."""
        a0, a1 = path[0][0], path[-1][1]
        if math.dist(pos[a0], pos[a1]) > LOOP_GAP * frame.scale or not all(info[e]["one"] for _, _, e in path):
            return [("", lines(path), {})]
        # A little one-way loop off the road and back onto it, a few metres across. Built as it
        # is, it is a knot of short pieces round a traffic island. If a built one-way road joins
        # the same two points the other way, the two are the island's two sides: make that road
        # two-way instead (Grounsell Crescent at the Western Hutt Road signals). Otherwise the
        # loop only serves streets the build leaves out, so the one-sided road is built one-way,
        # the way the built network can use it (Clifton Terrace up to the on-ramp: its loop leads
        # to the residential end of the street, and a stub of that street made the junction at
        # the top of the bridge a ground junction, so the bridge's last piece lay on the ground).
        for i, w in enumerate(ways):
            if (w["kind"] in ONE_WAY_PIECES and w["kind"] in CITY
                    and key(w["pts"][0]) == a1 and key(w["pts"][-1]) == a0
                    and nb.polyline_len(w["pts"])[-1] <= 2 * LOOP_GAP * frame.scale):
                return [("a little loop beside a one-way road built the other way: that road made two-way", [],
                         {i: dict(w, kind="Basic Road", oneway=False, lanes=None)})]
        chain = one_way_chain(f)
        return [("a little loop to streets the build leaves out: the road made one-way", [], chain)] if chain else []

    def as_built(changes):
        out = list(ways)
        for _, add, swap in changes:
            for i, w in swap.items():
                out[i] = w
            out += add
        return out

    done, cleared = [], 0
    # the faults of as_built(done), kept while done is unchanged: a fix taken was checked as
    # done + [c], which is what done becomes
    known = [0, faults]
    for f in faults:
        if known[0] != len(done):
            known[:] = [len(done), _route_faults(as_built(done), key)]
        current = known[1]
        if not any(g["pts"] & f["pts"] for g in current):
            cleared += 1      # an earlier street cleared this one too
            continue
        inward = f["fault"] != "enter only"
        found = {}
        for s in sorted(f["pts"]):
            for way_in in ((True, False) if f["fault"] == "island" else (inward,)):
                path = search(s, way_in)
                if path:
                    found.setdefault(tuple(path), sum(math.dist(pos[a], pos[b]) for a, b, _ in path))
        ok = None
        for path in sorted(found, key=found.get)[:RETURN_TRIES]:
            for c in candidates(list(path), f):
                after = _route_faults(as_built(done + [c]), key)
                if len(after) < len(current) and not any(g["pts"] & f["pts"] for g in after):
                    ok, ok_after = (path, c), after
                    break
            if ok:
                break
        here = f"({f['x']:.0f},{f['z']:.0f})"
        if ok is None and streets:
            # With the local streets built there is often no street left to add: the two-way
            # part of a street runs end on into its one-way part (Anne Street, 1.2x residential
            # map), so one of its directions leads nowhere or comes from nowhere. It is built
            # one-way like the part it meets, if that clears the place and makes no other.
            chain = one_way_chain(f)
            if chain:
                c = ("the two-way road made one-way, like the one-way road it runs into", [], chain)
                after = _route_faults(as_built(done + [c]), key)
                if len(after) < len(current) and not any(g["pts"] & f["pts"] for g in after):
                    done.append(c)
                    known[:] = [len(done), after]
                    cleared += 1
                    print(f"  one-sided road at {here} ({f['fault']}): {c[0]} ({len(chain)} piece(s))")
                    continue
        if ok is None:
            print(f"  one-sided road at {here} ({f['fault']}): no street within {reach:.0f} m clears it (merging the divided roads next may)")
            continue
        path, c = ok
        done.append(c)
        known[:] = [len(done), ok_after]
        cleared += 1
        names = sorted({info[e]["name"] or f"osm {info[e]['osm']}" for _, _, e in path})
        what = c[0] or (f"{found[path]:.0f} m of it built "
                        f"({'one-way' if all(info[e]['one'] for _, _, e in path) else 'two-way'})")
        print(f"  one-sided road at {here} ({f['fault']}): its way {'in' if inward else 'out'} is "
              f"{', '.join(names)}; {what}")
    added = [w for c in done for w in c[1]]
    L = sum(nb.polyline_len(w["pts"])[-1] for w in added)
    print(f"  one-sided roads given a way in or out: {cleared} of {len(faults)}, {len(added)} piece(s) of street, "
          f"{L:.0f} m; {sum(len(c[2]) for c in done)} piece(s) changed between one-way and two-way")
    return as_built(done)


DEAD_ONE_WAY = 80.0    # a two-way road this short (game metres) with nowhere to go at one end is made one-way
LEG_LOOK = 10.0        # a road's direction from a junction is taken over this many metres
HAIRPIN_TURN = 150.0   # degrees: a sharper turn at a junction is refused by Traffic Manager's path finder
FORK_MIN = 35.0        # degrees: a new street leaving closer than this to a road already there is eaten by the junction
FORK_WIDTH = 16.0      # metres: the two half widths the game's junction cut parts at a fork (two Basic Roads)


def dead_arrivals(frame, data, ways):
    """A way on for two-way roads whose traffic reaches an end where every other road built
    there is one-way and leads into it. The game gives the lanes arriving there no arrows, and
    cars can only turn round on the junction (check_lanes.py's "car noarrows", four places on
    6 December 2026): the road the real traffic turns into is of a class the build leaves out,
    or the other carriageway of a divided road isn't built. At Boulcott Street the street carries
    on east past the on-ramp from The Terrace; at Stewart Duff Drive by the airport the
    northbound carriageway leaves the southbound one where the road divides; on the Western Hutt
    Road off-ramp at Grounsell Crescent the residential street carries on; at Victoria Street a
    45 m two-way stretch below Dixon Street meets the one-way part of the street end on, and
    nothing in OpenStreetMap carries its northbound traffic on.

    For each such end, in turn: the shortest unbuilt street from it, with the traffic (two-way
    streets, or one-way ones leading away), that reaches another built road within RETURN_REACH
    metres is built, if it makes no new one-sided road or pocket (_route_faults); otherwise a
    stub of the two-way street that carries on, about END_STUB metres, so the traffic has a lane
    to go to and turns at the stub's end; otherwise, if the road is a city road no longer than
    DEAD_ONE_WAY to a junction, it is made one-way, the way its traffic can use it. Streets
    added are marked "street", so the pruning after leaves them alone."""
    import heapq
    key = pointkey.key

    def dead_ends(ways):
        """(point, index of the two-way road ending there) for each dead arrival."""
        at = defaultdict(list)
        for i, w in enumerate(ways):
            if w["kind"] not in ROAD_KINDS:
                continue
            for j, p in enumerate(w["pts"]):
                at[key(p)].append((i, j))
        out = []
        for k, legs in at.items():
            if len(legs) < 2:
                continue
            for i, j in legs:
                w = ways[i]
                if w["kind"] in ONE_WAY_PIECES or j not in (0, len(w["pts"]) - 1) or w.get("clip_start") or w.get("clip_end"):
                    continue
                # every other road here is one-way and ends here: it brings traffic in, takes none away
                if all(ways[o]["kind"] in ONE_WAY_PIECES and oj == len(ways[o]["pts"]) - 1
                       for o, oj in legs if o != i):
                    out.append((k, i))
        return out

    found = dead_ends(ways)
    if not found:
        print("  two-way roads with nowhere to go at an end: none")
        return ways
    taken = {w.get("osm") for w in ways}
    built_edges = {frozenset((key(a), key(b))) for w in ways for a, b in zip(w["pts"], w["pts"][1:])}
    built_pts = set(_point_use(ways, key))
    pos, fwd, info, two = {}, defaultdict(list), {}, defaultdict(list)
    for w in data["elements"]:
        t = w.get("tags", {})
        if (t.get("highway") not in DRIVE_CLASSES or "geometry" not in w or road_kind(t) or w["id"] in taken
                or t.get("area") == "yes" or flagged(t, "tunnel") or closed_to_cars(t)):
            continue
        one = is_oneway(t) and t.get("oneway") not in ("no", "alternating", "reversible")
        P = [frame.xz(g) for g in w["geometry"]]
        if one and t.get("oneway") == "-1":
            P = P[::-1]
        for a, b in zip(P, P[1:]):
            ka, kb = key(a), key(b)
            if ka == kb or frozenset((ka, kb)) in built_edges:
                continue
            pos[ka], pos[kb] = a, b
            e = (ka, kb)
            info[e] = dict(one=one, bridge=flagged(t, "bridge"), osm=w["id"], name=t.get("name"),
                           kind=city_piece(t) if one else "Basic Road")
            fwd[ka].append((kb, math.dist(a, b), e))
            if not one:
                fwd[kb].append((ka, math.dist(a, b), e))
                if not flagged(t, "bridge"):
                    two[ka].append((kb, e)); two[kb].append((ka, e))

    def search(start):
        """The shortest unbuilt street from start, with the traffic, to another built point:
        its steps (from, to, edge) in driving order, or None."""
        best, todo, prev = {start: 0.0}, [(0.0, start)], {}
        while todo:
            d, u = heapq.heappop(todo)
            if d > best.get(u, math.inf):
                continue
            if u != start and u in built_pts:
                path = []
                while u != start:
                    v, e = prev[u]
                    path.append((v, u, e)); u = v
                return path[::-1]
            for v, dd, e in fwd.get(u, ()):
                if frozenset(e) in built_edges:
                    continue             # built by an earlier fix here
                if d + dd <= RETURN_REACH * frame.scale and d + dd < best.get(v, math.inf):
                    best[v] = d + dd; prev[v] = (u, e); heapq.heappush(todo, (d + dd, v))
        return None

    def street(pts, kind, one, bridge):
        return {"kind": kind, "pts": pts, "bridge": bridge, "tunnel": False, "clip_start": False,
                "clip_end": False, "link": False, "street": True, "oneway": one, "lanes": None, "rbt": False}

    def lines(path):
        """The path's steps as ways, broken where the piece, the bridge or the direction changes."""
        out = []
        for a, b, e in path:
            i = info[e]
            last = out[-1] if out else None
            if (last and last["kind"] == i["kind"] and last["bridge"] == i["bridge"] and last["oneway"] == i["one"]
                    and key(last["pts"][-1]) == a and a not in built_pts):
                last["pts"].append(pos[b])
            else:
                out.append(street([pos[a], pos[b]], i["kind"], i["one"], i["bridge"]))
        return out

    def stub(k, heading):
        """About END_STUB metres of the two-way street carrying on from k, straightest first,
        stopping where it would come within CLEAR of a built road past its first CLEAR_FROM."""
        best = None
        for v, e in two.get(k, ()):
            if frozenset(e) in built_edges:
                continue
            turn = _angle(heading, (pos[v][0] - pos[k][0], pos[v][1] - pos[k][1]))
            if best is None or turn < best[0]:
                best = (turn, v)
        if best is None:
            return None
        reach = (END_STUB + CLEAR) * frame.scale
        segs = np.array([(a[0], a[1], b[0], b[1]) for w in out if w["kind"] in ROAD_KINDS
                         for a, b in zip(w["pts"], w["pts"][1:])
                         if min(math.dist(a, pos[k]), math.dist(b, pos[k])) < reach + math.dist(a, b)], float).reshape(-1, 4)
        def clear(p):
            if not len(segs):
                return True
            ax, az, bx, bz = segs.T
            dx, dz = bx - ax, bz - az
            t = np.clip(((p[0] - ax) * dx + (p[1] - az) * dz) / np.maximum(dx * dx + dz * dz, 1e-9), 0, 1)
            return float(np.min(np.hypot(ax + t * dx - p[0], az + t * dz - p[1]))) >= CLEAR * frame.scale
        P, L, u, v = [pos[k]], 0.0, k, best[1]
        while True:
            a, b = pos[u], pos[v]
            dd = math.dist(a, b)
            for t in np.arange(2.0, dd + 1e-9, 2.0):
                p = (a[0] + t / dd * (b[0] - a[0]), a[1] + t / dd * (b[1] - a[1]))
                if (L + t > CLEAR_FROM * frame.scale and not clear(p)) or L + t >= END_STUB * frame.scale:
                    P.append(p)
                    return P if nb.polyline_len(P)[-1] >= MIN_STUB * frame.scale else None
            if v in built_pts:
                # it reaches a road already built, which search() turned down: stop short of it
                if dd > 2 * CLEAR_FROM:
                    P.append((a[0] + (dd - CLEAR_FROM) / dd * (b[0] - a[0]), a[1] + (dd - CLEAR_FROM) / dd * (b[1] - a[1])))
                return P if nb.polyline_len(P)[-1] >= MIN_STUB * frame.scale else None
            P.append(b); L += dd
            here = (b[0] - a[0], b[1] - a[1])
            nxt = [(_angle(here, (pos[x][0] - b[0], pos[x][1] - b[1])), x) for x, _ in two.get(v, ()) if x != u]
            nxt = [n for n in nxt if n[0] <= STUB_TURN]
            if not nxt:
                return P if L >= MIN_STUB * frame.scale else None
            u, v = v, min(nxt)[1]

    def out_dir(P, k):
        """The direction a way leaves point k (one of its ends), over its first LEG_LOOK metres."""
        Q = list(P) if key(P[0]) == k else list(P)[::-1]
        far = next((q for q in Q[1:] if math.dist(q, Q[0]) >= LEG_LOOK * frame.scale), Q[-1])
        return (far[0] - Q[0][0], far[1] - Q[0][1])

    def hairpins_alone(k, dead):
        """Whether a road arriving at k (other than the dead one) would be left with only turns
        sharper than HAIRPIN_TURN once the new street makes k a junction. Traffic Manager reads
        such a turn as a sharp left or right, while the game's lane arrows call it straight on,
        so at a junction it refuses it (see roundabout._cross_angle): at Boulcott Street a stub
        of the street east would leave the on-ramp from The Terrace only its hairpin west, and
        that turn refused."""
        legs = [(w, j) for w in out if w["kind"] in ROAD_KINDS for j in (0, -1) if key(w["pts"][j]) == k]
        for w, j in legs:
            if w is dead or not (w["kind"] not in ONE_WAY_PIECES or j == -1):
                continue                       # not arriving at k
            arrive = out_dir(w["pts"], k)
            turns = [180.0 - _angle(arrive, out_dir(o["pts"], k)) for o, oj in legs
                     if o is not w and (o["kind"] not in ONE_WAY_PIECES or oj == 0)]
            if turns and all(t > HAIRPIN_TURN for t in turns):
                return True
        return False

    def fork(k, P):
        """The least angle, in degrees, between a new street P leaving k and a road already there.
        The game cuts both back until their edges part, about FORK_WIDTH / sin(angle) from k, so a
        narrow fork eats the new piece: at Stewart Duff Drive the northbound carriageway, 25
        degrees from the southbound and 8 m from it, was cut back to nothing, and at Grounsell
        Crescent so was a 22 m stub of the street back beside the SH2 off-ramp, 41 degrees from
        it, which runs on but too near the ramp for a longer stub (check_net's short)."""
        d = out_dir(P, k)
        return min([_angle(d, out_dir(o["pts"], k)) for o in out if o["kind"] in ROAD_KINDS
                    and k in (key(o["pts"][0]), key(o["pts"][-1]))] or [180.0])

    def eaten(k, P):
        """Whether the junction at k would cut P back to under MIN_STUB."""
        a = fork(k, P)
        if a < FORK_MIN:
            return True          # (and at 0 degrees, a stub along the road, the cut below divides by zero)
        cut = FORK_WIDTH * frame.scale / math.sin(math.radians(a)) if a < 90 else 0.0
        return nb.polyline_len(P)[-1] < cut + MIN_STUB * frame.scale

    out, done = list(ways), {"street": 0, "stub": 0, "one-way": 0, "left": 0}
    base = len(_route_faults(out, key))
    # a street built on can end where only a one-way road meets it (at Stewart Duff Drive the
    # northbound carriageway comes back up to a two-way link whose other half runs on west), so
    # the ends it makes are seen to in turn
    todo, seen = list(found), set()
    while todo:
        k, i = todo.pop(0)
        if k in seen or (k, i) not in dead_ends(out):
            continue                     # done, or an earlier fix gave it its way on
        seen.add(k)
        w = out[i]
        P = w["pts"]
        end, prev = (P[-1], P[-2]) if key(P[-1]) == k else (P[0], P[1])
        here = f"({end[0]:.0f},{end[1]:.0f})"
        # a street or stub makes k a junction: not where a road arriving there has only hairpins
        sharp = hairpins_alone(k, w)
        path = search(k) if k in pos and not sharp else None
        narrow = False
        if path:
            add = lines(path)
            if (len(_route_faults(out + add, key)) <= base and not hairpins_alone(path[-1][1], None)
                    and not (narrow := fork(k, add[0]["pts"]) < FORK_MIN)):
                out += add
                built_pts.update(key(p) for x in add for p in x["pts"])
                built_edges.update(frozenset(e) for _, _, e in path)
                todo += [d for d in dead_ends(out) if d[0] not in seen]
                done["street"] += 1
                names = sorted({info[e]["name"] or f"osm {info[e]['osm']}" for _, _, e in path})
                print(f"  two-way road with nowhere to go at {here}: {', '.join(names)} built on from it, "
                      f"{sum(nb.polyline_len(x['pts'])[-1] for x in add):.0f} m")
                continue
        S = stub(k, (end[0] - prev[0], end[1] - prev[1])) if k in pos and not sharp else None
        if S and eaten(k, S):
            narrow, S = True, None
        if S:
            out.append(street(S, "Basic Road", False, False))
            built_pts.update(key(p) for p in S)
            done["stub"] += 1
            print(f"  two-way road with nowhere to go at {here}: a {nb.polyline_len(S)[-1]:.0f} m stub of the street that carries on")
            continue
        far = key(P[0]) if key(P[-1]) == k else key(P[-1])
        at_far = sum(1 for x in out if x["kind"] in ROAD_KINDS and far in {key(p) for p in x["pts"]})
        if w["kind"] in CITY and nb.polyline_len(P)[-1] <= DEAD_ONE_WAY * frame.scale and at_far >= 3:
            Q = list(P) if key(P[0]) == k else list(P)[::-1]       # runs from the dead end away
            out[i] = dict(w, kind="Oneway Road", pts=Q, oneway=True, lanes=None)
            done["one-way"] += 1
            print(f"  two-way road with nowhere to go at {here}: its {nb.polyline_len(P)[-1]:.0f} m to the next junction made one-way")
            continue
        done["left"] += 1
        why = ("a street there would leave a hairpin as the only turn at a junction" if sharp else
               "the street that carries it on forks too narrowly from a road there" if narrow else "nothing carries it on")
        print(f"  two-way road with nowhere to go at {here}: left as it is, cars turn round there ({why})")
    print(f"  two-way roads with nowhere to go at an end: {len(seen)}; {done['street']} given their street, "
          f"{done['stub']} a stub, {done['one-way']} made one-way, {done['left']} left")
    return out


def _same_ends(ways, idx, key):
    """Whether the pieces idx all run between the same two points."""
    ends = {frozenset((key(ways[j]["pts"][0]), key(ways[j]["pts"][-1]))) for j in idx}
    return len(ends) == 1


# The skeleton of main roads: OpenStreetMap trunk, primary and secondary roads and their links,
# except those already in the motorway network. Each gets a city road piece from its lanes.
MAIN_CLASSES = {"trunk", "primary", "secondary", "trunk_link", "primary_link", "secondary_link"}
# The road classes a build can be asked for (--classes), from the biggest down. The motorways
# (with the trunk roads built as motorway and their ramps) are always in; the others are each a
# class of main road with its links. The default is the build as it has always been.
# "residential" is the local streets: OpenStreetMap's residential, unclassified and living_street
# ways, which have no links. They are built as the main roads are, each a city piece from its
# lanes (Basic Road, or Oneway Road where one-way), less those closed to cars (access=no or
# private). Service roads, tracks, paths and areas are never built.
ROAD_CLASSES = ("motorway", "trunk", "primary", "secondary", "tertiary", "residential")
DEFAULT_CLASSES = ("motorway", "trunk", "primary", "secondary")
STREET_OSM = {"residential", "unclassified", "living_street"}


def main_classes(classes):
    """The OpenStreetMap highway values of the main roads for a set of road classes."""
    return ({c + s for c in classes if c not in ("motorway", "residential") for s in ("", "_link")}
            | (STREET_OSM if "residential" in classes else set()))


def slip_classes(classes):
    """The links among them that may be short slip lanes cutting the corner of a junction."""
    return {c + "_link" for c in classes if c in ("primary", "secondary", "tertiary")}


def parse_classes(text):
    """The road classes named in a comma-separated list, in ROAD_CLASSES order."""
    names = {c.strip() for c in text.split(",") if c.strip()}
    bad = names - set(ROAD_CLASSES)
    if bad:
        raise SystemExit(f"unknown road class(es): {', '.join(sorted(bad))}; choose from {', '.join(ROAD_CLASSES)}")
    if "motorway" not in names:
        raise SystemExit("the motorways are in every version: --classes must include motorway")
    return tuple(c for c in ROAD_CLASSES if c in names)


# Roads built as main roads although OpenStreetMap classes them lower. Stewart Duff Drive is the
# airport's only road in, from the Calabar Road roundabout past the terminal to Moa Point Road;
# it is unclassified because it runs on airport land, so the roundabout had arms on one side
# only and the terminal no road.
MAIN_NAMES = {"Stewart Duff Drive"}


NAMED_SCRAP = 100.0   # a piece of a MAIN_NAMES road shorter than this that joins nothing is left out
NAMED_LINK = 600.0    # the longest connector brought in to join a carriageway to the rest of its road
                      # (both real metres, as is ISLAND here: times the map's scale in the game)


def _named_main(frame, data):
    """The OpenStreetMap ids of the ways of the MAIN_NAMES roads. Ways of the same name joined
    end to end make a group, and the groups ISLAND long or longer are kept. A shorter group is
    often a carriageway whose only links to the rest of its road are unnamed: Stewart Duff
    Drive's northbound carriageway, 220 m from the front of the terminal to the roundabout, hangs
    from the terminal's return road. Such a group is kept with the shortest run of unnamed roads
    (driven the way they run) from the kept groups to its start, if that is NAMED_LINK or shorter,
    so traffic can come back out. Scraps under NAMED_SCRAP (pieces of the terminal forecourt,
    18 m in all) are left out, since they only left a dead end hanging in a car park. The three
    lengths are real ones, measured here in game metres, so they are scaled with the map: on
    the 1.5x map the 220 m carriageway is 330 game m, which counted it as whole and left it
    with no way out."""
    import heapq
    island, scrap, link = ISLAND * frame.scale, NAMED_SCRAP * frame.scale, NAMED_LINK * frame.scale
    k = lambda g: (round(g["lat"], 7), round(g["lon"], 7))
    length = lambda w: nb.polyline_len([frame.xz(p) for p in w["geometry"]])[-1]
    drive = {w["id"]: w for w in data["elements"] if "geometry" in w
             and w.get("tags", {}).get("highway") in DRIVE_CLASSES and w["tags"].get("area") != "yes"}
    ways = {i: w for i, w in drive.items() if w["tags"].get("name") in MAIN_NAMES}
    at = defaultdict(set)
    for i, w in ways.items():
        for g in (w["geometry"][0], w["geometry"][-1]):
            at[k(g)].add(i)
    keep, short, seen = set(), [], set()
    for i in ways:
        if i in seen:
            continue
        group, todo = {i}, [i]
        while todo:
            w = ways[todo.pop()]
            for g in (w["geometry"][0], w["geometry"][-1]):
                for j in at[k(g)] - group:
                    group.add(j); todo.append(j)
        seen |= group
        total = sum(length(ways[j]) for j in group)
        if total >= island:
            keep |= group
        elif total >= scrap:
            short.append(group)
    if not short or not keep:
        return keep
    # the roads as a directed graph, one edge per piece of polyline
    adj = defaultdict(list)
    for i, w in drive.items():
        g, t = w["geometry"], w["tags"]
        if t.get("oneway") == "-1":
            g = g[::-1]
        p = [frame.xz(q) for q in g]
        for a in range(len(g) - 1):
            d = math.dist(p[a], p[a + 1])
            adj[k(g[a])].append((k(g[a + 1]), d, i))
            if not is_oneway(t):
                adj[k(g[a + 1])].append((k(g[a]), d, i))
    for group in short:
        src = {k(q) for i in keep for q in ways[i]["geometry"]}
        ends = {k(ways[j]["geometry"][-1]) for j in group}
        starts = {k(ways[j]["geometry"][0]) for j in group} - ends
        dist, prev, heap = {s: 0.0 for s in src}, {}, [(0.0, s) for s in src]
        heapq.heapify(heap)
        hit = None
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist[u] or d > link:
                continue
            if u in starts:
                hit = u
                break
            for v, dd, i in adj[u]:
                if d + dd < dist.get(v, math.inf):
                    dist[v] = d + dd; prev[v] = (u, i); heapq.heappush(heap, (d + dd, v))
        if hit is None:
            continue
        keep |= group
        while hit in prev:
            hit, i = prev[hit]
            keep.add(i)
    return keep


PASSAGE_HEIGHT = 3.0   # a covered connector of a MAIN_NAMES road lower than this is a building passage


def _height_limit(t):
    """The way's maxheight in metres, or infinity if it has none that reads as a number."""
    try:
        return float(t.get("maxheight", "").split()[0])
    except (ValueError, IndexError):
        return math.inf


def _join_named(ways, named):
    """Join the ways of the MAIN_NAMES roads end to end where one runs on into the next as the
    same piece and nothing else meets them there. OpenStreetMap splits Stewart Duff Drive where
    the forecourt roads leave it, and with those left out the split stayed as a node with a
    7 m piece beside it. Pieces with different lane counts aren't joined, so a joined way's lanes
    are its own. The unnamed connectors _named_main brings in aren't joined (joined, pairs took
    the whole terminal loop for one divided road and built it as one two-way road down the far
    side); where two of them meet just after a tight corner, the meeting point is moved into the
    middle of the corner instead (_split_corner)."""
    key = pointkey.key
    same = lambda a, b: all(a[f] == b[f] for f in ("kind", "bridge", "tunnel", "layer", "oneway", "rbt", "link", "lanes"))
    mine = lambda w: w["osm"] in named and w["tags"].get("name") in MAIN_NAMES
    while True:
        used = _point_use(ways, key)
        pair = next(((i, j) for i, a in enumerate(ways) if mine(a)
                     for j in used[key(a["pts"][-1])]
                     if j != i and mine(ways[j]) and len(used[key(a["pts"][-1])]) == 2
                     and key(ways[j]["pts"][0]) == key(a["pts"][-1]) and same(a, ways[j])), None)
        if pair is None:
            break
        i, j = pair
        ways[i] = {**ways[i], "pts": list(ways[i]["pts"]) + list(ways[j]["pts"][1:]), "clip_end": ways[j]["clip_end"]}
        ways = [w for k, w in enumerate(ways) if k != j]
    used = _point_use(ways, key)
    link = lambda w: w["osm"] in named and w["tags"].get("name") not in MAIN_NAMES
    for i, a in enumerate(ways):
        at = used[key(a["pts"][-1])]
        j = next((j for j in at if j != i and len(at) == 2 and link(a) and link(ways[j])
                  and key(ways[j]["pts"][0]) == key(a["pts"][-1])), None)
        if j is not None:
            _split_corner(a, ways[j])
    return ways


CORNER_REACH = 20.0   # the corner looked for on each side of the meeting point of two connectors
CORNER_TURN = 60.0    # ... and how far it must turn to be split (check_net's most for one piece)


def _split_corner(a, b):
    """Way a runs on into way b. If the line turns more than CORNER_TURN within CORNER_REACH of
    the point where they meet, move that point to the vertex where half the turn is done, so the
    corner is built as two pieces each turning half of it. The terminal's return road turns 85
    degrees in 12 m at the very end of one OpenStreetMap way, which made one piece turning 81."""
    P = [tuple(p) for p in a["pts"]] + [tuple(p) for p in b["pts"][1:]]
    j0 = len(a["pts"]) - 1
    s = nb.polyline_len(P)
    head = [math.atan2(P[k + 1][1] - P[k][1], P[k + 1][0] - P[k][0]) for k in range(len(P) - 1)]
    lo = max(1, next(k for k in range(len(P)) if s[k] >= s[j0] - CORNER_REACH))
    hi = min(len(P) - 2, max(k for k in range(len(P)) if s[k] <= s[j0] + CORNER_REACH))
    turns = [abs((head[k] - head[k - 1] + math.pi) % (2 * math.pi) - math.pi) for k in range(lo, hi + 1)]
    total = math.degrees(sum(turns))
    if total < CORNER_TURN:
        return
    run, m = 0.0, lo
    for k, t in zip(range(lo, hi + 1), turns):
        if run + math.degrees(t) / 2 >= total / 2:
            m = k
            break
        run += math.degrees(t)
    if m == j0 or m < 1 or m > len(P) - 2:
        return
    a["pts"], b["pts"] = P[:m + 1], P[m:]


def lanes_of(t):
    try:
        return int(str(t.get("lanes", "")).split(";")[0])
    except ValueError:
        return None


def is_oneway(t):
    return t.get("oneway") in ("yes", "1", "-1") or t.get("junction") in ("roundabout", "circular")


def city_piece(t, n=None):
    """The game piece for a city road, from its lanes. A count of 5 on a two-way road is
    nearly always 4 plus a turning lane."""
    n = (lanes_of(t) if n is None else n) or 0
    if is_oneway(t):
        return ("Large Oneway" if n >= 6 else "Small 4 Lane 1 Way Road" if n >= 4
                else "Small 3 Lane 1 Way Road" if n == 3 else "Oneway Road")
    return "Large Road" if n >= 6 else "Small 4 Lane Road" if n >= 4 else "Basic Road"


SLIP_CLASSES = {"primary_link", "secondary_link"}
SLIP_MAX = 80.0
SHORT_APPROACH = 120.0


def _slip_lengths(frame, data, slip_set=SLIP_CLASSES, skip=()):
    """For each one-way primary or secondary link, the length of the whole slip road it is part
    of: OpenStreetMap splits a ramp into several ways, at a bridge or an underpass for one, so
    a short way may be a piece of a long ramp. Ways in skip (ids) are left out."""
    k = lambda g: (round(g["lat"], 7), round(g["lon"], 7))
    links = {w["id"]: w for w in data["elements"]
             if "geometry" in w and w.get("tags", {}).get("highway") in slip_set
             and w["tags"].get("oneway") in ("yes", "1", "-1") and w["id"] not in skip}
    at = {}
    for i, w in links.items():
        for g in (w["geometry"][0], w["geometry"][-1]):
            at.setdefault(k(g), []).append(i)
    L = {i: nb.polyline_len([frame.xz(p) for p in w["geometry"]])[-1] for i, w in links.items()}
    total = {}
    for i in links:
        if i in total:
            continue
        group, todo = {i}, [i]
        while todo:
            w = links[todo.pop()]
            for g in (w["geometry"][0], w["geometry"][-1]):
                for j in at[k(g)]:
                    if j not in group:
                        group.add(j); todo.append(j)
        s = sum(L[j] for j in group)
        for j in group:
            total[j] = s
    return total


# Turn links between city roads. OpenStreetMap draws each slip lane and free left turn at a city
# junction as its own one-way link: on SH1 through Te Aro (Karo Drive and Vivian Street) every
# cross street has one or two, and in the game each became a knot of short pieces, black
# triangles and junction nodes a few metres apart, with turns the game couldn't make. A game
# junction makes every turn between the roads that meet at it, so a link whose turn the roads
# can make without it is left out, however long, as long as it is a city link (trunk, primary,
# secondary or tertiary, not one built as a motorway ramp), at grade (no bridge or tunnel on it:
# that is an interchange ramp) and its whole chain is shorter than CITY_LINK_MAX.
CITY_LINK_MAX = 200.0
# A link's turn counts as made when the roads left once it is gone lead from where it leaves to
# where it rejoins without a U-turn, along a way at most TURN_DETOUR longer than the link (round
# a city block at worst); further than that, the link stays.
TURN_DETOUR = 400.0


def city_link_classes(classes):
    """The OpenStreetMap link classes that may be turn links between city roads."""
    return {c + "_link" for c in classes if c in ("trunk", "primary", "secondary", "tertiary")}


def _turn_links(frame, data, taken, classes):
    """The OpenStreetMap ids of the one-way city links that are turn links (see CITY_LINK_MAX):
    at grade, not built as motorway ramps (taken), in a chain shorter than CITY_LINK_MAX."""
    chain = _slip_lengths(frame, data, city_link_classes(classes), skip=taken)
    ways = {w["id"]: w for w in data["elements"] if w.get("id") in chain}
    k = lambda g: (round(g["lat"], 7), round(g["lon"], 7))
    road = main_classes(classes) | {"motorway", "motorway_link"}
    built = {k(g) for w in data["elements"] if "geometry" in w and w["id"] not in chain
             and w.get("tags", {}).get("highway") in road for g in w["geometry"]}
    streets = {k(g) for w in data["elements"] if "geometry" in w and w["id"] not in chain
               and w.get("tags", {}).get("highway") for g in w["geometry"]}
    # the chains again, to see whether any way of one is a bridge or tunnel
    at = defaultdict(set)
    for i, w in ways.items():
        for g in (w["geometry"][0], w["geometry"][-1]):
            at[k(g)].add(i)
    out, seen = set(), set()
    for i in ways:
        if i in seen:
            continue
        group, todo = {i}, [i]
        while todo:
            w = ways[todo.pop()]
            for g in (w["geometry"][0], w["geometry"][-1]):
                for j in at[k(g)]:
                    if j not in group:
                        group.add(j); todo.append(j)
        seen |= group
        level = not any(flagged(ways[j]["tags"], "bridge") or flagged(ways[j]["tags"], "tunnel") for j in group)
        # both ends on roads the build has: a link to a street of a class it leaves out (The
        # Terrace's slip lane to Boulcott Street) is that street's way in, and stays
        ends = [e for j in group for e in (k(ways[j]["geometry"][0]), k(ways[j]["geometry"][-1]))]
        heads = [e for e in ends if ends.count(e) == 1]
        # and no street of its own between them: a pair of links off a main road and back onto
        # it, meeting a side street on the way (Broadway at Cobham Drive), is that street's way in
        # and out
        joints = {e for e in ends if ends.count(e) > 1}
        if (level and chain[i] < CITY_LINK_MAX and len(heads) == 2 and all(e in built for e in heads)
                and not joints & (streets - built)):
            out |= group
    return out


def _slips_needed(frame, data, short, near=frozenset()):
    """Of the short slip lanes (OpenStreetMap ids), those whose turn can't be made any other way
    along the main roads: the start of the slip lane can't reach its end by any other way
    without a U-turn. For a chain with a way in near (the longer turn links, see CITY_LINK_MAX),
    the other way must also be at most TURN_DETOUR longer than the chain. A short slip lane's
    turn that can be made the long way round is left out as before: at the Melling signals,
    keeping slip lanes that only saved a detour broke the junction merge_pairs builds there.
    At Thorndon the
    slip lanes from Aotea Quay were the only way onto the road to the SH1 northbound on-ramp,
    so leaving them out left 15 junctions and the ramp that could be driven out of but not into.
    Slip lanes are taken out one at a time while every turn can still be made, so two slip
    lanes into the same corner don't both stay."""
    k = lambda g: (round(g["lat"], 7), round(g["lon"], 7))
    classes = MAIN_CLASSES | {"motorway", "motorway_link"}
    ways = {w["id"]: w for w in data["elements"]
            if "geometry" in w and w.get("tags", {}).get("highway") in classes and w.get("tags", {}).get("area") != "yes"}

    def arcs(w):
        t = w["tags"]
        ow = t.get("oneway")
        one = ow in ("yes", "1", "-1") or t.get("junction") in ("roundabout", "circular") or (
            t["highway"] in ("motorway", "motorway_link") and ow != "no")
        G = w["geometry"][::-1] if ow == "-1" else w["geometry"]
        # a carriageway pairs.py will merge with the other one into a two-way road is two-way
        if w["id"] in paired:
            one = False
        for a, b in zip(G[:-1], G[1:]):
            d = math.dist(frame.xz(a), frame.xz(b))
            yield k(a), k(b), d
            if not one:
                yield k(b), k(a), d

    # One-way main roads (not links) running beside one the other way, closer than pairs.py's
    # PAIR_GAP at their middles: pairs.py merges such carriageways into one two-way road, so a
    # turn the other way along them can be made in the build. At Featherston Street the slip
    # lane from Thorndon Quay looked like the only way south, but Featherston Street and
    # Thorndon Quay's southbound carriageway become one road there, which makes the turn.
    one_way = {}
    for i, w in ways.items():
        t = w["tags"]
        # (not trunk roads: divided highways stay one-way highway pieces)
        if t["highway"] in ("primary", "secondary") and t.get("oneway") in ("yes", "1", "-1"):
            P = np.array([frame.xz(g) for g in (w["geometry"][::-1] if t["oneway"] == "-1" else w["geometry"])])
            L = nb.polyline_len(P)
            m = np.array([np.interp(L[-1] / 2, L, P[:, 0]), np.interp(L[-1] / 2, L, P[:, 1])])
            d = P[-1] - P[0]
            one_way[i] = (P, m, d / (np.linalg.norm(d) or 1.0))
    paired = set()
    for i, (P, m, d) in one_way.items():
        for j, (Q, n, e) in one_way.items():
            if j != i and float(np.dot(d, e)) < pairs.ANTI and (
                    np.min(np.hypot(*(Q - m).T)) < pairs.PAIR_GAP or np.min(np.hypot(*(P - n).T)) < pairs.PAIR_GAP):
                paired |= {i, j}

    def reach(adj, s, t, limit=math.inf, dist=False):
        """Whether t can be reached from s within limit metres without turning back along the
        road just driven (a U-turn), except at a dead end, where the game's traffic turns."""
        import heapq
        best, todo = {(s, None): 0.0}, [(0.0, s, None)]
        while todo:
            d, u, prev = heapq.heappop(todo)
            if u == t:
                return d if dist else True
            if d > best.get((u, prev), math.inf):
                continue
            out = adj[u]
            for v, l in out:
                if v == prev and len(out) > 1:
                    continue
                if d + l <= limit and d + l < best.get((v, u), math.inf):
                    best[(v, u)] = d + l
                    heapq.heappush(todo, (d + l, v, u))
        return math.inf if dist else False

    # OpenStreetMap often draws one slip lane as several short ways end to end; they are judged
    # as one chain, from where it leaves the other roads to where it joins them again. A chain
    # with an end on no other built road (a slip lane onto a street that isn't built) is left out
    # as before.
    at = defaultdict(set)
    for i, w in ways.items():
        for g in w["geometry"]:
            at[k(g)].add(i)
    def ends(w):
        G = w["geometry"][::-1] if w["tags"].get("oneway") == "-1" else w["geometry"]
        return k(G[0]), k(G[-1])
    short = {i for i in short if i in ways}
    link = {}
    for i in short:
        for e in ends(ways[i]):
            if len(at[e]) == 2 and at[e] <= short:
                link.setdefault(e, set()).update(at[e])
    chains, seen = [], set()
    for i in short:
        if i in seen:
            continue
        group, todo = {i}, [i]
        while todo:
            for e in ends(ways[todo.pop()]):
                for j in link.get(e, ()):
                    if j not in group:
                        group.add(j); todo.append(j)
        seen |= group
        heads = [e for j in group for e in ends(ways[j]) if e not in link]
        if len(heads) == 2 and all(at[e] - group for e in heads):
            starts = {ends(ways[j])[0] for j in group}
            s = next((e for e in heads if e in starts), heads[0])
            t = heads[1] if s == heads[0] else heads[0]
            L = sum(nb.polyline_len([frame.xz(p) for p in ways[j]["geometry"]])[-1] for j in group)
            chains.append((group, s, t, L))
    # Start with every short slip lane in and take them out one at a time, the shortest first,
    # wherever every short slip lane's turn (its own and those already taken out) can still be
    # made without it. What is left is a smallest set that keeps every turn: at Thorndon adding
    # every slip lane whose turn couldn't be made at first kept two ways into the same corner.
    def turns_made(out):
        adj = defaultdict(list)
        for i, w in ways.items():
            if i in out:
                continue
            for a, b, d in arcs(w):
                adj[a].append((b, d))
        return all(reach(adj, s, t, L + TURN_DETOUR if g & near else math.inf) for g, s, t, L in chains)
    out = short - {j for group, _, _, _ in chains for j in group}
    for group, s, t, L in sorted(chains, key=lambda c: (c[3], min(c[0]))):
        if turns_made(out | group):
            out |= group
    if os.environ.get("NET_DEBUG"):
        for group, s, t, L in sorted(chains, key=lambda c: (c[3], min(c[0]))):
            P = frame.xz({"lat": s[0], "lon": s[1]})
            adj = defaultdict(list)
            for i, w in ways.items():
                if i not in out | group:
                    for a, b, d in arcs(w):
                        adj[a].append((b, d))
            print(f"    turn link {sorted(group)} {L:.0f} m at ({P[0]:.0f}, {P[1]:.0f}): "
                  + ("left out" if group <= out else "kept")
                  + f", other way {reach(adj, s, t, 5000, True):.0f} m")
    return short - out


TURNING_LOOP = 90.0   # a cul-de-sac's loop shorter than this round (game metres) is left out


def _self_split(pts, c0, c1):
    """A way that comes back onto itself, cut where it does: (points, clipped at its start,
    clipped at its end) for each part. A cul-de-sac that ends in a loop round a green is one
    OpenStreetMap way whose last point is one of its own earlier points. Every stage of the build
    takes a junction to be a point that two ways share, so the loop's end was never joined to
    its own stem: it stopped 0 to 1.3 m short of it (check_net's gap, 10 on the 1.2x residential
    map, 6 December 2026). The loop is cut in two at its middle as well, so no part starts and
    ends at one point. A loop shorter than TURNING_LOOP round is left out, and the street stops
    at its stem: a turning circle that small is all junction in the game (in the game on
    6 December 2026 Hemlock Street's had a pavement strip across it and Wright Street's crossed
    itself in a figure of eight). A plain closed ring (first point the same as the last and no
    other repeat) is left alone."""
    key = pointkey.key
    first, cuts = {}, set()
    for i, p in enumerate(pts):
        j = first.setdefault(key(p), i)
        if j != i and i - j > 1 and not (j == 0 and i == len(pts) - 1):
            cuts.update((i, j))
    cuts -= {0, len(pts) - 1}
    if not cuts:
        return [(pts, c0, c1)]
    at = [0] + sorted(cuts) + [len(pts) - 1]
    parts = []
    for a, b in zip(at, at[1:]):
        if key(pts[a]) == key(pts[b]):
            s = nb.polyline_len(pts[a:b + 1])
            if s[-1] < TURNING_LOOP or b - a < 3:
                continue
            m = a + min(range(1, b - a), key=lambda i: abs(s[i] - s[-1] / 2))
            parts += [pts[a:m + 1], pts[m:b + 1]]
        else:
            parts.append(pts[a:b + 1])
    return [(P, c0 and key(P[0]) == key(pts[0]), c1 and key(P[-1]) == key(pts[-1])) for P in parts]


def main_road_ways(frame, data, taken, classes=DEFAULT_CLASSES):
    ways, by, slips = [], {}, 0
    wanted = main_classes(classes)
    slip_len = _slip_lengths(frame, data, slip_classes(classes))
    named = _named_main(frame, data)
    # the short slip lanes the rule below would leave out, less those whose turn can't be made
    # any other way
    short = {w["id"] for w in data["elements"]
             if w.get("tags", {}).get("highway") in wanted and "geometry" in w and w["id"] in slip_len
             and nb.polyline_len([frame.xz(p) for p in w["geometry"]])[-1] < SLIP_MAX}
    # and the turn links between city roads (CITY_LINK_MAX), judged the same way, except that a
    # turn link that is not a short slip lane stays where its turn would need a long detour
    turn = _turn_links(frame, data, taken, classes) - named
    near = turn - short
    short |= turn
    needed = _slips_needed(frame, data, short, near)
    for w in data["elements"]:
        t = w.get("tags", {})
        if ((t.get("highway") not in wanted and w["id"] not in named) or "geometry" not in w
                or w["id"] in taken or t.get("area") == "yes"):
            continue
        # a local street closed to cars (a private drive, a lane behind a gate) is left out
        if t.get("highway") in STREET_OSM and w["id"] not in named and closed_to_cars(t):
            continue
        g = w["geometry"][::-1] if t.get("oneway") == "-1" else w["geometry"]
        # a short slip lane cutting the corner of a junction only clutters it: the game's
        # junctions handle the turn. But the short underpass of a long ramp is no slip lane:
        # without it the Gracefield Road on-ramp to Wainuiomata Hill Road stopped dead on
        # both sides of the road it passes under.
        if (w["id"] in short and not (flagged(t, "tunnel") and slip_len.get(w["id"], 0) >= SLIP_MAX)
                and w["id"] not in needed):
            slips += 1
            continue
        kind = city_piece(t)
        lanes = lanes_of(t)
        # the airport terminal's return road runs under the car park building (tunnel=yes,
        # maxheight 2.4) on flat ground: a building passage, built on the ground
        passage = (w["id"] in named and t.get("highway") not in wanted - STREET_OSM
                   and _height_limit(t) < PASSAGE_HEIGHT)
        for pts, c0, c1 in (x for c in frame.clip([frame.xz(p) for p in g]) for x in _self_split(*c)):
            if len(pts) < 2:
                continue
            ways.append({"kind": kind, "pts": pts, "bridge": flagged(t, "bridge"), "osm": w["id"],
                         "tunnel": flagged(t, "tunnel") and t.get("tunnel") != "building_passage" and not passage,
                         "layer": 0 if passage else layer_of(t),
                         "clip_start": c0, "clip_end": c1, "rbt":t.get("junction") in ("roundabout", "circular"),
                         "lanes": lanes, "oneway": is_oneway(t), "tags": t,
                         "link": t.get("highway", "").endswith("_link")})
            by[kind] = by.get(kind, 0.0) + nb.polyline_len(pts)[-1]
    ways = _join_named(ways, named)
    # A short way with more lanes than the road on both sides of it is a junction approach with
    # turning lanes: it keeps the lanes of the road it belongs to, so the piece doesn't change
    # for a few metres.
    ends = {}
    for i, w in enumerate(ways):
        for p in (w["pts"][0], w["pts"][-1]):
            ends.setdefault((round(p[0], 2), round(p[1], 2)), []).append(i)
    smoothed = 0
    for i, w in enumerate(ways):
        if not w["lanes"] or w["rbt"] or nb.polyline_len(w["pts"])[-1] >= SHORT_APPROACH:
            continue
        side = []
        for p in (w["pts"][0], w["pts"][-1]):
            ns = [ways[j]["lanes"] for j in ends[(round(p[0], 2), round(p[1], 2))]
                  if j != i and ways[j]["oneway"] == w["oneway"] and ways[j]["lanes"] and not ways[j]["rbt"]]
            if ns:
                side.append(max(ns))
        if side and w["lanes"] > max(side):
            w["lanes"] = max(side)
            w["kind"] = city_piece(w["tags"], w["lanes"])
            smoothed += 1
    by = {}
    for w in ways:
        by[w["kind"]] = by.get(w["kind"], 0.0) + nb.polyline_len(w["pts"])[-1]
        del w["tags"]
    print(f"  {smoothed} short junction approaches keep the lanes of their road")
    print("  main roads: " + ", ".join(f"{k} {v / 1000:.1f} km" for k, v in sorted(by.items()))
          + f"; {slips} short slip lanes and turn links left out, {len(needed)} kept as the only way to make their turn")
    return ways


LANES = {1: "HighwayRamp", 2: "Two Lane Highway", 3: "Highway", 4: "Four Lane Highway"}
DEFAULT_LANES = {"motorway": 2, "trunk": 2, "motorway_link": 1, "trunk_link": 1}


def piece_for(t):
    """The one-way piece for a way, from its lanes tag."""
    try:
        n = int(str(t.get("lanes", "")).split(";")[0])
    except ValueError:
        n = DEFAULT_LANES.get(t.get("highway", ""), 2)
    return LANES[max(1, min(n, 4))]


def road_kind(t):
    hw = t.get("highway", "")
    if hw == "motorway" and t.get("oneway") != "yes":
        return "TwoWay"   # the Terrace Tunnel and its southern approach
    if t.get("oneway") != "yes":
        return None
    if hw == "motorway":
        return "Highway"
    if hw == "motorway_link":
        return "HighwayRamp"
    if hw == "trunk" and t.get("name") in TRUNK_NAMES and (
            t.get("ref") in ("SH 1", "SH 2") or t.get("name") == "Centennial Highway"):
        return "Highway"   # some Centennial Highway (SH2) ways lack the ref tag
    if hw == "trunk_link":
        return "HighwayRamp?"  # kept only if it joins the network chosen above
    return None


def flagged(t, name):
    return t.get(name) not in (None, "no")


def layer_of(t):
    """OpenStreetMap's layer for a way: which of two crossing lines is above the other. A bridge
    with no layer tag counts as 1 and a tunnel as -1, as mappers mean them."""
    try:
        return int(str(t.get("layer", "")).split(";")[0])
    except ValueError:
        return 1 if flagged(t, "bridge") else (-1 if flagged(t, "tunnel") else 0)


def motorway_ways(frame, data):
    ways = []
    for w in data["elements"]:
        t = w.get("tags", {})
        kind = road_kind(t)
        if not kind or "geometry" not in w:
            continue
        if kind == "Highway":
            kind = piece_for(t)
        elif kind == "HighwayRamp":
            kind = piece_for({**t, "highway": t.get("highway", "motorway_link")})
        elif kind == "HighwayRamp?":
            kind = piece_for(t) + "?"
        for pts, c0, c1 in frame.clip([frame.xz(p) for p in w["geometry"]]):
            ways.append({"kind": kind, "pts": pts, "bridge": flagged(t, "bridge"), "osm": w["id"],
                         "tunnel": flagged(t, "tunnel") and t.get("tunnel") != "building_passage",
                         "layer": layer_of(t), "clip_start": c0, "clip_end": c1,
                         "lanes_fw": int(t.get("lanes:forward", 0) or 0), "lanes_bw": int(t.get("lanes:backward", 0) or 0),
                         "link": t.get("highway", "").endswith("_link")})
    # A two-way motorway (the Terrace Tunnel: 2 lanes northbound, 1 southbound) becomes the
    # game's asymmetric highway, drawn in the direction of its two lanes.
    two = [w for w in ways if w["kind"] == "TwoWay"]
    ways = [w for w in ways if w["kind"] != "TwoWay"]
    while two:
        path = [two.pop(0)]; path[0]["rev"] = False
        grew = True
        while grew:
            grew = False
            hp = path[0]["pts"][-1] if path[0]["rev"] else path[0]["pts"][0]
            tp = path[-1]["pts"][0] if path[-1]["rev"] else path[-1]["pts"][-1]
            for w in list(two):
                for rev in (False, True):
                    a0 = w["pts"][-1] if rev else w["pts"][0]
                    a1 = w["pts"][0] if rev else w["pts"][-1]
                    if a0 == tp:
                        w["rev"] = rev; path.append(w); two.remove(w); grew = True; break
                    if a1 == hp:
                        w["rev"] = rev; path.insert(0, w); two.remove(w); grew = True; break
                if grew:
                    break
        pts, pieces = [], []
        for w in path:
            wp = w["pts"][::-1] if w["rev"] else w["pts"]
            start = len(pts) - 1 if pts else 0
            pts.extend(wp if not pts else wp[1:])
            pieces.append((start, len(pts) - 1, w["tunnel"]))
        L = nb.polyline_len(pts)[-1]
        w0 = path[0]
        fw = w0["lanes_bw"] if w0["rev"] else w0["lanes_fw"]
        bw = w0["lanes_fw"] if w0["rev"] else w0["lanes_bw"]
        if (fw, bw) not in ((2, 1), (1, 2)):
            print(f"  two-way motorway, {L:.0f} m, with {fw} and {bw} lanes: no piece for that, left out")
            continue
        flip = fw == 1
        for i0, i1, tun in (pieces[::-1] if flip else pieces):
            seg = [tuple(q) for q in pts[i0:i1 + 1]]
            ways.append({"kind": "Asymmetric Highway", "pts": seg[::-1] if flip else seg, "bridge": False,
                         "tunnel": tun, "clip_start": False, "clip_end": False})
        print(f"  two-way motorway, {L:.0f} m: 2 lanes one way and 1 the other, built as the asymmetric highway")
    # keep trunk ramps that touch the chosen network
    key = pointkey.key
    core = {key(p) for w in ways if not w["kind"].endswith("?") for p in w["pts"]}
    changed = True
    while changed:
        changed = False
        for w in ways:
            if w["kind"].endswith("?") and any(key(p) in core for p in w["pts"]):
                w["kind"] = w["kind"][:-1]; core |= {key(p) for p in w["pts"]}; changed = True
    return [w for w in ways if not w["kind"].endswith("?")]


# ---------------------------------------------------------------- railways
# Passenger and freight lines: OpenStreetMap usage main or branch, without yards, sidings or spurs.
RAIL_KINDS = {"Train Track": dict(ground="Train Track", elevated="Train Track Elevated", tunnel="Train Track Tunnel",
                                  slope="Train Track Slope", grade=0.04, colour=(40, 110, 240))}
# The lengths below describe the real track layout, so they are real metres and railway_ways
# multiplies them by the map's scale: on the 1.5x map two tracks 15 m apart are 22 m apart in the
# game and are still one double-track line. STEP and the few-sample allowances in railway_ways
# are game metres (how finely the lines are sampled); the angles need no scale.
RAIL_PAIR_GAP = 20.0  # tracks closer together than this become one line of the double-track piece (real m)
STEP = 4.0          # sample spacing when comparing tracks (game m)
RAIL_TURN = 30.0    # sharpest turn, in degrees, where two tracks are joined into one line
SHALLOW = 12.0      # a turn this gentle, in degrees, is as a real turnout leaves the line
TOUCH = 12.0        # a track this close to a kept line runs beside it as one of its tracks (real m:
                    # where a diverging track is still beside the line, near its real turnout)
FOLLOW = 200.0      # how far back along its own track a run may follow to where it meets a kept line
                    # (real m: the distance from the turnout to where the tracks part)
JOIN_REACH = 120.0  # longest straight link from a run's free end onto a kept line (real m: the gap
                    # in OpenStreetMap's track between the run's end and the line it leaves)
MIN_RUN = 60.0      # a shorter stretch of track apart from the kept lines is left out (real m: a
                    # stretch where the tracks only spread a little; scaled, it is never shorter in
                    # the game than at true scale, so it stays a buildable piece)
SIDE_GAP = 100.0    # a track that rejoins the line it left, never straying further than this, is
                    # left out (real m)


def _unit(v):
    n = math.hypot(v[0], v[1])
    return (v[0] / n, v[1] / n) if n > 1e-9 else (0.0, 0.0)


def _turn(u, v):
    """The angle in degrees between two directions."""
    u, v = _unit(u), _unit(v)
    return math.degrees(math.acos(max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1]))))


PARALLEL = math.cos(math.radians(20.0))   # tracks this close to the same direction run side by side


def _tangents(P):
    T = np.gradient(np.asarray(P, float), axis=0) if len(P) > 1 else np.array([[1.0, 0.0]])
    return T / np.maximum(np.hypot(T[:, 0], T[:, 1]), 1e-9)[:, None]


def _heading(pts, at_start, span=12.0):
    """The direction a line leaves through one of its ends, from its last span metres."""
    seq = pts if at_start else pts[::-1]
    p, q = seq[0], seq[-1]
    for r in seq[1:]:
        q = r
        if math.hypot(r[0] - p[0], r[1] - p[1]) >= span:
            break
    return _unit((p[0] - q[0], p[1] - q[1]))


def railway_ways(frame, data):
    """OpenStreetMap draws each track of a double-track line separately, and splits a line into
    separate pieces at every bridge and tunnel. The game's train track piece carries two tracks,
    so keep one line per route: join the pieces of each track end to end where the track runs
    on smoothly, take the tracks longest first, drop the parts that run beside a track already
    kept and the same way, and join what remains onto the kept track the way a turnout does, at
    a gentle angle. A track that crosses a kept one at an angle is kept whole; a track that
    leaves a kept line and comes back to it, never far away, is left out.

    Set RAIL_DEBUG=1 in the environment to print each track and how its ends were joined."""
    # the track layout's lengths in game metres on this map (see RAIL_PAIR_GAP to SIDE_GAP)
    pair_gap, touch, follow = RAIL_PAIR_GAP * frame.scale, TOUCH * frame.scale, FOLLOW * frame.scale
    join_reach, min_run, side_gap = JOIN_REACH * frame.scale, MIN_RUN * frame.scale, SIDE_GAP * frame.scale
    pieces = []
    for w in data["elements"]:
        t = w.get("tags", {})
        if (t.get("railway") != "rail" or "geometry" not in w or t.get("usage") not in ("main", "branch")
                or t.get("service") in ("yard", "siding", "spur", "crossover")):
            continue
        for pts, c0, c1 in frame.clip([frame.xz(p) for p in w["geometry"]]):
            pieces.append({"pts": pts, "flag": (flagged(t, "bridge"), flagged(t, "tunnel"), layer_of(t)),
                           "c0": c0, "c1": c1})

    # join pieces that meet end to end where nothing else meets
    key = pointkey.key
    ends = {}
    for i, pc in enumerate(pieces):
        ends.setdefault(key(pc["pts"][0]), []).append(i); ends.setdefault(key(pc["pts"][-1]), []).append(i)
    used, chains, sharp = set(), [], 0
    for i in range(len(pieces)):
        if i in used:
            continue
        used.add(i)
        verts = list(pieces[i]["pts"]); flags = [pieces[i]["flag"]] * (len(verts) - 1)
        c0, c1 = pieces[i]["c0"], pieces[i]["c1"]
        for forward in (True, False):
            while True:
                tip = key(verts[-1] if forward else verts[0])
                nxt = [j for j in ends.get(tip, []) if j not in used]
                if len(ends.get(tip, [])) != 2 or len(nxt) != 1:
                    break
                j = nxt[0]; pj = list(pieces[j]["pts"])
                if forward and key(pj[0]) != tip or not forward and key(pj[-1]) != tip:
                    pj = pj[::-1]
                # only a gentle bend carries a train from one piece onto the next
                if _turn(_heading(verts, not forward), [-c for c in _heading(pj, forward)]) > RAIL_TURN:
                    sharp += 1
                    break
                used.add(j)
                if forward:
                    verts += pj[1:]; flags += [pieces[j]["flag"]] * (len(pj) - 1)
                    c1 = pieces[j]["c1"] if key(pieces[j]["pts"][0]) == tip else pieces[j]["c0"]
                else:
                    verts = pj[:-1] + verts; flags = [pieces[j]["flag"]] * (len(pj) - 1) + flags
                    c0 = pieces[j]["c0"] if key(pieces[j]["pts"][-1]) == tip else pieces[j]["c1"]
        s = nb.polyline_len(verts); P = np.array(verts)
        ss = np.append(np.arange(0, s[-1], STEP), s[-1])
        S = np.stack([np.interp(ss, s, P[:, 0]), np.interp(ss, s, P[:, 1])], 1)
        edge = np.clip(np.searchsorted(s, ss, side="right") - 1, 0, len(flags) - 1)
        chains.append({"S": S, "F": [flags[e] for e in edge], "L": s[-1], "clip_start": c0, "clip_end": c1})
    chains.sort(key=lambda c: -c["L"])

    kept = []                  # [array of points, list of (bridge, tunnel) per point]
    def nearest(p):
        best = (np.inf, None, None)
        for li, (K, _) in enumerate(kept):
            d = np.hypot(K[:, 0] - p[0], K[:, 1] - p[1]); j = int(np.argmin(d))
            if d[j] < best[0]:
                best = (d[j], li, j)
        return best
    def kept_point(li, j):
        K = kept[li][0]
        if j <= 3:              # close to the end of the kept line: meet it at its end
            j = 0
        elif j >= len(K) - 4:
            j = len(K) - 1
        return tuple(K[j])

    def join_run(S, keep, i0, i1, at_start):
        """How the free end of the run S[i0:i1+1] joins a kept line: (how, i0, i1, points to
        add at that end), or None to leave it apart. First follow the run's own track back the
        way it came, up to FOLLOW metres, to where it runs right beside a kept line, which is
        where the real turnout is. Failing that, a straight link onto the nearest kept point
        that both the run and the kept line reach with a turn under RAIL_TURN."""
        step = -1 if at_start else 1
        k = i0 if at_start else i1
        for n in range(1, int(follow / STEP) + 1):
            kk = k + step * n
            if kk < 0 or kk >= len(S) or keep[kk]:
                break
            d, li, j = nearest(S[kk])
            if d <= touch:
                K = kept[li][0]
                tau = K[min(j + 1, len(K) - 1)] - K[max(j - 1, 0)]
                here = S[max(kk - 2, 0)] - S[min(kk + 2, len(S) - 1)]
                if min(_turn(here, tau), _turn(here, -tau)) <= RAIL_TURN:
                    # stop a few samples short, so the last step onto the kept line is a long
                    # shallow one rather than a short sideways hop
                    e = k + step * max(0, n - int(math.ceil(d / (STEP * math.tan(math.radians(15))))))
                    i0, i1 = (e, i1) if at_start else (i0, e)
                    return ("followed its track to a turnout", i0, i1, [kept_point(li, j)], li)
                break
        p = S[k]
        run = [tuple(q) for q in S[i0:i1 + 1]]
        u = _heading(run, at_start)
        best = None
        for li, (K, _) in enumerate(kept):
            v = K - p
            d = np.hypot(v[:, 0], v[:, 1])
            for j in np.nonzero(d <= join_reach)[0]:
                if d[j] < 3.0:
                    a1 = a2 = 0.0
                else:
                    tau = K[min(j + 1, len(K) - 1)] - K[max(j - 1, 0)]
                    a1 = _turn(u, v[j])
                    a2 = min(_turn(v[j], tau), _turn(v[j], -tau))
                # the nearest point reached at a shallow angle, like a real turnout, or failing
                # that the point reached at the gentlest angle
                a = max(a1, a2)
                score = (0, d[j]) if a <= SHALLOW else (1, a)
                if a <= RAIL_TURN and (best is None or score < best[0]):
                    best = (score, li, j)
        if best is None:
            return None
        return ("linked at a gentle angle", i0, i1, [kept_point(best[1], best[2])], best[1])

    out, joins, head, tail = [], defaultdict(int), None, None
    for c in chains:
        S = c["S"]
        if kept:
            # a point is the other track of a kept line when it runs close beside it and the
            # same way; where one line crosses another at an angle, both are kept
            allK = np.concatenate([K for K, _ in kept])
            allT = np.concatenate([_tangents(K) for K, _ in kept])
            T = _tangents(S)
            keep = np.ones(len(S), bool)
            for i, p in enumerate(S):
                near = np.hypot(allK[:, 0] - p[0], allK[:, 1] - p[1]) <= pair_gap
                if near.any() and np.max(np.abs(allT[near] @ T[i])) >= PARALLEL:
                    keep[i] = False
            # padded with the end values, so the smoothing doesn't eat a line's last samples as
            # if the line went on unkept: on the 1.2x map the Tawa No. 2 tunnel lost its last
            # sample at the north edge, and with it the flag that keeps a cut-off tunnel
            # underground, so it came up 90 m in 128 m at the edge (6 December 2026)
            pad = 4
            keep = np.pad(keep, pad, mode="edge")
            keep = nd.binary_opening(nd.binary_closing(keep, iterations=2), iterations=2)[pad:-pad]
        else:
            keep = np.ones(len(S), bool)
        lab, n = nd.label(keep)
        if os.environ.get("RAIL_DEBUG"):
            print(f"  chain {c['L']:.0f} m ({S[0][0]:.0f},{S[0][1]:.0f})->({S[-1][0]:.0f},{S[-1][1]:.0f}), runs: "
                  + ", ".join(f"({S[i][0]:.0f},{S[i][1]:.0f})->({S[j][0]:.0f},{S[j][1]:.0f})"
                              for i, j in ((np.nonzero(lab == r)[0][0], np.nonzero(lab == r)[0][-1])
                                           for r in range(1, n + 1))))
        for r in range(1, n + 1):
            idx = np.nonzero(lab == r)[0]; i0, i1 = idx[0], idx[-1]
            if (i1 - i0 + 1) * STEP < min_run:
                continue
            # join each free end of the run onto the line it left or rejoins, the way a turnout
            # does: at a gentle angle, never by turning sharply onto the nearest point
            onto = []
            for at_start in (True, False):
                if (at_start and i0 == 0) or (not at_start and i1 == len(S) - 1):
                    continue
                how = join_run(S, keep, i0, i1, at_start)
                if os.environ.get("RAIL_DEBUG"):
                    e = S[i0 if at_start else i1]
                    print(f"    run end at ({e[0]:.0f},{e[1]:.0f}), run {(i1 - i0) * STEP:.0f} m: "
                          + (how[0] + f" at ({how[3][0][0]:.0f},{how[3][0][1]:.0f})" if how else "left apart"))
                if how is None:
                    joins["left apart"] += 1
                    continue
                joins[how[0]] += 1
                i0, i1, extra = how[1], how[2], how[3]
                onto.append(how[4])
                if at_start:
                    head = extra
                else:
                    tail = extra
            run = [tuple(p) for p in S[i0:i1 + 1]]; fl = list(c["F"][i0:i1 + 1])
            if head and tail and len(set(onto)) == 1:
                # a track that leaves a kept line and rejoins the same line, never going far
                # from the kept lines, is the other track of a line already built, spread apart
                # for a while: at Ngauranga the two Wairarapa Line tracks run either side of
                # the main trunk line. The game's piece already carries two tracks, and building
                # this one as well only adds a third line, which then has to cross the others.
                allK = np.concatenate([K for K, _ in kept])
                far = max(np.min(np.hypot(allK[:, 0] - p[0], allK[:, 1] - p[1])) for p in run)
                if far <= side_gap:
                    joins["beside its own line, left out"] += 1
                    head = tail = None
                    continue
            if head:
                run = head + run; fl = [fl[0]] * len(head) + fl
            if tail:
                run = run + tail; fl = fl + [fl[-1]] * len(tail)
            head = tail = None
            kept.append([np.array(run), fl])
            # one way per stretch of the same bridge or tunnel flag
            cuts = [0] + [k for k in range(1, len(fl)) if fl[k] != fl[k - 1]] + [len(run) - 1]
            for a, b in zip(cuts[:-1], cuts[1:]):
                if b <= a:
                    continue
                out.append({"kind": "Train Track", "pts": run[a:b + 1], "bridge": fl[a][0], "tunnel": fl[a][1],
                            "layer": fl[a][2],
                            "clip_start": c["clip_start"] and i0 == 0 and a == 0,
                            "clip_end": c["clip_end"] and i1 == len(S) - 1 and b == len(run) - 1})
    # a run that joins the middle of a kept line meets one of its points, since kept lines are
    # sampled every STEP metres
    print(f"  railway pieces: {sharp} sharp bend(s) between pieces left unjoined; free ends of "
          "branching tracks: " + ", ".join(f"{v} {k}" for k, v in sorted(joins.items())))
    return out


CONSTRUCTION = os.path.join(nb.ROOT, "cache", "osm", "roads_construction.json")
GAP_FILL = 120.0   # roads under construction this long or shorter, in all, that join built roads are built
                   # (real metres, so times the map's scale in the game)


def construction_gaps(frame, data):
    """Roads drawn as under construction that close a short gap between roads the build has.
    During the RiverLink works OpenStreetMap draws the High Street and Queens Drive junction in
    Lower Hutt (three ways of about 19 m) as highway=construction, which the roads download
    leaves out, so High Street had a 100 m hole with both ends and Queens Drive stopping dead.
    A group of such ways (joined end to end) is built as the class it is being built as when it
    is GAP_FILL long or shorter in all, has no opening date and isn't closed, and meets at least
    two vertices of roads of the classes built. A longer group is a new road (the new Melling
    interchange opens in 2029) and stays out. Returns them as OpenStreetMap ways ready to add to
    data["elements"]; the file comes from make_map.py and is optional."""
    if not os.path.exists(CONSTRUCTION):
        return []
    con = json.load(open(CONSTRUCTION, encoding="utf-8"))["elements"]
    k = lambda g: (round(g["lat"], 7), round(g["lon"], 7))
    built = {k(g) for w in data["elements"] if w.get("tags", {}).get("highway") in MAIN_CLASSES | DRIVE_LINKS
             for g in w.get("geometry", ())}
    cand = [w for w in con if "geometry" in w and len(w["geometry"]) >= 2
            and w.get("tags", {}).get("construction") in MAIN_CLASSES
            and "opening_date" not in w["tags"] and w["tags"].get("access") not in ("no", "private")]
    at = defaultdict(list)
    for i, w in enumerate(cand):
        for g in (w["geometry"][0], w["geometry"][-1]):
            at[k(g)].append(i)
    out, seen = [], set()
    for i in range(len(cand)):
        if i in seen:
            continue
        group, todo = {i}, [i]
        while todo:
            w = cand[todo.pop()]
            for g in (w["geometry"][0], w["geometry"][-1]):
                for j in at[k(g)]:
                    if j not in group:
                        group.add(j); todo.append(j)
        seen |= group
        length = sum(nb.polyline_len([frame.xz(g) for g in cand[j]["geometry"]])[-1] for j in group)
        meets = {k(g) for j in group for g in (cand[j]["geometry"][0], cand[j]["geometry"][-1])} & built
        if length > GAP_FILL * frame.scale or len(meets) < 2:
            continue
        for j in group:
            w = dict(cand[j]); t = dict(w["tags"])
            t["highway"] = t.pop("construction")
            w["tags"] = t
            out.append(w)
    if out:
        print(f"  {len(out)} short way(s) under construction close gaps in built roads: "
              + ", ".join(sorted({w['tags'].get('name') or str(w['id']) for w in out})))
    return out


RAIL_CLOSED = os.path.join(nb.ROOT, "cache", "osm", "rail_closed.json")


def closed_rail(data):
    """Main and branch railway closed for works, as the railway it is. OpenStreetMap draws the
    Melling line from Western Hutt to Melling as railway=construction with disused:railway=rail,
    closed until 2028 for the RiverLink and Melling interchange works; the track is there and the
    line reopens to Melling, so the map has it. The file comes from make_map.py and is optional."""
    if not os.path.exists(RAIL_CLOSED):
        return []
    have = {w.get("id") for w in data["elements"]}
    out = []
    for w in json.load(open(RAIL_CLOSED, encoding="utf-8"))["elements"]:
        t = w.get("tags", {})
        if (w.get("id") in have or "geometry" not in w or t.get("disused:railway") != "rail"
                or t.get("usage") not in ("main", "branch")):
            continue
        w = dict(w); t = dict(t)
        t["railway"] = "rail"
        w["tags"] = t
        out.append(w)
    if out:
        print(f"  {len(out)} railway way(s) closed for works built as track: "
              + ", ".join(sorted({w['tags'].get('name') or str(w['id']) for w in out})))
    return out


DRIVE_LINKS = {"motorway", "motorway_link"}


LOOP_MAX = 12.0      # tag_loops(): the largest mean radius of a loop taken as a roundabout (real metres)


def tag_loops(data):
    """Small one-way loops of street drawn as one closed way with no junction tag are roundabouts.

    OpenStreetMap draws some mini-roundabouts round a tree, and some turning circles at the end
    of a cul-de-sac, as a closed one-way way without junction=roundabout. Left as an ordinary
    one-way street, a loop 13 m across can't be laid with pieces 16 m wide: the two rings on
    Tennyson Street in Lower Hutt (5902,4975 and 5937,5058 on the true-scale map) were dropped
    with the divided street between them, so High Street, Manchester Street and both halves of
    Tennyson Street stopped a few metres from each other, unjoined; the turning circle of Wi
    Hape Pakau Place (7334,4843) came out as three pinched pieces lying over each other. Tagged
    here (in memory only), roundabout.py treats them as it does the tagged ones, and redraws
    them at a size the game can build (the Tennyson Street rings come out about 35 m across,
    the turning circle as a loop of three pieces with no pinch). A loop that isn't round keeps
    its shape, so it is left untagged. Returns how many were tagged."""
    n = 0
    for w in data["elements"]:
        t, g = w.get("tags", {}), w.get("geometry")
        if t.get("highway") not in STREET_CLASSES | {"unclassified", "tertiary"} or t.get("junction") or not g or len(g) < 5:
            continue
        if (g[0]["lat"], g[0]["lon"]) != (g[-1]["lat"], g[-1]["lon"]):
            continue
        if t.get("oneway") not in ("yes", "true", "1", "-1") or t.get("area") == "yes" or closed_to_cars(t):
            continue
        k = math.cos(math.radians(g[0]["lat"]))
        P = [(q["lon"] * nb.M_PER_DEG * k, q["lat"] * nb.M_PER_DEG) for q in g[:-1]]
        cx, cz = sum(p[0] for p in P) / len(P), sum(p[1] for p in P) / len(P)
        rr = [math.hypot(p[0] - cx, p[1] - cz) for p in P]
        r0 = sum(rr) / len(rr)
        if r0 > LOOP_MAX or (r0 >= roundabout.DOT_RADIUS and (sum((v - r0) ** 2 for v in rr) / len(rr)) ** 0.5 > roundabout.ROUND * r0):
            continue
        w["tags"] = dict(t, junction="roundabout")
        n += 1
    return n


def pick_lines(frame, classes=DEFAULT_CLASSES, stubs=False):
    """The first stage of the build: the motorways, main roads, tunnels, local roads at
    interchanges and railways from the OpenStreetMap data, as (roads, rails) in game coordinates,
    with divided roads merged and roundabouts redrawn. It needs only the frame's position and
    scale, not its heights. classes are the road classes to build (see ROAD_CLASSES): with only
    "motorway", no main roads at all. Roundabouts with fewer than three roads built on them get
    their side streets (ring_arms). With stubs, the main roads' loose ends get their streets
    (end_stubs). Cached by main() (see buildcache.py)."""
    data = json.load(open(os.path.join(nb.ROOT, "cache", "osm", "roads.json"), encoding="utf-8"))
    if stubs:
        # (the versions only: the default build's files stay as they are)
        loops = tag_loops(data)
        print(f"  {loops} small one-way loop(s) of street with no roundabout tag taken as roundabouts")
    data["elements"] += construction_gaps(frame, data)
    data["elements"] += closed_rail(data)
    roads = motorway_ways(frame, data)
    if main_classes(classes):
        roads += main_road_ways(frame, data, {w.get("osm") for w in roads}, classes)
    roads += tunnel_roads(frame, data, roads)
    roads += link_roads(frame, data, roads)
    roads += ring_arms(frame, data, roads)
    if stubs:
        roads += end_stubs(frame, data, roads)
    # only on the versions with local streets: on the default build of the true-scale map it took
    # the short piece at Hawkestone Street away but left another on the ramp beside it, and a wall
    if set(classes) - set(DEFAULT_CLASSES) and os.environ.get("NET_FORKED_ENDS", "1") != "0":
        roads = prune_forked_ends(roads, frame.scale)
    roads = prune_links(roads, frame.scale)
    roads = one_sided_returns(frame, data, roads, streets=bool(set(classes) - set(DEFAULT_CLASSES)))
    roads = pairs.merge_pairs(roads, frame)
    roads = roundabout.roundabouts(roads, frame.scale)
    roads = join_flares(roads, frame.scale)
    roads = prune_stubs(roads)
    streets = bool(set(classes) - set(DEFAULT_CLASSES))
    if streets:
        roads = one_way_ends(roads)
        # merging the divided roads can make a one-sided road of its own (Hinemoa Street's two
        # carriageways became one two-way road that only a one-way road leaves), so look again
        roads = one_sided_returns(frame, data, roads, streets=True)
    roads = dead_arrivals(frame, data, roads)
    roads = drop_islands(roads, frame.scale, whole=streets)
    rails = railway_ways(frame, data)
    return roads, rails


def make_room(roads, rails, real=None, scale=1.0, ease=False):
    """The second stage: make room for the game's pieces, and lift one line over the other where
    two cross. Takes the first stage's (roads, rails) and gives back the same pair, moved. The
    pure part of the build that takes longest. Cached by main() (see buildcache.py). real is the
    real structure (realstruct.Real), which sizes the bridges at crossings, or None for the full
    reach everywhere (separate.fix_crossings). scale is the map's, for drop_islands. With ease,
    street bends too tight for the game's pieces are opened out (tightbend.py); the default
    build leaves it off, so its files stay as they are."""
    ways = fillet.fillet(roads + rails)
    if ease:
        ways = tightbend.ease(ways)
    ways = sep.fix_crossings(unhook(sep.separate(ways)), real)
    # separate() can still tear a short street stub off its ramp (Pomare, step 1 of the round 3
    # plan), so look for islands again once the lines have moved; rails are left as they are
    roads = drop_islands([w for w in ways if w["kind"] in ROAD_KINDS], scale, whole=ease)
    rails = [w for w in ways if w["kind"] in RAIL_KINDS]
    return roads, rails


def open_forks(roads, rails, frame):
    """A stage after make_room, for the versions with local streets: the shallow forks of streets
    opened out (splay.py), against the land's heights. Cached by main() (see buildcache.py)."""
    ways = splay.splay(roads + rails, frame.ground)
    return [w for w in ways if w["kind"] in ROAD_KINDS], [w for w in ways if w["kind"] in RAIL_KINDS]


def merge_junctions(frame, roads, rails):
    """A stage before the wall trials, for the versions with local streets: street junctions
    really closer together than the game's pieces allow made one or moved apart
    (junctionmerge.py), only where a trial build of the roads, which writes nothing, leaves a
    piece eaten by its junctions; everywhere else the lines stay as they are. Returns the roads.
    Cached by main() (see buildcache.py)."""
    rail_cross = [w["pts"] for w in roads if not w["bridge"]]
    road_cross = [w["pts"] for w in rails if not w["bridge"]]
    rails3d = nb.build(frame, rails, RAIL_KINDS, ["Train Track"], "(a trial)", "railways (for the trial)",
                       also_cross=rail_cross, write=False) if rails else []
    lines = nb.build(frame, roads, ROAD_KINDS, ROAD_PRIORITY, "(a trial)", "roads (a trial, to find the junctions too close)",
                     also_cross=road_cross, others3d=rails3d, write=False)
    return junctionmerge.merge(roads, lambda w: ROAD_KINDS[w["kind"]]["ground"], frame.ground,
                               at=junctionmerge.eaten(lines))


def street_walls(frame, roads, rails, out="(a trial)", region=None, check=None):
    """The streets left on a wall above another piece once the heights have settled, from a
    trial build of the roads that writes nothing: wallpush.find's asks and places, which are
    plain data, so main() keeps them in the build cache.

    region: None for the whole map, or (the indices of the roads to build, the points the
    walls must lie near, how near, the railways to build): a later round's trial builds only
    the streets around those the last round moved and keeps only the walls close to them, well
    inside the edge of what it built, where a street cut off by the edge has no junction
    beyond it to settle against.

    check: None, or the heightmap the trial is checked on (wallpush.VERIFY): the trial's two
    files are then written to a scratch folder and checked as check_net checks the finished
    files, and the problems are returned too, as plain dicts (type, x, z, higher, intrude)."""
    if check is not None:
        import contextlib, io, shutil, tempfile
        import check_net as cn
        tmp = tempfile.mkdtemp(prefix="wallround_")
        try:
            paths = [os.path.join(tmp, "roads.xml"), os.path.join(tmp, "railways.xml")]
            rail_cross = [w["pts"] for w in roads if not w["bridge"]]
            road_cross = [w["pts"] for w in rails if not w["bridge"]]
            rails3d = nb.build(frame, rails, RAIL_KINDS, ["Train Track"], paths[1], "railways (for the trial)",
                               also_cross=rail_cross) if rails else []
            trial, index = wallpush.trial_ways(roads)
            lines = nb.build(frame, trial, ROAD_KINDS, ROAD_PRIORITY, paths[0],
                             "roads (a trial, to find the streets left on walls, checked)",
                             also_cross=road_cross, others3d=rails3d)
            asks, places = wallpush.find(lines, index, frame.scale)
            with contextlib.redirect_stdout(io.StringIO()):
                probs = cn.check(cn.load_xml([p for p in paths if os.path.exists(p)]), check)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        keys = ("type", "x", "z", "higher", "intrude")
        return asks, places, [{k: p[k] for k in keys if k in p} for p in probs]
    if region is not None:
        keep, near_pts, near, rail_keep = region
        roads_in = [roads[i] for i in keep]
        rails = [rails[i] for i in rail_keep]
    else:
        roads_in, keep = roads, list(range(len(roads)))
    rail_cross = [w["pts"] for w in roads_in if not w["bridge"]]
    road_cross = [w["pts"] for w in rails if not w["bridge"]]
    rails3d = nb.build(frame, rails, RAIL_KINDS, ["Train Track"], out, "railways (for the trial)",
                       also_cross=rail_cross, write=False) if rails else []
    trial, index = wallpush.trial_ways(roads_in)
    index = {k: keep[i] for k, i in index.items()}       # back to the place in the whole list
    title = ("roads (a trial, to find the streets left on walls)" if region is None
             else f"roads (a local trial round the moved streets: {len(roads_in)} of {len(roads)} ways)")
    lines = nb.build(frame, trial, ROAD_KINDS, ROAD_PRIORITY, out, title,
                     also_cross=road_cross, others3d=rails3d, write=False)
    asks, places = wallpush.find(lines, index, frame.scale)
    if region is not None:
        from scipy.spatial import cKDTree
        tree = cKDTree(np.asarray(near_pts, float))
        asks = [a_ for a_ in asks if tree.query(a_[1])[0] <= near]
        places = [p for p in places if tree.query((p["x"], p["z"]))[0] <= near]
    return asks, places


VERIFY_TRIALS = 3      # judged trials a round's moves get before the clusters still failing are dropped


def verified_walls(frame, roads, rails, a, suffix, tag, real):
    """wallpush's rounds with every move judged (wallpush.VERIFY): each round's trial is of the
    whole map and checked as the finished files are, and the trial after a round's moves judges
    them against the one before, cluster by cluster (wallpush.judge). A cluster that fails is
    laid again with the shorter taper (wallpush.VERIFY_TAPER), and dropped if it fails with that
    too; a dropped cluster's places are asked for no more in later rounds, and one with the
    shorter taper keeps it. One more trial than there are rounds judges the last round's moves.
    Returns the roads, the ways to build as wall decks and whether any way moved."""
    from scipy.spatial import cKDTree
    hm = os.path.join(nb.ROOT, a.heightmap)
    def trial(ways):
        return buildcache.cached(
            "wallround", [buildcache.data_hash((ways, rails)), buildcache.file_hash(hm),
                          repr((a.lat, a.lon, a.scale, suffix)),
                          repr(sorted((k, v) for k, v in os.environ.items() if k.startswith("NET_")))]
                         + realstruct.input_hashes(),
            [("make_networks", "street_walls"), ("netbuild", "build"), ("netbuild", "Frame"), ("wallpush", "find"),
             ("wallpush", "trial_ways"), ("check_net", "check"), ("check_net", "load_xml")],
            lambda: street_walls(frame, ways, rails, check=hm), use=a.cache, tag=tag)
    def near(p, pts):
        return bool(pts) and float(cKDTree(np.asarray(pts, float)).query(p)[0]) <= wallpush.VERIFY_NEAR
    quiet = lambda *_: None
    first, any_moved = roads, False
    refused, shorter = [], []      # ask points of dropped clusters, and of those with the shorter taper
    asks, places, probs = trial(roads)
    unmoved = probs
    print(f"  wall moves checked: the trial before any move has {len(probs)} problem(s)")
    for rnd in range(wallpush.ROUNDS):
        asks = [q for q in asks if not near(q[1], refused)]
        cl = wallpush.clusters(asks)
        tapers = {q[3]: wallpush.VERIFY_TAPER for q in asks if near(q[1], shorter)}
        state = {c: "full" for c in set(cl.values())}
        for q in asks:
            if q[3] in tapers:
                state[cl[q[3]]] = "short"
        before, was = roads, probs
        roads, moved = wallpush.move(before, asks, places, others=rails, first=first, scale=a.scale, tapers=tapers)
        if not moved:
            break
        any_moved = True
        realstruct.annotate([roads[i] for i in moved], real)
        for attempt in range(VERIFY_TRIALS):
            asks_n, places_n, probs_n = trial(roads)
            bad, kept, notes, zs = [], 0, [], wallpush.zones(before, roads, moved, asks, cl)
            for c, z in sorted(zs.items()):
                keep, gone, new, lower = wallpush.judge(z, was, probs_n, unmoved)
                if keep:
                    kept += 1
                    continue
                bad.append(c)
                cx, cz = z.mean(0)
                notes.append(f"({cx:.0f}, {cz:.0f}) {state[c]}: "
                             + ", ".join(f"{wallpush.fault_kind(p)} ({p['x']:.0f}, {p['z']:.0f})" for p in gone) + " gone; "
                             + ", ".join(f"{wallpush.fault_kind(p)} ({p['x']:.0f}, {p['z']:.0f})" for p in new) + " new")
            print(f"  wall moves, round {rnd + 1}, trial {attempt + 1}: {kept} cluster(s) of moves kept, "
                  f"{len(bad)} make the faults near them worse or only trade them"
                  + "".join(f"\n    {n}" for n in notes))
            if not bad:
                break
            last = attempt == VERIFY_TRIALS - 1
            dropped_zones = []
            for c in bad:
                mine = [q for q in asks if cl[q[3]] == c]
                if state[c] == "full" and not last:
                    # first the shorter taper
                    state[c] = "short"
                    shorter += [q[1] for q in mine]
                    tapers.update({q[3]: wallpush.VERIFY_TAPER for q in mine})
                elif state[c] == "short" and not last:
                    # then half the move, on the usual taper
                    state[c] = "half"
                    for q in mine:
                        tapers.pop(q[3], None)
                    asks = wallpush.scale_asks(before, asks, [q[1] for q in mine], 0.5)
                else:
                    state[c] = "dropped"
                    refused += [q[1] for q in mine]
                    dropped_zones.append(zs[c])
            asks = [q for q in asks if state[cl[q[3]]] != "dropped"]
            print(f"  wall moves, round {rnd + 1}: laid again, "
                  + ", ".join(f"{sum(1 for s in state.values() if s == k)} {w}" for k, w in
                              (("short", f"with the {wallpush.VERIFY_TAPER:g} m taper"), ("half", "halved"), ("dropped", "dropped"))))
            roads, moved = wallpush.move(before, asks, places, others=rails, first=first, scale=a.scale,
                                         tapers=tapers, log=quiet)
            realstruct.annotate([roads[i] for i in moved], real)
            if last and dropped_zones:
                # the clusters dropped after the last judged trial stand as they did before the
                # round, so their faults are the trial before's (and no later round asks there)
                dz = cKDTree(np.concatenate(dropped_zones))
                inside = lambda p: bool(np.isfinite(dz.query((p["x"], p["z"]), distance_upper_bound=wallpush.VERIFY_IN)[0]))
                probs_n = [p for p in probs_n if not inside(p)] + [p for p in was if inside(p)]
        asks, places, probs = asks_n, places_n, probs_n
    # the streets left on their real line on a wall, as the last trial has them
    walled = {wi for p in places if p.get("left") for wi in p["ways"] if wi is not None}
    print(f"  wall moves checked: the last trial has {len(probs)} problem(s) ({len(unmoved)} before any move), "
          f"{len(refused)} ask(s) dropped")
    return roads, walled, any_moved


WALL_LOCAL = os.environ.get("NET_WALL_LOCAL", "1") != "0"     # trials after the first build only round the moved streets
WALL_LOCAL_OUT = float(os.environ.get("NET_WALL_LOCAL_OUT", "300"))   # ... every way with a point this near one
WALL_LOCAL_IN = float(os.environ.get("NET_WALL_LOCAL_IN", "60"))      # ... and keep the walls this near one


def wall_region(roads, rails, moved):
    """The local trial's region round the moved roads (street_walls' region)."""
    from scipy.spatial import cKDTree
    pts = np.asarray([p for i in moved for p in roads[i]["pts"]], float)
    tree = cKDTree(pts)
    def near(w, r):
        return bool(np.isfinite(tree.query(np.asarray(w["pts"], float), distance_upper_bound=r)[0]).any())
    keep = [i for i, w in enumerate(roads) if near(w, WALL_LOCAL_OUT)]
    rail_keep = [i for i, w in enumerate(rails) if near(w, WALL_LOCAL_OUT)]
    return keep, [tuple(map(float, p)) for p in pts], WALL_LOCAL_IN, rail_keep


EDGE_ONLY_NEAR = 2.0    # metres: a road end this close to where the build stops lines at the map edge is an outside connection


EDGE_ONLY_TURN = 60.0   # degrees: the bare version follows a road on into the next way only this straight


def edge_only(roads, keep):
    """The "bare" version: of the roads, only their first `keep` game metres in from the map edge,
    where the game makes its outside connections (asked for on 7 December 2026: no roads at all
    but the outside connections, with the railways whole). A way with an end at the edge (clipped
    there, or ending within EDGE_ONLY_NEAR of nb.EDGE) keeps that much of itself from that end;
    a way shorter than that is kept whole and the road is followed on into the way that carries
    on most nearly straight from its inner end (within EDGE_ONLY_TURN), until `keep` metres are
    kept. Until 10 December the short way alone was kept: at the 1.5x map's north edge that left a
    67 m stub of SH1's ramp on the ground under the other carriageway's deck, where the next way
    (the ramp's bridge) would have carried it up. The rest of the roads go."""
    def at_edge(p):
        return max(abs(p[0]), abs(p[1])) >= nb.EDGE - EDGE_ONLY_NEAR

    def key(p):
        return (round(float(p[0]), 2), round(float(p[1]), 2))
    P_of = [[tuple(p) for p in w["pts"]] for w in roads]
    ends = defaultdict(list)
    for i, P in enumerate(P_of):
        if len(P) >= 2:
            ends[key(P[0])].append(i)
            ends[key(P[-1])].append(i)
    kept = {}

    def take(i, from_start, left, edge_end):
        """Keep `left` metres of way i from its start (or end); edge_end: that end is at the map edge."""
        w, P = roads[i], P_of[i]
        Q = P if from_start else P[::-1]
        Lq = nb.polyline_len(Q)
        if Lq[-1] <= left:
            kept[i] = dict(w, pts=P, edge_stub=True)
            far = Q[-1]
            tail = np.subtract(Q[-1], Q[-2])
            best, turn = None, EDGE_ONLY_TURN
            for j in ends[key(far)]:
                if j == i or j in kept or len(P_of[j]) < 2:
                    continue
                Pj = P_of[j]
                start = key(Pj[0]) == key(far)
                head = np.subtract(Pj[1], Pj[0]) if start else np.subtract(Pj[-2], Pj[-1])
                cos = float(np.dot(tail, head) / ((np.linalg.norm(tail) * np.linalg.norm(head)) or 1.0))
                t = math.degrees(math.acos(max(-1.0, min(1.0, cos))))
                if t < turn:
                    best, turn = (j, start), t
            if best is not None and left - Lq[-1] > 1.0:
                take(best[0], best[1], left - Lq[-1], False)
            return
        cut = [Q[0]]
        for k in range(1, len(Q)):
            if Lq[k] >= left:
                t = (left - Lq[k - 1]) / ((Lq[k] - Lq[k - 1]) or 1.0)
                cut.append((Q[k - 1][0] + t * (Q[k][0] - Q[k - 1][0]), Q[k - 1][1] + t * (Q[k][1] - Q[k - 1][1])))
                break
            cut.append(Q[k])
        if from_start:
            kept[i] = dict(w, pts=cut, clip_start=bool(w.get("clip_start")) or edge_end, clip_end=False, edge_stub=True)
        else:
            kept[i] = dict(w, pts=cut[::-1], clip_start=False, clip_end=bool(w.get("clip_end")) or edge_end, edge_stub=True)

    for i, w in enumerate(roads):
        P = P_of[i]
        if len(P) < 2 or i in kept:
            continue
        s0 = bool(w.get("clip_start")) or at_edge(P[0])
        s1 = bool(w.get("clip_end")) or at_edge(P[-1])
        if not (s0 or s1):
            continue
        if s0 and s1:
            kept[i] = dict(w, pts=P, edge_stub=True)
            continue
        take(i, s0, keep, True)
    out = [kept[i] for i in sorted(kept)]
    followed = sum(1 for i in kept if not (bool(roads[i].get("clip_start")) or at_edge(P_of[i][0])
                                           or bool(roads[i].get("clip_end")) or at_edge(P_of[i][-1])))
    print(f"  bare: {len(out)} road way(s) kept at the map edge for outside connections, {followed} of them "
          f"followed on from a shorter way ({sum(nb.polyline_len(w['pts'])[-1] for w in out):.0f} m), of {len(roads)}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--heightmap", required=True)
    ap.add_argument("--lat", type=float, required=True)
    ap.add_argument("--lon", type=float, required=True)
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--out", required=True)
    ap.add_argument("--classes", default=",".join(DEFAULT_CLASSES),
                    help="the OpenStreetMap road classes to build, comma-separated, from "
                         f"{','.join(ROAD_CLASSES)} (motorway must be one; default {','.join(DEFAULT_CLASSES)})")
    ap.add_argument("--end-stubs", action="store_true",
                    help="give the main roads' loose ends the street they run into (end_stubs), for "
                         "versions that leave out a class of road; off for the default build")
    ap.add_argument("--edge-only", type=float, default=None, metavar="METRES",
                    help="keep only each road's first METRES (game metres) in from the map edge, for its "
                         "outside connection, and the railways whole: the bare version (edge_only)")
    ap.add_argument("--no-main-roads", dest="main_roads", action="store_false",
                    help="leave out the skeleton of main roads (the same as --classes motorway)")
    ap.add_argument("--size-bridges", action="store_true",
                    help="size the bridges at crossings from the real structure and the grade "
                         "(separate.fix_crossings); off by default until it passes the checks")
    ap.add_argument("--no-cache", dest="cache", action="store_false",
                    help="neither read nor write the build cache (cache/build): run every stage")
    ap.add_argument("--uk-motorways", dest="uk", action="store_true",
                    help="build SH1 and SH2 with the UK Road Project motorway pieces, into "
                         "'<out> roads uk.xml' and '<out> railways uk.xml'")
    ap.add_argument("--lane-splits", default="off",
                    help="splits and merges to lay lane by lane for Node Controller (lanesplit.py): "
                         "'all', 'off', or junctions near 'x,z;x,z' (default off: the taper looked worse than the plain pieces)")
    ap.add_argument("--gores", action="store_true",
                    help="move each very shallow ramp merge along the motorway so the ramp leaves "
                         "at gores.ANGLE degrees (gores.py); off by default until tried in the game")
    a = ap.parse_args()
    classes = parse_classes(a.classes) if a.main_roads else ("motorway",)
    frame = nb.Frame(a.heightmap, a.lat, a.lon, a.scale)
    tag = buildcache.frame_tag(a.lat, a.lon, a.scale)     # each map keeps its own cache entries
    # The two slow stages that depend on nothing but their inputs and their code are kept in
    # cache/build, keyed by a hash of those (buildcache.py). The first is keyed by the OpenStreetMap
    # file and the frame's position; the second by the first's result.
    # printed so that a gate comparing two builds can tell an OpenStreetMap change from a code change
    osm_hash = buildcache.file_hash(os.path.join(nb.ROOT, "cache", "osm", "roads.json"))
    print(f"OpenStreetMap roads.json {osm_hash[:16]}, roads_construction.json "
          f"{buildcache.file_hash(CONSTRUCTION)[:16] if os.path.exists(CONSTRUCTION) else 'missing'}")
    roads, rails = buildcache.cached(
        "pick", [osm_hash,
                 repr((a.lat, a.lon, a.scale, classes, a.end_stubs)),
                 buildcache.file_hash(CONSTRUCTION) if os.path.exists(CONSTRUCTION) else "none",
                 buildcache.file_hash(RAIL_CLOSED) if os.path.exists(RAIL_CLOSED) else "none"],
        [("make_networks", "pick_lines"), ("make_networks", "closed_rail"), ("netbuild", "Frame")],
        lambda: pick_lines(frame, classes, a.end_stubs), use=a.cache, tag=tag)
    if a.edge_only is not None:
        roads = edge_only(roads, a.edge_only)
    suffix = ""
    if a.uk:
        # the motorways' carriageways merged onto the pack's two-way piece where they run close
        # together, before make_room moves anything (ukmotorway.py)
        roads = ukmotorway.convert(roads)
        suffix = " uk"
    else:
        # a ramp drawn as a lane of the motorway along a slope joins it early, before make_room
        # would push it out onto the slope (gores.merge_lanes)
        roads = gores.merge_lanes(roads, frame)
        # and a fork OpenStreetMap draws long before the road parts goes where it does (forks.py)
        roads = forks.late_forks(roads)
    # the real structure (structure.json, realstruct.py) puts bridges on their real decks in
    # netbuild, and with --size-bridges sizes the bridges at crossings (with OpenStreetMap's
    # level crossings, which it may fetch from Overpass once)
    # structure.json is in the true-scale map's game coordinates; realstruct.Real moves it onto
    # this map's frame
    real = realstruct.Real(frame, level=a.size_bridges)
    # the versions (--end-stubs, or more than the default's roads) have their tight street bends
    # opened out and the rest of the street fixes; the default build, made by build_all.py, does
    # not (NET_EASE=all puts them on it too; =off on none). On the primary and secondary versions
    # of all four maps they took the check's problems down by 17 to 56% (8 December 2026).
    ease = {"all": True, "off": False}.get(os.environ.get("NET_EASE", "auto"),
                                           bool(set(classes) - set(DEFAULT_CLASSES)) or a.end_stubs)
    if a.size_bridges:
        roads, rails = buildcache.cached(
            "room", [buildcache.data_hash((roads, rails)), buildcache.file_hash(os.path.join(nb.ROOT, a.heightmap)),
                     "size bridges", f"scale {a.scale!r}"] + (["ease"] if ease else []) + realstruct.input_hashes(),
            [("make_networks", "make_room"), ("realstruct", "Real"), ("netbuild", "Frame")],
            lambda: make_room(roads, rails, real, a.scale, ease), use=a.cache, tag=tag)
    else:
        roads, rails = buildcache.cached(
            "room", [buildcache.data_hash((roads, rails)), f"scale {a.scale!r}"] + (["ease"] if ease else []),
            [("make_networks", "make_room")],
            lambda: make_room(roads, rails, scale=a.scale, ease=ease), use=a.cache, tag=tag)
    if ease and os.environ.get("NET_SPLAY", "1") != "0":
        # the shallow forks of streets opened out (splay.py); NET_SPLAY=0 leaves them
        roads, rails = buildcache.cached(
            "splay", [buildcache.data_hash((roads, rails)), buildcache.file_hash(os.path.join(nb.ROOT, a.heightmap))],
            [("make_networks", "open_forks"), ("netbuild", "Frame")],
            lambda: open_forks(roads, rails, frame), use=a.cache, tag=tag)
    if a.gores:
        roads = gores.shape(roads)
    # splits and merges laid lane by lane, for Node Controller to shift each end into its lanes
    # (lanesplit.py); its settings go beside the roads file for game.py nodectl apply
    nc_settings = []
    if not a.uk and a.lane_splits != "off":
        near = None if a.lane_splits == "all" else [tuple(float(v) for v in xz.split(",")) for xz in a.lane_splits.split(";")]
        roads, nc_settings = lanesplit.widen(roads, near=near)
        roads, nc_join = lanesplit.align(roads, near=near)
        nc_settings += nc_join
    realstruct.annotate(roads + rails, real)
    # the waterfront quays get the same tree median as the Kent and Cambridge Terraces boulevard
    # (asked for on 6 December 2026); a quay's merged carriageways are a Large Road, the same width
    quays = 0
    for w in roads:
        if (pairs._road_tags().get(w.get("osm"), (None,))[0] in TREE_MEDIAN and w["kind"] == "Large Road" and not w.get("piece")
                and not w.get("bridge") and not w.get("tunnel")):
            w["piece"] = pairs.BOULEVARD_PIECE
            quays += 1
    print(f"  tree median: {quays} stretch(es) of {', '.join(sorted(TREE_MEDIAN))} built as "
          f"{pairs.BOULEVARD_PIECE}")
    # a road built as a Large Road that is really another piece of the same width (the
    # boulevard from pairs.py) takes that piece now
    for w in roads:
        if w.get("piece"):
            w["kind"] = w.pop("piece")
    if ease and junctionmerge.ON:
        # junctions closer than the cuts at their ends made one or moved apart, where a trial build
        # leaves a piece eaten; NET_JMERGE=0 leaves them
        roads = buildcache.cached(
            "jmerge", [buildcache.data_hash((roads, rails)), buildcache.file_hash(os.path.join(nb.ROOT, a.heightmap)),
                       repr((a.lat, a.lon, a.scale, suffix)),
                       repr(sorted((k, v) for k, v in os.environ.items() if k.startswith("NET_")))]
                      + realstruct.input_hashes(),
            [("make_networks", "merge_junctions"), ("netbuild", "build"), ("netbuild", "Frame")],
            lambda: merge_junctions(frame, roads, rails), use=a.cache, tag=tag)
        realstruct.annotate(roads, real)
    # each file has to clear the other's lines where they cross: build the railways against
    # the ground, the motorways against those railways, then the railways again against the
    # motorways as built
    rail_cross = [w["pts"] for w in roads if not w["bridge"]]
    road_cross = [w["pts"] for w in rails if not w["bridge"]]
    # (the first pass's file would only be written over by the third, so it isn't written)
    rails3d = nb.build(frame, rails, RAIL_KINDS, ["Train Track"], f"{a.out} railways{suffix}.xml",
                       "railways (first pass)", also_cross=rail_cross, write=False)
    if ease and wallpush.ON:
        # the versions with local streets: a trial build of the roads shows which streets are
        # left on a wall above another piece once the heights have settled, and those are moved
        # apart before the build proper (wallpush.py). A second trial finds what the first
        # round's moves left or brought out (a moved line gets its nodes in other places). The
        # trials are the slow part and depend on nothing but the lines, the ground and the
        # build's code and settings, so they are cached
        # The first trial is of the whole map. Later rounds look again only round the streets the
        # last round moved (WALL_LOCAL): the rest of the map is as the first trial found it, so a
        # whole-map build there costs four times what the local one does to find a few walls
        first, any_moved, walled, moved = roads, False, set(), None
        if wallpush.VERIFY:
            roads, walled, any_moved = verified_walls(frame, roads, rails, a, suffix, tag, real)
        for rnd in range(0 if wallpush.VERIFY else wallpush.ROUNDS):
            region = wall_region(roads, rails, moved) if (rnd and WALL_LOCAL) else None
            asks, places = buildcache.cached(
                "walls", [buildcache.data_hash((roads, rails)), buildcache.file_hash(os.path.join(nb.ROOT, a.heightmap)),
                          repr((a.lat, a.lon, a.scale, suffix)),
                          repr(sorted((k, v) for k, v in os.environ.items() if k.startswith("NET_"))),
                          buildcache.data_hash(region)]
                         + realstruct.input_hashes(),
                [("make_networks", "street_walls"), ("netbuild", "build"), ("netbuild", "Frame"), ("wallpush", "find"),
                 ("wallpush", "trial_ways")],
                lambda: street_walls(frame, roads, rails, region=region), use=a.cache, tag=tag)
            before = roads
            roads, moved = wallpush.move(before, asks, places, others=rails, first=first, scale=a.scale)
            # the streets left on their real lines on a wall (the last round's stand where it looked)
            left = {wi for p in places if p.get("left") for wi in p["ways"] if wi is not None}
            # (where the local trial kept walls: ways with a point that near a moved street)
            looked = None
            if region is not None:
                from scipy.spatial import cKDTree
                tree_ = cKDTree(np.asarray(region[1], float))
                looked = {i for i in region[0] if np.isfinite(tree_.query(np.asarray(roads[i]["pts"], float),
                                                                           distance_upper_bound=region[2])[0]).any()}
            walled = left if looked is None else {wi for wi in walled if wi not in looked} | left
            if not moved:
                break
            any_moved = True
            realstruct.annotate([roads[i] for i in moved], real)
        if walled:
            # ... are built as decks where they stand on it (netbuild's wall decks)
            roads = [dict(w, walled=True) if i in walled else w for i, w in enumerate(roads)]
            print(f"  {len(walled)} street(s) left on their real line on a wall are built as decks where they stand on it: "
                  + ", ".join(f"osm {roads[i].get('osm')}" for i in sorted(walled)))
        if any_moved:
            rail_cross = [w["pts"] for w in roads if not w["bridge"]]
            rails3d = nb.build(frame, rails, RAIL_KINDS, ["Train Track"], f"{a.out} railways{suffix}.xml",
                               "railways (first pass, against the moved streets)", also_cross=rail_cross, write=False)
    roads3d = nb.build(frame, roads, ROAD_KINDS, ROAD_PRIORITY, f"{a.out} roads{suffix}.xml",
                       "roads", also_cross=road_cross, others3d=rails3d)
    nb.build(frame, rails, RAIL_KINDS, ["Train Track"], f"{a.out} railways{suffix}.xml",
             "railways", also_cross=rail_cross, others3d=roads3d)
    with open(f"{a.out} nodectl{suffix}.json", "w") as f:
        json.dump({"note": "Node Controller settings for the lane-by-lane splits and merges (lanesplit.py); "
                           "game.py nodectl apply puts them on the built network",
                   "junctions": nc_settings}, f, indent=1, default=float)
    print(f"  Node Controller settings for {len(nc_settings)} junction(s) in {a.out} nodectl{suffix}.json")

if __name__ == "__main__":
    main()
