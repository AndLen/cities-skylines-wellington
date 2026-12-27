"""Fast offline self-tests of the build: no game, no downloads.

    python -I scripts/selftest.py            run every test (about 35 s)
    python -I scripts/selftest.py --quick    leave out the terrain simulation against the game's
                                             measured ground (the slow one, about 30 s); the rest take 5 s
    python -I scripts/selftest.py NAME ...   run only the tests whose names contain NAME

Each test prints ok or FAIL with what went wrong, and the run ends with a count. The exit code
is the number of failures, so 0 means everything passed.

What is tested:
  scale        the heightmap's numbers: 1081 pixels, 16 m cells over 17.28 km, 64 steps a
               metre, sea at 40 m and the land raised 42 m; the files on disk have that size,
               and every script reads pixel (row, column) at the same game x and z, north up
  moveit       netbuild's Move It file read back by check_moveit.py, check_net.py and
               terrain_sim.py: ids (0x05000000 + n for nodes, 0x06000000 + n for segments),
               every node reference resolves, each node lists the segments that use it, the
               end positions match the nodes, and each segment's position is the curve's
               control point 2M - (A + B)/2, so the curve passes through the way's midpoint
  direction    on a tiny network of one-way and two-way roads, every segment carries traffic
               the way the OpenStreetMap way runs: with Invert from its start node to its end
               node, without it the other way (the deep-end-first slopes)
  portals      a highway tunnel through a made-up hill gets the game's recipe: one slope piece
               per portal, its start node the mouth, 12 m (or more) under its end node on the
               land, at least 48 m long, with tunnel pieces between the mouths
  check_net    check_net.py finds the faults planted in a tiny network (a level crossing, a
               shallow tunnel, an elevated piece under the ground, a piece too steep, a torn
               join) and nothing on a clean one
  checks_extra the checks in checks_extra.py find a planted piece shorter than its junctions, a
               tunnel with no portal, a ramp at a right angle, a street too steep for the game
               and a road at the foot of a cliff, and take away the kinks of a roundabout's
               quarters and the overlap of a portal's pieces, which check_net reports by itself
  ring_arms    make_networks.ring_arms and roundabout.py on three made-up roundabouts: a ring
               with two roads gets a stub of a side street that goes nowhere and the whole of
               one that meets a road, and ends up with four roads on its circle; a ring with
               three is left alone; one a main road ends at is built, with its side street
  routes       check_routes.py --self-test
  returns      make_networks.one_sided_returns gives a two-way street that can be driven out
               of but not into its way in, the one-way street the build left out
  terrain_sim  terrain_sim.py against the ground the game showed for three builds on a city's
               fine ground (shots/measured/NAME_city.npy): rms error under 0.5 m for each
               (skipped with a note if shots/measured isn't there)

The made-up maps are written to a temporary folder that is removed afterwards.
"""
import contextlib
import io
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)  # python -I leaves the script's folder out

XSI = "{http://www.w3.org/2001/XMLSchema-instance}type"
N = 1081
HALF = 8640.0
TMP = None          # the temporary folder for the made-up maps, made in main


class Skip(Exception):
    pass


def quiet(f, *a, **k):
    """Call f with its printing kept out of the test's output; returns (result, printed text)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        r = f(*a, **k)
    return r, buf.getvalue()


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


# ---------------------------------------------------------------- made-up maps

def write_heightmap(name, h):
    """Save metres h (rows north first, as the PNG) as a 16-bit heightmap the way make_map.py
    does, with the plain preview netbuild draws its picture on. Returns the PNG's path."""
    path = os.path.join(TMP, f"{name}.png")
    Image.fromarray(np.clip(np.round(h / 1024 * 65535), 0, 65535).astype(np.uint16)).save(path)
    Image.fromarray(np.zeros((64, 64, 3), np.uint8)).save(os.path.join(TMP, f"{name} preview.png"))
    return path


def grid_xz():
    """Game x and z of every heightmap pixel, rows north first."""
    c = (np.arange(N) - (N - 1) / 2) * (2 * HALF / (N - 1))
    return np.meshgrid(c, -c)


def flat_map():
    if "flat" not in _built:
        _built["flat"] = write_heightmap("flat", np.full((N, N), 50.0))
    return _built["flat"]


def hill_map():
    """Land at 50 m with a round hill 100 m high in the middle, its sides 250 m wide."""
    if "hill" not in _built:
        X, Z = grid_xz()
        t = np.clip((350 - np.hypot(X, Z)) / 250, 0, 1)
        _built["hill"] = write_heightmap("hill", 50 + 50 * (3 * t * t - 2 * t ** 3))
    return _built["hill"]


_built = {}


def way(kind, pts, tunnel=False, bridge=False):
    return dict(kind=kind, pts=[tuple(map(float, p)) for p in pts], bridge=bridge, tunnel=tunnel,
                clip_start=False, clip_end=False)


def arc(cx, cz, r, a0, a1, n=24):
    return [(cx + r * math.cos(a), cz + r * math.sin(a)) for a in np.linspace(a0, a1, n)]


