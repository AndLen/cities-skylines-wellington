"""The maps this project builds, in one place, for every script that needs to know them.

Each map is the same 17.28 km of game land (1081 x 1081 cells of 16 m) laid over a different
part of Wellington at a different scale: one real metre is `scale` game metres. Heights are not
scaled (real height + 42 m on every map). Coordinates that other files keep in the true-scale
map's frame (structure.json, the shore, places in comments) move onto another map with
netbuild.Frame.from_true.

    import maps
    m = maps.get("1.75x")          # or maps.for_path("1.75x/Wellington 1.75x roads.xml")
    m.land, m.files, m.frame()     # "... with roads.png", [roads.xml, railways.xml], a netbuild.Frame
"""
import os
from collections import namedtuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRUE = "true scale"


class Map(namedtuple("Map", "name folder stem lat lon scale")):
    @property
    def base(self):
        return os.path.join(ROOT, self.folder, self.stem)

    @property
    def natural(self):
        """The heightmap as make_map.py makes it, never changed."""
        return self.base + ".png"

    @property
    def land(self):
        """The heightmap with the seawall strip and shore, which the network is built on."""
        return self.base + " with roads.png"

    @property
    def roads(self):
        return self.base + " roads.xml"

    @property
    def railways(self):
        return self.base + " railways.xml"

    @property
    def files(self):
        return [self.roads, self.railways]

    @property
    def rel(self):
        """The same paths relative to the repo, as git show and the build steps want them."""
        return os.path.join(self.folder, self.stem).replace("\\", "/")

    @property
    def is_true_scale(self):
        return self.name == TRUE

    def args(self):
        """make_networks.py / make_map.py arguments for this map's frame."""
        return ["--lat", repr(self.lat), "--lon", repr(self.lon), "--scale", repr(self.scale)]

    def frame(self, heightmap=None):
        import netbuild
        return netbuild.Frame(heightmap or self.land, self.lat, self.lon, self.scale)


MAPS = {
    TRUE: Map(TRUE, "true scale", "Wellington", -41.27, 174.82, 1.0),
    # Ngauranga (just south of the interchange) to the south coast road from Happy Valley to
    # Island Bay, all of Karori to the Miramar peninsula; the south and west edges are 260 m past
    # Owhiro Bay Parade and Castlemaine Close (moved 428 m south and 347 m west, 6 December 2026)
    "1.5x": Map("1.5x", "1.5x", "Wellington 1.5x", -41.29884, 174.78185, 1.5),
    # core Wellington: Kaiwharawhara to the south coast, Karori to the Miramar peninsula
    "1.75x": Map("1.75x", "1.75x", "Wellington 1.75x", -41.3056, 174.785, 1.75),
    # Johnsonville (to just north of the station) to the south coast road at Owhiro Bay, Karori to
    # Seatoun and Petone's western shore; the south edge is 260 m below Owhiro Bay Parade
    "1.2x": Map("1.2x", "1.2x", "Wellington 1.2x", -41.28626, 174.795, 1.2),
}
NAMES = list(MAPS)


def get(name):
    if name not in MAPS:
        raise SystemExit(f"no map called {name!r}; the maps are {', '.join(NAMES)}")
    return MAPS[name]


def for_path(path, default=TRUE):
    """The map a file belongs to, from the folder it sits in (default true scale)."""
    # normcase and normpath on both sides, so a lower-case drive letter or mixed slashes still match
    def norm(q):
        return os.path.normcase(os.path.normpath(os.path.abspath(q)))
    folder = os.path.dirname(norm(path))
    for m in MAPS.values():
        if folder == norm(os.path.join(ROOT, m.folder)):
            return m
    return MAPS[default] if default else None


def for_frame(lat, lon, scale):
    """The map with this centre and scale, or None."""
    for m in MAPS.values():
        if abs(m.lat - lat) < 1e-6 and abs(m.lon - lon) < 1e-6 and abs(m.scale - scale) < 1e-6:
            return m
    return None


def require_true_scale(script, lat, lon, scale=1.0, heightmap=None):
    """Stop a script that only knows the true-scale map (it reads that map's network and writes
    its plan into "true scale/") when it is given another map's frame or heightmap."""
    m = for_frame(lat, lon, scale)
    h = for_path(heightmap if os.path.isabs(heightmap) else os.path.join(ROOT, heightmap), default=None) \
        if heightmap else None
    if m is None or not m.is_true_scale or (h is not None and not h.is_true_scale):
        what = f"--lat {lat:g} --lon {lon:g} --scale {scale:g}" + (f", heightmap {heightmap}" if heightmap else "")
        raise SystemExit(f"{script} works on the true-scale map only (it reads that map's network and "
                         f"writes into 'true scale/'), not {what}")


def add_argument(ap, default=TRUE):
    ap.add_argument("--map", choices=NAMES, default=default,
                    help=f"which map ({', '.join(NAMES)}; default {default})")
