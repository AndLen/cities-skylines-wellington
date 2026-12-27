"""Make a Cities: Skylines (2015) heightmap, a shaded preview and a road overlay.

The game map is always 17.28 km square (9 x 9 tiles of 1.92 km) and the heightmap
is 1081 x 1081 pixels of 16-bit greyscale, with 0-65535 meaning 0-1024 m.

--scale 1 puts Wellington on the map at true size. --scale 1.5 makes every real
kilometre 1.5 km in the game, so the map covers 17.28 / 1.5 = 11.52 km of real
ground. Heights are never scaled, so a larger --scale also makes slopes gentler.

--source lidar (the default) takes the land from LINZ's LiDAR elevation model (see lidar.py),
with the Terrarium tiles for the sea and anywhere the LiDAR has no data. --source terrarium
uses the Terrarium tiles alone, as the map did before.

Usage:
  python3 -I scripts/make_map.py --name "Wellington" --lat -41.27 --lon 174.82 --scale 1 --out "true scale"
"""
import argparse, glob, json, math, os, sys, time, urllib.error, urllib.parse, urllib.request, zipfile
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as nd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lidar

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TERRAIN = os.path.join(ROOT, "cache", "terrain")
OSM = os.path.join(ROOT, "cache", "osm")
GAME_HALF = 8640.0      # half the game map width, metres
N = 1081                # heightmap pixels per side
OVERLAY_PX = 4320       # overlay pixels per side (4 game metres per pixel)
Z = 14                  # terrain tile zoom level
SEA = 40.0              # game sea level, metres
FREEBOARD = 2.0         # coast sits this far above the water
BLUR_NEAR, BLUR_FAR = 64.0, 160.0   # the coastal blur fades out between these distances inland
LIDAR_WATER = -1.0      # LiDAR at or below this is a water surface (it records water at about -1.4 m)
UA = "cs-heightmap-overlay/1.0"
M_PER_DEG = 111320.0

t0 = time.time()
def step(n, total, what):
    print(f"=== step {n}/{total}: {what} ({time.time()-t0:.0f}s) ===", flush=True)

def bar(i, total, label):
    filled = int(30 * i / total)
    print(f"\r  {label} [{'#'*filled:<30}] {i}/{total}  {time.time()-t0:.0f}s", end="", flush=True)
    if i == total: print()

def frame(lat, lon, scale):
    """Real-world bounding box (south, west, north, east) shown on the game map."""
    half = GAME_HALF / scale
    dlat = half / M_PER_DEG
    dlon = half / (M_PER_DEG * math.cos(math.radians(lat)))
    return lat - dlat, lon - dlon, lat + dlat, lon + dlon

