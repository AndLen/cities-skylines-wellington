"""Work out where Wellington's railway stations go on the built railway, and place them in the game.

    python scripts/make_stations.py                      write the plan and its preview
    python scripts/make_stations.py --place --dry        ask the game what each placement would do
    python scripts/make_stations.py --place [--only N]   place the stations (N: part of a name;
                                                         with --exact, whole names)

--place sends only the stations the plan marks good; --force sends the compromises too.

The plan starts from the real stations: OpenStreetMap's railway=station and halt nodes (cached in
cache/osm/stations.json), on the lines in the map. Where Metlink's timetable data is in
cache/gtfs/metlink_full.zip, the real platforms are taken from it (the rail stops, whose ids are
four capital letters with an optional platform number, named "<station> Station"); otherwise the
OpenStreetMap node stands for the platform. Cable car, light rail and heritage stations are left
out, and so is any station further than --max-dist from the built railway (the Melling line stops
at Western Hutt, so Melling is left out until the line is extended).

Each station gets a building (see KINDS below):
  - Wellington is the terminus: "End of the line Trainstation", buffers at the line's end and its
    six open ends facing up the line. The built line there is a single (two-way) track, so the
    six platform tracks cannot all be curved into its one loose end: the curves would arrive
    along the same direction and lie on top of each other. So the plan lays a throat, a ladder
    of turnouts from the line to every platform track (scripts/throat.py, checked by the game's
    corner and turning rules), takes the line out far enough for it, and sends it with
    joins=throat and the throat's pieces. Where no throat passes its checks, it falls back on
    joins=one, which joins only the open end nearest the line, and marks it a compromise.
  - Johnsonville is the end of its line too, but small: the base game's "Train Station" laid with
    its far end at the line's end (anchor=end). The game has no small terminus, and nothing
    smaller than "Train Station" (144 m of two tracks with side platforms, 128 by 48 m); the
    Johnsonville line's real single-platform stations get that.
  - Every other station gets "Train Station".

For each station the planner works the station command through offline, the way the mod does it
(mod/Handlers_Stations.cs), on the built railway in "true scale/Wellington railways.xml":
  - it slides the station along the line from the real platform, a few metres at a time, both
    ways, and lays the station's straight track on the chord of the line there;
  - it works out which pieces of line the command would take out, which loose ends it would join
    the station's open ends to, and the shape of each join (the mod's curve, 0.35 of the length
    out along each end);
  - it picks the station's height so the joins climb as gently as they can, and the command is
    sent with that height (y=), so the station sits on the track instead of on the ground at its
    front;
  - a placement is good when every open end has a join, no two joins overlap (meet the same
    loose end, or run within 6 m of each other for over 10 m), every join is no tighter than
    --min-radius (or the line's own tightest curve nearby, never under 80 m) and no steeper than
    --max-grade (6 %; over the build's 4 % for the railway is warned about), only ground track is
    taken out, no other line is left under the station, no built road is under it, and the sea
    is not. It tries 30, 50, 80 and 120 m margins (60 to 180 m for the terminus) and both sides
    of the line, and takes the nearest good stretch to the real platform; if there is none
    within --slide it keeps the least bad one and says why;
  - where a station is good only because a rule was relaxed (far from its platform, joins over
    4 % or tighter than --min-radius, a steep access link, deep digging, the far end of an
    end-of-line station left open) the plan's warnings say so;
  - it reports how far the station ended up from the real platform, along the line and across it;
  - it plans the access road: a road along the station's front (where the game puts a station's
    road, 8 m past the lot's front edge) at the station's height, and a link from it to the
    nearest built road (not a motorway, ramp, bridge or tunnel) that does not cross a motorway or
    the station, with its length and grade. A link across the railway is allowed but costs 300 m
    in the choice and is flagged, since it needs a level crossing or a bridge. Building the roads
    is left to the user for now.

The plan goes to "true scale/Wellington stations.json", and a picture of every station (the line,
what is taken out, the joins, the lot, the front road and the link) to "true scale/Wellington
stations preview.png". --place sends each station to the game as a station command through the
Wellington Bridge mod:

    station x z dx dz side=left|right anchor=centre|end margin=M y=Y [joins=one|throat]
    <prefab>
    [the throat's E, N and S lines, for joins=throat: see throat.lines_for]

which takes out the line along the station, creates the building with its own track, and lays
track from the station's open ends to the line on each side. --dry asks for the placement without
changing anything. The y= and joins= options need the handlers from this change: the older
station command fails with "unknown option y=", so install them first (python scripts/build_mod.py
--handlers) or pass --no-y (which leaves out y=, but not joins= for the terminus). joins=throat
is newer still (6 December 2026): a mod without it answers "joins= takes all or one".

Unchecked in the game: the building keeps the given height (Building.Flags.FixedHeight is set,
as for every station asset), but BuildingDecoration.LoadPaths samples the terrain for a path
whose piece does not require a fixed height, so the station's own track may sit on the ground
rather than at y until the levelled lot updates the terrain. Watch for it in the first dry run
and placement.

Building sizes and track come from cache/station_prefabs.json, which "python scripts/game.py
stationinfo" writes from the running game.
"""
import argparse
import csv
import io
import json
import math
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_map as mm
import netbuild as nb

ROOT = nb.ROOT
XSI = "{http://www.w3.org/2001/XMLSchema-instance}type"
# the plan and its preview sit beside the chosen map's other files ("true scale/Wellington stations.json",
# "1.5x/Wellington 1.5x stations.json"); main() sets them from --map
PLAN = os.path.join(ROOT, "true scale", "Wellington stations.json")
PREVIEW = os.path.join(ROOT, "true scale", "Wellington stations preview.png")
PREFABS = os.path.join(ROOT, "cache", "station_prefabs.json")
GTFS = os.path.join(ROOT, "cache", "gtfs", "metlink_full.zip")
SEA_CUT = 40.5            # ground lower than this is sea
STEP = 4.0                # spacing of points along the track, metres
LEAVE_OUT = ("funicular", "light_rail", "subway", "monorail", "miniature", "tram")
RAIL_GRADE = 0.04         # the build's grade for the railway: a join steeper than this is warned about
ROAD_GRADE = 0.10         # an access link steeper than this is flagged
MARGINS = (30.0, 50.0, 80.0, 120.0)            # line taken out past each end of a through station
MARGINS_TERMINUS = (60.0, 100.0, 140.0, 180.0)  # a terminus fans six tracks into two, so longer
JOIN_CLEAR = 6.0          # two joins closer than this (centre to centre) for over 10 m overlap
RADIUS_FLOOR = 80.0       # a join may follow the line's own tight curves, but never tighter than this
SMALL = "Train Station"
TERMINUS = "End of the line Trainstation"
# role: through (anchor=centre), terminus (a terminus building at the line's end) or end
# (a through building with its far end at the line's end)
KINDS = {"Wellington": (TERMINUS, "terminus"), "Johnsonville": (SMALL, "end")}
LINES = {
    "Johnsonville": ("Crofton Downs", "Ngaio", "Awarua Street", "Simla Crescent", "Box Hill",
                     "Khandallah", "Raroa", "Johnsonville"),
    "Hutt Valley": ("Ngauranga", "Petone", "Western Hutt", "Ava", "Woburn", "Waterloo", "Melling"),
}
GROUND_ROAD_BAD = ("Highway", "Ramp", "Expressway", "Tunnel", "Elevated", "Slope", "Bridge")


# ---------------------------------------------------------------- real stations

def stations_osm(lat, lon, scale):
    q = ('[out:json][timeout:180];('
         'node["railway"~"^(station|halt)$"]({b});'
         'way["railway"~"^(station|halt)$"]({b});'
         'node["public_transport"="station"]["train"="yes"]({b});'
         'way["public_transport"="station"]["train"="yes"]({b}););out tags center;')
    return mm.overpass("stations", q, mm.frame(lat, lon, scale))["elements"]


