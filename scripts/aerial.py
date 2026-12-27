"""Aerial photos of a place on the map, with the built network drawn over them.

    python -I scripts/aerial.py X Z [--size 600] [--zoom 18] [--net] [--heights] [--structure]
                                [--label X,Z,TEXT ...] [--out shots/aerial.jpg]

X and Z are game coordinates (x east, z north, metres, true-scale map); size is the width of the
square in metres. --zoom 17 to 19 sets the sharpness the way a web map's zoom level does (0.75,
0.45 and 0.22 m a pixel at Wellington). --net draws the roads and railways from the Move It files
(true scale/Wellington roads.xml and railways.xml) as thin lines: motorways red, ramps orange, city
roads yellow, railways cyan; raised pieces have a white edge and tunnels are dotted. --heights
writes each node's height (game metres) beside it. --structure draws the real structure from
structure.json as dots: bridge red, embankment orange, cutting blue, tunnel purple, at grade grey.

Where the photos come from: LINZ's aerial photos in the open nz-imagery bucket on AWS (CC BY 4.0
Toitu Te Whenua LINZ, with the councils that paid for them), the same photos LINZ Basemaps serves.
The basemaps.linz.govt.nz tile service asks for an API key (an anonymous request gets "API Key
Invalid: missing"), so this reads the source files instead. They are Cloud Optimised GeoTIFFs with
WebP tiles in NZTM2000. Each file is named for the Topo50 sheet and a grid in it: BQ31_1000_0140
is row 1, column 40 of the 50 x 50 grid of sheet BQ31 (480 x 720 m a file); the Hutt City and 2021
Wellington photos use a 100 x 100 grid (_500_, six digits) and the 30 cm photos a 10 x 10 grid
(_5000_). Each file holds copies at 2, 4 and 8 times the pixel size too. Only the tiles a picture needs are fetched, with range requests, and kept in
cache/aerial/. Be polite: new tiles are fetched at most four a second.

The layers, newest and sharpest first: Wellington City 2025 (7.5 cm), Hutt City 2025, Wellington
2021 (7.5 cm), then the 2021 30 cm photos. A pixel the first layer has no photo for comes from
the next.
"""
import argparse
import io
import math
import os
import struct
import sys
import time
import urllib.request

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as nd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import lidar
import shrink_shots
import surface

ROOT = os.path.dirname(HERE)
CACHE = os.path.join(ROOT, "cache", "aerial")
BUCKET = "https://nz-imagery.s3.ap-southeast-2.amazonaws.com/"
# (folder, tile scale): the files are named SHEET_SCALE_RRCC with the row and column in the
# sheet's grid, which is 10 x 10 files for 1:5000, 50 x 50 for 1:1000 and 100 x 100 for 1:500
LAYERS = [("wellington/wellington_2025_0.075m", 1000), ("wellington/hutt-city_2025_0.075m", 500),
          ("wellington/wellington_2021_0.075m", 500), ("wellington/wellington_2021_0.3m", 5000)]
GRID = {5000: (10, 2), 1000: (50, 2), 500: (100, 3)}      # files across a sheet, digits in the row and column
UA = "cs-heightmap-overlay/1.0"
LAST = [0.0]                          # when the last request went out


def _get(url, start, end, quiet=False):
    """Bytes start..end-1 of url (None for a file that isn't there), at most four requests a second."""
    wait = 0.25 - (time.time() - LAST[0])
    if wait > 0:
        time.sleep(wait)
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"Range": f"bytes={start}-{end - 1}", "User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
            LAST[0] = time.time()
            return data
        except urllib.error.HTTPError as e:
            LAST[0] = time.time()
            if e.code in (403, 404):
                return None
            if e.code == 416:       # asked past the end of a small file
                return b""
            if attempt == 4:
                raise
        except Exception:
            if attempt == 4:
                raise
        time.sleep(5)