def tile_xy(lat, lon):
    n = 2 ** Z
    return ((lon + 180) / 360 * n,
            (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)

def terrain_tiles(lat, lon, scale):
    """The Terrarium tiles under the map, downloaded into cache/terrain where they are missing.
    Returns the tile range (X0, Y0, X1, Y1). Each tile goes to a temporary file in the same
    folder and is moved into place whole, so a map building alongside never reads half a tile."""
    s, w, nn, e = frame(lat, lon, scale)
    fx0, fy0 = tile_xy(nn, w); fx1, fy1 = tile_xy(s, e)
    X0, Y0, X1, Y1 = int(fx0) - 1, int(fy0) - 1, int(fx1) + 1, int(fy1) + 1
    os.makedirs(TERRAIN, exist_ok=True)
    for x in range(X0, X1 + 1):
        for y in range(Y0, Y1 + 1):
            p = os.path.join(TERRAIN, f"{Z}_{x}_{y}.png")
            if not os.path.exists(p):
                req = urllib.request.Request(
                    f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{Z}/{x}/{y}.png",
                    headers={"User-Agent": UA})
                tmp = f"{p}.{os.getpid()}.tmp"
                with urllib.request.urlopen(req) as r, open(tmp, "wb") as f:
                    f.write(r.read())
                os.replace(tmp, p)
    return X0, Y0, X1, Y1

def terrain(lat, lon, scale):
    X0, Y0, X1, Y1 = terrain_tiles(lat, lon, scale)
    todo = [(x, y) for x in range(X0, X1 + 1) for y in range(Y0, Y1 + 1)]
    mos = np.zeros(((Y1 - Y0 + 1) * 256, (X1 - X0 + 1) * 256))
    for i, (x, y) in enumerate(todo):
        p = os.path.join(TERRAIN, f"{Z}_{x}_{y}.png")
        a = np.asarray(Image.open(p).convert("RGB")).astype(float)
        mos[(y - Y0) * 256:(y - Y0 + 1) * 256, (x - X0) * 256:(x - X0 + 1) * 256] = \
            a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768
        bar(i + 1, len(todo), "terrain tiles")
    # sample a square grid of real-world metres around the centre
    half = GAME_HALF / scale
    m = np.linspace(-half, half, N)
    E, Nn = np.meshgrid(m, -m)
    la = lat + Nn / M_PER_DEG
    lo = lon + E / (M_PER_DEG * math.cos(math.radians(lat)))
    n = 2 ** Z
    # tile pixel i covers i to i + 1, so its height belongs at i + 0.5
    px = ((lo + 180) / 360 * n - X0) * 256 - 0.5
    py = ((1 - np.arcsinh(np.tan(np.radians(la))) / np.pi) / 2 * n - Y0) * 256 - 0.5
    i0 = np.floor(py).astype(int); j0 = np.floor(px).astype(int)
    fy = py - i0; fx = px - j0
    return (mos[i0, j0] * (1 - fy) * (1 - fx) + mos[i0, j0 + 1] * (1 - fy) * fx
            + mos[i0 + 1, j0] * fy * (1 - fx) + mos[i0 + 1, j0 + 1] * fy * fx)

def grid_latlon(lat, lon, scale):
    """Latitude and longitude of every heightmap cell, row 0 north."""
    half = GAME_HALF / scale
    m = np.linspace(-half, half, N)
    E, Nn = np.meshgrid(m, -m)
    return lat + Nn / M_PER_DEG, lon + E / (M_PER_DEG * math.cos(math.radians(lat)))

GAP_FADE = 300.0   # metres: how far into a gap in the LiDAR its offset from Terrarium carries on

def lidar_terrain(ht, lat, lon, scale):
    """LiDAR heights on the map grid, and Terrarium's where the LiDAR has none. In a gap the
    Terrarium heights are shifted by the LiDAR's offset from them at the gap's edge, smoothed,
    fading out over GAP_FADE metres, so there is no step where one meets the other.
    Returns the heights and a mask of the cells that came from the LiDAR."""
    cell = 2 * GAME_HALF / (N - 1) / scale     # real metres between cells
    la, lo = grid_latlon(lat, lon, scale)
    hl = lidar.sample(la, lo, cell)
    have = np.isfinite(hl)
    if have.all():
        return hl, have
    # The offset in the gap solves (laplacian - 1/GAP_FADE^2) offset = 0 with the LiDAR's offset
    # fixed around the edge: it meets the edge exactly and dies away smoothly inside.
    d = np.where(have, hl - ht, 0.0)
    dist, (iy, ix) = nd.distance_transform_edt(~have, return_indices=True)
    off = np.where(have, d, d[iy, ix] * np.exp(-dist * cell / GAP_FADE))   # a first guess
    k = 4 + (cell / GAP_FADE) ** 2
    for _ in range(400):
        p = np.pad(off, 1, mode="edge")
        nb = (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:]) / k
        off = np.where(have, d, nb)
    return np.where(have, hl, ht + off), have