def pick_stations(elements, frame):
    """The railway stations, one per name, in game coordinates."""
    out = {}
    for e in elements:
        t = e.get("tags", {})
        name = t.get("name")
        if not name:
            continue
        kind = (t.get("station", "") + " " + t.get("railway", "") + " " + t.get("usage", "")).lower()
        if any(k in kind for k in LEAVE_OUT) or "cable car" in name.lower() or t.get("railway:preserved") == "yes" \
                or t.get("usage") == "tourism" or t.get("tourism"):
            continue
        p = e if "lat" in e else e.get("center")
        if not p:
            continue
        x, z = frame.xz(p)
        if abs(x) > nb.EDGE or abs(z) > nb.EDGE:
            continue
        key = name.replace(" Railway Station", "").replace(" Station", "").replace(" railway station", "").strip()
        # a railway=station node is the best point; keep the first of the others
        rank = 0 if (e["type"] == "node" and t.get("railway") in ("station", "halt")) else 1
        if key not in out or rank < out[key]["rank"]:
            out[key] = {"name": key, "osm": f"{e['type']}/{e['id']}", "lat": p["lat"], "lon": p["lon"],
                        "x": round(x, 1), "z": round(z, 1), "rank": rank, "railway": t.get("railway")}
    for s in out.values():
        del s["rank"]
    return sorted(out.values(), key=lambda s: s["name"])


def gtfs_platforms(frame):
    """Metlink's rail platforms by station name: the mean of each station's platform stops (or the
    station's own stop when it has no platforms listed), in game coordinates."""
    if not os.path.exists(GTFS):
        return {}
    with zipfile.ZipFile(GTFS) as z:
        rows = list(csv.DictReader(io.TextIOWrapper(z.open("stops.txt"), "utf-8-sig")))
    by = {}
    for r in rows:
        if not re.fullmatch(r"[A-Z]{4}\d*", r["stop_id"]) or not r["stop_name"].endswith(" Station"):
            continue
        name = r["stop_name"][:-len(" Station")].strip()
        plat = bool(re.fullmatch(r"[A-Z]{4}\d+", r["stop_id"]))
        x, z = frame.xz({"lat": float(r["stop_lat"]), "lon": float(r["stop_lon"])})
        by.setdefault(name, {"plat": [], "main": []})["plat" if plat else "main"].append((x, z, r["stop_id"]))
    out = {}
    for name, d in by.items():
        pts = d["plat"] or d["main"]
        out[name] = {"x": float(np.mean([p[0] for p in pts])), "z": float(np.mean([p[1] for p in pts])),
                     "stops": [p[2] for p in pts]}
    return out


# ---------------------------------------------------------------- the built network

def vec(e):
    return np.array([float(e.find(k).text) for k in ("x", "y", "z")])


def bezier(a, b, c, d, n):
    t = np.linspace(0, 1, n)[:, None]
    u = 1 - t
    return a * u ** 3 + b * 3 * u * u * t + c * 3 * u * t * t + d * t ** 3


def middle_points(sp, sd, ep, ed):
    """NetSegment.CalculateMiddlePoints with smooth ends (as in scripts/terrain_sim.py)."""
    dv = ep - sp
    dist = math.hypot(dv[0], dv[2])
    dn = dv / dist if dist > 0 else dv
    if (sd[0] * dn[0] + sd[2] * dn[2] > 0.999) and (ed[0] * dn[0] + ed[2] * dn[2] < -0.999):
        return sp + sd * dist * 0.3, ep + ed * dist * 0.3
    if sd[0] * ed[0] + sd[2] * ed[2] >= -0.999:
        den = sd[0] * ed[2] - sd[2] * ed[0]
        if abs(den) > 1e-9:
            rx, rz = ep[0] - sp[0], ep[2] - sp[2]
            u = (rx * ed[2] - rz * ed[0]) / den
            v = (rx * sd[2] - rz * sd[0]) / den
            u = min(max(u, dist * 0.1), dist)
            v = min(max(v, dist * 0.1), dist)
            s = u + v
            return sp + sd * min(u, s * 0.3), ep + ed * min(v, s * 0.3)
    return sp + sd * dist * 0.3, ep + ed * dist * 0.3


def load_segments(path, keep):
    """Segments of a Move It file whose prefab passes keep(prefab): dicts with the node ids, end
    positions and directions, the prefab, points every few metres, and the 11 points the station
    command samples."""
    root = ET.parse(path).getroot()
    nodes = {}
    for s in root.findall("state"):
        if s.get(XSI) == "NodeState":
            nodes[int(s.find("id").text) & 0xFFFFFF] = vec(s.find("position"))
    out = []
    for s in root.findall("state"):
        if s.get(XSI) != "SegmentState":
            continue
        prefab = s.find("prefabName").text
        if not keep(prefab):
            continue
        a, d = vec(s.find("startPosition")), vec(s.find("endPosition"))
        ad, dd = vec(s.find("startDirection")), vec(s.find("endDirection"))
        b, c = middle_points(a, ad, d, dd)
        n = max(2, int(np.linalg.norm(d - a) / STEP) + 2)
        out.append({"a": int(s.find("startNodeId").text) & 0xFFFFFF, "b": int(s.find("endNodeId").text) & 0xFFFFFF,
                    "id": int(s.find("id").text) & 0xFFFFFF,
                    "A": a, "D": d, "ad": ad, "dd": dd, "prefab": prefab,
                    "P": bezier(a, b, c, d, n), "S11": bezier(a, b, c, d, 11)})
    return out


def chains(segs):
    """Join segments into runs between junctions and ends. Each run has its points, the prefab
    and segment index at each point, its end node ids, and whether each end is a line end."""
    deg, at = {}, {}
    for i, sg in enumerate(segs):
        for n in (sg["a"], sg["b"]):
            deg[n] = deg.get(n, 0) + 1
            at.setdefault(n, []).append(i)
    used, runs = set(), []
    for i in range(len(segs)):
        if i in used:
            continue
        cur, node = i, segs[i]["a"]
        seen = {i}
        while deg[node] == 2:
            nxt = [j for j in at[node] if j != cur][0]
            if nxt in seen:
                break
            seen.add(nxt)
            cur = nxt
            node = segs[cur]["b"] if segs[cur]["a"] == node else segs[cur]["a"]
        start = node
        pts, kinds, idx = [], [], []
        while True:
            used.add(cur)
            sg = segs[cur]
            P = sg["P"] if sg["a"] == node else sg["P"][::-1]
            first = not pts
            pts += list(P if first else P[1:])
            kinds += [sg["prefab"]] * (len(P) if first else len(P) - 1)
            idx += [cur] * (len(P) if first else len(P) - 1)
            node = sg["b"] if sg["a"] == node else sg["a"]
            if deg[node] != 2:
                break
            nxt = [j for j in at[node] if j != cur]
            if not nxt or nxt[0] in used:
                break
            cur = nxt[0]
        P = np.array(pts)
        s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(P[:, [0, 2]], axis=0), axis=1))])
        runs.append({"P": P, "s": s, "kind": kinds, "seg": idx, "ends": (start, node),
                     "lineEnd": (deg[start] == 1, deg[node] == 1)})
    return runs


def nearest(runs, x, z):
    best = None
    for r, run in enumerate(runs):
        d = np.hypot(run["P"][:, 0] - x, run["P"][:, 2] - z)
        i = int(np.argmin(d))
        if best is None or d[i] < best[0]:
            best = (float(d[i]), r, i)
    return best


def point_at(run, s):
    """Point (x, y, z) at distance s along a run, or None off its ends."""
    S, P = run["s"], run["P"]
    if s < -1e-6 or s > S[-1] + 1e-6:
        return None
    s = min(max(s, 0.0), S[-1])
    i = max(1, min(int(np.searchsorted(S, s)), len(S) - 1))
    t = (s - S[i - 1]) / max(S[i] - S[i - 1], 1e-6)
    return P[i - 1] + (P[i] - P[i - 1]) * t


