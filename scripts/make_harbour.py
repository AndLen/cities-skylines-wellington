"""Plan Wellington's harbour links and airport, and place them in the game.

    python scripts/make_harbour.py                    write the plan and its picture
    python scripts/make_harbour.py --aerial           also draw each site over a LINZ aerial photo
                                                      (shots/harbour/)
    python scripts/make_harbour.py --place --dry      ask the game what each step would do
    python scripts/make_harbour.py --place [--only T] lay the paths and place the buildings
                                                      (T: part of a building's name; "paths" for all
                                                      paths, "path:T" for paths named with T)
    python scripts/make_harbour.py --undo             take away everything --place made

What goes where:
  - Interislander and Bluebridge: a passenger harbour (the base game's "Harbor") at each real
    terminal, Kaiwharawhara and Waterloo Quay.
  - CentrePort: the container terminal at Thorndon as Mass Transit's "Cargo Hub" (a cargo
    harbour with its own railway siding along the land side), and a base-game "Cargo Harbor"
    for the log and general cargo wharves at Aotea Quay.
  - East by West: Mass Transit ferry stops at Queens Wharf, Days Bay, Matiu/Somes Island,
    Seatoun and Petone, and a ferry depot beside Queens Wharf, joined by Ferry Paths.
  - Ships: a Ship Path from the map edge, where the Picton ferries leave the map in Cook Strait,
    up the harbour entrance to a point off each harbour building. Ships use it to come and go;
    each harbour's dock links itself to the nearest ship path.
  - Wellington Airport at Rongotai: an airport building with its own runway laid along the
    real runway 16/34, and an Airplane Path from the map edge to off each end of the runway,
    where the runway's ends link to it. --airport dlc lays the Airports expansion's runway
    along the real one instead (then paint an airport area over it, and add the terminal,
    aprons and taxiways in the game).

How each site is chosen. The game's building tool puts a Shoreline building (harbours, ferry
stops) at the shore it finds within 50 m of the mouse, turned so its back faces the water
(TerrainManager.GetShorePos, used twice, then the asset's placement offset). This script does
the same on the heightmap with the sea at 40 m, at every bit of shore within --search metres of
the real place, and keeps the one that is closest to the real place with:
  - the lot's back half over water at least --min-depth deep at its back edge,
  - its front half on land, clear of motorways and the railway as far as it can be,
  - open water at the dock (no land within 50 m of where the ship's connection starts, which
    the game asks for: HarborAI.CheckBuildPosition, HasWater with a 50 m radius),
  - no overlap with the other buildings.
It notes the nearest road to the lot's front, since the building needs a road there.

The paths are shortest paths over the sea (on a 32 m grid), kept off the land: a ship path
wants water for 100 m on each side (ShipPathAI.CheckBuildPosition), a ferry path a few metres.
The ship paths form one tree from the map edge, so the branches meet at shared nodes.

Building sizes and the prefab names come from cache/harbour_prefabs.json, which
"python scripts/game.py harbourinfo" writes from the running game. Without it the names are
guesses and the sizes defaults (shown in the plan as sizeKnown false).

The plan is "true scale/Wellington harbour.json", with a picture over the heightmap,
"true scale/Wellington harbour.png". --place sends it through the Wellington Bridge mod (see
mod/Handlers_Harbour.cs): paths first (harbourpath), then the buildings (harbour). What it made
is kept in cache/harbour_placed.json, saved after each step, for --undo; a
second --place skips what is already there. Paths and outside connections belong to the
map (Map Editor), the buildings to a city; both can be placed in either.
"""
import argparse
import heapq
import json
import math
import os
import sys
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as nd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_map as mm
import shrink_shots
import netbuild as nb

ROOT = nb.ROOT
# the plan, picture, aerials and placed record go per map; main() sets them from --map (true scale:
# "true scale/Wellington harbour.json", "1.5x/Wellington 1.5x harbour.json", cache/harbour_placed.1.5x.json)
PLAN = os.path.join(ROOT, "true scale", "Wellington harbour.json")
PICTURE = os.path.join(ROOT, "true scale", "Wellington harbour.png")
PREFABS = os.path.join(ROOT, "cache", "harbour_prefabs.json")
PLACED = os.path.join(ROOT, "cache", "harbour_placed.json")
SHOTS = os.path.join(ROOT, "shots", "harbour")
XSI = "{http://www.w3.org/2001/XMLSchema-instance}type"

SEA = 40.0               # sea level in the game
WET = 0.125              # the game's least water depth that counts as water (8/64 m)
HALF = mm.GAME_HALF
CELL = 2 * HALF / (mm.N - 1)
SHIP_CLEAR = 100.0       # water each side of a ship path (ShipPathAI.CheckBuildPosition)
FERRY_CLEAR = 24.0       # least water each side of a ferry path we accept
CONN_CLEAR = 50.0        # water round a harbour's connection to its path (HarborAI.CheckBuildPosition)
GRID = 32.0              # path search grid, metres

# what each kind of building may be, best first; the plan uses the first the game has
ROLES = {
    "passenger harbour": {"names": ["Harbor"], "ai": ["HarborAI"], "transport": "Ship/Ship", "size": (12, 12)},
    "cargo harbour": {"names": ["Cargo Harbor"], "ai": ["CargoHarborAI"], "transport": "Ship", "size": (16, 12)},
    "container terminal": {"names": ["Cargo Hub", "Cargo Harbor"], "ai": ["CargoHarborAI"], "transport": "Ship", "size": (16, 8)},
    "ferry stop": {"names": ["Ferry Stop", "Ferry Pier", "Harbor Ferry Pier"], "ai": ["HarborAI", "TransportStationAI"],
                   "transport": "Ferry", "size": (4, 6)},
    "ferry depot": {"names": ["Ferry Depot"], "ai": ["DepotAI"], "transport": "Ferry", "size": (8, 8)},
    "airport": {"names": ["International Airport", "Airport"], "ai": ["TransportStationAI", "AirportBuildingAI"],
                "transport": "Airplane", "size": (16, 16)},
}

# The sites: the real place (an OpenStreetMap object, with its position as a fallback) and how
# far round it to look for shore. Placed in this order, so earlier ones get first pick.
SITES = [
    {"name": "Interislander terminal", "role": "passenger harbour", "osm": "node/1736877436", "at": (-2698, 618), "search": 300},
    {"name": "Bluebridge terminal", "role": "passenger harbour", "osm": "node/6094592692", "at": (-3194, -1132), "search": 300},
    {"name": "CentrePort container terminal", "role": "container terminal", "osm": "way/260387420", "at": (-2764, -846), "search": 450},
    {"name": "CentrePort Aotea Quay", "role": "cargo harbour", "osm": "way/1021605130", "at": (-2723, -659), "search": 600},
    {"name": "Queens Wharf ferry", "role": "ferry stop", "osm": "node/10945835594", "at": (-3404, -1507), "search": 250},
    {"name": "East by West depot", "role": "ferry depot", "osm": "way/970853360", "at": (-3401, -1383), "search": 350},
    {"name": "Days Bay ferry", "role": "ferry stop", "osm": "node/448053566", "at": (7147, -1177), "search": 250},
    {"name": "Matiu/Somes Island ferry", "role": "ferry stop", "osm": "node/1886189319", "at": (3945, 1635), "search": 250},
    {"name": "Seatoun ferry", "role": "ferry stop", "osm": "way/1092098172", "at": (841, -5448), "search": 250},
    {"name": "Petone ferry", "role": "ferry stop", "osm": "way/44388485", "at": (4272, 4594), "search": 300},
]
# East by West's paths: a tree from Queens Wharf to these, and the extra runs between stops
FERRY_HOME = "Queens Wharf ferry"
FERRY_TREE = ["East by West depot", "Matiu/Somes Island ferry", "Days Bay ferry", "Seatoun ferry"]
FERRY_LINKS = [("Matiu/Somes Island ferry", "Days Bay ferry"), ("Matiu/Somes Island ferry", "Petone ferry")]
SIMPLIFY_TOL = 2000.0    # how far a straight leg may cut across the grid path, if the water allows
PICTON = "way/6644126"          # the Interislander's route, for where ships leave the map
RUNWAY = ["way/1446165656", "way/5080789", "way/1446165658"]   # 16/34 with its ends, north to south
AIR_APPROACH = 700.0            # airplane path points this far off each runway end