def lidar_grid(ht, lat, lon, scale):
    """lidar_terrain's heights and mask, kept in
    cache/lidar/grid_<lat>_<lon>_<scale>_<level>_<first 8 characters of the key>.npz.
    Decoding the tiles, the filter and the gap fill take about 10 to 15 s a map, and the answer
    depends only on the frame, the cached LiDAR tiles, the Terrarium heights (ht) and the code,
    so the file is keyed by a hash of those: the code that lidar_terrain runs (buildcache.code_hash,
    which follows it into lidar.py), the library versions, the frame and ht itself. A file whose
    key doesn't match, or that can't be read, is made again, and the map's grids for other keys
    are deleted when the new one is written."""
    import hashlib
    import buildcache
    h = hashlib.sha256()
    try:
        from importlib.metadata import version
        lerc_version = version("lerc")
    except Exception:
        lerc_version = "unknown"
    for part in ("lidar grid", buildcache.versions(), "lerc " + lerc_version,
                 buildcache.code_hash([("make_map", "lidar_terrain")]), repr((lat, lon, scale, lidar.LEVEL)),
                 hashlib.sha256(np.ascontiguousarray(ht, np.float64).tobytes()).hexdigest()):
        h.update(str(part).encode()); h.update(b"\0")
    key = h.hexdigest()[:24]
    tag = f"grid_{lat:g}_{lon:g}_{scale:g}_{lidar.LEVEL}"
    path = os.path.join(lidar.CACHE, f"{tag}_{key[:8]}.npz")
    try:
        with np.load(path) as f:
            if str(f["key"]) == key:
                print(f"  LiDAR heights for this map reused from {os.path.relpath(path, ROOT)}")
                return f["h"], f["trusted"]
    except (OSError, KeyError, ValueError, EOFError, zipfile.BadZipFile):
        pass                         # not there yet, or not readable: make it
    hl, trusted = lidar_terrain(ht, lat, lon, scale)
    os.makedirs(lidar.CACHE, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp.npz"
    np.savez(tmp, key=np.array(key), h=hl, trusted=trusted)
    os.replace(tmp, path)
    # the grids this map had for other keys (older code, tiles or Terrarium heights) are stale
    # (the unkeyed name is how they were saved before the key went into the name)
    olds = [os.path.join(lidar.CACHE, tag + ".npz")] + \
        glob.glob(os.path.join(lidar.CACHE, glob.escape(tag) + "_" + "[0-9a-f]" * 8 + ".npz"))
    for old in olds:
        if os.path.exists(old) and os.path.normcase(old) != os.path.normcase(path):
            try:
                os.remove(old)
            except OSError:
                pass                 # another build may be reading it; it goes next time
    return hl, trusted

def sea_from_terrain(h):
    """Rough sea mask from the terrain alone. Its shore is 50-100 m too far out,
    because the source blends land heights into the sea floor along the coast."""
    # Sea: the largest low area plus any low area on the bottom (Cook Strait) edge.
    low = nd.binary_opening(h <= 0.5, iterations=2)
    lab, n = nd.label(low)
    sizes = nd.sum(low, lab, range(1, n + 1))
    keep = set(lab[-1, :][lab[-1, :] > 0]) | {int(np.argmax(sizes)) + 1}
    sea = np.isin(lab, list(keep))
    # Offshore humps under 3 m are artefacts where coarse sea-floor data meets the land data.
    llab, nl = nd.label(~sea)
    peak = nd.maximum(h, llab, range(1, nl + 1))
    return sea | np.isin(llab, [i + 1 for i, pk in enumerate(peak) if pk < 3])

def sea_from_coastline(lines, rough_sea, lat, lon, scale, land=None):
    """Sea mask cut by the OpenStreetMap coastline. The coastline is drawn at four times
    the heightmap resolution; every area it encloses that overlaps open water in the
    rough terrain mask becomes sea, so islands and the land side stay land. land marks
    cells known to be dry land: an area mostly on them stays land even where the rough mask
    calls it water. Terrarium misses small islands such as Mokopuna, which became sea."""
    up = 4 * (N - 1) + 1
    k = math.cos(math.radians(lat))
    def xy(p):
        e = (p['lon'] - lon) * M_PER_DEG * k * scale
        n = (p['lat'] - lat) * M_PER_DEG * scale
        return ((e + GAME_HALF) / (2 * GAME_HALF) * (up - 1), (GAME_HALF - n) / (2 * GAME_HALF) * (up - 1))
    img = Image.new("L", (up, up), 0)
    d = ImageDraw.Draw(img)
    for w in lines:
        d.line([xy(p) for p in w['geometry']], fill=255, width=2)
    wall = np.asarray(img) > 0
    lab, _ = nd.label(~wall)  # 4-connected, so a 2 px line is watertight
    core = nd.binary_erosion(rough_sea, iterations=8)
    core_up = np.kron(core, np.ones((4, 4), bool))[:up, :up]
    sea_ids = np.unique(lab[core_up & (lab > 0)])
    if land is not None and len(sea_ids):
        dry = nd.mean(np.kron(land, np.ones((4, 4), bool))[:up, :up], lab, sea_ids)
        sea_ids = sea_ids[dry < 0.25]
    sea_up = np.isin(lab, sea_ids) | (wall & nd.binary_dilation(np.isin(lab, sea_ids), iterations=2))
    # each heightmap cell becomes sea if most of the fine cells around it are sea
    sea = nd.uniform_filter(sea_up.astype(float), size=5)[::4, ::4] > 0.5
    return nd.binary_opening(sea, iterations=1)

def to_game(h, sea, trusted=None):
    # Data holes: impossible values, or large low patches well away from the sea. LiDAR
    # cells (trusted) are real ground even when they are low.
    bad = (h <= 0.5) & ~sea & ~nd.binary_dilation(sea, iterations=6)
    if trusted is not None:
        bad &= ~trusted
    blab, nb = nd.label(bad)
    bsizes = nd.sum(bad, blab, range(1, nb + 1))
    bad = np.isin(blab, [i + 1 for i, s in enumerate(bsizes) if s > 200]) | (h < -50)
    bad = nd.binary_dilation(bad, iterations=3)
    filled = h.copy()
    if bad.any():
        _, idx = nd.distance_transform_edt(bad, return_indices=True)
        filled[bad] = h[idx[0][bad], idx[1][bad]]
        filled[bad] = nd.gaussian_filter(filled, 6)[bad]
    print(f"  sea cells {int(sea.sum())}, data-hole cells filled {int(bad.sum())}")
    land = SEA + FREEBOARD + np.clip(filled, 0, None)
    dist = nd.distance_transform_edt(sea) * (2 * GAME_HALF / (N - 1))  # game metres from shore
    depth = np.clip(3 + dist * 0.04, 3, 30)                          # 3 m at shore, 30 m from ~700 m out
    sharp = np.where(sea, SEA - depth, land)
    # The light blur only smooths the step from the land down to the sea floor. Inland it
    # took the edge off Wellington's escarpments and gorge walls (land steeper than 35°
    # fell by a third), so it fades out between BLUR_NEAR and BLUR_FAR metres from the sea.
    inland = nd.distance_transform_edt(~sea) * (2 * GAME_HALF / (N - 1))
    w = np.clip((BLUR_FAR - inland) / (BLUR_FAR - BLUR_NEAR), 0.0, 1.0)
    g = w * nd.gaussian_filter(sharp, 0.7) + (1 - w) * sharp
    # The blur mixes the sea floor into the land cells at the shore. The LiDAR puts most of the
    # shore at 0 m, so those cells fell to 40-41 m, at or just above the water, and some below it.
    # Next to a cliff it lifts sea cells out of the water. Land keeps its freeboard and the sea
    # stays under the water, so the shore is where the coastline puts it.
    g = np.where(sea, np.minimum(g, SEA - 1.0), np.maximum(g, SEA + FREEBOARD))
    return g, sea

def preview(g, path, river=None):
    cell = 2 * GAME_HALF / (N - 1)
    gy, gx = np.gradient(g, cell)
    slope = np.arctan(np.hypot(gx, gy)); asp = np.arctan2(-gx, gy)
    az, alt = np.radians(315), np.radians(45)
    hs = np.clip(np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - asp), 0, 1)
    t = np.clip((g - SEA) / 500, 0, 1)
    rgb = np.stack([110 + 120 * t, 150 + 70 * t, 90 + 110 * t], -1) * (0.35 + 0.65 * hs[..., None])
    w = g < SEA
    rgb[w] = np.stack([20 + 0 * g, 70 + 2 * (g - SEA + 30), 140 + 3 * (g - SEA + 30)], -1)[w]
    if river is not None:
        rgb[river] = (40, 130, 230)
    img = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(img)
    for k in range(1, 9):  # 9 x 9 game tiles
        p = k * (N - 1) / 9
        d.line([(p, 0), (p, N)], fill=(255, 255, 255), width=1)
        d.line([(0, p), (N, p)], fill=(255, 255, 255), width=1)
    img.save(path)