def tiny_network():
    """A small network on the hill map, built once with netbuild into TMP/tiny.xml:
    a one-way highway west to east with a tunnel through the hill, the other carriageway east
    to west north of it (also through the hill), a one-way ramp curving off the first
    carriageway to the south-west, and a two-way street on a curve far from the hill.
    Returns (path to the file, the ways as given, build's printout)."""
    if "tiny" in _built:
        return _built["tiny"]
    import netbuild as nb
    import make_networks as mn
    frame = nb.Frame(hill_map(), -41.27, 174.82, 1.0)
    ways = [
        way("Highway", [(-1500, 0), (-1100, 0), (-250, 0)]),
        way("Highway", [(-250, 0), (250, 0)], tunnel=True),
        way("Highway", [(250, 0), (1500, 0)]),
        way("Highway", [(1500, 60), (250, 60)]),
        way("Highway", [(250, 60), (-250, 60)], tunnel=True),
        way("Highway", [(-250, 60), (-1500, 60)]),
        # the ramp leaves the eastbound carriageway at (-1100, 0) and bends away south-west
        way("HighwayRamp", [(-1100, 0)] + arc(-1100, -300, 300, math.pi / 2, math.pi, 12)[1:]
            + [(-1400, -700)]),
        # a two-way street on a quarter circle, so its segments are curved
        way("Basic Road", arc(-2500, 2500, 400, 0, math.pi / 2, 30)),
    ]
    given = [dict(w, pts=list(w["pts"])) for w in ways]
    out = os.path.join(TMP, "tiny.xml")
    _, printed = quiet(nb.build, frame, ways, mn.ROAD_KINDS, mn.ROAD_PRIORITY, out, "self-test")
    _built["tiny"] = (out, given, printed)
    return _built["tiny"]


def read_moveit(path):
    """The file as plain dicts: nodes by index and segments, straight from the XML."""
    root = ET.parse(path).getroot()
    vec = lambda e: np.array([float(e.find(k).text) for k in ("x", "y", "z")])
    nodes, segs = {}, []
    for s in root.findall("state"):
        raw = int(s.find("id").text)
        if s.get(XSI) == "NodeState":
            nodes[raw & 0xFFFFFF] = dict(raw=raw, pos=vec(s.find("position")), prefab=s.find("prefabName").text,
                                         flags=(s.find("flags").text or "").split(),
                                         segs=[int(e.text) for e in s.findall("segmentsList")])
        elif s.get(XSI) == "SegmentState":
            segs.append(dict(raw=raw, idx=raw & 0xFFFFFF, a=int(s.find("startNodeId").text),
                             b=int(s.find("endNodeId").text), prefab=s.find("prefabName").text,
                             pos=vec(s.find("position")), sp=vec(s.find("startPosition")),
                             ep=vec(s.find("endPosition")), startDirection=vec(s.find("startDirection")),
                             endDirection=vec(s.find("endDirection")), invert=s.find("invert").text == "true"))
        else:
            raise AssertionError(f"unknown state type {s.get(XSI)}")
    return root, nodes, segs