def query(lat, lon, scale):
    q = ('[out:json][timeout:180];('
         'nwr["amenity"="ferry_terminal"]({b});'
         'nwr["public_transport"]["ferry"="yes"]({b});'
         'way["route"="ferry"]({b});relation["route"="ferry"]({b});'
         'nwr["aeroway"~"^(aerodrome|runway|taxiway|terminal|apron|holding_position)$"]({b});'
         'nwr["landuse"="port"]({b});nwr["industrial"="port"]({b});'
         'way["man_made"~"^(pier|quay)$"]({b});'
         ');out tags geom;')
    return mm.overpass("harbour", q, mm.frame(lat, lon, scale))["elements"]


# ---------------------------------------------------------------- the sea

class Sea:
    """The heightmap's sea at 40 m: what is water, how deep, and how far each cell is from land."""

    def __init__(self, frame):
        self.f = frame
        g = frame.g
        wet = g < SEA - WET
        lab, n = nd.label(wet)
        edge = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
        self.water = np.isin(lab, list(edge))               # the sea: water joined to the map edge
        self.depth = np.where(self.water, SEA - g, 0.0)
        self.clear = nd.distance_transform_edt(self.water) * CELL   # metres to the nearest land cell
        self.dry = (g >= SEA)                                # cells the game has no water on

    def rc(self, x, z):
        return (HALF - np.asarray(z, float)) / CELL, (np.asarray(x, float) + HALF) / CELL

    def sample(self, arr, x, z, order=0):
        r, c = self.rc(x, z)
        return nd.map_coordinates(arr.astype(float), [np.atleast_1d(r), np.atleast_1d(c)], order=order, mode="nearest")

    def shore_pos(self, x, z, R=50.0):
        """TerrainManager.GetShorePos on the heightmap: the middle of the water's and the land's
        weighted centres within R, and the direction from land to water."""
        r0, c0 = self.rc(x, z)
        k = int(R / CELL) + 2
        rr = np.arange(int(r0) - k, int(r0) + k + 2)
        cc = np.arange(int(c0) - k, int(c0) + k + 2)
        rr = rr[(rr >= 0) & (rr < mm.N)]; cc = cc[(cc >= 0) & (cc < mm.N)]
        C, Rw = np.meshgrid(cc, rr)
        X = -HALF + C * CELL; Z = HALF - Rw * CELL
        w = 1 - (((X - x) / R) ** 2 + ((Z - z) / R) ** 2)
        ok = w > 0.001
        wat = ok & self.water[Rw, C]
        lnd = ok & self.dry[Rw, C] & ~self.water[Rw, C]
        if not wat.any() or not lnd.any():
            return None
        ww, wl = w * wat, w * lnd
        cw = np.array([(X * ww).sum(), (Z * ww).sum()]) / ww.sum()
        cl = np.array([(X * wl).sum(), (Z * wl).sum()]) / wl.sum()
        d = cw - cl
        if np.hypot(*d) < 1.0:
            return None
        return (cw + cl) / 2, d / np.hypot(*d)


# ---------------------------------------------------------------- the built network

def network_points(paths):
    """Points every 8 m along the built roads and railways: (x, z, kind), kind 2 for motorways
    and railways, 1 for other roads."""
    pts = []
    for path in paths:
        if not os.path.exists(path):
            continue
        states = ET.parse(path).getroot().findall("state")
        pos = {}
        for s in states:
            if s.get(XSI) == "NodeState":
                pos[int(s.find("id").text) & 0xFFFFFF] = [float(s.find("position").find(k).text) for k in ("x", "y", "z")]
        for s in states:
            if s.get(XSI) != "SegmentState":
                continue
            prefab = s.find("prefabName").text or ""
            A = np.array(pos[int(s.find("startNodeId").text)]); B = np.array(pos[int(s.find("endNodeId").text)])
            C = np.array([float(s.find("position").find(k).text) for k in ("x", "y", "z")])
            n = max(2, int(np.hypot(*(B - A)[[0, 2]]) / 8) + 2)
            t = np.linspace(0, 1, n)[:, None]
            P = (1 - t) ** 2 * A + 2 * (1 - t) * t * C + t ** 2 * B
            heavy = 2 if ("Highway" in prefab or "Train" in prefab or "Ramp" in prefab) else 1
            if "Tunnel" in prefab:
                continue
            for p in P:
                pts.append((p[0], p[2], heavy))
    return np.array(pts) if pts else np.zeros((0, 3))


# ---------------------------------------------------------------- prefabs

def load_prefabs():
    if os.path.exists(PREFABS):
        return json.load(open(PREFABS, encoding="utf-8")).get("buildings", [])
    return []


def resolve(role, prefabs):
    """The prefab for a role and what is known of it: name, size, placement offset, connection
    offset, dock ends and runway, and whether the game confirmed it."""
    spec = ROLES[role]
    by_name = {p["name"]: p for p in prefabs}
    pick = next((by_name[n] for n in spec["names"] if n in by_name), None)
    if pick is None and prefabs:
        fits = [p for p in prefabs if p["ai"] in spec["ai"] and spec["transport"] in ((p.get("transport") or "") + " " + (p.get("secondTransport") or ""))]
        if role == "airport":
            fits = [p for p in fits if p.get("runway")]
            fits.sort(key=lambda p: -math.dist(p["runway"][0], p["runway"][1]))
        elif role == "ferry stop":
            fits = [p for p in fits if p.get("dockEnds")]
            fits.sort(key=lambda p: p["width"] * p["length"])
        pick = fits[0] if fits else None
    if pick is None:
        w, l = spec["size"]
        return {"prefab": spec["names"][0], "confirmed": False, "width": w, "length": l, "placementOffset": 0.0,
                "connectionOffset": None, "dockEnds": [], "runway": None}
    return {"prefab": pick["name"], "confirmed": True, "width": pick["width"], "length": pick["length"],
            "placementOffset": pick.get("placementOffset", 0.0), "connectionOffset": pick.get("connectionOffset"),
            "dockEnds": pick.get("dockEnds", []), "runway": pick.get("runway"),
            "paths": pick.get("paths", []), "subBuildings": pick.get("subBuildings", [])}


# ---------------------------------------------------------------- one shore site

def lot_frame(angle):
    """The building frame's x and z axes in the world (Building.CalculatePosition)."""
    ex = np.array([math.cos(angle), math.sin(angle)])
    ez = np.array([math.sin(angle), -math.cos(angle)])
    return ex, ez


