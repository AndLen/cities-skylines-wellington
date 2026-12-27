"""Make ground paint and natural resources for one of the maps in scripts/maps.py (the true-scale
map unless told otherwise) from OpenStreetMap land cover and the heightmap, as batches for the
mod's resourceset and surfaceset commands.

What goes where:
  forest      on native bush and pine plantation (the same land cover make_trees.py plants);
  fertility   on farmland, orchards and vineyards, and on flat grassland and meadow well away
              from the city;
  sand        on beaches and sand, and a little on shingle beaches;
  ore         at the working quarries (Kiwi Point at Ngauranga, Horokiwi and the other
              landuse=quarry areas not marked disused), spread a little past their edges so an
              extractor fits;
  gravel      (a surface, not a resource) on the made shore beside the sea (the seawall strip
              and the quays, from seawall.py), so its low bank shows as rock rather than the
              shader's sand; on steep faces from the heightmap's slope where the
              LiDAR shows bare or low ground (under 1 m of cover, DSM minus DEM from surface.py's
              cache; steep faces under bush, scrub and trees stay green), and on cliffs, bare
              rock, scree, shingle and quarries;
  ruined      (a surface) on quarries, for bare earth;
  field       (a surface) on farmland, only with --fields.
Nothing goes in the sea: each cell counts only its land (ground at or above 40.5 m).

The resources are on the game's 512 x 512 grid of 33.75 m cells and ARE saved with the map. The
surfaces are on the 1080 x 1080 grid of 16 m cells and are NOT saved: the base game never stores
painted ground, so they last until the game is restarted, and have to be sent again after each
start (see mod/Handlers_Paint.cs for what shows where). Forest
is also what the game works out from the trees in each cell, so planting trees (make_trees.py)
gives forest too, and planting a tree in a fertile cell clears its fertility.

Writes cache/paint/NN_<layer>_MMM.txt (each one resourceset or surfaceset command of at most
20,000 cells, which `python scripts/game.py paint` sends in order) and
"true scale/Wellington paint preview.png". For another map the batches go in cache/paint/<map>/
with a map.json naming the map (game.py paint refuses to send them to another map), and the
preview beside that map's files, as "1.5x/Wellington 1.5x paint preview.png".

On a scaled map (one real metre is `scale` game metres) what stands for the real world is
scaled: the land cover goes through the map's frame, a cliff line's painted width
(CLIFF_HALF) and the city's reach over grassland (CITY_CLEAR) are real metres, and the slopes
(--steep for bare faces, FLAT_DEG for fertile grassland) are the real slope, the game's slope
times the scale, since heights are not scaled. What is about the game stays in game metres: the
ore's spread past a quarry (QUARRY_SPREAD, room for an extractor) and the game's 33.75 m and
16 m grids. The made shore comes from that map's seawall.json and shore.json, and the LiDAR
cover is read where the map's cells lie in the real world; cells outside the cached LiDAR
mosaic fall back to the mapped bush and plantation. The first run downloads the extra land cover
(beaches, rock, cliffs, farmland, quarries and the city's land use) into cache/osm/paintcover.json;
the bush, parks and grass come from the land cover make_trees.py already keeps there.

Usage:
  python -I scripts/make_paint.py
  python -I scripts/make_paint.py --map 1.5x
  python -I scripts/make_paint.py --steep 35 --fields
  python -I scripts/make_paint.py --no-lidar --out cache/paint_osm
"""
import argparse, glob, os, sys, time
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as nd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_map as mm
import make_trees as mt
import netbuild as nb