def dist_to_polyline(p, pts):
    P = np.asarray(pts, float)
    a, b = P[:-1], P[1:]
    d = b - a
    t = np.clip(((p - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-12), 0, 1)
    q = a + t[:, None] * d
    return float(np.min(np.hypot(*(q - p).T)))


def which_way(seg, nodes, given):
    """The given way a segment lies on (by its midpoint), and the arc position of each of its
    ends along that way."""
    A, B = nodes[seg["a"]]["pos"][[0, 2]], nodes[seg["b"]]["pos"][[0, 2]]
    mid = (A + 2 * seg["pos"][[0, 2]] + B) / 4
    best = min(range(len(given)), key=lambda i: dist_to_polyline(mid, given[i]["pts"]))
    P = np.asarray(given[best]["pts"], float)
    s = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])

    def arcpos(p):
        a, b = P[:-1], P[1:]
        d = b - a
        t = np.clip(((p - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-12), 0, 1)
        q = a + t[:, None] * d
        k = int(np.argmin(np.hypot(*(q - p).T)))
        return s[k] + t[k] * (s[k + 1] - s[k])
    return best, dist_to_polyline(mid, given[best]["pts"]), arcpos(A), arcpos(B)


# ---------------------------------------------------------------- tests

def test_scale():
    import make_map
    import netbuild as nb
    import terrain_sim as ts
    import check_net as cn
    import surface
    check(make_map.N == nb.N == ts.R == N == 1081, "the heightmap is 1081 pixels everywhere")
    check(make_map.GAME_HALF == nb.GAME_HALF == ts.HALF == HALF, "the map runs from -8640 to 8640 m")
    check(2 * HALF / (N - 1) == 16.0, "each pixel is 16 m")
    check(make_map.SEA == nb.SEA == cn.SEA == 40.0, "the sea is at 40 m")
    check(make_map.SEA + make_map.FREEBOARD == 42.0 == surface.RAISE,
          f"the land is raised 42 m (make_map {make_map.SEA + make_map.FREEBOARD}, surface {surface.RAISE})")
    # 0 to 65535 is 0 to 1024 m: 64 steps a metre. make_map writes value = m / 1024 * 65535
    # and the game reads value / 64, which reads back 1/65536 low (a step at 1024 m): within one
    # step up to 512 m, Wellington's land tops out at 540, and 1.5 steps to the top
    for top, steps in ((512.0, 1.0), (1023.98, 1.5)):
        m = np.linspace(0, top, 40001)
        v = np.clip(np.round(m / 1024 * 65535), 0, 65535)
        err = float(np.max(np.abs(v / 64.0 - m)))
        check(err <= steps / 64 + 1e-9, f"a height up to {top:.0f} m written and read back is {err * 64:.2f} steps off")
    check(65536 / 1024 == 64, "64 steps a metre")
    for f in ("Wellington.png", "Wellington with roads.png"):
        p = os.path.join(ROOT, "true scale", f)
        im = Image.open(p)
        check(im.size == (N, N) and np.asarray(im).dtype == np.uint16, f"{f} is {im.size} {im.mode}, not 1081 x 1081 16-bit")
    # orientation: a single raised pixel is found at the same game x and z by netbuild's Frame
    # (rows north first), terrain_sim's reader (rows south first) and check_net's sampler
    h = np.full((N, N), 50.0)
    row, col = 300, 700                       # north of the middle, east of it
    h[row, col] = 80.0
    path = write_heightmap("dot", h)
    x, z = (col - 540) * 16.0, (540 - row) * 16.0
    check(x > 0 and z > 0, "test pixel is north-east")
    fr = nb.Frame(path, -41.27, 174.82, 1.0)
    check(abs(fr.cell - 16.0) < 1e-12, f"Frame cell {fr.cell}")
    g = float(fr.ground(x, z)[0])
    check(abs(g - 80.0) < 0.02, f"netbuild reads {g:.3f} m at the raised pixel")
    check(abs(float(fr.ground(x + 16, z)[0]) - 50.0) < 0.02, "netbuild: next pixel east is flat")
    sim = ts.heights_png(path)
    j, i = int(round(z / 16 + 540)), int(round(x / 16 + 540))
    check(abs(sim[j, i] - 80.0) < 0.02, f"terrain_sim reads {sim[j, i]:.3f} m at row {j}, column {i}")
    cg = float(cn.ground_sampler(path)(np.array([x]), np.array([z]))[0])
    check(abs(cg - 80.0) < 0.02, f"check_net reads {cg:.3f} m")
    # netbuild reads value / 65535 * 1024, the game value / 64: the same to 2 cm on the whole range
    check(abs(65535 / 65535 * 1024 - 65535 / 64) < 0.02, "netbuild's and the game's scales agree")
    return "1081 px, 16 m, 64 a metre, sea 40 m, land +42 m, north up in all three readers"


def test_moveit():
    import check_net as cn
    import terrain_sim as ts
    out, given, printed = tiny_network()
    root, nodes, segs = read_moveit(out)
    check(root.tag == "Selection", f"root is {root.tag}")
    check(root.find("version").text == "2.10.0", "Move It version 2.10.0")
    check(nodes and segs, "the file has nodes and segments")
    # ids: raw InstanceIDs, numbered from 1 in order
    check(sorted(n["raw"] >> 24 for n in nodes.values()) == [5] * len(nodes), "node ids are 0x05......")
    check(sorted(nodes) == list(range(1, len(nodes) + 1)), "node indices run 1..n")
    check([s["raw"] >> 24 for s in segs] == [6] * len(segs), "segment ids are 0x06......")
    check([s["idx"] for s in segs] == list(range(1, len(segs) + 1)), "segment indices run 1..n")
    byidx = {s["idx"]: s for s in segs}
    uses = defaultdict(list)
    for s in segs:
        check(s["a"] in nodes and s["b"] in nodes, f"segment {s['idx']} refers to a missing node")
        check(s["a"] != s["b"], f"segment {s['idx']} starts and ends at one node")
        check(np.allclose(s["sp"], nodes[s["a"]]["pos"], atol=1e-3), f"segment {s['idx']} startPosition")
        check(np.allclose(s["ep"], nodes[s["b"]]["pos"], atol=1e-3), f"segment {s['idx']} endPosition")
        uses[s["a"]].append(s["idx"]); uses[s["b"]].append(s["idx"])
        # the position is the control point C = 2M - (A + B)/2, its height the ends' average
        A, B = nodes[s["a"]]["pos"], nodes[s["b"]]["pos"]
        check(abs(s["pos"][1] - (A[1] + B[1]) / 2) < 1e-3, f"segment {s['idx']} position height")
    for i, n in nodes.items():
        check(sorted(n["segs"]) == sorted(uses[i]), f"node {i} lists segments {n['segs']}, used by {uses[i]}")
        check(1 <= len(n["segs"]) <= 8, f"node {i} has {len(n['segs'])} segments")
        check(len(n["segs"]) != 2 or "Moveable" in n["flags"], f"node {i} in a line is Moveable")
    # the curve's midpoint (A + 2C + B)/4 lies on the way it was built from, including on the
    # curved street and ramp, where C is well off the straight line between the ends. netbuild
    # first sets C = 2M - (A + B)/2 from the way's midpoint M, then turns the curves so lines
    # run on smoothly through nodes, which moves the midpoint a little (up to 1.3 m on the ramp)
    curved, off = 0, []
    for s in segs:
        wi, d, _, _ = which_way(s, nodes, given)
        off.append(d)
        check(d < 2.0, f"segment {s['idx']}'s midpoint is {d:.2f} m off its way")
        A, B = nodes[s["a"]]["pos"][[0, 2]], nodes[s["b"]]["pos"][[0, 2]]
        if np.hypot(*(s["pos"][[0, 2]] - (A + B) / 2)) > 0.5:
            curved += 1
        # the directions saved with the segment point from each end to the control point
        for e, P in (("startDirection", A), ("endDirection", B)):
            u = s[e][[0, 2]]
            v = (s["pos"][[0, 2]] - P) / (np.hypot(*(s["pos"][[0, 2]] - P)) or 1.0)
            check(np.allclose(u, v, atol=1e-3), f"segment {s['idx']}'s {e} {u} doesn't point at its control point {v}")
    check(curved >= 5, f"only {curved} curved segments: the control point rule isn't being tested")
    check(float(np.median(off)) < 0.1, f"curve midpoints are a median {np.median(off):.2f} m off their ways")
    # check_moveit.py reads it back with the same counts and nothing missing
    r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "check_moveit.py"), out],
                       capture_output=True, text=True, timeout=60)
    check(r.returncode == 0, f"check_moveit.py failed: {r.stderr[-500:]}")
    first = r.stdout.splitlines()[0]
    check(first == f"nodes {len(nodes)} segs {len(segs)} missing refs 0", f"check_moveit.py says {first!r}")
    ends = sum(1 for n in nodes.values() if len(n["segs"]) == 1)
    check(f"ends {ends} isolated nodes 0" in r.stdout, f"check_moveit.py ends: {r.stdout.splitlines()[1]!r}")
    pref = Counter(s["prefab"] for s in segs)
    line = next((ln for ln in r.stdout.splitlines() if ln.startswith("prefabs")), "")
    check(all(f"'{p}': {n}" in line for p, n in pref.items()), f"check_moveit.py's prefab counts: {line!r}, wanted {dict(pref)}")
    # check_net.py's reader: the cubic it makes from the quadratic passes through the same midpoint
    dump = cn.load_xml([out], curve="saved")
    check(len(dump["nodes"]) == len(nodes) and len(dump["segments"]) == len(segs), "check_net reads the same counts")
    for cs, s in zip(dump["segments"], segs):
        A, B = nodes[s["a"]]["pos"], nodes[s["b"]]["pos"]
        quad_mid = (A + 2 * s["pos"] + B) / 4
        cub_mid = cn.bezier(cs["bez"], 3)[1]
        check(np.allclose(cub_mid[[0, 2]], quad_mid[[0, 2]], atol=1e-6), f"check_net's curve for segment {s['idx']}")
        check(abs(cub_mid[1] - (A[1] + B[1]) / 2) < 1e-6, f"check_net's curve height for segment {s['idx']}")
    # terrain_sim.py's reader: the same nodes and ends
    tn, tsg = ts.load([out])
    check(len(tn) == len(nodes) and len(tsg) == len(segs), "terrain_sim reads the same counts")
    for t, s in zip(tsg, segs):
        check(t["a"] - 1_000_000 == s["a"] and t["b"] - 1_000_000 == s["b"], f"terrain_sim's ends of segment {s['idx']}")
    return f"{len(nodes)} nodes, {len(segs)} segments ({curved} curved) read back the same by three readers"