# ---------------------------------------------------------------- the station buildings

def turn(a, v):
    """Rotate x z by a, as a building at angle a turns its own frame (the mod's Turn)."""
    c, s = math.cos(a), math.sin(a)
    return np.array([v[0] * c - v[1] * s, v[0] * s + v[1] * c])


class Geom:
    """A station building from stationinfo, in its own frame at angle 0 (x east, z north; the
    front, where the game puts its road, is +z)."""

    def __init__(self, rec):
        self.name = rec["name"]
        self.hw, self.hl = rec["width"] * 4.0, rec["length"] * 4.0
        P = np.array(rec["track"], float)[:, [0, 2]]
        opens = np.array(rec["openEnds"], float)[:, [0, 2]] if rec["openEnds"] else np.zeros((0, 2))
        self.P = P
        self.open = np.array([len(opens) and np.min(np.hypot(*(opens - p).T)) < 0.5 for p in P], bool)
        # the axis: the track's own direction, from each path's two ends (stationinfo lists them in
        # pairs), weighted by length; as the mod's fixed StationAxis does from the paths themselves
        u, ref = np.zeros(2), None
        for i in range(0, len(P) - 1, 2):
            v = P[i + 1] - P[i]
            if np.hypot(*v) < 40:
                continue
            if ref is None:
                ref = v
            u += v if v @ ref >= 0 else -v
        if ref is None:
            u = P[-1] - P[0]
        self.u0 = u / np.hypot(*u)
        perp = np.array([-self.u0[1], self.u0[0]])
        al, lt = P @ self.u0, P @ perp
        self.c0 = self.u0 * (al.min() + al.max()) / 2 + perp * lt.mean()
        self.half = (al.max() - al.min()) / 2
        oa = (P[self.open] - self.c0) @ self.u0 if self.open.any() else np.array([0.0])
        self.openMin, self.openMax = float(oa.min()), float(oa.max())
        self.terminus = self.openMax < 0.25 * self.half or self.openMin > -0.25 * self.half
        self.track_length = 2 * self.half
        # the track envelope (platforms stick out of some lots): the track's box, 12 m wide each side
        self.env = (P[:, 0].min() - 12, P[:, 0].max() + 12, P[:, 1].min() - 12, P[:, 1].max() + 12)

    def place(self, T, d, side, anchor):
        """Where the mod puts the building for station x z dx dz side= anchor=: its angle, position
        and the world positions of its track, lot, envelope and front road."""
        left = np.array([-d[1], d[0]])
        base = math.atan2(d[1], d[0]) - math.atan2(self.u0[1], self.u0[0])
        best = None
        for a in (base, base + math.pi):
            ref0 = self.c0 + self.u0 * self.half if anchor == "end" else self.c0
            if anchor == "end" and turn(a, self.u0) @ d < 0:
                ref0 = self.c0 - self.u0 * self.half
            p = T - turn(a, ref0)
            lat = (p - T) @ left
            if self.terminus:
                score = -(turn(a, self.u0) @ d) * (1 if self.openMax > 0.25 * self.half else -1)
            elif side == "left":
                score = lat
            elif side == "right":
                score = -lat
            else:
                score = 1 if a == base else 0
            if best is None or score > best[0]:
                best = (score, a, p)
        _, a, pos = best
        W = lambda v: pos + turn(a, v)
        track = np.array([W(v) for v in self.P])
        al = (track - T) @ d
        lt = np.abs((track - T) @ left)
        box = lambda x0, x1, z0, z1: np.array([W((x0, z0)), W((x1, z0)), W((x1, z1)), W((x0, z1))])
        axis = turn(a, self.u0)
        return {"angle": a, "pos": pos, "track": track, "open": self.open, "along0": float(al.min()),
                "along1": float(al.max()), "corridor": float(lt.max()) + 6.0, "axis": axis,
                "lot": box(-self.hw, self.hw, -self.hl, self.hl), "env": box(*self.env),
                "front": np.array([W((-self.hw, self.hl + 8)), W((self.hw, self.hl + 8))]),
                "out": W((0, 1)) - W((0, 0))}


def in_box(box, pts):
    """Which of pts lie inside the rotated rectangle given by its four corners."""
    o, ex, ez = box[0], box[1] - box[0], box[3] - box[0]
    r = pts - o
    a, b = r @ ex / (ex @ ex), r @ ez / (ez @ ez)
    return (a >= 0) & (a <= 1) & (b >= 0) & (b <= 1)


def box_grid(box, step=8.0):
    o, ex, ez = box[0], box[1] - box[0], box[3] - box[0]
    na, nb_ = max(2, int(np.hypot(*ex) / step) + 1), max(2, int(np.hypot(*ez) / step) + 1)
    A, B = np.meshgrid(np.linspace(0, 1, na), np.linspace(0, 1, nb_))
    return o + A.ravel()[:, None] * ex + B.ravel()[:, None] * ez


# ---------------------------------------------------------------- the station command, offline

class Net:
    """The built railway and roads, arranged for working the station command through."""

    def __init__(self, rail, roads, frame):
        self.rail, self.frame = rail, frame
        self.S11 = np.array([s["S11"] for s in rail])                    # (n, 11, 3)
        self.A = np.array([s["A"] for s in rail])
        self.D = np.array([s["D"] for s in rail])
        ch = (self.D - self.A)[:, [0, 2]]
        self.chlen = np.hypot(ch[:, 0], ch[:, 1])
        self.chn = ch / np.maximum(self.chlen, 1e-9)[:, None]
        self.deg = {}
        for i, s in enumerate(rail):
            for n in (s["a"], s["b"]):
                self.deg.setdefault(n, []).append(i)
        self.railpts = np.concatenate([s["P"] for s in rail])
        self.railseg = np.concatenate([[i] * len(s["P"]) for i, s in enumerate(rail)])
        ok = [s for s in roads if not any(k in s["prefab"] for k in GROUND_ROAD_BAD)]
        bad = [s for s in roads if any(k in s["prefab"] for k in ("Highway", "Ramp", "Expressway"))]
        self.roadpts = np.concatenate([s["P"] for s in ok]) if ok else np.zeros((0, 3))
        self.roadname = np.concatenate([[s["prefab"]] * len(s["P"]) for s in ok]) if ok else np.zeros(0)
        self.roadtree = cKDTree(self.roadpts[:, [0, 2]])
        self.allroad = np.concatenate([s["P"] for s in roads])[:, [0, 2]]
        self.hwy = np.concatenate([s["P"] for s in bad])[:, [0, 2]] if bad else np.zeros((0, 2))
        self.hwytree = cKDTree(self.hwy) if len(self.hwy) else None

    def node_out(self, node, seg_i):
        """Direction leaving a node away from its segment seg_i, flat (the mod's OutOf)."""
        s = self.rail[seg_i]
        v = -(s["ad"] if s["a"] == node else s["dd"])
        v = np.array([v[0], v[2]])
        n = np.hypot(*v)
        return v / n if n > 0 else np.zeros(2)

    def node_pos(self, node, seg_i):
        s = self.rail[seg_i]
        return s["A"] if s["a"] == node else s["D"]

    def cut(self, T, d, along0, along1, corridor, margin):
        """The segments the station command takes out, and the loose nodes it leaves."""
        left = np.array([-d[1], d[0]])
        par = np.abs(self.chn @ d) >= math.cos(math.radians(35))
        q = self.S11[:, :, [0, 2]] - T
        al, lt = q @ d, np.abs(q @ left)
        inside = ((al >= along0 - margin) & (al <= along1 + margin) & (lt <= corridor)).any(axis=1)
        cut = np.nonzero(par & inside & (self.chlen >= 0.1))[0]
        cutset = set(int(i) for i in cut)
        loose = []
        for i in cut:
            for n in (self.rail[i]["a"], self.rail[i]["b"]):
                rest = [j for j in self.deg[n] if j not in cutset]
                if rest and n not in [l[0] for l in loose]:
                    loose.append((n, rest[0]))
        return cutset, loose