ROOT = nb.ROOT
GAME_HALF = nb.GAME_HALF
CELL = mt.CELL                     # 4 m land cover grid
GRID = mt.GRID                     # 4320 cells a side
SEA_CUT = 40.5                     # land is ground at or above this (sea level is 40 m)
RES_N, RES_CELL = 512, 33.75       # the game's natural resource grid
SURF_N, SURF_CELL = 1080, 16.0     # the game's surface grid (cell i at x = (i - 540) x 16)
BATCH = 20000                      # cells per command file
CLIFF_HALF = 10.0                  # real metres either side of a mapped cliff line painted as rock
QUARRY_SPREAD = 60.0               # game metres: ore spreads this far past a quarry's edge
CITY_CLEAR = 400.0                 # real metres: grassland this close to the city's land use is not made fertile
FLAT_DEG = 8.0                     # grassland flatter than this (real slope) can be fertile
BARE_UNDER = 1.0                   # LiDAR cover (DSM minus DEM) under this many metres counts as bare

# each layer: (file order, command, name, preview colour)
LAYERS = [
    (1, "resourceset", "forest", (20, 90, 30)),
    (2, "resourceset", "sand", (240, 220, 150)),
    (3, "resourceset", "fertility", (170, 200, 40)),
    (4, "resourceset", "ore", (200, 40, 40)),
    (5, "surfaceset", "gravel", (150, 150, 150)),
    (6, "surfaceset", "ruined", (120, 80, 50)),
    (7, "surfaceset", "field", (230, 160, 40)),
]

t0 = time.time()
def step(n, total, what):
    print(f"=== step {n}/{total}: {what} ({time.time()-t0:.0f}s) ===", flush=True)


def paint_cover(bbox):
    q = ('[out:json][timeout:300];('
         'way["natural"~"^(beach|sand|bare_rock|scree|shingle|cliff|grassland)$"]({b});'
         'relation["natural"~"^(beach|sand|bare_rock|scree|shingle|grassland)$"]({b});'
         'way["landuse"~"^(farmland|quarry|orchard|vineyard|residential|commercial|industrial|retail|construction|landfill)$"]({b});'
         'relation["landuse"~"^(farmland|quarry|orchard|vineyard|residential|commercial|industrial|retail|construction|landfill)$"]({b});'
         ');out geom;')
    return mm.overpass("paintcover", q, bbox)["elements"]


def kind_of(tags):
    """The paint kind an OpenStreetMap element stands for, or None."""
    nat, use = tags.get("natural"), tags.get("landuse")
    tree_kind = mt.kind_of(tags)
    if tree_kind in ("bush", "plantation"): return "forest"
    if tree_kind in ("grass", "meadow") or nat == "grassland": return "grass"
    if nat in ("beach", "sand"):
        # a beach tagged as shingle or pebbles is stones, not sand
        return "shingle" if tags.get("surface") in ("shingle", "pebbles", "pebblestone", "gravel", "stone") else "sand"
    if nat == "shingle": return "shingle"
    if nat in ("bare_rock", "scree"): return "rock"
    if use in ("farmland", "orchard", "vineyard"): return "farm"
    if use == "quarry":
        # a disused quarry keeps its bare look but gets no ore
        return "old_quarry" if tags.get("disused") == "yes" or "disused:landuse" in tags else "quarry"
    if use in ("residential", "commercial", "industrial", "retail", "construction", "landfill"): return "city"
    return None


KINDS = ["forest", "grass", "sand", "shingle", "rock", "farm", "quarry", "old_quarry", "city"]


BUILT_UP = ("residential", "commercial", "industrial", "retail")   # land use make_trees.py keeps sparse trees off


def built_kind(tags):
    """"built" for built-up land use (BUILT_UP), else None: a kind function for polygons()."""
    return "built" if tags.get("landuse") in BUILT_UP else None