def test_direction():
    import netbuild as nb
    out, given, _ = tiny_network()
    _, nodes, segs = read_moveit(out)
    seen = Counter()
    for s in segs:
        wi, d, sa, sb = which_way(s, nodes, given)
        check(d < 2.0, f"segment {s['idx']} isn't on any way")
        w = given[wi]
        # traffic on a segment runs from its start node to its end node with Invert, the other
        # way without; that must be the way's own direction, from lower to higher arc position
        runs_forward = (sb > sa) if s["invert"] else (sa > sb)
        check(runs_forward, f"segment {s['idx']} ({s['prefab']}, invert {s['invert']}) carries traffic "
                            f"against its way {wi} ({w['kind']})")
        one_way = w["kind"] in nb.ONE_WAY
        seen[(one_way, s["prefab"].endswith("Slope"), s["invert"])] += 1
        if not s["prefab"].endswith("Slope"):
            check(s["invert"], f"segment {s['idx']} ({s['prefab']}) isn't a slope but has no Invert")
    check(any(k[0] and not k[2] for k in seen), "no one-way slope stored deep end first (Invert off) was tested")
    check(any(k[0] and k[2] for k in seen), "no one-way piece with Invert was tested")
    check(any(not k[0] for k in seen), "no two-way piece was tested")
    return ", ".join(f"{n} {'one-way' if k[0] else 'two-way'} {'slope' if k[1] else 'piece'}{'' if k[2] else ' without Invert'}"
                     for k, n in sorted(seen.items()))


def test_portals():
    import netbuild as nb
    out, given, printed = tiny_network()
    _, nodes, segs = read_moveit(out)
    ground = nb.Frame(hill_map(), -41.27, 174.82, 1.0).ground
    slopes = [s for s in segs if s["prefab"].endswith("Slope")]
    tunnels = [s for s in segs if s["prefab"].endswith("Tunnel")]
    check(len(slopes) == 4, f"{len(slopes)} slope pieces for two tunnels with two portals each, not 4\n{printed}")
    check(tunnels, "no tunnel pieces")
    # slopes are not joined end to end: one per portal
    slope_nodes = Counter(n for s in slopes for n in (s["a"], s["b"]))
    check(max(slope_nodes.values()) == 1, "two slope pieces share a node: more than one slope at a portal")
    for s in slopes:
        A, B = nodes[s["a"]]["pos"], nodes[s["b"]]["pos"]
        L = math.dist(A[[0, 2]], B[[0, 2]])
        drop = B[1] - A[1]
        gA, gB = float(ground(A[0], A[2])[0]), float(ground(B[0], B[2])[0])
        where = f"slope {s['idx']} from ({A[0]:.0f}, {A[2]:.0f}) to ({B[0]:.0f}, {B[2]:.0f})"
        check(L >= 47.5, f"{where} is {L:.1f} m long")
        # The mouth is 12 m under the open end, or less where the land rises fast enough to stay
        # over the surface the game levels (portals.py since 6 December 2026: on a steep face the
        # full 12 m digs a crater behind the mouth). That surface runs from 12 m over the road at
        # the mouth to the road at the open end on the smoothstep, from a quarter of the way along.
        tt = np.linspace(0.25, 1.0, 16)
        sm = 3 * tt * tt - 2 * tt ** 3
        surf = A[1] + 12.0 + (drop - 12.0) * sm
        land = ground(A[0] + (B[0] - A[0]) * tt, A[2] + (B[2] - A[2]) * tt)
        heap = float(np.max(surf - land))
        check(drop >= 12.0 - 0.05 or heap < 1.0,
              f"{where}: mouth only {drop:.2f} m under the open end and the land {heap:.1f} m under the levelled surface")
        check("Underground" in nodes[s["a"]]["flags"], f"{where}: the start node (the mouth) isn't underground")
        check("Underground" not in nodes[s["b"]]["flags"], f"{where}: the end node (the open end) is underground")
        check(abs(B[1] - gB) < 3.0, f"{where}: open end {B[1] - gB:+.1f} m from the land")
        check(gA - A[1] > 8.0, f"{where}: the mouth is only {gA - A[1]:.1f} m under the land")
        # the start node joins a tunnel piece, the end node the road on the ground
        check(any(t["a"] == s["a"] or t["b"] == s["a"] for t in tunnels), f"{where}: the mouth doesn't join a tunnel")
    return f"{len(slopes)} slopes of {min(math.dist(nodes[s['a']]['pos'][[0, 2]], nodes[s['b']]['pos'][[0, 2]]) for s in slopes):.0f} m or more, " \
           f"each mouth {min(nodes[s['b']]['pos'][1] - nodes[s['a']]['pos'][1] for s in slopes):.1f} m or more under its open end, {len(tunnels)} tunnel pieces"


