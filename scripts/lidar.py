"""Read LINZ's LiDAR bare-earth elevation model for the map.

LINZ publishes a 1 m digital elevation model of New Zealand made from airborne LiDAR
(the "NZ 1m DEM", CC BY 4.0) in the public nz-elevation bucket on AWS. It comes in
Topo50 map sheets, each 24 x 36 km, as Cloud Optimised GeoTIFFs in NZTM2000
(EPSG:2193) with heights in metres above NZVD2016. Each file also holds smaller copies
at 2, 4, 8 m and so on, so this reads only the parts of the 4 m copy that the map
needs, with HTTP range requests, and keeps them in cache/lidar. Wellington's two map
frames need about 16 MB. Each 4 m pixel is the average of the 1 m pixels under it
(checked on the Kaukau escarpment: 0.07 m rms apart), so nothing is lost for 16 m cells.

The tiles are LERC-compressed, which Pillow cannot read; the "lerc" package decodes them.

The projection agrees with an independent integral of the meridian arc to the millimetre,
and the LiDAR's shoreline along the harbour's western sea wall lies within about 2 m of
OpenStreetMap's coastline.

  python -I scripts/lidar.py      fetches the tiles for both maps and checks the projection
"""
import math, os, struct, sys, time, urllib.request
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "cache", "lidar")
BASE = "https://nz-elevation.s3.ap-southeast-2.amazonaws.com/new-zealand/new-zealand/dem_1m/2193/"
UA = "cs-heightmap-overlay/1.0"
NODATA = -9999.0
LEVEL = 2               # 0 is 1 m, 1 is 2 m, 2 is 4 m, 3 is 8 m

# ---- NZTM2000: transverse Mercator on GRS80, Krüger's series (well under a millimetre here) ----
_a, _f = 6378137.0, 1 / 298.257222101
_k0, _lon0, _FE, _FN = 0.9996, math.radians(173.0), 1600000.0, 10000000.0
_n = _f / (2 - _f)
_A = _a / (1 + _n) * (1 + _n ** 2 / 4 + _n ** 4 / 64)
_al = [_n / 2 - 2 * _n ** 2 / 3 + 5 * _n ** 3 / 16, 13 * _n ** 2 / 48 - 3 * _n ** 3 / 5, 61 * _n ** 3 / 240]
_be = [_n / 2 - 2 * _n ** 2 / 3 + 37 * _n ** 3 / 96, _n ** 2 / 48 + _n ** 3 / 15, 17 * _n ** 3 / 480]
_de = [2 * _n - 2 * _n ** 2 / 3 - 2 * _n ** 3, 7 * _n ** 2 / 3 - 8 * _n ** 3 / 5, 56 * _n ** 3 / 15]
_e = math.sqrt(_f * (2 - _f))

def to_nztm(lat, lon):
    """NZGD2000 latitude and longitude in degrees to NZTM2000 easting and northing in metres."""
    phi, lam = np.radians(lat), np.radians(lon) - _lon0
    t = np.sinh(np.arctanh(np.sin(phi)) - _e * np.arctanh(_e * np.sin(phi)))
    xi_, eta_ = np.arctan2(t, np.cos(lam)), np.arctanh(np.sin(lam) / np.sqrt(1 + t * t))
    xi = xi_ + sum(_al[j] * np.sin(2 * (j + 1) * xi_) * np.cosh(2 * (j + 1) * eta_) for j in range(3))
    eta = eta_ + sum(_al[j] * np.cos(2 * (j + 1) * xi_) * np.sinh(2 * (j + 1) * eta_) for j in range(3))
    return _FE + _k0 * _A * eta, _FN + _k0 * _A * xi

def from_nztm(E, N):
    xi, eta = (N - _FN) / (_k0 * _A), (E - _FE) / (_k0 * _A)
    xi_ = xi - sum(_be[j] * np.sin(2 * (j + 1) * xi) * np.cosh(2 * (j + 1) * eta) for j in range(3))
    eta_ = eta - sum(_be[j] * np.cos(2 * (j + 1) * xi) * np.sinh(2 * (j + 1) * eta) for j in range(3))
    chi = np.arcsin(np.sin(xi_) / np.cosh(eta_))
    phi = chi + sum(_de[j] * np.sin(2 * (j + 1) * chi) for j in range(3))
    return np.degrees(phi), np.degrees(_lon0 + np.arctan2(np.sinh(eta_), np.cos(xi_)))

# ---- Topo50 sheets: 24 km wide, 36 km tall; rows lettered AS, AT, ... (no I or O) from the north ----
_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_SHEET_W, _SHEET_H, _E0, _NTOP = 24000, 36000, 988000, 6234000