def polygons(elements, kind_fn=None):
    """Polygons of each kind as (outer rings, inner rings) in (lat, lon), and the cliff lines.
    kind_fn (default kind_of) gives an element's kind from its tags."""
    kind_fn = kind_fn or kind_of
    polys = {k: [] for k in KINDS}
    names = {k: [] for k in KINDS}
    cliffs, unclosed = [], 0
    for e in elements:
        tags = e.get("tags", {})
        if e["type"] == "way" and tags.get("natural") == "cliff":
            cliffs.append([(p["lat"], p["lon"]) for p in e.get("geometry", [])])
            continue
        kind = kind_fn(tags)
        if kind is None:
            continue
        polys.setdefault(kind, []); names.setdefault(kind, [])
        if e["type"] == "way":
            g = [(p["lat"], p["lon"]) for p in e.get("geometry", [])]
            if len(g) >= 4 and g[0] == g[-1]:
                polys[kind].append(([g], []))
                names[kind].append(tags.get("name", "unnamed"))
        elif e["type"] == "relation":
            outer = [[(p["lat"], p["lon"]) for p in m["geometry"]] for m in e.get("members", [])
                     if m.get("type") == "way" and m.get("geometry") and m.get("role", "outer") in ("outer", "")]
            inner = [[(p["lat"], p["lon"]) for p in m["geometry"]] for m in e.get("members", [])
                     if m.get("type") == "way" and m.get("geometry") and m.get("role") == "inner"]
            o, u1 = mt.join_rings(outer)
            i, u2 = mt.join_rings(inner)
            unclosed += u1 + u2
            if o:
                polys[kind].append((o, i))
                names[kind].append(tags.get("name", "unnamed"))
    return polys, names, cliffs, unclosed


def draw(frame, polys):
    """A 4 m grid mask of the polygons."""
    mask = np.zeros((GRID, GRID), bool)
    for outer, inner in polys:
        o = [mt.to_px(frame, r) for r in outer]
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
            d.polygon([(x - c0, y - r0) for x, y in mt.to_px(frame, r)], fill=0)
        mask[r0:r1, c0:c1] |= np.asarray(img, bool)
    return mask


def draw_lines(frame, lines, half):
    img = Image.new("L", (GRID, GRID), 0)
    d = ImageDraw.Draw(img)
    width = max(1, int(round(2 * half / CELL)))
    for ln in lines:
        if len(ln) < 2: continue
        d.line(mt.to_px(frame, ln), fill=1, width=width)
    return np.asarray(img, bool)


def disc(radius_m):
    r = int(round(radius_m / CELL))
    y, x = np.ogrid[-r:r + 1, -r:r + 1]
    return x * x + y * y <= r * r