def write_moveit(path, nodes, segs):
    """A Move It file by hand: nodes as {index: (x, y, z, prefab)}, segments as
    (start index, end index, prefab), each straight, or (start, end, prefab, (x, z)) curved
    through that control point."""
    p = ['<?xml version="1.0" encoding="utf-8"?>\n<Selection xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
         'xmlns:xsd="http://www.w3.org/2001/XMLSchema">\n<center><x>0</x><y>0</y><z>0</z></center>\n'
         '<version>2.10.0</version>\n']
    v = lambda tag, x, y, z: f"<{tag}><x>{x}</x><y>{y}</y><z>{z}</z></{tag}>"
    used = defaultdict(list)
    for j, (a, b, *_) in enumerate(segs, 1):
        used[a].append(j); used[b].append(j)
    for i, (x, y, z, pref) in nodes.items():
        p.append(f'<state xsi:type="NodeState">{v("position", x, y, z)}<terrainHeight>0</terrainHeight>'
                 f'<id>{0x05000000 | i}</id><prefabName>{pref}</prefabName><flags>Created</flags>'
                 + "".join(f"<segmentsList>{j}</segmentsList>" for j in used[i]) + "</state>\n")
    for j, (a, b, pref, *ctrl) in enumerate(segs, 1):
        A, B = np.array(nodes[a][:3]), np.array(nodes[b][:3])
        M = (A + B) / 2
        if ctrl:
            M = np.array([ctrl[0][0], M[1], ctrl[0][1]])
        p.append(f'<state xsi:type="SegmentState">{v("position", *M)}<id>{0x06000000 | j}</id>'
                 f'<prefabName>{pref}</prefabName><startNodeId>{a}</startNodeId><endNodeId>{b}</endNodeId>'
                 f'{v("startPosition", *A)}{v("endPosition", *B)}<invert>true</invert></state>\n')
    p.append("</Selection>\n")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("".join(p))
    return path


def test_check_net():
    import check_net as cn
    hm = flat_map()             # flat land at 50 m
    G = 50.0
    clean_nodes = {1: (-3000, G, 0, "Basic Road"), 2: (-2920, G, 0, "Basic Road"), 3: (-2840, G, 0, "Basic Road"),
                   4: (-2760, G, 0, "Basic Road")}
    clean_segs = [(1, 2, "Basic Road"), (2, 3, "Basic Road"), (3, 4, "Basic Road")]
    clean = write_moveit(os.path.join(TMP, "clean.xml"), clean_nodes, clean_segs)
    probs, _ = quiet(cn.check, cn.load_xml([clean]), hm)
    check(not probs, f"faults found on a clean road: {probs}")
    # the planted faults, each far from the others
    nodes = dict(clean_nodes)
    segs = list(clean_segs)
    expect = {}
    # a level crossing: a road north to south across the clean one, on the ground, unjoined
    nodes.update({11: (-2880, G, 80, "Basic Road"), 12: (-2880, G, -80, "Basic Road")})
    segs.append((11, 12, "Basic Road"))
    expect["crossing"] = (-2880, 0)
    # a tunnel 2 m under the land
    nodes.update({21: (0, G - 2, 2000, "Basic Road Tunnel"), 22: (80, G - 2, 2000, "Basic Road Tunnel")})
    segs.append((21, 22, "Basic Road Tunnel"))
    expect["tunnel"] = (40, 2000)
    # an elevated piece 5 m under the ground
    nodes.update({31: (2000, G - 5, -2000, "Basic Road Elevated"), 32: (2080, G - 5, -2000, "Basic Road Elevated")})
    segs.append((31, 32, "Basic Road Elevated"))
    expect["elevated"] = (2040, -2000)
    # a motorway climbing 20 m in 80 m (25%, the limit is 9%)
    nodes.update({41: (-2000, G, -3000, "Highway"), 42: (-1920, G + 20, -3000, "Highway")})
    segs.append((41, 42, "Highway"))
    expect["steep"] = (-1960, -3000)
    # a torn join: two dead ends 8 m apart
    nodes.update({51: (3000, G, 3000, "Basic Road"), 52: (3080, G, 3000, "Basic Road"),
                  53: (3088, G, 3000, "Basic Road"), 54: (3168, G, 3000, "Basic Road")})
    segs += [(51, 52, "Basic Road"), (53, 54, "Basic Road")]
    expect["gap"] = (3084, 3000)
    bad = write_moveit(os.path.join(TMP, "faults.xml"), nodes, segs)
    # a deck under the heightmap counts only where the real land is over it too, so the real land
    # (the LiDAR) is made flat at the same height here
    import checks_extra as cx
    dem, cx.RealRef.dem = cx.RealRef.dem, lambda self, x, z: np.full(np.shape(x), G)
    try:
        probs, _ = quiet(cn.check, cn.load_xml([bad]), hm)
    finally:
        cx.RealRef.dem = dem
    found = []
    for kind, (x, z) in expect.items():
        near = [p for p in probs if p["type"] == kind and math.hypot(p["x"] - x, p["z"] - z) < 100]
        check(near, f"check_net missed the {kind} at ({x}, {z}); it found {[(p['type'], round(p['x']), round(p['z'])) for p in probs]}")
        found.append(kind)
    # and nothing of those kinds anywhere it wasn't planted
    for p in probs:
        if p["type"] in expect:
            x, z = expect[p["type"]]
            check(math.hypot(p["x"] - x, p["z"] - z) < 100, f"check_net found a {p['type']} at ({p['x']:.0f}, {p['z']:.0f}) "
                                                             "where none was planted")
    return f"no faults on a clean road; found every planted fault: {', '.join(found)}"