OVERPASS_SERVERS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
                    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
                    "https://overpass.private.coffee/api/interpreter"]


def _fetch(query, bbox, allow_empty=False, places=4):
    """One Overpass query over bbox (south, west, north, east), from the main server or a mirror,
    trying for up to about 20 minutes. Returns the answer's raw bytes and the parsed answer."""
    b = ",".join(f"{v:.{places}f}" for v in bbox)
    body = urllib.parse.urlencode({"data": query.format(b=b)}).encode()
    # the main server and the mirrors in turn, for up to about 20 minutes
    tries = OVERPASS_SERVERS * 10
    for attempt, url in enumerate(tries, 1):
        req = urllib.request.Request(url, data=body, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                raw = r.read()
            ans = json.loads(raw)                   # an empty or error answer is not cached
            if not ans.get("elements") and not (allow_empty and not ans.get("remark")):
                raise ValueError("no data in the answer: " + str(ans.get("remark", ""))[:120])
            return raw, ans
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError) as e:
            if attempt == len(tries): raise
            why = getattr(e, "code", None) or getattr(e, "reason", e)
            nxt = tries[attempt].split("/")[2]
            print(f"  {url.split('/')[2]} said {str(why)[:100]}; trying {nxt} in 30 s (attempt {attempt + 1} of {len(tries)})", flush=True)
            time.sleep(30)