def join_curve(S, sd, L, ld):
    """The mod's JoinTrack curve from S (leaving along sd) to L (leaving along ld): its points,
    least radius, a factor that turns the height difference into the steepest grade, and length."""
    len3 = float(np.linalg.norm(L - S))
    k = 0.35 * len3
    S2, L2 = S[[0, 2]], L[[0, 2]]
    B = np.array([S2, S2 + sd * k, L2 + ld * k, L2])
    t = np.linspace(0, 1, 65)[:, None]
    u = 1 - t
    pts = u ** 3 * B[0] + 3 * u * u * t * B[1] + 3 * u * t * t * B[2] + t ** 3 * B[3]
    v = 3 * u * u * (B[1] - B[0]) + 6 * u * t * (B[2] - B[1]) + 3 * t * t * (B[3] - B[2])
    acc = 6 * u * (B[2] - 2 * B[1] + B[0]) + 6 * t * (B[3] - 2 * B[2] + B[1])
    sp = np.hypot(v[:, 0], v[:, 1])
    cross = np.abs(v[:, 0] * acc[:, 0] - v[:, 1] * acc[:, 1])
    rad = np.where(cross > 1e-9, sp ** 3 / np.maximum(cross, 1e-12), np.inf)
    tt = t[:, 0]
    gfac = float(np.max(6 * tt * (1 - tt) / np.maximum(sp, 1e-6)))
    length = float(np.sum(np.hypot(*np.diff(pts, axis=0).T)))
    return pts, float(rad.min()), gfac, length


def work_through(net, geom, T, d, side, anchor, margin, rlim, max_grade, end_ok=False, join_mode="all"):
    """Everything about one placement: the cut, joins, height, lot and what is wrong with it."""
    pl = geom.place(T, d, side, anchor)
    cutset, loose = net.cut(T, d, pl["along0"], pl["along1"], pl["corridor"], margin)
    why = []
    if not cutset:
        why.append("no line runs along it")
    kinds = sorted({net.rail[i]["prefab"] for i in cutset} - {"Train Track"})
    if kinds:
        why.append("takes out " + ", ".join(kinds))
    mid = (pl["along0"] + pl["along1"]) / 2
    axis = pl["axis"] if pl["axis"] @ d >= 0 else -pl["axis"]
    joins = []
    for p, op in zip(pl["track"], pl["open"]):
        if not op:
            continue
        sal = (p - T) @ d - mid
        best = None
        for n, si in loose:
            L = net.node_pos(n, si)
            lal = (L[[0, 2]] - T) @ d - mid
            if lal * sal <= 0 or abs(lal) < abs(sal) - 1:
                continue
            dist = float(np.hypot(*(L[[0, 2]] - p)))
            if best is None or dist < best[0]:
                best = (dist, n, si, L)
        if best is None:
            # the far end of an end-of-line station has nothing beyond it, which is right
            if not (end_ok and sal > 0):
                why.append("an open end has no line to join")
            continue
        _, n, si, L = best
        sd = axis * (1 if sal > 0 else -1)
        # the station's height is not known yet; the mod's 3D length differs from the flat one by
        # well under 1 % at the grades allowed
        pts, rmin, gfac, length = join_curve(np.array([p[0], L[1], p[1]]), sd, L, net.node_out(n, si))
        joins.append({"from": [round(float(p[0]), 1), round(float(p[1]), 1)], "node": int(n),
                      "to": [round(float(L[0]), 1), round(float(L[1]), 1), round(float(L[2]), 2)],
                      "length": round(length, 1), "minRadius": round(rmin, 0), "gfac": gfac, "pts": pts,
                      "yLine": float(L[1]), "piece": net.rail[si]["prefab"], "dist": float(np.hypot(*(L[[0, 2]] - p)))})
    unjoined = []
    if join_mode == "one":
        # as the mod's joins=one: only the nearest open end to each loose end is joined
        keep = {}
        for k, j in enumerate(joins):
            if j["node"] not in keep or j["dist"] < joins[keep[j["node"]]]["dist"]:
                keep[j["node"]] = k
        unjoined = [j["from"] for k, j in enumerate(joins) if keep[j["node"]] != k]
        joins = [j for k, j in enumerate(joins) if keep[j["node"]] == k]
    # joins must not lie on top of each other: two curves into one loose end arrive along the
    # same direction, and so does any pair that comes within a track's width for a stretch
    for k1 in range(len(joins)):
        for k2 in range(k1 + 1, len(joins)):
            j1, j2 = joins[k1], joins[k2]
            close = cKDTree(j2["pts"]).query(j1["pts"])[0] < JOIN_CLEAR
            run_len = float(np.sum(np.hypot(*np.diff(j1["pts"], axis=0).T)[close[1:] & close[:-1]]))
            if j1["node"] == j2["node"] or run_len > 10.0:
                n_same = sum(1 for j in joins if j["node"] == j1["node"])
                why.append(f"{n_same} joins meet one loose end and overlap" if j1["node"] == j2["node"]
                           else f"two joins run within {JOIN_CLEAR:.0f} m of each other for {run_len:.0f} m")
                break
        else:
            continue
        break
    # the station's height: the joins as gentle as they can be, then nearest the ground
    g_track = net.frame.ground(pl["track"][:, 0], pl["track"][:, 1])
    gmean = float(np.mean(net.frame.ground(*box_grid(pl["env"]).T)))
    if joins:
        ys = np.array([j["yLine"] for j in joins])
        cand = np.arange(ys.min() - 0.5, ys.max() + 0.55, 0.1)
        worst = np.max([np.abs(cand - j["yLine"]) * j["gfac"] for j in joins], axis=0)
        best = worst.min()
        pick = cand[worst <= best + 0.002]
        y = float(pick[np.argmin(np.abs(pick - gmean))])
    else:
        y = float(np.mean(g_track))
    for j in joins:
        j["grade"] = round(abs(y - j["yLine"]) * j["gfac"], 3)
    if any(j["minRadius"] < rlim for j in joins):
        why.append(f"a join curves at {min(j['minRadius'] for j in joins):.0f} m radius")
    if any(j["grade"] > max_grade + 1e-6 for j in joins):
        why.append(f"a join climbs {100 * max(j['grade'] for j in joins):.1f} %")
    # what is under the station: other line, roads, sea; and how far the ground is from it
    foot = lambda pts: in_box(pl["lot"], pts) | in_box(pl["env"], pts)
    R = 450.0
    win = lambda Q: (np.abs(Q[:, 0] - T[0]) < R) & (np.abs(Q[:, -1] - T[1]) < R)
    rmask = win(net.railpts) & ~np.isin(net.railseg, list(cutset))
    if foot(net.railpts[rmask][:, [0, 2]]).any():
        why.append("other line left under the station")
    roads_under = int(foot(net.allroad[win(net.allroad)]).sum())
    if roads_under:
        why.append(f"{roads_under * STEP:.0f} m of built road under the lot")
    G = np.concatenate([box_grid(pl["lot"]), box_grid(pl["env"])])
    g = net.frame.ground(G[:, 0], G[:, 1])
    sea = float((g < SEA_CUT).mean())
    if sea > 0.1:
        why.append(f"{100 * sea:.0f} % of the lot is sea")
    earth = float(np.mean(np.abs(g - y)))
    return {"pl": pl, "cut": sorted(cutset), "loose": loose, "joins": joins, "y": round(y, 2), "why": why,
            "earth": round(earth, 1), "dig": round(float(max(0.0, (g - y).max())), 1),
            "fill": round(float(max(0.0, (y - g).max())), 1), "sea": round(sea, 2), "roadsUnder": roads_under,
            "margin": margin, "side": side, "anchor": anchor, "T": T, "d": d, "joinMode": join_mode,
            "unjoined": unjoined,
            "lineRemoved": round(float(sum(net.chlen[i] for i in cutset)), 0)}