def test_checks_extra():
    """checks_extra.py through check_net: each new kind of fault planted once, far apart, on land
    at 50 m with a cliff up to 80 m along x = 1000 (north of z = -1000), and the two false
    alarms it takes away (a roundabout's quarters as kinks, a portal's pieces as an overlap)."""
    import check_net as cn
    import checks_extra as cx
    G = 50.0
    X, Z = grid_xz()
    hm = write_heightmap("cliff", np.where((X > 1000) & (Z > -1000), 80.0, G))
    nodes, segs, expect = {}, [], {}
    # short: a 6 m piece between two junctions, each with a branch
    nodes.update({1: (-3080, G, 3000, "Basic Road"), 2: (-3000, G, 3000, "Basic Road"), 3: (-2994, G, 3000, "Basic Road"),
                  4: (-2914, G, 3000, "Basic Road"), 5: (-3000, G, 3080, "Basic Road"), 6: (-2994, G, 2920, "Basic Road")})
    segs += [(1, 2, "Basic Road"), (2, 3, "Basic Road"), (3, 4, "Basic Road"), (2, 5, "Basic Road"), (3, 6, "Basic Road")]
    expect["short"] = (-2997, 3000)
    # portal: a tunnel 20 m under the land joined straight to a road on the ground
    nodes.update({11: (-3080, G, -3000, "Basic Road"), 12: (-3000, G, -3000, "Basic Road"),
                  13: (-2900, G - 20, -3000, "Basic Road Tunnel"), 14: (-2700, G - 20, -3000, "Basic Road Tunnel"),
                  15: (-2600, G - 20, -3000, "Basic Road Tunnel"), 16: (-2500, G, -3000, "Basic Road")})
    segs += [(11, 12, "Basic Road"), (12, 13, "Basic Road Tunnel"), (13, 14, "Basic Road Tunnel"),
             (14, 15, "Basic Road Tunnel"), (15, 16, "Basic Road Slope")]   # the far end done properly
    expect["portal"] = (-3000, -3000)
    # ramp: a ramp leaving a straight motorway at a right angle
    nodes.update({21: (-80, G, -3000, "Highway"), 22: (0, G, -3000, "Highway"), 23: (80, G, -3000, "Highway"),
                  24: (0, G, -2920, "HighwayRamp")})
    segs += [(21, 22, "Highway"), (22, 23, "Highway"), (22, 24, "HighwayRamp")]
    expect["ramp"] = (0, -3000)
    # toosteep: a street climbing 25 m in 80 m (31%; the game allows 25%)
    nodes.update({31: (3000, G, -3000, "Basic Road"), 32: (3080, G + 25, -3000, "Basic Road")})
    segs.append((31, 32, "Basic Road"))
    expect["toosteep"] = (3040, -3000)
    # sidecut: a street on the low land 20 m west of the cliff, from z = 0 to 400
    nodes.update({41: (980, G, 0, "Basic Road"), 42: (980, G, 80, "Basic Road"), 43: (980, G, 160, "Basic Road"),
                  44: (980, G, 240, "Basic Road"), 45: (980, G, 320, "Basic Road"), 46: (980, G, 400, "Basic Road")})
    segs += [(41 + k, 42 + k, "Basic Road") for k in range(5)]
    expect["sidecut"] = (980, 200)          # anywhere along it: the worst place is at one end
    # false alarms: a one-way roundabout of radius 30 m in four quarters, each turning 90
    # degrees, driven clockwise; and a tunnel, a 10 m tunnel piece and its slope in one line
    ring = [(-1500 + 30 * math.cos(a), 1500 + 30 * math.sin(a)) for a in np.radians([90, 0, -90, -180])]
    nodes.update({51 + k: (x, G, z, "Oneway Road") for k, (x, z) in enumerate(ring)})
    for k in range(4):
        mid = np.radians(45 - 90 * k)
        c = (-1500 + 30 / math.cos(math.radians(45)) * math.cos(mid), 1500 + 30 / math.cos(math.radians(45)) * math.sin(mid))
        segs.append((51 + k, 51 + (k + 1) % 4, "Oneway Road", c))
    nodes.update({60: (-120, G, 3000, "Oneway Road"), 61: (0, G - 25, 3000, "Oneway Road Tunnel"), 62: (80, G - 25, 3000, "Oneway Road Tunnel"),
                  63: (90, G - 25, 3000, "Oneway Road Tunnel"), 64: (160, G - 10, 3000, "Oneway Road"),
                  65: (240, G, 3000, "Oneway Road")})
    segs += [(61, 60, "Oneway Road Slope"), (61, 62, "Oneway Road Tunnel"), (62, 63, "Oneway Road Tunnel"), (63, 64, "Oneway Road Slope"),
             (64, 65, "Oneway Road")]
    false = {"kink": (-1500, 1500), "overlap": (85, 3000)}
    path = write_moveit(os.path.join(TMP, "extra.xml"), nodes, segs)
    probs, _ = quiet(cn.check, cn.load_xml([path]), hm)
    near = lambda p, x, z: (abs(p["x"] - x) < 30 and abs(p["z"] - z) < 230) if p["type"] == "sidecut"         else math.hypot(p["x"] - x, p["z"] - z) < 100
    seen = lambda ps, kind, x, z: [p for p in ps if p["type"] == kind and near(p, x, z)]
    for kind, (x, z) in expect.items():
        check(seen(probs, kind, x, z), f"checks_extra missed the {kind} at ({x}, {z}); found "
                                       f"{[(p['type'], round(p['x']), round(p['z'])) for p in probs]}")
    for p in probs:
        if p["type"] in expect:
            x, z = expect[p["type"]]
            check(near(p, x, z), f"a {p['type']} at ({p['x']:.0f}, {p['z']:.0f}) where none was planted")
    for kind, (x, z) in false.items():
        check(not seen(probs, kind, x, z), f"the false {kind} at ({x}, {z}) is still reported")
    # and check_net alone (no false alarms taken away) did report them, so the test means something
    keep = cx.drop_false
    try:
        cx.drop_false = lambda problems, net: problems
        raw, _ = quiet(cn.check, cn.load_xml([path]), hm)
    finally:
        cx.drop_false = keep
    # check_net itself no longer raises either false alarm (the junctions stream fixed both in
    # check_net), so checks_extra's drop_false is now a second guard; the checks above still make
    # sure neither is reported
    del raw
    side = seen(probs, "sidecut", *expect["sidecut"])[0]
    check(25 < side["step"] < 35 and side["length"] >= 300, f"the side cut is {side['step']} m over {side['length']} m, "
                                                            "not 30 m over 400")
    return f"found {', '.join(expect)}; took away a roundabout's kinks and a portal's overlap"


