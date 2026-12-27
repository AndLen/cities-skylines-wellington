"""Make trees for one of the maps in scripts/maps.py (the true-scale map unless told otherwise) from
OpenStreetMap land cover, as batches for the mod's plant command.

The land cover polygons are drawn onto a 4 m grid in game coordinates, then trees are scattered
over each kind of cover: a jittered grid in bush, plantation, scrub and heath, and clumps in
parks, cemeteries, golf courses and grassland. Mapped tree rows are planted where they are.
Mapped single trees (natural=tree nodes) are read but not planted: they were mostly street trees,
and the park clumps already cover the parks. Nothing goes in the sea, in the river channel, round a tunnel portal, or within a band of each
road and railway piece in the Move It files (its own half width plus a margin, wider on steep
ground, where the game cuts and fills beside a road). The random seed is fixed, so a rerun gives the same trees.

Fertile land wins over trees: nothing is planted in a resource cell that make_paint.py paints
fertile (the same cells, from make_paint.resources), since a tree there gives the cell forest and
the game then refuses the fertility. Built-up land (residential, commercial, industrial and
retail land use, from the paint land cover make_paint.py keeps in cache/osm/paintcover.json, and
wherever buildings cover more than BUILT_SHARE of the land within BUILT_RADIUS real metres, from
the building outlines make_zoning.py keeps in cache/osm/buildings_*.json) gets no
sparse trees: grass and meadow clumps, mapped single trees and tree rows are left out there,
unless the spot is also in a park, cemetery, golf course, nature reserve, bush, plantation or
scrub. Dense cover and the park, cemetery and golf clumps are planted as before.

It reads the map's Move It files ("true scale/Wellington roads.xml" and "true scale/Wellington
railways.xml" for the true-scale map), so rebuild the network first. Half widths come from the prefab names (the table HALF_WIDTH, and the width in
the name for the UK motorway pack). Plant the trees AFTER the roads are built: the mod sets each
tree's height from the ground at the moment it is planted, and the game reshapes the ground
beside a road when the road is built.

The total is kept under --max (default 250,000; the game holds 262,144 trees, so about 12,000
are left for the player, who is not expected to plant many). Over that, the cover trees are thinned, most on the far hills and least
round the CBD. Send the batches with `python scripts/game.py plant` (all of cache/trees) and
remove them with `python scripts/game.py cleartrees all`.

Writes cache/trees/<type>_NNN.txt (each a "plant" command of at most 5000 lines, which
`python scripts/game.py plant` sends to the game) and "true scale/Wellington trees preview.png".
For another map the batches go in cache/trees/<map>/ with a map.json naming the map (game.py
plant reads it, and refuses to plant them on another map), and the preview beside that map's
files, as "1.5x/Wellington 1.5x trees preview.png".

On a scaled map (one real metre is `scale` game metres) what stands for the real world is
scaled: the land cover and mapped trees go through the map's frame, the river's bank clearance
is RIVER_CLEAR real metres, and the thinning centre and FALLOFF are a real place and distance.
What is about the game's own pieces and trees stays in game metres: the clearances beside a
road or rail piece and round a tunnel portal, the STEEP slope (the game's cut and fill on the
game's ground), and the tree, clump and tree-row spacings.

Usage:
  python -I scripts/make_trees.py
  python -I scripts/make_trees.py --prefabs cache/tree_prefabs.json --max 250000
  python -I scripts/make_trees.py --map 1.5x
  python -I scripts/make_trees.py --lat -41.29884 --lon 174.78185 --scale 1.5 --heightmap "1.5x/Wellington 1.5x with roads.png"
"""
import argparse, glob, json, math, os, re, sys, time
import xml.etree.ElementTree as ET
from collections import Counter
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as nd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_map as mm
import netbuild as nb

ROOT = nb.ROOT
GAME_HALF = nb.GAME_HALF
CELL = 4.0                         # land cover grid, game metres per cell
GRID = int(2 * GAME_HALF / CELL)   # 4320 cells a side
SEA_CUT = 40.5                     # no trees where the ground is lower than this (sea level is 40 m)
# Trees are kept this far beyond the edge of each piece (its half width comes from the prefab):
ROAD_MARGIN = 6.0                  # roads on the ground: the land the game flattens beside them, and a canopy
RAIL_MARGIN = 5.0                  # railways, which flatten a little less
ELEVATED_MARGIN = 2.0              # elevated and bridge pieces leave the ground alone
STEEP = 0.25                       # ground steeper than this (rise over run) has cuttings and banks...
STEEP_EXTRA = 8.0                  # ...so the clear band is this much wider there
PORTAL_CLEAR = 30.0                # radius of the disc kept clear round each tunnel portal
RIVER_CLEAR = 12.0                 # real metres beyond the river's water, for its banks
# Half widths for the pieces in the Move It files, as the running game reports them
HALF_WIDTH = {"Four Lane Highway": 13.0, "Highway": 11.0, "Asymmetric Highway": 10.4, "Two Lane Highway": 8.0,
              "HighwayRamp": 6.0, "Train Track": 5.0, "Basic Road": 8.0, "Oneway Road": 8.0, "Large Road": 16.0,
              "Small 4 Lane Road": 8.0, "Small 3 Lane 1 Way Road": 10.0, "Small 4 Lane 1 Way Road": 8.0,
              "Twoway Bus Only Expressway": 8.0}