def grow(mask, radius_m):
    """The mask grown by radius_m, done on a coarser grid when the radius is large, for speed."""
    if radius_m <= 40:
        return nd.binary_dilation(mask, disc(radius_m))
    f = 4                                               # 16 m cells
    small = mask.reshape(GRID // f, f, GRID // f, f).any(axis=(1, 3))
    r = int(round(radius_m / (CELL * f)))
    y, x = np.ogrid[-r:r + 1, -r:r + 1]
    small = nd.binary_dilation(small, x * x + y * y <= r * r)
    return np.repeat(np.repeat(small, f, 0), f, 1)


def bare_share(sel, frame):
    """For the surface points in sel (a [j, i] mask on the 1080 grid), the share of the ground
    around each one that has under BARE_UNDER metres of cover in the LiDAR (DSM minus DEM: grass,
    bare earth and rock rather than scrub, bush, trees or buildings). 1 elsewhere, and NaN where
    the mosaic has no data round a point (a scaled map can reach past the true-scale map's
    mosaic). None when the 2 m mosaics from surface.py are not in the cache."""
    import json
    import surface
    meta = {}
    for kind in ("dsm", "dem"):
        npy, js = surface._path(kind)
        if not (os.path.exists(npy) and os.path.exists(js)):
            return None
        meta[kind] = (np.load(npy, mmap_mode="r"), json.load(open(js)))
    jj, ii = np.nonzero(sel)
    off = np.arange(-6.0, 7.0, 4.0)                        # 4 x 4 points 4 m apart in each 16 m cell
    ox, oz = [v.ravel() for v in np.meshgrid(off, off)]
    x = ((ii - SURF_N // 2) * SURF_CELL)[:, None] + ox[None, :]
    z = ((jj - SURF_N // 2) * SURF_CELL)[:, None] + oz[None, :]
    tx, tz = frame.to_true(x.ravel(), z.ravel())           # the mosaic is laid out for the true-scale map
    la, lo = surface.frame_to_latlon(tx, tz)
    E, N = surface.lidar.to_nztm(la, lo)
    h = {}
    for kind, (arr, mt_) in meta.items():
        row = np.floor((mt_["n1"] - N) / mt_["res"]).astype(int)
        col = np.floor((E - mt_["e0"]) / mt_["res"]).astype(int)
        ok = (row >= 0) & (row < arr.shape[0]) & (col >= 0) & (col < arr.shape[1])
        v = np.full(N.shape, np.nan, np.float32)
        v[ok] = arr[row[ok], col[ok]]
        h[kind] = v
    cover = (h["dsm"] - h["dem"]).reshape(len(ii), -1)
    known = np.isfinite(cover)
    low = np.where(known.any(1), (known & (cover < BARE_UNDER)).sum(1) / np.maximum(known.sum(1), 1), 1.0)
    out = np.ones(sel.shape)
    out[jj, ii] = low
    unknown = ~known.any(1)
    out[jj[unknown], ii[unknown]] = np.nan
    print(f"  LiDAR cover on {len(ii)} steep cells: mostly bare in {(low > 0.5).mean() * 100:.0f}%, "
          f"mostly covered in {(low < 0.5).mean() * 100:.0f}%" +
          (f"; {unknown.sum()} outside the mosaic use the mapped bush" if unknown.any() else ""))
    return out


def land_and_slope(frame):
    """Land on the 4 m grid (ground at or above SEA_CUT), the real slope in degrees on the 1081
    grid (north row first) and that slope at the centre of each 4 m cell."""
    # ground at the centre of each 4 m cell, from the heightmap (row 0 is the north edge)
    centres = (np.arange(GRID) + 0.5) * CELL / frame.cell           # in heightmap pixels
    rr, cc = np.meshgrid(centres, centres, indexing="ij")
    land = nd.map_coordinates(frame.g.astype(np.float32), [rr.ravel(), cc.ravel()], order=1,
                              mode="nearest").reshape(GRID, GRID) >= SEA_CUT
    del rr, cc
    gz, gx = np.gradient(frame.g, frame.cell)
    # the real slope: heights are not scaled, so a real rise over run is the game's times the scale
    slope = np.degrees(np.arctan(np.hypot(gx, gz) * frame.scale))   # on the 1081 grid, north row first
    slope4 = nd.map_coordinates(slope.astype(np.float32), [np.repeat(centres, GRID), np.tile(centres, GRID)],
                                order=1, mode="nearest").reshape(GRID, GRID)
    return land, slope, slope4


def res_cells(x, z):
    """The resource cell (j north, i east) of game x, z."""
    i = np.clip(((np.asarray(x) + GAME_HALF) / RES_CELL).astype(int), 0, RES_N - 1)
    j = np.clip(((np.asarray(z) + GAME_HALF) / RES_CELL).astype(int), 0, RES_N - 1)
    return j, i


def byte(v, floor):
    out = np.clip(np.round(v * 255), 0, 255).astype(np.uint8)
    out[v < floor] = 0
    return out


def resources(m, land, slope4, scale):
    """The resource layers forest, sand, fertility and ore as [j, i] bytes on the 512 grid, from
    the land cover masks m (draw() of each kind), land and the real slope on the 4 m grid. Also
    returns the flat grassland away from the city that counts as fertile. make_trees.py uses the
    fertility from here to keep trees off the fertile cells."""
    city = grow(m["city"], CITY_CLEAR * scale)
    rural_grass = m["grass"] & ~city & (slope4 < FLAT_DEG)
    xs = -GAME_HALF + (np.arange(GRID) + 0.5) * CELL                 # 4 m cell centres, west to east
    zs = GAME_HALF - (np.arange(GRID) + 0.5) * CELL                  # north to south
    rj, _ = res_cells(0.0, zs)
    _, ri = res_cells(xs, 0.0)
    res_idx = (rj[:, None] * RES_N + ri[None, :]).ravel()
    res_total = np.bincount(res_idx, minlength=RES_N * RES_N).astype(float)

    def res_cover(mask):
        c = np.bincount(res_idx, weights=(mask & land).ravel(), minlength=RES_N * RES_N) / np.maximum(res_total, 1)
        return c.reshape(RES_N, RES_N)                            # [j, i]

    out = {}
    out["forest"] = byte(res_cover(m["forest"]), 0.15)
    out["sand"] = byte(np.minimum(1, 3 * res_cover(m["sand"]) + 1.5 * res_cover(m["shingle"])), 0.05)
    out["fertility"] = byte(np.minimum(1, 1.2 * res_cover(m["farm"] | rural_grass)), 0.15)
    out["ore"] = byte(np.minimum(1, 2 * res_cover(grow(m["quarry"], QUARRY_SPREAD))), 0.05)
    # the game keeps sand and fertility apart, and fertility off forest: the larger one wins,
    # and sand always wins on the shore
    out["fertility"][out["sand"] > 0] = 0
    fert_wins = out["fertility"] > out["forest"]
    out["forest"][fert_wins] = 0
    out["fertility"][~fert_wins] = 0
    return out, rural_grass


def fertile_and_built(frame, bbox):
    """For make_trees.py: the fertility this script paints ([j, i] bytes on the 512 resource
    grid, the same cells as its batches) and a 4 m grid mask of built-up land use (BUILT_UP)."""
    elements = mt.land_cover(bbox) + paint_cover(bbox)
    polys, _, _, _ = polygons(elements)
    m = {k: draw(frame, polys[k]) for k in KINDS}
    land, _, slope4 = land_and_slope(frame)
    out, _ = resources(m, land, slope4, frame.scale)
    built = draw(frame, polygons(elements, built_kind)[0].get("built", []))
    return out["fertility"], built


SEAWALL_GRAVEL = 0.6               # gravel on the seaward edge of the seawall strip and the quays


SHORE_FULL = 4.0                   # game metres inland of the waterline where the made shore's gravel is full...
SHORE_NONE = 32.0                  # ...falling to none here: a fade two points wide, so the blend has no beads
SHORE_REACH = 4                    # surface points this far (16 m steps) from a strip or shore cell count as made
                                   # shore: far enough that the whole band is in it, so only its ends fade


def shore_distance(frame):
    """Signed distance in game metres from each surface point (on the 1081 grid, [j, i], j north)
    to the waterline: the 40 m contour of the ground as the game draws it, bilinear between the
    heightmap's points. Positive on land, negative under water. Worked out on a 4 m grid, so the
    distance follows the line between points rather than the 16 m steps."""
    n = 4 * (SURF_N + 1) - 3                                         # 4 m points, every 4th one a surface point
    pos = np.arange(n) / 4.0                                         # in heightmap pixels
    rr, cc = np.meshgrid(pos, pos, indexing="ij")
    g4 = nd.map_coordinates(frame.g.astype(np.float32), [rr.ravel(), cc.ravel()], order=1,
                            mode="nearest").reshape(n, n)            # north row first
    del rr, cc
    land = g4 >= 40.0
    d = np.where(land, nd.distance_transform_edt(land), -nd.distance_transform_edt(~land)) * 4.0
    d = d - np.sign(d) * 2.0                                         # the line lies between the 4 m points
    return d[::4, ::4][::-1]                                         # surface points, [j, i] with j north


def seawall_gravel(frame, sandy, m):
    """Gravel [j, i] on the 16 m surface grid along the made shore (the seawall strip and the shore
    cells of seawall.py: the map's "<stem> seawall.json" and "<stem> shore.json"). The game's
    shader paints low ground by the water as sand, so the strip's bank showed as a tan scalloped
    band where the real shore is rock armour or a seawall.

    The game keeps a surface value at each 16 m point and blends between them (bilinear in a
    city's bought tiles, mod/Handlers_Paint.cs PtPaintDetail, and the same when a plain patch's
    surface texture is drawn), so a band painted on whole cells shows as a staircase. Here each
    point near the made shore gets gravel from its distance to the waterline: full up to
    SHORE_FULL metres inland (and under the water, where it doesn't show, so the blend doesn't fade
    at the waterline), none from SHORE_NONE. The blend of a value that changes smoothly with the
    distance follows the waterline, so the band runs parallel to the water. The made shore's
    ends fade over a couple of points. Points on a mapped beach (sandy, [j, i]) stay sand.
    Returns the gravel and the made shore's weight (1 on it, fading at its ends), which the caller
    uses to keep the steep-face gravel and the mapped rock and shingle off the made shore: both
    are worked out on whole 16 m cells, and showed as beads along the band."""
    import json
    made = np.zeros((SURF_N + 1, SURF_N + 1), bool)
    for name in (" seawall.json", " shore.json"):
        path = m.base + name
        if os.path.exists(path):
            data = json.load(open(path))
            if isinstance(data, dict):                                 # another map's file names its frame
                if any(abs(data[k] - getattr(m, k)) > 1e-6 for k in ("lat", "lon", "scale")):
                    print(f"  {os.path.basename(path)} is for another frame, so it is left out")
                    continue
                data = data["cells"]
            for i, j, _m in data:
                made[j, i] = True
        else:
            print(f"  no {os.path.basename(path)}, so its cells get no shore gravel")
    if not made.any():
        return np.zeros((SURF_N, SURF_N)), np.zeros((SURF_N, SURF_N))
    zone = nd.binary_dilation(made, iterations=SHORE_REACH)
    weight = np.clip(nd.gaussian_filter(zone.astype(float), 1.0) * 2.0, 0, 1) * zone
    d = shore_distance(frame)
    band = np.clip((SHORE_NONE - d) / (SHORE_NONE - SHORE_FULL), 0, 1)
    band[d < -20.0] = 0                                             # under the water only the first point, for the blend
    out = (band * weight)[:SURF_N, :SURF_N] * ~sandy[:SURF_N, :SURF_N]
    shown = (out > 0) & (d[:SURF_N, :SURF_N] >= 0)
    print(f"  made shore: {shown.sum()} points on land get gravel, full within {SHORE_FULL:g} m of the "
          f"waterline and none from {SHORE_NONE:g} m")
    return out * SEAWALL_GRAVEL, weight[:SURF_N, :SURF_N]


def main():
    ap = argparse.ArgumentParser()
    mt.add_map_arguments(ap)
    ap.add_argument("--steep", type=float, default=35.0,
                    help="real slope in degrees from which faces start to show gravel (full at 12 degrees more)")
    ap.add_argument("--fields", action="store_true", help="also paint the field surface on farmland")
    ap.add_argument("--no-lidar", action="store_true",
                    help="judge bare ground from OpenStreetMap's bush and plantation, not the LiDAR")
    ap.add_argument("--out", default=None,
                    help="folder for the batches, relative to the project (default cache/paint, or "
                         "cache/paint/<map> for another map)")
    a = ap.parse_args()
    m_ = mt.resolve_map(a, "make_paint.py")
    if a.out is None:
        a.out = mt.out_folder("paint", m_)
    print(f"the {m_.name} map: --lat {a.lat:g} --lon {a.lon:g} --scale {a.scale:g}, {a.heightmap}")

    step(1, 6, "read OpenStreetMap land cover")
    frame = nb.Frame(a.heightmap, a.lat, a.lon, a.scale)
    bbox = mm.frame(a.lat, a.lon, a.scale)
    elements = mt.land_cover(bbox) + paint_cover(bbox)
    print(f"  {len(elements)} elements")
    polys, names, cliffs, unclosed = polygons(elements)
    if unclosed:
        print(f"  {unclosed} relation rings did not close and were closed straight across")

    step(2, 6, "draw land cover onto a 4 m grid")
    m = {k: draw(frame, polys[k]) for k in KINDS}
    m["cliff"] = draw_lines(frame, cliffs, CLIFF_HALF * frame.scale)
    for k in KINDS + ["cliff"]:
        n = len(cliffs) if k == "cliff" else len(polys[k])
        print(f"  {k:8s} {n:5d} {'lines' if k == 'cliff' else 'polygons'}, {m[k].sum() * CELL * CELL / 1e6:6.2f} sq km")
    for k in ("quarry", "old_quarry"):
        for (outer, _), name in zip(polys[k], names[k]):
            pts = np.array([frame.xz({"lat": la, "lon": lo}) for la, lo in outer[0]])
            print(f"  {'quarry' if k == 'quarry' else 'disused quarry (no ore)'}: {name}, "
                  f"around x {pts[:, 0].mean():.0f}, z {pts[:, 1].mean():.0f}")

    step(3, 6, "land, slope and the city")
    land, slope, slope4 = land_and_slope(frame)
    print(f"  {land.mean() * 100:.0f}% of the map is land")
    land_px = frame.g >= SEA_CUT
    print(f"  land slope: half under {np.median(slope[land_px]):.0f} degrees, "
          f"{(slope[land_px] >= a.steep).mean() * 100:.1f}% at {a.steep:.0f} degrees or more")
    out, rural_grass = resources(m, land, slope4, frame.scale)
    print(f"  {rural_grass.sum() * CELL * CELL / 1e6:.2f} sq km of flat grassland away from the city")

    step(4, 6, "work out each layer on the game's grids")
    xs = -GAME_HALF + (np.arange(GRID) + 0.5) * CELL                 # 4 m cell centres, west to east
    zs = GAME_HALF - (np.arange(GRID) + 0.5) * CELL                  # north to south
    # surface point nearest each 4 m cell; 1081 points a side, the last row and column dropped later
    si = np.clip(np.round((xs + GAME_HALF) / SURF_CELL).astype(int), 0, SURF_N)
    sj = np.clip(np.round((zs + GAME_HALF) / SURF_CELL).astype(int), 0, SURF_N)
    surf_idx = (sj[:, None] * (SURF_N + 1) + si[None, :]).ravel()
    surf_total = np.bincount(surf_idx, minlength=(SURF_N + 1) ** 2).astype(float)

    def surf_cover(mask):
        c = np.bincount(surf_idx, weights=(mask & land).ravel(), minlength=(SURF_N + 1) ** 2) / np.maximum(surf_total, 1)
        return c.reshape(SURF_N + 1, SURF_N + 1)[:SURF_N, :SURF_N]

    # surfaces on the 16 m grid; the slope grid's row 0 is the north edge, so flip it to j north
    slope_j = slope[::-1][:SURF_N, :SURF_N]
    land_j = land_px[::-1][:SURF_N, :SURF_N]
    steep = np.clip((slope_j - a.steep) / 12.0, 0, 1) * land_j
    rocky = surf_cover(m["rock"] | m["cliff"] | m["quarry"] | m["old_quarry"] | m["shingle"])
    # a steep face shows gravel only as far as it is bare: under bush and trees the ground stays
    # green. The share of each cell under 1 m of cover in the LiDAR (DSM minus DEM) says how bare
    # it is; without the LiDAR mosaic, mapped bush and plantation count as covered.
    steep_raw = steep
    bare = None if a.no_lidar else bare_share(steep > 0, frame)
    if bare is None:
        bare = 1 - surf_cover(m["forest"])
        print("  steep faces under mapped bush and plantation get no gravel (no LiDAR vegetation)")
    elif np.isnan(bare).any():
        bare = np.where(np.isnan(bare), 1 - surf_cover(m["forest"]), bare)
    steep = steep * bare
    print(f"  steep faces: {(steep_raw >= 0.1).sum()} cells steep enough for gravel, "
          f"{(steep >= 0.1).sum()} of them bare enough to show it")
    sandy = np.zeros((SURF_N + 1, SURF_N + 1), bool)
    sandy[:SURF_N, :SURF_N] = surf_cover(m["sand"]) > 0.25
    made_shore, shore_weight = seawall_gravel(frame, sandy, m_)
    # on the made shore the band stands for the bank and its rock armour, so the steep-face gravel
    # and the mapped rock and shingle (drawn on whole cells, along the old coastline) give way to it
    steep = steep * (1 - shore_weight)
    rock = np.minimum(1, 1.5 * rocky) * (1 - shore_weight)
    out["gravel"] = byte(np.maximum(np.maximum(steep, rock), made_shore), 0.1)
    out["ruined"] = byte(surf_cover(m["quarry"] | m["old_quarry"]), 0.2)
    out["field"] = byte(surf_cover(m["farm"]), 0.2) if a.fields else np.zeros((SURF_N, SURF_N), np.uint8)

    for _, cmd, name, _ in LAYERS:
        v = out[name]
        cell = RES_CELL if cmd == "resourceset" else SURF_CELL
        print(f"  {name:9s} {(v > 0).sum():7d} cells, {(v > 0).sum() * cell * cell / 1e6:6.2f} sq km, "
              f"mean {v[v > 0].mean() if (v > 0).any() else 0:5.0f}")

    step(5, 6, "write the batches")
    out_dir = os.path.join(ROOT, a.out)
    os.makedirs(out_dir, exist_ok=True)
    for old in glob.glob(os.path.join(out_dir, "*.txt")):
        os.remove(old)
    files = 0
    for order, cmd, name, _ in LAYERS:
        v = out[name]
        jj, ii = np.nonzero(v)
        # forest only ever raises a cell, so forest the game already has from its trees stays
        head = f"{cmd} {name}" + (" max" if name == "forest" else "")
        for b in range(0, ii.size, BATCH):
            sel = slice(b, b + BATCH)
            path = os.path.join(out_dir, f"{order:02d}_{name}_{b // BATCH + 1:03d}.txt")
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(head + "\n")
                fh.write("".join(f"{i} {j} {x}\n" for i, j, x in zip(ii[sel], jj[sel], v[jj[sel], ii[sel]])))
            files += 1
    mt.mark_map(out_dir, m_)
    print(f"  {files} files in {a.out}, up to {BATCH} cells each")

    step(6, 6, "draw the preview")
    base = os.path.join(ROOT, a.heightmap.replace(" with roads", "").replace(".png", " preview.png"))
    size = 2160
    img = np.array(Image.open(base).convert("RGB").resize((size, size), Image.LANCZOS)).astype(float)
    img = 0.45 * img + 0.55 * img.mean(2, keepdims=True) * 0.8 + 40
    for _, cmd, name, colour in LAYERS:
        v = out[name][::-1]                                       # north row first, as in the picture
        alpha = np.asarray(Image.fromarray(v).resize((size, size), Image.NEAREST), float)[..., None] / 255 * 0.8
        img = img * (1 - alpha) + np.array(colour, float) * alpha
    pic = a.heightmap.replace(" with roads", "").replace(".png", " paint preview.png")
    img = Image.fromarray(img.clip(0, 255).astype(np.uint8))
    d = ImageDraw.Draw(img)
    for k, (_, cmd, name, colour) in enumerate(LAYERS):           # a key in the top-left corner
        d.rectangle([20, 20 + 34 * k, 48, 48 + 34 * k], fill=colour, outline=(0, 0, 0))
        d.text((58, 26 + 34 * k), name + ("" if cmd == "resourceset" else " (surface, not saved)"), fill=(0, 0, 0))
    img.save(os.path.join(ROOT, pic))
    print(f"  wrote {pic}")
    print(f"=== done in {time.time()-t0:.0f}s ===")


if __name__ == "__main__":
    main()