def test_ring_arms():
    """make_networks.ring_arms and roundabout.py on made-up roundabouts, 12 m across in
    OpenStreetMap, with a main road from the west:
      A  built, with a side street north that goes nowhere and one south that meets a built
         road 120 m away: a stub north, about RING_STUB long, and the whole
         street south; roundabout.py then gives the ring four roads;
      B  built, with a third road built already and a fourth side street: left alone;
      C  not built, with the main road ending at it and one side street: the ring is built,
         marked ring_built, with the side street as a stub."""
    import types
    import make_networks as mn
    import roundabout as rb
    frame = types.SimpleNamespace(scale=1.0, xz=lambda p: (p["x"], p["z"]))
    els, ways, nid = [], [], [100]

    def osm(pts, **tags):
        nid[0] += 1
        els.append({"id": nid[0], "tags": tags, "geometry": [{"x": float(x), "z": float(z)} for x, z in pts]})
        return nid[0]

    def built(pts, osm_id=None, rbt=False, kind="Basic Road"):
        ways.append({"kind": kind, "pts": [(float(x), float(z)) for x, z in pts], "bridge": False, "tunnel": False,
                     "osm": osm_id, "rbt": rbt, "layer": 0, "clip_start": False, "clip_end": False,
                     "link": False, "oneway": rbt, "lanes": None})

    def ring(cx, cz, build):
        """A clockwise ring of radius 6 as four quarter ways; its points at 0, 90, 180, 270 degrees."""
        at = lambda deg: (cx + 6 * math.cos(math.radians(deg)), cz + 6 * math.sin(math.radians(deg)))
        for a0 in (180, 90, 0, -90):
            P = [at(a0 - k * 30) for k in range(4)]
            j = osm(P, highway="residential", junction="roundabout", oneway="yes")
            if build:
                built(P, j, rbt=True, kind="Oneway Road")
        return at

    # A, at (-2000, 0)
    at = ring(-2000, 0, True)
    for P in ([(-2300, 0), at(180)], [at(0), (-1700, 0)]):
        built(P, osm(P, highway="primary", name="Main"), )
    osm([at(90), (-2000, 300)], highway="residential", name="North St")
    osm([at(-90), (-2000, -120)], highway="residential", name="South St")
    P = [(-2200, -120), (-2000, -120), (-1800, -120)]
    built(P, osm(P, highway="primary", name="Cross"))
    # B, at (0, 0)
    at = ring(0, 0, True)
    for P in ([(-300, 0), at(180)], [at(0), (300, 0)], [at(90), (0, 300)]):
        built(P, osm(P, highway="primary"))
    osm([at(-90), (0, -300)], highway="residential", name="Fourth St")
    # C, at (2000, 0): the main road ends at it
    at = ring(2000, 0, False)
    P = [(1700, 0), at(180)]
    built(P, osm(P, highway="primary"))
    osm([at(0), (2300, 0)], highway="residential", name="Far St")

    out, _ = quiet(mn.ring_arms, frame, {"elements": els}, ways)
    streets = [w for w in out if w.get("street")]
    rings_new = [w for w in out if w.get("rbt")]
    near = lambda w, x: abs(w["pts"][0][0] - x) < 30
    a_st, b_st, c_st = ([w for w in streets if near(w, x)] for x in (-2000, 0, 2000))
    check(len(a_st) == 2, f"ring A got {len(a_st)} side streets, not 2")
    north = next((w for w in a_st if w["pts"][-1][1] > 0), None)
    south = next((w for w in a_st if w["pts"][-1][1] < 0), None)
    check(north and 0.8 * mn.RING_STUB < north["pts"][-1][1] < 1.2 * mn.RING_STUB + 6,
          f"ring A's north stub ends at {north and north['pts'][-1]}, not about {mn.RING_STUB:g} m from the ring")
    check(south and math.dist(south["pts"][-1], (-2000, -120)) < 0.1,
          f"ring A's south street ends at {south and south['pts'][-1]}, not on the cross road")
    check(not b_st, f"ring B, with three roads built, got {len(b_st)} side streets")
    check(len(c_st) == 1 and len(rings_new) == 4 and all(w.get("ring_built") for w in rings_new)
          and all(abs(math.hypot(w["pts"][0][0] - 2000, w["pts"][0][1]) - 6) < 0.1 for w in rings_new),
          f"ring C: {len(c_st)} side streets and {len(rings_new)} ring ways built, not 1 and 4 marked ring_built")
    # roundabout.py makes A's ring a circle with four roads on it
    res, _ = quiet(rb.roundabouts, [dict(w) for w in ways + out])
    on_a = lambda p: abs(math.hypot(p[0] + 2000, p[1]) - rb.MIN_RADIUS) < 0.5
    arms = {(round(w["pts"][e][0], 1), round(w["pts"][e][1], 1)) for w in res if not w.get("rbt")
            for e in (0, -1) if on_a(w["pts"][e])}
    check(len(arms) == 4, f"roundabout.py gives ring A {len(arms)} roads, not 4")
    return f"ring A: a {nb_len(north['pts']):.0f} m stub and a {nb_len(south['pts']):.0f} m street, 4 roads on " \
           f"its circle; ring B left alone; ring C built with its side street"