BATCH = 5000                       # lines per plant file, counting the "plant" line
SEED = 20261205
CENTRE = (-3300.0, -2300.0)        # the CBD in the true-scale map's game metres; trees are kept most densely round it
FALLOFF = 5000.0                   # the real distance at which half the cover trees are kept, when the total is over the limit

# Tree prefabs for each kind of land cover. A name listed twice is picked twice as often. These
# come from the list the running game gave on 5 December 2026 (cache/tree_prefabs.json). Native
# bush is broadleaf evergreen, landuse=forest on Wellington's hills is mostly pine plantation, and
# parks and streets have a mix of exotic trees with the odd pohutukawa (Flame Tree) and palm.
PREFABS = {
    "bush":       ["Green Tree 01", "Green Tree 01", "Alder01", "Beech01low", "Beech01low",
                   "mp9-LiveOaknvl", "Yew 01", "Large Shrub"],
    "plantation": ["Corsican Pine 01", "Corsican Pine 01", "mp9-GenericPineTree", "mp9-GenericPineTree",
                   "Norway Spruce"],
    "reserve":    ["Green Tree 01", "Alder01", "Beech01low", "mp9-LiveOaknvl", "Yew 01", "Large Shrub",
                   "Bush01"],
    "scrub":      ["Bush01", "Bush02", "Large Shrub", "Large Shrub", "Beech01low"],
    "heath":      ["Bush01", "Bush02", "mp9-TallGrassClustervnl"],
    "cemetery":   ["Yew 01", "Yew 01", "mp9-GenericPineTree", "Silver Birch", "mp9-YoungLinden",
                   "Norway Spruce"],
    "golf":       ["Corsican Pine 01", "mp9-GenericPineTree", "Green Tree 01", "Silver Birch",
                   "mp9-HorseChestnutvnl"],
    "park":       ["mp9-HorseChestnutvnl", "mp9-YoungLinden", "Sugar Maple 01", "Silver Birch",
                   "Flower Tree 01", "Flower Tree 02", "Flower Tree 03", "Flower Tree 04", "Green Tree 01",
                   "Flame Tree", "Chinese Windmill Palm 01"],
    "grass":      ["mp9-HorseChestnutvnl", "mp9-YoungLinden", "Silver Birch", "Green Tree 01",
                   "Flame Tree", "Large Shrub"],
    "meadow":     ["Corsican Pine 01", "Corsican Pine 01", "Green Tree 01", "Large Shrub", "Bush01"],
    "tree":       ["mp9-HorseChestnutvnl", "mp9-YoungLinden", "Sugar Maple 01", "Silver Birch",
                   "Green Tree 01", "Flame Tree", "Flower Tree 01", "Chinese Windmill Palm 01"],
    "tree_row":   ["Corsican Pine 01", "mp9-YoungLinden", "Silver Birch", "mp9-GenericPineTree"],
}

# Land cover drawn onto the grid, lowest priority first; a later kind overwrites an earlier one
# where they overlap, so a wood inside a park stays wood.
KINDS = ["meadow", "grass", "park", "golf", "cemetery", "reserve", "heath", "scrub", "plantation", "bush"]
CODE = {k: i + 1 for i, k in enumerate(KINDS)}
# in built-up land use these kinds are left out, unless the land cover there is one of URBAN_KEEP
URBAN_SPARSE = ("grass", "meadow", "tree", "tree_row")
URBAN_KEEP = ("park", "cemetery", "golf", "reserve", "bush", "plantation", "scrub")
# Land also counts as built up where buildings cover more than BUILT_SHARE of the land within
# BUILT_RADIUS real metres, which catches the CBD, Te Aro, the waterfront and road corridors that
# OpenStreetMap leaves without a land use polygon. Checked on the true-scale map: the CBD, Te Aro,
# the waterfront and the inner and outer suburbs are 0.16 to 0.72; farmland, farm clusters and
# the middle of the Town Belt and other parks 0.00 to 0.06, and park edges next to houses up to 0.11.
BUILT_RADIUS = 100.0
BUILT_SHARE = 0.12

DENSE = {"bush": 11.0, "plantation": 10.0, "scrub": 16.0, "heath": 22.0, "reserve": 16.0}   # grid spacing, m
# clumps: (spacing of clump centres in m, chance a centre gets a clump, fewest and most trees, radius in m)
CLUMPS = {"park": (40.0, 0.6, 2, 7, 10.0), "cemetery": (35.0, 0.5, 1, 5, 8.0),
          "golf": (50.0, 0.55, 3, 10, 14.0), "grass": (80.0, 0.35, 1, 4, 8.0),
          "meadow": (110.0, 0.3, 1, 5, 10.0)}
ROW_STEP = 8.0                     # metres between trees along a mapped tree row

# dot colours in the preview picture
COLOUR = {"bush": (0, 120, 30), "plantation": (0, 70, 90), "reserve": (40, 160, 90),
          "scrub": (150, 150, 0), "heath": (190, 140, 60), "cemetery": (140, 60, 170),
          "golf": (90, 220, 40), "park": (60, 230, 60), "grass": (170, 240, 120),
          "meadow": (230, 220, 100), "tree": (255, 120, 0), "tree_row": (255, 40, 40)}