def tiles_for(scale, e0, n0, e1, n1):
    """Names of the photo files of this tile scale that cover an NZTM box."""
    n, digits = GRID[scale]
    out = []
    for sheet in sorted({lidar.sheet_of(e, n_) for e in (e0, e1) for n_ in (n0, n1)}):
        se0, sn0, se1, sn1 = lidar.sheet_box(sheet)
        tw, th = (se1 - se0) / n, (sn1 - sn0) / n
        c0 = int(max(0, (e0 - se0) // tw)); c1 = int(min(n - 1, (e1 - se0) // tw))
        r0 = int(max(0, (sn1 - n1) // th)); r1 = int(min(n - 1, (sn1 - n0) // th))
        for r in range(r0, r1 + 1):
            for c in range(c0, c1 + 1):
                out.append(f"{sheet}_{scale}_{r + 1:0{digits}d}{c + 1:0{digits}d}")
    return out


class Cog:
    """One photo file: its header (read once, cached), and its WebP tiles on request."""
    def __init__(self, layer, name):
        self.layer, self.name = layer, name
        self.url = f"{BUCKET}{layer}/rgb/2193/{name}.tiff"
        self.dir = os.path.join(CACHE, layer.split("/")[1], name)
        os.makedirs(self.dir, exist_ok=True)
        hp = os.path.join(self.dir, "header.bin")
        if os.path.exists(hp):
            buf = open(hp, "rb").read()
            self.exists = len(buf) > 0
        else:
            buf = _get(self.url, 0, 131072) or b""
            if buf[:4] == b"II*\x00":
                need = self._parse(buf, probe=True)
                if need > len(buf):
                    buf += _get(self.url, len(buf), need) or b""
            open(hp, "wb").write(buf)      # an empty header file remembers that the layer has no such photo
            self.exists = len(buf) > 0
        if self.exists:
            self._parse(buf)

    def _parse(self, buf, probe=False):
        assert buf[:4] == b"II*\x00", "not a little-endian classic TIFF"
        off = struct.unpack_from("<I", buf, 4)[0]
        self.levels, need = [], 0
        sizes = {3: ("H", 2), 4: ("I", 4), 12: ("d", 8)}
        while off:
            n = struct.unpack_from("<H", buf, off)[0]
            tags = {}
            for i in range(n):
                tag, typ, cnt, val = struct.unpack_from("<HHII", buf, off + 2 + 12 * i)
                if typ not in sizes:
                    continue
                f, sz = sizes[typ]
                p = off + 2 + 12 * i + 8 if sz * cnt <= 4 else val
                need = max(need, p + sz * cnt)
                if p + sz * cnt <= len(buf):
                    tags[tag] = struct.unpack_from(f"<{cnt}{f}", buf, p)
            if not probe:
                assert tags[259][0] == 50001, "expected WebP tiles"
                self.levels.append(dict(w=tags[256][0], h=tags[257][0], tw=tags[322][0], th=tags[323][0],
                                        offsets=tags[324], counts=tags[325]))
                if 33922 in tags:
                    self.e0, self.n1, self.res0 = tags[33922][3], tags[33922][4], tags[33550][0]
            off = struct.unpack_from("<I", buf, off + 2 + 12 * n)[0]
        return need

    def res(self, level):
        return self.res0 * self.levels[0]["w"] / self.levels[level]["w"]

    def level_for(self, mpp):
        """The coarsest level whose pixels are no bigger than mpp metres."""
        best = 0
        for k in range(len(self.levels)):
            if self.res(k) <= mpp * 1.001:
                best = k
        return best

    def read(self, level, e0, n0, e1, n1):
        """RGBA pixels of the part of this photo inside the NZTM box: (array, west, north) for the
        pixel grid it falls on, or None."""
        L = self.levels[level]; res = self.res(level)
        ntx = -(-L["w"] // L["tw"])
        c0 = max(0, int((e0 - self.e0) // (res * L["tw"]))); c1 = min(ntx - 1, int((e1 - self.e0) // (res * L["tw"])))
        r0 = max(0, int((self.n1 - n1) // (res * L["th"])))
        r1 = min(-(-L["h"] // L["th"]) - 1, int((self.n1 - n0) // (res * L["th"])))
        if c0 > c1 or r0 > r1:
            return None
        d = os.path.join(self.dir, f"L{level}")
        os.makedirs(d, exist_ok=True)
        out = np.zeros(((r1 - r0 + 1) * L["th"], (c1 - c0 + 1) * L["tw"], 4), np.uint8)
        for r in range(r0, r1 + 1):
            for c in range(c0, c1 + 1):
                i = r * ntx + c
                p = os.path.join(d, f"{r}_{c}.webp")
                if not os.path.exists(p):
                    if not L["counts"][i]:
                        continue
                    data = _get(self.url, L["offsets"][i], L["offsets"][i] + L["counts"][i])
                    if not data:
                        continue
                    open(p, "wb").write(data)
                im = Image.open(p).convert("RGBA")
                out[(r - r0) * L["th"]:(r - r0) * L["th"] + im.height, (c - c0) * L["tw"]:(c - c0) * L["tw"] + im.width] = np.asarray(im)
        return out, self.e0 + c0 * L["tw"] * res, self.n1 - r0 * L["th"] * res, res


def web_mpp(zoom, lat=surface.LAT):
    """Metres a pixel of a web map tile at this zoom level and latitude."""
    return 156543.03392 * math.cos(math.radians(lat)) / 2 ** zoom


def photo(x, z, size=600.0, zoom=18, mpp=None, layers=LAYERS, verbose=True):
    """The aerial photo of the square size metres wide centred on game x, z, north up, as an RGB
    PIL image (about size / mpp pixels wide). mpp defaults to the web map's at that zoom."""
    mpp = mpp or web_mpp(zoom)
    W = int(round(size / mpp))
    half = size / 2
    # NZTM of the picture's corners and the map from picture metres to NZTM metres
    la, lo = surface.frame_to_latlon([x, x + 50, x], [z, z, z + 50])
    E, N = lidar.to_nztm(la, lo)
    J = np.array([[(E[1] - E[0]) / 50, (E[2] - E[0]) / 50], [(N[1] - N[0]) / 50, (N[2] - N[0]) / 50]])
    corners = np.array([[-half, -half], [half, -half], [-half, half], [half, half]]) @ J.T
    ce, cn = E[0] + corners[:, 0], N[0] + corners[:, 1]
    e0, e1, n0, n1 = ce.min() - 2, ce.max() + 2, cn.min() - 2, cn.max() + 2
    # a canvas in NZTM at the resolution the layers offer, filled layer by layer
    canvas = None; filled = None
    for layer, scale in layers:
        for name in tiles_for(scale, e0, n0, e1, n1):
            if filled is not None and filled[...].all():
                break
            cog = Cog(layer, name)
            if not cog.exists:
                continue
            lv = cog.level_for(mpp)
            got = cog.read(lv, e0, n0, e1, n1)
            if got is None:
                continue
            arr, ae, an, res = got
            if canvas is None:
                res_c = res
                cw = int(math.ceil((e1 - e0) / res_c)) + 2; ch = int(math.ceil((n1 - n0) / res_c)) + 2
                canvas = np.zeros((ch, cw, 3), np.uint8); filled = np.zeros((ch, cw), bool)
                ce0, cn1 = math.floor(e0 / res_c) * res_c, math.ceil(n1 / res_c) * res_c
            if abs(res - res_c) > 1e-9:     # another layer with a different pixel size: scale it onto the canvas
                f = res / res_c
                arr = np.asarray(Image.fromarray(arr).resize((int(arr.shape[1] * f), int(arr.shape[0] * f)), Image.BILINEAR))
            r_off = int(round((cn1 - an) / res_c)); c_off = int(round((ae - ce0) / res_c))
            r_lo, c_lo = max(0, r_off), max(0, c_off)
            r_hi, c_hi = min(canvas.shape[0], r_off + arr.shape[0]), min(canvas.shape[1], c_off + arr.shape[1])
            if r_lo >= r_hi or c_lo >= c_hi:
                continue
            sub = arr[r_lo - r_off:r_hi - r_off, c_lo - c_off:c_hi - c_off]
            new = (sub[..., 3] > 0) & ~filled[r_lo:r_hi, c_lo:c_hi]
            canvas[r_lo:r_hi, c_lo:c_hi][new] = sub[..., :3][new]
            filled[r_lo:r_hi, c_lo:c_hi] |= new
            if verbose:
                print(f"\r  {layer.split('/')[1]} {name}: level {lv} ({res:.3f} m), {filled.mean() * 100:.0f}% of the picture filled",
                      end="", flush=True)
        if filled is not None and filled.all():
            break
    if verbose:
        print()
    if canvas is None:
        raise SystemExit("no aerial photo covers that place")
    # resample into the picture: pixel (i, j) is x - half + (j + 0.5) mpp east and z + half - (i + 0.5) mpp north
    jj, ii = np.meshgrid(np.arange(W) + 0.5, np.arange(W) + 0.5)
    dx, dz = -half + jj * (size / W), half - ii * (size / W)
    Ee = E[0] + J[0, 0] * dx + J[0, 1] * dz; Nn = N[0] + J[1, 0] * dx + J[1, 1] * dz
    row = (cn1 - Nn) / res_c - 0.5; col = (Ee - ce0) / res_c - 0.5
    out = np.stack([nd.map_coordinates(canvas[..., k].astype(np.float32), [row, col], order=1, mode="nearest") for k in range(3)], -1)
    return Image.fromarray(out.clip(0, 255).astype(np.uint8))


# ---------------------------------------------------------------- drawing over the photo
PIECE_COLOUR = {"Highway": (255, 40, 40), "Two Lane Highway": (255, 40, 40), "Four Lane Highway": (255, 40, 40),
                "Asymmetric Highway": (255, 40, 40), "HighwayRamp": (255, 150, 0), "Train Track": (0, 230, 255)}
CITY_COLOUR = (255, 235, 0)


def draw_network(img, x, z, size, paths, heights=False):
    import check_net as cn
    d = cn.load_xml(paths)
    W = img.width; sc = W / size; half = size / 2
    dr = ImageDraw.Draw(img)
    px = lambda X, Z: ((X - x + half) * sc, (z + half - Z) * sc)
    seen = set()
    for s in d["segments"]:
        b = s["bez"]
        if max(p[0] for p in b) < x - half - 50 or min(p[0] for p in b) > x + half + 50 or \
                max(p[2] for p in b) < z - half - 50 or min(p[2] for p in b) > z + half + 50:
            continue
        P = cn.bezier(b, 30)
        kind = cn.kind_of(s["prefab"])
        base = cn.base_name(s["prefab"])
        col = PIECE_COLOUR.get(base, CITY_COLOUR)
        pts = [px(p[0], p[2]) for p in P]
        if kind == "elevated":
            dr.line(pts, fill=(255, 255, 255), width=5)
        if kind == "tunnel":
            for k in range(0, len(pts) - 1, 2):
                dr.line(pts[k:k + 2], fill=col, width=3)
        else:
            dr.line(pts, fill=col, width=3)
        if heights:
            for end in (0, 3):
                key = (round(b[end][0]), round(b[end][2]), round(b[end][1]))
                if key not in seen and abs(b[end][0] - x) < half and abs(b[end][2] - z) < half:
                    seen.add(key)
                    X, Y = px(b[end][0], b[end][2])
                    dr.text((X + 4, Y - 12), f"{b[end][1]:.0f}", fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
    return d


def draw_structure(img, x, z, size, ways):
    from structure import COLOUR
    W = img.width; sc = W / size; half = size / 2
    dr = ImageDraw.Draw(img)
    for w in ways:
        m = (np.abs(w["x"] - x) < half) & (np.abs(w["z"] - z) < half)
        for k in np.nonzero(m)[0][::4]:
            X, Y = (w["x"][k] - x + half) * sc, (z + half - w["z"][k]) * sc
            dr.ellipse([X - 2, Y - 2, X + 2, Y + 2], fill=COLOUR[w["cls"][k]], outline=(0, 0, 0))


def draw_labels(img, x, z, size, labels):
    W = img.width; sc = W / size; half = size / 2
    dr = ImageDraw.Draw(img)
    for lx, lz, text in labels:
        X, Y = (lx - x + half) * sc, (z + half - lz) * sc
        dr.ellipse([X - 4, Y - 4, X + 4, Y + 4], outline=(255, 255, 255), width=2)
        dr.text((X + 7, Y - 6), text, fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))


def scale_bar(img, size, title=""):
    dr = ImageDraw.Draw(img)
    sc = img.width / size
    metres = max([m for m in (10, 20, 50, 100, 200, 500) if m <= size / 4] or [10])
    y = img.height - 24
    dr.rectangle([8, y - 14, 8 + metres * sc + 90, y + 14], fill=(0, 0, 0))
    dr.line([(14, y), (14 + metres * sc, y)], fill=(255, 255, 255), width=3)
    dr.text((20 + metres * sc, y - 6), f"{metres:.0f} m  N up", fill=(255, 255, 255))
    if title:
        dr.rectangle([8, 8, 14 + 7 * len(title), 28], fill=(0, 0, 0))
        dr.text((12, 12), title, fill=(255, 255, 255))


def make(x, z, size=600.0, zoom=18, net=False, heights=False, structure=False, labels=(), out=None, title="", paths=None, verbose=True):
    img = photo(x, z, size, zoom, verbose=verbose)
    if net:
        draw_network(img, x, z, size, paths or [os.path.join(ROOT, "true scale", "Wellington roads.xml"),
                                                os.path.join(ROOT, "true scale", "Wellington railways.xml")], heights)
    if structure:
        import structure as st
        draw_structure(img, x, z, size, st.load_json())
    draw_labels(img, x, z, size, labels)
    scale_bar(img, size, title or f"x {x:.0f}, z {z:.0f}")
    if out:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        out = shrink_shots.save_agent(img, out)
        if verbose:
            print(f"  wrote {out} ({img.width} x {img.height})")
    return img


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("x", type=float); ap.add_argument("z", type=float)
    ap.add_argument("--size", type=float, default=600.0)
    ap.add_argument("--zoom", type=int, default=18, choices=(17, 18, 19))
    ap.add_argument("--net", action="store_true"); ap.add_argument("--heights", action="store_true")
    ap.add_argument("--structure", action="store_true")
    ap.add_argument("--label", action="append", default=[], help="X,Z,TEXT")
    ap.add_argument("--out", default=os.path.join(ROOT, "shots", "aerial.jpg"))
    a = ap.parse_args()
    labels = []
    for l in a.label:
        lx, lz, text = l.split(",", 2)
        labels.append((float(lx), float(lz), text))
    make(a.x, a.z, a.size, a.zoom, a.net, a.heights, a.structure, labels, a.out)


if __name__ == "__main__":
    main()