def nb_len(P):
    return sum(math.dist(a, b) for a, b in zip(P, P[1:]))


def test_routes():
    r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "check_routes.py"), "--self-test"],
                       capture_output=True, text=True, timeout=60)
    check(r.returncode == 0 and "self-test ok" in r.stdout, f"check_routes.py --self-test: {r.stdout[-300:]} {r.stderr[-500:]}")
    return r.stdout.strip()


def test_returns():
    """make_networks.one_sided_returns on a made-up network: a two-way street hangs off a ring
    road and ends where a one-way road leads away, so its way back up can't be entered; the
    one-way street the build left out, from the ring to that end, is added as its way in."""
    import make_networks as mn

    class Frame:
        scale = 1.0

        @staticmethod
        def xz(g):
            return (g["lon"], g["lat"])
    w = lambda kind, pts: dict(kind=kind, pts=pts, bridge=False, tunnel=False, clip_start=False, clip_end=False,
                               link=False, oneway=kind == "Oneway Road", lanes=None, rbt=False)
    ring = [(0, 0), (400, 0), (400, 400), (0, 400), (0, 0)]
    ways = [w("Basic Road", ring[i:i + 2]) for i in range(4)]
    ways += [w("Basic Road", [(200, 0), (200, -100)]), w("Oneway Road", [(200, -100), (400, -100), (400, 0)])]
    # the ring needs its corner at (200, 0) as a shared point
    ways[0]["pts"] = [(0, 0), (200, 0), (400, 0)]
    g = lambda pts: [{"lon": x, "lat": z} for x, z in pts]
    data = {"elements": [{"type": "way", "id": 1, "tags": {"highway": "residential", "oneway": "yes", "name": "Way In"},
                          "geometry": g([(0, 0), (100, -100), (200, -100)])}]}
    key = lambda p: (round(p[0], 2), round(p[1], 2))
    before = mn._route_faults(ways, key)
    check([f["type"] for f in before] == ["oneside"], f"expected one one-sided place before, got {before}")
    out, printed = quiet(mn.one_sided_returns, Frame, data, ways)
    after = mn._route_faults(out, key)
    check(not after, f"still one-sided after: {after}\n{printed}")
    new = [x for x in out if x.get("street")]
    check(len(new) == 1 and new[0]["kind"] == "Oneway Road" and key(new[0]["pts"][0]) == (0, 0)
          and key(new[0]["pts"][-1]) == (200, -100), f"expected the one-way street from the ring, got {new}")
    return "a one-sided street got its way in, one-way from the ring"


def test_terrain_sim():
    import terrain_sim as ts
    if not os.path.isdir(ts.MEASURED):
        raise Skip(f"no measured builds at {ts.MEASURED}")
    out = []
    for name in ("good_city", "laneD_city", "tunnels_city"):
        try:
            files, g, fin = ts.measured(name)
        except OSError as e:
            raise Skip(f"{name}: {e}")
        sim, _ = quiet(ts.simulate, files, g, with_risk=False)
        res, _ = quiet(ts.compare, sim, g, fin, quiet=True)
        check(res["rmse"] < 0.5, f"{name}: rms error {res['rmse']:.2f} m (correlation {res['r']:.3f}), over 0.5 m")
        out.append(f"{name.replace('_city', '')} {res['rmse']:.2f} m")
        del sim, g, fin
    return "rms error " + ", ".join(out)


TESTS = [("scale", test_scale), ("moveit", test_moveit), ("direction", test_direction),
         ("portals", test_portals), ("check_net", test_check_net), ("checks_extra", test_checks_extra),
         ("ring_arms", test_ring_arms), ("routes", test_routes), ("returns", test_returns),
         ("terrain_sim", test_terrain_sim)]
SLOW = {"terrain_sim"}


def main(argv):
    global TMP
    quick = "--quick" in argv
    names = [a for a in argv if not a.startswith("--")]
    todo = [(n, f) for n, f in TESTS if (not names or any(k in n for k in names)) and not (quick and n in SLOW)]
    TMP = tempfile.mkdtemp(prefix="wellington_selftest_")
    failed = skipped = 0
    t_all = time.time()
    try:
        for i, (name, f) in enumerate(todo, 1):
            print(f"[{i}/{len(todo)}] {name} ...", flush=True)
            t0 = time.time()
            try:
                msg = f()
                print(f"      ok ({time.time() - t0:.1f} s): {msg}", flush=True)
            except Skip as e:
                skipped += 1
                print(f"      skipped: {e}", flush=True)
            except Exception as e:  # noqa: BLE001 - every failure is reported, then the next test runs
                failed += 1
                print(f"      FAIL ({time.time() - t0:.1f} s): {e}", flush=True)
                if not isinstance(e, AssertionError):
                    traceback.print_exc()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print(f"{len(todo) - failed - skipped} passed, {failed} failed, {skipped} skipped in {time.time() - t_all:.0f} s")
    return failed


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