t0 = time.time()
def step(n, total, what):
    print(f"=== step {n}/{total}: {what} ({time.time()-t0:.0f}s) ===", flush=True)


def land_cover(bbox):
    q = ('[out:json][timeout:300];('
         'way["natural"~"^(wood|scrub|heath|tree_row)$"]({b});'
         'relation["natural"~"^(wood|scrub|heath)$"]({b});'
         'way["landuse"~"^(forest|grass|meadow|recreation_ground|cemetery)$"]({b});'
         'relation["landuse"~"^(forest|grass|meadow|recreation_ground|cemetery)$"]({b});'
         'way["leisure"~"^(park|nature_reserve|golf_course)$"]({b});'
         'relation["leisure"~"^(park|nature_reserve|golf_course)$"]({b});'
         'node["natural"="tree"]({b}););out geom;')
    return mm.overpass("landcover", q, bbox)["elements"]


def kind_of(tags):
    """The land cover kind an OpenStreetMap element stands for, or None."""
    nat, use, lei = tags.get("natural"), tags.get("landuse"), tags.get("leisure")
    leaf = tags.get("leaf_type", "")
    if nat == "wood" or use == "forest":
        # natural=wood is usually native bush and landuse=forest usually pine, unless the leaf type says otherwise
        if leaf == "needleleaved": return "plantation"
        if leaf == "broadleaved": return "bush"
        return "bush" if nat == "wood" else "plantation"
    if nat == "scrub": return "scrub"
    if nat == "heath": return "heath"
    if lei == "nature_reserve": return "reserve"
    if use == "cemetery": return "cemetery"
    if lei == "golf_course": return "golf"
    if lei == "park" or use == "recreation_ground": return "park"
    if use == "grass": return "grass"
    if use == "meadow": return "meadow"
    return None


def join_rings(parts):
    """Join way geometries (lists of (lat, lon)) end to end into rings. Shared nodes have exactly
    the same coordinates, so ends match exactly. A ring that will not close is closed straight across."""
    todo = [list(p) for p in parts if len(p) >= 2]
    rings, unclosed = [], 0
    while todo:
        cur = todo.pop()
        joined = True
        while cur[0] != cur[-1] and joined:
            joined = False
            for i, s in enumerate(todo):
                if s[0] == cur[-1]: cur = cur + s[1:]
                elif s[-1] == cur[-1]: cur = cur + s[::-1][1:]
                elif s[-1] == cur[0]: cur = s + cur[1:]
                elif s[0] == cur[0]: cur = s[::-1] + cur[1:]
                else: continue
                todo.pop(i); joined = True
                break
        unclosed += cur[0] != cur[-1]
        if len(cur) >= 3:
            rings.append(cur)
    return rings, unclosed


def to_px(frame, ring):
    """(lat, lon) points to land cover grid (column, row) as floats."""
    pts = [frame.xz({"lat": a, "lon": o}) for a, o in ring]
    return [((x + GAME_HALF) / CELL, (GAME_HALF - z) / CELL) for x, z in pts]


def rasterise(frame, elements):
    """Draw the land cover polygons onto the grid. Returns the grid of kind codes, the mapped single
    trees and the tree rows (both as game x, z), and counts of what was read."""
    grid = np.zeros((GRID, GRID), np.uint8)
    polys = {k: [] for k in KINDS}
    singles, rows, unclosed = [], [], 0
    for e in elements:
        tags = e.get("tags", {})
        if e["type"] == "node":
            if tags.get("natural") == "tree":
                singles.append(frame.xz(e))
            continue
        if e["type"] == "way" and tags.get("natural") == "tree_row":
            rows.append([frame.xz(p) for p in e.get("geometry", [])])
            continue
        kind = kind_of(tags)
        if kind is None:
            continue
        if e["type"] == "way":
            g = [(p["lat"], p["lon"]) for p in e.get("geometry", [])]
            if len(g) >= 4 and g[0] == g[-1]:
                polys[kind].append(([g], []))
        elif e["type"] == "relation":
            outer = [[(p["lat"], p["lon"]) for p in m["geometry"]] for m in e.get("members", [])
                     if m.get("type") == "way" and m.get("geometry") and m.get("role", "outer") in ("outer", "")]
            inner = [[(p["lat"], p["lon"]) for p in m["geometry"]] for m in e.get("members", [])
                     if m.get("type") == "way" and m.get("geometry") and m.get("role") == "inner"]
            o, u1 = join_rings(outer)
            i, u2 = join_rings(inner)
            unclosed += u1 + u2
            if o:
                polys[kind].append((o, i))
    for kind in KINDS:
        for outer, inner in polys[kind]:
            o = [to_px(frame, r) for r in outer]
            allp = np.array([p for r in o for p in r])
            c0, r0 = np.floor(allp.min(0)).astype(int)
            c1, r1 = np.ceil(allp.max(0)).astype(int) + 1
            c0, r0, c1, r1 = max(c0, 0), max(r0, 0), min(c1, GRID), min(r1, GRID)
            if c0 >= c1 or r0 >= r1:
                continue
            img = Image.new("L", (c1 - c0, r1 - r0), 0)
            d = ImageDraw.Draw(img)
            for r in o:
                d.polygon([(x - c0, y - r0) for x, y in r], fill=1)
            for r in inner:
                d.polygon([(x - c0, y - r0) for x, y in to_px(frame, r)], fill=0)
            m = np.asarray(img, bool)
            grid[r0:r1, c0:c1][m] = CODE[kind]
    counts = {k: len(v) for k, v in polys.items()}
    return grid, singles, rows, counts, unclosed