STRIP_OVERLAP = 0.0001   # degrees (about 10 m) each missing strip reaches into the cached box
# Some cached boxes were saved rounded to four places, the way the first query sends them, and the
# true-scale frame's north edge lies a metre or two past roads_bbox.json's -41.1924. A side of
# want counts as inside have when it is, or when it is once rounded to SAVED_PLACES as such a box
# was; beyond that only floating-point noise (COVER_EPS, well under a millimetre) is let through.
SAVED_PLACES = 4
COVER_EPS = 1e-9


def _past(want, have, sign):
    """Whether a side of want reaches past the same side of have (sign -1 for south and west,
    +1 for north and east), counting want as rounded the way a saved box was."""
    return all(sign * (v - have) > COVER_EPS for v in (want, round(want, SAVED_PLACES)))


def grown(have, want):
    """The box have, grown to take in want where want reaches past it."""
    return tuple(w if _past(w, h, sg) else h for w, h, sg in zip(want, have, (-1, -1, 1, 1)))


def covers(have, want):
    """Whether the cached box have holds the box want (see _past)."""
    return tuple(grown(have, want)) == tuple(have)


def missing_strips(have, want):
    """The parts of the box want that lie outside the box have, as up to four boxes (south,
    west, north, east): full-width strips south and north of have, and strips west and east of
    it between those. Each reaches STRIP_OVERLAP into have, so nothing falls in a crack. A side
    of want that is inside have's by _past's rule needs no strip."""
    hs, hw, hn, he = have
    s, w, n, e = grown(have, want)
    o = STRIP_OVERLAP
    out = []
    if s < hs:
        out.append((s, w, hs + o, e))
    if n > hn:
        out.append((hn - o, w, n, e))
    if w < hw:
        out.append((hs, w, hn, hw + o))
    if e > he:
        out.append((hs, he - o, hn, e))
    return out


def merge_elements(old, new):
    """old's elements with those of new that old doesn't have, matched by (type, id). An element
    old has stays exactly as it was, even when new holds a later version of it."""
    seen = {(el.get("type"), el.get("id")) for el in old["elements"]}
    added = [el for el in new["elements"] if (el.get("type"), el.get("id")) not in seen
             and not seen.add((el.get("type"), el.get("id")))]
    return dict(old, elements=old["elements"] + added), len(added)