def access(net, w):
    """The road along the station's front and the shortest clear link to a built road."""
    F = w["pl"]["front"]
    y = w["y"]
    fpts = F[0] + np.linspace(0, 1, 33)[:, None] * (F[1] - F[0])
    # rail the link must not cross: what is left of the line, the station's own track and its joins
    keep = [i for i in range(len(net.rail)) if i not in set(w["cut"])]
    rail = [net.railpts[np.isin(net.railseg, keep)][:, [0, 2]], w["pl"]["track"]] + [j["pts"] for j in w["joins"]] \
        + list(w.get("throatPts", []))
    tr = w["pl"]["track"]
    for i in range(len(tr)):
        for k in range(i + 1, len(tr)):
            rail.append(tr[i] + np.linspace(0, 1, 40)[:, None] * (tr[k] - tr[i]))
    railtree = cKDTree(np.concatenate(rail))
    ground_front = net.frame.ground(fpts[:, 0], fpts[:, 1])
    out = {"front": [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in F], "y": y,
           "frontGround": [round(float(ground_front.min()), 1), round(float(ground_front.max()), 1)]}
    # an existing road along the front already
    dd, ii = net.roadtree.query(fpts, distance_upper_bound=10.0)
    if np.isfinite(dd).sum() >= 8:
        j = int(ii[np.isfinite(dd)][0])
        out.update(kind="front on a built road", road=str(net.roadname[j]), length=0.0, grade=0.0,
                   link=None, roadY=round(float(net.roadpts[j][1]), 2))
        return out
    # every nearby road point from each end and the middle of the front, scored by the length a
    # road would need to climb to it at ROAD_GRADE; crossing the railway costs 300 m (it needs a
    # level crossing or a bridge), and crossing a motorway, or the station, is not allowed
    best = None
    for f in (F[0], F[1], (F[0] + F[1]) / 2):
        ds, idx = net.roadtree.query(f, k=200, distance_upper_bound=600.0)
        for dist, j in zip(np.atleast_1d(ds), np.atleast_1d(idx)):
            if not np.isfinite(dist):
                break
            q = net.roadpts[j]
            need = max(float(dist), abs(float(q[1]) - y) / ROAD_GRADE)
            if best is not None and dist >= best[0]:
                break
            n = max(2, int(dist / 3) + 1)
            seg = f + np.linspace(0, 1, n)[:, None] * (q[[0, 2]] - f)
            if net.hwytree is not None and (net.hwytree.query(seg[1:-1])[0] < 12).any():
                continue
            if (in_box(w["pl"]["lot"], seg[1:]) | in_box(w["pl"]["env"], seg[1:])).any():
                continue
            crosses = bool((railtree.query(seg)[0] < 9).any())
            score = need + (300.0 if crosses else 0.0)
            if best is None or score < best[0]:
                best = (score, float(dist), f, q, str(net.roadname[j]), seg, crosses)
    if best is None:
        out.update(kind="no clear link within 600 m", link=None, length=None, grade=None)
        return out
    _, dist, f, q, name, seg, crosses = best
    gl = net.frame.ground(seg[:, 0], seg[:, 1])
    lin = y + (q[1] - y) * np.linspace(0, 1, len(seg))
    out.update(kind="link across the railway (needs a level crossing or bridge)" if crosses else "link", road=name, link=[[round(float(f[0]), 1), round(float(f[1]), 1), round(y, 2)],
                                             [round(float(q[0]), 1), round(float(q[2]), 1), round(float(q[1]), 2)]],
               length=round(dist, 1), grade=round(abs(float(q[1]) - y) / max(dist, 1.0), 3),
               roadY=round(float(q[1]), 2), earth=round(float(np.max(np.abs(gl - lin))), 1))
    return out


# ---------------------------------------------------------------- the plan

def run_radius(run):
    """The line's radius of curve at each point of a run, from points 20 m either side."""
    if "rad" not in run:
        P = run["P"][:, [0, 2]]
        k = 5
        r = np.full(len(P), np.inf)
        a, b, c = P[:-2 * k], P[k:-k], P[2 * k:]
        ab, bc, ca = np.hypot(*(b - a).T), np.hypot(*(c - b).T), np.hypot(*(a - c).T)
        cross = np.abs((b - a)[:, 0] * (c - a)[:, 1] - (b - a)[:, 1] * (c - a)[:, 0])
        r[k:-k] = np.where(cross > 1e-6, ab * bc * ca / np.maximum(2 * cross, 1e-9), np.inf)
        run["rad"] = r
    return run["rad"]


def radius_limit(run, T, wanted, reach=300.0):
    """The tightest curve a join may have here: wanted, or the line's own tightest curve within
    reach of the station if that is tighter, but never under RADIUS_FLOOR."""
    r = run_radius(run)
    near = np.hypot(run["P"][:, 0] - T[0], run["P"][:, 2] - T[1]) < reach
    own = float(r[near].min()) if near.any() else np.inf
    return max(RADIUS_FLOOR, min(wanted, 0.95 * own))


def candidates(run, s_here, length, role, slide):
    """(shift, T, d) for each place along the run: the chord of the station's stretch; for the end
    of a line, the buffers or far end slid back from the line's end."""
    out = []
    if role == "through":
        for shift in sorted(np.arange(-slide, slide + 0.1, STEP * 2), key=abs):
            s = s_here + shift
            p0, p1 = point_at(run, s - length / 2), point_at(run, s + length / 2)
            if p0 is None or p1 is None:
                continue
            ch = (p1 - p0)[[0, 2]]
            out.append((float(shift), (p0[[0, 2]] + p1[[0, 2]]) / 2, ch / np.hypot(*ch)))
    else:
        k_end = 1 if run["lineEnd"][1] else 0
        S = run["s"][-1]
        for back in np.arange(0, slide + 0.1, STEP * 2):
            sb = S - back if k_end else back
            sa = sb - length if k_end else sb + length
            p0, p1 = point_at(run, sa), point_at(run, sb)
            if p0 is None or p1 is None:
                continue
            ch = (p1 - p0)[[0, 2]]
            out.append((float(back), p1[[0, 2]], ch / np.hypot(*ch)))
    return out


def lay_throat(net, w, a, frame, name):
    """For a terminus whose joins=one leaves platform tracks unjoined: a throat (scripts/throat.py)
    that joins them all. When one passes every check, w takes it: the wider cut it needs, its
    margin, joins=throat and no unjoined ends. Returns the throat tried, or None."""
    import throat
    print(f"      {name}: {len(w['unjoined'])} platform tracks unjoined; laying out a throat", flush=True)
    got = throat.design_best(net, w, w["rlim"], a.max_grade, frame)
    if got is None:
        print(f"      {name}: no throat fits")
        return None
    th, t, cut, loose = got
    c = th["checks"]
    print(f"      {name}: throat on platform track {th['trunkTrack']}, ladder at {th['ladderAngle']:.0f} degrees, "
          f"{c['turnouts']} turnouts, {c['length']:.0f} m of track, margin {th['margin']} m"
          + ("" if not th["problems"] else "; NOT USED: " + "; ".join(th["problems"])), flush=True)
    if th["problems"]:
        return th
    w.update(cut=cut, loose=loose, margin=th["margin"], joinMode="throat", unjoined=[], joins=[], throat=th,
             throatPts=[p["P"] for p in t.pieces],
             lineRemoved=round(float(sum(net.chlen[i] for i in cut)), 0))
    return th