def half_width(prefab):
    """Half the width in metres of a road or rail piece, by its prefab name. The table is the
    halfWidth the running game reports for the pieces in the Move It files (shots/dump.json), and
    the Slope, Elevated, Bridge and Tunnel versions use their ground piece's width (the game
    reports narrower decks for some, but the land beside them is what matters here). The UK
    motorway pack names its pieces by their full width ("UKR-MW 4L2W-24 L_Data" is 24 m), so
    those are read from the name."""
    m = re.search(r"UKR-MW[^-]*-(\d+)", prefab)
    if m:
        return int(m.group(1)) / 2.0
    base = prefab.replace("HighwayRampElevated", "HighwayRamp")
    base = re.sub(r" (Elevated|Bridge|Slope|Tunnel)$", "", base).strip()
    return HALF_WIDTH.get(base, 8.0)


def river_mask(frame):
    """A grid mask of the Hutt River's channel: the river-area polygon from OpenStreetMap, widened
    by RIVER_CLEAR real metres for the banks, which the heightmap cuts wider than the water."""
    try:
        import river
        m, x0, z0, res = river.area_mask(frame, CELL, (-GAME_HALF, -GAME_HALF, GAME_HALF, GAME_HALF))
    except Exception as e:
        print(f"  could not read the river area ({e}), so the river channel is not kept clear")
        return np.zeros((GRID, GRID), bool)
    m = np.flipud(m)        # river.py puts row 0 at the south edge; this grid has it at the north
    full = np.zeros((GRID, GRID), bool)
    h, w = m.shape
    full[:min(h, GRID), :min(w, GRID)] = m[:GRID, :GRID]
    return nd.binary_dilation(full, iterations=int(round(RIVER_CLEAR * frame.scale / CELL)))


def clear_bands(frame, files):
    """A grid mask of the cells kept free of trees, from the map's Move It files (files: its roads
    and railways XML) and the river:
      - each road or rail piece's own half width plus a margin. On the ground that margin covers
        the land the game flattens beside a road, and it is wider where the hillside is steep,
        since a cutting or bank there reaches further. Elevated and bridge pieces get less, as
        they leave the ground alone.
      - a disc at each tunnel portal, where the hillside is cut back for the mouth.
      - the river channel.
    Tunnels themselves are left out, so trees can grow over them."""
    # steep ground on this grid, from the heightmap
    gy, gx = np.gradient(frame.g.astype(float), frame.cell)
    steep_small = np.hypot(gx, gy) > STEEP
    n = steep_small.shape[0]
    idx = np.minimum(((np.arange(GRID) + 0.5) * n / GRID).astype(int), n - 1)
    steep = steep_small[np.ix_(idx, idx)]

    flat_mask, wide_mask, portal = (Image.new("L", (GRID, GRID), 0) for _ in range(3))
    fd, wd, pd = ImageDraw.Draw(flat_mask), ImageDraw.Draw(wide_mask), ImageDraw.Draw(portal)
    xsi = "{http://www.w3.org/2001/XMLSchema-instance}type"
    vec = lambda e: np.array([float(e.find("x").text), float(e.find("z").text)])
    t = np.linspace(0, 1, 9)[:, None]
    px = lambda x, z: ((x + GAME_HALF) / CELL, (GAME_HALF - z) / CELL)

    def draw(d, curve, r):
        width = int(round(2 * r / CELL)) + 1
        d.line([px(x, z) for x, z in curve], fill=1, width=width)
        for x, z in (curve[0], curve[-1]):    # round the joins so bends have no notches
            cx, cz = px(x, z)
            d.ellipse([cx - width / 2, cz - width / 2, cx + width / 2, cz + width / 2], fill=1)

    for path, margin in zip(files, (ROAD_MARGIN, RAIL_MARGIN)):
        name = os.path.basename(path)
        if not os.path.exists(path):
            print(f"  {name} is missing, so its lines are not kept clear")
            continue
        count, widths, surface = 0, Counter(), set()
        segs = [s for s in ET.parse(path).getroot().findall("state") if s.get(xsi) == "SegmentState"]
        for s in segs:       # the nodes a surface piece reaches, to find the tunnel mouths
            if "Tunnel" not in s.find("prefabName").text:
                surface.update((s.find("startNodeId").text, s.find("endNodeId").text))
        for s in segs:
            prefab = s.find("prefabName").text or ""
            A, B, P = vec(s.find("startPosition")), vec(s.find("endPosition")), vec(s.find("position"))
            if "Tunnel" in prefab:
                for k, pt in (("startNodeId", A), ("endNodeId", B)):
                    if s.find(k).text in surface:
                        cx, cz = px(*pt)
                        r = PORTAL_CLEAR / CELL
                        pd.ellipse([cx - r, cz - r, cx + r, cz + r], fill=1)
                continue
            hw = half_width(prefab)
            raised = "Elevated" in prefab or "Bridge" in prefab
            r = hw + (ELEVATED_MARGIN if raised else margin)
            curve = (1 - t) ** 2 * A + 2 * (1 - t) * t * P + t ** 2 * B   # position is the curve's control point
            draw(fd, curve, r)
            if not raised:
                draw(wd, curve, r + STEEP_EXTRA)
            widths[hw] += 1
            count += 1
        print(f"  {name}: {count} segments kept clear, margin {margin:g} m; half widths " +
              ", ".join(f"{w:g} m x{c}" for w, c in sorted(widths.items())))
    close = lambda im: nd.binary_closing(np.asarray(im, bool), np.ones((3, 3), bool))   # Pillow leaves pinholes
    flat, wide, portals = close(flat_mask), close(wide_mask), close(portal)
    river = river_mask(frame)
    roads = flat | (wide & steep)
    sq = CELL * CELL / 1e6
    print(f"  steep ground (over {STEEP:.0%}) widens the band by {STEEP_EXTRA:g} m; tunnel portals are cleared "
          f"{PORTAL_CLEAR:g} m round; the river {RIVER_CLEAR * frame.scale:g} m beyond its water")
    mask = roads | portals | river
    print(f"  {mask.sum() * sq:.2f} sq km kept clear (roads and rail {roads.sum() * sq:.2f}, "
          f"portals {portals.sum() * sq:.3f}, river {river.sum() * sq:.2f})")
    return mask