def _write(path, data):
    """Write bytes or text through a temporary file, so a map building at the same time never
    reads half a file."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    os.replace(tmp, path)


def overpass(name, query, bbox, margin=0.0, allow_empty=False):
    """Download from OpenStreetMap's Overpass API, reusing the cached file when it covers bbox.
    query holds {b} where the bounding box goes. allow_empty: an answer with no elements and no
    remark (the server's note of a timeout or error) is a real "nothing here", not a failure.

    When the cached file covers only part of bbox, only the strips it is missing are fetched,
    and their elements are added to the file; the elements it had stay as they were. Other maps
    read the same file, so a new or moved map doesn't pull today's OpenStreetMap edits into the
    ones already built (their roads only change if a way they use is new in the strip)."""
    os.makedirs(OSM, exist_ok=True)
    data_p, box_p = os.path.join(OSM, f"{name}.json"), os.path.join(OSM, f"{name}_bbox.json")
    have = None
    if os.path.exists(data_p) and os.path.exists(box_p):
        have = json.load(open(box_p, encoding="utf-8"))
        if covers(have, bbox):
            print(f"  using cached OpenStreetMap {name}")
            return json.load(open(data_p, encoding="utf-8"))
    bbox = (bbox[0] - margin, bbox[1] - margin, bbox[2] + margin, bbox[3] + margin)
    if have is not None:
        # Other maps and scripts read this file whole (make_networks, names, junctions), so the
        # cache only ever grows: fetch what this map needs outside the cached box, and add it.
        data = json.load(open(data_p, encoding="utf-8"))
        strips = missing_strips(have, bbox)
        union = grown(have, bbox)
        print(f"  asking the Overpass server for {name} in {len(strips)} strip(s) outside the cached box; "
              "it can take up to a minute before data arrives", flush=True)
        got = 0
        for strip in strips:
            raw, ans = _fetch(query, strip, allow_empty=True, places=6)   # a strip can hold nothing
            got += len(raw)
            data, added = merge_elements(data, ans)
            print(f"  strip {', '.join(f'{v:.4f}' for v in strip)}: {len(ans['elements'])} elements, {added} new")
        _write(data_p, json.dumps(data))
        _write(box_p, json.dumps(list(union)))
        print(f"  downloaded {got/1e6:.1f} MB after {time.time()-t0:.0f}s")
        return data
    print(f"  asking the Overpass server for {name}; it can take up to a minute before data arrives", flush=True)
    raw, ans = _fetch(query, bbox, allow_empty)
    _write(data_p, raw); _write(box_p, json.dumps(list(bbox)))
    print(f"  downloaded {len(raw)/1e6:.1f} MB after {time.time()-t0:.0f}s")
    return ans

def roads(bbox):
    return overpass("roads",
        '[out:json][timeout:180];(way["highway"~"^(motorway|trunk|primary|secondary|tertiary|'
        'residential|unclassified|living_street)(_link)?$"]({b});way["railway"="rail"]({b}););out tags geom;', bbox)

def roads_construction(bbox):
    """Roads tagged highway=construction, which the roads query leaves out. make_networks.py
    builds the short ones that close a gap in a road it builds: the High Street and Queens Drive
    junction in Lower Hutt is drawn this way during the RiverLink works, which left a 100 m hole."""
    return overpass("roads_construction",
        '[out:json][timeout:180];way["highway"="construction"]({b});out tags geom;', bbox,
        allow_empty=True)     # a place with no roadworks is fine

def rail_closed(bbox):
    """Railway track closed for works, which the roads query leaves out: OpenStreetMap draws the
    Melling line from Western Hutt to Melling as railway=construction with disused:railway=rail
    ("Closed until 2028 for RiverLink and Melling interchange works"). make_networks.py builds
    it as the railway it is."""
    return overpass("rail_closed",
        '[out:json][timeout:180];way["railway"="construction"]["disused:railway"="rail"]({b});out tags geom;',
        bbox, allow_empty=True)

def coastline(bbox):
    return overpass("coastline", '[out:json][timeout:180];way["natural"="coastline"]({b});out geom;',
                    bbox, margin=0.05)["elements"]

STYLE = {  # OSM tag: (colour, width in overlay pixels; 1 px = 4 game metres)
    'residential': ((120, 120, 120), 2), 'unclassified': ((120, 120, 120), 2),
    'living_street': ((120, 120, 120), 2), 'rail': ((0, 90, 200), 3),
    'tertiary': ((60, 60, 60), 4), 'secondary': ((230, 150, 0), 5),
    'primary': ((220, 80, 0), 6), 'trunk': ((200, 0, 60), 7), 'motorway': ((180, 0, 0), 8)}
ORDER = list(STYLE)

def overlay(data, sea, lat, lon, scale, path):
    k = math.cos(math.radians(lat))
    def xy(p):
        e = (p['lon'] - lon) * M_PER_DEG * k * scale
        n = (p['lat'] - lat) * M_PER_DEG * scale
        return ((e + GAME_HALF) / (2 * GAME_HALF) * OVERLAY_PX, (GAME_HALF - n) / (2 * GAME_HALF) * OVERLAY_PX)
    img = Image.fromarray(np.where(sea, 200, 245).astype(np.uint8)).resize(
        (OVERLAY_PX, OVERLAY_PX), Image.NEAREST).convert("RGB")
    d = ImageDraw.Draw(img)
    def kind(w): return w['tags'].get('highway', w['tags'].get('railway', '')).replace('_link', '')
    ways = sorted([w for w in data['elements'] if kind(w) in STYLE and 'geometry' in w],
                  key=lambda w: ORDER.index(kind(w)))
    for i, w in enumerate(ways):
        col, wd = STYLE[kind(w)]
        if w['tags'].get('tunnel') == 'yes':
            col = tuple(min(255, c + 120) for c in col)
        d.line([xy(p) for p in w['geometry']], fill=col, width=wd)
        if (i + 1) % 1000 == 0 or i + 1 == len(ways):
            bar(i + 1, len(ways), "drawing roads")
    img.save(path)

def rivers(bbox):
    return overpass("rivers",
        '[out:json][timeout:180];(way["waterway"="river"]({b});way["natural"="water"]["water"="river"]({b});'
        'relation["natural"="water"]["water"="river"]({b}););out tags geom;', bbox, margin=0.02)["elements"]

RIVER_WIDTH = 64.0   # real metres; 4 heightmap cells at true scale
RIVER_DEPTH = 4.0    # metres below the valley floor
MOUTH_DEPTH = 3.0    # metres below sea level where the river meets the sea

def carve_rivers(g, h, sea, elements, names, lat, lon, scale):
    """Cut a channel along each named OpenStreetMap river. The bed follows the valley
    floor but is never allowed to rise on the way downstream, so water put in at the
    map edge runs down to the sea. Returns the new heights and a mask of the channel."""
    cell = 2 * GAME_HALF / (N - 1)
    k = math.cos(math.radians(lat))
    def rc(p):
        return ((GAME_HALF - (p['lat'] - lat) * M_PER_DEG * scale) / cell,
                ((p['lon'] - lon) * M_PER_DEG * k * scale + GAME_HALF) / cell)
    floor = nd.median_filter(h, size=5)   # removes the one-cell spikes in the source data
    channel = np.zeros_like(sea)
    g = g.copy()
    for name in names:
        lines = [e for e in elements if e["type"] == "way" and e.get("tags", {}).get("waterway") == "river"
                 and name.lower() in e["tags"].get("name", "").lower()]
        if not lines:
            print(f"  {name}: not on this map")
            continue
        for w in lines:
            # OpenStreetMap draws rivers pointing downstream; resample every quarter cell
            pts = np.array([rc(p) for p in w["geometry"]])
            seg = np.hypot(*np.diff(pts, axis=0).T)
            s = np.concatenate([[0], np.cumsum(seg)])
            ss = np.arange(0, s[-1], 0.25)
            line = np.stack([np.interp(ss, s, pts[:, 0]), np.interp(ss, s, pts[:, 1])], 1)
            inside = (line[:, 0] > -2) & (line[:, 0] < N + 1) & (line[:, 1] > -2) & (line[:, 1] < N + 1)
            if not inside.any():
                print(f"  {name}: not on this map")
                continue
            line = line[np.argmax(inside):len(inside) - np.argmax(inside[::-1])]
            rr = np.clip(line[:, 0], 0, N - 1); cc = np.clip(line[:, 1], 0, N - 1)
            valley = nd.map_coordinates(floor, [rr, cc], order=1)
            at_sea = nd.map_coordinates(sea.astype(float), [rr, cc], order=0) > 0.5
            bed = SEA + FREEBOARD + np.clip(valley, 0, None) - RIVER_DEPTH
            bed = np.minimum.accumulate(bed)                     # never rises downstream
            first_sea = np.argmax(at_sea) if at_sea.any() else len(bed)
            bed[first_sea:] = np.minimum(bed[first_sea:], SEA - MOUTH_DEPTH)
            # the last stretch before the sea slopes down to the mouth depth
            ramp = int(800 / cell / 0.25)                        # about 800 game metres
            a0 = max(0, first_sea - ramp)
            if first_sea < len(bed):
                target = np.linspace(bed[a0], SEA - MOUTH_DEPTH, first_sea - a0)
                bed[a0:first_sea] = np.minimum(bed[a0:first_sea], target)
            # nearest centreline sample for every cell, from a distance transform
            owner = np.full((N, N), -1)
            ri, ci = np.round(line[:, 0]).astype(int), np.round(line[:, 1]).astype(int)
            ok = (ri >= 0) & (ri < N) & (ci >= 0) & (ci < N)
            owner[ri[ok], ci[ok]] = np.nonzero(ok)[0]
            d, (iy, ix) = nd.distance_transform_edt(owner < 0, return_indices=True)
            near = owner[iy, ix]
            # carve: flat bed across the width, then banks rising 1 m per 4 m
            half = RIVER_WIDTH * scale / 2 / cell
            zone = d <= half + 4
            target = bed[near[zone]] + np.maximum(0, d[zone] - half) * cell * 0.25
            g[zone] = np.minimum(g[zone], target)
            channel |= d <= half
            # river-area polygons (the estuary) that touch this river get the same bed
            for e in elements:
                if e["type"] != "way" or e.get("tags", {}).get("water") != "river":
                    continue
                poly = np.array([rc(p) for p in e["geometry"]])
                pr = np.clip(np.round(poly[:, 0]).astype(int), 0, N - 1)
                pc = np.clip(np.round(poly[:, 1]).astype(int), 0, N - 1)
                if d[pr, pc].min() > 3:
                    continue
                img = Image.new("L", (N, N), 0)
                ImageDraw.Draw(img).polygon([(c, r) for r, c in poly], fill=255)
                m = np.asarray(img) > 0
                g[m] = np.minimum(g[m], bed[near[m]])
                channel |= m
            mouth = bed[min(first_sea, len(bed) - 1)]
            print(f"  {name}: {len(line) * 0.25 * cell / 1000:.1f} km of channel in the game, "
                  f"bed {bed[0]:.1f} m where it enters the map, {mouth:.1f} m "
                  f"{'at the mouth' if at_sea.any() else 'where it leaves the map'} "
                  f"(sea level {SEA:.0f} m)")
    return g, channel & ~sea

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--lat", type=float, required=True)
    ap.add_argument("--lon", type=float, required=True)
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--out", required=True)
    ap.add_argument("--source", choices=("lidar", "terrarium"), default="lidar",
                    help="where the land heights come from (default: LINZ LiDAR, Terrarium for the rest)")
    ap.add_argument("--rivers", default="Hutt River",
                    help="comma-separated names of OpenStreetMap rivers to cut a channel for")
    a = ap.parse_args()
    out = os.path.join(ROOT, a.out); os.makedirs(out, exist_ok=True)
    bbox = frame(a.lat, a.lon, a.scale)
    print(f"{a.name}: {2*GAME_HALF/a.scale/1000:.2f} km of real ground, "
          f"lat {bbox[0]:.4f} to {bbox[2]:.4f}, lon {bbox[1]:.4f} to {bbox[3]:.4f}")
    step(1, 6, "read terrain tiles" + (" and LiDAR" if a.source == "lidar" else ""))
    ht = terrain(a.lat, a.lon, a.scale)
    h, trusted = ht, None
    if a.source == "lidar":
        h, trusted = lidar_grid(ht, a.lat, a.lon, a.scale)
    step(2, 6, "cut the coastline from OpenStreetMap")
    rough = sea_from_terrain(ht)          # Terrarium has the sea floor; the LiDAR stops at the shore
    if trusted is not None:
        # Low ground with no LiDAR that reaches the map edge is open sea too: Ohariu Bay in the
        # true-scale map's north-west corner, which Terrarium alone took for a hole in the land.
        lab, _ = nd.label(~trusted & (ht <= 0.5))
        edge = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
        rough |= np.isin(lab, edge[edge > 0])
    dry = None if trusted is None else trusted & (h > 2.0)
    sea = sea_from_coastline(coastline(bbox), rough, a.lat, a.lon, a.scale, dry)
    print(f"  sea cells: {int(rough.sum())} from terrain alone, {int(sea.sum())} with the coastline")
    if trusted is not None:
        # The LiDAR records water as a flat surface at about -1.4 m. Where that water lies on the
        # land side of the coastline and joins the sea or the map edge, it is sea: Owhiro Bay on
        # the south edge, which the coastline cuts off from the open sea, was a flat shelf of land.
        wet = trusted & (h <= LIDAR_WATER) & ~sea
        lab, _ = nd.label(wet)
        edge = np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1], lab[nd.binary_dilation(sea) & wet]])
        add = np.isin(lab, np.unique(edge[edge > 0]))
        sea |= add
        print(f"  LiDAR water joined to the sea: {int(add.sum())} cells")
    if trusted is not None:
        print(f"  land cells from the LiDAR: {int((trusted & ~sea).sum())}; "
              f"from Terrarium, where the LiDAR has none: {int((~trusted & ~sea).sum())}")
    step(3, 6, "turn terrain into game heights")
    g, sea = to_game(h, sea, trusted)
    step(4, 6, "cut river channels")
    names = [n.strip() for n in a.rivers.split(",") if n.strip()]
    g, channel = carve_rivers(g, h, sea, rivers(bbox), names, a.lat, a.lon, a.scale)
    print(f"  game heights {g.min():.1f} to {g.max():.1f} m")
    Image.fromarray(np.clip(np.round(g / 1024 * 65535), 0, 65535).astype(np.uint16)).save(
        os.path.join(out, f"{a.name}.png"))
    step(5, 6, "draw shaded preview")
    preview(g, os.path.join(out, f"{a.name} preview.png"), channel)
    step(6, 6, "draw road overlay")
    overlay(roads(bbox), sea | channel, a.lat, a.lon, a.scale, os.path.join(out, f"{a.name} overlay.png"))
    roads_construction(bbox)     # cached for make_networks.py
    rail_closed(bbox)            # cached for make_networks.py
    print(f"=== done in {time.time()-t0:.0f}s, files in '{a.out}' ===")

if __name__ == "__main__":
    main()