def plan(a):
    m = a.the_map
    frame = m.frame()
    print("=== step 1/5: the real stations and platforms ===", flush=True)
    found = pick_stations(stations_osm(m.lat, m.lon, m.scale), frame)
    plats = gtfs_platforms(frame)
    print(f"  {len(found)} named stations in the map; Metlink platforms for "
          f"{sum(1 for s in found if s['name'] in plats)} of them")

    print("=== step 2/5: the built railway and roads ===", flush=True)
    rail = load_segments(m.railways, lambda p: p.startswith("Train"))
    roads = load_segments(m.roads, lambda p: not p.startswith("Train"))
    net = Net(rail, roads, frame)
    runs = chains(rail)
    print(f"  {len(rail)} railway pieces in {len(runs)} runs; {len(roads)} road pieces")

    recs = {p["name"]: p for p in json.load(open(PREFABS, encoding="utf-8"))} if os.path.exists(PREFABS) else {}
    if not recs:
        sys.exit(f"no {os.path.relpath(PREFABS, ROOT)}: run 'python scripts/game.py stationinfo' with the game running")
    geoms = {}

    print("=== step 3/5: a stretch of line, a side and a height for each station ===", flush=True)
    out, skipped, works = [], [], []
    # every station's real platform, so none slides onto a neighbour's
    reals = {}
    for st in found:
        pr = plats.get(st["name"])
        reals[st["name"]] = np.array([pr["x"], pr["z"]] if pr else [st["x"], st["z"]], float)
    for n_st, st in enumerate(found, 1):
        name = st["name"]
        real = plats.get(name)
        rx, rz = (real["x"], real["z"]) if real else (st["x"], st["z"])
        dist, r, i = nearest(runs, rx, rz)
        if dist > a.max_dist:
            skipped.append(f"{name}: {dist:.0f} m from the built railway")
            print(f"  {n_st}/{len(found)} {name}: left out, {dist:.0f} m from the built railway", flush=True)
            continue
        prefab, role = KINDS.get(name, (SMALL, "through"))
        for o in a.set or []:
            k, v = o.split("=", 1)
            if k.lower() == name.lower():
                prefab, _, rr = v.partition(":")
                role = rr or role
        if prefab not in recs:
            sys.exit(f"{prefab} is not in {os.path.relpath(PREFABS, ROOT)}")
        geom = geoms.setdefault(prefab, Geom(recs[prefab]))
        run = runs[r]
        if role != "through" and not any(run["lineEnd"]):
            role = "through"
        sides = ("left", "right") if not geom.terminus else ("any",)
        real_xz = np.array([rx, rz])
        # where to try: along the line from the platform, and for a through station near the end
        # of a line (Western Hutt, while the Melling line stops short) at the line's end as well
        tries = []
        if role == "through":
            tries += [(sh, T, d, "through") for sh, T, d in candidates(run, run["s"][i], geom.track_length, "through", a.slide)]
            ends = [run["s"][-1] - run["s"][i] if run["lineEnd"][1] else None, run["s"][i] if run["lineEnd"][0] else None]
            if any(e_ is not None and e_ < geom.track_length + a.slide_end for e_ in ends):
                tries += [(sh, T, d, "end") for sh, T, d in candidates(run, run["s"][i], geom.track_length, "end", a.slide_end)]
        else:
            tries += [(sh, T, d, role) for sh, T, d in candidates(run, run["s"][i], geom.track_length, role, a.slide_end)]
        if geom.terminus:
            # a terminus is wide (six tracks, 128 m), so it may also sit a little to one side of the
            # line's end; its joins fan out to the line anyway
            tries = [(sh + abs(o) / 4, T + o * np.array([-d[1], d[0]]), d, rl)
                     for sh, T, d, rl in tries for o in (0.0, -8.0, 8.0, -16.0, 16.0, -24.0, 24.0)]
        best, fallback, near = None, None, None
        for shift, T, d, rl in tries:
            if best is not None and abs(shift) > best[1]["off"] + 40:
                continue                               # cannot come nearer the platform than the best
            anchor = "centre" if rl == "through" else "end"
            rlim = radius_limit(run, T, a.min_radius)
            for side in sides:
                for m in (MARGINS_TERMINUS if geom.terminus else MARGINS):
                    w = work_through(net, geom, T, d, side, anchor, m, rlim, a.max_grade, end_ok=(rl == "end"),
                                     join_mode="one" if geom.terminus else "all")
                    w["shift"], w["rlim"], w["role"] = shift, rlim, rl
                    off = float(np.hypot(*(w["pl"]["track"].mean(axis=0) - real_xz)))
                    w["off"] = off
                    c_ = w["pl"]["track"].mean(axis=0)
                    for o_name, o_xz in reals.items():
                        od = float(np.hypot(*(c_ - o_xz)))
                        if o_name != name and (od < a.min_gap / 2 or od < off):
                            w["why"].append(f"strays towards {o_name}")
                            break
                    steep = max([j["grade"] for j in w["joins"]] or [0.0])
                    # a good one: the nearest to the real platform first, then the gentlest
                    score = off + w["earth"] * 5 + (m - 30) * 0.5 + max(0.0, steep - RAIL_GRADE) * 2000
                    bad = len(w["why"]) * 1000 + score
                    if fallback is None or bad < fallback[0]:
                        fallback = (bad, w)
                    if off <= a.near and (near is None or bad < near[0]):
                        near = (bad, w)
                    if not w["why"]:
                        if best is None or score < best[0]:
                            best = (score, w)
                        break                          # a wider margin would only relay more line
        w = best[1] if best else fallback[1]
        role, anchor = w["role"], w["anchor"]
        throat_tried = None
        if w["unjoined"]:
            throat_tried = lay_throat(net, w, a, frame, name)
        acc = access(net, w)
        if best is not None and not geom.terminus:
            # the other side too, if its access is much better and it is also good
            other = "right" if w["side"] == "left" else "left"
            w2 = work_through(net, geom, w["T"], w["d"], other, anchor, w["margin"], w["rlim"], a.max_grade,
                              end_ok=(role == "end"), join_mode=w["joinMode"])
            if not w2["why"]:
                for k in ("shift", "rlim", "role", "off"):
                    w2[k] = w[k]
                acc2 = access(net, w2)
                cost = lambda ww, aa: ww["earth"] * 5 + (999 if aa.get("length") is None else
                                                         aa["length"] + 300 * ("across" in aa["kind"])
                                                         + max(0.0, aa["grade"] - ROAD_GRADE) * aa["length"] * 10)
                if cost(w2, acc2) < cost(w, acc):
                    w, acc = w2, acc2
        alt = None
        if near is not None and near[1] is not w and w["off"] > a.near:
            n_ = near[1]
            alt = {"x0": round(float(n_["T"][0]), 2), "z0": round(float(n_["T"][1]), 2),
                   "dx": round(float(n_["d"][0]), 4), "dz": round(float(n_["d"][1]), 4), "side": n_["side"],
                   "anchor": n_["anchor"], "margin": n_["margin"], "y": n_["y"],
                   "offsetFromPlatform": round(n_["off"], 1), "problems": n_["why"],
                   "joins": [{k: v for k, v in j.items() if k not in ("pts", "gfac", "yLine", "dist")} for j in n_["joins"]]}
        pl = w["pl"]
        centre = pl["track"].mean(axis=0)
        dvec = w["d"]
        rel = centre - np.array([rx, rz])
        warn = [] if best else [f"no good stretch within {a.slide:.0f} m; least bad: " + "; ".join(w["why"])]
        problems = list(w["why"])
        if w["unjoined"]:
            # a terminus on a single line where no throat (a ladder of turnouts) passes its checks:
            # one platform track is joined and the rest need a throat laid by hand
            problems.append(f"only {len(w['joins'])} of {len(w['joins']) + len(w['unjoined'])} platform tracks "
                            f"joined (joins=one); the other {len(w['unjoined'])} need a throat laid by hand"
                            + (f" (the best throat tried: {'; '.join(throat_tried['problems'])})" if throat_tried else ""))
        if w.get("throat"):
            n_e = sum(1 for k in w["throat"]["kinds"].values() if k == "E")
            warn.append(f"all {n_e} platform tracks joined by a throat of {w['throat']['checks']['turnouts']} turnouts "
                        f"(joins=throat), new and not yet tried in the game")
        # rules relaxed to get it here, said plainly
        if w["off"] > a.near:
            warn.append(f"{w['off']:.0f} m from the real platform")
        if w["rlim"] < a.min_radius - 0.5 and any(j["minRadius"] < a.min_radius for j in w["joins"]):
            warn.append(f"joins curve at {min(j['minRadius'] for j in w['joins']):.0f} m radius, under {a.min_radius:.0f} m, "
                        f"following the line's own curves")
        if role == "end" and not geom.terminus:
            warn.append("far open end left unjoined at the end of the line; whether trains reverse there is unchecked")
        if any(j["grade"] > RAIL_GRADE + 1e-6 for j in w["joins"]):
            warn.append(f"a join climbs {100 * max(j['grade'] for j in w['joins']):.1f} %, over the build's "
                        f"{100 * RAIL_GRADE:.0f} % for the railway")
        if acc["kind"].startswith("no clear"):
            warn.append("no clear access road")
        elif "across" in acc["kind"]:
            warn.append("the access link crosses the railway")
        elif acc.get("grade") and acc["grade"] > ROAD_GRADE:
            warn.append(f"access link climbs {100 * acc['grade']:.0f} %")
        if w["dig"] > 10 or w["fill"] > 10:
            warn.append(f"the lot needs up to {w['dig']:.0f} m dug and {w['fill']:.0f} m filled")
        line = next((k for k, v in LINES.items() if name in v), "main")
        e = dict(st, line=line, prefab=prefab, role=role, anchor=anchor,
                 real={"source": "Metlink platforms " + ",".join(real["stops"]) if real else "OpenStreetMap node",
                       "x": round(rx, 1), "z": round(rz, 1)},
                 distance=round(dist, 1), trackLength=round(geom.track_length, 1),
                 x0=round(float(w["T"][0]), 2), z0=round(float(w["T"][1]), 2),
                 dx=round(float(dvec[0]), 4), dz=round(float(dvec[1]), 4),
                 side=w["side"], margin=w["margin"], y=w["y"], shift=round(w["shift"], 1),
                 offset={"along": round(float(rel @ dvec), 1),
                         "across": round(float(rel @ np.array([-dvec[1], dvec[0]])), 1),
                         "distance": round(float(np.hypot(*rel)), 1)},
                 building={"x": round(float(pl["pos"][0]), 1), "z": round(float(pl["pos"][1]), 1),
                           "angleDegrees": round(math.degrees(pl["angle"]) % 360, 1)},
                 cut={"segments": len(w["cut"]), "metres": w["lineRemoved"]},
                 joins=[{k: v for k, v in j.items() if k not in ("pts", "gfac", "yLine", "dist")} for j in w["joins"]],
                 ground={"meanOff": w["earth"], "dig": w["dig"], "fill": w["fill"], "sea": w["sea"]},
                 joinRadiusLimit=round(w["rlim"], 0), joinMode=w["joinMode"], unjoinedEnds=w["unjoined"],
                 nearPlatform=alt, access=acc, good=not problems, problems=problems, warnings=warn,
                 throat=w.get("throat"))
        out.append(e)
        works.append((e, w, near[1] if alt else None))
        print(f"  {n_st}/{len(found)} {name}: {'good' if not problems else 'COMPROMISE'}, {w['shift']:+.0f} m along, "
              f"{e['offset']['distance']:.0f} m from the platform, side {w['side']}, margin {w['margin']:.0f}, "
              f"y {w['y']:.1f}", flush=True)

    print("=== step 4/5: write the plan ===", flush=True)
    # stations too close together, as when one slid a long way to find straight track
    for i_, e1 in enumerate(out):
        for e2 in out[i_ + 1:]:
            gap = math.hypot(e1["building"]["x"] - e2["building"]["x"], e1["building"]["z"] - e2["building"]["z"])
            if gap < a.min_gap:
                for e_, o_ in ((e1, e2), (e2, e1)):
                    e_["warnings"].append(f"only {gap:.0f} m from {o_['name']}")
    for e in out:
        acc = e["access"]
        al = (f"front on {acc['road']}" if acc["kind"].startswith("front") else
              f"link {acc['length']:.0f} m at {100 * acc['grade']:.1f} % to {acc['road']}" if acc.get("length") else acc["kind"])
        j = ", ".join(f"{x['length']:.0f} m r{x['minRadius']:.0f} {100 * x['grade']:.1f}%" for x in e["joins"])
        print(f"  {e['name']:15s} {e['prefab']:29s} {e['role']:8s} off platform {e['offset']['distance']:5.0f} m "
              f"(along {e['offset']['along']:+5.0f}), joins [{j}]; {al}")
        for pv in ([] if e["good"] else e["problems"]):
            print(f"      COMPROMISE: {pv}")
        for wv in e["warnings"]:
            print(f"      {wv}")
    for s in skipped:
        print(f"  left out: {s}")
    json.dump({"note": "made by scripts/make_stations.py; send with --place", "stations": out, "leftOut": skipped},
              open(PLAN, "w", encoding="utf-8"), indent=1)
    print(f"  {len(out)} stations written to {os.path.relpath(PLAN, ROOT)}")

    print("=== step 5/5: the preview ===", flush=True)
    preview(net, frame, works)
    print(f"  written to {os.path.relpath(PREVIEW, ROOT)}")