def building_density(frame):
    """The share of the land covered by buildings within BUILT_RADIUS real metres, on the 1080 x
    1080 grid of 16 m blocks (row 0 north), from the building outlines make_zoning.py keeps in
    cache/osm/buildings_<row>_<col>.json (read as they are, nothing is fetched). Also returns the
    share of the map those tiles cover."""
    import make_paint as mp
    seen, els, boxes = set(), [], []
    for path in sorted(glob.glob(os.path.join(ROOT, "cache", "osm", "buildings_*_*.json"))):
        if path.endswith("_bbox.json"):
            continue
        boxes.append(json.load(open(path[:-5] + "_bbox.json", encoding="utf-8")))
        for e in json.load(open(path, encoding="utf-8"))["elements"]:
            if "building" in e.get("tags", {}) and (e["type"], e["id"]) not in seen:
                seen.add((e["type"], e["id"]))
                els.append(e)
    polys = mp.polygons(els, lambda tags: "building")[0].get("building", [])
    cover = mp.draw(frame, polys)                                   # 4 m grid
    n = GRID // 4
    cover16 = cover.reshape(n, 4, n, 4).mean(axis=(1, 3))
    # land and the tiles' reach on the 16 m blocks
    xs = -GAME_HALF + (np.arange(n) + 0.5) * 16.0
    zs = GAME_HALF - (np.arange(n) + 0.5) * 16.0
    X, Z = np.meshgrid(xs, zs)
    land = (frame.ground(X.ravel(), Z.ravel()) >= SEA_CUT).reshape(n, n).astype(float)
    la = frame.lat + Z / (nb.M_PER_DEG * frame.scale)
    lo = frame.lon + X / (nb.M_PER_DEG * frame.k * frame.scale)
    known = np.zeros((n, n), bool)
    for s_, w, n_, e in boxes:
        known |= (la >= s_) & (la <= n_) & (lo >= w) & (lo <= e)
    r = BUILT_RADIUS * frame.scale / 16.0
    k = int(np.ceil(r))
    y, x = np.ogrid[-k:k + 1, -k:k + 1]
    disc = (x * x + y * y <= r * r).astype(float)
    built = nd.convolve(cover16 * land, disc, mode="constant")
    area = nd.convolve(land, disc, mode="constant")
    share = np.where(area > 0.25 * disc.sum(), built / np.maximum(area, 1e-9), 0.0)
    return share, known.mean(), len(els)


def built_by_buildings(frame):
    """A 4 m grid mask of the land built up by building density (over BUILT_SHARE within BUILT_RADIUS)."""
    share, known, count = building_density(frame)
    dense = share > BUILT_SHARE
    print(f"  {count} building outlines; buildings cover over {BUILT_SHARE:.0%} of the land within "
          f"{BUILT_RADIUS:g} m (real) on {dense.sum() * 256 / 1e6:.2f} sq km" +
          ("" if known > 0.999 else f"; the cached tiles reach {known:.1%} of the map, the rest counts as no buildings"))
    return np.repeat(np.repeat(dense, 4, 0), 4, 1)


def cells(x, z):
    c = np.clip(((x + GAME_HALF) / CELL).astype(int), 0, GRID - 1)
    r = np.clip(((GAME_HALF - z) / CELL).astype(int), 0, GRID - 1)
    return r, c