def lot_corners(c, angle, w, l):
    ex, ez = lot_frame(angle)
    hw, hl = w * 4.0, l * 4.0
    return [tuple(c + ex * sx * hw + ez * sz * hl) for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


def in_lot(pts, c, angle, w, l, pad=0.0):
    ex, ez = lot_frame(angle)
    rel = pts - c
    return (np.abs(rel @ ex) <= w * 4 + pad) & (np.abs(rel @ ez) <= l * 4 + pad)


def overlaps(a, b):
    """Whether two lots overlap (separating axis test on their corners)."""
    A, B = np.array(a), np.array(b)
    for P in (A, B):
        for i in range(4):
            e = P[(i + 1) % 4] - P[i]
            n = np.array([-e[1], e[0]])
            pa, pb = A @ n, B @ n
            if pa.max() < pb.min() or pb.max() < pa.min():
                return False
    return True


def judge(sea, net, c, d, info, taken):
    """Checks and a score for a shore building at c with its back facing d. Lower is better."""
    w, l = info["width"], info["length"]
    angle = math.atan2(d[0], -d[1])
    ex, ez = lot_frame(angle)
    hw, hl = w * 4.0, l * 4.0
    xs = np.arange(-hw + 4, hw, 8.0)
    zs = np.arange(-hl + 4, hl, 8.0)
    X, Zl = np.meshgrid(xs, zs)
    PX = c[0] + X * ex[0] + Zl * ez[0]; PZ = c[1] + X * ex[1] + Zl * ez[1]
    wat = sea.sample(sea.water, PX.ravel(), PZ.ravel()).reshape(X.shape) > 0.5
    back, front = Zl > 8, Zl < -8
    back_water = float(wat[back].mean()) if back.any() else 0.0
    front_land = float((~wat[front]).mean()) if front.any() else 0.0
    # depth along the back edge
    bx = c[0] + xs * ex[0] + (hl - 4) * ez[0]; bz = c[1] + xs * ex[1] + (hl - 4) * ez[1]
    back_depth = float(sea.sample(sea.depth, bx, bz).min())
    # where the ship's connection starts: the asset's connection offset, or 40 m off the back
    co = info.get("connectionOffset")
    off = np.array([co[0], co[2]]) if co and (abs(co[0]) + abs(co[2]) > 0.1) else np.array([0.0, hl + 40.0])
    conn = c + ex * off[0] + ez * off[1]
    conn_clear = float(sea.sample(sea.clear, conn[0], conn[1])[0])
    corners = lot_corners(c, angle, w, l)
    clash = any(overlaps(corners, t) for t in taken)
    hits = 0.0
    if len(net):
        inside = in_lot(net[:, :2], c, angle, w, l)
        hits = float(net[inside, 2].sum())
    front_pt = c - ez * (hl + 4)
    road = None
    if len(net):
        dd = np.hypot(net[:, 0] - front_pt[0], net[:, 1] - front_pt[1])
        i = int(np.argmin(dd))
        road = round(float(dd[i]), 1)
    score = (300 * (1 - back_water) + 300 * (1 - front_land) + 40 * max(0.0, 2.0 - back_depth)
             + 3 * max(0.0, CONN_CLEAR - conn_clear) + 4 * hits)
    return {"angle": angle, "corners": corners, "backWater": round(back_water, 2), "frontLand": round(front_land, 2),
            "backDepth": round(back_depth, 1), "connection": [round(float(conn[0]), 1), round(float(conn[1]), 1)],
            "connectionClear": round(conn_clear, 0), "networkInLot": int(hits), "clash": clash,
            "frontPoint": [round(float(front_pt[0]), 1), round(float(front_pt[1]), 1)], "roadFromFront": road,
            "score": score}


DOCK_NETS = ("Ship Dock", "Ship Dockway", "Ferry Dock", "Ferry Dockway")


def reach(info, c, ex, ez, sea, net):
    """What a building's own paths and sub-buildings (from the game's prefab) reach beyond its
    lot, placed with its centre at c and its local x and z axes ex and ez. The lot is only the
    cells the asset says; its road at the front, its siding and its docks run further. Returns
    the local box they span (x0, x1, z0, z1), and warnings for what is off land or on a road."""
    paths = info.get("paths") or []
    if not paths:
        return None, []
    hw, hl = info["width"] * 4.0, info["length"] * 4.0
    land, docks, xs, zs = [], [], [0.0], [0.0]
    for q in paths:
        elevated = any(k in q["net"] for k in ("Elevated", "Bridge"))
        for n in q["nodes"]:
            if q["net"] in DOCK_NETS:
                docks.append(n)
            elif not elevated and not q["net"].startswith("Pedestrian") and n[2] < -8:
                land.append(n)                  # a road or track in the front half: needs land
            if not q["net"].startswith("Pedestrian") and q["net"] not in DOCK_NETS:
                xs.append(n[0]); zs.append(n[2])
    for sb in info.get("subBuildings") or []:
        xs.append(sb["position"][0]); zs.append(sb["position"][2])
    box = (min(min(xs), -hw), max(max(xs), hw), min(min(zs), -hl), max(max(zs), hl))
    W = lambda n: c + ex * n[0] + ez * n[2]
    warn = []
    if land:
        P = np.array([W(n) for n in land])
        wet = sea.sample(sea.water, P[:, 0], P[:, 1]) > 0.5
        if wet.any():
            warn.append(f"{int(wet.sum())} of its {len(land)} road and track points at the front are over water")
    if docks:
        P = np.array([W(n) for n in docks])
        wet = sea.sample(sea.water, P[:, 0], P[:, 1]) > 0.5
        if (~wet).any():
            warn.append("a dock end is on land")
    if len(net):
        rel = net[:, :2] - c
        lx, lz = rel @ ex, rel @ ez
        # the building's own front road is at z = -hl - 8 or so; a built road past it is another matter
        inside = (lx >= box[0]) & (lx <= box[1]) & (lz >= box[2] + 0.0) & (lz <= box[3])
        extra = inside & ~((np.abs(lx) <= hw) & (lz >= -hl) & (lz <= hl))
        if extra.any():
            warn.append(f"{int(extra.sum())} built road or rail points fall inside its paths' reach "
                        f"({box[1] - box[0]:.0f} m wide) beyond the lot")
    if box[1] - box[0] > 2 * hw + 32:
        warn.append(f"its paths and sub-buildings span {box[1] - box[0]:.0f} m, wider than the {2 * hw:.0f} m lot")
    return box, warn


def box_corners(c, ex, ez, box):
    return [tuple(c + ex * x + ez * z) for x, z in ((box[0], box[2]), (box[1], box[2]), (box[1], box[3]), (box[0], box[3]))]


def place_shore(sea, net, site, info, taken, min_depth):
    """Try the shore round a site and keep the best spot."""
    ax, az = site["at"]
    R = site["search"]
    r0, c0 = sea.rc(ax, az)
    k = int(R / CELL) + 1
    best = None
    tried = set()
    for dr in range(-k, k + 1):
        for dc in range(-k, k + 1):
            r, c = int(round(r0)) + dr, int(round(c0)) + dc
            if not (1 <= r < mm.N - 1 and 1 <= c < mm.N - 1):
                continue
            if sea.water[r, c] or not sea.water[r - 1:r + 2, c - 1:c + 2].any():
                continue                                    # only land cells at the shore
            x, z = -HALF + c * CELL, HALF - r * CELL
            if math.hypot(x - ax, z - az) > R:
                continue
            s1 = sea.shore_pos(x, z)
            if s1 is None:
                continue
            s2 = sea.shore_pos(*s1[0])                       # the tool asks twice
            if s2 is None:
                continue
            p, d = s2
            p = p + d * info["placementOffset"]
            key = (round(p[0] / 4), round(p[1] / 4), round(math.degrees(math.atan2(d[1], d[0])) / 5))
            if key in tried:
                continue
            tried.add(key)
            j = judge(sea, net, p, d, info, taken)
            if j["clash"]:
                continue
            j["score"] += 0.5 * math.hypot(p[0] - ax, p[1] - az)
            if j["backDepth"] < min_depth:
                j["score"] += 200
            if best is None or j["score"] < best[0]["score"]:
                best = (j, p, d, (x, z))
    return best


# ---------------------------------------------------------------- paths over the sea

class SeaGraph:
    """A graph over the sea on a coarser grid, with each step's cost raised near the land."""

    def __init__(self, sea, want, least):
        k = int(GRID / CELL)
        n = (mm.N - 1) // k
        clr = sea.clear[:n * k, :n * k].reshape(n, k, n, k).min(axis=(1, 3))
        self.n, self.k, self.clr = n, k, clr
        ok = clr >= least
        idx = -np.ones((n, n), int)
        idx[ok] = np.arange(ok.sum())
        self.idx, self.ok = idx, ok
        rows, cols, cost = [], [], []
        for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
            # each cell and its neighbour dr rows down and dc columns across
            c0, c1 = (0, n - dc) if dc >= 0 else (-dc, n)
            sa = (slice(0, n - dr), slice(c0, c1))
            sb = (slice(dr, n), slice(c0 + dc, c1 + dc))
            A, B = idx[sa], idx[sb]
            m = (A >= 0) & (B >= 0)
            c = np.minimum(clr[sa][m], clr[sb][m])
            step = GRID * math.hypot(dr, dc)
            pen = 1 + 30 * np.clip((want - c) / want, 0, 1) ** 2
            rows.append(A[m]); cols.append(B[m]); cost.append(step * pen)
        r, c, w = np.concatenate(rows), np.concatenate(cols), np.concatenate(cost)
        N = int(ok.sum())
        self.G = coo_matrix((np.concatenate([w, w]), (np.concatenate([r, c]), np.concatenate([c, r]))), shape=(N, N)).tocsr()
        rr, cc = np.nonzero(ok)
        self.xz = np.stack([-HALF + (cc + 0.5) * GRID, HALF - (rr + 0.5) * GRID], -1)

    def node(self, x, z):
        d = np.hypot(self.xz[:, 0] - x, self.xz[:, 1] - z)
        return int(np.argmin(d))

    def tree(self, src):
        dist, pred = dijkstra(self.G, indices=src, return_predecessors=True)
        return dist, pred

    @staticmethod
    def walk(pred, src, dst):
        path = [dst]
        while path[-1] != src:
            p = pred[path[-1]]
            if p < 0:
                return None
            path.append(p)
        return path[::-1]


def leg_clear(sea, a, b):
    n = max(2, int(math.hypot(b[0] - a[0], b[1] - a[1]) / 16) + 2)
    t = np.linspace(0, 1, n)
    return float(sea.sample(sea.clear, a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t).min())


def simplify(sea, pts, need, keep=(), tol=25.0):
    """Fewer points along a path: a straight leg replaces a run of points when it stays within
    tol of them and keeps at least need metres of water each side (or as much as the run had)."""
    pts = [tuple(p) for p in pts]
    keep = set(keep)
    out = [0]

    def rec(i, j):
        if j <= i + 1:
            out.append(j)
            return
        a, b = np.array(pts[i]), np.array(pts[j])
        mid = np.array(pts[i + 1:j])
        ab = b - a
        L = np.hypot(*ab) or 1.0
        dev = np.abs((mid - a) @ np.array([-ab[1], ab[0]]) / L)
        worst = int(np.argmax(dev)) + i + 1
        inner_keep = [q for q in range(i + 1, j) if q in keep]
        run_clear = min(leg_clear(sea, pts[q], pts[q + 1]) for q in range(i, j))
        if inner_keep:
            split = inner_keep[0]
        elif dev.max() > tol or leg_clear(sea, pts[i], pts[j]) < min(need, run_clear) - 1:
            split = worst
        else:
            out.append(j)
            return
        rec(i, split)
        rec(split, j)

    rec(0, len(pts) - 1)
    return [pts[i] for i in out]


def approach(sea, back, d, need, most):
    """A point straight out from a building's back with at least need metres of water round it
    (or the best within most metres)."""
    best = None
    for s in np.arange(0, most + 1, 8.0):
        p = back + d * s
        c = float(sea.sample(sea.clear, p[0], p[1])[0])
        if best is None or c > best[1] + 0.5:
            best = (p, c)
        if c >= need:
            return p, c
    return best


def edge_crossing(frame, geom):
    """Where a line in latitude and longitude first comes into the map, and its first point inside."""
    pts = [frame.xz(p) for p in geom]
    for i in range(1, len(pts)):
        a, b = pts[i - 1], pts[i]
        ina = abs(a[0]) < HALF and abs(a[1]) < HALF
        inb = abs(b[0]) < HALF and abs(b[1]) < HALF
        if ina != inb:
            o, q = (a, b) if inb else (b, a)
            for t in np.linspace(0, 1, 400):
                p = (o[0] + (q[0] - o[0]) * t, o[1] + (q[1] - o[1]) * t)
                if abs(p[0]) < HALF - 30 and abs(p[1]) < HALF - 30:
                    return p
    return None


# ---------------------------------------------------------------- the plan

def osm_index(elements):
    return {f"{e['type']}/{e['id']}": e for e in elements}


def osm_point(frame, e):
    if e is None:
        return None
    if "lat" in e:
        return frame.xz(e)
    if "geometry" in e and e["geometry"]:
        P = np.array([frame.xz(p) for p in e["geometry"] if p])
        return tuple(P.mean(axis=0))
    if "bounds" in e:
        b = e["bounds"]
        return frame.xz({"lat": (b["minlat"] + b["maxlat"]) / 2, "lon": (b["minlon"] + b["maxlon"]) / 2})
    return None


def r1(p):
    return [round(float(p[0]), 1), round(float(p[1]), 1)]


def plan(a):
    m = a.the_map
    frame = m.frame()
    print("=== step 1/6: OpenStreetMap harbour, ferry and airport data ===", flush=True)
    osm = osm_index(query(m.lat, m.lon, m.scale))
    print(f"  {len(osm)} objects")
    print("=== step 2/6: the sea at 40 m and the built network ===", flush=True)
    sea = Sea(frame)
    net = network_points(m.files)
    prefabs = load_prefabs()
    print(f"  {int(sea.water.sum())} sea cells; {len(net)} road and rail points; "
          + (f"{len(prefabs)} harbour and airport prefabs from the game" if prefabs else
             f"no {os.path.relpath(PREFABS, ROOT)}: prefab names are guesses and sizes defaults "
             "(run 'python scripts/game.py harbourinfo')"))

    print("=== step 3/6: the shore buildings ===", flush=True)
    buildings, taken = [], []
    for site in SITES:
        e = osm.get(site["osm"])
        at = osm_point(frame, e) or site["at"]
        if e is None or osm_point(frame, e) is None:
            at = frame.from_true(*site["at"])         # the true-scale fallback, moved onto this map
        # the shore is searched within the site's real distance, which is longer on a scaled map
        s = dict(site, at=(round(float(at[0]), 1), round(float(at[1]), 1)), search=site["search"] * m.scale)
        info = resolve(site["role"], prefabs)
        best = place_shore(sea, net, s, info, taken, a.min_depth)
        entry = {"name": site["name"], "role": site["role"], "osm": site["osm"] if e else None, "real": r1(s["at"]),
                 "prefab": info["prefab"], "prefabConfirmed": info["confirmed"], "size": [info["width"], info["length"]],
                 "mode": "shore", "warnings": []}
        if best is None:
            entry["warnings"].append(f"no shore within {s['search']:.0f} m that fits")
            buildings.append(entry)
            print(f"  {site['name']:32s} no shore that fits")
            continue
        j, p, d, ref = best
        taken.append(j["corners"])
        hl = info["length"] * 4.0
        back = p + d * hl
        is_ferry = site["role"].startswith("ferry")
        ap, ac = approach(sea, back, d, FERRY_CLEAR * 2 if is_ferry else SHIP_CLEAR, 250 if is_ferry else 450)
        entry.update(ref=r1(ref), x=round(float(p[0]), 1), z=round(float(p[1]), 1), dx=round(float(d[0]), 4), dz=round(float(d[1]), 4),
                     angle=round(j["angle"], 4), angleDegrees=round(math.degrees(j["angle"]) % 360, 1),
                     moved=round(math.hypot(p[0] - s["at"][0], p[1] - s["at"][1]), 0),
                     corners=[r1(c) for c in j["corners"]],
                     checks={k: j[k] for k in ("backWater", "frontLand", "backDepth", "connection", "connectionClear", "networkInLot")},
                     road={"front": j["frontPoint"], "nearestRoadOrRail": j["roadFromFront"]},
                     water={"approach": r1(ap), "clear": round(ac, 0),
                            "path": "Ferry Path" if is_ferry else "Ship Path"},
                     join="Ferry Path" if is_ferry else None)
        w = entry["warnings"]
        if j["backWater"] < 0.9:
            w.append(f"only {j['backWater']:.0%} of the back half is over water")
        if j["frontLand"] < 0.9:
            w.append(f"only {j['frontLand']:.0%} of the front half is on land")
        if j["backDepth"] < a.min_depth:
            w.append(f"water at the back edge only {j['backDepth']:.1f} m deep")
        if not is_ferry and j["connectionClear"] < CONN_CLEAR:
            w.append(f"land {j['connectionClear']:.0f} m from where the ship connection starts (the game wants {CONN_CLEAR:.0f})")
        if j["networkInLot"]:
            w.append(f"{j['networkInLot']} built road or rail points fall in the lot")
        if j["roadFromFront"] is not None and j["roadFromFront"] > 30:
            w.append(f"nearest built road or railway {j['roadFromFront']:.0f} m from the front: a road is needed")
        ex, ez = lot_frame(j["angle"])
        box, rw = reach(info, p, ex, ez, sea, net)
        if box:
            entry["reach"] = {"box": [round(v, 1) for v in box], "corners": [r1(c) for c in box_corners(p, ex, ez, box)]}
            for other in buildings:
                if "reach" in other and overlaps(entry["reach"]["corners"], other["reach"]["corners"]):
                    rw.append(f"its reach overlaps {other['name']}'s")
            w.extend(rw)
        buildings.append(entry)
        print(f"  {site['name']:32s} {info['prefab']:22s} at {p[0]:7.0f} {p[1]:7.0f}, {entry['moved']:4.0f} m from the real place, "
              f"back {j['backDepth']:4.1f} m deep, water {j['backWater']:.0%}, land {j['frontLand']:.0%}"
              + ("; " + "; ".join(w) if w else ""), flush=True)

    print("=== step 4/6: the airport ===", flush=True)
    airport, runway_pts = plan_airport(frame, osm, prefabs, a, sea, net)
    print(f"  {airport['prefab']} along the runway, {airport['runwayLength']:.0f} m from {airport['runwayEnds'][0]} to "
          f"{airport['runwayEnds'][1]}" + ("; " + "; ".join(airport["warnings"]) if airport["warnings"] else ""))

    print("=== step 5/6: ship, ferry and airplane paths ===", flush=True)
    paths = []
    paths += ship_paths(frame, sea, osm, buildings)
    paths += ferry_paths(sea, buildings)
    paths += air_paths(airport, runway_pts, a)
    for p in paths:
        L = sum(math.dist(p["points"][i], p["points"][i + 1]) for i in range(len(p["points"]) - 1))
        p["length"] = round(L, 0)
        print(f"  {p['name']:38s} {p['net']:16s} {len(p['points']):3d} points, {L / 1000:5.2f} km"
              + (f", outside at the {p['outside']}" if p.get("outside", "none") != "none" else "")
              + (f", least water each side {p['leastClear']:.0f} m" if p.get("leastClear") is not None else ""))

    out = {"seaLevel": SEA, "heightmap": os.path.relpath(m.land, ROOT).replace("\\", "/"), "prefabsFromGame": bool(prefabs), "buildings": buildings,
           "airport": airport, "paths": paths,
           "notes": ["Shore buildings face their back (+z of the lot) to the water, as the building tool turns them.",
                     "Each harbour's dock links itself to the nearest Ship Path; each ferry stop's dock is joined to "
                     "the nearest Ferry Path node with join=Ferry Path.",
                     "Paths and outside connections belong to the map, the buildings to a city."]}
    json.dump(out, open(PLAN, "w", encoding="utf-8"), indent=1)
    print("=== step 6/6: the picture ===", flush=True)
    picture(frame, sea, out, PICTURE)
    print(f"  wrote {os.path.relpath(PLAN, ROOT)} and {os.path.relpath(PICTURE, ROOT)}")
    if a.aerial:
        aerials(out)


def plan_airport(frame, osm, prefabs, a, sea=None, net=None):
    pts = []
    for key in RUNWAY:
        e = osm.get(key)
        if e and e.get("geometry"):
            P = [frame.xz(p) for p in e["geometry"]]
            if pts and math.dist(pts[-1], P[-1]) < math.dist(pts[-1], P[0]):
                P = P[::-1]
            pts += P if not pts else P[1:]
    if len(pts) < 2:
        pts = [tuple(float(v) for v in frame.from_true(*q)) for q in [(-1043, -5283), (-1146, -7335)]]
    P = np.array(pts)
    north, south = (P[0], P[-1]) if P[0][1] > P[-1][1] else (P[-1], P[0])
    d = (north - south) / np.linalg.norm(north - south)
    mid = (north + south) / 2
    info = resolve("airport", prefabs)
    warn = []
    if not info["confirmed"]:
        warn.append("airport prefab not confirmed: run 'python scripts/game.py harbourinfo'")
    if info.get("runway"):
        ra, rb = np.array(info["runway"][0])[[0, 2]], np.array(info["runway"][1])[[0, 2]]
        own = float(np.linalg.norm(rb - ra))
        if own < np.linalg.norm(north - south) - 1:
            warn.append(f"the asset's runway is {own:.0f} m, the real one {np.linalg.norm(north - south):.0f} m: centred on the real one")
    # the terminal is east of the runway, which is on the right going north
    term = osm.get("way/1160300187")
    tp = osm_point(frame, term) or tuple(float(v) for v in frame.from_true(-703, -6578))
    side = "right" if (np.array(tp) - mid) @ np.array([d[1], -d[0]]) > 0 else "left"
    entry = {"name": "Wellington Airport", "role": "airport", "prefab": info["prefab"], "prefabConfirmed": info["confirmed"],
             "size": [info["width"], info["length"]], "mode": "ground", "anchor": "runway",
             "x": round(float(mid[0]), 1), "z": round(float(mid[1]), 1), "dx": round(float(d[0]), 4), "dz": round(float(d[1]), 4),
             "side": side, "runwayEnds": [r1(south), r1(north)], "runwayLength": round(float(np.linalg.norm(north - south)), 0),
             "terminal": r1(tp), "style": a.airport, "warnings": warn}
    if sea is not None and info.get("paths") and a.airport == "building":
        # the asset's runway lies along the real one with its middle at the middle of the real one,
        # the lot on the terminal's side: its local x along the runway, its local z toward the runway
        rz = [n[2] for q in info["paths"] if q["net"] == "Airplane Runway" for n in q["nodes"]]
        off = float(np.mean(rz)) if rz else 0.0
        left = np.array([-d[1], d[0]])
        ez = left if side == "right" else -left
        ex = np.array([-ez[1], ez[0]])                  # ez = ex turned by -90 degrees, as in lot_frame
        c = mid - ez * off
        box, rw = reach(info, c, ex, ez, sea, net)
        # the runway and taxiway lie on the ground: all of it must be land
        run = [c + ex * n[0] + ez * n[2] for q in info["paths"] if q["net"] in ("Airplane Runway", "Airplane Taxiway")
               for n in q["nodes"]]
        wet = int((sea.sample(sea.water, np.array(run)[:, 0], np.array(run)[:, 1]) > 0.5).sum()) if run else 0
        if wet:
            warn.append(f"{wet} of {len(run)} runway and taxiway points are over water")
        entry["lot"] = {"x": r1(c)[0], "z": r1(c)[1], "corners": [r1(q) for q in lot_corners(c, math.atan2(ex[1], ex[0]), info["width"], info["length"])]}
        entry["reach"] = {"box": [round(v, 1) for v in box], "corners": [r1(q) for q in box_corners(c, ex, ez, box)]}
        warn.extend(rw)
    return entry, [tuple(p) for p in P]


def ship_paths(frame, sea, osm, buildings):
    """One tree of ship paths from where the Picton ferries leave the map to off each harbour."""
    targets = [b for b in buildings if b.get("water", {}).get("path") == "Ship Path"]
    if not targets:
        return []
    e = osm.get(PICTON)
    start = edge_crossing(frame, e["geometry"]) if e and e.get("geometry") else None
    if start is None:
        start = (float(frame.from_true(-3000.0, -HALF + 30)[0]), -HALF + 30)
    g = SeaGraph(sea, SHIP_CLEAR, 40.0)
    src = g.node(*start)
    dist, pred = g.tree(src)
    walks = {}
    for b in targets:
        t = g.node(*b["water"]["approach"])
        w = SeaGraph.walk(pred, src, t)
        if w is None:
            b["warnings"].append("no ship path reaches it over the sea")
            continue
        walks[b["name"]] = w
    return tree_paths(sea, g, walks, src, "Ship Path", SHIP_CLEAR, outside_root=True,
                      ends={k: next(b["water"]["approach"] for b in targets if b["name"] == k) for k in walks},
                      start=start, label="the map edge")


def tree_paths(sea, g, walks, src, net, need, outside_root, ends, start=None, label=None):
    """Turn walks from one source into branches that meet at shared nodes. ends gives the exact
    point for each walk's last node (the approach off a building), start the source's."""
    children = {}
    for w in walks.values():
        for p, q in zip(w[:-1], w[1:]):
            children.setdefault(p, set()).add(q)
    at = {w[-1]: tuple(ends[k]) for k, w in walks.items()}
    if start is not None:
        at[src] = tuple(start)
    branch_pts = {n for n, c in children.items() if len(c) > 1} | {src} | set(at)
    out, done = [], set()
    todo = [src]
    while todo:
        b0 = todo.pop(0)
        for c in sorted(children.get(b0, ())):
            seg = [b0, c]
            while seg[-1] not in branch_pts:
                seg.append(next(iter(children[seg[-1]])))
            if (seg[0], seg[-1]) in done:
                continue
            done.add((seg[0], seg[-1]))
            todo.append(seg[-1])
            pts = [at.get(i, tuple(g.xz[i])) for i in seg]
            names = [k for k, w in walks.items() if w[-1] == seg[-1]]
            simple = simplify(sea, pts, need, tol=SIMPLIFY_TOL)
            least = min(leg_clear(sea, simple[i], simple[i + 1]) for i in range(len(simple) - 1))
            n = len(out) + 1
            out.append({"name": f"{net} {n}" + (f" from {label}" if label and seg[0] == src else "")
                                + (f" to {names[0]}" if names else ""), "net": net,
                        "points": [r1(p) for p in simple], "outside": "start" if (outside_root and seg[0] == src) else "none",
                        "height": "surface", "leastClear": round(least, 0), "needClear": need})
    return out


def ferry_paths(sea, buildings):
    """East by West's paths: one tree from Queens Wharf to the stops in FERRY_TREE, and the
    extra runs in FERRY_LINKS between stops, joining the tree at the stops."""
    by = {b["name"]: b for b in buildings if b.get("water") and b["water"]["path"] == "Ferry Path"}
    if FERRY_HOME not in by:
        return []
    g = SeaGraph(sea, 60.0, FERRY_CLEAR)
    home = by[FERRY_HOME]["water"]["approach"]
    src = g.node(*home)
    dist, pred = g.tree(src)
    walks = {}
    for name, b in by.items():
        if name not in FERRY_TREE:
            continue
        w = SeaGraph.walk(pred, src, g.node(*b["water"]["approach"]))
        if w is None or len(w) < 2:
            if w is None:
                b["warnings"].append("no ferry path reaches it over the sea")
                continue
            w = [src, src]
        walks[name] = w
    out = tree_paths(sea, g, walks, src, "Ferry Path", FERRY_CLEAR, False,
                     {k: by[k]["water"]["approach"] for k in walks}, start=home, label=FERRY_HOME)
    for a_, b_ in FERRY_LINKS:
        if a_ not in by or b_ not in by:
            continue
        A, B = by[a_]["water"]["approach"], by[b_]["water"]["approach"]
        s, t = g.node(*A), g.node(*B)
        dist, pred = g.tree(s)
        w = SeaGraph.walk(pred, s, t)
        if w is None:
            continue
        pts = [tuple(A)] + [tuple(g.xz[k]) for k in w[1:-1]] + [tuple(B)]
        simple = simplify(sea, pts, 60.0, tol=SIMPLIFY_TOL)
        least = min(leg_clear(sea, simple[k], simple[k + 1]) for k in range(len(simple) - 1))
        out.append({"name": f"Ferry Path {a_} to {b_}", "net": "Ferry Path", "points": [r1(p) for p in simple],
                    "outside": "none", "height": "surface", "leastClear": round(least, 0), "needClear": FERRY_CLEAR})
    return out


def air_paths(airport, runway_pts, a):
    """An airplane path from the map edge south of the runway, past each end of it."""
    S, N = np.array(airport["runwayEnds"][0]), np.array(airport["runwayEnds"][1])
    d = (N - S) / np.linalg.norm(N - S)
    right = np.array([d[1], -d[0]])
    s_app = S - d * AIR_APPROACH
    n_app = N + d * AIR_APPROACH
    # out to the south edge along the runway line
    t = (-HALF + 40 - s_app[1]) / d[1] if d[1] != 0 else 0
    edge = s_app + d * t
    # round the east side, 1.6 km off the runway, so neither end links to this stretch
    e1 = S + right * 1600 - d * 200
    e2 = N + right * 1600 + d * 200
    pts = [edge, s_app, e1, e2, n_app]
    out = [{"name": "Airplane Path to Wellington Airport", "net": "Airplane Path", "points": [r1(p) for p in pts],
            "outside": "start", "height": "surface", "leastClear": None}]
    if a.airport == "dlc":
        out.append({"name": "Airplane Runway 16/34", "net": "Airplane Runway", "points": [r1(p) for p in runway_pts],
                    "outside": "none", "height": "ground", "leastClear": None,
                    "warnings": ["the Airports expansion's runway works only inside an airport area: paint one over it"]})
    return out


# ---------------------------------------------------------------- pictures

def picture(frame, sea, plan_, path, px=6.0):
    xs = [b["x"] for b in plan_["buildings"] if "x" in b] + [plan_["airport"]["x"]]
    zs = [b["z"] for b in plan_["buildings"] if "z" in b] + [plan_["airport"]["z"]]
    for p in plan_["paths"]:
        xs += [q[0] for q in p["points"]]; zs += [q[1] for q in p["points"]]
    x0, x1 = max(-HALF, min(xs) - 600), min(HALF, max(xs) + 600)
    z0, z1 = max(-HALF, min(zs) - 600), min(HALF, max(zs) + 600)
    W, H = int((x1 - x0) / px), int((z1 - z0) / px)
    X, Z = np.meshgrid(x0 + (np.arange(W) + 0.5) * px, z1 - (np.arange(H) + 0.5) * px)
    g = frame.ground(X.ravel(), Z.ravel()).reshape(H, W)
    gy, gx = np.gradient(g)
    shade = np.clip(0.75 + (gx - gy) * 0.08, 0.4, 1.2)
    land = np.clip(150 + (g - SEA) * 0.25, 150, 235) * shade
    img = np.stack([land, land * 0.97, land * 0.9], -1)
    wet = sea.sample(sea.water, X.ravel(), Z.ravel()).reshape(H, W) > 0.5
    depth = np.clip(SEA - g, 0, 30)
    img[wet] = np.stack([40 + 0 * depth, 110 - depth * 1.5, 180 - depth * 1.5], -1)[wet]
    im = Image.fromarray(img.clip(0, 255).astype(np.uint8))
    dr = ImageDraw.Draw(im)
    P = lambda q: ((q[0] - x0) / px, (z1 - q[1]) / px)
    colours = {"Ship Path": (0, 40, 120), "Ferry Path": (0, 170, 170), "Airplane Path": (150, 0, 150),
               "Airplane Runway": (40, 40, 40)}
    for p in plan_["paths"]:
        if len(p["points"]) >= 2:
            dr.line([P(q) for q in p["points"]], fill=colours.get(p["net"], (0, 0, 0)), width=3)
            for q in p["points"]:
                x, y = P(q); dr.ellipse([x - 2, y - 2, x + 2, y + 2], fill=colours.get(p["net"], (0, 0, 0)))
    for b in plan_["buildings"]:
        if "corners" not in b:
            continue
        if "reach" in b:
            rc = [P(c) for c in b["reach"]["corners"]]
            dr.line(rc + [rc[0]], fill=(200, 0, 120), width=1)
        dr.polygon([P(c) for c in b["corners"]], outline=(255, 60, 0), fill=(255, 140, 60))
        fx, fy = P(b["road"]["front"]); dr.ellipse([fx - 3, fy - 3, fx + 3, fy + 3], fill=(255, 255, 0))
        ax_, ay = P(b["water"]["approach"]); dr.ellipse([ax_ - 3, ay - 3, ax_ + 3, ay + 3], outline=(255, 255, 255))
        x, y = P(b["real"]); dr.line([(x - 4, y - 4), (x + 4, y + 4)], fill=(200, 0, 0), width=2); dr.line([(x - 4, y + 4), (x + 4, y - 4)], fill=(200, 0, 0), width=2)
        tx, ty = P((b["x"], b["z"]))
        dr.text((tx + 8, ty - 6), b["name"], fill=(0, 0, 0), stroke_width=2, stroke_fill=(255, 255, 255))
    ap = plan_["airport"]
    dr.line([P(ap["runwayEnds"][0]), P(ap["runwayEnds"][1])], fill=(30, 30, 30), width=max(2, int(45 / px)))
    if "reach" in ap:
        rc = [P(c) for c in ap["reach"]["corners"]]
        dr.line(rc + [rc[0]], fill=(200, 0, 120), width=2)
        lc = [P(c) for c in ap["lot"]["corners"]]
        dr.polygon(lc, outline=(255, 60, 0), fill=(255, 140, 60))
    tx, ty = P((ap["x"], ap["z"]))
    dr.text((tx + 12, ty), ap["name"] + " (runway)", fill=(0, 0, 0), stroke_width=2, stroke_fill=(255, 255, 255))
    dr.rectangle([4, 4, 760, 70], fill=(255, 255, 255))
    dr.text((10, 8), "Harbour plan, sea at 40 m. Orange: building lots (yellow dot = road front, white ring =",
            fill=(0, 0, 0))
    dr.text((10, 22), "where the path comes in, red x = the real place). Dark blue: ship paths. Teal: ferry", fill=(0, 0, 0))
    dr.text((10, 36), f"paths. Purple: airplane path. Grey bar: runway 16/34. Magenta box: what the asset's own paths and sub-buildings reach. {px:.0f} m a pixel, north up.", fill=(0, 0, 0))
    im.save(path)


def aerials(plan_):
    """Each site over a LINZ aerial photo, with its lot, front, approach and the paths near it."""
    import aerial
    os.makedirs(SHOTS, exist_ok=True)
    items = [(b["name"], b["x"], b["z"], 500.0, b) for b in plan_["buildings"] if "x" in b]
    ap = plan_["airport"]
    items.append((ap["name"], ap["x"], ap["z"], 2600.0, ap))
    for i, (name, x, z, size, b) in enumerate(items, 1):
        print(f"  aerial {i}/{len(items)}: {name}", flush=True)
        img = aerial.photo(x, z, size, mpp=size / 1000.0, verbose=False)
        dr = ImageDraw.Draw(img)
        sc = img.width / size
        P = lambda q: ((q[0] - x + size / 2) * sc, (z + size / 2 - q[1]) * sc)
        for p in plan_["paths"]:
            if len(p["points"]) >= 2:
                col = {"Ship Path": (0, 120, 255), "Ferry Path": (0, 255, 220), "Airplane Path": (255, 0, 255)}.get(p["net"], (255, 255, 255))
                dr.line([P(q) for q in p["points"]], fill=col, width=3)
        if "corners" in b:
            dr.polygon([P(c) for c in b["corners"]], outline=(255, 120, 0), width=3)
            for key, col in ((b["road"]["front"], (255, 255, 0)), (b["water"]["approach"], (255, 255, 255)), (b["real"], (255, 0, 0))):
                X, Y = P(key); dr.ellipse([X - 5, Y - 5, X + 5, Y + 5], outline=col, width=3)
        if "runwayEnds" in b:
            dr.line([P(b["runwayEnds"][0]), P(b["runwayEnds"][1])], fill=(255, 120, 0), width=3)
            X, Y = P(b["terminal"]); dr.ellipse([X - 6, Y - 6, X + 6, Y + 6], outline=(255, 255, 0), width=3)
        aerial.scale_bar(img, size, f"{name} ({b['prefab']})")
        slug = "".join(ch if ch.isalnum() else "_" for ch in name.lower()).strip("_")
        shrink_shots.save_agent(img, os.path.join(SHOTS, slug + ".jpg"))
    print(f"  wrote {len(items)} pictures to {os.path.relpath(SHOTS, ROOT)}")


# ---------------------------------------------------------------- the game

def path_lines(p, dry, force=False):
    head = (f"harbourpath {p['net']} outside={p.get('outside', 'none')} height={p.get('height', 'surface')}"
            + (" dry" if dry else "") + (" force" if force and not dry else ""))
    return [head] + [f"{q[0]} {q[1]}" for q in p["points"]]


def building_lines(b, dry):
    if b.get("mode") == "ground":
        head = f"harbour {b['x']} {b['z']} mode=ground anchor=runway {b['dx']} {b['dz']} side={b['side']}"
    else:
        head = f"harbour {b['ref'][0]} {b['ref'][1]} mode=shore" + (f" join={b['join'].replace(' ', '_')}" if b.get("join") else "")
    return [head + (" dry" if dry else ""), b["prefab"]]


def select(p, only):
    """What --only picks. Buildings match on their names. Paths are picked only on purpose: 'paths' for
    all of them, or 'path:WORDS' for those whose names contain WORDS, so naming a building never lays
    the paths that run to it again."""
    only = [o.lower() for o in (only or [])]
    path_all = not only or "paths" in only
    path_words = [o[5:] for o in only if o.startswith("path:")]
    bld_words = [o for o in only if o != "paths" and not o.startswith("path:")]
    paths = [q for q in p["paths"] if q["points"]
             and (path_all or any(w in q["name"].lower() for w in path_words))]
    want = lambda name: not only or any(w in name.lower() for w in bld_words)
    blds = [b for b in p["buildings"] if "ref" in b and want(b["name"])]
    if p["airport"]["style"] == "building" and want(p["airport"]["name"]):
        blds.append(p["airport"])
    return paths, blds


def save_placed(made):
    tmp = PLACED + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(made, f)
    os.replace(tmp, PLACED)


def place(a):
    import game
    import maps
    game.require_map(a.the_map.name)     # the plan is in the chosen map's coordinates
    p = json.load(open(PLAN, encoding="utf-8"))
    made = {"buildings": [], "segments": [], "nodes": [], "paths": [], "names": []}
    if os.path.exists(PLACED):
        made.update(json.load(open(PLACED, encoding="utf-8")))
    paths, blds = select(p, a.only)
    # what an earlier --place made stays; laying it again would double it (and its outside connection)
    skip = [x["name"] for x in paths + blds if x["name"] in made["paths"] + made["names"]]
    if skip and not a.dry:
        print("  already placed (--undo first to place again): " + ", ".join(skip))
        paths = [q for q in paths if q["name"] not in made["paths"]]
        blds = [b for b in blds if b["name"] not in made["names"]]
    total = len(paths) + len(blds)
    print(f"{'Asking about' if a.dry else 'Placing'} {len(paths)} paths and {len(blds)} buildings", flush=True)
    n = 0
    for q in paths:
        n += 1
        ans = game.send(path_lines(q, a.dry, a.force), timeout=120)
        if not ans.get("ok"):
            print(f"  {n}/{total} {q['name']}: the game says {ans.get('error')}")
            continue
        dry_legs = ans.get("dryLegs", [])
        print(f"  {n}/{total} {q['name']}: {ans['points']} points, snapped to {ans['snapStart'] or '-'} and {ans['snapEnd'] or '-'}"
              + (f", {len(dry_legs)} legs with land within {ans['waterRadius']} m" if dry_legs else "")
              + ("" if a.dry or ans.get("error") else f", {len(ans.get('newSegments', []))} pieces, outer node {ans.get('outer')}")
              + (f", error {ans['error']}" if ans.get("error") else ""), flush=True)
        if a.dry:
            continue
        made["segments"] += ans.get("newSegments", []); made["nodes"] += ans.get("newNodes", [])
        if ans.get("newSegments"):
            made["paths"].append(q["name"])
        save_placed(made)
    for b in blds:
        n += 1
        ans = game.send(building_lines(b, a.dry), timeout=120)
        if not ans.get("ok"):
            print(f"  {n}/{total} {b['name']}: the game says {ans.get('error')}")
            continue
        pos = ans["position"]
        print(f"  {n}/{total} {b['name']}: {ans['prefab']} at {pos[0]:.0f} {pos[2]:.0f} (plan {b['x']:.0f} {b['z']:.0f}), "
              f"angle {ans['angleDegrees']}, errors {ans['errors']}, road {ans['road']['distance']} m"
              + ("" if a.dry else f", building {ans.get('building')}, docks {ans.get('docks')}"), flush=True)
        for note in ans.get("notes", []):
            print("      " + note)
        if a.dry:
            continue
        if ans.get("building"):
            made["buildings"].append(ans["building"])
            made["names"].append(b["name"])
        made["segments"] += ans.get("newSegments", []); made["nodes"] += ans.get("newNodes", [])
        save_placed(made)
    if not a.dry:
        print(f"  what was made is in {os.path.relpath(PLACED, ROOT)}; --undo takes it away. "
              "Check with: python scripts/game.py harbourlist")


def undo(a):
    import game
    import maps
    game.require_map(a.the_map.name)     # the plan is in the chosen map's coordinates
    if not os.path.exists(PLACED):
        sys.exit("nothing recorded as placed")
    made = json.load(open(PLACED, encoding="utf-8"))
    args = []
    for k, key in (("b", "buildings"), ("s", "segments"), ("n", "nodes")):
        if made[key]:
            args.append(k + "=" + ",".join(str(i) for i in made[key]))
    if not args:
        sys.exit("nothing recorded as placed")
    ans = game.send(["harbourremove " + " ".join(args)], timeout=120)
    if not ans.get("ok"):
        sys.exit("the game says " + str(ans.get("error")))
    print(f"Removed {ans['buildings']} buildings, {ans['segments']} path pieces and {ans['nodes']} loose nodes")
    os.remove(PLACED)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    import maps
    maps.add_argument(ap)
    ap.add_argument("--min-depth", type=float, default=2.0, help="least water at the back edge of a harbour, metres")
    ap.add_argument("--airport", choices=("building", "dlc"), default="building",
                    help="one airport building with its own runway, or the Airports expansion's runway along the real one")
    ap.add_argument("--aerial", action="store_true", help="draw each site over a LINZ aerial photo into shots/harbour")
    ap.add_argument("--place", action="store_true", help="send the plan to the game")
    ap.add_argument("--dry", action="store_true", help="with --place, change nothing in the game")
    ap.add_argument("--only", nargs="*", help="with --place, only buildings whose names contain these; 'paths' for all "
                    "paths, 'path:WORDS' for paths whose names contain WORDS")
    ap.add_argument("--force", action="store_true", help="with --place, lay ship paths the path tool would refuse for land too close")
    ap.add_argument("--undo", action="store_true", help="take away what --place made")
    a = ap.parse_args()
    global PLAN, PICTURE, PLACED, SHOTS
    a.the_map = m = maps.get(a.map)
    PLAN = m.base + " harbour.json"
    PICTURE = m.base + " harbour.png"
    if not m.is_true_scale:
        PLACED = os.path.join(ROOT, "cache", f"harbour_placed.{m.name}.json")
        SHOTS = os.path.join(ROOT, "shots", m.name, "harbour")
    if a.undo:
        undo(a)
    elif a.place:
        place(a)
    else:
        plan(a)


if __name__ == "__main__":
    main()