# ---------------------------------------------------------------- the preview

def preview(net, frame, works, half=260.0, px=360):
    from PIL import Image, ImageDraw, ImageFont
    cols = 4
    rows = (len(works) + cols - 1) // cols
    img = Image.new("RGB", (cols * px, rows * (px + 34)), (255, 255, 255))
    try:
        font = ImageFont.truetype("arial.ttf", 12)
    except OSError:
        font = ImageFont.load_default()
    for k, (e, w, alt) in enumerate(works):
        ox, oy = (k % cols) * px, (k // cols) * (px + 34)
        cx, cz = w["pl"]["track"].mean(axis=0)
        sc = px / (2 * half)
        P = lambda x, z: (ox + (x - cx + half) * sc, oy + 34 + (cz + half - z) * sc)
        # hillshade of the ground
        xs = cx - half + (np.arange(px) + 0.5) / sc
        zs = cz + half - (np.arange(px) + 0.5) / sc
        X, Z = np.meshgrid(xs, zs)
        g = frame.ground(X.ravel(), Z.ravel()).reshape(px, px)
        gy, gx = np.gradient(g, 1 / sc)
        shade = np.clip(0.75 + (gx * -0.6 + gy * 0.6) * 0.6, 0.35, 1.0)
        base = np.where(g < SEA_CUT, 0.0, 1.0)
        rgb = np.stack([shade * (200 * base + 150 * (1 - base)), shade * (205 * base + 190 * (1 - base)),
                        shade * (190 * base + 230 * (1 - base))], -1)
        img.paste(Image.fromarray(rgb.astype(np.uint8)), (ox, oy + 34))
        dr = ImageDraw.Draw(img)
        box = (cx - half - 40, cx + half + 40, cz - half - 40, cz + half + 40)
        near = lambda Q: (Q[:, 0] > box[0]) & (Q[:, 0] < box[1]) & (Q[:, 2] > box[2]) & (Q[:, 2] < box[3])
        roads = net.roadpts[near(net.roadpts)] if len(net.roadpts) else []
        for q in roads:
            x, y = P(q[0], q[2])
            dr.rectangle([x - 1, y - 1, x + 1, y + 1], fill=(120, 120, 120))
        if net.hwytree is not None:
            for q in net.hwy[(net.hwy[:, 0] > box[0]) & (net.hwy[:, 0] < box[1]) & (net.hwy[:, 1] > box[2]) & (net.hwy[:, 1] < box[3])]:
                x, y = P(q[0], q[1])
                dr.rectangle([x - 1, y - 1, x + 1, y + 1], fill=(185, 150, 110))
        cut = set(w["cut"])
        for i, s in enumerate(net.rail):
            Q = s["P"]
            if not near(Q).any():
                continue
            col = (220, 30, 30) if i in cut else (30, 30, 30)
            dr.line([P(q[0], q[2]) for q in Q], fill=col, width=3 if i in cut else 2)
        pl = w["pl"]
        for bx, col in ((pl["env"], (90, 120, 230)), (pl["lot"], (30, 60, 200))):
            dr.polygon([P(*c) for c in bx], outline=col)
        tr = pl["track"]
        for i in range(0, len(tr) - 1, 2):
            dr.line([P(*tr[i]), P(*tr[i + 1])], fill=(255, 255, 255), width=3)
        for j in w["joins"]:
            dr.line([P(*q) for q in j["pts"]], fill=(240, 150, 0), width=3)
        if e.get("throat"):
            import throat
            throat.draw(dr, P, e["throat"], width=3, clip=(ox, oy + 34, ox + px - 1, oy + px + 33))
        for q in w["unjoined"]:
            x, y = P(*q)
            dr.rectangle([x - 4, y - 4, x + 4, y + 4], fill=(220, 30, 30))
        acc = access(net, w)
        if alt is not None:
            dr.polygon([P(*c) for c in alt["pl"]["lot"]], outline=(200, 0, 200))
        f = pl["front"]
        dr.line([P(*f[0]), P(*f[1])], fill=(0, 160, 60), width=4)
        if acc.get("link"):
            a_, b_ = acc["link"]
            dr.line([P(a_[0], a_[1]), P(b_[0], b_[1])], fill=(0, 200, 90), width=3)
        rx, rz = e["real"]["x"], e["real"]["z"]
        x, y = P(rx, rz)
        dr.ellipse([x - 5, y - 5, x + 5, y + 5], outline=(200, 0, 200), width=3)
        x, y = P(e["x"], e["z"])
        dr.line([x - 5, y - 5, x + 5, y + 5], fill=(200, 0, 200), width=2)
        dr.line([x - 5, y + 5, x + 5, y - 5], fill=(200, 0, 200), width=2)
        status = "good" if e["good"] else "compromise: " + "; ".join(e["problems"])[:60]
        dr.text((ox + 4, oy + 2), f"{e['name']} - {e['prefab']} ({e['role']})", fill=(0, 0, 0), font=font)
        dr.text((ox + 4, oy + 17), f"{e['offset']['distance']:.0f} m from platform, {status}", fill=(0, 0, 0) if e["good"] else (190, 0, 0), font=font)
        dr.rectangle([ox, oy, ox + px - 1, oy + px + 33], outline=(160, 160, 160))
    dr = ImageDraw.Draw(img)
    img.save(PREVIEW)


# ---------------------------------------------------------------- the game

def station_lines(e, dry, with_y=True):
    head = (f"station {e['x0']} {e['z0']} {e['dx']} {e['dz']} side={e['side']} anchor={e['anchor']} "
            f"margin={e.get('margin', 30)}" + (f" y={e['y']}" if with_y and "y" in e else "")
            + (f" joins={e['joinMode']}" if e.get("joinMode", "all") != "all" else "") + (" dry" if dry else ""))
    if e.get("joinMode") == "throat":
        import throat
        return [head, e["prefab"]] + throat.lines_for(e["throat"])
    return [head, e["prefab"]]


def place(a):
    import game
    import maps
    game.require_map(a.the_map.name)     # the plan is in the chosen map's coordinates
    p = json.load(open(PLAN, encoding="utf-8"))
    if a.exact:      # whole names (make_city.py names the stations the city does not have yet)
        todo = [e for e in p["stations"] if e["name"] in (a.only or [])]
    else:
        todo = [e for e in p["stations"] if not a.only or any(o.lower() in e["name"].lower() for o in a.only)]
    held = [e for e in todo if not e.get("good") and not a.force]
    todo = [e for e in todo if e not in held]
    for e in held:
        print(f"  {e['name']}: held back, a compromise ({'; '.join(e['problems'])}); --force sends it anyway")
    print(f"{'Asking about' if a.dry else 'Placing'} {len(todo)} stations", flush=True)
    for n, e in enumerate(todo, 1):
        ans = game.send(station_lines(e, a.dry, not a.no_y), timeout=60)
        if not ans.get("ok"):
            print(f"  {n}/{len(todo)} {e['name']}: the game says {ans.get('error')}")
            continue
        joins = ans.get("joins", [])
        print(f"  {n}/{len(todo)} {e['name']}: angle {ans['angleDegrees']} (plan {e['building']['angleDegrees']}), "
              f"position {ans.get('position')} (plan {e['building']['x']}, {e['y']}, {e['building']['z']}), "
              f"{len(ans['cutSegments'])} line pieces {'to take out' if a.dry else 'taken out'} (plan {e['cut']['segments']}), "
              f"{len(ans['openEnds'])} open ends" + ("" if a.dry else f", building {ans.get('building')}, {len(joins)} joins"),
              flush=True)
        for j in joins:
            if j.get("error"):
                print(f"      join from {j['stationNode']} failed: {j['error']}")
        th = ans.get("throat")
        if th:
            n_ends = sum(1 for k in e["throat"]["kinds"].values() if k in ("E", "L"))
            print(f"      throat: {len(th.get('resolved', {}))} of {n_ends} ends found; {th.get('plannedNodes')} new nodes "
                  f"and {th.get('plannedSegments')} pieces planned, {th.get('nodes')} and {th.get('segments')} made; "
                  f"{len(th.get('errors', []))} errors", flush=True)
            for err in th.get("errors", [])[:20]:
                print("      " + err)
        for note in ans.get("notes", []):
            print("      " + note)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    import maps
    maps.add_argument(ap)
    ap.add_argument("--set", nargs="*", help="NAME=PREFAB[:through|terminus|end] to choose a station's building")
    ap.add_argument("--max-dist", type=float, default=None,
                    help="leave out stations further than this from the track (default 120 m real: 120 x the map's scale in the game)")
    ap.add_argument("--slide", type=float, default=None,
                    help="how far along the line a through station may move (default 600 m real, times the map's scale)")
    ap.add_argument("--slide-end", type=float, default=120.0, help="how far back from the line's end a terminus may move")
    ap.add_argument("--max-grade", type=float, default=0.06,
                    help="steepest a join may climb; a station is level, so on the Johnsonville line's 1 in 40 "
                         "the joins cannot keep to the railway's 4 %%")
    ap.add_argument("--near", type=float, default=None,
                    help="when the chosen place is further than this from the platform, also give the least bad within it "
                         "(default 60 m real, times the map's scale)")
    ap.add_argument("--min-gap", type=float, default=300.0, help="warn when two stations are closer than this")
    ap.add_argument("--min-radius", type=float, default=150.0, help="tightest curve a join may have, metres")
    ap.add_argument("--place", action="store_true", help="send the plan to the game")
    ap.add_argument("--dry", action="store_true", help="with --place, change nothing in the game")
    ap.add_argument("--no-y", action="store_true", help="with --place, leave out y= (for a mod without it)")
    ap.add_argument("--only", nargs="*", help="with --place, only stations whose names contain these")
    ap.add_argument("--exact", action="store_true", help="with --only, the names are whole names, and none means no station")
    ap.add_argument("--force", action="store_true", help="with --place, send compromises too")
    a = ap.parse_args()
    global PLAN, PREVIEW
    a.the_map = m = maps.get(a.map)
    # real distances (how far a station may lie from the track, slide from its platform) grow with the
    # map's scale; the building, the line's end, margins, joins and gaps are game sizes and stay as they are
    a.max_dist = 120.0 * m.scale if a.max_dist is None else a.max_dist
    a.slide = 600.0 * m.scale if a.slide is None else a.slide
    a.near = 60.0 * m.scale if a.near is None else a.near
    PLAN = m.base + " stations.json"
    PREVIEW = m.base + " stations preview.png"
    if a.place:
        place(a)
    else:
        plan(a)


if __name__ == "__main__":
    main()