def scatter(grid, mult, rng):
    """Positions and kinds of the trees on the land cover. The grid spacing in bush, plantation,
    scrub, heath and reserves is multiplied by mult; clumps keep their spacing, since they are few
    and would leave the parks bare if thinned too."""
    out = []
    for kind, s in DENSE.items():
        s *= mult
        g = np.arange(-GAME_HALF + s / 2, GAME_HALF, s)
        X, Z = np.meshgrid(g, g)
        X = X.ravel() + rng.uniform(-0.35, 0.35, X.size) * s
        Z = Z.ravel() + rng.uniform(-0.35, 0.35, Z.size) * s
        keep = grid[cells(X, Z)] == CODE[kind]
        out.append((X[keep], Z[keep], np.full(keep.sum(), kind, object), None))
    for kind, (s, p, lo, hi, rad) in CLUMPS.items():
        g = np.arange(-GAME_HALF + s / 2, GAME_HALF, s)
        X, Z = np.meshgrid(g, g)
        X = X.ravel() + rng.uniform(-0.4, 0.4, X.size) * s
        Z = Z.ravel() + rng.uniform(-0.4, 0.4, Z.size) * s
        sel = (grid[cells(X, Z)] == CODE[kind]) & (rng.random(X.size) < p)
        cx, cz = X[sel], Z[sel]
        k = rng.integers(lo, hi + 1, cx.size)
        owner = np.repeat(np.arange(cx.size), k)
        tx = np.repeat(cx, k) + rng.normal(0, rad / 2, owner.size)
        tz = np.repeat(cz, k) + rng.normal(0, rad / 2, owner.size)
        keep = grid[cells(tx, tz)] == CODE[kind]
        out.append((tx[keep], tz[keep], np.full(keep.sum(), kind, object), owner[keep]))
    return out


def load_prefabs(path):
    """The prefab table, trimmed to the names the game has when a list of them is given."""
    table = {k: list(v) for k, v in PREFABS.items()}
    if not path:
        print("  no list of the game's trees given, so the names in the table are used unchecked")
        return table
    have = json.load(open(path, encoding="utf-8"))
    have_set = set(have)
    print(f"  {len(have)} tree names from {os.path.relpath(path, ROOT)}")
    for k, names in table.items():
        missing = sorted(set(n for n in names if n not in have_set))
        if missing:
            print(f"  warning: {k}: the game has no {', '.join(missing)}; dropped")
        table[k] = [n for n in names if n in have_set]
        if not table[k]:
            print(f"  warning: {k} has no names left, so it uses any tree in the list")
            table[k] = list(have)
    return table


def add_map_arguments(ap):
    """--map, or the old --lat, --lon, --scale and --heightmap, for resolve_map."""
    import maps
    ap.add_argument("--map", choices=maps.NAMES, default=None,
                    help=f"which map ({', '.join(maps.NAMES)}); default the one --lat, --lon and --scale "
                         "give, or the true-scale map")
    ap.add_argument("--heightmap", default=None, help="default the map's heightmap with roads")
    ap.add_argument("--lat", type=float, default=None)
    ap.add_argument("--lon", type=float, default=None)
    ap.add_argument("--scale", type=float, default=None)


def resolve_map(a, script):
    """The map (maps.Map) that a's --map or --lat, --lon and --scale name, with a.lat, a.lon, a.scale
    and a.heightmap filled in from it. Stops on a frame that is no map in scripts/maps.py (the
    script reads that map's network and writes beside its files) or a heightmap of another map."""
    import maps
    if a.map:
        m = maps.get(a.map)
        for k in ("lat", "lon", "scale"):
            v = getattr(a, k)
            if v is not None and abs(v - getattr(m, k)) > 1e-6:
                raise SystemExit(f"{script}: --{k} {v:g} does not match the {m.name} map's {getattr(m, k):g}")
    else:
        t = maps.get(maps.TRUE)
        lat, lon, scale = (t.lat if a.lat is None else a.lat, t.lon if a.lon is None else a.lon,
                           t.scale if a.scale is None else a.scale)
        m = maps.for_frame(lat, lon, scale)
        if m is None:
            raise SystemExit(f"{script}: no map in scripts/maps.py has --lat {lat:g} --lon {lon:g} --scale {scale:g}; "
                             f"the maps are {', '.join(maps.NAMES)}")
    a.lat, a.lon, a.scale = m.lat, m.lon, m.scale
    if a.heightmap is None:
        a.heightmap = m.rel + " with roads.png"
    else:
        h = maps.for_path(a.heightmap if os.path.isabs(a.heightmap) else os.path.join(ROOT, a.heightmap), default=None)
        if h is not None and h.name != m.name:
            raise SystemExit(f"{script}: the heightmap {a.heightmap} belongs to the {h.name} map, not {m.name}")
    return m


def out_folder(kind, m):
    """cache/<kind> for the true-scale map, cache/<kind>/<map> for the others (relative)."""
    return os.path.join("cache", kind) if m.is_true_scale else os.path.join("cache", kind, m.name)