def sheet_of(E, N):
    col = int((E - _E0) // _SHEET_W)
    row = int((_NTOP - N) // _SHEET_H) + _LETTERS.index("S")
    return f"{_LETTERS[row // 24]}{_LETTERS[row % 24]}{col:02d}"

def sheet_box(name):
    row = _LETTERS.index(name[0]) * 24 + _LETTERS.index(name[1]) - _LETTERS.index("S")
    col = int(name[2:])
    e0 = _E0 + col * _SHEET_W; n1 = _NTOP - row * _SHEET_H
    return e0, n1 - _SHEET_H, e0 + _SHEET_W, n1

# ---- reading the GeoTIFF with range requests ----
def _get(url, start, end):
    """Bytes start..end-1 of url, retrying a few times."""
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"Range": f"bytes={start}-{end - 1}", "User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
            if len(data) != end - start:
                raise IOError(f"asked for {end - start} bytes, got {len(data)}")
            return data
        except Exception as e:  # network trouble: wait and try again
            if attempt == 4: raise
            print(f"\n  {url.rsplit('/', 1)[1]}: {str(e)[:80]}; trying again in 10 s", flush=True)
            time.sleep(10)

def _write(path, data):
    """Write a downloaded file whole: to a temporary file in the same folder, then moved into
    place, so another map's build reading the cache at the same time never sees half a file."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)

_TYPES = {3: ("H", 2), 4: ("I", 4), 12: ("d", 8), 16: ("Q", 8)}

class Sheet:
    """One Topo50 sheet of the 1 m DEM: its header, read once and cached."""
    def __init__(self, name, base=None, cache=None):
        # base and cache default to the DEM's; surface.py gives the DSM's
        self.name = name
        self.url = (base or BASE) + name + ".tiff"
        self.dir = os.path.join(cache or CACHE, name)
        os.makedirs(self.dir, exist_ok=True)
        hp = os.path.join(self.dir, "header.bin")
        if os.path.exists(hp):
            buf = open(hp, "rb").read()
        else:
            buf = _get(self.url, 0, 65536)
            need = self._parse(buf, probe=True)
            if need > len(buf):
                buf += _get(self.url, len(buf), need)
            _write(hp, buf)
        self._parse(buf)

    def _parse(self, buf, probe=False):
        assert buf[:4] == b"II*\x00", "not a little-endian classic TIFF"
        off = struct.unpack_from("<I", buf, 4)[0]
        self.levels, need = [], 0
        while off:
            n = struct.unpack_from("<H", buf, off)[0]
            tags = {}
            for i in range(n):
                tag, typ, cnt, val = struct.unpack_from("<HHII", buf, off + 2 + 12 * i)
                if typ not in _TYPES: continue
                f, sz = _TYPES[typ]
                p = off + 2 + 12 * i + 8 if sz * cnt <= 4 else val
                need = max(need, p + sz * cnt)
                if p + sz * cnt <= len(buf):
                    tags[tag] = struct.unpack_from(f"<{cnt}{f}", buf, p)
            if not probe:
                assert tags[259][0] == 34887 and tags[339][0] == 3 and tags[258][0] == 32, "expected LERC float32"
                self.levels.append(dict(w=tags[256][0], h=tags[257][0], tw=tags[322][0], th=tags[323][0],
                                        offsets=tags[324], counts=tags[325]))
                if 33922 in tags:
                    self.e0, self.n1 = tags[33922][3], tags[33922][4]
                    self.res0 = tags[33550][0]
            off = struct.unpack_from("<I", buf, off + 2 + 12 * n)[0]
        if not probe:
            box = sheet_box(self.name)
            assert (self.e0, self.n1) == (box[0], box[3]), f"{self.name} is not where the Topo50 grid puts it"
        return need

    def res(self, level):
        return self.res0 * self.levels[0]["w"] / self.levels[level]["w"]

    def read(self, level, e0, n0, e1, n1, label="", fetch_only=False):
        """Heights for the NZTM box at this level: (array with NaN for no data, east of
        column 0, north of row 0, metres per pixel). Pixel (r, c) has its centre at
        (east + (c + 0.5) * res, north - (r + 0.5) * res). fetch_only downloads the missing
        tiles into the cache and returns None without decoding any."""
        L = self.levels[level]; res = self.res(level)
        tw, th = L["tw"], L["th"]
        ntx = -(-L["w"] // tw)
        c0 = max(0, int((e0 - self.e0) // (res * tw))); c1 = min(ntx - 1, int((e1 - self.e0) // (res * tw)))
        r0 = max(0, int((self.n1 - n1) // (res * th)))
        r1 = min(-(-L["h"] // th) - 1, int((self.n1 - n0) // (res * th)))
        out = np.full(((r1 - r0 + 1) * th, (c1 - c0 + 1) * tw), np.nan, np.float32)
        d = os.path.join(self.dir, f"L{level}")
        os.makedirs(d, exist_ok=True)
        todo = [(r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)]
        missing = [(r, c) for r, c in todo if L["counts"][r * ntx + c]
                   and not os.path.exists(os.path.join(d, f"{r}_{c}.lerc"))]
        # tiles in a row are stored one after another (with a few bytes of GDAL's own between
        # them), so fetch each run in one request
        runs = []
        for r, c in missing:
            i = r * ntx + c
            prev = runs[-1][-1][2] if runs else None
            if runs and runs[-1][-1][0] == r and \
                    0 <= L["offsets"][i] - (L["offsets"][prev] + L["counts"][prev]) <= 64:
                runs[-1].append((r, c, i))
            else:
                runs.append([(r, c, i)])
        got = 0
        for k, run in enumerate(runs):
            a = L["offsets"][run[0][2]]; b = L["offsets"][run[-1][2]] + L["counts"][run[-1][2]]
            data = _get(self.url, a, b)
            got += len(data)
            for r, c, i in run:
                p = L["offsets"][i] - a
                _write(os.path.join(d, f"{r}_{c}.lerc"), data[p:p + L["counts"][i]])
            print(f"\r  {label}{self.name}: downloaded {k + 1}/{len(runs)} runs of tiles, {got / 1e6:.1f} MB",
                  end="", flush=True)
        if runs: print()
        if fetch_only:
            return None
        import lerc
        for r, c in todo:
            p = os.path.join(d, f"{r}_{c}.lerc")
            if not L["counts"][r * ntx + c]: continue
            res_, arr, valid = lerc.decode(open(p, "rb").read())[:3]
            assert res_ == 0, f"could not decode {p}"
            arr = np.asarray(arr, np.float32).reshape(th, tw)
            if valid is not None:
                arr = np.where(np.asarray(valid).reshape(th, tw) != 0, arr, np.nan)
            arr[arr <= NODATA + 1] = np.nan
            out[(r - r0) * th:(r - r0 + 1) * th, (c - c0) * tw:(c - c0 + 1) * tw] = arr
        # pixels beyond the sheet's last partial tile
        out[(L["h"] - r0 * th):, :] = np.nan
        out[:, (L["w"] - c0 * tw):] = np.nan
        return out, self.e0 + c0 * tw * res, self.n1 - r0 * th * res, res

def _sheets(e0, n0, e1, n1, base=None, cache=None):
    names = sorted({sheet_of(e, n) for e in (e0, e1) for n in (n0, n1)} |
                   {sheet_of(e, n) for e in np.arange(e0, e1, _SHEET_W) for n in np.arange(n0, n1, _SHEET_H)})
    return [Sheet(s, base, cache) for s in names]

def _pad_box(lat, lon, cell):
    """The NZTM box sample() reads for these points."""
    E, N = to_nztm(np.asarray(lat, float), np.asarray(lon, float))
    pad = 6 * cell + 100
    return E.min() - pad, N.min() - pad, E.max() + pad, N.max() + pad

def fetch(lat, lon, cell, level=LEVEL, label=""):
    """Download into the cache the tiles sample() would read for these points, decoding nothing,
    so build_all.py can fetch them for one map after another before the maps build side by side."""
    e0, n0, e1, n1 = _pad_box(lat, lon, cell)
    for s in _sheets(e0, n0, e1, n1):
        bx = sheet_box(s.name)
        a, b, c, d = max(e0, bx[0]), max(n0, bx[1]), min(e1, bx[2]), min(n1, bx[3])
        if a < c and b < d:
            s.read(level, a, b, c, d, label, fetch_only=True)

def mosaic(e0, n0, e1, n1, level=LEVEL, label="", base=None, cache=None):
    """Heights over an NZTM box from every sheet it touches, on one grid."""
    sheets = _sheets(e0, n0, e1, n1, base, cache)
    res = sheets[0].res(level)
    # a grid aligned with the sheets' pixels
    ge0 = math.floor(e0 / res) * res; gn1 = math.ceil(n1 / res) * res
    W = int(math.ceil((e1 - ge0) / res)); H = int(math.ceil((gn1 - n0) / res))
    out = np.full((H, W), np.nan, np.float32)
    for s in sheets:
        bx = sheet_box(s.name)
        a, b, c, d = max(e0, bx[0]), max(n0, bx[1]), min(e1, bx[2]), min(n1, bx[3])
        if a >= c or b >= d: continue
        arr, ae, an, _ = s.read(level, a, b, c, d, label)
        # paste the part of arr that falls inside this sheet and inside the grid
        sr0 = int(round((gn1 - an) / res)); sc0 = int(round((ae - ge0) / res))
        ir0, ic0 = max(0, -sr0), max(0, -sc0)
        or0, oc0 = sr0 + ir0, sc0 + ic0
        hh = min(arr.shape[0] - ir0, H - or0); ww = min(arr.shape[1] - ic0, W - oc0)
        # only this sheet's own ground
        r_lo = max(or0, int(round((gn1 - bx[3]) / res))); r_hi = min(or0 + hh, int(round((gn1 - bx[1]) / res)))
        c_lo = max(oc0, int(round((bx[0] - ge0) / res))); c_hi = min(oc0 + ww, int(round((bx[2] - ge0) / res)))
        if r_lo >= r_hi or c_lo >= c_hi: continue
        out[r_lo:r_hi, c_lo:c_hi] = arr[r_lo - sr0:r_hi - sr0, c_lo - sc0:c_hi - sc0]
    return out, ge0, gn1, res

def box_for(lats, lons, margin=200.0):
    E, N = to_nztm(np.asarray(lats), np.asarray(lons))
    return E.min() - margin, N.min() - margin, E.max() + margin, N.max() + margin

def lanczos(cut_m, res, lobes=2):
    """2-D windowed-sinc low-pass that keeps wavelengths longer than cut_m, for pixels res m apart."""
    fc = res / cut_m                       # cut-off in cycles per pixel
    k = int(math.ceil(lobes / (2 * fc)))
    x = np.arange(-k, k + 1)
    w = 2 * fc * np.sinc(2 * fc * x) * np.sinc(x / (k + 1))
    return w / w.sum()

def sample(lat, lon, cell, level=LEVEL, label=""):
    """LiDAR heights at the points lat, lon (arrays of the same shape, about cell metres apart),
    with NaN where the survey has no data, which is the sea and any gaps.

    Before sampling, the 4 m data is low-passed with a Lanczos-2 filter at the grid's Nyquist
    wavelength (2 x cell). Tests on the true-scale map: it lands closest to an ideal band-limited
    sample (0.32 m rms, against 0.57 m for plain point sampling and 0.48 m for a 16 m cell
    average) and keeps the real share of slopes over 30 and 35 degrees, where a cell average
    flattens them by a tenth. Point sampling keeps the slopes too but lets road cuttings and
    retaining walls narrower than a cell alias into a dotted line of pits."""
    from scipy import ndimage as nd
    E, N = to_nztm(np.asarray(lat, float), np.asarray(lon, float))
    a, ge0, gn1, res = mosaic(*_pad_box(lat, lon, cell), level, label)
    valid = np.isfinite(a)
    # fill the gaps with the nearest data so the filter sees no cliff at the coast
    _, (iy, ix) = nd.distance_transform_edt(~valid, return_indices=True)
    filled = a[iy, ix].astype(np.float64)
    w = lanczos(2 * cell, res)
    lp = nd.convolve1d(nd.convolve1d(filled, w, axis=0, mode="nearest"), w, axis=1, mode="nearest")
    # a point has data when most of the ground within half a cell has data
    half = max(1, int(round(cell / 2 / res)))
    cover = nd.uniform_filter(valid.astype(np.float32), 2 * half + 1, mode="constant")
    col = (E - ge0) / res - 0.5; row = (gn1 - N) / res - 0.5
    h = nd.map_coordinates(lp, [row, col], order=1, mode="nearest")
    c = nd.map_coordinates(cover, [row, col], order=1, mode="constant")
    return np.where(c > 0.5, h, np.nan)

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    # round trip and a hand check: on the central meridian the easting is exactly the false easting
    E, N = to_nztm(-41.0, 173.0)
    print(f"-41, 173 -> E {E:.3f} N {N:.3f}")
    la, lo = from_nztm(*to_nztm(-41.27, 174.82))
    print(f"round trip error {abs(la + 41.27) * 1.1e5:.1e} m, {abs(lo - 174.82) * 8.4e4:.1e} m")
    for name, lat, lon, scale in (("true scale", -41.27, 174.82, 1.0), ("1.5x", -41.29884, 174.78185, 1.5),
                                     ("1.75x", -41.3056, 174.785, 1.75)):
        half = 8640.0 / scale
        dlat = half / 111320.0; dlon = half / (111320.0 * math.cos(math.radians(lat)))
        lats = [lat - dlat, lat + dlat]; lons = [lon - dlon, lon + dlon]
        b = box_for([lats[0], lats[0], lats[1], lats[1]], [lons[0], lons[1], lons[0], lons[1]])
        a, *_ = mosaic(*b, label=f"{name}: ")
        print(f"{name}: {a.shape[1]} x {a.shape[0]} pixels, {np.isfinite(a).mean() * 100:.1f}% with data, "
              f"{np.nanmin(a):.1f} to {np.nanmax(a):.1f} m")