def mark_map(out_dir, m):
    """A map.json beside another map's batches, so game.py sends them only to that map. The
    true-scale folder has none: game.py takes a folder without one as the true-scale map's."""
    if not m.is_true_scale:
        with open(os.path.join(out_dir, "map.json"), "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"map": m.name}, fh)
            fh.write("\n")


def main():
    ap = argparse.ArgumentParser()
    add_map_arguments(ap)
    default_list = os.path.join(ROOT, "cache", "tree_prefabs.json")
    ap.add_argument("--prefabs", default=default_list if os.path.exists(default_list) else None,
                    help="JSON list of the tree names the game has (default cache/tree_prefabs.json if it exists)")
    ap.add_argument("--max", type=int, default=250000, help="most trees to make (the game holds 262,144)")
    ap.add_argument("--seed", type=int, default=SEED)
    a = ap.parse_args()
    # the clear bands come from this map's Move It files, and its batches go in its own folder
    m = resolve_map(a, "make_trees.py")
    print(f"the {m.name} map: --lat {a.lat:g} --lon {a.lon:g} --scale {a.scale:g}, {a.heightmap}")

    step(1, 5, "read OpenStreetMap land cover")
    table = load_prefabs(a.prefabs)
    frame = nb.Frame(a.heightmap, a.lat, a.lon, a.scale)
    elements = land_cover(mm.frame(a.lat, a.lon, a.scale))
    print(f"  {len(elements)} elements")

    step(2, 5, "draw land cover onto a 4 m grid")
    grid, singles, rows, counts, unclosed = rasterise(frame, elements)
    for k in KINDS:
        area = (grid == CODE[k]).sum() * CELL * CELL / 1e6
        print(f"  {k:11s} {counts[k]:5d} polygons, {area:6.2f} sq km on the map")
    print(f"  {len(singles)} single trees and {len(rows)} tree rows mapped")
    if unclosed:
        print(f"  {unclosed} relation rings did not close and were closed straight across")

    step(3, 5, "find the sea, the river, the clear bands along roads and railways, fertile and built-up land")
    clear = clear_bands(frame, m.files)
    import make_paint as mp
    fertile, built = mp.fertile_and_built(frame, mm.frame(a.lat, a.lon, a.scale))
    keep_urban = np.isin(grid, [CODE[k] for k in URBAN_KEEP])
    print(f"  {(fertile > 0).sum()} fertile resource cells ({(fertile > 0).sum() * mp.RES_CELL ** 2 / 1e6:.2f} sq km) "
          f"and {built.sum() * CELL * CELL / 1e6:.2f} sq km of built-up land use")
    built |= built_by_buildings(frame)
    print(f"  built up by land use or buildings: {built.sum() * CELL * CELL / 1e6:.2f} sq km "
          f"({(built & ~keep_urban).sum() * CELL * CELL / 1e6:.2f} outside parks and bush)")
    lost_fertile, lost_urban = Counter(), Counter()

    def usable(x, z, kd):
        """Which of the trees at x, z (all of the kind kd[0]) may be planted."""
        inside = (np.abs(x) < GAME_HALF - 2) & (np.abs(z) < GAME_HALF - 2)
        ok = inside & ~clear[cells(x, z)]
        ok[ok] &= frame.ground(x[ok], z[ok]) >= SEA_CUT
        if x.size == 0:
            return ok
        kind = kd[0]
        fert = ok & (fertile[mp.res_cells(x, z)] > 0)
        lost_fertile[kind] += int(fert.sum())
        ok &= ~fert
        if kind in URBAN_SPARSE:
            rc = cells(x, z)
            urban = ok & built[rc] & ~keep_urban[rc]
            lost_urban[kind] += int(urban.sum())
            ok &= ~urban
        return ok

    step(4, 5, "scatter trees")
    # mapped tree rows are kept as they are; mapped single trees are not planted (see the docstring)
    fixed = []
    print(f"  {len(singles)} mapped single trees left out")
    rx, rz = [], []
    for r in rows:
        pts = np.array(r)
        if len(pts) < 2: continue
        s = nb.polyline_len(pts)
        ss = np.arange(0, s[-1] + 0.01, ROW_STEP)
        rx.append(np.interp(ss, s, pts[:, 0])); rz.append(np.interp(ss, s, pts[:, 1]))
    if rx:
        rx, rz = np.concatenate(rx), np.concatenate(rz)
        fixed.append((rx, rz, np.full(rx.size, "tree_row", object), None))
    n_mapped = sum(x.size for x, *_ in fixed)
    fixed = [(x[k], z[k], kd[k], None) for x, z, kd, _ in fixed for k in [usable(x, z, kd)]]
    n_fixed = sum(x.size for x, *_ in fixed)

    # cover trees: the grid at full density, then thinned to fit under --max. The thinning keeps
    # the trees near the city and thins the far hills: a tree is kept with a chance that falls
    # with its distance from the CBD, scaled so the total just fits. Clumps and mapped trees stay.
    rng = np.random.default_rng(a.seed)
    parts = [(x[k], z[k], kd[k], None if o is None else o[k])
             for x, z, kd, o in scatter(grid, 1.0, rng) for k in [usable(x, z, kd)]]
    print("  left out on fertile cells (cover trees counted at full density, before thinning): " +
          (", ".join(f"{k} {n}" for k, n in lost_fertile.most_common() if n) or "none"))
    print("  left out in built-up land use: " +
          (", ".join(f"{k} {n}" for k, n in lost_urban.most_common() if n) or "none") +
          f"; mapped trees and rows: {lost_urban['tree'] + lost_urban['tree_row']} of {n_mapped}")
    n_clump = sum(x.size for x, z, kd, o in parts if o is not None)
    n_dense = sum(x.size for x, z, kd, o in parts if o is None)
    room = a.max - n_fixed - n_clump
    print(f"  {n_dense} cover trees at full density, room for {room}")
    if room <= 0:
        sys.exit("the clumps and mapped trees alone are over --max")
    if n_dense > room:
        cx, cz = (float(v) for v in frame.from_true(*CENTRE))   # the CBD on this map
        fall = FALLOFF * frame.scale                             # a real distance, in this map's metres
        w = [1.0 / (1.0 + (np.hypot(x - cx, z - cz) / fall) ** 2) if o is None else None
             for x, z, kd, o in parts]
        u = [rng.random(x.size) for x, z, kd, o in parts]
        kept = lambda sc: sum(int((ui < np.minimum(1.0, sc * wi)).sum()) for ui, wi in zip(u, w) if wi is not None)
        lo, hi = 0.0, 1.0
        while kept(hi) < room:
            hi *= 2
        for _ in range(40):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if kept(mid) <= room else (lo, mid)
        parts = [(x, z, kd, o) if o is not None else (x[ui < np.minimum(1.0, lo * wi)], z[ui < np.minimum(1.0, lo * wi)],
                                                      kd[ui < np.minimum(1.0, lo * wi)], None)
                 for (x, z, kd, o), wi, ui in zip(parts, w, u)]
        print("  share of cover trees kept at 0, 3, 6 and 10 km (real) from the CBD: " +
              ", ".join(f"{min(1.0, lo / (1 + (d / FALLOFF) ** 2)):.0%}" for d in (0, 3000, 6000, 10000)))

    # prefab for each tree; a clump mostly shares one species
    rng = np.random.default_rng(a.seed + 1)
    X, Z, K, P = [], [], [], []
    for x, z, kd, owner in parts + fixed:
        if x.size == 0: continue
        names = table[kd[0]]
        pick = rng.integers(0, len(names), x.size)
        if owner is not None:
            clump = rng.integers(0, len(names), owner.max() + 1)
            same = rng.random(x.size) < 0.7
            pick = np.where(same, clump[owner], pick)
        X.append(x); Z.append(z); K.append(kd); P.append(np.array(names, object)[pick])
    X, Z, K, P = (np.concatenate(v) for v in (X, Z, K, P))
    by = Counter(K)
    for k in KINDS + ["tree", "tree_row"]:
        print(f"  {k:11s} {by.get(k, 0):7d}")
    print(f"  total       {len(X):7d}")
    spaced = [n for n in set(P) if " " in n]
    if spaced:
        print(f"  {len(spaced)} prefab names have spaces; the mod reads the rest of the line as the name")

    step(5, 5, "write plant batches and the preview")
    out_rel = out_folder("trees", m)
    out_dir = os.path.join(ROOT, out_rel)
    os.makedirs(out_dir, exist_ok=True)
    for old in glob.glob(os.path.join(out_dir, "*.txt")):
        os.remove(old)
    files = []
    for k in KINDS + ["tree", "tree_row"]:
        idx = np.nonzero(K == k)[0]
        for b in range(0, idx.size, BATCH - 1):
            chunk = idx[b:b + BATCH - 1]
            name = f"{k}_{b // (BATCH - 1) + 1:03d}.txt"
            with open(os.path.join(out_dir, name), "w", encoding="utf-8", newline="\n") as fh:
                fh.write("plant\n")
                fh.write("".join(f"T {X[i]:.1f} {Z[i]:.1f} {P[i]}\n" for i in chunk))
            files.append(name)
    mark_map(out_dir, m)
    print(f"  {len(files)} files in {out_rel.replace(os.sep, '/')}, up to {BATCH - 1} trees each")
    print("  prefabs used: " + ", ".join(f"{n} {c}" for n, c in Counter(P).most_common()))

    base = os.path.join(ROOT, a.heightmap.replace(" with roads", "").replace(".png", " preview.png"))
    # the shaded preview, faded towards grey so the tree dots stand out
    img = np.array(Image.open(base).convert("RGB").resize((2160, 2160), Image.LANCZOS)).astype(float)
    img = (0.45 * img + 0.55 * img.mean(2, keepdims=True) * 0.8 + 40).clip(0, 255).astype(np.uint8)
    px = np.clip(((X + GAME_HALF) / (2 * GAME_HALF) * 2159).astype(int), 0, 2158)
    py = np.clip(((GAME_HALF - Z) / (2 * GAME_HALF) * 2159).astype(int), 0, 2158)
    for k in KINDS + ["tree", "tree_row"]:      # single trees and rows last, so they show on top
        m = K == k
        for dx in (0, 1):
            for dy in (0, 1):
                img[py[m] + dy, px[m] + dx] = COLOUR[k]
    pic = a.heightmap.replace(" with roads", "").replace(".png", " trees preview.png")
    Image.fromarray(img).save(os.path.join(ROOT, pic))
    print(f"  wrote {pic}")
    print(f"=== done in {time.time()-t0:.0f}s ===")


if __name__ == "__main__":
    main()
